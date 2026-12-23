import sys
import os
import logging

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pandas as pd

from models import Resort
from validate_resorts import (
    ValidationResult,
    _WarningCapture,
    check_expected_columns,
    check_row_count,
    render_summary,
    run_validation,
)


def test_check_row_count_empty_df_returns_error():
    df = pd.DataFrame()
    assert check_row_count(df) is not None


def test_check_row_count_nonempty_df_returns_none():
    df = pd.DataFrame({'a': [1]})
    assert check_row_count(df) is None


def test_check_expected_columns_missing_returns_error_naming_them():
    df = pd.DataFrame({'resort_id': ['r1']})
    error = check_expected_columns(df)
    assert error is not None
    assert 'name' in error


def test_check_expected_columns_all_present_returns_none():
    df = pd.DataFrame({name: [] for name in Resort.model_fields.keys()})
    assert check_expected_columns(df) is None


def test_warning_capture_records_nulled_fields():
    handler = _WarningCapture()
    logger = logging.getLogger('models')
    logger.addHandler(handler)
    try:
        Resort(
            resort_id='r1',
            name='Test',
            region='West',
            indy_page='https://example.com',
            reservation_status='Not Required',
            acres=-5,
        )
    finally:
        logger.removeHandler(handler)
    assert len(handler.messages) == 1
    assert 'acres' in handler.messages[0]


def test_render_summary_ok_no_warnings():
    result = ValidationResult(ok=True, resort_count=5)
    summary = render_summary(result)
    assert '5 resorts loaded successfully' in summary
    assert 'nulled' not in summary.lower()


def test_render_summary_failure_lists_errors():
    result = ValidationResult(ok=False, errors=['boom'])
    summary = render_summary(result)
    assert 'boom' in summary
    assert 'Validation failed' in summary


def test_render_summary_includes_nulled_warnings():
    result = ValidationResult(
        ok=True, resort_count=3, nulled_warnings=['resort=r1 field=acres value=-5.0 ...']
    )
    summary = render_summary(result)
    assert '1 field(s) nulled' in summary
    assert 'resort=r1' in summary


def test_run_validation_against_real_data():
    result = run_validation()
    assert result.ok
    assert result.resort_count > 0


# ---- Needs review: pipeline review warnings + changes vs the previous data (#136) ----

from validate_resorts import compare_with_previous, load_review_items  # noqa: E402


def _rows(*rows):
    defaults = {
        'location_name': 'Somewhere',
        'blackout_count': 0,
        'ltt_blackout_count': 0,
        'ltt_available': False,
        'pr_total': float('nan'),
    }
    return pd.DataFrame([{**defaults, **r} for r in rows])


def test_compare_flags_resort_removed_from_roster():
    previous = _rows({'resort_id': 'a', 'name': 'Snowstar'}, {'resort_id': 'b', 'name': 'Kept'})
    current = _rows({'resort_id': 'b', 'name': 'Kept'})
    flags = compare_with_previous(previous, current)
    assert len(flags) == 1 and 'Snowstar' in flags[0] and 'removed' in flags[0].lower()


def test_compare_ignores_added_resorts():
    previous = _rows({'resort_id': 'a', 'name': 'Old'})
    current = _rows({'resort_id': 'a', 'name': 'Old'}, {'resort_id': 'b', 'name': 'New'})
    assert compare_with_previous(previous, current) == []


def test_compare_flags_large_ltt_blackout_jump():
    """Jay Peak, 2026-12: a parser misread took its LTT blackouts from 22 to 206 days."""
    previous = _rows({'resort_id': 'j', 'name': 'Jay Peak Resort', 'ltt_blackout_count': 22})
    current = _rows({'resort_id': 'j', 'name': 'Jay Peak Resort', 'ltt_blackout_count': 206})
    flags = compare_with_previous(previous, current)
    assert len(flags) == 1
    assert 'Jay Peak Resort' in flags[0] and '22' in flags[0] and '206' in flags[0]


def test_compare_ignores_small_blackout_changes():
    previous = _rows({'resort_id': 'j', 'name': 'Jay Peak Resort', 'ltt_blackout_count': 22})
    current = _rows({'resort_id': 'j', 'name': 'Jay Peak Resort', 'ltt_blackout_count': 28})
    assert compare_with_previous(previous, current) == []


def test_compare_flags_blackouts_dropping_to_zero():
    """A sheet name that stops matching shows up as a count falling to 0, however small."""
    previous = _rows({'resort_id': 's', 'name': 'Sundown Mountain', 'blackout_count': 2})
    current = _rows({'resort_id': 's', 'name': 'Sundown Mountain', 'blackout_count': 0})
    flags = compare_with_previous(previous, current)
    assert len(flags) == 1 and 'Sundown Mountain' in flags[0]


def test_compare_flags_lost_ltt_and_lost_peak_rankings():
    previous = _rows(
        {'resort_id': 'x', 'name': 'Frost Fire Park', 'ltt_available': True},
        {'resort_id': 'y', 'name': 'Gore Mountain', 'pr_total': 55.0},
    )
    current = _rows(
        {'resort_id': 'x', 'name': 'Frost Fire Park', 'ltt_available': False},
        {'resort_id': 'y', 'name': 'Gore Mountain'},
    )
    flags = compare_with_previous(previous, current)
    assert len(flags) == 2
    assert any('Frost Fire Park' in f and 'Learn to Turn' in f for f in flags)
    assert any('Gore Mountain' in f and 'Peak Rankings' in f for f in flags)


def test_load_review_items_missing_file_is_empty(tmp_path):
    assert load_review_items(str(tmp_path / 'nope.json')) == []


def test_render_summary_lists_review_items_by_category_and_change_flags():
    result = ValidationResult(
        ok=True,
        resort_count=305,
        review_items=[
            {'category': 'LTT sheet name not matched to any resort', 'item': 'Frost Fire'},
            {'category': 'LTT sheet name not matched to any resort', 'item': 'Powder Ridge, MN'},
            {'category': 'Blackout sheet name not matched to any resort', 'item': 'Showdown'},
        ],
        change_flags=['Jay Peak Resort: Learn to Turn blackout days 22 → 206'],
    )
    summary = render_summary(result)
    assert 'Needs review' in summary
    assert summary.count('LTT sheet name not matched to any resort') == 1
    assert 'Frost Fire' in summary and 'Powder Ridge, MN' in summary and 'Showdown' in summary
    assert 'Jay Peak Resort: Learn to Turn blackout days 22 → 206' in summary
    # Validation still passes: review items are soft warnings.
    assert '305 resorts loaded successfully' in summary


def test_render_summary_without_review_items_has_no_review_section():
    summary = render_summary(ValidationResult(ok=True, resort_count=5))
    assert 'Needs review' not in summary


def test_run_validation_reads_review_file_and_previous_csv(tmp_path):
    from data import RESORTS_CSV

    review_path = tmp_path / 'pipeline_review.json'
    review_path.write_text(
        '[{"category": "LTT sheet name not matched to any resort", "item": "Frost Fire"}]'
    )
    previous = pd.read_csv(RESORTS_CSV)
    extra = previous.iloc[[0]].assign(resort_id='gone-id', name='Gone Resort')
    previous_path = tmp_path / 'resorts_before.csv'
    pd.concat([previous, extra]).to_csv(previous_path, index=False)

    result = run_validation(previous_path=str(previous_path), review_path=str(review_path))

    assert result.ok
    assert result.review_items == [
        {'category': 'LTT sheet name not matched to any resort', 'item': 'Frost Fire'}
    ]
    assert len(result.change_flags) == 1 and 'Gone Resort' in result.change_flags[0]


def test_compare_flags_state_and_country_changes():
    """Full re-geocode, 2026-12: Google resolved "Madison, NH, USA" to Alabama, moving
    King Pine's state, which users filter on."""
    previous = _rows(
        {'resort_id': 'k', 'name': 'King Pine', 'state': 'New Hampshire', 'country': 'US'},
        {'resort_id': 'h', 'name': 'Hafjell', 'state': 'Innlandet', 'country': 'Norway'},
    )
    current = _rows(
        {'resort_id': 'k', 'name': 'King Pine', 'state': 'Alabama', 'country': 'US'},
        {'resort_id': 'h', 'name': 'Hafjell', 'state': 'Innlandet', 'country': 'United States'},
    )
    flags = compare_with_previous(previous, current)
    assert len(flags) == 2
    assert any('King Pine' in f and 'New Hampshire → Alabama' in f for f in flags)
    assert any('Hafjell' in f and 'Norway → United States' in f for f in flags)


def test_compare_ignores_city_changes_and_newly_filled_state():
    """City names shift between geocodes (Greater Madawaska → Calabogie); not worth a flag.
    A state filled in where there was none isn't a move either."""
    previous = _rows(
        {'resort_id': 'c', 'name': 'Calabogie', 'city': 'Greater Madawaska', 'state': None},
    )
    current = _rows({'resort_id': 'c', 'name': 'Calabogie', 'city': 'Calabogie', 'state': 'ON'})
    assert compare_with_previous(previous, current) == []
