"""Reservation status parsing helpers."""

from __future__ import annotations

import argparse
import copy
import json
import logging
import re
from typing import Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from cache_blackout_reservations import fetch_blackout_reservations_html
from review_log import review

BASE_URL = "https://www.indyskipass.com"
DEFAULT_CACHE_PATH = "cache/blackout-dates-reservations.html"

RESERVATION_STATUS_REQUIRED = "Required"
RESERVATION_STATUS_OPTIONAL = "Optional"
RESERVATION_STATUS_NOT_REQUIRED = "Not Required"
# Required on some dates only. Set from resort pages; the central list has no such category.
RESERVATION_STATUS_SELECT_DATES = "Select Dates"

RESERVATION_NAME_MAP = {
    "Berkshire East": "Berkshire East Mountain Resort",
    "Catamount": "Catamount Mountain Resort",
    "Detroit Mountain Recreation Area": "Detroit Mountain",
    "Greek Peak": "Greek Peak Mountain Resort",
    "Blacktail Mountain Ski Area": "Blacktail Mountain Resort",
    "Hardwood Ski & Bike": "Hardwood Ski and Bike",
    "Smugglers' Notch": "Smugglers' Notch Resort",
}

# The 26/27 reservations page appends a state/province code: "Pats Peak, NH".
_STATE_SUFFIX = re.compile(r",\s*[A-Z]{2}$")

# Resort pages (#176)
_HEADING_TAGS = ("h2", "h3", "h4")
_SELECT_DATES = re.compile(r"\b(select|certain|some|weekends?|holidays?|dates?|days?)\b", re.I)
_OPTIONAL = re.compile(r"\b(not required|optional|recommended|encouraged|voluntary)\b", re.I)
_BOILERPLATE = re.compile(r"^(visit|click)\b.*\bbelow to make your reservation[.:]?$", re.I)
# Prose that sounds like a requirement but has no reservations heading to back it up.
_UNCLEAR_REQUIREMENT = re.compile(
    r"\brequir\w*\s+(advanced?\s+)?reservations?\b|\breservations?\s+(is|are|may be)\s+required\b",
    re.I,
)
_EMAIL_PLACEHOLDER = "the address on its Indy Pass page"

logger = logging.getLogger(__name__)


def _clean_text(value: str) -> str:
    return value.replace("\xa0", " ").strip()


def _normalize_url(href: Optional[str]) -> Optional[str]:
    if not href:
        return None
    return urljoin(BASE_URL, href)


def _parse_link_list(list_node) -> List[Dict[str, Optional[str]]]:
    if not list_node:
        return []
    items = []
    for li in list_node.find_all("li"):
        anchor = li.find("a")
        name = _clean_text(anchor.get_text(strip=True)) if anchor else _clean_text(li.text)
        url = _normalize_url(anchor["href"]) if anchor and anchor.has_attr("href") else None
        if name:
            items.append({"name": name, "url": url})
    return items


def parse_reservations_page(html_content: str) -> Dict[str, List[Dict[str, Optional[str]]]]:
    """Parse the reservations section from the blackout/reservations page."""
    soup = BeautifulSoup(html_content, "html.parser")

    reservations_heading = soup.find(
        lambda tag: tag.name in ("h2", "h3", "h4")
        and _clean_text(tag.get_text(strip=True)).lower() == "reservations"
    )
    if not reservations_heading:
        return {"required": [], "optional": []}

    required_list = reservations_heading.find_next("ul")

    optional_heading = reservations_heading.find_next(
        lambda tag: tag.name in ("h3", "h4")
        and "voluntary" in _clean_text(tag.get_text(strip=True)).lower()
    )
    optional_list = optional_heading.find_next("ul") if optional_heading else None

    return {
        "required": _parse_link_list(required_list),
        "optional": _parse_link_list(optional_list),
    }


def status_from_heading(heading: str) -> Optional[str]:
    """Reservation status stated by a resort page's "Reservations ..." heading, if any."""
    if _OPTIONAL.search(heading):
        return RESERVATION_STATUS_OPTIONAL
    if "required" in heading.lower():
        if _SELECT_DATES.search(heading):
            return RESERVATION_STATUS_SELECT_DATES
        return RESERVATION_STATUS_REQUIRED
    return None


def _note_lines(paragraph) -> List[str]:
    """Text of one paragraph, split at <br>, without buttons or obfuscated emails."""
    node = copy.copy(paragraph)
    for link in node.find_all("a", class_=re.compile(r"^button")):
        link.decompose()
    # Indy's host hides email addresses from non-browsers, leaving "[email protected]".
    for email in node.find_all(class_="__cf_email__"):
        email.replace_with(_EMAIL_PLACEHOLDER)
    # Source line breaks are only whitespace, so mark real ones with a character HTML can't hold.
    for br in node.find_all("br"):
        br.replace_with("\0")
    lines = (" ".join(line.split()) for line in node.get_text().split("\0"))
    return [line for line in lines if line and not _BOILERPLATE.match(line)]


def parse_page_reservations(soup) -> Dict[str, object]:
    """Reservation details from an individual resort page (#176).

    A status comes only from an explicit "Reservations ..." heading. Prose that sounds like
    a requirement is returned as `reservation_page_unclear` for a reviewer, not as a status.
    """
    result = {
        "reservation_page_status": None,
        "reservation_page_url": None,
        "reservation_page_notes": [],
        "reservation_page_unclear": None,
    }
    heading = soup.find(
        lambda tag: tag.name in _HEADING_TAGS
        and re.match(r"reservations?\b", _clean_text(tag.get_text()), re.I)
    )
    if heading:
        heading_text = " ".join(heading.get_text().split())
        block = []
        for sibling in heading.find_next_siblings():
            if sibling.name in _HEADING_TAGS:
                break
            block.append(sibling)

        notes = []
        for node in block:
            paragraphs = [node] if node.name == "p" else node.find_all(["p", "li"])
            for paragraph in paragraphs:
                notes.extend(_note_lines(paragraph))

        status = status_from_heading(heading_text)
        if status is None:
            result["reservation_page_unclear"] = ": ".join([heading_text, " ".join(notes)])
            return result

        links = [a for node in block for a in ([node] if node.name == "a" else node.find_all("a"))]
        buttons = [
            a["href"]
            for a in links
            if a.get("href", "").startswith("http")
            and any(c.startswith("button") for c in a.get("class", []))
        ]
        result["reservation_page_status"] = status
        result["reservation_page_url"] = buttons[0] if buttons else None
        result["reservation_page_notes"] = notes
        return result

    for paragraph in soup.find_all(["p", "li"]):
        text = " ".join(paragraph.get_text().split())
        if _UNCLEAR_REQUIREMENT.search(text):
            result["reservation_page_unclear"] = text
            break
    return result


def normalize_reservation_name(name: str) -> str:
    """Map reservation list names to resorts.csv names when needed."""
    name = _STATE_SUFFIX.sub("", name).strip()
    return RESERVATION_NAME_MAP.get(name, name)


def build_reservation_records(
    parsed_data: Dict[str, List[Dict[str, Optional[str]]]],
) -> List[Dict[str, Optional[str]]]:
    """Build reservation records with normalized resort names."""
    records: List[Dict[str, Optional[str]]] = []

    for entry in parsed_data.get("required", []):
        raw_name = entry.get("name")
        if not raw_name:
            continue
        records.append(
            {
                "name": normalize_reservation_name(raw_name),
                "reservation_status": RESERVATION_STATUS_REQUIRED,
                "reservation_url": entry.get("url"),
            }
        )

    for entry in parsed_data.get("optional", []):
        raw_name = entry.get("name")
        if not raw_name:
            continue
        name = normalize_reservation_name(raw_name)
        if any(record["name"] == name for record in records):
            continue
        records.append(
            {
                "name": name,
                "reservation_status": RESERVATION_STATUS_OPTIONAL,
                "reservation_url": entry.get("url"),
            }
        )

    return records


def build_reservation_map(
    parsed_data: Dict[str, List[Dict[str, Optional[str]]]],
) -> Dict[str, Dict[str, str]]:
    """Build a resort-name keyed map for merging into the resorts dataset."""
    reservation_map: Dict[str, Dict[str, Optional[str]]] = {}

    for entry in parsed_data.get("resorts", []):
        name = entry.get("name")
        if not name:
            continue
        reservation_map[name] = {
            "status": entry.get("reservation_status", RESERVATION_STATUS_NOT_REQUIRED),
            "url": entry.get("reservation_url"),
        }

    return reservation_map


def _text(value) -> Optional[str]:
    """A non-empty string, or None (missing extract fields arrive as NaN)."""
    return value if isinstance(value, str) and value else None


def _combine(name: str, central: Optional[Dict[str, str]], row) -> tuple:
    """(status, url, notes) for one resort. The central list wins; the page fills gaps."""
    page_status = _text(row.get("reservation_page_status"))
    page_url = _text(row.get("reservation_page_url"))
    page_notes = row.get("reservation_page_notes")
    page_notes = page_notes if isinstance(page_notes, list) else []
    unclear = _text(row.get("reservation_page_unclear"))

    if not central:
        if page_status:
            return page_status, page_url or "", page_notes
        if unclear:
            logger.warning(
                "%s: unclear reservation wording on its page: %s",
                name,
                unclear,
                extra=review("Unclear reservation wording on resort page", f"{name}: {unclear}"),
            )
        return RESERVATION_STATUS_NOT_REQUIRED, "", []

    status = central.get("status") or RESERVATION_STATUS_NOT_REQUIRED
    url = central.get("url") or ""
    if page_status and page_status != status:
        message = f"{name}: Indy's list says {status}, its page says {page_status}"
        logger.warning(
            message, extra=review("Reservation status conflict (kept Indy's list)", message)
        )
        # The page's notes and link describe a different policy, so leave them out.
        return status, url, []
    return status, url or page_url or "", page_notes


def merge_reservations_into_resorts(resorts_df, reservation_map: Dict[str, Dict[str, str]]):
    """Merge reservation info into `resorts_df` (by `name` column).

    `reservation_map` is Indy's central list. The `reservation_page_*` columns, from each
    resort's own page, fill in what the list doesn't cover. Adds:
      - reservation_status, reservation_url
      - reservation_notes (JSON list string): the resort page's wording
    """
    combined = [
        _combine(row["name"], reservation_map.get(row["name"]), row)
        for _, row in resorts_df.iterrows()
    ]
    resorts_df["reservation_status"] = [status for status, _, _ in combined]
    resorts_df["reservation_url"] = [url for _, url, _ in combined]
    resorts_df["reservation_notes"] = [
        json.dumps(notes, ensure_ascii=False) for _, _, notes in combined
    ]

    missing_in_resorts = sorted(set(reservation_map.keys()) - set(resorts_df["name"]))
    if missing_in_resorts:
        logger.warning("Reservation resorts missing from resorts_df:")
        for name in missing_in_resorts:
            logger.warning(
                "- %s", name, extra=review("Reservations page name not matched to any resort", name)
            )

    return resorts_df


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Parse Indy Pass reservation requirements.")
    parser.add_argument(
        "--read-mode",
        choices=["cache", "live"],
        default="cache",
        help="Use cached HTML or fetch live page (default: cache).",
    )
    parser.add_argument(
        "--cache-path",
        default=DEFAULT_CACHE_PATH,
        help="Path to cached blackout/reservations HTML.",
    )
    parser.add_argument(
        "--output-path",
        default="data/reservations_raw.json",
        help="Path to write parsed reservations JSON.",
    )
    args = parser.parse_args()

    html = fetch_blackout_reservations_html(
        read_mode=args.read_mode,
        cache_path=args.cache_path,
    )
    parsed = parse_reservations_page(html)
    records = build_reservation_records(parsed)
    with open(args.output_path, "w", encoding="utf-8") as json_file:
        json.dump({"resorts": records}, json_file, indent=2)
    required_count = sum(1 for record in records if record["reservation_status"] == "Required")
    optional_count = sum(1 for record in records if record["reservation_status"] == "Optional")
    logger.info(
        "Parsed %d required and %d optional reservations.",
        required_count,
        optional_count,
    )


if __name__ == "__main__":
    main()
