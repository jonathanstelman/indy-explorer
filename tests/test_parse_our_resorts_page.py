"""Roster page parsing (/our-resorts) must not write files (#151).

parse_our_resorts_page() used to write data/resorts_raw.json relative to the cwd, so
any script that only wanted the parsed dict silently overwrote repo data. Saving
belongs to parse_and_save_our_resorts(), which the pipeline calls.
"""

import json
from pathlib import Path

import pytest

from page_scraper import parse_and_save_our_resorts, parse_our_resorts_page

FIXTURE = Path(__file__).parent / 'fixtures' / 'our_resorts_fixture.html'


@pytest.fixture
def roster_html():
    return FIXTURE.read_text(encoding='utf-8')


def test_parse_returns_resorts_keyed_by_node_id(roster_html):
    resorts = parse_our_resorts_page(roster_html)
    assert {r['name'] for r in resorts.values()} == {'Showdown Montana', 'Sundown Mountain'}
    assert resorts['148']['href'] == '/our-resorts/sundown-mountain'


def test_parse_writes_no_files(roster_html, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'data').mkdir()
    parse_our_resorts_page(roster_html)
    assert list(tmp_path.rglob('*')) == [tmp_path / 'data']


def test_parse_and_save_writes_both_roster_files(roster_html, tmp_path):
    our_resorts = tmp_path / 'our_resorts_raw.json'
    resorts_raw = tmp_path / 'resorts_raw.json'

    resorts = parse_and_save_our_resorts(
        roster_html, output_path=str(our_resorts), resorts_json_path=str(resorts_raw)
    )

    assert json.loads(our_resorts.read_text()) == resorts
    assert json.loads(resorts_raw.read_text()) == resorts
