"""Overlay lookups that are independent of the database."""
from __future__ import annotations

from collections.abc import Iterable

PROHIBITED_MESSAGE = (
    "goods of this origin under this tariff prefix may not be entered; no landed cost is computed"
)


def prohibited(
    records: Iterable[dict], hs: str, origin: str, on: str, jurisdiction: str
) -> dict | None:
    """Return the 409 body for the longest-prefix prohibition in force, else None.

    A `prohibition` record matches when its envelope jurisdiction equals `jurisdiction`,
    origin matches, hs_prefix is a prefix of `hs`, and effective_from <= on and
    (effective_to is null or on < effective_to).
    """
    best: dict | None = None
    for rec in records:
        if rec.get("type") != "prohibition" or rec.get("jurisdiction") != jurisdiction:
            continue
        a = rec["attributes"]
        if a["origin_country"] != origin or not hs.startswith(a["hs_prefix"]):
            continue
        if not (a["effective_from"] <= on and (a.get("effective_to") is None or on < a["effective_to"])):
            continue
        if best is None or len(a["hs_prefix"]) > len(best["hs_prefix"]):
            best = a
    if best is None:
        return None
    return {
        "prohibited": True,
        "hs_code": hs,
        "origin_country": origin,
        "jurisdiction": jurisdiction,
        "list_id": best["list_id"],
        "authority": best.get("authority"),
        "effective_from": best["effective_from"],
        "effective_to": best.get("effective_to"),
        "source_url": best.get("source_url"),
        "message": PROHIBITED_MESSAGE,
    }


def remission_candidates(
    records: Iterable[dict], hs: str, origin: str, on: str, jurisdiction: str, instrument: str | None
) -> list[dict]:
    """`surtax_remission` records that could apply to a surtax on `hs` from `origin` on ISO date `on`.

    A record is a candidate when its envelope jurisdiction and origin match, its window holds
    (effective_from <= on, and on < effective_to unless null), its `surtax_instruments` include the
    surtax's `instrument` (either side absent means unspecified, which cannot rule the record out),
    and its tariff number relates to `hs`: a prefix of it ("covers"), or longer than it and starting
    with it ("narrower": the request is less specific than the record). `end_use` records carry no
    number and match on the rest. `end_use_limit` records are matched whatever the date and returned
    with `expired` set when `on` is on or after `effective_to`: a limit that has passed is the
    information. Order: listed, then end_use, then end_use_limit; within a kind, longest number first.
    """
    out: list[dict] = []
    for rec in records:
        if rec.get("type") != "surtax_remission" or rec.get("jurisdiction") != jurisdiction:
            continue
        a = rec["attributes"]
        if a["origin_country"] != origin:
            continue
        named = a.get("surtax_instruments")
        if instrument is not None and named and instrument not in named:
            continue
        prefix = a.get("hs_prefix")
        match: str | None = None
        if prefix is not None:
            if hs.startswith(prefix):
                match = "covers"
            elif prefix.startswith(hs):
                match = "narrower"
            else:
                continue
        elif a["kind"] != "end_use":
            continue
        end = a.get("effective_to")
        expired = end is not None and on >= end
        if a["effective_from"] > on or (expired and a["kind"] != "end_use_limit"):
            continue
        out.append({
            "list_id": a["list_id"], "kind": a["kind"], "schedule": a["schedule"], "item": a["item"],
            "hs_prefix": prefix, "hs_match": match, "goods": a.get("goods"),
            "importer_bn": a.get("importer_bn"), "conditions": a.get("conditions"),
            "effective_from": a["effective_from"], "effective_to": end, "expired": expired,
            "authority": a.get("authority"), "source_url": a.get("source_url"),
        })
    rank = {"listed": 0, "end_use": 1, "end_use_limit": 2}
    return sorted(out, key=lambda c: (rank[c["kind"]], -len(c["hs_prefix"] or "")))


def remission_label(c: dict) -> str:
    """Short citation for a candidate: 'Sch. 2 item 46.2' or 's. 3(1)'."""
    return f"s. {c['item']}" if c["schedule"] == "order" else f"Sch. {c['schedule']} item {c['item']}"
