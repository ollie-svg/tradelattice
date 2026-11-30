# Golden landed-cost cases

`landed_cost.jsonl` is the parity file for the landed-cost reference computation
(`tradelattice.api.landed.compute`, ADR 0005). One JSON object per line:

| Field | Meaning |
|---|---|
| `name` | Unique case id |
| `note` | Why the case exists (optional) |
| `records` | A `RecordSet` as lists of envelope dicts: `tariff_lines`, `fx_rates`, `surtax_orders`, `prohibitions`, and optionally `surtax_remissions` (absent means none loaded). Self-contained; no connector output is needed |
| `request` | The `POST /landed-cost` body (`LandedCostIn`) |
| `jurisdiction` | The registered jurisdiction code passed to `compute()` |
| `today` | The date passed as `today`; `compute()` never reads a clock |
| `expect.status` | 200, or the status `compute()` raises as `Prohibited` (409) / `NotComputable` (its `status`) |
| `expect.body` | A subset of the response body (200: `LandedCostOut` fields; 409: the `Prohibited` payload; other: `{"reason": ...}`) |

Comparison rule (the same for every consumer): money fields — `duty`, `surtax`,
`surtax_if_fta_qualified`, `surtax_before_remission`, `total`, `total_if_fta_qualified`,
`total_if_remission_eligible`, `value_cad`, and `amount` /
`base_amount` inside `fees[]` and `taxes[]` — match within **0.01**; everything else matches
exactly. `tradelattice.golden.cases()` returns the cases; `tradelattice.golden.check(expected, actual)` is the
rule as code, so a consumer does not re-implement it. `tests/test_landed_pure.py::test_golden` is the
in-repo runner. The file ships as package data, so a `pip install` from a pinned commit or tag carries it.

Add a case whenever a verified number or a refusal is worth freezing. Never edit an expected
value to make a test pass without a release-note line saying which number changed and why.

## `not_computed` and `missing` (v0.3.2)

Every 200 body carries `not_computed`: named components a complete landed cost would include and this
result does not — the jurisdiction's `not_modelled` set in profile order, then `prohibition_check` when no
prohibition records are loaded, `surtax` when no surtax orders are loaded, and the tax names (`gst`) when
`include_taxes` is false. `missing` is the subset that is in scope and unavailable in this instance; when it
is non-empty, `total` and `total_if_fta_qualified` are `null`. Lists are compared element by element, in
order, by `check()`.

## Surtax remission

`remission_eligible` in the request is the importer's statement (true, false, or absent for unknown);
the calculator never infers it. Six cases freeze the behaviour: unknown eligibility reports both
outcomes and lists `remission_candidates`; true remits the surtax (and takes it out of the GST base);
false pays it; true with no remission that could apply, or with no remission records loaded, is a 422.
`surtax_remission` is named in `not_computed` only while the question is open. A consumer that does not
implement remission yet passes the earlier cases unchanged: none of them carries `surtax_remissions`.
