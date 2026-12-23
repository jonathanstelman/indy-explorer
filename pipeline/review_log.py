"""Collect pipeline warnings that a data PR's reviewer must see (#136).

Some warnings mean data was silently dropped: a blackout sheet name that no longer
matches a resort applies its dates to nobody, and nothing fails. Those warnings are
tagged at the call site:

    logger.warning('- %s', name, extra=review('LTT sheet name not matched', name))

The log line is unchanged. collecting() gathers the tagged records, and prep writes
them to reports/pipeline_review.json, which validate_resorts.py puts in the PR body.
Untagged warnings (expected noise such as Peak Rankings' non-Indy resorts) are ignored.
"""

import json
import logging
import os
from contextlib import contextmanager
from typing import Dict, Iterator, List, Optional

REVIEW_ATTR = 'review'
REVIEW_ITEM_ATTR = 'review_item'
REVIEW_PATH = os.path.join('reports', 'pipeline_review.json')


def review(category: str, item: Optional[str] = None) -> Dict[str, Optional[str]]:
    """`extra=` for a logger call: tags the record for review under `category`.

    `item` is what the reviewer sees (e.g. the unmatched name); it defaults to the
    log message.
    """
    return {REVIEW_ATTR: category, REVIEW_ITEM_ATTR: item}


class _ReviewCollector(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.items: List[Dict[str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        category = getattr(record, REVIEW_ATTR, None)
        if category is None:
            return
        item = getattr(record, REVIEW_ITEM_ATTR, None) or record.getMessage()
        self.items.append({'category': category, 'item': item})


@contextmanager
def collecting() -> Iterator[List[Dict[str, str]]]:
    """Collect tagged warnings logged anywhere inside the block, in order."""
    collector = _ReviewCollector()
    root = logging.getLogger()
    root.addHandler(collector)
    try:
        yield collector.items
    finally:
        root.removeHandler(collector)


def write_review(items: List[Dict[str, str]], path: str = REVIEW_PATH) -> None:
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(items, f, indent=2, ensure_ascii=False)
        f.write('\n')
