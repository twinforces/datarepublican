# generate_address_reports.py

**What:** National DOT (and mixed-type) cluster HTML: address / colocator / zipcode / loose_colocator slices.

**Why:** Fun ranking is MCS-150 **physical** yards (`dot_carrier_phy`). Mail-drop mills (traffic school → CDL paperwork) never rank. `--include-mail` plus `--cluster-key` writes **one** page that counts mailing USDOTs without changing suite ranking. Heights misspellings unify on the colocator pin, not on a single canonical street string.

**How:**

```bash
python3 -u dot_reporting/generate_address_reports.py \
  --db-path /Volumes/Data/final/irs990.duckdb \
  --slice-by colocator --output-dir dot_reporting/reports/colocator_clusters

# one mail mill, isolated out dir so national index is not overwritten
python3 -u dot_reporting/generate_address_reports.py \
  --db-path /Volumes/Data/final/irs990.duckdb \
  --slice-by colocator --include-mail --cluster-key 'LL:33.9874:-117.8871' \
  --top-n 9999 --max-clusters 1 \
  --output-dir /tmp/champion-colima
```

`dot_policy.py` stays phy-only. Full ship path is `dot_reporting/regen_dot_sms.sh`.
