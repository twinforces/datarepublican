# fec_processor.py

**What:** FEC **bulk** contribution and committee files into DuckDB (`fec_committees`, `fec_individual_contributions`, `fec_committee_transactions`, `fec_candidate_spendings`, `fec_operating_expenditures`) plus `Addresses` (`fec_*` types). The DuckDB table is `fec_candidate_spendings` (plural); `Addresses.address_type` for those rows is `fec_candidate_spending`.

**Why:** Campaign-finance streets sit next to 990 / SAM / PPP pins. Bulk zips from fec.gov, not the OpenFEC REST API. The api.data.gov key is unused here.

**Source:** [FEC bulk downloads](https://www.fec.gov/data/browse-data/?tab=bulk-data) (`https://www.fec.gov/files/bulk-downloads/{cycle}/{prefix}{yy}.zip`). Even-year cycles. Files: `cm`, `indiv`, `oth`, `pas2`, `oppexp`. A newer zip **replaces** that cycle’s rows (resume-append only when the zip is unchanged).

**How:**

```bash
# Zips + extracts on Insurrection; DuckDB on Data. Default cycles 2024,2026.
FEC_CYCLES=2024,2026 ./overnight_fec_run.sh

# Download only (no DuckDB). Safe while another ingest holds the DB.
FEC_CYCLES=2024,2026 ./overnight_fec_download.sh
# or: FEC_CYCLES=2024,2026 python3 -u fec_processor.py --download-only

# smoke
FEC_CYCLES=2026 python -u irs990processor.py --step fec --nostats -v
```

`FEC_DATA_DIR` defaults to `{final_dir}/cms_data/fec`. Overnight wrappers set `/Volumes/Insurrection/990data/cms_data/fec` because `indiv` unzipped is several times the zip (Data is tight). `FEC_CYCLES` empty → even years 2000–2026.

Reload (DELETE cycle then COPY) only when the zip is new **or** `.fec_ingested_{table}_{cycle}.json` does not match that zip’s size+mtime. A matching ingest marker **skips** the file, even if extract looks stale: `itcont.txt` is shared across cycles, so the other cycle’s zip would otherwise force a 29M replace. Extract uses a separate `.from_zip.json` so a failed promote does not re-unzip. Cycle drop of ≥500k rows **rewrites the keep-set** (`COPY` keep rows to Parquet, `DROP`, `read_parquet` back, recreate indexes). CSV sniffing treats quotes in names as unterminated fields. Addresses has no `report_year`; keep is `owner_id` → owner table. 50k indexed `DELETE` of 29M `fec_contributor` addresses was ~500k/hour. Below 500k rows still uses batched DELETE. A single 29M `DELETE` OOMs at 8GB. Overnight `DUCKDB_MEMORY_LIMIT` default is 12GB. Zip member mtimes are not used.

`expected_fields` must equal the FEC header column count (`cm` 15, `indiv` 21, `oth` 21, `pas2` 22, `oppexp` 25). The dangling-line fixer concatenates until `split("|")` reaches that count. **31 on `cm` glued three committees into one row** (~7k of 21k survived; ActBlue `C00401224` and Trump National Committee JFC `C00873893` were 3rd in their trios and never landed in `fec_committees`). **24 on `indiv` glued contribution pairs** (`itcont.fixed.txt` shows 40 pipes). After a layout fix the zip bytes are unchanged, so ingest markers still match: `FEC_FORCE_INGEST=1 FEC_ONLY=cm FEC_CYCLES=2024,2026` re-promotes committees. Do not run that while `geolocate_archive` holds Insurrection.

`read_csv` turns empty TSV cells into NULL. FEC `contributor_name` is `VARCHAR NOT NULL`; COPY uses `COALESCE(col, '')` so blank names insert. Address COPY left `colocator=''` on city+ZIP rows (`fec_contributor`, `fec_committee_transaction`, `fec_operating_expenditure`, `fec_candidate_spending`). `address_canonicalize_processor` NULLs those empties and sets `loose_colocator` from `Zips` (0.5° grid). `fec_committee` has a street and goes through `Address.canonicalize_address`. Street-less FEC rows stay out of `--step address` geocoding (`STREET_GEOCODING_WHERE`). Overnight: `python3 launch_overnight_address_canonicalize.py`.

ActBlue (`C00401224`) is ~16M of `fec_contributor`. `geolocate_archive` colocator fill joins those rows through `fec_individual_contributions` and UPDATEs by 2-digit ZIP prefix (`zip_prefix_batches`), then the rest of the FEC city+ZIP types the same way. A single-type UPDATE of ActBlue OOMs at 10GB and can leave a dirty WAL.

macOS has no `setsid` binary. Launch with `python3 launch_overnight_fec.py` (double-fork + `os.setsid()`). Do not ingest while USASpending (or any other `irs990processor`) holds `/Volumes/Data/final/irs990.duckdb`.
