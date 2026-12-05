# address_canonicalize_processor.py

**What:** After FEC / 8872 ingest, turn empty-string Address fields into NULL, set a ZIP-grid `loose_colocator` on city+ZIP FEC rows, and run `Address.canonicalize_address` on streets that still lack a canonical (PAC org rows).

**Why:** FEC bulk COPY stored `colocator=''` on ~82M city+ZIP contributor/transaction/oppexp/candidate rows. A tight `LL:` pin would be a lie. `Zips` already has a centroid. PAC type-1 streets were inserted with no canonical, so `--step address` skipped them.

**How:**

```bash
python3 launch_overnight_address_canonicalize.py
# or: python3 -u address_canonicalize_processor.py --db-path /Volumes/Data/final/irs990.duckdb
```

`--step address` runs `run(streets_only=True)` first (FEC ZIP-grid is the overnight canonicalize). SQL dedup keeps `loose_colocator` through the Addresses table swap. New Geocoding rows require a street line; FEC city+ZIP still get `master_id` via LEFT JOIN. Data has no room for the swap (~125G extra); run address on `/Volumes/Insurrection/990data/irs990.duckdb` then ditto back. `python3 launch_overnight_address.py`.

`--streets-only` stamps missing `address_id` (`uuidv7()`) and canonicalizes streets without redoing the FEC ZIP pass. PAC type-1 ingest now inserts `address_id` (`irs_527_processor._copy_org_addresses`).

Does not copy the Insurrection replica. Tests: `test_address_canonicalize_processor.py`.
