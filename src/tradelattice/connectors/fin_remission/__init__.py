"""Finance Canada remission of U.S. surtaxes -> SurtaxRemission records.

Two sources, one record type:

* The **Consolidated List of Remission on U.S. Surtaxes** (the "Remission List"), version 1.0
  dated 2026-11-03, incorporated by reference into the United States Surtax Remission Order
  (2025), SOR/2025-122, by SOR/2026-235. One record per schedule row and tariff classification
  number (`kind` = `listed`; Schedule 7 rows are `end_use_limit`).
* The Order's own **end-use sections** (1, 2, 3(1), 3(2), 3.1), which grant remission by the
  use the goods are imported for and name no tariff number (`kind` = `end_use`). They are not
  on the Remission List page, so they ship as a hand-curated file with `last_verified` on
  every row (`sample/order-sections.json`); there is no live fetch for them.

A remission is never applied by this connector or inferred by the calculator: whether goods
conform to a description, who the importer is and what the goods are used for are facts about
an entry. The records say which remissions *could* apply; eligibility is an input.

Assumptions, stated because the source does not carry them as data:

* `effective_from` is 2025-03-04 (the day the first of the surtax orders took effect) where the
  Order sets no start; Schedule 4.2 starts 2026-09-08 (s. 5(a.3)(iii)); Schedule 4.1 rows use the
  first day of their period.
* `effective_to` is exclusive (spec-wide). "Imported before D" (Schedules 3, 4.2, 7; Schedule 4:
  2025-09-01) is D as printed. A Schedule 4.1 period "From A to B" is read as inclusive of B and
  stored as the day after B.
* A cell that prints more than one date or period (one per lettered sub-item of the goods
  description) cannot be aligned to the sub-items mechanically. The record takes the widest
  window, and the printed text is kept in `conditions`, so a candidate is never hidden; the
  description governs.
* Rows whose description reads "This item has been repealed" carry no tariff number and emit
  no record.
* Not modelled: paragraphs 4.3(b) and (c) (all-terrain vehicles, hearses), which name goods
  with no tariff number; conditions 5(c) and (d) (no other relief granted; claim within four
  years), which are facts about the claim.
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from tradelattice.connectors._base import Envelope, envelope, to_utc_iso
from tradelattice.connectors.fin_remission.parse import parse_remission_list_html, rows_from_json

NAME = "fin_remission"
SAMPLE_DIR = Path(__file__).parent / "sample"
USER_AGENT = "TradeLattice/0.1 (+https://tradelattice.ca)"
TIMEOUT_S = 30
RETRY_DELAY_S = 0.5

ORDER_URL = "https://laws.justice.gc.ca/eng/regulations/SOR-2025-122/FullText.html"
FIRST_SURTAX_DAY = "2025-03-04"

# Short identifiers of the surtax orders a remission relieves. A `surtax_order` record names the
# order that imposes it in `instrument`; a remission applies to a surtax when the two match.
O_2025_1 = "us-surtax-order-2025-1"
O_2026 = "us-surtax-order-2026"
O_STEEL_ALUMINUM = "us-surtax-order-steel-aluminum-2025"
O_MOTOR_VEHICLES = "us-surtax-order-motor-vehicles-2025"

LISTS: dict[str, dict[str, Any]] = {
    "finance-ca-remission-list-v1": {
        "url": "https://www.canada.ca/en/department-finance/programs/international-trade-finance-policy/"
               "canadas-tariff-responses/tariff-relief-canadian-importing-goods-us/"
               "consolidated-list-remission-on-us-surtaxes/version-1.html",
        "origin_country": "US",
        "version_date": "2026-11-03",
        "sample": "remission-list-v1.json",
    },
}

# Per schedule: the section of the Order that grants the remission, the surtax orders it names,
# the record kind, and the fixed window where the Order states one (ss. 4 to 4.4 and 5).
SCHEDULES: dict[str, dict[str, Any]] = {
    "1": {"section": "4", "instruments": [O_2025_1, O_2026]},
    "2": {"section": "4.1", "instruments": [O_2025_1, O_2026, O_STEEL_ALUMINUM]},
    "3": {"section": "4.1", "instruments": [O_2025_1, O_2026, O_STEEL_ALUMINUM]},
    "4": {"section": "4.2", "instruments": [O_2025_1, O_STEEL_ALUMINUM], "to": "2025-09-01"},
    "4.1": {"section": "4.21", "instruments": [O_2025_1, O_2026, O_STEEL_ALUMINUM]},
    "4.2": {"section": "4.22", "instruments": [O_2026], "from": "2026-09-08"},
    "5": {"section": "4.3(a)", "instruments": [O_MOTOR_VEHICLES]},
    "6": {"section": "4.4", "instruments": [O_STEEL_ALUMINUM]},
    "7": {"section": "5(b)", "instruments": [O_2025_1, O_2026, O_STEEL_ALUMINUM],
          "kind": "end_use_limit"},
}

_MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September",
     "October", "November", "December"], start=1)}
_NAMES = "|".join(_MONTHS)
_DATE = re.compile(rf"({_NAMES}) (\d{{1,2}}), (\d{{4}})")
_M = f"(?:{_NAMES})"
_PERIOD = re.compile(rf"From ({_M} \d{{1,2}}, \d{{4}}) (?:to|until) ({_M} \d{{1,2}}, \d{{4}})")
_LABELS = re.compile(r"\([a-z]\)|[;.,\s]")  # sub-item labels and separators left around dates


def _dates(text: str) -> list[date]:
    return [date(int(y), _MONTHS[m], int(d)) for m, d, y in _DATE.findall(text)]


def _window(row: dict, meta: dict) -> tuple[str, str | None, list[str]]:
    """(effective_from, effective_to, notes) for one row. Raises ValueError on an unread cell."""
    start: str = meta.get("from", FIRST_SURTAX_DAY)
    end: str | None = meta.get("to")
    notes: list[str] = []
    expiry, period = row.get("expiry", ""), row.get("period", "")
    if expiry:
        found = _dates(expiry)
        if not found or _LABELS.sub("", _DATE.sub("", expiry)):
            raise ValueError(f"schedule {row['schedule']} row {row['row']}: unread expiry {expiry!r}")
        end = max(found).isoformat()
        if len(found) > 1:
            notes.append(f"Expiry dates as printed, one per lettered sub-item: {expiry}")
    if period:
        spans = _PERIOD.findall(period)
        if not spans or _LABELS.sub("", _PERIOD.sub("", period)):
            raise ValueError(f"schedule {row['schedule']} row {row['row']}: unread period {period!r}")
        starts = [_dates(a)[0] for a, _ in spans]
        ends = [_dates(b)[0] for _, b in spans]
        start = min(starts).isoformat()
        end = (max(ends) + timedelta(days=1)).isoformat()  # "to B" is inclusive; effective_to is exclusive
        if len(spans) > 1:
            notes.append(f"Periods as printed, one per lettered sub-item: {period}")
    return start, end, notes


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                return resp.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 2:
                raise
        time.sleep(RETRY_DELAY_S)
    raise RuntimeError("unreachable")  # pragma: no cover


def records_from_rows(
    rows: Iterable[dict], *, list_id: str, origin_country: str, version_date: str, source_url: str,
) -> list[Envelope]:
    """SurtaxRemission envelopes for parsed Remission List rows. Repealed rows emit nothing."""
    observed = to_utc_iso(date.fromisoformat(version_date))
    out: list[Envelope] = []
    for r in rows:
        if not r["numbers"]:
            continue
        meta = SCHEDULES.get(r["schedule"])
        if meta is None:
            raise ValueError(f"unknown schedule {r['schedule']!r}; known: {sorted(SCHEDULES)}")
        start, end, notes = _window(r, meta)
        conditions = " ".join(x for x in [r.get("conditions", ""), *notes] if x)
        for number in r["numbers"]:
            prefix = re.sub(r"\D", "", number)
            attrs: dict[str, Any] = {
                "hs_prefix": prefix, "origin_country": origin_country, "list_id": list_id,
                "kind": meta.get("kind", "listed"), "schedule": r["schedule"],
                "item": r["item"] or str(r["row"]),
                "surtax_instruments": meta["instruments"],
                "effective_from": start, "effective_to": end,
                "authority": f"SOR/2025-122 s. {meta['section']}", "source_url": source_url,
            }
            for key in ("goods", "importer_bn"):
                if r.get(key):
                    attrs[key] = r[key]
            if conditions:
                attrs["conditions"] = conditions
            out.append(envelope(
                source=NAME, native_id=f"{list_id}:s{r['schedule']}:r{r['row']}:{prefix}",
                type_="surtax_remission", observed_at=observed, attributes=attrs))
    return out


def order_sections() -> list[Envelope]:
    """The Order's end-use sections as `end_use` records, from the hand-curated bundled file."""
    out: list[Envelope] = []
    for s in rows_from_json(SAMPLE_DIR / "order-sections.json"):
        attrs = {
            "origin_country": "US", "list_id": "sor-2025-122", "kind": "end_use",
            "schedule": "order", "item": s["section"], "goods": s["goods"],
            "surtax_instruments": s["instruments"],
            "effective_from": s["effective_from"], "effective_to": s["effective_to"],
            "authority": f"SOR/2025-122 s. {s['section']}", "source_url": ORDER_URL,
            "last_verified": s["last_verified"],
        }
        if s.get("conditions"):
            attrs["conditions"] = s["conditions"]
        out.append(envelope(
            source=NAME, native_id=f"sor-2025-122:{s['id']}", type_="surtax_remission",
            observed_at=to_utc_iso(date.fromisoformat(s["last_verified"])), attributes=attrs))
    return out


def fetch(since: datetime | None = None, live: bool = False, list_id: str | None = None) -> Iterator[Envelope]:
    """Yield SurtaxRemission envelopes. `since` is ignored (full snapshots).

    Sample mode emits the bundled Remission List version(s); live mode fetches the registered
    page(s). The Order's end-use sections are emitted in both modes from the bundled file.
    """
    ids = [list_id] if list_id else list(LISTS)
    unknown = [i for i in ids if i not in LISTS]
    if unknown:
        raise ValueError(f"unknown list id {unknown[0]!r}; known: {sorted(LISTS)}")
    for lid in ids:
        meta = LISTS[lid]
        if live:
            rows = parse_remission_list_html(_get(meta["url"]))
            if not rows:
                raise ValueError(f"{meta['url']}: no schedule tables parsed")
        else:
            rows = rows_from_json(SAMPLE_DIR / meta["sample"])
        yield from records_from_rows(rows, list_id=lid, origin_country=meta["origin_country"],
                                     version_date=meta["version_date"], source_url=meta["url"])
    yield from order_sections()
