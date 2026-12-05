#!/usr/bin/env python3
"""Rogues gallery: FMCSA SMS harm stacked at a physical DOT colocator.

Join Addresses.colocator to SMS crash / inspection / BASIC by USDOT.
Yards are `dot_carrier_phy` `LL:` pins. PO Boxes are well-formed
`PO:box:zip5` on phy or mail (the paperwork address the yard gallery drops).

Volume rank: fatalities, then crashes, then OOS, then BASIC-alert carriers.
Rate rank: one rotten apple stains the yard, on an expected-fatality scale.
Weights are universe-wide sum(fatalities)/sum(metric) (~0.030 per crash,
~0.0069 per OOS). Each BASIC category has its own weight
(sum(fatalities)/count of that flag) — unsafe driving is rare and heavy,
driver fitness is common and lighter. Lit flags add. Then max(fatalities,
sum of flag weights, weighted crashes, weighted OOS) / power units —
outside the max (yard totals) and inside (worst USDOT / its own trucks).
Stack rank: paperwork mill × bad apple — Apple/PU (worst USDOT harm) times
physical USDOT records at the yard. A mill is legal; a mill that did not vet
a killer or BASIC-alert driver ranks first. Admission is still a shared-phone
farm (paper extras on a small-harm mill phone, or ≥2 small fatality DOTs).

  python3 -u dot_reporting/generate_safety_gallery.py \
      --db-path /Volumes/Data/final/irs990.duckdb \
      --max-clusters 100
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import duckdb

SCRIPT_DIR = Path(__file__).resolve().parent
_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from cluster_table_payload import _dot_link_html
from cluster_table_payload import basic_flags_html
from cluster_table_payload import build_detail_tables as shared_detail_tables
from cluster_table_payload import rank_dot_html
from html_format import esc, linkify_zip_codes
from percentiles import MetricScale
from fmcsa_safety_processor import (
    BASIC_CATEGORIES,
    TERMS,
    census_phone_norm_sql,
    default_flag_weights,
    normalize_dot_sql,
    set_flag_weights,
    sms_per_dot_sql,
)

DEFAULT_DB = "/Volumes/Data/final/irs990.duckdb"
DEFAULT_OUT = SCRIPT_DIR / "reports" / "unsafe_colocators"
# Parking-lot vinyl: extras are paper (≤5 PU). Count them only when the
# harm DOTs on that phone are small too (≤50 PU) — a mill of 1-truck
# LLCs, not agent shells around United Van Lines.
PAPER_PU = 5
SMALL_HARM_PU = 50
# Universe-wide sum(fatalities)/sum(metric) in the current SMS window
# (2026-10-02: 7,675 deaths, 255,582 crash records, 1,109,047 OOS
# inspections, 2,324 lit BASIC flags). Same numerator for every metric.
SMS_CRASH_RECORDS = 255582
SMS_CRASH_FATALITIES = 7675
SMS_OOS_INSPECTIONS = 1109047
SMS_BASIC_FLAGS = 2324
SMS_BASIC_DOTS = 1678
FAT_PER_CRASH = SMS_CRASH_FATALITIES / SMS_CRASH_RECORDS  # ~0.0300
FAT_PER_OOS = SMS_CRASH_FATALITIES / SMS_OOS_INSPECTIONS  # ~0.0069
FAT_PER_FLAG = SMS_CRASH_FATALITIES / SMS_BASIC_FLAGS  # pooled; scoring uses per-flag
FAT_PER_FLAG_CAT = default_flag_weights()
FAT_PER_BASIC = FAT_PER_FLAG
FAT_PER_MAINT = FAT_PER_FLAG_CAT["maint"]
FAT_PER_UNSAFE = FAT_PER_FLAG_CAT["unsafe"]

# Yards = MCS-150 physical pin. PO Boxes = the mailbox the yard list drops.
FOOTPRINT_YARD = (
    "a.address_type = 'dot_carrier_phy'\n"
    "      AND a.colocator LIKE 'LL:%'\n"
    "      AND TRIM(a.colocator) != ''"
)
FOOTPRINT_POBOX = (
    "a.address_type IN ('dot_carrier_phy', 'dot_carrier_mail')\n"
    "      AND regexp_matches(CAST(a.colocator AS VARCHAR), "
    "'^PO:[^:]+:[0-9]{5}$')"
)

# MCS-150 "blank identity": ID-document placeholders and doubled given names
# (HAROLD HAROLD). Not "X & X LLC" family firms.
BLANK_PLACEHOLDER_RE = (
    r"NO GIVEN NAME|NO NAME GIVEN|NONE NONE|NO FIRST NAME"
)
# Officer field also uses a bare "NO NAME". Do not put that on legal_name —
# it would swallow "NO NAME TRUCKING LLC" brands.
BLANK_OFFICER_RE = BLANK_PLACEHOLDER_RE + r"|\bNO NAME\b"
BLANK_STOP_TOKENS = (
    "TRUCKING",
    "TRANSPORT",
    "LOGISTICS",
    "EXPRESS",
    "SERVICES",
    "COMPANY",
    "ENTERPRISES",
    "HOLDINGS",
    "GROUP",
    "CONSTRUCTION",
    "TRUCK",
    "NATURAL",
    "TWENTY",
    "ELEVEN",
    "SEVEN",
    "FIFTY",
    "NINER",
    "XOOM",
    "BORA",
    "DUCK",
    "ROUND",
    "TEST",
    "LLC",
    "INC",
    "LTD",
)

def term(label: str, key: str) -> str:
    return f'<span class="term" title="{esc(TERMS[key])}">{esc(label)}</span>'


def _col(
    col_id: str, header: str, *, key: str | None = None, sortable: bool = True
) -> dict:
    d: dict = {"id": col_id, "header": header}
    if key:
        d["title"] = TERMS[key]
    if not sortable:
        d["sortable"] = False
    return d


def _th(label: str, key: str | None = None, *, cls: str = "") -> str:
    attrs = ""
    if cls:
        attrs += f' class="{esc(cls)}"'
    if key:
        attrs += f' title="{esc(TERMS[key])}"'
    return f"<th{attrs}>{esc(label)}</th>"

CLUSTER_SQL = """
WITH phy AS (
    SELECT
        a.colocator AS cluster_key,
        a.canonical_address,
        a.zip_code,
        a.latitude,
        a.longitude,
        {dot_norm} AS dot_norm,
        d.dot_number,
        d.legal_name,
        d.dba_name,
        d.power_units,
        d.status_code,
        d.phone
    FROM Addresses a
    JOIN dot_carriers d ON d.id = a.owner_id
    WHERE {footprint_where}
),
sms AS (
    SELECT * FROM ({sms_per_dot}) sms_inner
),
scored AS (
    SELECT
        p.cluster_key,
        p.dot_norm,
        ANY_VALUE(p.canonical_address) AS canonical_address,
        ANY_VALUE(p.zip_code) AS zip_code,
        ANY_VALUE(p.latitude) AS latitude,
        ANY_VALUE(p.longitude) AS longitude,
        ANY_VALUE(p.legal_name) AS legal_name,
        ANY_VALUE(p.dot_number) AS dot_number,
        ANY_VALUE(p.power_units) AS power_units,
        ANY_VALUE(p.status_code) AS status_code,
        ANY_VALUE(p.phone) AS phone,
        COALESCE(ANY_VALUE(s.crashes), 0) AS crashes,
        COALESCE(ANY_VALUE(s.fatalities), 0) AS fatalities,
        COALESCE(ANY_VALUE(s.injuries), 0) AS injuries,
        COALESCE(ANY_VALUE(s.oos_inspections), 0) AS oos_inspections,
        COALESCE(ANY_VALUE(s.basic_alert), FALSE) AS basic_alert,
        COALESCE(ANY_VALUE(s.basic_flags), 0) AS basic_flags,
        COALESCE(ANY_VALUE(s.basic_unsafe), FALSE) AS basic_unsafe,
        COALESCE(ANY_VALUE(s.basic_hos), FALSE) AS basic_hos,
        COALESCE(ANY_VALUE(s.basic_fit), FALSE) AS basic_fit,
        COALESCE(ANY_VALUE(s.basic_drugs), FALSE) AS basic_drugs,
        COALESCE(ANY_VALUE(s.basic_maint), FALSE) AS basic_maint,
        COALESCE(ANY_VALUE(s.basic_cargo), FALSE) AS basic_cargo,
        COALESCE(ANY_VALUE(s.basic_crash), FALSE) AS basic_crash
    FROM phy p
    LEFT JOIN sms s ON s.dot_norm = p.dot_norm
    GROUP BY p.cluster_key, p.dot_norm
),
clustered AS (
SELECT
    cluster_key,
    ANY_VALUE(canonical_address) AS canonical_address,
    ANY_VALUE(zip_code) AS zip_code,
    ANY_VALUE(latitude) AS latitude,
    ANY_VALUE(longitude) AS longitude,
    COUNT(*)::BIGINT AS phy_carriers,
    SUM(COALESCE(power_units, 0))::BIGINT AS power_units,
    SUM(CASE WHEN status_code = 'A' THEN COALESCE(power_units, 0) ELSE 0 END)
        ::BIGINT AS active_power_units,
    SUM(CASE WHEN fatalities > 0 OR crashes > 0 OR oos_inspections > 0 OR basic_alert
             THEN 1 ELSE 0 END)::BIGINT AS hot_carriers_n,
    (COUNT(*) - SUM(CASE WHEN fatalities > 0 OR crashes > 0 OR oos_inspections > 0 OR basic_alert
                         THEN 1 ELSE 0 END))::BIGINT AS extra_identities,
    MAX(fatalities)::BIGINT AS worst_fatalities,
    MAX(oos_inspections)::BIGINT AS worst_oos,
    SUM(CASE WHEN fatalities > 0 THEN 1 ELSE 0 END)::BIGINT AS fatality_carriers,
    SUM(crashes)::BIGINT AS crashes,
    SUM(fatalities)::BIGINT AS fatalities,
    SUM(injuries)::BIGINT AS injuries,
    SUM(oos_inspections)::BIGINT AS oos_inspections,
    SUM(CASE WHEN basic_alert THEN 1 ELSE 0 END)::BIGINT AS basic_alert_carriers,
    SUM(basic_flags)::BIGINT AS basic_flags,
    {flag_count_sums},
    MAX(
        GREATEST(
            fatalities,
            ({flag_harm_dot}),
            {w_crash} * crashes,
            {w_oos} * oos_inspections
        )::DOUBLE / GREATEST(COALESCE(power_units, 0), 1)
    ) AS spoil_in,
    LIST({{
        'dot_number': dot_number,
        'legal_name': legal_name,
        'status_code': status_code,
        'power_units': power_units,
        'phone': phone,
        'fatalities': fatalities,
        'crashes': crashes,
        'oos_inspections': oos_inspections,
        'basic_alert': basic_alert,
        'basic_flags': basic_flags,
        'basic_unsafe': basic_unsafe,
        'basic_hos': basic_hos,
        'basic_fit': basic_fit,
        'basic_drugs': basic_drugs,
        'basic_maint': basic_maint,
        'basic_cargo': basic_cargo,
        'basic_crash': basic_crash
    }} ORDER BY fatalities DESC, crashes DESC, oos_inspections DESC)
        FILTER (WHERE fatalities > 0 OR crashes > 0 OR oos_inspections > 0 OR basic_alert)
        AS hot_carriers,
    LIST({{
        'dot_number': dot_number,
        'legal_name': legal_name,
        'status_code': status_code,
        'power_units': power_units,
        'phone': phone,
        'fatalities': fatalities,
        'crashes': crashes,
        'oos_inspections': oos_inspections,
        'basic_alert': basic_alert,
        'basic_flags': basic_flags,
        'basic_unsafe': basic_unsafe,
        'basic_hos': basic_hos,
        'basic_fit': basic_fit,
        'basic_drugs': basic_drugs,
        'basic_maint': basic_maint,
        'basic_cargo': basic_cargo,
        'basic_crash': basic_crash
    }} ORDER BY fatalities DESC, crashes DESC, oos_inspections DESC) AS phy_roster
FROM scored
GROUP BY cluster_key
)
"""

VOLUME_TAIL = """
SELECT
    *,
    extra_identities * worst_fatalities AS stack_score,
    {spoil_rate} AS spoil_rate,
    spoil_in * GREATEST(phy_carriers, 1)::DOUBLE AS mill_score
FROM clustered
WHERE fatalities > 0 OR crashes > 0 OR oos_inspections > 0 OR basic_alert_carriers > 0
ORDER BY fatalities DESC, crashes DESC, oos_inspections DESC,
         basic_alert_carriers DESC, phy_carriers DESC
LIMIT ?
"""

BY_KEY_TAIL = """
SELECT
    *,
    extra_identities * worst_fatalities AS stack_score,
    {spoil_rate} AS spoil_rate,
    spoil_in * GREATEST(phy_carriers, 1)::DOUBLE AS mill_score
FROM clustered
"""

RATE_TAIL = """
SELECT
    *,
    extra_identities * worst_fatalities AS stack_score,
    {spoil_rate} AS spoil_rate,
    spoil_in * GREATEST(phy_carriers, 1)::DOUBLE AS mill_score
FROM clustered
WHERE fatalities > 0 OR crashes > 0 OR basic_alert_carriers > 0
      OR oos_inspections > 0
ORDER BY spoil_rate DESC, fatalities DESC, crashes DESC,
         basic_alert_carriers DESC, phy_carriers DESC
LIMIT ?
"""

STACK_TAIL = """
, phoned AS (
    SELECT
        scored.*,
        {phone_norm} AS phone_norm,
        (fatalities > 0 OR crashes > 0 OR oos_inspections > 0
         OR COALESCE(basic_alert, FALSE)) AS is_harm,
        (COALESCE(power_units, 0) <= {paper_pu}) AS is_paper
    FROM scored
),
phone_g AS (
    SELECT
        cluster_key,
        phone_norm,
        COUNT(*)::BIGINT AS dots,
        MAX(COALESCE(power_units, 0))::BIGINT AS max_pu,
        SUM(CASE WHEN is_harm THEN 1 ELSE 0 END)::BIGINT AS harm_dots,
        SUM(CASE WHEN NOT is_harm AND is_paper THEN 1 ELSE 0 END)::BIGINT AS extra_on_phone,
        SUM(CASE WHEN fatalities > 0
                  AND COALESCE(power_units, 0) <= {small_harm_pu}
                 THEN 1 ELSE 0 END)::BIGINT AS fat_dots,
        SUM(CASE WHEN crashes > 0
                  AND COALESCE(power_units, 0) <= {small_harm_pu}
                 THEN 1 ELSE 0 END)::BIGINT AS crash_dots,
        SUM(CASE WHEN COALESCE(power_units, 0) <= {small_harm_pu}
                 THEN fatalities ELSE 0 END)::BIGINT AS phone_fatalities,
        SUM(CASE WHEN COALESCE(power_units, 0) <= {small_harm_pu}
                 THEN crashes ELSE 0 END)::BIGINT AS phone_crashes,
        MAX(fatalities)::BIGINT AS worst_fat
    FROM phoned
    WHERE phone_norm IS NOT NULL
    GROUP BY cluster_key, phone_norm
    HAVING COUNT(*) >= 2
       AND SUM(CASE WHEN is_harm THEN 1 ELSE 0 END) >= 1
       AND (
            (MAX(CASE WHEN is_harm THEN COALESCE(power_units, 0) ELSE 0 END)
                <= {small_harm_pu}
             AND SUM(CASE WHEN NOT is_harm AND is_paper THEN 1 ELSE 0 END) >= 2)
            OR SUM(CASE WHEN fatalities > 0
                         AND COALESCE(power_units, 0) <= {small_harm_pu}
                        THEN 1 ELSE 0 END) >= 2
       )
),
farm AS (
    SELECT
        cluster_key,
        COUNT(*)::BIGINT AS harm_phones,
        SUM(dots)::BIGINT AS dots_on_harm_phones,
        SUM(extra_on_phone)::BIGINT AS extra_identities,
        SUM(fat_dots)::BIGINT AS fat_dots,
        SUM(crash_dots)::BIGINT AS crash_dots,
        SUM(phone_fatalities)::BIGINT AS phone_fatalities,
        SUM(phone_crashes)::BIGINT AS phone_crashes,
        MAX(worst_fat)::BIGINT AS worst_fatalities,
        MAX(dots)::BIGINT AS biggest_phone,
        MAX(max_pu)::BIGINT AS max_pu
    FROM phone_g
    GROUP BY cluster_key
)
SELECT
    c.* REPLACE (
        f.extra_identities AS extra_identities,
        f.worst_fatalities AS worst_fatalities
    ),
    f.harm_phones,
    f.fat_dots,
    f.crash_dots,
    f.phone_fatalities,
    f.phone_crashes,
    f.biggest_phone,
    f.dots_on_harm_phones,
    f.max_pu,
    c.spoil_in * GREATEST(c.phy_carriers, 1)::DOUBLE AS mill_score,
    c.spoil_in * GREATEST(c.phy_carriers, 1)::DOUBLE AS stack_score,
    {spoil_rate} AS spoil_rate
FROM clustered c
INNER JOIN farm f USING (cluster_key)
ORDER BY mill_score DESC, f.fat_dots DESC, c.crashes DESC,
         f.extra_identities DESC, f.biggest_phone DESC
LIMIT ?
"""


def _flag_harm_sql(w_flags: dict[str, float], *, yard: bool) -> str:
    parts = []
    for key, *_rest in BASIC_CATEGORIES:
        w = float(w_flags.get(key) or 0.0)
        if yard:
            parts.append(f"{w} * COALESCE(basic_{key}_n, 0)")
        else:
            parts.append(f"{w} * CASE WHEN basic_{key} THEN 1 ELSE 0 END")
    return " + ".join(parts) if parts else "0"


def _sql_kwargs(
    w_crash: float = FAT_PER_CRASH,
    w_flag: float = FAT_PER_FLAG,
    w_oos: float = FAT_PER_OOS,
    w_flags: dict[str, float] | None = None,
    footprint: str = "yard",
) -> dict:
    w_flags = w_flags or FAT_PER_FLAG_CAT
    if footprint == "pobox":
        footprint_where = FOOTPRINT_POBOX
    else:
        footprint_where = FOOTPRINT_YARD
    return dict(
        footprint_where=footprint_where,
        dot_norm=normalize_dot_sql("d.dot_number"),
        sms_per_dot=sms_per_dot_sql(),
        phone_norm=census_phone_norm_sql("phone"),
        paper_pu=PAPER_PU,
        small_harm_pu=SMALL_HARM_PU,
        w_crash=w_crash,
        w_flag=w_flag,
        w_oos=w_oos,
        flag_count_sums=",\n    ".join(
            f"SUM(CASE WHEN basic_{key} THEN 1 ELSE 0 END)::BIGINT AS basic_{key}_n"
            for key, *_rest in BASIC_CATEGORIES
        ),
        flag_harm_dot=_flag_harm_sql(w_flags, yard=False),
        spoil_rate=(
            "GREATEST(fatalities, "
            f"({_flag_harm_sql(w_flags, yard=True)}), "
            f"{w_crash} * crashes, "
            f"{w_oos} * oos_inspections)::DOUBLE "
            "/ GREATEST(COALESCE(power_units, 0), 1)"
        ),
    )


def cluster_sql(
    w_crash: float = FAT_PER_CRASH,
    w_flag: float = FAT_PER_FLAG,
    w_oos: float = FAT_PER_OOS,
    w_flags: dict[str, float] | None = None,
    footprint: str = "yard",
) -> str:
    kw = _sql_kwargs(
        w_crash=w_crash, w_flag=w_flag, w_oos=w_oos, w_flags=w_flags,
        footprint=footprint,
    )
    return CLUSTER_SQL.format(**kw) + VOLUME_TAIL.format(**kw)


def cluster_sql_for_keys(
    keys: list[str],
    w_crash: float = FAT_PER_CRASH,
    w_flag: float = FAT_PER_FLAG,
    w_oos: float = FAT_PER_OOS,
    w_flags: dict[str, float] | None = None,
    footprint: str = "yard",
) -> str:
    """Full phy_roster for named colocators, including 0-harm yards."""
    kw = _sql_kwargs(
        w_crash=w_crash, w_flag=w_flag, w_oos=w_oos, w_flags=w_flags,
        footprint=footprint,
    )
    in_list = ", ".join(
        "'" + str(k).replace("'", "''") + "'" for k in keys if k
    )
    if not in_list:
        in_list = "NULL"
    kw["footprint_where"] = (
        kw["footprint_where"] + f"\n      AND a.colocator IN ({in_list})"
    )
    return CLUSTER_SQL.format(**kw) + BY_KEY_TAIL.format(**kw)


def stack_sql(
    w_crash: float = FAT_PER_CRASH,
    w_flag: float = FAT_PER_FLAG,
    w_oos: float = FAT_PER_OOS,
    w_flags: dict[str, float] | None = None,
    footprint: str = "yard",
) -> str:
    kw = _sql_kwargs(
        w_crash=w_crash, w_flag=w_flag, w_oos=w_oos, w_flags=w_flags,
        footprint=footprint,
    )
    return CLUSTER_SQL.format(**kw) + STACK_TAIL.format(**kw)


def rate_sql(
    w_crash: float = FAT_PER_CRASH,
    w_flag: float = FAT_PER_FLAG,
    w_oos: float = FAT_PER_OOS,
    w_flags: dict[str, float] | None = None,
    footprint: str = "yard",
) -> str:
    kw = _sql_kwargs(
        w_crash=w_crash, w_flag=w_flag, w_oos=w_oos, w_flags=w_flags,
        footprint=footprint,
    )
    return CLUSTER_SQL.format(**kw) + RATE_TAIL.format(**kw)


def measure_fatality_weights(
    con: duckdb.DuckDBPyConnection,
) -> tuple[float, float, float, dict]:
    """Universe-wide sum(fatalities) / sum(metric) for crash, each BASIC flag, OOS."""
    n_crash, n_fat = con.execute(
        """
        SELECT COUNT(*)::BIGINT,
               COALESCE(SUM(TRY_CAST(fatalities AS INTEGER)), 0)::BIGINT
        FROM fmcsa_sms_crashes
        WHERE dot_norm IS NOT NULL
        """
    ).fetchone()
    n_oos = con.execute(
        """
        SELECT COUNT(*)::BIGINT
        FROM fmcsa_sms_inspections
        WHERE dot_norm IS NOT NULL
          AND TRY_CAST(oos_total AS INTEGER) > 0
        """
    ).fetchone()[0]
    basic_sql = sms_per_dot_sql()
    flag_select = ",\n            ".join(
        f"COALESCE(SUM(CASE WHEN basic_{key} THEN 1 ELSE 0 END), 0)::BIGINT"
        for key, *_rest in BASIC_CATEGORIES
    )
    n_flags, n_basic, *flag_counts = con.execute(
        f"""
        SELECT
            COALESCE(SUM(basic_flags), 0)::BIGINT,
            SUM(CASE WHEN basic_alert THEN 1 ELSE 0 END)::BIGINT,
            {flag_select}
        FROM ({basic_sql}) s
        """
    ).fetchone()
    w_crash = (n_fat / n_crash) if n_crash else FAT_PER_CRASH
    w_flag = (n_fat / n_flags) if n_flags else FAT_PER_FLAG
    w_oos = (n_fat / n_oos) if n_oos else FAT_PER_OOS
    w_flags: dict[str, float] = {}
    counts: dict[str, int] = {}
    for (key, *_rest), n in zip(BASIC_CATEGORIES, flag_counts):
        counts[key] = int(n or 0)
        w_flags[key] = (n_fat / n) if n else 0.0
    set_flag_weights(w_flags)
    meta = {
        "crash_records": int(n_crash or 0),
        "crash_fatalities": int(n_fat or 0),
        "oos_inspections": int(n_oos or 0),
        "basic_flags": int(n_flags or 0),
        "basic_dots": int(n_basic or 0),
        "flag_counts": counts,
        "fat_per_flag_cat": w_flags,
        "fat_per_crash": w_crash,
        "fat_per_flag": w_flag,
        "fat_per_oos": w_oos,
    }
    return w_crash, w_flag, w_oos, meta





def safer_url(dot_number: str) -> str:
    d = "".join(ch for ch in str(dot_number or "") if ch.isdigit())
    return (
        "https://safer.fmcsa.dot.gov/query.asp?searchtype=ANY"
        "&query_type=queryCarrierSnapshot&query_param=USDOT"
        f"&query_string={d}"
    )


PAGE_CSS = """
    body { font-family: ui-sans-serif, system-ui, sans-serif; margin: 1.5rem; color: #111; }
    table { border-collapse: collapse; width: 100%; font-size: 0.92rem; }
    th, td { border-bottom: 1px solid #e5e7eb; padding: 0.4rem 0.5rem; text-align: left; }
    th { background: #f3f4f6; }
    td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
    .meta { color: #4b5563; font-size: 0.9rem; }
    .rank-dot {
      display: inline-block; width: 0.7rem; height: 0.7rem; border-radius: 999px;
      border: 1px solid rgba(0,0,0,0.12); vertical-align: middle; margin-right: 0.35rem;
    }
    .rank-dot.high { background: #b91c1c; }
    .rank-dot.mid { background: #d97706; }
    .rank-dot.low { background: #2563eb; }
    .rank-dot.top { background: #7f1d1d; box-shadow: 0 0 0 1px #fecaca; }
    .rank-dot.none { background: #e5e7eb; }
    .term {
      border-bottom: 1px dotted currentColor;
      cursor: help;
    }
    th[title] {
      text-decoration: underline dotted;
      text-underline-offset: 0.15em;
    }
    .cards { display: flex; flex-wrap: wrap; gap: 0.75rem; margin: 1rem 0; }
    .card {
      border: 1px solid #e5e7eb; border-radius: 8px; padding: 0.75rem 1rem;
      min-width: 8rem;
    }
    .card strong { display: block; font-size: 1.25rem; }
    .card span { color: #4b5563; font-size: 0.85rem; }
"""


def maps_url(c: dict) -> str:
    addr = c.get("canonical_address") or c.get("cluster_key") or ""
    key = str(c.get("cluster_key") or "")
    if key.upper().startswith("PO:"):
        return (
            f"https://www.google.com/maps/search/?api=1&query="
            f"{quote_plus(str(addr))}&zoom=17"
        )
    lat, lon = c.get("latitude"), c.get("longitude")
    if lat is not None and lon is not None:
        try:
            return f"https://www.google.com/maps?q={float(lat)},{float(lon)}"
        except (TypeError, ValueError):
            pass
    return f"https://www.google.com/maps/search/?api=1&query={quote_plus(str(addr))}&zoom=17"


def gallery_nav() -> str:
    return (
        '<p class="meta">'
        '<a href="../master_index.html">All reports</a> · '
        '<a href="index.html">Volume</a> · '
        '<a href="poboxes.html">PO Boxes</a> · '
        '<a href="blanks.html">Blank identity</a> · '
        '<a href="rates.html">Harm / PU</a> · '
        '<a href="stacks.html">Identity farms</a>'
        "</p>"
    )


_GALLERY_NAV_RE = re.compile(
    r'<p class="meta">\s*<a href="../master_index.html">All reports</a>.*?</p>',
    re.DOTALL,
)


def patch_gallery_nav(out_dir: Path) -> int:
    """Rewrite the Rogues nav on sibling pages so --only blanks still links."""
    n = 0
    nav = gallery_nav()
    for name in ("index.html", "poboxes.html", "rates.html", "stacks.html"):
        path = out_dir / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        new, hits = _GALLERY_NAV_RE.subn(nav, text, count=1)
        if hits:
            path.write_text(new, encoding="utf-8")
            n += 1
    return n


def leaflet_embed_html(points: list[dict], *, height: int = 440) -> str:
    from mako.lookup import TemplateLookup

    payload = {
        "rootId": "leaflet-map",
        "height": int(height),
        "points": points,
        "maxZoom": 12,
    }
    js = json.dumps(payload, ensure_ascii=True, default=str).replace("</", "<\\/")
    lookup = TemplateLookup(
        directories=[str(SCRIPT_DIR / "templates")],
        input_encoding="utf-8",
    )
    boot = lookup.get_template("partials/leaflet_map.mako").render()
    return (
        '<section class="leaflet-map-section">'
        "<h2>Physical pins</h2>"
        '<p class="meta">MCS-150 physical lat/lon. Marker size/color = how many '
        "blank-identity USDOTs share the pin. Double-click opens Google Maps.</p>"
        '<div id="leaflet-map" class="leaflet-map-wrap"></div>'
        "</section>\n"
        f"<script>window.__LEAFLET_MAP__ = {js};</script>\n"
        f"{boot}\n"
    )


def census_csv_for_db(db_path: str) -> Path | None:
    """Company Census next to the DuckDB file. Officer names are not ingested."""
    if not db_path or db_path == ":memory:":
        return None
    try:
        parent = Path(db_path).expanduser().resolve().parent
    except OSError:
        return None
    cand = parent / "cms_data" / "dot" / "company_census.csv"
    return cand if cand.is_file() else None


def _officer_src_sql(census_csv: str | None) -> str:
    if not census_csv:
        return """
officer_src AS (
  SELECT
    CAST(NULL AS VARCHAR) AS dn,
    CAST(NULL AS VARCHAR) AS officer_name,
    FALSE AS officer_placeholder
  WHERE FALSE
),
"""
    path = str(census_csv).replace("'", "''")
    nd = normalize_dot_sql("DOT_NUMBER")
    return f"""
officer_src AS (
  SELECT
    {nd} AS dn,
    NULLIF(TRIM(COALESCE(COMPANY_OFFICER_1, COMPANY_OFFICER_2, '')), '')
      AS officer_name,
    regexp_matches(
      upper(
        COALESCE(COMPANY_OFFICER_1, '') || ' ' || COALESCE(COMPANY_OFFICER_2, '')
      ),
      '{BLANK_OFFICER_RE}'
    ) AS officer_placeholder
  FROM read_csv_auto(
    '{path}', header=true, ignore_errors=true, sample_size=20000
  )
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY {nd} ORDER BY COMPANY_OFFICER_1 NULLS LAST
  ) = 1
),
"""


def blank_identity_sql(census_csv: str | None = None) -> str:
    stop = ", ".join(f"'{t}'" for t in BLANK_STOP_TOKENS)
    return f"""
WITH toks AS (
  SELECT
    d.id,
    {normalize_dot_sql("d.dot_number")} AS dot_norm,
    d.dot_number,
    d.legal_name,
    d.dba_name,
    d.status_code,
    d.power_units,
    d.phone,
    d.add_date,
    d.mcs150_date,
    list_filter(
      string_split(
        regexp_replace(upper(trim(d.legal_name)), '[^A-Z0-9 ]+', ' '),
        ' '
      ),
      x -> x <> ''
    ) AS toks
  FROM dot_carriers d
),
{_officer_src_sql(census_csv)}
marked AS (
  SELECT
    t.*,
    o.officer_name,
    CASE
      WHEN regexp_matches(upper(t.legal_name), '{BLANK_PLACEHOLDER_RE}')
        THEN 'placeholder'
      WHEN COALESCE(o.officer_placeholder, FALSE)
        THEN 'placeholder'
      WHEN len(t.toks) = 2
        AND t.toks[1] = t.toks[2]
        AND length(t.toks[1]) >= 4
        AND position('&' IN t.legal_name) = 0
        AND position(' AND ' IN upper(t.legal_name)) = 0
        AND t.toks[1] NOT IN ({stop})
        THEN 'doubled'
      ELSE NULL
    END AS blank_kind
  FROM toks t
  LEFT JOIN officer_src o ON o.dn = t.dot_norm
),
blanks AS (
  SELECT * FROM marked WHERE blank_kind IS NOT NULL
),
phy AS (
  SELECT owner_id, colocator, canonical_address, zip_code, latitude, longitude
  FROM Addresses
  WHERE address_type = 'dot_carrier_phy'
    AND colocator LIKE 'LL:%'
),
sms AS (
  SELECT * FROM ({sms_per_dot_sql()}) s
),
stack AS (
  SELECT colocator, COUNT(DISTINCT owner_id) AS yard_dots
  FROM phy
  GROUP BY 1
)
SELECT
  b.dot_number,
  b.legal_name,
  b.dba_name,
  b.status_code,
  b.power_units,
  b.phone,
  b.add_date,
  b.mcs150_date,
  b.blank_kind,
  b.officer_name,
  p.colocator AS cluster_key,
  p.canonical_address,
  p.zip_code,
  p.latitude,
  p.longitude,
  COALESCE(st.yard_dots, 0) AS yard_dots,
  COALESCE(s.fatalities, 0) AS fatalities,
  COALESCE(s.crashes, 0) AS crashes,
  COALESCE(s.oos_inspections, 0) AS oos_inspections,
  COALESCE(s.basic_alert, FALSE) AS basic_alert,
  COALESCE(s.basic_flags, 0) AS basic_flags
FROM blanks b
LEFT JOIN phy p ON p.owner_id = b.id
LEFT JOIN stack st ON st.colocator = p.colocator
LEFT JOIN sms s ON s.dot_norm = b.dot_norm
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY b.dot_number
  ORDER BY p.colocator NULLS LAST
) = 1
ORDER BY b.add_date DESC NULLS LAST, fatalities DESC, b.legal_name
"""


def fetch_blanks(
    con: duckdb.DuckDBPyConnection,
    census_csv: str | Path | None = None,
) -> list[dict]:
    path = str(census_csv) if census_csv else None
    cur = con.execute(blank_identity_sql(path))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _blank_detail_href(r: dict) -> str:
    key = str(r.get("cluster_key") or "")
    if key:
        return f"unsafe-{slug(key)}.html"
    return ""


def fetch_blank_clusters(
    con: duckdb.DuckDBPyConnection,
    blanks: list[dict],
    *,
    w_crash: float = FAT_PER_CRASH,
    w_flag: float = FAT_PER_FLAG,
    w_oos: float = FAT_PER_OOS,
    w_flags: dict[str, float] | None = None,
) -> list[dict]:
    """Colocator pages for every blank-identity LL pin, including 1-USDOT yards."""
    keys: list[str] = []
    seen: set[str] = set()
    for r in blanks:
        k = str(r.get("cluster_key") or "")
        if k and k not in seen:
            seen.add(k)
            keys.append(k)
    if not keys:
        return []
    return fetch_clusters(
        con,
        None,
        sql=cluster_sql_for_keys(
            keys, w_crash=w_crash, w_flag=w_flag, w_oos=w_oos, w_flags=w_flags
        ),
    )


def _blank_map_points(rows: list[dict]) -> list[dict]:
    by_pin: dict[tuple[float, float], list[dict]] = {}
    for r in rows:
        try:
            lat, lon = float(r["latitude"]), float(r["longitude"])
        except (TypeError, ValueError):
            continue
        by_pin.setdefault((lat, lon), []).append(r)
    points = []
    for (lat, lon), group in by_pin.items():
        bits = []
        for r in group[:12]:
            name = esc(r.get("legal_name") or "")
            officer = esc(r.get("officer_name") or "")
            dot = esc(r.get("dot_number") or "")
            officer_bit = f" / {officer}" if officer and officer != name else ""
            bits.append(f"{name}{officer_bit} (#{dot})")
        extra = len(group) - 12
        if extra > 0:
            bits.append(f"… +{extra} more")
        addr = esc(group[0].get("canonical_address") or "")
        maps = maps_url(group[0])
        detail = _blank_detail_href(group[0])
        extra_links = (
            f'<br><a href="{esc(maps)}" target="_blank" rel="noopener">map</a>'
        )
        if detail:
            extra_links += f' · <a href="{esc(detail)}">Detail →</a>'
        points.append(
            {
                "lat": lat,
                "lon": lon,
                "metric": len(group),
                "kind": "ll",
                "href": detail or maps,
                "popup_html": (
                    f"<strong>{addr}</strong><br>"
                    f"{len(group)} blank-identity USDOT"
                    f"{'s' if len(group) != 1 else ''}"
                    f" · {_n(group[0], 'yard_dots')} at yard<br>"
                    + "<br>".join(bits)
                    + extra_links
                ),
            }
        )
    return points


def build_blanks_table(rows: list[dict]) -> dict:
    out = []
    for i, r in enumerate(rows, 1):
        addr = r.get("canonical_address") or r.get("cluster_key") or ""
        maps = maps_url(r) if (r.get("latitude") is not None or addr) else ""
        addr_html = linkify_zip_codes(addr) if addr else "—"
        if maps:
            addr_html += (
                f' · <a href="{esc(maps)}" target="_blank" rel="noopener">map</a>'
            )
        kind = r.get("blank_kind") or ""
        kind_label = "placeholder" if kind == "placeholder" else "doubled name"
        add = r.get("add_date")
        add_s = add.isoformat() if hasattr(add, "isoformat") else (str(add)[:10] if add else "")
        detail = _blank_detail_href(r)
        if detail:
            detail_html = f'<a href="{esc(detail)}">Detail →</a>'
            name = r.get("legal_name") or ""
            name_html = f'<a href="{esc(detail)}">{esc(name)}</a>'
        else:
            detail_html = "—"
            name_html = esc(r.get("legal_name") or "")
        out.append(
            {
                "rank": i,
                "dot": str(r.get("dot_number") or ""),
                "dot_html": _dot_link_html(r.get("dot_number")),
                "legal_name": r.get("legal_name") or "",
                "legal_name_html": name_html,
                "officer": r.get("officer_name") or "",
                "dba": r.get("dba_name") or "",
                "status": r.get("status_code") or "",
                "kind": kind,
                "kind_html": esc(kind_label),
                "add_date": add_s,
                "pu": _n(r, "power_units"),
                "yard": _n(r, "yard_dots"),
                "fatalities": _n(r, "fatalities"),
                "crashes": _n(r, "crashes"),
                "oos": _n(r, "oos_inspections"),
                "basic": _n(r, "basic_flags"),
                "phone": r.get("phone") or "",
                "address": addr,
                "address_html": addr_html,
                "detail_html": detail_html,
            }
        )
    columns = [
        _col("add_date", "Added"),
        _col("kind_html", "Kind"),
        _col("dot_html", "USDOT", sortable=False),
        _col("legal_name", "Legal name"),
        _col("officer", "Officer"),
        _col("dba", "DBA"),
        _col("status", "St"),
        _col("pu", "PU"),
        _col("yard", "Yard DOT#"),
        _col("fatalities", "Fat"),
        _col("crashes", "Crash"),
        _col("oos", "OOS"),
        _col("basic", "BASIC #"),
        _col("address", "Phy address"),
        _col("phone", "Phone"),
        _col("detail_html", "", sortable=False),
    ]
    return {
        "rows": out,
        "columns": columns,
        "pageSize": 50,
        "initialSort": [
            {"id": "add_date", "desc": True},
            {"id": "fatalities", "desc": True},
        ],
    }


def render_blanks(
    rows: list[dict],
    *,
    generated_at: str,
    db_path: str,
    assets: str,
) -> str:
    payload = build_blanks_table(rows)
    points = _blank_map_points(rows)
    n_pin = len(points)
    n_ph = sum(1 for r in rows if r.get("blank_kind") == "placeholder")
    n_dbl = sum(1 for r in rows if r.get("blank_kind") == "doubled")
    blurb = (
        "MCS-150 legal names or company officers that look like a blank ID field: "
        f"{esc('NO GIVEN NAME')} / {esc('NO NAME GIVEN')} / {esc('NONE NONE')} / "
        f"{esc('NO NAME')} "
        f"({n_ph:,} placeholder) and doubled given names like "
        f"{esc('HAROLD HAROLD')} ({n_dbl:,} doubled). "
        f"{esc('X & X LLC')} family firms are dropped. "
        "Officer placeholders live on COMPANY_OFFICER in the census; "
        "legal-name brands like NO NAME TRUCKING stay off this list. "
        "This is paperwork identity, not the death ranking. "
        "Detail is the colocator page (every carrier at that pin). "
        "Rows with no physical pin have Search Carriers / SAFER only. "
        "Default sort is newest USDOT. SMS harm is shown when it exists."
    )
    noscript = []
    for r in payload["rows"]:
        noscript.append(
            "<tr>"
            f"<td>{esc(r['add_date'])}</td>"
            f"<td>{r['kind_html']}</td>"
            f"<td>{r['dot_html']}</td>"
            f"<td>{r['legal_name_html']}</td>"
            f"<td>{esc(r['officer'])}</td>"
            f"<td>{esc(r['dba'])}</td>"
            f"<td>{esc(r['status'])}</td>"
            f"<td class='n'>{int(r['pu']):,}</td>"
            f"<td class='n'>{int(r['yard']):,}</td>"
            f"<td class='n'>{int(r['fatalities']):,}</td>"
            f"<td>{r['address_html']}</td>"
            f"<td>{r['detail_html']}</td>"
            "</tr>"
        )
    map_html = leaflet_embed_html(points) if points else "<p class='meta'>No LL pins.</p>"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>DOT blank identity — {esc(generated_at[:10])}</title>
  <style>
{PAGE_CSS}
  </style>
</head>
<body>
  {gallery_nav()}
  <h1>DOT blank identity</h1>
  <p class="meta">Generated {esc(generated_at)} · {esc(db_path)} ·
     {len(rows):,} USDOTs · {n_pin:,} pins</p>
  <p>{blurb}</p>
  {map_html}
  <div id="ts-table-root" class="ts-table-root"></div>
  <noscript>
  <table>
    <thead><tr>
      <th>Added</th><th>Kind</th><th>USDOT</th><th>Legal name</th>
      <th>Officer</th>
      <th>DBA</th><th>St</th><th>PU</th><th>Yard</th><th>Fat</th><th>Address</th><th></th>
    </tr></thead>
    <tbody>
      {"".join(noscript)}
    </tbody>
  </table>
  </noscript>
  <script>
    window.__CLUSTER_TABLE__ = {_table_json(payload)};
  </script>
{assets}
</body>
</html>
"""


def tanstack_assets_html() -> str:
    from mako.lookup import TemplateLookup

    lookup = TemplateLookup(
        directories=[str(SCRIPT_DIR / "templates")],
        input_encoding="utf-8",
    )
    return lookup.get_template("partials/tanstack_table_assets.mako").render()


def _table_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=True, default=str)


def build_index_table(clusters: list[dict], *, kind: str) -> dict:
    stack_view = kind == "stack"
    rate_view = kind == "rate"
    if rate_view:
        metric_key, label = "spoil_rate", "harm / PU"
        scale_float = True
    elif stack_view:
        metric_key, label = "mill_score", "Mill×harm"
        scale_float = True
    else:
        metric_key, label = "fatalities", "fatalities"
        scale_float = False
    scale = MetricScale.from_values(
        (_f(c, metric_key) if scale_float else _n(c, metric_key)) for c in clusters
    )
    rows = []
    for i, c in enumerate(clusters, 1):
        key = str(c.get("cluster_key") or "")
        addr = c.get("canonical_address") or key
        detail = f"unsafe-{slug(key)}.html"
        maps = maps_url(c)
        metric = _f(c, metric_key) if scale_float else _n(c, metric_key)
        if rate_view or stack_view:
            shown = str(i)
        else:
            shown = f"{int(metric):,}"
        rows.append(
            {
                "slug": slug(key),
                "rank": i,
                "rank_html": rank_dot_html(metric, scale=scale, label=label)
                + esc(shown),
                "address": addr,
                "address_html": (
                    f"{linkify_zip_codes(addr)}"
                    f' · <a href="{esc(maps)}" target="_blank" rel="noopener">map</a>'
                ),
                "colocator": key,
                "fatalities": _n(c, "fatalities"),
                "crashes": _n(c, "crashes"),
                "oos": _n(c, "oos_inspections"),
                "basic": _n(c, "basic_alert_carriers"),
                "phy": _n(c, "phy_carriers"),
                "extra": _n(c, "extra_identities"),
                "worst_fat": _n(c, "worst_fatalities"),
                "score": _n(c, "stack_score"),
                "fat_dots": _n(c, "fat_dots"),
                "crash_dots": _n(c, "crash_dots"),
                "harm_phones": _n(c, "harm_phones"),
                "phone_fatalities": _n(c, "phone_fatalities"),
                "biggest_phone": _n(c, "biggest_phone"),
                "max_pu": _n(c, "max_pu"),
                "power_units": _n(c, "power_units"),
                "active_pu": _n(c, "active_power_units"),
                "spoil_rate": round(_f(c, "spoil_rate"), 6),
                "spoil_in": round(_f(c, "spoil_in"), 6),
                "mill_score": round(_f(c, "mill_score"), 4),
                "detail_html": f'<a href="{esc(detail)}">Detail →</a>',
            }
        )
    if stack_view:
        columns = [
            _col("rank", "● Rank", key="rank_score"),
            _col("mill_score", "Mill×harm", key="mill_score"),
            _col("spoil_in", "Apple/PU", key="spoil_in"),
            _col("phy", "Phy DOT#", key="phy"),
            _col("extra", "New vinyl", key="extra_quiet"),
            _col("crashes", "Crashes", key="crashes"),
            _col("crash_dots", "Crash DOTs", key="crash_dots"),
            _col("fat_dots", "Fat DOTs", key="fat_dots"),
            _col("oos", "OOS insp", key="oos"),
            _col("basic", "BASIC", key="basic"),
            _col("max_pu", "Max PU", key="max_pu"),
            _col("address", "Address"),
            _col("detail_html", "", sortable=False),
        ]
        initial = [
            {"id": "mill_score", "desc": True},
            {"id": "fat_dots", "desc": True},
            {"id": "crashes", "desc": True},
        ]
    elif rate_view:
        columns = [
            _col("rank", "● Rank", key="rank_rate"),
            _col("spoil_rate", "Yard/PU", key="spoil_rate"),
            _col("spoil_in", "Apple/PU", key="spoil_in"),
            _col("fatalities", "Fatalities", key="fatalities"),
            _col("crashes", "Crashes", key="crashes"),
            _col("basic", "BASIC alerts", key="basic"),
            _col("power_units", "Power units", key="power_units"),
            _col("address", "Address"),
            _col("phy", "Phy DOT#", key="phy"),
            _col("detail_html", "", sortable=False),
        ]
        initial = [
            {"id": "spoil_rate", "desc": True},
            {"id": "spoil_in", "desc": True},
        ]
    else:
        columns = [
            _col("rank", "● Fatalities", key="rank_fat"),
            _col("address", "Address"),
            _col("fatalities", "Fatalities", key="fatalities"),
            _col("crashes", "Crashes", key="crashes"),
            _col("oos", "OOS insp", key="oos"),
            _col("basic", "BASIC alerts", key="basic"),
            _col("spoil_rate", "Yard/PU", key="spoil_rate"),
            _col("spoil_in", "Apple/PU", key="spoil_in"),
            _col("mill_score", "Mill×harm", key="mill_score"),
            _col("phy", "Phy DOT#", key="phy"),
            _col("active_pu", "Active PU", key="power_units"),
            _col("detail_html", "", sortable=False),
        ]
        initial = [{"id": "fatalities", "desc": True}]
    return {
        "rows": rows,
        "columns": columns,
        "initialSort": initial,
        "pageSize": 50,
        "pageSizeOptions": [10, 25, 50, 100, 200],
    }


def _roster_as_carriers(c: dict) -> list[dict]:
    addr = c.get("canonical_address") or ""
    out = []
    for h in _carrier_list(c.get("phy_roster")):
        if not isinstance(h, dict):
            continue
        rec = {
            "dot_number": h.get("dot_number"),
            "legal_name": h.get("legal_name"),
            "dba_name": h.get("dba_name"),
            "status_code": h.get("status_code"),
            "power_units": h.get("power_units"),
            "phone": h.get("phone") or "No Phone",
            "canonical_address": addr,
            "fatalities": int(h.get("fatalities") or 0),
            "crashes": int(h.get("crashes") or 0),
            "oos_inspections": int(h.get("oos_inspections") or 0),
            "basic_alert": bool(h.get("basic_alert")),
            "basic_flags": int(h.get("basic_flags") or 0),
        }
        for key, _, _, _, _ in BASIC_CATEGORIES:
            rec[f"basic_{key}"] = bool(h.get(f"basic_{key}"))
        out.append(rec)
    return out


def build_detail_tables(c: dict) -> list[dict]:
    from collections import defaultdict

    carriers = _roster_as_carriers(c)
    phone_groups: dict[str, list] = defaultdict(list)
    for d in carriers:
        phone_groups[d.get("phone") or "No Phone"].append(d)
    phone_groups_sorted = sorted(
        phone_groups.items(),
        key=lambda item: sum(int(x.get("power_units") or 0) for x in item[1]),
        reverse=True,
    )
    tables = shared_detail_tables(phone_groups=phone_groups_sorted)
    for t in tables:
        if t.get("rootId") == "ts-carriers":
            t["initialSort"] = [
                {"id": "fatalities", "desc": True},
                {"id": "power_units", "desc": True},
            ]
    return tables


def slug(key: str) -> str:
    return (
        str(key)
        .lower()
        .replace(":", "-")
        .replace(".", "-")
        .replace("/", "-")[:80]
    )


def _n(c: dict, key: str, default: int = 0) -> int:
    v = c.get(key)
    return default if v is None else int(v)


def _f(c: dict, key: str, default: float = 0.0) -> float:
    v = c.get(key)
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def render_index(
    clusters: list[dict],
    *,
    generated_at: str,
    db_path: str,
    kind: str = "volume",
    assets: str = "",
    w_crash: float = FAT_PER_CRASH,
    w_flag: float = FAT_PER_FLAG,
    w_oos: float = FAT_PER_OOS,
    w_flags: dict[str, float] | None = None,
) -> str:
    stack_view = kind == "stack"
    rate_view = kind == "rate"
    pobox_view = kind == "pobox"
    payload = build_index_table(clusters, kind=kind)
    nav = gallery_nav()
    if stack_view:
        title = "DOT identity farms / mill × harm"
        blurb = (
            f"{term('Mill×harm', 'mill_score')} = {term('Apple/PU', 'spoil_in')} "
            f"× {term('Phy DOT#', 'phy')}. A paperwork mill is legal; this is the "
            "vet-your-drivers stain — one bad apple times how many names share the yard. "
            "Admission is still a shared-phone farm: "
            f"{term('New vinyl', 'extra_quiet')} (power units ≤ {PAPER_PU} on a phone "
            f"whose harm DOTs are ≤ {SMALL_HARM_PU}) or ≥2 small {term('Fat DOTs', 'fat_dots')}. "
            f"{term('Sort', 'score')} is Mill×harm, then Fat DOTs, then crashes. "
            "Table: sort, search, pagination (TanStack)."
        )
        other = nav
        noscript_heads = (
            f"{_th('Rank', 'rank_score')}{_th('Mill×harm', 'mill_score')}"
            f"{_th('Apple/PU', 'spoil_in')}{_th('Phy DOT#', 'phy')}"
            f"{_th('New vinyl', 'extra_quiet')}{_th('Crashes', 'crashes')}"
            f"{_th('Fat DOTs', 'fat_dots')}{_th('Address')}{_th('')}"
        )
        noscript_rows = []
        for r in payload["rows"]:
            noscript_rows.append(
                "<tr>"
                f"<td class='n'>{int(r['rank']):,}</td>"
                f"<td class='n'>{float(r['mill_score']):.2f}</td>"
                f"<td class='n'>{float(r['spoil_in']):.4f}</td>"
                f"<td class='n'>{int(r['phy']):,}</td>"
                f"<td class='n'>{int(r['extra']):,}</td>"
                f"<td class='n'>{int(r['crashes']):,}</td>"
                f"<td class='n'>{int(r['fat_dots']):,}</td>"
                f"<td>{r['address_html']}</td>"
                f"<td>{r['detail_html']}</td>"
                "</tr>"
            )
    elif rate_view:
        title = "DOT colocator harm per power unit"
        per_crash = 1 / w_crash if w_crash else 0
        per_oos = 1 / w_oos if w_oos else 0
        cats = w_flags or FAT_PER_FLAG_CAT
        flag_bits = []
        for key, short, cat_title, *_rest in BASIC_CATEGORIES:
            ww = float(cats.get(key) or 0.0)
            if ww <= 0:
                continue
            flag_bits.append(f"{ww:.1f} per {short} ({cat_title})")
        flag_blurb = "; ".join(flag_bits) if flag_bits else f"{w_flag:.2f} pooled"
        blurb = (
            f"{term('Yard/PU', 'spoil_rate')} / {term('Apple/PU', 'spoil_in')} "
            "weight crashes, OOS, and each BASIC flag by universe-wide "
            "sum(fatalities)/sum(metric): "
            f"{w_crash:.4f} per crash (~1 death per {per_crash:.0f} crashes), "
            f"{w_oos:.4f} per OOS (~1 death per {per_oos:.0f} OOS). "
            f"Per flag: {flag_blurb}. Lit flags add. "
            "Then divide by power units (outside vs inside the max). "
            "Yard/PU and Apple/PU match on a one-truck yard; they split on mixed "
            "fleets (sort Volume, or click Apple/PU). "
            "Click a header to sort. Table: sort, search, pagination (TanStack)."
        )
        other = nav
        noscript_heads = (
            f"{_th('Yard/PU', 'spoil_rate')}{_th('Apple/PU', 'spoil_in')}"
            f"{_th('Fatalities', 'fatalities')}{_th('Crashes', 'crashes')}"
            f"{_th('BASIC', 'basic')}{_th('Power units', 'power_units')}"
            f"{_th('Address')}{_th('Phy DOT#', 'phy')}{_th('')}"
        )
        noscript_rows = []
        for r in payload["rows"]:
            noscript_rows.append(
                "<tr>"
                f"<td class='n'>{float(r['spoil_rate']):.4f}</td>"
                f"<td class='n'>{float(r['spoil_in']):.4f}</td>"
                f"<td class='n'>{int(r['fatalities']):,}</td>"
                f"<td class='n'>{int(r['crashes']):,}</td>"
                f"<td class='n'>{int(r['basic']):,}</td>"
                f"<td class='n'>{int(r['power_units']):,}</td>"
                f"<td>{r['address_html']}</td>"
                f"<td class='n'>{int(r['phy']):,}</td>"
                f"<td>{r['detail_html']}</td>"
                "</tr>"
            )
    elif pobox_view:
        title = "DOT unsafe PO Boxes"
        blurb = (
            "These 100 PO Boxes have the most crash deaths in the SMS window "
            f"(then {term('crashes', 'crashes')}, {term('OOS', 'oos')}, "
            f"{term('BASIC', 'basic')}). Volume is MCS-150 physical yards "
            f"({term('Phy DOT#', 'phy')} on an {esc('LL:')} pin). This list is the "
            "paperwork address — well-formed "
            f"{esc('PO:box:zip')} on phy or mail, unique USDOT per box. "
            "Default sort is body count (fleet mail drops). "
            f"{term('Apple/PU', 'spoil_in')} is the score per truck of the worst "
            "USDOT at the box. Click that header to float 1-truck mass-casualty "
            "events that only list a mailbox. "
            f"{term('Mill×harm', 'mill_score')} is Apple/PU × USDOT names on the box. "
            "Table: sort, search, pagination (TanStack)."
        )
        other = nav
        noscript_heads = (
            f"{_th('Fatalities', 'fatalities')}{_th('Address')}"
            f"{_th('Crashes', 'crashes')}{_th('OOS', 'oos')}"
            f"{_th('BASIC', 'basic')}{_th('Yard/PU', 'spoil_rate')}"
            f"{_th('Apple/PU', 'spoil_in')}{_th('Mill×harm', 'mill_score')}"
            f"{_th('Phy DOT#', 'phy')}{_th('Active PU', 'power_units')}{_th('')}"
        )
        noscript_rows = []
        for r in payload["rows"]:
            noscript_rows.append(
                "<tr>"
                f"<td class='n'>{int(r['fatalities']):,}</td>"
                f"<td>{r['address_html']}</td>"
                f"<td class='n'>{int(r['crashes']):,}</td>"
                f"<td class='n'>{int(r['oos']):,}</td>"
                f"<td class='n'>{int(r['basic']):,}</td>"
                f"<td class='n'>{float(r['spoil_rate']):.4f}</td>"
                f"<td class='n'>{float(r['spoil_in']):.4f}</td>"
                f"<td class='n'>{float(r['mill_score']):.2f}</td>"
                f"<td class='n'>{int(r['phy']):,}</td>"
                f"<td class='n'>{int(r['active_pu']):,}</td>"
                f"<td>{r['detail_html']}</td>"
                "</tr>"
            )
    else:
        title = "DOT unsafe physical colocators"
        blurb = (
            "These 100 yards have the most crash deaths in the SMS window "
            f"(then {term('crashes', 'crashes')}, {term('OOS', 'oos')}, "
            f"{term('BASIC', 'basic')}). Default sort is body count — FedEx, UPS, "
            "the big fleets. "
            f"{term('Apple/PU', 'spoil_in')} is the score per truck of the worst "
            "USDOT at the yard (one rotten apple). Click that header to float "
            "1-truck mass-casualty events without leaving this death-first 100. "
            f"{term('Yard/PU', 'spoil_rate')} is the same math on the whole lot. "
            f"{term('Mill×harm', 'mill_score')} is Apple/PU × physical USDOT names. "
            "Harm / PU is a different 100 (BASIC-weighted, includes 0-death yards). "
            "Table: sort, search, pagination (TanStack)."
        )
        other = nav
        noscript_heads = (
            f"{_th('Fatalities', 'fatalities')}{_th('Address')}"
            f"{_th('Crashes', 'crashes')}{_th('OOS', 'oos')}"
            f"{_th('BASIC', 'basic')}{_th('Yard/PU', 'spoil_rate')}"
            f"{_th('Apple/PU', 'spoil_in')}{_th('Mill×harm', 'mill_score')}"
            f"{_th('Phy DOT#', 'phy')}{_th('Active PU', 'power_units')}{_th('')}"
        )
        noscript_rows = []
        for r in payload["rows"]:
            noscript_rows.append(
                "<tr>"
                f"<td class='n'>{int(r['fatalities']):,}</td>"
                f"<td>{r['address_html']}</td>"
                f"<td class='n'>{int(r['crashes']):,}</td>"
                f"<td class='n'>{int(r['oos']):,}</td>"
                f"<td class='n'>{int(r['basic']):,}</td>"
                f"<td class='n'>{float(r['spoil_rate']):.4f}</td>"
                f"<td class='n'>{float(r['spoil_in']):.4f}</td>"
                f"<td class='n'>{float(r['mill_score']):.2f}</td>"
                f"<td class='n'>{int(r['phy']):,}</td>"
                f"<td class='n'>{int(r['active_pu']):,}</td>"
                f"<td>{r['detail_html']}</td>"
                "</tr>"
            )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{esc(title)} — {esc(generated_at[:10])}</title>
  <style>
{PAGE_CSS}
  </style>
</head>
<body>
  <h1>{esc(title)}</h1>
  <p class="meta">Generated {esc(generated_at)} · {esc(db_path)} · {len(clusters)} places</p>
  {other}
  <p>{blurb}</p>
  <div id="ts-table-root"></div>
  <noscript>
  <table id="clusters-table">
    <thead><tr>{noscript_heads}</tr></thead>
    <tbody>
      {"".join(noscript_rows)}
    </tbody>
  </table>
  </noscript>
  <script>
    window.__CLUSTER_TABLE__ = {_table_json(payload)};
  </script>
  {assets}
</body>
</html>
"""


def _carrier_list(value) -> list:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    return value if isinstance(value, list) else []


def _carrier_rows(items: list, *, limit: int = 200) -> str:
    rows = []
    for h in items[:limit]:
        if not isinstance(h, dict):
            continue
        pu = h.get("power_units")
        pu_s = f"{int(pu):,}" if pu is not None else "—"
        rows.append(
            "<tr>"
            f"<td>{_dot_link_html(h.get('dot_number'))}</td>"
            f"<td>{esc(h.get('legal_name') or '')}</td>"
            f"<td>{esc(h.get('phone') or '—')}</td>"
            f"<td>{esc(h.get('status_code') or '—')}</td>"
            f"<td class='n'>{pu_s}</td>"
            f"<td class='n'>{int(h.get('fatalities') or 0):,}</td>"
            f"<td class='n'>{int(h.get('crashes') or 0):,}</td>"
            f"<td class='n'>{int(h.get('oos_inspections') or 0):,}</td>"
            f"<td>{basic_flags_html(h) or ''}</td>"
            "</tr>"
        )
    return "".join(rows)


def render_detail(c: dict, *, generated_at: str, assets: str = "") -> str:
    roster_rows = _carrier_rows(_carrier_list(c.get("phy_roster")))
    addr = c.get("canonical_address") or ""
    maps = maps_url(c)
    tables = build_detail_tables(c)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{esc(c['cluster_key'])} — DOT unsafe colocator</title>
  <style>
{PAGE_CSS}
  </style>
</head>
<body>
  {gallery_nav()}
  <h1>{esc(c['cluster_key'])}</h1>
  <p class="meta">{linkify_zip_codes(addr)}
     · <a href="{esc(maps)}" target="_blank" rel="noopener">map</a>
     · ZIP {esc(c.get('zip_code') or '')}</p>
  <section class="cards">
    <div class="card"><strong>{_n(c, 'phy_carriers'):,}</strong><span>{term('Phy DOT#', 'phy')}</span></div>
    <div class="card"><strong>{_n(c, 'active_power_units'):,}</strong><span>{term('Active PU', 'power_units')}</span></div>
    <div class="card"><strong>{_n(c, 'power_units'):,}</strong><span>{term('Power units', 'power_units')}</span></div>
    <div class="card"><strong>{_n(c, 'fatalities'):,}</strong><span>{term('Fatalities', 'fatalities')}</span></div>
    <div class="card"><strong>{_n(c, 'crashes'):,}</strong><span>{term('Crashes', 'crashes')}</span></div>
    <div class="card"><strong>{_n(c, 'oos_inspections'):,}</strong><span>{term('OOS insp', 'oos')}</span></div>
    <div class="card"><strong>{_n(c, 'basic_alert_carriers'):,}</strong><span>{term('BASIC-alert', 'basic')}</span></div>
    <div class="card"><strong>{_n(c, 'crash_dots'):,}</strong><span>{term('Crash DOTs', 'crash_dots')}</span></div>
    <div class="card"><strong>{_n(c, 'fat_dots'):,}</strong><span>{term('Fat DOTs', 'fat_dots')}</span></div>
    <div class="card"><strong>{_n(c, 'extra_identities'):,}</strong><span>{term('New vinyl', 'extra_quiet')}</span></div>
    <div class="card"><strong>{_n(c, 'phone_fatalities'):,}</strong><span>{term('Phone fat', 'phone_fatalities')}</span></div>
    <div class="card"><strong>{_n(c, 'harm_phones'):,}</strong><span>{term('Harm phones', 'harm_phones')}</span></div>
    <div class="card"><strong>{_n(c, 'max_pu'):,}</strong><span>{term('Max PU', 'max_pu')}</span></div>
    <div class="card"><strong>{_f(c, 'spoil_rate'):.4f}</strong><span>{term('Yard/PU', 'spoil_rate')}</span></div>
    <div class="card"><strong>{_f(c, 'spoil_in'):.4f}</strong><span>{term('Apple/PU', 'spoil_in')}</span></div>
    <div class="card"><strong>{_f(c, 'mill_score'):.2f}</strong><span>{term('Mill×harm', 'mill_score')}</span></div>
  </section>
  <p>{term('worst fatalities', 'worst_fat')} {_n(c, 'worst_fatalities'):,} ·
     biggest shared phone {_n(c, 'biggest_phone'):,} USDOTs</p>
  <h2>DOT by shared phone</h2>
  <p class="meta">Click a phone to filter the carrier list. Census phone, status, and power units sit next to SMS harm.</p>
  <div id="ts-phone-groups" class="ts-table-root"></div>
  <h2>All USDOT numbers at this colocator</h2>
  <p class="meta">{term('DOT#', 'dot')} links: Search Carriers, map, MOTUS, SAFER.
     Default sort: fatalities, then power units.</p>
  <div id="ts-carriers" class="ts-table-root"></div>
  <noscript>
  <h3>All USDOT numbers</h3>
  <table>
    <thead>
      <tr>{_th('DOT#', 'dot')}{_th('Name')}{_th('Phone', 'phone')}{_th('Status', 'status')}
          {_th('Power units', 'power_units', cls='n')}{_th('Fatalities', 'fatalities', cls='n')}
          {_th('Crashes', 'crashes', cls='n')}{_th('OOS insp', 'oos', cls='n')}{_th('BASIC', 'basic_flag')}</tr>
    </thead>
    <tbody>
      {roster_rows or "<tr><td colspan='9'>None listed</td></tr>"}
    </tbody>
  </table>
  </noscript>
  <p class="meta">Generated {esc(generated_at)}</p>
  <script>
    window.__TS_TABLES__ = {_table_json(tables)};
  </script>
  {assets}
</body>
</html>
"""


def fetch_clusters(
    con: duckdb.DuckDBPyConnection,
    limit: int | None,
    *,
    sql: str | None = None,
) -> list[dict]:
    q = sql or cluster_sql()
    if limit is None:
        rows = con.execute(q).fetchall()
    else:
        rows = con.execute(q, [limit]).fetchall()
    cols = [d[0] for d in con.description]
    return [dict(zip(cols, row)) for row in rows]


def write_gallery(
    clusters: list[dict],
    out_dir: Path,
    *,
    db_path: str,
    stacks: list[dict] | None = None,
    rates: list[dict] | None = None,
    poboxes: list[dict] | None = None,
    blanks: list[dict] | None = None,
    blank_clusters: list[dict] | None = None,
    w_crash: float = FAT_PER_CRASH,
    w_flag: float = FAT_PER_FLAG,
    w_oos: float = FAT_PER_OOS,
    w_flags: dict[str, float] | None = None,
    weight_meta: dict | None = None,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(ZoneInfo("America/Los_Angeles")).strftime(
        "%Y-%m-%d %H:%M %Z"
    )
    stacks = stacks or []
    rates = rates or []
    poboxes = poboxes or []
    blanks = blanks or []
    blank_clusters = blank_clusters or []
    assets = tanstack_assets_html()
    (out_dir / "index.html").write_text(
        render_index(
            clusters,
            generated_at=generated_at,
            db_path=db_path,
            kind="volume",
            assets=assets,
            w_crash=w_crash,
            w_flag=w_flag,
            w_oos=w_oos,
            w_flags=w_flags,
        ),
        encoding="utf-8",
    )
    (out_dir / "stacks.html").write_text(
        render_index(
            stacks,
            generated_at=generated_at,
            db_path=db_path,
            kind="stack",
            assets=assets,
            w_crash=w_crash,
            w_flag=w_flag,
            w_oos=w_oos,
            w_flags=w_flags,
        ),
        encoding="utf-8",
    )
    (out_dir / "rates.html").write_text(
        render_index(
            rates,
            generated_at=generated_at,
            db_path=db_path,
            kind="rate",
            assets=assets,
            w_crash=w_crash,
            w_flag=w_flag,
            w_oos=w_oos,
            w_flags=w_flags,
        ),
        encoding="utf-8",
    )
    (out_dir / "poboxes.html").write_text(
        render_index(
            poboxes,
            generated_at=generated_at,
            db_path=db_path,
            kind="pobox",
            assets=assets,
            w_crash=w_crash,
            w_flag=w_flag,
            w_oos=w_oos,
            w_flags=w_flags,
        ),
        encoding="utf-8",
    )
    (out_dir / "blanks.html").write_text(
        render_blanks(
            blanks,
            generated_at=generated_at,
            db_path=db_path,
            assets=assets,
        ),
        encoding="utf-8",
    )
    by_key: dict[str, dict] = {}
    for c in list(clusters) + list(stacks) + list(rates) + list(poboxes):
        by_key[c["cluster_key"]] = c
    for c in blank_clusters:
        by_key.setdefault(c["cluster_key"], c)
    for c in by_key.values():
        name = f"unsafe-{slug(c['cluster_key'])}.html"
        (out_dir / name).write_text(
            render_detail(c, generated_at=generated_at, assets=assets),
            encoding="utf-8",
        )
    meta = {
        "generated_at": generated_at,
        "db_path": db_path,
        "volume_count": len(clusters),
        "stack_count": len(stacks),
        "rate_count": len(rates),
        "pobox_count": len(poboxes),
        "blank_count": len(blanks),
        "blank_cluster_count": len(blank_clusters),
        "detail_count": len(by_key),
        "fat_per_crash": w_crash,
        "fat_per_flag": w_flag,
        "fat_per_oos": w_oos,
        "fat_per_flag_cat": w_flags or FAT_PER_FLAG_CAT,
        "weight_probe": weight_meta or {},
    }
    (out_dir / "export_metadata.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="DOT unsafe colocator gallery")
    parser.add_argument("--db-path", default=DEFAULT_DB)
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT))
    parser.add_argument("--max-clusters", type=int, default=100)
    parser.add_argument(
        "--only",
        choices=("all", "blanks"),
        default="all",
        help="blanks: write blanks.html only (keep other gallery pages)",
    )
    args = parser.parse_args()
    con = duckdb.connect(args.db_path, read_only=True)
    try:
        census_csv = census_csv_for_db(args.db_path)
        if args.only == "blanks":
            blanks = fetch_blanks(con, census_csv)
            blank_clusters = fetch_blank_clusters(con, blanks)
            out = Path(args.out_dir)
            out.mkdir(parents=True, exist_ok=True)
            generated_at = datetime.now(ZoneInfo("America/Los_Angeles")).strftime(
                "%Y-%m-%d %H:%M %Z"
            )
            assets = tanstack_assets_html()
            (out / "blanks.html").write_text(
                render_blanks(
                    blanks,
                    generated_at=generated_at,
                    db_path=args.db_path,
                    assets=assets,
                ),
                encoding="utf-8",
            )
            for c in blank_clusters:
                name = f"unsafe-{slug(c['cluster_key'])}.html"
                (out / name).write_text(
                    render_detail(c, generated_at=generated_at, assets=assets),
                    encoding="utf-8",
                )
            patched = patch_gallery_nav(out)
            print(
                f"Wrote {len(blanks)} blank-identity USDOTs + "
                f"{len(blank_clusters)} yard details to {out / 'blanks.html'}"
                f" (nav patched on {patched} sibling pages)"
            )
            return
        w_crash, w_flag, w_oos, weight_meta = measure_fatality_weights(con)
        w_flags = weight_meta.get("fat_per_flag_cat") or FAT_PER_FLAG_CAT
        volume = fetch_clusters(
            con,
            args.max_clusters,
            sql=cluster_sql(w_crash, w_flag, w_oos, w_flags=w_flags),
        )
        stacks = fetch_clusters(
            con,
            args.max_clusters,
            sql=stack_sql(w_crash, w_flag, w_oos, w_flags=w_flags),
        )
        rates = fetch_clusters(
            con,
            args.max_clusters,
            sql=rate_sql(w_crash, w_flag, w_oos, w_flags=w_flags),
        )
        poboxes = fetch_clusters(
            con,
            args.max_clusters,
            sql=cluster_sql(
                w_crash, w_flag, w_oos, w_flags=w_flags, footprint="pobox"
            ),
        )
        blanks = fetch_blanks(con, census_csv)
        blank_clusters = fetch_blank_clusters(
            con, blanks, w_crash=w_crash, w_flag=w_flag, w_oos=w_oos, w_flags=w_flags
        )
    finally:
        con.close()
    write_gallery(
        volume,
        Path(args.out_dir),
        db_path=args.db_path,
        stacks=stacks,
        rates=rates,
        poboxes=poboxes,
        blanks=blanks,
        blank_clusters=blank_clusters,
        w_crash=w_crash,
        w_flag=w_flag,
        w_oos=w_oos,
        w_flags=w_flags,
        weight_meta=weight_meta,
    )
    flag_s = " ".join(
        f"{k}={float(w_flags.get(k) or 0):.1f}"
        for k, *_rest in BASIC_CATEGORIES
        if float(w_flags.get(k) or 0) > 0
    )
    print(
        f"Wrote {len(volume)} volume + {len(poboxes)} pobox + {len(rates)} rate "
        f"+ {len(stacks)} stack + {len(blanks)} blank to {args.out_dir} "
        f"(w_crash={w_crash:.4f} w_oos={w_oos:.4f} {flag_s})"
    )


if __name__ == "__main__":
    main()
