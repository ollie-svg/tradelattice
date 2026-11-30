# Connectors

A connector maps one public dataset into spec records. Each lives in `src/tradelattice/connectors/<name>/`.

| Connector | Source dataset | Emits | Sample | `--live` |
| --- | --- | --- | --- | --- |
| `cbsa_tariff` | CBSA Customs Tariff schedule | `tariff_line` | Bundled CSV | Not implemented |
| `canadabuys` | CanadaBuys open tender notices | `tender` | Bundled CSV | Not implemented |
| `statcan_trade` | Statistics Canada merchandise trade by HS6 | `price_observation` (unit value = value / quantity) | Bundled CSV | Not implemented |
| `boc_fx` | Bank of Canada Valet daily exchange rates | `fx_rate` | Bundled JSON | Implemented (default useful path) |
| `cbsa_concordance` | CBSA / Finance Canada HS concordance workbooks | `hs_concordance` | Bundled xlsx (two files) | Implemented |
| `cbsa_surtax` | Finance Canada counter-tariff lists (US-origin goods) | `surtax_order` | Bundled JSON | Implemented |
| `fin_remission` | Finance Canada Remission List and the Remission Order's end-use sections | `surtax_remission` | Bundled JSON | Implemented |

## Run a connector

```
python -m tradelattice.connectors.cbsa_tariff --out records.jsonl
python -m tradelattice.connectors.canadabuys --out tenders.jsonl --since 2026-01-01
```

Without `--live`, the connector reads its bundled sample and never touches the network. With `--live`, it raises `NotImplementedError` today and names the dataset URL to implement against. See [ADR 0003](adr/0003-connectors-offline-first.md).

## boc_fx

Emits one `fx_rate` per (date, currency) to CAD from the Bank of Canada Valet API (`FX_RATES_DAILY`). Live mode is the useful path; without `--live` it reads a bundled 3-day sample.

```
python -m tradelattice.connectors.boc_fx --out fx.jsonl --live --start 2026-10-27 --end 2026-11-03 --currencies USD,EUR
```

Window flags: by default the last 10 calendar days ending today (UTC). `--since` sets the start, `--start` and `--end` set the window explicitly, and `--currencies` filters. The connector always queries a date window, never `recent=N`, which returns stale data.

CBSA valuation uses the BoC rate on the date of direct shipment, so consumers pick the record with `on` <= that date (the latest such one).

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

## Edition tracking

A scheduled workflow (`.github/workflows/cbsa-edition-check.yml`, Mondays 14:00 UTC) checks the CBSA edition index for a new Customs Tariff edition. When one appears it fetches the new and previous revisions, diffs the rates, opens a GitHub issue with the report, and commits the updated state file. Full snapshots are not committed.

Run it by hand:

```
python -m tradelattice.connectors.cbsa_tariff editions --year 2026
python -m tradelattice.connectors.cbsa_tariff check --state data/cbsa_edition.json   # exit 10 = new edition
python -m tradelattice.connectors.cbsa_tariff diff old.jsonl new.jsonl --markdown
make edition-check
make edition-diff OLD=old.jsonl NEW=new.jsonl
```

The last-seen edition is stored in `data/cbsa_edition.json` (`name`, `revision`, `effective_from`, `checked_at`).

## Write a new connector

Create `src/tradelattice/connectors/<name>/` with an `__init__.py`, a `__main__.py` and a `sample/` folder. Expose one function:

```python
def fetch(since: datetime | None = None, live: bool = False) -> Iterator[Envelope]:
    ...
```

The contract:

- Yield Envelope-shaped dicts. Build them with `connectors._base.envelope(...)`.
- Without `live`, read only the bundled sample file.
- With `live`, either fetch real data or raise `live_not_implemented(NAME, LIVE_URL)`.
- Treat `since` as an optional lower bound. Ignore it if the source is a full snapshot.

The `__main__.py` calls `connectors._base.run_cli(NAME, fetch, None)`. That adds the `--out`, `--live` and `--since` flags.
