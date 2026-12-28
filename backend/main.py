import json
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query
from typing import Optional

from data import load_resorts
from models import Resort, ResortSummary, MetaResponse, RangeField, DateRangeField

_PIPELINE_METADATA_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'data', 'pipeline_metadata.json'
)

# Statuses the reservation_required filter treats as needing a reservation (#176).
RESERVATION_REQUIRED_STATUSES = {'Required', 'Select Dates'}

_resorts: list[Resort] = []
_last_pipeline_run: Optional[str] = None


def _load_pipeline_metadata(path: str) -> Optional[str]:
    try:
        with open(path) as f:
            return json.load(f).get('last_run')
    except (FileNotFoundError, json.JSONDecodeError):
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _resorts, _last_pipeline_run
    _resorts = load_resorts()
    _last_pipeline_run = _load_pipeline_metadata(_PIPELINE_METADATA_PATH)
    yield


app = FastAPI(title="Indy Explorer API", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


def _parse_date_list(value: Optional[str]) -> set[str]:
    """Parse a JSON-encoded date array from the CSV into a set of date strings."""
    if not value:
        return set()
    try:
        return set(json.loads(value))
    except (json.JSONDecodeError, TypeError):
        return set()


# Values above these caps are real but not comparable to the rest (North Cascade Heli's
# 300,000-acre heli permit area vs. ~19,000 for the largest lift-served resort), so they're
# left out of the slider range. Such resorts still show in /resorts: the slider sends no
# max when its handle is at the top, so they only drop out once a user lowers the max.
SLIDER_RANGE_CAPS: dict[str, float] = {'acres': 50_000}


@app.get("/meta", response_model=MetaResponse)
def get_meta():
    def _range(field: str) -> RangeField:
        cap = SLIDER_RANGE_CAPS.get(field)
        vals = [
            v
            for r in _resorts
            if (v := getattr(r, field)) is not None and (cap is None or v <= cap)
        ]
        return RangeField(min=min(vals) if vals else None, max=max(vals) if vals else None)

    def _date_range(field: str) -> DateRangeField:
        dates = {d for r in _resorts for d in _parse_date_list(getattr(r, field))}
        return DateRangeField(min=min(dates) if dates else None, max=max(dates) if dates else None)

    return MetaResponse(
        last_pipeline_run=_last_pipeline_run,
        regions=sorted({r.region for r in _resorts if r.region}),
        countries=sorted({r.country for r in _resorts if r.country}),
        states=sorted({r.state for r in _resorts if r.state}),
        vertical=_range('vertical'),
        acres=_range('acres'),
        num_trails=_range('num_trails'),
        num_trails_xc=_range('num_trails_xc'),
        num_lifts=_range('num_lifts'),
        trail_length_mi=_range('trail_length_mi'),
        pr_total=_range('pr_total'),
        pr_snow=_range('pr_snow'),
        pr_resiliency=_range('pr_resiliency'),
        pr_size=_range('pr_size'),
        pr_terrain_diversity=_range('pr_terrain_diversity'),
        pr_challenge=_range('pr_challenge'),
        pr_lifts=_range('pr_lifts'),
        pr_crowd_flow=_range('pr_crowd_flow'),
        pr_facilities=_range('pr_facilities'),
        pr_navigation=_range('pr_navigation'),
        pr_mountain_aesthetic=_range('pr_mountain_aesthetic'),
        # 'Indy Pass' isn't a discriminating filter option here — every resort in this
        # app is an Indy Pass resort by definition (and Peak Rankings' own affiliation
        # data doesn't consistently tag every one of them as such anyway).
        pass_affiliations=sorted(
            {
                tag
                for r in _resorts
                if r.pr_pass_affiliation
                for tag in (t.strip() for t in r.pr_pass_affiliation.split(','))
                if tag and tag != 'Indy Pass'
            }
        ),
        blackout_date_range=_date_range('blackout_all_dates'),
        ltt_date_range=_date_range('ltt_blackout_all_dates'),
    )


@app.get("/resorts/{resort_id}", response_model=Resort)
def get_resort(resort_id: str):
    for r in _resorts:
        if r.resort_id == resort_id:
            return r
    raise HTTPException(status_code=404, detail="Resort not found")


@app.get("/resorts", response_model=list[ResortSummary])
def get_resorts(
    search: Optional[str] = Query(default=None),
    region: list[str] = Query(default=[]),
    country: list[str] = Query(default=[]),
    state: list[str] = Query(default=[]),
    # Boolean feature flags
    has_alpine: Optional[bool] = Query(default=None),
    has_cross_country: Optional[bool] = Query(default=None),
    has_night_skiing: Optional[bool] = Query(default=None),
    has_terrain_parks: Optional[bool] = Query(default=None),
    is_dog_friendly: Optional[bool] = Query(default=None),
    has_snowshoeing: Optional[bool] = Query(default=None),
    is_allied: Optional[bool] = Query(default=None),
    ltt_available: Optional[bool] = Query(default=None),
    has_peak_rankings: Optional[bool] = Query(default=None),
    reservation_required: Optional[bool] = Query(default=None),
    # Numeric range filters (inclusive; resorts with null values are excluded)
    min_vertical: Optional[float] = Query(default=None),
    max_vertical: Optional[float] = Query(default=None),
    min_acres: Optional[float] = Query(default=None),
    max_acres: Optional[float] = Query(default=None),
    min_trails: Optional[float] = Query(default=None),
    max_trails: Optional[float] = Query(default=None),
    min_trails_xc: Optional[float] = Query(default=None),
    max_trails_xc: Optional[float] = Query(default=None),
    min_lifts: Optional[float] = Query(default=None),
    max_lifts: Optional[float] = Query(default=None),
    min_trail_length: Optional[float] = Query(default=None),
    max_trail_length: Optional[float] = Query(default=None),
    # Peak Rankings score range filters (inclusive; resorts with null values are excluded)
    pr_total_min: Optional[float] = Query(default=None),
    pr_total_max: Optional[float] = Query(default=None),
    pr_snow_min: Optional[float] = Query(default=None),
    pr_snow_max: Optional[float] = Query(default=None),
    pr_resiliency_min: Optional[float] = Query(default=None),
    pr_resiliency_max: Optional[float] = Query(default=None),
    pr_size_min: Optional[float] = Query(default=None),
    pr_size_max: Optional[float] = Query(default=None),
    pr_terrain_diversity_min: Optional[float] = Query(default=None),
    pr_terrain_diversity_max: Optional[float] = Query(default=None),
    pr_challenge_min: Optional[float] = Query(default=None),
    pr_challenge_max: Optional[float] = Query(default=None),
    pr_lifts_min: Optional[float] = Query(default=None),
    pr_lifts_max: Optional[float] = Query(default=None),
    pr_crowd_flow_min: Optional[float] = Query(default=None),
    pr_crowd_flow_max: Optional[float] = Query(default=None),
    pr_facilities_min: Optional[float] = Query(default=None),
    pr_facilities_max: Optional[float] = Query(default=None),
    pr_navigation_min: Optional[float] = Query(default=None),
    pr_navigation_max: Optional[float] = Query(default=None),
    pr_mountain_aesthetic_min: Optional[float] = Query(default=None),
    pr_mountain_aesthetic_max: Optional[float] = Query(default=None),
    # Peak Rankings categorical multi-value filters
    pr_lodging: list[str] = Query(default=[]),
    pr_apres_ski: list[str] = Query(default=[]),
    pr_access_road: list[str] = Query(default=[]),
    pr_ability_low: list[str] = Query(default=[]),
    pr_ability_high: list[str] = Query(default=[]),
    pass_affiliation: list[str] = Query(default=[]),
    # Blackout date range filters (YYYY-MM-DD; show resorts with no blackouts in the range)
    has_blackouts: Optional[bool] = Query(default=None),
    blackout_date_from: Optional[str] = Query(default=None),
    blackout_date_to: Optional[str] = Query(default=None),
    ltt_date_from: Optional[str] = Query(default=None),
    ltt_date_to: Optional[str] = Query(default=None),
):
    results = _resorts

    if search:
        term = search.lower()
        results = [
            r
            for r in results
            if term in (r.name or '').lower()
            or term in (r.city or '').lower()
            or term in (r.state or '').lower()
            or term in (r.country or '').lower()
        ]

    if region:
        region_set = {v.lower() for v in region}
        results = [r for r in results if (r.region or '').lower() in region_set]

    if country:
        country_set = {v.lower() for v in country}
        results = [r for r in results if (r.country or '').lower() in country_set]

    if state:
        state_set = {v.lower() for v in state}
        results = [r for r in results if (r.state or '').lower() in state_set]

    # Boolean feature flags
    bool_filters = [
        ('has_alpine', has_alpine),
        ('has_cross_country', has_cross_country),
        ('has_night_skiing', has_night_skiing),
        ('has_terrain_parks', has_terrain_parks),
        ('is_dog_friendly', is_dog_friendly),
        ('has_snowshoeing', has_snowshoeing),
        ('is_allied', is_allied),
        ('ltt_available', ltt_available),
    ]
    for field, value in bool_filters:
        if value is not None:
            results = [r for r in results if getattr(r, field) == value]

    if has_peak_rankings is not None:
        if has_peak_rankings:
            results = [r for r in results if r.pr_total is not None]
        else:
            results = [r for r in results if r.pr_total is None]

    if reservation_required is not None:
        if reservation_required:
            results = [r for r in results if r.reservation_status in RESERVATION_REQUIRED_STATUSES]
        else:
            results = [
                r for r in results if r.reservation_status not in RESERVATION_REQUIRED_STATUSES
            ]

    # Numeric range filters (resorts with null values are excluded)
    range_filters = [
        ('vertical', min_vertical, max_vertical),
        ('acres', min_acres, max_acres),
        ('num_trails', min_trails, max_trails),
        ('num_trails_xc', min_trails_xc, max_trails_xc),
        ('num_lifts', min_lifts, max_lifts),
        ('trail_length_mi', min_trail_length, max_trail_length),
        ('pr_total', pr_total_min, pr_total_max),
        ('pr_snow', pr_snow_min, pr_snow_max),
        ('pr_resiliency', pr_resiliency_min, pr_resiliency_max),
        ('pr_size', pr_size_min, pr_size_max),
        ('pr_terrain_diversity', pr_terrain_diversity_min, pr_terrain_diversity_max),
        ('pr_challenge', pr_challenge_min, pr_challenge_max),
        ('pr_lifts', pr_lifts_min, pr_lifts_max),
        ('pr_crowd_flow', pr_crowd_flow_min, pr_crowd_flow_max),
        ('pr_facilities', pr_facilities_min, pr_facilities_max),
        ('pr_navigation', pr_navigation_min, pr_navigation_max),
        ('pr_mountain_aesthetic', pr_mountain_aesthetic_min, pr_mountain_aesthetic_max),
    ]
    for field, lo, hi in range_filters:
        if lo is not None:
            results = [
                r for r in results if getattr(r, field) is not None and getattr(r, field) >= lo
            ]
        if hi is not None:
            results = [
                r for r in results if getattr(r, field) is not None and getattr(r, field) <= hi
            ]

    # Peak Rankings categorical multi-value filters
    categorical_filters = [
        ('pr_lodging', pr_lodging),
        ('pr_apres_ski', pr_apres_ski),
        ('pr_access_road', pr_access_road),
        ('pr_ability_low', pr_ability_low),
        ('pr_ability_high', pr_ability_high),
    ]
    for field, values in categorical_filters:
        if values:
            value_set = {v.lower() for v in values}
            results = [r for r in results if (getattr(r, field) or '').lower() in value_set]

    # pr_pass_affiliation holds comma-separated combos (e.g. "Cali Pass, Powder Alliance"),
    # not single tags, so this any-matches selected tags against each resort's split combo
    # rather than treating the whole string as one opaque value like the filters above.
    if pass_affiliation:
        affiliation_set = {v.lower() for v in pass_affiliation}
        results = [
            r
            for r in results
            if {t.strip().lower() for t in (r.pr_pass_affiliation or '').split(',')}
            & affiliation_set
        ]

    if has_blackouts is not None:
        if has_blackouts:
            results = [r for r in results if (r.blackout_count or 0) > 0]
        else:
            results = [r for r in results if (r.blackout_count or 0) == 0]

    # Blackout date range filters — exclude resorts with any blackout within [from, to]
    if blackout_date_from or blackout_date_to:
        lo = blackout_date_from or '0000-01-01'
        hi = blackout_date_to or '9999-12-31'
        results = [
            r
            for r in results
            if not any(lo <= d <= hi for d in _parse_date_list(r.blackout_all_dates))
        ]

    if ltt_date_from or ltt_date_to:
        lo = ltt_date_from or '0000-01-01'
        hi = ltt_date_to or '9999-12-31'
        results = [
            r
            for r in results
            if not any(lo <= d <= hi for d in _parse_date_list(r.ltt_blackout_all_dates))
        ]

    return [ResortSummary(**r.model_dump()) for r in results]
