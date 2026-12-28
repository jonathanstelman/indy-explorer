"""Reservation details from individual resort pages, and the rule for combining them
with Indy's central reservations list (#176)."""

import json
import os

import pandas as pd
import pytest

import reservations
from page_scraper import parse_resort_page
from review_log import collecting


def _parse(name: str) -> dict:
    path = os.path.join(os.path.dirname(__file__), 'fixtures', f'reservation_{name}.html')
    with open(path, encoding='utf-8') as f:
        return parse_resort_page(f.read(), resort_id='1', resort_slug='x')


# --- Parsing ---


def test_required_block_drops_boilerplate_and_keeps_link():
    page = _parse('required')
    assert page['reservation_page_status'] == 'Required'
    assert page['reservation_page_url'] == 'http://www.patspeak.com/indypass'
    assert page['reservation_page_notes'] == []
    assert page['reservation_page_unclear'] is None


def test_optional_block_keeps_notes_without_button_text():
    page = _parse('optional')
    assert page['reservation_page_status'] == 'Optional'
    assert page['reservation_page_url'] == 'https://www.saddlebackmaine.com/indy-pass/'
    assert page['reservation_page_notes'] == [
        'Reserve your Indy Pass days in advance and skip the ticket window.',
        'You can reserve any day of the season, but you must do so by 7:00 am on your arrival date.',
    ]


def test_select_dates_block_splits_dates_and_stops_at_next_heading():
    page = _parse('select_dates')
    assert page['reservation_page_status'] == 'Select Dates'
    assert page['reservation_page_url'] is None
    assert page['reservation_page_notes'] == [
        '12/26/2026 - 1/3/2027',
        '1/15/2027 - 1/18/2027',
        '2/12/2027 - 2/15/2027',
        'Advanced Reservation link coming soon.',
    ]


def test_obfuscated_email_is_not_a_link_and_reads_sensibly():
    page = _parse('email')
    assert page['reservation_page_status'] == 'Required'
    assert page['reservation_page_url'] is None
    assert page['reservation_page_notes'] == [
        'Standard Indy Passholders (Indy+ and Indy Base):',
        'Welcome on December 27, 2026, and March 7, 2027. Email the address on its Indy Pass '
        'page with the subject line “Indy Pass Day”.',
        'Learn to Turn Passholders:',
        'Open every operating weekend except February 27–28, 2027.',
    ]


def test_ambiguous_prose_is_reported_without_a_status():
    page = _parse('ambiguous')
    assert page['reservation_page_status'] is None
    assert page['reservation_page_notes'] == []
    assert 'requires advanced reservations' in page['reservation_page_unclear']


def test_unrelated_reserve_wording_is_ignored():
    page = _parse('unrelated')
    assert page['reservation_page_status'] is None
    assert page['reservation_page_url'] is None
    assert page['reservation_page_notes'] == []
    assert page['reservation_page_unclear'] is None


@pytest.mark.parametrize(
    'heading, status',
    [
        ('Reservations Required', 'Required'),
        ('Reservation required on weekends', 'Select Dates'),
        ('Reservations not required', 'Optional'),
        ('Reservations recommended', 'Optional'),
        ('Reservations', None),
    ],
)
def test_heading_status(heading, status):
    assert reservations.status_from_heading(heading) == status


# --- Combining with the central list ---


def _merge(central=None, **page):
    """Merge one resort; returns (row, review items)."""
    row = {
        'name': 'Test Peak',
        'reservation_page_status': None,
        'reservation_page_url': None,
        'reservation_page_notes': [],
        'reservation_page_unclear': None,
        **page,
    }
    with collecting() as items:
        df = reservations.merge_reservations_into_resorts(
            pd.DataFrame([row]), {'Test Peak': central} if central else {}
        )
    return df.iloc[0], items


def test_page_sets_status_when_central_list_is_silent():
    row, items = _merge(
        reservation_page_status='Select Dates', reservation_page_notes=['12/26/2026 - 1/3/2027']
    )
    assert row['reservation_status'] == 'Select Dates'
    assert row['reservation_url'] == ''
    assert json.loads(row['reservation_notes']) == ['12/26/2026 - 1/3/2027']
    assert items == []


def test_central_list_wins_and_agreeing_page_adds_notes():
    row, items = _merge(
        {'status': 'Required', 'url': 'https://central.example'},
        reservation_page_status='Required',
        reservation_page_url='https://page.example',
        reservation_page_notes=['Email ahead.'],
    )
    assert row['reservation_status'] == 'Required'
    assert row['reservation_url'] == 'https://central.example'
    assert json.loads(row['reservation_notes']) == ['Email ahead.']
    assert items == []


def test_conflict_keeps_central_status_drops_notes_and_is_flagged():
    row, items = _merge(
        {'status': 'Optional', 'url': 'https://central.example'},
        reservation_page_status='Required',
        reservation_page_notes=['You must reserve.'],
    )
    assert row['reservation_status'] == 'Optional'
    assert json.loads(row['reservation_notes']) == []
    assert len(items) == 1
    assert 'Test Peak' in items[0]['item']
    assert 'Optional' in items[0]['item'] and 'Required' in items[0]['item']


def test_page_url_fills_in_when_central_has_none():
    row, _ = _merge(
        {'status': 'Required', 'url': None},
        reservation_page_status='Required',
        reservation_page_url='https://page.example',
    )
    assert row['reservation_url'] == 'https://page.example'


def test_unclear_prose_is_flagged_only_when_nothing_else_sets_a_status():
    row, items = _merge(reservation_page_unclear='requires advanced reservations')
    assert row['reservation_status'] == 'Not Required'
    assert len(items) == 1

    _, items = _merge(
        {'status': 'Required', 'url': None}, reservation_page_unclear='requires reservations'
    )
    assert items == []


def test_extracts_without_reservation_fields_still_merge():
    df = reservations.merge_reservations_into_resorts(
        pd.DataFrame([{'name': 'Old Extract'}]), {'Old Extract': {'status': 'Required', 'url': 'u'}}
    )
    assert df.iloc[0]['reservation_status'] == 'Required'
    assert json.loads(df.iloc[0]['reservation_notes']) == []
