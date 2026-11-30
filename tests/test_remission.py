"""Surtax remission: eligibility is an input; the records are evidence, never a decision."""
from datetime import date

import pytest

from tradelattice.api import jurisdictions
from tradelattice.api.landed import NotComputable, RecordSet, compute
from tradelattice.api.overlays import remission_candidates, remission_label
from tradelattice.api.schemas import LandedCostIn
from tradelattice.connectors import cbsa_surtax, fin_remission
from tradelattice.golden import cases

CA = jurisdictions.get("CA")
TODAY = date(2026, 11, 5)


def _case(name: str) -> dict:
    return next(c for c in cases() if c["name"] == name)


def _rem(**attrs) -> dict:
    a = {"origin_country": "US", "list_id": "l", "kind": "listed", "schedule": "2", "item": "1",
         "effective_from": "2025-03-04", "effective_to": None}
    a.update(attrs)
    return {"type": "surtax_remission", "jurisdiction": "CA", "attributes": a}


def _cands(recs, hs="7208360000", on="2026-11-04", instrument="us-surtax-order-2026"):
    return remission_candidates(recs, hs, "US", on, "CA", instrument)


def test_candidate_matching_by_number_origin_window_and_jurisdiction():
    recs = [
        _rem(hs_prefix="72083600", item="covers"),
        _rem(hs_prefix="720836000010", item="narrower"),
        _rem(hs_prefix="72083700", item="other number"),
        _rem(hs_prefix="7208", item="other origin", origin_country="MX"),
        _rem(hs_prefix="7208", item="not yet", effective_from="2026-11-05"),
        _rem(hs_prefix="7208", item="ended", effective_to="2026-11-04"),  # exclusive
        _rem(hs_prefix="7208", item="last day", effective_to="2026-11-05"),
        {**_rem(hs_prefix="7208", item="foreign"), "jurisdiction": "US"},
    ]
    got = {c["item"]: c["hs_match"] for c in _cands(recs)}
    assert got == {"covers": "covers", "narrower": "narrower", "last day": "covers"}


def test_instrument_filters_only_when_both_sides_name_one():
    recs = [
        _rem(hs_prefix="7208", item="named", surtax_instruments=["us-surtax-order-2026"]),
        _rem(hs_prefix="7208", item="other order", surtax_instruments=["us-surtax-order-steel-aluminum-2025"]),
        _rem(hs_prefix="7208", item="unspecified"),
    ]
    assert {c["item"] for c in _cands(recs)} == {"named", "unspecified"}
    assert {c["item"] for c in _cands(recs, instrument=None)} == {"named", "other order", "unspecified"}


def test_end_use_has_no_number_and_a_passed_limit_is_still_reported():
    recs = [
        _rem(kind="end_use", schedule="order", item="3(1)"),
        _rem(kind="end_use_limit", schedule="7", item="3", hs_prefix="7208", effective_to="2026-11-01"),
        _rem(kind="end_use_limit", schedule="7", item="4", hs_prefix="7208", effective_to="2027-02-01"),
        _rem(kind="listed", item="no number"),  # a listed row without a number cannot match
    ]
    got = _cands(recs)
    assert [(c["kind"], c["item"], c["expired"]) for c in got] == [
        ("end_use", "3(1)", False), ("end_use_limit", "3", True), ("end_use_limit", "4", False)]
    assert [remission_label(c) for c in got] == ["s. 3(1)", "Sch. 7 item 3", "Sch. 7 item 4"]


def _compute(name: str, **over):
    c = _case(name)
    req = LandedCostIn(**{**c["request"], **over})
    return compute(req, RecordSet(**c["records"]), CA, TODAY)


def test_unknown_eligibility_reports_both_outcomes_and_changes_no_number():
    plain = _compute("steel-us-cusma-10000usd")  # no remission records loaded
    out = _compute("remission-unknown-shows-both")
    assert (out.surtax, out.total, out.duty) == (plain.surtax, plain.total, plain.duty)
    assert out.total_if_remission_eligible == pytest.approx(out.total - out.surtax)
    assert "surtax_remission" in out.not_computed and "surtax_remission" in plain.not_computed
    assert plain.remission_candidates == [] and plain.total_if_remission_eligible is None
    assert any("remission eligibility unknown" in line for line in out.components)
    assert any("Sch. 7 item 3: end-use relief for goods of that description ended 2026-11-01" in line
               for line in out.components)


def test_stated_eligible_remits_and_says_on_what_basis():
    out = _compute("remission-unknown-shows-both", remission_eligible=True)
    assert (out.surtax, out.surtax_before_remission, out.surtax_pct) == (0.0, 6997.0, "50")
    assert out.total == 13994.0 and "surtax_remission" not in out.not_computed
    line = next(x for x in out.components if "remitted as stated" in x)
    assert "Sch. 4.1 item 1; s. 3(1)" in line
    assert [c.kind for c in out.remission_candidates] == ["listed", "end_use", "end_use_limit"]


def test_eligible_is_moot_when_no_surtax_applies():
    # French wine: no surtax order matches, so there is nothing to remit and nothing to refuse.
    c = _case("remission-unknown-shows-both")
    req = LandedCostIn(hs_code="2204.21.10", origin_country="FR", treatment="MFN",
                       declared_value={"amount": 200, "currency": "CAD"}, shipment_date="2026-11-04",
                       remission_eligible=True)
    out = compute(req, RecordSet(**c["records"]), CA, TODAY)
    assert out.surtax == 0.0 and out.surtax_before_remission is None
    assert "surtax_remission" not in out.not_computed and out.remission_candidates == []


def test_fta_exemption_is_applied_before_remission():
    c = _case("fta-unknown-shows-both")
    rem = _case("remission-unknown-shows-both")["records"]["surtax_remissions"]
    rs = RecordSet(**{**c["records"], "surtax_remissions": rem})
    qualified = compute(LandedCostIn(**{**c["request"], "fta_qualified": True, "remission_eligible": True}), rs, CA, TODAY)
    assert qualified.surtax == 0.0 and qualified.surtax_before_remission is None  # exempt, nothing remitted
    unknown = compute(LandedCostIn(**{**c["request"], "remission_eligible": True}), rs, CA, TODAY)
    assert unknown.surtax == 0.0 and unknown.surtax_if_fta_qualified == 0.0
    assert unknown.total == unknown.total_if_fta_qualified


def test_no_surtax_records_still_withholds_and_keeps_the_flag():
    c = _case("remission-unknown-shows-both")
    rs = RecordSet(**{**c["records"], "surtax_orders": []})
    out = compute(LandedCostIn(**c["request"]), rs, CA, TODAY)
    assert out.total is None and out.total_if_remission_eligible is None
    assert "surtax" in out.missing and "surtax_remission" in out.not_computed


def test_refusals_carry_reason_codes():
    with pytest.raises(NotComputable) as e:
        _compute("steel-us-cusma-10000usd", remission_eligible=True)
    assert (e.value.status, e.value.reason) == (422, "remission_not_loaded")
    with pytest.raises(NotComputable) as e:
        _compute("remission-stated-but-none-applies")
    assert (e.value.status, e.value.reason) == (422, "remission_not_applicable")


def test_bundled_lists_work_together_end_to_end():
    """The shipped surtax list and Remission List: US whey protein concentrate (0404.10.10), 50 %
    surtax; Schedule 2 item 1, an importer-specific Schedule 4.2 row and the end-use sections are
    candidates, and schedules that relieve other surtax orders are not."""
    surtax = list(cbsa_surtax.fetch())
    hit = next(a for a in (r["attributes"] for r in surtax) if a["hs_prefix"] == "04041010")
    assert (hit["pct"], hit["instrument"]) == ("50", "us-surtax-order-2026")
    line = {"id": "t", "type": "tariff_line", "source": "t", "observed_at": "2026-01-01T00:00:00Z",
            "jurisdiction": "CA", "attributes": {"hs_code": "04041010", "description": "Whey protein concentrate",
            "rates": [{"treatment": "UST", "rate": "Free"}], "effective_from": "2026-09-01", "effective_to": None}}
    rs = RecordSet(tariff_lines=[line], surtax_orders=surtax, surtax_remissions=list(fin_remission.fetch()))
    req = {"hs_code": "0404.10.10", "origin_country": "US", "treatment": "UST",
           "declared_value": {"amount": 1000, "currency": "CAD"}, "shipment_date": "2026-11-04"}
    unknown = compute(LandedCostIn(**req), rs, CA, TODAY)
    assert (unknown.surtax, unknown.total, unknown.total_if_remission_eligible) == (500.0, 1500.0, 1000.0)
    got = {(remission_label(c.model_dump()), c.hs_match) for c in unknown.remission_candidates}
    assert {("Sch. 2 item 1", "covers"), ("Sch. 4.2 item 12", "narrower"), ("s. 1", None), ("s. 2", None),
            ("s. 3(1)", None), ("s. 3(2)", None)} == got
    remitted = compute(LandedCostIn(**{**req, "remission_eligible": True}), rs, CA, TODAY)
    assert (remitted.surtax, remitted.surtax_before_remission, remitted.total) == (0.0, 500.0, 1000.0)


def test_share_of_the_surtax_list_with_a_listed_remission():
    """A count worth freezing: of the 629 surtaxed tariff items, 230 have a Remission List row (or a
    Schedule 7 limit) in force on 2026-11-30. Every one of the 629 has the end-use sections."""
    remissions = list(fin_remission.fetch())
    listed = end_use = 0
    for a in (r["attributes"] for r in cbsa_surtax.fetch()):
        c = remission_candidates(remissions, a["hs_prefix"], "US", "2026-11-30", "CA", a["instrument"])
        listed += any(x["kind"] != "end_use" for x in c)
        end_use += any(x["kind"] == "end_use" for x in c)
    assert (listed, end_use) == (230, 629)
