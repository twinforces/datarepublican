# RECENTGOALS.md — 990tools

Active scratchpad (What / Why / How + hashes). Older detail lives in CHANGELOG.md.

---

## 2026-12-05: DOT SMS regen + PAC street geocode chain

**What:** Full `regen_dot_sms.sh` on Data (phy-only suites). Parallel Insurrection chain: `--step address` (31,543 `fec_committee` streets with `geocoding_id` NULL) → census → Photon/maps.co/OpenCage → Grok. Fun wrap after `failed=0`; re-stamp Champion `--include-mail` page.

**Why:** Code for phy/mail cards, blanks officers, and 1-USDOT Detail pages is not in the live HTML yet. `grok_pending` is 0; Grok has nothing to chew until those PAC streets become Geocoding rows. 131.9M other `geocoding_id` NULL rows are ZIP-grid FEC (no street) — leave them.

**How:** DOT pid **93789**, log `dot_reporting/regen_dot_sms_20261205_093211.log`. Grok-chain pid **93825**, log `overnight_address_then_grok_20261205_093213.log`. DB split: Data read-only regen, Insurrection writes. Ditto after Grok. Hashes: `1d22f685` feat(fec), `049c7c1f` feat(dot), `01f51e56` feat(address).

## 2026-12-04: oth/pas2/oppexp layout reload + ZIP-grid

**What:** Force-reloaded `oth`/`pas2`/`oppexp` 2024+2026 (21/22/25 fields). Then ZIP-grid `loose_colocator` on city+ZIP FEC rows. Ditto Insurrection→Data.

**Why:** `oth` 20 and `oppexp` 23 misaligned trailing columns. Indiv reload had left ~97M contributors without ZIP-grid.

**How:** `FEC_ONLY=oth,pas2,oppexp FEC_FORCE_INGEST=1 FEC_CYCLES=2024,2026` wrapper 55929, success 23:43 2026-12-04, 68,219,751 rows promoted. Canonicalize wrapper 20119: `zip_loose=131,601,197`. Warehouse 29,043,085 committee txns / 955,956 pas2 / 4,126,796 oppexp / 131,631,193 `loose_colocator`. Copy 84672, sizes 157,328,879,616.

## 2026-12-03: Champion mail mill page (`--include-mail`)

**What:** `--cluster-key` + `--include-mail` on `generate_address_reports.py`. Cards split DOT physical 2 / mailing 676. Phy/mail column. Live Fun colocator pin `LL:33.9874:-117.8871`.

**Why:** Phy-only ranking hid the traffic-school mill. Address slice splits Heights misspellings; colocator already unifies 18 canons.

**How:** Isolated out dir `/tmp/champion-colima`, inject, scoped rsync. Default suite ranking stays phy-only.

---

## 2026-12-02: FEC keep-set rewrite uses Parquet

**What:** `_rewrite_keep` COPY keep rows as Parquet (ZSTD), not TSV.gz.

**Why:** 2026 Addresses rewrite failed at COPY FROM: CSV sniff set `quote="` and died on unterminated quotes in names (`B & P TOWING` / `""` empty cells). UUID columns sniffed as VARCHAR.

**How:** `FORMAT PARQUET`. Tests: `test_rewrite_keep_clears_cycle`, `test_rewrite_keep_survives_quotes_in_name`. Relaunch 2026 indiv after the failed pid 16285.

## 2026-12-01: FEC cycle drop via keep-set rewrite

**What:** `_delete_cycle` COPY-keep ≥500k rows (Addresses + owner table) instead of 50k ART DELETEs. 2026 `indiv` restart after the live 2024 COPY.

**Why:** 2024 address DELETE was ~500k/hour (2 days). Addresses has no `report_year` — grep for the year would hit dates.

**How:** `fec_processor._rewrite_keep`. 2024 COPY finished; 2026 relaunch: `FEC_ONLY=indiv FEC_FORCE_INGEST=1 FEC_CYCLES=2026`. Tests: `test_rewrite_keep_clears_cycle`.

---

## 2026-11-27: FEC cm/indiv expected_fields (reload after archive)

**What:** `cm` expected_fields 31→15, `indiv` 24→21, `oth` 20→21, `oppexp` 23→25. `FEC_ONLY` + `FEC_FORCE_INGEST=1` to re-promote when the zip did not change.

**Why:** Line fixer glued 3 committee rows into 1; ActBlue and Trump National JFC never reached `fec_committees`. `indiv` glued pairs the same way.

**How:** After `geolocate_archive` finishes: `FEC_ONLY=cm FEC_FORCE_INGEST=1 FEC_CYCLES=2024,2026` on Insurrection, then copy to Data. Full `indiv` reload is a separate overnight. Tests: `test_fec_processor.py`.

---

## 2026-11-27: ActBlue / FEC colocator fill by ZIP prefix

**What:** `geolocate_archive` / `finalize_colocators_from_geocoding` fills `fec_contributor` ActBlue (`C00401224`) by 2-digit ZIP first, then other FEC city+ZIP types the same way. Lat/lon + `loose_colocator` uses the same batches.

**Why:** One `UPDATE` of ~16M ActBlue (and ~48M `fec_contributor`) OOMs at 10GB, invalidates DuckDB, and a dirty WAL SIGSEGVs on reopen.

**How:** `geolocate_prev_processor._fill_addresses_colocator_type`. Tests: `test_geolocate_actblue_zip_fill.py`.

---

## 2026-11-27: Grok miss pattern pack v1.4

**What:** Expand `geocoding_patterns.json` for PO Box typos, available on request, Collections Center, %/Attention, advancement offices, chapter labels, placeholder streets. Safe preprocess list includes `university_internal`. Re-run `preprocess_grok_pending.py --grok-failures`.

**Why:** 157 classified Grok misses this batch; preprocess had only caught 2.

**How:** `python3 -u preprocess_grok_pending.py --grok-failures --db-path /Volumes/Insurrection/990data/irs990.duckdb --batch-size 400`. Tests: `test_geocoding_pattern_pack_v14.py`.

---

## 2026-11-23: FEC ZIP loose_colocator + PAC canonicalize

**What:** Null empty Address VARCHAR cells. FEC city+ZIP rows get `loose_colocator` from `Zips`. PAC streets (and other street rows with no canonical) run `Address.canonicalize_address`. `--step address` geocoding requires a street line.

**Why:** FEC COPY left `colocator=''` on ~82M partials; PAC org streets had no canonical. Tight geocoding those FEC rows would fake a pin.

**How:** `address_canonicalize_processor.py`. Overnight `python3 launch_overnight_address_canonicalize.py`. Tests `test_address_canonicalize_processor.py`.

---

## 2026-11-20: Show Don't Tell extra money kinds + recursive extract

**What:** Loader keeps `contract` / `dpa` / `seed` / `acquisition` / `prime_contract` as money flows. Extract gist tells Grok to run its own research prompts (two rounds) before JSON.

**Why:** Grok JSON failed with `kind "contract" is not grant|partner`. Grok already wrote follow-up research prompts and stopped; the user had to paste them back.

**How:** `normalizeEdgeKind` / `isPartnerKind`. Gist + `extract-prompt.txt` recursive section. Branch hash `9afcb2af`. Squash-merged DataRepublican PR 78 as `3a62b5af`.

---

## 2026-11-19: Show Don't Tell hide controls + inspect-open editor

**What:** Green **Hide Controls / Show Controls** drops `#sb-controls`. Inspect (or Alt) on a node or grant sets `editorOpen` so a hidden editor comes back.

**Why:** Canvas overlay sits on the graph in screenshots. Inspect selected a node while the panel stayed `data-editor=off`.

**How:** `controlsOpen` + `#sb[data-controls]`. `clickNode` inspect and `clickEdge` inspect open the editor. Expand/focus/zoom/hide do not. Branch hash `4068f5b0`. Squash-merged DataRepublican PR 77 as `f3e38753`.

---

## 2026-11-15: Show Don't Tell node and flow hovers

**What:** Instant `#sb-graph-tip` on diagram nodes and flows (name, EIN, dollars, partner label). Follows the pointer.

**Why:** Native SVG `<title>` waits a second and sits on a path’s huge bbox. `#sb-canvas` is `isolation: isolate`, so a tip inside the canvas clips.

**How:** `GraphNode.toolTipText` / `GraphEdge.toolTipText`. Hit stroke matches flow width. On `body`, `--dr-z-popover`. Hash: `57a89bda` on `feat/sankeybuilder`.

---

## 2026-11-15: Show Don't Tell table rows + implied USG

**What:** Table **Add row** (`addEmptyNode` / `addEmptyEdge`). First **Gov $** amount synthesizes `us-gov` and a grant; later edits update that grant. Unhides the implied node.

**Why:** Spreadsheet authors start from empty cells. Gov $ on an existing org used to write `govFunds` and stop, so the diagram never grew a USG node until a full reload.

**How:** `upsertNode` always `parseDocument`s so `ensureGovForFunds` runs on update. Pair: `docs/sankeybuilder.md`. Tests: vitest + Playwright `table Add row and Gov $`. Hash: `41faeaa2` on `feat/sankeybuilder` (off `upstream/master`, not `moredata`).

---

## 2026-11-10: Show Don't Tell (`/sankeybuilder/`)

**What:** Author-drawn Sankey on datarepublican. Orgs/people/gov, grants vs partners, IndexedDB, JSON/gist/`#d=`, Grok extract prompt. MVVM. Not the 990 warehouse.

**Why:** Accounting threads on X are tables. Leigh and Samantar's readers need a picture they can share. Browse already draws the money; this page lets a human type the story.

**How:** `/sankeybuilder/` (Jekyll). Extract from Post: gist `twinforces/706b11ec77740c11a1f258fc9d5030db` + post URL → grok.com compose link. Snapshot: `sankeybuilder/extract-prompt.txt`. Diagram click-to-edit flows; Table is TanStack; browse-like 32px palette + inspector. Fixtures via `?url=`. Reader docs: `/sankeybuilder/help/`, `/sankeybuilder/share/`, `/sankeybuilder/extract/`. Pair: `docs/sankeybuilder.md`. Vitest: `sankeybuilder/test/`. Hash: `41faeaa2` on `feat/sankeybuilder`.

---

## 2026-11-10: sidecars on --step all

**What:** `cms_puf`, `cms_clia_pfs`, `building_footprints`, `usaspending_text`, `cms_puf_hours`, `cms_puf_score`, `cms_puf_watch` are `PIPELINE_STEPS`. PUF downloads in `CmsPufProcessor.run()`.

**Why:** `--step all` must rebuild the warehouse from scratch, including utilization hours and the watch list.

**How:** `python -u irs990processor.py --step cms_puf` (etc.). Hours after `geolocate_archive`. Test: `test_pipeline_steps.py`. Hash: `52501cac`.

---

## 2026-11-05: CMS PUF watch gallery

**What:** `cms_reporting/generate_watch_gallery.py` → `dot_reporting/reports/cms_puf_watch/` (25 mill pins, 1,242 solo, one detail page per pin). Fun extra `cms_puf_watch`. Master index featured row.

**Why:** A table is not a queue a human will click. Same shape as DOT Rogues, with “not a fraud determination” on every page.

**How:** `python3 -u cms_reporting/generate_watch_gallery.py`. Wrap: `python3 scripts/build_site.py --copy-focus cms_puf_watch --force-copy` from grumpytechbro.com. Doc: `docs/generate_watch_gallery.md`. Hash: `c2899e50`.

---

## 2026-11-05: CMS PUF watch list

**What:** `cms_puf_npi_score` 1,197,445 NPIs. `watch=1,338` (solo 1,242, mill 198 at 25 cells). Raw 5,816-hour queue → 1,531 still watch. Paley/Kvitle off the list. SC House Calls is the top mill. Zero LEIE overlap.

**Why:** Hours at a house pin is not fraud. Facility rounding, therapy units, and hospital campuses have to drop out before a human reads the queue.

**How:** `python3 -u cms_puf_score_processor.py`. Doc: `docs/cms_puf_score.md`. Tests: `test_cms_puf_score.py`. Hash: `c2899e50`.

---

## 2026-11-05: CMS PUF implied hours

**What:** Wrapper **39329**, 13:04. `cms_puf_service_hours` 9,781,673 (9,236,202 timed). `cms_puf_npi_hours` 1,207,473. Building join: 7,475 exact / 434,429 within ±3 cells. 5,816 individuals with >2080h and max nearby sqft <4000 (labs/pathology excluded).

**Why:** PUF units × 99213=30 min is the conversion. Hours are a lower bound (≤10-bene lines omitted). Labs sit at the top of a raw sort.

**How:** `python3 launch_overnight_cms_puf_hours.py`. Doc: `docs/cms_puf_hours.md`. Test: `test_cms_puf_hours.py`. Hash: `897d9d8b`.

---

## 2026-11-05: building footprint area v2 (FlipCoordinates)

**What:** Wrapper **97867**, 13:20. 130,099,920 buildings, 0 bad `area_sqft`. CA/TX median ~2,210 sqft. Allcare exact cell empty; nearest 6,539 sqft (v1 was 953).

**Why:** v1 treated longitude as latitude.

**How:** `INGEST_VERSION=2`, `--no-download`. Doc: `docs/building_footprints.md`. Hash: `0839098f`.

---

## 2026-11-04: USASpending award text + FTS

**What:** Descriptions / PSC / CFDA titles → `usaspending_award_text` + DuckDB FTS. Wrapper **50770**, 18:46. 51,082,389 awards (26.6M contract / 24.5M assistance), all with description. Slim actions still 63,616,013 with no description column.

**Why:** Keyword search over federal awards. Postgres dump stays parked.

**How:** `python3 launch_overnight_usaspending_text.py`. Doc: `docs/usaspending_text.md`. Test: `test_usaspending_text.py`. First merge (**46442**) OOM'd; 32 hash partitions fixed it. Hash: `e2149ece`.

---

## 2026-11-04: CMS CLIA + PFS work RVU/time

**What:** POS Clinical Laboratories Q3 2026 + PPRRVU work RVUs + CY 2026 physician work-time into `/Volumes/Data/final/irs990.duckdb`. Wrapper **14844**, 15:33. `cms_clia` 686,058 (TN 16,001); `cms_pfs_rvu` 19,226; `cms_pfs_work_time` 9,725. 99213 = 1.3 work RVU / 30 minutes.

**Why:** PUF volume × CMS minutes/RVU is the conversion a reasonableness grade needs. CLIA is the lab roster; it has no NPI (`PRVDR_NUM` is the CLIA id).

**How:** `python3 launch_overnight_cms_clia_pfs.py`. Doc: `docs/cms_clia_pfs.md`. Test: `test_cms_clia_pfs.py`. Hash: `c3f8fd3b`.

---

## 2026-11-04: Microsoft building footprints sidecar

**What:** US v2 GeoJSON into `/Volumes/Insurrection/990data/buildings.duckdb`. Wrapper **10619**, 17:01. `building_footprints` 130,099,920 (51 states); `building_colocator` 129,303,024. Sidecar 22G.

**Why:** Pin area (house vs hospital plate) without a geocoder. Photon/Docker is off.

**How:** `python3 launch_overnight_building_footprints.py`. Doc: `docs/building_footprints.md`. Exact Allcare cell is empty; nearest building 953 sqft one cell east. Area NaN for CA/TX and several western states (`ST_Area_Spheroid`); centroids still there. Item 3 (USASpending descriptions) is unblocked. Hash: `7549fa11`.

---

## 2026-11-03: Hugging Face full discovery dump

**What:** Every public DuckDB table on `piercewetter3/irs-990-parsed` (wrapper **86819**, 13:36, 48/48). README/manifest rewritten. Overnight default is discovery.

**Why:** House rule: the Hub is the public warehouse. The 07:00 run was `--tables` for the new ingest only; SAM, FMCSA SMS, and census TSV were the gaps.

**How:** `python3 launch_overnight_hf.py`. `--out` on Insurrection. Raw/ops stay skipped (`medicare_raw_spending`, `Zips_raw`, `fec_raw_committees`, pipeline scratch). Doc: `docs/upload_to_hf.md`.

---

## 2026-11-03: Hugging Face new tables + Insurrection DuckDB copy

**What:** Eleven FEC / USASpending / CMS PUF / LEIE tables on `piercewetter3/irs-990-parsed` (HF wrapper **20175**, 07:00). CHECKPOINT+ditto Data → Insurrection `irs990.duckdb` (copy wrapper **30855**, 07:50). Both files 116,086,026,240 bytes, mtime 2026-11-03 05:48:56.

**Why:** Hub still had the May 990+FEC dump plus `ppp_loans`. Insurrection was the 2026-10-30 09A copy.

**How:** `python3 launch_overnight_hf.py` (`--tables`, README left in place). Then `python3 launch_overnight_duckdb_copy.py`. Hash: `363b6ef3`.

---

## In flight: PPP cut by-state Fun cells

**What:** Generate the twenty `{cut}_{slice}_by_state` suites (Charged Off / Not yet paid / Forgiven / Payroll / Zero jobs × address / colocator / zip / loose), wrap onto Fun, rsync to DreamHost.

**Why:** Fun matrix By state is a live suite dir. The last regen used `--national-only` for the cuts, then `--only ppp,federal` for by-state. Token `ppp` is leftover only, so leftover `ppp_by_state` exists off-matrix and the five Fun rows stayed "—".

**How:** Chain `/Users/pierce/.grok/long-running-background-tasks/ppp_cut_bystate_chain.sh` (log `/tmp/ppp_cut_bystate.log`). `--only` lists the twenty by-state dirnames so national pages are not rewritten. Wrap `--copy-focus ppp,federal --force-copy`. Hash of the generator: `f8896005`. Last rsync died `Connection reset by peer` on DreamHost (2026-11-01).

---

## 2026-11-03: FEC 2024+2026, USASpending FY2022–2027, CMS Physician PUF + LEIE

**What:** FEC bulk 2024+2026 (wrapper **98751**, 10 cycle-files, 103,002,959 rows). USASpending Award Data Archive FY2022–FY2027 stamp 20261006 (wrapper **91044**, 57 files, 63.6M actions, 340,396 UEIs; FY2028 unpublished skip; FY2025 marker skip). CMS 2024 Physician PUF + OIG LEIE (wrapper **11290**): `cms_puf_provider` 1,296,739 (`Bene_Avg_Age` mean 73), `cms_puf_service` 9,781,673, `cms_puf_geo` 268,350, `cms_leie` 84,093.

**Why:** Campaign-finance streets next to 990/SAM/PPP; federal $ on SAM pins for UEI years; Part B utilization + exclusion list for a later reasonableness grade. `Bene_Avg_Age` is NPI-year mix, not per-HCPCS.

**How:** `python3 launch_overnight_fec.py`; `python3 launch_overnight_usaspending.py`; `python3 launch_overnight_cms_puf.py`. Docs: `docs/fec.md`, `docs/usaspending.md`, `docs/cms_puf.md`. Hashes: `edd86a52` FEC, `41716877` USASpending, `6bef052c` CMS PUF, `363b6ef3` HF.

---

## 2026-11-01: USASpending + PPP/federal Fun geography

**What:** FY2025 Award Data Archive slim COPY (`usaspending_actions` / `usaspending_by_uei`). Five PPP cut rows plus Federal spending on existing Fun with Geography. Trucking Widen, TanStack everywhere, Bad address cross-links when sibling Fun pages exist. Exemption 4 displays as **Not yet paid**. Forgiven gallery includes Paid in Full leftover $0; leftover can go negative because SBA remits 1% interest on top of principal.

**Why:** SAM has no dollars. Loan galleries rank rows; geography answers who else sits on the pin. Leftover>0 cannot rank the other four cuts. Postgres dump stays parked.

**How:** `./overnight_usaspending_run.sh`. `python3 -u spending_reporting/generate_geo_reports.py --only ppp_charged_off,ppp_not_yet_paid,ppp_forgiven,ppp_payroll,ppp_zero_jobs,federal`. Wrap from grumpytechbro.com: `python3 scripts/build_site.py --copy-focus ppp,federal --force-copy`. `--only ppp` is leftover only. Docs: `docs/usaspending.md`, `docs/generate_galleries.md`, `docs/generate_geo_reports.md`. Tests: `test_usaspending_processor.py`, `test_generate_geo_reports.py`. Hash: `f8896005`. Fun wrap (GTB, no remote): `5934eef`.

---

## Standing pipeline (hashes on the ingest commits)

| | |
|---|---|
| SAM public entities | `322b469e` — `docs/sam.md` |
| PPP FOIA loans | `667043d0` — `docs/ppp.md` |
| DOT SMS + Rogues | `917e643c` — `docs/generate_safety_gallery.md` |
| XML Addresses → TSV | `15b785fb` |
| FEC bulk 2024+2026 | `edd86a52` — `docs/fec.md` |
| USASpending FY2022–2027 | `41716877` — `docs/usaspending.md` |
| USASpending award text + FTS | `e2149ece` — `docs/usaspending_text.md` |
| CMS Physician PUF + LEIE | `6bef052c` — `docs/cms_puf.md` |
| Building footprints sidecar | `7549fa11` ingest, `0839098f` area v2 — `docs/building_footprints.md` |
| CMS CLIA + PFS work time | `c3f8fd3b` — `docs/cms_clia_pfs.md` |
| CMS PUF implied hours | `897d9d8b` — `docs/cms_puf_hours.md` |
| CMS PUF watch list + gallery | `c2899e50` — `docs/cms_puf_score.md`, `docs/generate_watch_gallery.md` |
| Sidecars on `--step all` | `52501cac` — `docs/pipeline_overview.md` |
| Grok geocode | off until asked. Census TSV / Photon / maps.co / OpenCage first. |

Do not treat GIN, UEI, CAGE, or PPP borrower name as an IRS EIN. Do not ingest PECOS or EIDL unless asked. LEIE is in (`cms_leie`, 2026-11-03).
