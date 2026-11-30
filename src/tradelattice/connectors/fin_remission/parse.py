"""Parse Finance Canada's Consolidated List of Remission on U.S. Surtaxes (HTML or bundled JSON).

The page carries one `<table id="schedule-N-table">` per schedule. A row is returned as a flat
dict of strings; nothing is interpreted here except splitting a cell that lists several tariff
classification numbers. Dates and periods are normalised in `records_from_rows`.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

_TABLE_ID = re.compile(r"^schedule-(\d+(?:-\d+)?)-table$")
_NUMBER = re.compile(r"\d{4}(?:\.\d{1,2}){1,3}")

#: Header keyword -> row key. Matched against the text after "Column N - ".
_COLUMNS = {
    "tariff classification number": "numbers",
    "goods": "goods",
    "business number": "importer_bn",
    "period": "period",
    "expiry date": "expiry",
    "conditions": "conditions",
    "item": "item",
}


class _Tables(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: dict[str, list[list[str]]] = {}
        self._schedule: str | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "table":
            m = _TABLE_ID.match(dict(attrs).get("id") or "")
            self._schedule = m.group(1).replace("-", ".") if m else None
            if self._schedule is not None:
                self.tables[self._schedule] = []
        elif self._schedule is None:
            return
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag in ("br", "p", "li", "div") and self._cell is not None:
            self._cell.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            self._schedule = None
        elif self._schedule is None:
            return
        elif tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append("".join(self._cell))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.tables[self._schedule].append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _text(cell: str) -> str:
    """One line of text: non-breaking spaces and runs of whitespace become single spaces."""
    return " ".join(cell.replace("\xa0", " ").split())


def _key(header: str) -> str | None:
    h = _text(header).lower()
    h = re.sub(r"^column \d+\s*-\s*", "", h)
    return _COLUMNS.get(h)


def parse_remission_list_html(html: str) -> list[dict]:
    """Rows of every schedule table, in page order.

    Each row: `schedule`, `row` (1-based position in its table), `item` ("" where the table has no
    item column), `numbers` (tariff classification numbers as printed, one per entry; empty when
    the cell holds none), and `goods`, `importer_bn`, `period`, `expiry`, `conditions` as
    single-line strings ("" when the column is absent or blank). Raises ValueError on a schedule
    table whose header has no tariff classification number column: an unrecognised layout is
    refused, never guessed.
    """
    p = _Tables()
    p.feed(html)
    out: list[dict] = []
    for schedule, rows in p.tables.items():
        if not rows:
            continue
        keys = [_key(h) for h in rows[0]]
        if "numbers" not in keys:
            raise ValueError(f"schedule {schedule}: no tariff classification number column in {rows[0]!r}")
        for n, cells in enumerate(rows[1:], start=1):
            if len(cells) != len(keys):
                raise ValueError(f"schedule {schedule} row {n}: {len(cells)} cells, header has {len(keys)}")
            row = {"schedule": schedule, "row": n, "item": "", "numbers": [], "goods": "",
                   "importer_bn": "", "period": "", "expiry": "", "conditions": ""}
            for key, cell in zip(keys, cells, strict=True):
                if key == "numbers":
                    row["numbers"] = _NUMBER.findall(cell)
                elif key is not None:
                    row[key] = _text(cell)
            out.append(row)
    return out


def rows_from_json(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))
