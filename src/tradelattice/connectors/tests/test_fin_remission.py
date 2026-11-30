import os
from collections import Counter

import pytest

from tradelattice.connectors import cbsa_surtax
from tradelattice.connectors import fin_remission as fr
from tradelattice.connectors.fin_remission.parse import parse_remission_list_html
from tradelattice.spec.validate import validate_record

PAGE = """
<table id="unrelated"><tr><th>Column 1 - Tariff Classification Number</th></tr><tr><td>9999.99.99</td></tr></table>
<table id="schedule-2-table">
 <tr><th>Item</th><th>Column 1 - Tariff Classification Number</th><th>Column 2 - Goods</th></tr>
 <tr><td>2</td><td>1006.20.00.10</td><td>Long grain brown rice,&nbsp;husked</td></tr>
 <tr><td>36.71</td><td>7225.99.00.20<br>7225.99.00.90</td><td>(a) Coil;<br>(b) Sheet</td></tr>
 <tr><td>38.066</td><td></td><td>This item has been repealed as part of Version 1 of the Remission List</td></tr>
</table>
<table id="schedule-3-table">
 <tr><th>Item</th><th>Column 1 - Tariff Classification Number</th><th>Column 2 - Goods</th><th>Column 3 - Expiry date</th></tr>
 <tr><td>4</td><td>7211.29.00</td><td>(a) Strip; (b) Coil</td><td>March 13, 2026<br>March&nbsp;1,&nbsp;2027</td></tr>
</table>
<table id="schedule-4-1-table">
 <tr><th>Item</th><th>Column 1 - Business Number</th><th>Column 2 - Tariff Classification Number</th><th>Column 3 - Goods</th><th>Column 4 - Period</th><th>Column 5 - Conditions</th></tr>
 <tr><td>1</td><td>100086768RC0001</td><td>7208.26.00</td><td></td><td>From March 13, 2025 to December 31, 2027</td><td>Imported for sale to vehicle manufacturers</td></tr>
</table>
<table id="schedule-4-2-table">
 <tr><th>Item</th><th>Column 1 - Business Number</th><th>Column 2 - Tariff Classification Number</th><th>Column 3 - Goods</th><th>Column 4 - Expiry date</th><th>Column 5 - Conditions</th></tr>
 <tr><td>2</td><td>101811057</td><td>8418.10.20</td><td></td><td>October 4, 2027</td><td></td></tr>
</table>
<table id="schedule-5-table"><tr><th>Column 1 - Tariff Classification Number</th></tr><tr><td>8703.23.00.10</td></tr></table>
<table id="schedule-7-table">
 <tr><th>Item</th><th>Column 1 - Tariff Classification Number</th><th>Column 2 - Goods</th><th>Column 3 - Expiry date</th></tr>
 <tr><td>17</td><td>8716.39.30</td><td></td><td>December 1, 2026</td></tr>
</table>
"""


def _records(rows=None):
    return fr.records_from_rows(rows if rows is not None else parse_remission_list_html(PAGE),
                                list_id="t", origin_country="US", version_date="2026-11-03",
                                source_url="https://example.test/")


def _by(recs, schedule):
    return [r["attributes"] for r in recs if r["attributes"]["schedule"] == schedule]


def test_parse_reads_only_schedule_tables_and_splits_numbers():
    rows = parse_remission_list_html(PAGE)
    assert [(r["schedule"], r["item"], r["numbers"]) for r in rows] == [
        ("2", "2", ["1006.20.00.10"]),
        ("2", "36.71", ["7225.99.00.20", "7225.99.00.90"]),
        ("2", "38.066", []),
        ("3", "4", ["7211.29.00"]),
        ("4.1", "1", ["7208.26.00"]),
        ("4.2", "2", ["8418.10.20"]),
        ("5", "", ["8703.23.00.10"]),
        ("7", "17", ["8716.39.30"]),
    ]
    assert rows[0]["goods"] == "Long grain brown rice, husked"  # nbsp and line breaks flattened
    assert rows[4]["importer_bn"] == "100086768RC0001"


def test_parse_refuses_a_schedule_table_without_a_number_column():
    page = '<table id="schedule-9-table"><tr><th>Item</th><th>Goods</th></tr><tr><td>1</td><td>x</td></tr></table>'
    with pytest.raises(ValueError, match="no tariff classification number column"):
        parse_remission_list_html(page)


def test_records_windows_kinds_and_instruments():
    recs = _records()
    for rec in recs:
        assert validate_record(rec) == [], (rec["id"], validate_record(rec))
    assert len({r["id"] for r in recs}) == len(recs) == 8  # repealed row emits nothing; one row has two numbers
    rice = _by(recs, "2")[0]
    assert (rice["hs_prefix"], rice["kind"], rice["effective_from"], rice["effective_to"]) == (
        "1006200010", "listed", "2025-03-04", None)
    assert rice["authority"] == "SOR/2025-122 s. 4.1" and "importer_bn" not in rice
    # "imported before D": D is the exclusive end as printed. Two dates in one cell: the widest
    # window, with the printed text kept so the sub-item dates are not lost.
    timed = _by(recs, "3")[0]
    assert timed["effective_to"] == "2027-03-01"
    assert "March 13, 2026 March 1, 2027" in timed["conditions"]
    # "From A to B" is inclusive of B; effective_to is exclusive, so it is the day after.
    importer = _by(recs, "4.1")[0]
    assert (importer["effective_from"], importer["effective_to"]) == ("2025-03-13", "2028-01-01")
    assert importer["importer_bn"] == "100086768RC0001"
    assert importer["conditions"] == "Imported for sale to vehicle manufacturers"
    new = _by(recs, "4.2")[0]
    assert (new["effective_from"], new["effective_to"]) == ("2026-09-08", "2027-10-04")
    assert new["surtax_instruments"] == [fr.O_2026]
    assert _by(recs, "5")[0]["item"] == "1"  # no item column: the row position
    limit = _by(recs, "7")[0]
    assert (limit["kind"], limit["effective_to"]) == ("end_use_limit", "2026-12-01")


def test_an_unread_date_cell_is_an_error_not_a_guess():
    rows = parse_remission_list_html(PAGE)
    period = next(r for r in rows if r["schedule"] == "4.1")
    with pytest.raises(ValueError, match="unread period"):
        _records([{**period, "period": "Until further notice"}])
    expiry = next(r for r in rows if r["schedule"] == "3")
    with pytest.raises(ValueError, match="unread expiry"):
        _records([{**expiry, "expiry": "March 13, 2026 or when the quota is filled"}])
    with pytest.raises(ValueError, match="unknown schedule"):
        _records([{**expiry, "schedule": "8"}])


def test_sample_volume_validity_unique():
    recs = list(fr.fetch())
    assert len(recs) == 1316
    for rec in recs:
        assert validate_record(rec) == [], (rec["id"], validate_record(rec))
    assert len({r["id"] for r in recs}) == len(recs)
    by = Counter((r["attributes"]["kind"], r["attributes"]["schedule"]) for r in recs)
    assert by == {("listed", "1"): 21, ("listed", "2"): 303, ("listed", "3"): 18, ("listed", "4"): 203,
                  ("listed", "4.1"): 523, ("listed", "4.2"): 37, ("listed", "5"): 7, ("listed", "6"): 179,
                  ("end_use_limit", "7"): 18, ("end_use", "order"): 7}
    assert all(r["attributes"]["effective_to"] == "2025-09-01" for r in recs if r["attributes"]["schedule"] == "4")


def test_order_sections_carry_no_tariff_number_and_a_verification_date():
    sections = fr.order_sections()
    assert [s["attributes"]["item"] for s in sections] == ["1", "2", "3(1)", "3(1)", "3(2)", "3(2)", "3.1"]
    for s in sections:
        assert "hs_prefix" not in s["attributes"] and s["attributes"]["last_verified"]


def test_the_surtax_list_names_the_order_the_remissions_relieve():
    surtax = next(iter(cbsa_surtax.fetch()))
    assert surtax["attributes"]["instrument"] == fr.O_2026
    assert any(fr.O_2026 in r["attributes"]["surtax_instruments"] for r in fr.fetch())


def test_unknown_list_id():
    with pytest.raises(ValueError, match="unknown list id"):
        list(fr.fetch(list_id="nope"))


@pytest.mark.skipif(not os.environ.get("TRADELATTICE_LIVE"), reason="live test; set TRADELATTICE_LIVE=1")
def test_live_page_parses_and_validates():
    recs = list(fr.fetch(live=True))
    assert len(recs) > 1000
    for rec in recs:
        assert validate_record(rec) == []
