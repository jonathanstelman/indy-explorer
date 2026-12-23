"""Review warnings: pipeline problems a data PR's reviewer must see (#136).

Some pipeline warnings mean data was silently dropped (a sheet name that no longer
matches a resort), so they're tagged and collected into reports/pipeline_review.json,
which the automated workflow puts in the PR body.
"""

import json
import logging

import pandas as pd

import prep_resort_data
import review_log
from blackout import match_sheet_entries
from reservations import merge_reservations_into_resorts


def _reviewed(caplog):
    return [
        (getattr(r, review_log.REVIEW_ATTR), getattr(r, review_log.REVIEW_ITEM_ATTR))
        for r in caplog.records
        if hasattr(r, review_log.REVIEW_ATTR)
    ]


def _resorts(*names):
    return pd.DataFrame(
        [{'name': n, 'location_name': f'{n} town'} for n in names],
    )


# ---- Tagged warnings ----


def test_unmatched_sheet_name_is_tagged_for_review(caplog):
    with caplog.at_level('WARNING'):
        match_sheet_entries(_resorts('Frost Fire Park'), {'Frost Fire': {}}, 'LTT')
    reviewed = _reviewed(caplog)
    assert len(reviewed) == 1
    category, item = reviewed[0]
    assert 'LTT' in category and 'not matched' in category
    assert item == 'Frost Fire'


def test_ambiguous_sheet_name_is_tagged_for_review(caplog):
    resorts = pd.DataFrame(
        [
            {'name': 'Powder Ridge', 'location_name': 'Middlefield, Connecticut'},
            {'name': 'Powder Ridge', 'location_name': 'Kimball, MN, USA'},
        ]
    )
    with caplog.at_level('WARNING'):
        match_sheet_entries(resorts, {'Powder Ridge': {}}, 'Blackout')
    reviewed = _reviewed(caplog)
    assert len(reviewed) == 1
    category, item = reviewed[0]
    assert 'Blackout' in category and 'several resorts' in category
    assert item == 'Powder Ridge'


def test_matched_sheet_names_are_not_tagged(caplog):
    with caplog.at_level('WARNING'):
        match_sheet_entries(_resorts('Sundown Mountain'), {'Sundown Mountain': {}}, 'Blackout')
    assert _reviewed(caplog) == []


def test_unmatched_reservation_name_is_tagged_for_review(caplog):
    reservation_map = {'Gone Resort': {'status': 'Required', 'url': ''}}
    with caplog.at_level('WARNING'):
        merge_reservations_into_resorts(_resorts('Cannon Mountain'), reservation_map)
    assert [item for _, item in _reviewed(caplog)] == ['Gone Resort']


def _write_overrides(path, rows):
    header = 'source_id,field,indy_value,override_value,reason,source,date_added'
    path.write_text('\n'.join([header, *rows]) + '\n', encoding='utf-8')


def test_stale_and_unknown_manual_overrides_are_tagged_for_review(tmp_path, caplog):
    path = tmp_path / 'manual_overrides.csv'
    _write_overrides(
        path,
        [
            'hochzeiger,acres,19136,271,~70x too large,https://x,2026-11-15',
            'gone-resort,acres,100,10,test,https://x,2026-11-15',
        ],
    )
    resorts = pd.DataFrame(
        [{'name': 'Hochzeiger', 'indy_page': 'https://x/our-resorts/hochzeiger', 'acres': 280.0}]
    )
    with caplog.at_level('WARNING'):
        prep_resort_data.apply_manual_overrides(resorts, str(path))
    reviewed = _reviewed(caplog)
    assert len(reviewed) == 2
    assert all('override' in category.lower() for category, _ in reviewed)


# ---- Collecting and writing ----


def test_collector_keeps_only_tagged_warnings():
    log = logging.getLogger('test_review_log')
    with review_log.collecting() as items:
        log.warning('Missing location data for 27 resorts after merge.')
        log.warning('- %s', 'Frost Fire', extra=review_log.review('LTT names', 'Frost Fire'))
    assert items == [{'category': 'LTT names', 'item': 'Frost Fire'}]


def test_review_item_defaults_to_log_message():
    log = logging.getLogger('test_review_log')
    with review_log.collecting() as items:
        log.warning('Blackout map is empty.', extra=review_log.review('Empty sheet'))
    assert items == [{'category': 'Empty sheet', 'item': 'Blackout map is empty.'}]


def test_collector_detaches_after_block():
    log = logging.getLogger('test_review_log')
    with review_log.collecting() as items:
        pass
    log.warning('late', extra=review_log.review('X'))
    assert items == []


def test_prep_writes_review_file_even_when_empty(tmp_path, monkeypatch):
    """Written on every run, so a stale file from an earlier run is never read."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(prep_resort_data, '_build_resorts_csv', lambda **kwargs: None)
    prep_resort_data.main()
    assert json.loads((tmp_path / 'reports' / 'pipeline_review.json').read_text()) == []


def test_prep_writes_tagged_warnings_to_review_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def fake_build(**kwargs):
        logging.getLogger('blackout').warning(
            '- %s', 'Showdown', extra=review_log.review('Blackout names', 'Showdown')
        )

    monkeypatch.setattr(prep_resort_data, '_build_resorts_csv', fake_build)
    prep_resort_data.main()
    assert json.loads((tmp_path / 'reports' / 'pipeline_review.json').read_text()) == [
        {'category': 'Blackout names', 'item': 'Showdown'}
    ]
