"""cbsa_surtax: consolidated-page parsing, row-level change detection, the motor-vehicle list."""
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tradelattice.connectors.cbsa_surtax import LISTS, applicable, fetch, watch
from tradelattice.connectors.cbsa_surtax.__main__ import main as cli
from tradelattice.connectors.cbsa_surtax.parse import (
    parse_consolidated_page,
    parse_finance_list_html,
)

HEAD = ('<html><head><meta name="dcterms.issued" title="W3CDTF" content="2025-04-28"/>'
        '<meta name="dcterms.modified" title="W3CDTF" content="{modified}"/></head><body>'
        '<p>The current list took effect on <strong>September&nbsp;8,&nbsp;2026</strong>.</p>'
        '<p>List updated as of August 26, 2026</p>')
PREVIOUS = ('<table><thead><tr><th>Tariff item</th><th>Chapter</th><th>Heading</th>'
            '<th>Description</th><th>Effective date</th><th>Tariff rate</th></tr></thead><tbody>'
            '<tr><th scope="row">7206.10.00</th><td>Iron</td><td>Ingots</td><td>x</td>'
            '<td>2025-03-13</td><td>25%</td></tr></tbody></table></body></html>')


def page(rows: list[tuple[str, int]], modified: str = "2026-10-09") -> str:
    body = "".join(f'<tr><th scope="row" class="fnt-nrml">{i}</th><td>h</td><td>d</td>'
                   f'<td>{r}%</td></tr>' for i, r in rows)
    return (HEAD.format(modified=modified)
            + '<table id="tariff-list"><thead><tr><th>Tariff item</th><th>HS Heading</th>'
              '<th>Indicative description</th><th>Tariff rate</th></tr></thead>'
            + f"<tbody>{body}</tbody></table>" + PREVIOUS)


ROWS = [("0402.10.10", 50), ("8703.23.00", 25), ("9506.99.00", 50)]


def test_rate_with_percent_sign_and_six_column_tables_skipped():
    rows = parse_finance_list_html(page(ROWS))
    assert [(r["item"], r["rate"]) for r in rows] == ROWS  # 7206.10.00 (previous list) absent


def test_consolidated_page_dates():
    d = parse_consolidated_page(page(ROWS))
    assert (d["modified"], d["issued"], d["list_updated"], d["current_effective"]) == (
        "2026-10-09", "2025-04-28", "2026-08-26", "2026-09-08")


def test_check_first_run_then_unchanged_then_editorial_bump(tmp_path: Path, capsys):
    state = tmp_path / "state.json"
    now = datetime(2026, 11, 30, tzinfo=UTC)
    assert watch.check(state, page(ROWS), now=now) == watch.EXIT_CHANGED
    assert watch.check(state, page(ROWS), now=now) == 0
    # modified date moves, rows do not: exit 0, noted on stdout, state carries the new date
    assert watch.check(state, page(ROWS, modified="2026-12-01"), now=now) == 0
    assert "editorial" in capsys.readouterr().out
    rec = json.loads(state.read_text())
    assert rec["modified"] == "2026-12-01" and rec["row_count"] == 3
    assert rec["checked_at"] == "2026-11-30T00:00:00Z"


def test_check_reports_added_removed_rerated(tmp_path: Path):
    state, md = tmp_path / "state.json", tmp_path / "report.md"
    watch.check(state, page(ROWS))
    new = [("0402.10.10", 50), ("8703.23.00", 15), ("7210.11.00", 50)]
    assert watch.check(state, page(new), markdown_path=md) == watch.EXIT_CHANGED
    text = md.read_text()
    assert "| 7210.11.00 | 50 |" in text and "| 9506.99.00 | 50 |" in text
    assert "| 8703.23.00 | 25 | 15 |" in text
    assert watch.check(state, page(new)) == 0


def test_check_refuses_empty_page(tmp_path: Path):
    state = tmp_path / "state.json"
    watch.check(state, page(ROWS))
    with pytest.raises(ValueError):
        watch.check(state, HEAD.format(modified="2026-10-09") + PREVIOUS)
    assert json.loads(state.read_text())["row_count"] == 3  # untouched


def test_cli_check_offline(tmp_path: Path):
    html = tmp_path / "page.html"
    html.write_text(page(ROWS), encoding="utf-8")
    state = tmp_path / "s.json"
    assert cli(["check", "--state", str(state), "--html", str(html)]) == 10
    assert cli(["check", "--state", str(state), "--html", str(html)]) == 0


def test_bundled_state_matches_bundled_samples():
    """data/finance_surtax_state.json (the watch baseline) is the union of LISTS samples."""
    state = json.loads((Path(__file__).parent.parent / "data" / "finance_surtax_state.json").read_text())
    pairs = {(i, r) for i, r in state["rows"]}
    recs = list(fetch())
    sample = {(f"{a['hs_prefix'][:4]}.{a['hs_prefix'][4:6]}.{a['hs_prefix'][6:]}", int(a["pct"]))
              for a in (r["attributes"] for r in recs)}
    assert len(recs) == 648 and sample == pairs


def test_motor_vehicle_order_applies_with_content_basis():
    recs = list(fetch(list_id="finance-ca-motor-vehicles-2025-04-09"))
    assert len(recs) == 19 and set(LISTS) >= {"finance-ca-motor-vehicles-2025-04-09"}
    hits = applicable(recs, "8703.23.00.90", "US", "2026-11-30")
    assert len(hits) == 1
    assert hits[0]["basis"] == "non_fta_content_value" and hits[0]["pct"] == "25"
    assert applicable(recs, "8703.23.00.90", "US", "2025-04-08") == []
    # no overlap with the Sept 8 list, so landed-cost never sees surtax_ambiguous
    sept = list(fetch(list_id="finance-ca-counter-tariffs-2026-09-08"))
    assert not {r["attributes"]["hs_prefix"] for r in recs} & {r["attributes"]["hs_prefix"] for r in sept}
