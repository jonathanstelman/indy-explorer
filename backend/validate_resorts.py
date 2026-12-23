"""
Pre-PR sanity check for the scheduled data pipeline (#77).

Run after pipeline.py regenerates data/resorts.csv, before a PR is opened. Exits
non-zero (aborting the workflow before a PR is opened) only on structural failures:
an empty CSV, an entirely missing expected column, or a raised Pydantic
ValidationError from load_resorts() (missing required field, malformed indy_page).

Out-of-range/malformed optional field values are handled by Resort's own soft
validators (see models.py) — they get logged and nulled rather than raised. This
script captures those warnings and reports them in the summary for human review,
without failing the job.

It also builds a "Needs review" section (#136), again without failing the job:
- warnings prep tagged for review (reports/pipeline_review.json, see
  pipeline/review_log.py), such as blackout sheet names that no longer match a resort;
- with --previous, changes against the data from before the run that often mean data
  was silently dropped or misread: a resort removed from the roster, blackout days
  falling to 0 or moving by BLACKOUT_JUMP_DAYS or more, lost Learn to Turn, a lost
  Peak Rankings score, or a changed state or country (a bad geocode).

Usage:
    poetry run python validate_resorts.py [--previous ../reports/resorts_before.csv]
"""

import argparse
import json
import logging
import os
import sys
from dataclasses import dataclass, field

import pandas as pd

from data import RESORTS_CSV, load_resorts
from models import Resort

REPORTS_DIR = os.path.join(os.path.dirname(__file__), '..', 'reports')
SUMMARY_PATH = os.path.join(REPORTS_DIR, 'validation_summary.md')
REVIEW_PATH = os.path.join(REPORTS_DIR, 'pipeline_review.json')

# A blackout count moving by this many days is worth a look: Jay Peak's LTT misread
# (22 -> 206, 2026-12) would be caught; ordinary sheet edits (22 -> 28) are not.
BLACKOUT_JUMP_DAYS = 30
_BLACKOUT_COUNTS = [
    ('blackout_count', 'lift-ticket blackout days'),
    ('ltt_blackout_count', 'Learn to Turn blackout days'),
]
# A full re-geocode can move a resort to the wrong state (King Pine: "Madison, NH, USA" ->
# Alabama, 2026-12). City names shift between geocodes too often to be worth a flag.
_LOCATION_FIELDS = ['state', 'country']


@dataclass
class ValidationResult:
    ok: bool
    resort_count: int = 0
    errors: list[str] = field(default_factory=list)
    nulled_warnings: list[str] = field(default_factory=list)
    review_items: list[dict] = field(default_factory=list)
    change_flags: list[str] = field(default_factory=list)


class _WarningCapture(logging.Handler):
    """Captures WARNING-level log records (soft-null notices) emitted by models.py."""

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def check_row_count(df: pd.DataFrame) -> str | None:
    if len(df) == 0:
        return 'data/resorts.csv has 0 rows — pipeline output looks empty or broken.'
    return None


def check_expected_columns(df: pd.DataFrame) -> str | None:
    missing = sorted(set(Resort.model_fields.keys()) - set(df.columns))
    if missing:
        return (
            f'data/resorts.csv is missing {len(missing)} expected column(s): '
            f'{", ".join(missing)}'
        )
    return None


def _is_true(value) -> bool:
    return str(value).strip().lower() == 'true'


def _count(value) -> int:
    return 0 if pd.isna(value) else int(value)


def compare_with_previous(previous: pd.DataFrame, current: pd.DataFrame) -> list[str]:
    """Changes since the previous resorts.csv that often mean data was dropped or misread.

    Rows are matched by resort_id. Added resorts aren't flagged (they're in the diff stat).
    """
    flags = []
    prev = previous.set_index('resort_id')
    curr = current.set_index('resort_id')

    for rid in prev.index.difference(curr.index):
        row = prev.loc[rid]
        flags.append(f'{row["name"]} ({row["location_name"]}): removed from the roster')

    for rid in prev.index.intersection(curr.index):
        old, new = prev.loc[rid], curr.loc[rid]
        name = new['name']
        for col, label in _BLACKOUT_COUNTS:
            if col not in prev.columns or col not in curr.columns:
                continue
            before, after = _count(old[col]), _count(new[col])
            if (before > 0 and after == 0) or abs(after - before) >= BLACKOUT_JUMP_DAYS:
                flags.append(f'{name}: {label} {before} → {after}')
        if _is_true(old.get('ltt_available')) and not _is_true(new.get('ltt_available')):
            flags.append(f'{name}: no longer offers Learn to Turn')
        if pd.notna(old.get('pr_total')) and pd.isna(new.get('pr_total')):
            flags.append(f'{name}: lost its Peak Rankings score')
        for col in _LOCATION_FIELDS:
            before, after = old.get(col), new.get(col)
            if pd.notna(before) and (pd.isna(after) or before != after):
                shown = '—' if pd.isna(after) else after
                flags.append(f'{name}: {col} {before} → {shown}')
    return flags


def load_review_items(path: str = REVIEW_PATH) -> list[dict]:
    """Warnings prep tagged for review; [] if the file doesn't exist."""
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def run_validation(
    previous_path: str | None = None, review_path: str = REVIEW_PATH
) -> ValidationResult:
    df = pd.read_csv(RESORTS_CSV, na_values=[''], keep_default_na=False)
    errors = [e for e in (check_row_count(df), check_expected_columns(df)) if e]

    handler = _WarningCapture()
    logger = logging.getLogger('models')
    logger.addHandler(handler)
    resorts = []
    try:
        resorts = load_resorts()
    except Exception as e:
        errors.append(f'load_resorts() raised {type(e).__name__}: {e}')
    finally:
        logger.removeHandler(handler)

    change_flags = []
    if previous_path:
        previous = pd.read_csv(previous_path, na_values=[''], keep_default_na=False)
        change_flags = compare_with_previous(previous, df)

    return ValidationResult(
        ok=not errors,
        resort_count=len(resorts),
        errors=errors,
        nulled_warnings=handler.messages,
        review_items=load_review_items(review_path),
        change_flags=change_flags,
    )


def render_summary(result: ValidationResult) -> str:
    lines = ['## Data Validation', '']
    if result.ok:
        lines.append(f'✅ {result.resort_count} resorts loaded successfully.')
    else:
        lines.append('❌ Validation failed:')
        for e in result.errors:
            lines.append(f'- {e}')

    if result.nulled_warnings:
        lines.append('')
        lines.append(
            f'⚠️ {len(result.nulled_warnings)} field(s) nulled (out of range or malformed) '
            'during load — review before merging:'
        )
        for w in result.nulled_warnings:
            lines.append(f'- {w}')

    if result.review_items or result.change_flags:
        lines += ['', '## Needs review', '']
        lines.append(
            '⚠️ These often mean data was silently dropped or misread. Check each one '
            'before merging.'
        )
        by_category: dict[str, list[str]] = {}
        for entry in result.review_items:
            by_category.setdefault(entry['category'], []).append(entry['item'])
        for category, items in by_category.items():
            lines += ['', f'**{category}**']
            lines += [f'- {item}' for item in items]
        if result.change_flags:
            lines += ['', '**Changes since the previous data**']
            lines += [f'- {flag}' for flag in result.change_flags]

    return '\n'.join(lines) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument(
        '--previous',
        help='resorts.csv from before the pipeline run, to flag suspicious changes',
    )
    args = parser.parse_args()
    result = run_validation(previous_path=args.previous)
    summary = render_summary(result)
    os.makedirs(REPORTS_DIR, exist_ok=True)
    with open(SUMMARY_PATH, 'w', encoding='utf-8') as f:
        f.write(summary)
    print(summary)
    return 0 if result.ok else 1


if __name__ == '__main__':
    sys.exit(main())
