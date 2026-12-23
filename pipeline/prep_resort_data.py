"""
Prepare raw resorts data to produce a prepared file for use with Streamlit
"""

import argparse
import json
import logging
import uuid
from typing import Tuple
import pandas as pd
import numpy as np
import os

from blackout import (
    get_blackout_dates_from_google_sheets,
    parse_blackout_sheet,
    merge_blackout_into_resorts,
)
from ltt_blackout import (
    get_ltt_dates_from_google_sheets,
    parse_ltt_sheet,
    merge_ltt_into_resorts,
)
from reservations import build_reservation_map, merge_reservations_into_resorts
from peak_rankings import (
    fetch_peak_rankings_csv,
    build_peak_rankings_map,
    merge_peak_rankings_into_resorts,
    PR_COLUMNS,
)
from utils import get_normalized_location, generate_resort_locations_csv
import review_log
from review_log import review


logger = logging.getLogger(__name__)

ID_MAP_PATH = 'data/resort_id_map.csv'
MANUAL_OVERRIDES_PATH = 'data/manual_overrides.csv'


def assign_resort_ids(resorts: pd.DataFrame) -> pd.DataFrame:
    """Assign stable UUID resort_ids using the id map, generating new ones for new resorts."""
    try:
        id_map = pd.read_csv(ID_MAP_PATH)
        existing = dict(zip(zip(id_map['source'], id_map['source_id']), id_map['resort_id']))
    except FileNotFoundError:
        existing = {}

    new_rows = []
    resort_ids = []

    for _, row in resorts.iterrows():
        slug = str(row.get('indy_page', '')).rstrip('/').split('/')[-1]
        key = ('indy', slug)
        if key in existing:
            resort_ids.append(existing[key])
        else:
            new_id = str(uuid.uuid4())
            resort_ids.append(new_id)
            existing[key] = new_id  # so a duplicate slug later in this batch reuses it
            new_rows.append({'resort_id': new_id, 'source': 'indy', 'source_id': slug})
            logger.info('Generated new resort_id for %s (%s)', row.get('name', ''), slug)

    resorts = resorts.copy()
    resorts.insert(0, 'resort_id', resort_ids)

    if new_rows:
        try:
            id_map = pd.read_csv(ID_MAP_PATH)
        except FileNotFoundError:
            id_map = pd.DataFrame(columns=['resort_id', 'source', 'source_id'])
        id_map = pd.concat([id_map, pd.DataFrame(new_rows)], ignore_index=True)
        id_map.to_csv(ID_MAP_PATH, index=False)
        logger.info('Wrote %d new entries to %s', len(new_rows), ID_MAP_PATH)

    return resorts


def merge_locations(resorts: pd.DataFrame, locations: pd.DataFrame) -> pd.DataFrame:
    """Merge geocoded location data into resorts.

    Keyed on (name, location_name) rather than name alone — two distinct resorts can
    share a name (e.g. the two "Powder Ridge" resorts added to Indy Pass in 2026-09,
    one in Kimball, MN and one in Middlefield, CT). A name-only join is a many-to-many
    merge in that case and silently fans out into duplicate rows. Falls back to a
    name-only join against a legacy resort_locations.csv that predates the
    location_name column.
    """
    if 'location_name' in locations.columns:
        return pd.merge(resorts, locations, on=['name', 'location_name'], how='left')
    return pd.merge(resorts, locations, on='name', how='left')


def apply_coordinate_fallback(resorts: pd.DataFrame) -> pd.DataFrame:
    """Use the geocoded point (geo_latitude/geo_longitude) instead of Indy's coordinates
    when Indy's are missing, or when Indy's point falls in a different country from the
    geocoded location (e.g. Hafjell, Norway placed in New Hampshire).

    Distance alone isn't a usable signal: a vague location_name like "NL, Canada"
    geocodes to a province centroid hundreds of km from the real resort, where Indy's
    point is the correct one. indy_point_country comes from a reverse lookup done in the
    geocode step, and only counts if it was done for Indy's current coordinates.
    """
    resorts = resorts.copy()
    lat = pd.to_numeric(resorts['latitude'], errors='coerce')
    lon = pd.to_numeric(resorts['longitude'], errors='coerce')
    geo_lat = pd.to_numeric(resorts['geo_latitude'], errors='coerce')
    geo_lon = pd.to_numeric(resorts['geo_longitude'], errors='coerce')
    checked_lat = pd.to_numeric(resorts['indy_checked_latitude'], errors='coerce')
    checked_lon = pd.to_numeric(resorts['indy_checked_longitude'], errors='coerce')

    has_geo = geo_lat.notna() & geo_lon.notna()
    indy_missing = lat.isna() | lon.isna()
    check_current = np.isclose(lat, checked_lat) & np.isclose(lon, checked_lon)
    wrong_country = (
        resorts['indy_point_country'].notna()
        & (resorts['indy_point_country'] != resorts['country'])
        & check_current
    )
    replace = has_geo & (indy_missing | wrong_country)

    for _, row in resorts[replace & ~indy_missing].iterrows():
        logger.warning(
            'Indy coordinates for %s fall in %s, not %s — using geocoded location.',
            row['name'],
            row['indy_point_country'],
            row['country'],
        )
    resorts.loc[replace, 'latitude'] = geo_lat[replace]
    resorts.loc[replace, 'longitude'] = geo_lon[replace]
    return resorts


def fill_xc_only_num_trails(resorts: pd.DataFrame) -> pd.DataFrame:
    """For XC-only resorts missing num_trails, use num_trails_xc (they're equal by
    convention). Indy's roster page dropped the count for some XC-only resorts in the
    2026-11 refresh while their resort pages still list XC trails."""
    resorts = resorts.copy()
    xc_only = resorts['has_cross_country'].eq(True) & resorts['has_alpine'].eq(False)
    fill = xc_only & resorts['num_trails'].isna() & resorts['num_trails_xc'].notna()
    resorts.loc[fill, 'num_trails'] = resorts.loc[fill, 'num_trails_xc']
    return resorts


def _parse_override_value(value: str):
    """Blank means null; numeric strings become floats; anything else stays a string."""
    if value == '':
        return np.nan
    try:
        return float(value)
    except ValueError:
        return value


def _values_match(current, expected) -> bool:
    if pd.isna(expected):
        return pd.isna(current)
    if pd.isna(current):
        return False
    if isinstance(expected, float):
        try:
            return np.isclose(float(current), expected)
        except (TypeError, ValueError):
            return False
    return str(current) == expected


def apply_manual_overrides(
    resorts: pd.DataFrame, overrides_path: str = MANUAL_OVERRIDES_PATH
) -> pd.DataFrame:
    """Correct egregious upstream data errors listed in data/manual_overrides.csv.

    Reserved for errors that break the app (wrong country, size off by an order of
    magnitude or more), not general fact-checking. Each row is keyed on the Indy page slug
    and records the value Indy currently publishes (indy_value). If Indy's value has since
    changed, the override is stale: it's skipped with a warning so Indy's new value wins
    and the row can be removed.
    """
    if not os.path.exists(overrides_path):
        return resorts
    overrides = pd.read_csv(overrides_path, dtype=str, keep_default_na=False)
    resorts = resorts.copy()
    slugs = resorts['indy_page'].astype(str).str.rstrip('/').str.split('/').str[-1]

    for _, o in overrides.iterrows():
        mask = slugs == o['source_id']
        if not mask.any():
            logger.warning(
                'Manual override for unknown resort %r — remove it.',
                o['source_id'],
                extra=review('Manual override needs attention'),
            )
            continue
        if o['field'] not in resorts.columns:
            logger.warning(
                'Manual override for %s names unknown field %r.',
                o['source_id'],
                o['field'],
                extra=review('Manual override needs attention'),
            )
            continue
        expected = _parse_override_value(o['indy_value'])
        current = resorts.loc[mask, o['field']].iloc[0]
        if not _values_match(current, expected):
            logger.warning(
                'Manual override for %s.%s is stale: Indy now publishes %r (override expected '
                '%r) — keeping Indy\'s value; remove or update the override.',
                o['source_id'],
                o['field'],
                current,
                o['indy_value'],
                extra=review('Manual override needs attention'),
            )
            continue
        resorts.loc[mask, o['field']] = _parse_override_value(o['override_value'])
        logger.info(
            'Applied manual override %s.%s: %r -> %r (%s)',
            o['source_id'],
            o['field'],
            o['indy_value'],
            o['override_value'],
            o['reason'],
        )
    return resorts


def get_regions_from_location_name(location_name: str) -> Tuple[str, str, str]:
    """
    Gets the city, state, and country from Indy's "city" field using Google Map's Geocoding API
    """
    location_json = get_normalized_location(location_name)
    return location_json['city'], location_json['state'], location_json['country']


def is_alpine(resort):
    """Determine if the resort is an alpine resort"""
    if (not resort.is_nordic) and (not resort.is_alpine_xc) and (not resort.is_xc_only):
        return True
    if resort.is_alpine_xc:
        return True
    return False


def main(refresh_blackout=False, refresh_ltt=False):
    """Build data/resorts.csv, and write reports/pipeline_review.json with the warnings a
    data PR's reviewer must see (see review_log). The review file is written on every run,
    even when empty, so a stale one is never read."""
    with review_log.collecting() as review_items:
        _build_resorts_csv(refresh_blackout=refresh_blackout, refresh_ltt=refresh_ltt)
    review_log.write_review(review_items)
    if review_items:
        logger.warning(
            '%d warning(s) need review; see %s.', len(review_items), review_log.REVIEW_PATH
        )


def _build_resorts_csv(refresh_blackout=False, refresh_ltt=False):
    logger.info('Loading raw resort data...')
    # Get resort data from main page
    with open('data/resorts_raw.json', 'r', encoding='utf-8') as json_file:
        resorts_dict = json.load(json_file)
    logger.debug('Loaded %d resorts from data/resorts_raw.json.', len(resorts_dict))

    logger.info('Merging resort page extracts...')
    # Add data from resort-specific pages
    for _id, resort_data in resorts_dict.items():
        resort_slug = resort_data['href'].split('/')[-1]
        with open(
            f'data/resort_page_extracts/{resort_slug}.json', 'r', encoding='utf-8'
        ) as json_file:
            resort_page = json.load(json_file)
            resorts_dict[_id].update(resort_page)
    logger.debug('Merged %d resort page extracts.', len(resorts_dict))

    # Get location data, generating if needed
    if not os.path.exists('data/resort_locations.csv'):
        logger.info('data/resort_locations.csv not found. Generating...')
        generate_resort_locations_csv()

    # Add cached location data
    logger.info('Loading cached location data...')
    locations = pd.read_csv('data/resort_locations.csv')
    logger.debug('Loaded %d location rows.', len(locations))

    # Create DataFrame
    logger.info('Building resorts DataFrame...')
    resorts = pd.DataFrame(resorts_dict).transpose()
    logger.debug('Resorts DataFrame rows: %d.', len(resorts))

    # Webpage URL
    resorts['indy_page'] = resorts['href'].apply(
        lambda x: 'https://www.indyskipass.com' + x if x else 'n/a'
    )

    # Separate the resort type labels
    resorts['has_alpine'] = resorts.apply(is_alpine, axis=1)
    resorts['has_cross_country'] = resorts['is_nordic']

    # Fix discrepancies between main page and resort page
    # Issues related to bad parsing of cross-country resorts - defer to main page
    resorts.drop(columns=['lifts'], inplace=True)
    resorts.drop(columns=['trails'], inplace=True)
    resorts.rename(columns={'is_open_nights': 'has_night_skiing'}, inplace=True)
    resorts.drop(columns=['terrain_parks'], inplace=True)

    # Cross-country stats come only from the resort pages (-xc suffixed elements, issue #11).
    # Ensure the columns exist even if extracts predate the XC-aware scraper.
    xc_page_cols = [
        'trails_xc',
        'difficulty_beginner_xc',
        'difficulty_intermediate_xc',
        'difficulty_advanced_xc',
    ]
    for col in xc_page_cols:
        if col not in resorts.columns:
            resorts[col] = np.nan
    resorts.rename(columns={'trails_xc': 'num_trails_xc'}, inplace=True)
    resorts = fill_xc_only_num_trails(resorts)

    # Location
    resorts['longitude'] = resorts['coordinates'].apply(lambda l: l.get('longitude') if l else None)
    resorts['latitude'] = resorts['coordinates'].apply(lambda l: l.get('latitude') if l else None)
    # resorts['city'], resorts['state'], resorts['country'] = zip(*resorts.location_name.apply(get_regions_from_location_name))
    resorts = merge_locations(resorts, locations)
    if {'geo_latitude', 'indy_point_country'}.issubset(resorts.columns):
        resorts = apply_coordinate_fallback(resorts)
    missing_locations = resorts['city'].isna().sum()
    if missing_locations:
        logger.warning('Missing location data for %d resorts after merge.', missing_locations)

    # Fields for table display
    bool_map = {False: 'No', True: 'Yes'}
    table_cols = [
        'has_alpine',
        'has_cross_country',
        'has_night_skiing',
        'has_terrain_parks',
        'is_allied',
        'is_dog_friendly',
        'has_snowshoeing',
    ]
    for col in table_cols:
        resorts[col + '_display'] = resorts[col].map(bool_map)

    # Clean up
    cols = [
        'resort_id',
        'name',
        'location_name',
        'description',
        'region',
        'city',
        'state',
        'country',
        'indy_page',
        'website',
        'reservation_status',
        'reservation_url',
        'latitude',
        'longitude',
        'vertical',
        'has_alpine',
        'has_cross_country',
        'is_allied',
        'acres',
        'num_trails',
        'num_trails_xc',
        'trail_length_mi',
        'num_lifts',
        'vertical_base_ft',
        'vertical_summit_ft',
        'vertical_elevation_ft',
        'has_night_skiing',
        'has_terrain_parks',
        'is_dog_friendly',
        'has_snowshoeing',
        'difficulty_beginner',
        'difficulty_intermediate',
        'difficulty_advanced',
        'difficulty_beginner_xc',
        'difficulty_intermediate_xc',
        'difficulty_advanced_xc',
        'snowfall_average_in',
        'snowfall_high_in',
        'has_alpine_display',
        'has_cross_country_display',
        'is_dog_friendly_display',
        'has_night_skiing_display',
        'has_terrain_parks_display',
        'is_allied_display',
        'blackout_named_ranges',
        'blackout_additional_dates',
        'blackout_all_dates',
        'blackout_count',
        'blackout_notes',
        'ltt_available',
        'ltt_blackout_all_dates',
        'ltt_blackout_count',
        'ltt_blackout_notes',
        'pr_snow',
        'pr_resiliency',
        'pr_size',
        'pr_terrain_diversity',
        'pr_challenge',
        'pr_lifts',
        'pr_crowd_flow',
        'pr_facilities',
        'pr_navigation',
        'pr_mountain_aesthetic',
        'pr_total',
        'pr_overall_rank',
        'pr_regional_rank',
        'pr_region',
        'pr_lodging',
        'pr_apres_ski',
        'pr_access_road',
        'pr_ability_low',
        'pr_ability_high',
        'pr_nearest_cities',
        'pr_pass_affiliation',
    ]

    # Merge blackout data (fail fast if anything goes wrong)
    logger.info('Processing blackout dates...')
    blackout_path = 'data/blackout_dates_raw.csv'
    if refresh_blackout or not os.path.exists(blackout_path):
        if refresh_blackout:
            logger.info('Refreshing blackout dates from Google Sheets...')
        else:
            logger.info('%s not found. Fetching latest blackout dates...', blackout_path)
        blackout_df = get_blackout_dates_from_google_sheets(
            read_mode='live', cache_path=blackout_path
        )
        blackout_df.to_csv(blackout_path, index=False)
    else:
        logger.info('Loading blackout dates from %s...', blackout_path)
        blackout_df = pd.read_csv(blackout_path)
    logger.debug('Loaded %d blackout rows.', len(blackout_df))
    blackout_map = parse_blackout_sheet(blackout_df)
    if not blackout_map:
        logger.warning(
            'Blackout map is empty. Check blackout sheet parsing.',
            extra=review('Source sheet parsed as empty'),
        )
    else:
        logger.debug('Parsed blackout data for %d resorts.', len(blackout_map))
    resorts = merge_blackout_into_resorts(resorts, blackout_map)

    logger.info('Processing LTT blackout dates...')
    ltt_path = 'data/ltt_dates_raw.csv'
    if refresh_ltt or not os.path.exists(ltt_path):
        if refresh_ltt:
            logger.info('Refreshing LTT dates from Google Sheets...')
        else:
            logger.info('%s not found. Fetching latest LTT dates...', ltt_path)
        ltt_df = get_ltt_dates_from_google_sheets(read_mode='live', cache_path=ltt_path)
        ltt_df.to_csv(ltt_path, index=False)
    else:
        logger.info('Loading LTT dates from %s...', ltt_path)
        ltt_df = pd.read_csv(ltt_path)
    logger.debug('Loaded %d LTT rows.', len(ltt_df))
    ltt_map = parse_ltt_sheet(ltt_df)
    if not ltt_map:
        logger.warning(
            'LTT map is empty. Check LTT sheet parsing.',
            extra=review('Source sheet parsed as empty'),
        )
    else:
        logger.debug('Parsed LTT data for %d resorts.', len(ltt_map))
    resorts = merge_ltt_into_resorts(resorts, ltt_map)

    logger.info('Processing reservations...')
    reservations_path = 'data/reservations_raw.json'
    if os.path.exists(reservations_path):
        with open(reservations_path, 'r', encoding='utf-8') as json_file:
            reservations_raw = json.load(json_file)
        reservation_map = build_reservation_map(reservations_raw)
        resorts = merge_reservations_into_resorts(resorts, reservation_map)
    else:
        logger.warning('Reservations data missing at %s. Using defaults.', reservations_path)
        resorts['reservation_status'] = 'Not Required'
        resorts['reservation_url'] = ''

    logger.info('Processing Peak Rankings...')
    peak_rankings_path = 'data/peak_rankings_raw.csv'
    if os.path.exists(peak_rankings_path):
        peak_rankings_df = pd.read_csv(peak_rankings_path)
        peak_rankings_map = build_peak_rankings_map(peak_rankings_df)
        resorts = merge_peak_rankings_into_resorts(resorts, peak_rankings_map)
    else:
        logger.warning('Peak Rankings data missing at %s. Using defaults.', peak_rankings_path)
        for col in PR_COLUMNS:
            resorts[col] = np.nan

    resorts = assign_resort_ids(resorts)
    resorts = apply_manual_overrides(resorts)
    resorts = resorts[cols]
    resorts.to_csv('data/resorts.csv', index=False)
    logger.info('Prepared resort data written to data/resorts.csv')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Prepare resort data for the app.')
    parser.add_argument(
        '--refresh-blackout',
        action='store_true',
        help='Force re-download of blackout dates even if the CSV exists.',
    )
    parser.add_argument(
        '--refresh-ltt',
        action='store_true',
        help='Force re-download of LTT blackout dates even if the CSV exists.',
    )
    parser.add_argument(
        '--log-level',
        default='INFO',
        help='Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL).',
    )
    args = parser.parse_args()

    log_level = getattr(logging, args.log_level.upper(), None)
    if not isinstance(log_level, int):
        raise ValueError(f'Invalid log level: {args.log_level}')
    logging.basicConfig(level=log_level, format='%(levelname)s: %(message)s')

    main(refresh_blackout=args.refresh_blackout, refresh_ltt=args.refresh_ltt)
