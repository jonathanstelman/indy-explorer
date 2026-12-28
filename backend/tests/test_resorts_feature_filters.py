import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch

from main import app
from models import Resort

FAKE_RESORTS = [
    Resort(
        resort_id='id-1',
        name='Alpine Peak',
        region='West',
        city='Denver',
        state='CO',
        country='USA',
        reservation_status='Required',
        indy_page='https://example.com/alpine-peak',
        has_alpine=True,
        has_cross_country=False,
        has_night_skiing=True,
        has_terrain_parks=True,
        is_dog_friendly=False,
        has_snowshoeing=False,
        is_allied=False,
        vertical=3000.0,
        acres=500.0,
        num_trails=100.0,
        num_lifts=15.0,
        trail_length_mi=80.0,
    ),
    Resort(
        resort_id='id-2',
        name='Nordic Valley',
        region='Northeast',
        city='Stowe',
        state='VT',
        country='USA',
        reservation_status='Not Required',
        indy_page='https://example.com/nordic-valley',
        has_alpine=False,
        has_cross_country=True,
        has_night_skiing=False,
        has_terrain_parks=False,
        is_dog_friendly=True,
        has_snowshoeing=True,
        is_allied=True,
        vertical=1200.0,
        acres=200.0,
        num_trails=40.0,
        num_trails_xc=35.0,
        num_lifts=5.0,
        trail_length_mi=30.0,
        difficulty_beginner_xc=20.0,
        difficulty_intermediate_xc=60.0,
        difficulty_advanced_xc=20.0,
    ),
    Resort(
        resort_id='id-3',
        name='Mid Mountain',
        region='West',
        city='Salt Lake City',
        state='UT',
        country='USA',
        reservation_status='Not Required',
        indy_page='https://example.com/mid-mountain',
        has_alpine=True,
        has_cross_country=True,
        has_night_skiing=False,
        has_terrain_parks=True,
        is_dog_friendly=False,
        has_snowshoeing=True,
        is_allied=False,
        vertical=2000.0,
        num_trails=70.0,
        num_trails_xc=15.0,
        num_lifts=10.0,
        trail_length_mi=None,
    ),
]


@pytest.fixture(autouse=True)
def patch_resorts():
    with patch('main._resorts', FAKE_RESORTS):
        yield


@pytest.fixture
def client():
    return TestClient(app)


# --- Boolean feature flag filters ---


def test_filter_has_alpine_true(client):
    response = client.get('/resorts?has_alpine=true')
    assert response.status_code == 200
    names = {r['name'] for r in response.json()}
    assert names == {'Alpine Peak', 'Mid Mountain'}


def test_filter_has_alpine_false(client):
    response = client.get('/resorts?has_alpine=false')
    assert response.status_code == 200
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


def test_filter_has_cross_country(client):
    response = client.get('/resorts?has_cross_country=true')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley', 'Mid Mountain'}


def test_filter_has_night_skiing(client):
    response = client.get('/resorts?has_night_skiing=true')
    names = {r['name'] for r in response.json()}
    assert names == {'Alpine Peak'}


def test_filter_has_terrain_parks(client):
    response = client.get('/resorts?has_terrain_parks=true')
    names = {r['name'] for r in response.json()}
    assert names == {'Alpine Peak', 'Mid Mountain'}


def test_filter_is_dog_friendly(client):
    response = client.get('/resorts?is_dog_friendly=true')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


def test_filter_has_snowshoeing(client):
    response = client.get('/resorts?has_snowshoeing=true')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley', 'Mid Mountain'}


def test_filter_is_allied(client):
    response = client.get('/resorts?is_allied=true')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


# --- reservation_required ---


def test_reservation_required_true(client):
    response = client.get('/resorts?reservation_required=true')
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]['name'] == 'Alpine Peak'


def test_reservation_required_false(client):
    response = client.get('/resorts?reservation_required=false')
    assert response.status_code == 200
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley', 'Mid Mountain'}


def test_reservation_required_counts_select_dates_as_required():
    select = FAKE_RESORTS[1].model_copy(
        update={'reservation_status': 'Select Dates', 'reservation_notes': '["12/26 - 1/3"]'}
    )
    with patch('main._resorts', [FAKE_RESORTS[0], select, FAKE_RESORTS[2]]):
        c = TestClient(app)
        required = c.get('/resorts?reservation_required=true').json()
        not_required = c.get('/resorts?reservation_required=false').json()
    assert {r['name'] for r in required} == {'Alpine Peak', 'Nordic Valley'}
    assert {r['name'] for r in not_required} == {'Mid Mountain'}
    assert {r['name']: r['reservation_notes'] for r in required}['Nordic Valley'] == (
        '["12/26 - 1/3"]'
    )


# --- Numeric range filters ---


def test_min_vertical(client):
    response = client.get('/resorts?min_vertical=2000')
    names = {r['name'] for r in response.json()}
    assert names == {'Alpine Peak', 'Mid Mountain'}


def test_max_vertical(client):
    response = client.get('/resorts?max_vertical=2000')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley', 'Mid Mountain'}


def test_vertical_range(client):
    response = client.get('/resorts?min_vertical=1500&max_vertical=2500')
    names = {r['name'] for r in response.json()}
    assert names == {'Mid Mountain'}


def test_min_trails(client):
    response = client.get('/resorts?min_trails=70')
    names = {r['name'] for r in response.json()}
    assert names == {'Alpine Peak', 'Mid Mountain'}


def test_max_trails(client):
    response = client.get('/resorts?max_trails=40')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


def test_min_trails_xc(client):
    response = client.get('/resorts?min_trails_xc=20')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


def test_max_trails_xc(client):
    response = client.get('/resorts?max_trails_xc=20')
    names = {r['name'] for r in response.json()}
    # Alpine Peak has no num_trails_xc — excluded from range filters
    assert names == {'Mid Mountain'}


def test_trails_xc_excludes_null_values(client):
    response = client.get('/resorts?min_trails_xc=1')
    names = {r['name'] for r in response.json()}
    assert 'Alpine Peak' not in names


def test_xc_fields_in_summary(client):
    response = client.get('/resorts?search=nordic')
    data = response.json()
    assert len(data) == 1
    assert data[0]['num_trails_xc'] == 35.0
    assert data[0]['difficulty_beginner_xc'] == 20.0
    assert data[0]['difficulty_intermediate_xc'] == 60.0
    assert data[0]['difficulty_advanced_xc'] == 20.0


def test_min_acres(client):
    response = client.get('/resorts?min_acres=300')
    names = {r['name'] for r in response.json()}
    assert names == {'Alpine Peak'}


def test_max_acres(client):
    response = client.get('/resorts?max_acres=300')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


def test_acres_range(client):
    response = client.get('/resorts?min_acres=100&max_acres=250')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


def test_acres_excludes_null_values(client):
    # Mid Mountain has no acres — excluded from range filters
    response = client.get('/resorts?min_acres=1')
    names = {r['name'] for r in response.json()}
    assert 'Mid Mountain' not in names


def test_min_lifts(client):
    response = client.get('/resorts?min_lifts=10')
    names = {r['name'] for r in response.json()}
    assert names == {'Alpine Peak', 'Mid Mountain'}


def test_max_lifts(client):
    response = client.get('/resorts?max_lifts=5')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


def test_min_trail_length(client):
    response = client.get('/resorts?min_trail_length=50')
    names = {r['name'] for r in response.json()}
    # Mid Mountain has None trail_length_mi — excluded
    assert names == {'Alpine Peak'}


def test_max_trail_length(client):
    response = client.get('/resorts?max_trail_length=30')
    names = {r['name'] for r in response.json()}
    assert names == {'Nordic Valley'}


def test_range_excludes_null_values(client):
    # Mid Mountain has no trail_length_mi — should be excluded from range filter
    response = client.get('/resorts?min_trail_length=1')
    names = {r['name'] for r in response.json()}
    assert 'Mid Mountain' not in names


# --- Composability ---


def test_bool_and_range_combined(client):
    response = client.get('/resorts?has_alpine=true&max_vertical=2500')
    names = {r['name'] for r in response.json()}
    assert names == {'Mid Mountain'}


def test_bool_and_reservation_combined(client):
    response = client.get('/resorts?has_alpine=true&reservation_required=false')
    names = {r['name'] for r in response.json()}
    assert names == {'Mid Mountain'}
