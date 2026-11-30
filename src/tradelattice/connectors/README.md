# connectors

Offline-first data connectors (ADR 0003). Each emits Envelope records validating against `src/tradelattice/spec/schemas`.

| Connector | Output | Sample |
|---|---|---|
| `cbsa_tariff` | `tariff_line` | `cbsa_tariff/sample/customs_tariff_sample.csv` |
| `canadabuys` | `tender` | `canadabuys/sample/tender_notices_sample.csv` |
| `statcan_trade` | `price_observation` | `statcan_trade/sample/cimt_imports_sample.csv` |
| `boc_fx` | `fx_rate` | `boc_fx/sample/fx_rates_daily_sample.json` |
| `cbsa_concordance` | `hs_concordance` | `cbsa_concordance/sample/*.xlsx` |
| `cbsa_surtax` | `surtax_order` | `cbsa_surtax/sample/*.json` |
| `fin_remission` | `surtax_remission` | `fin_remission/sample/*.json` |

```
python -m tradelattice.connectors.<name> --out records.jsonl [--since 2026-02-01] [--live]
```

`--live` raises `NotImplementedError` for all connectors except `cbsa_tariff`, `boc_fx`, `cbsa_concordance`, `cbsa_surtax` and `fin_remission`. Live sources:
- cbsa_tariff: live mode implemented (HTML chapter pages, T2026-2; `--live [--chapters 9,20]`), see https://www.cbsa-asfc.gc.ca/trade-commerce/tariff-tarif/2026/menu-eng.html
- boc_fx: live mode implemented (Bank of Canada Valet, `FX_RATES_DAILY`), see below
- cbsa_concordance: live mode implemented (yearly menu page -> xlsx workbooks), see below
- cbsa_surtax: live mode implemented (Finance Canada counter-tariff list page), see below
- fin_remission: live mode implemented (Finance Canada Remission List page), see below
- canadabuys: https://canadabuys.canada.ca/en/tender-opportunities
- statcan_trade: https://www150.statcan.gc.ca/

Sample data is illustrative, not authoritative. Shared helpers live in `_base.py`.

## boc_fx

Emits one `fx_rate` record per (date, currency) from the Bank of Canada Valet API (`FX_RATES_DAILY`, 24+ currencies to CAD). Ids are `boc_fx:<date>:<CUR>`; `attributes.rate` is the decimal string as published. Live fetch uses an explicit date window, never `recent=N`.

```
python -m tradelattice.connectors.boc_fx --out fx.jsonl --live [--since YYYY-MM-DD] [--start YYYY-MM-DD] [--end YYYY-MM-DD] [--currencies USD,EUR]
```

Default live window: the last 10 calendar days ending today (UTC). `--since` sets the start; `--start`/`--end` override. Without `--live` it reads the bundled 3-day sample.

CBSA valuation uses the BoC rate on the date of direct shipment, so consumers should pick the record whose `on` is the latest one <= that date.

## cbsa_concordance

Loads CBSA / Finance Canada concordance workbooks (xlsx) as `hs_concordance` records, one per (from, to) code pair. It accepts any CBSA concordance workbook: the 8-digit HS-cycle tables (`conc-8-finance-2022.xlsx`, old to new) and the yearly 10-digit within-year table (`conc-10-finance-2026.xlsx`, published new to obsolete and flipped to from=obsolete, to=new). The next HS edition is HS 2028, in force 2028-01-01; no HS 2027/2028 table is published yet.

```
python -m tradelattice.connectors.cbsa_concordance --out conc.jsonl [--live] [--year 2026] [--file conc-10-finance-2026.xlsx] [--from-edition T2021 --to-edition T2022] [--report]
```

- Without `--live` it reads both bundled workbooks (1,472 + 23 records; editions T2021 to T2022 and T2025 to T2026).
- `--live` fetches `https://www.cbsa-asfc.gc.ca/trade-commerce/tariff-tarif/<year>/menu-eng.html` (default: current UTC year), downloads the linked concordance workbooks and parses them. `--file` restricts to one filename.
- Editions default to `T<year-1>` to `T<year>` (assumes the January file supersedes the prior year's last edition). A `conc-8` file needs `--from-edition` and `--to-edition`, otherwise `ValueError`.
- Relations: `same` (equal codes, 1:1), `renumbered` (different codes, 1:1), `split` (source has several targets; wins over `merged` when both apply), `merged` (target has several sources, source has one target). `removed` is never produced: every row has both codes.
- `observed_at` is `<to_edition year>-01-01T00:00:00Z` (assumed edition start). `--report` prints counts by relation and by Finance change code (SC, WC, ...) to stderr; change codes are not stored in records.

## cbsa_surtax

Emits one `surtax_order` record per line of Finance Canada's counter-tariff (surtax) lists on US-origin goods. These are surtaxes under Customs Tariff s.53, applied in addition to the tariff rate, as a percentage of value for duty, by country of origin. Remission is a separate record type (`surtax_remission`, connector `fin_remission`): a record here shows the listed surtax, not necessarily what a given importer pays. Each record names the order that imposes it in `instrument`.

```
python -m tradelattice.connectors.cbsa_surtax --out surtax.jsonl [--live] [--list-id ID] [--url URL --list-id ID --effective-from YYYY-MM-DD] [--report]
```

- Without `--live` it emits every registered list's bundled sample (`LISTS` in `cbsa_surtax/__init__.py`; currently `finance-ca-counter-tariffs-2026-09-08`, 629 records: 50% x 413, 25% x 195, 15% x 21).
- `--live` fetches the registry URL for `--list-id` (default: all registered lists) and parses its single HTML table. `--url` fetches an explicit page and requires `--list-id` and `--effective-from` (optional `--effective-to`, `--origin-country`, default US).
- Ids are `cbsa_surtax:<list_id>:<hs_prefix>:<origin>`; `hs_prefix` is the 8-digit tariff item without dots; `pct` is a decimal string. `observed_at` is `effective_from` at T00:00:00Z (assumed; the page has no publication timestamp). No SOR number appears on the source page.
- `applicable(records, hs_code, origin_country, on)` returns the attributes in force (hs_prefix is a prefix of the code, origin matches, `effective_from <= on < effective_to` or null), longest prefix first. It is pure and is what landed-cost calls.
- `--report` prints counts by pct and by HS chapter to stderr.

## fin_remission

Emits `surtax_remission` records from two sources. The first is Finance Canada's Consolidated List of Remission on U.S. Surtaxes (the Remission List), version 1.0 dated 2026-11-03, incorporated by reference into the United States Surtax Remission Order (2025), SOR/2025-122, by SOR/2026-235: one record per schedule row and tariff classification number. The second is the Order's own end-use sections (1, 2, 3(1), 3(2), 3.1), which grant remission by the use the goods are imported for and name no tariff number; they ship as a hand-curated file with `last_verified` on every row.

```
python -m tradelattice.connectors.fin_remission --out remission.jsonl [--live] [--list-id ID] [--report]
```

- Without `--live` it emits the bundled list (`finance-ca-remission-list-v1`) and the end-use sections: 1,316 records (Schedule 1: 21, 2: 303, 3: 18, 4: 203, 4.1: 523, 4.2: 37, 5: 7, 6: 179, 7: 18 as `end_use_limit`, Order sections: 7 as `end_use`). `--live` fetches the Remission List page and parses its `schedule-N-table` tables; a schedule table without a tariff classification number column, or a date cell it cannot read, is an error, never a guess.
- A remission is never applied by the connector or inferred by the calculator. The records say which remissions could apply; eligibility is the `remission_eligible` input to `/landed-cost`.
- `surtax_instruments` names the surtax orders each schedule relieves (ss. 4 to 4.4 of the Order); `cbsa_surtax` records name theirs in `instrument`. The bundled surtax list is the United States Surtax Order (2026), so Schedules 5 and 6 (motor vehicles; steel and aluminum) never match it.
- Windows: `effective_to` is exclusive. "Imported before D" is D as printed; a Schedule 4.1 period "From A to B" is stored as A to the day after B; `effective_from` is 2025-03-04 where the Order sets no start (2026-09-08 for Schedule 4.2). A cell with more than one date (one per lettered sub-item) takes the widest window and keeps the printed text in `conditions`.
- `importer_bn` is the business number as printed in Schedules 4, 4.1 and 4.2. It is public law, published by the Department of Finance.
- Not modelled: paragraphs 4.3(b) and (c) (all-terrain vehicles, hearses), which name goods with no tariff number; conditions 5(c) and (d) (no other relief; claim within four years). Repealed rows emit nothing.
- Ids are `fin_remission:<list_id>:s<schedule>:r<row>:<hs_prefix>` and `fin_remission:sor-2025-122:<section id>`. `--report` prints counts by kind and schedule to stderr.

