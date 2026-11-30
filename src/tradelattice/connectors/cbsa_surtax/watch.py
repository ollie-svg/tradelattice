"""Row-level change detection for Finance Canada's consolidated counter-tariff list.

`check()` fetches the consolidated page, parses every row of the current table, and
compares (tariff item, rate) pairs with the last recorded state. A changed row set is
the signal; the page's own dates (dcterms.modified, "List updated as of", "took effect
on") are recorded but never treated as a change on their own, because Finance Canada
bumps the modified date for editorial reasons (four times between 2026-09-23 and
2026-10-09 with an identical table).

The state file is small (one [item, rate] pair per row) so it can be committed.
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tradelattice.connectors.cbsa_surtax.parse import parse_consolidated_page

CONSOLIDATED_URL = (
    "https://www.canada.ca/en/department-finance/programs/international-trade-finance-policy/"
    "canadas-response-us-tariffs/complete-list-us-products-subject-to-counter-tariffs.html"
)
EXIT_CHANGED = 10
META_KEYS = ("modified", "issued", "list_updated", "current_effective")


def snapshot(html_text: str, *, url: str = CONSOLIDATED_URL) -> dict[str, Any]:
    """Parse a page into the comparable state record (no clock, no network)."""
    page = parse_consolidated_page(html_text)
    rows = sorted({(r["item"], r["rate"]) for r in page["rows"]})
    digest = hashlib.sha256(json.dumps(rows).encode()).hexdigest()
    return {
        "url": url,
        **{k: page[k] for k in META_KEYS},
        "row_count": len(rows),
        "rows_sha256": digest,
        "rows": [[item, rate] for item, rate in rows],
    }


def diff_rows(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """Added, removed and rate-changed items between two snapshots."""
    o = {item: rate for item, rate in (old or {}).get("rows", [])}
    n = {item: rate for item, rate in new["rows"]}
    return {
        "added": [[i, n[i]] for i in sorted(set(n) - set(o))],
        "removed": [[i, o[i]] for i in sorted(set(o) - set(n))],
        "changed": [[i, o[i], n[i]] for i in sorted(set(o) & set(n)) if o[i] != n[i]],
    }


def meta_changes(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, list]:
    old = old or {}
    return {k: [old.get(k), new[k]] for k in META_KEYS if old.get(k) != new[k]}


def render_markdown(old: dict[str, Any] | None, new: dict[str, Any], d: dict[str, Any],
                    meta: dict[str, list]) -> str:
    lines = [f"# Finance Canada counter-tariff list: row changes ({new['row_count']} items now)",
             "", f"Source: {new['url']}", ""]
    if meta:
        lines.append("Page dates: " + "; ".join(f"{k} {a} -> {b}" for k, (a, b) in meta.items()))
        lines.append("")
    for key, title in (("added", "Added"), ("removed", "Removed"), ("changed", "Rate changed")):
        items = d[key]
        lines.append(f"## {title} ({len(items)})")
        lines.append("")
        if not items:
            lines.append("none")
        elif key == "changed":
            lines.append("| Tariff item | old % | new % |")
            lines.append("|---|---|---|")
            lines.extend(f"| {i} | {a} | {b} |" for i, a, b in items)
        else:
            lines.append("| Tariff item | % |")
            lines.append("|---|---|")
            lines.extend(f"| {i} | {r} |" for i, r in items)
        lines.append("")
    lines.append("The current rows parsed from the page are the new baseline. Rows on the page "
                 "carry no effective date; `LISTS` in `cbsa_surtax/__init__.py` and the "
                 "bundled sample still need a human to assign the date and list id.")
    return "\n".join(lines) + "\n"


def _dumps(record: dict[str, Any]) -> str:
    """Indented JSON with one [item, rate] pair per line, so git diffs read row by row."""
    head = {k: v for k, v in record.items() if k != "rows"}
    body = json.dumps(head, indent=2)[:-2]  # drop the closing "\n}"
    rows = ",\n".join("    " + json.dumps(r) for r in record["rows"])
    return f"{body},\n  \"rows\": [\n{rows}\n  ]\n}}\n"


def check(state_path: Path, html_text: str, *, url: str = CONSOLIDATED_URL,
          markdown_path: Path | None = None, now: datetime | None = None) -> int:
    """Compare the page with the state file, rewrite the state, return 0 or EXIT_CHANGED.

    Exit 0: row set identical (page-date changes are reported on stdout but are not a
    change). Exit 10: rows added, removed or re-rated, or no prior state. Raises
    ValueError when the page parses to zero rows, so a broken page never becomes "all
    rows removed".
    """
    new = snapshot(html_text, url=url)
    if new["row_count"] == 0:
        raise ValueError(f"{url}: no tariff rows parsed; state not updated")
    old = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else None
    d = diff_rows(old, new)
    meta = meta_changes(old, new)
    stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {**new, "checked_at": stamp}
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(_dumps(record), encoding="utf-8")
    changed = old is None or any(d.values())
    if markdown_path is not None:
        markdown_path.write_text(render_markdown(old, new, d, meta), encoding="utf-8")
    if not changed:
        note = ("; page dates changed (editorial): " + ", ".join(
            f"{k} {a}->{b}" for k, (a, b) in meta.items())) if meta else ""
        print(f"unchanged {new['row_count']} rows{note}")
        return 0
    was = "no prior state" if old is None else f"was {old['row_count']}"
    print(f"changed: {new['row_count']} rows ({was}); added {len(d['added'])}, "
          f"removed {len(d['removed'])}, re-rated {len(d['changed'])}")
    return EXIT_CHANGED
