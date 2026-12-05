#!/usr/bin/env python3
"""Canonicalize street Addresses; ZIP-grid loose_colocator for FEC city/ZIP rows.

FEC contributor / transaction / oppexp / candidate-spending streets are city+ZIP
only. Join Zips for a 0.5° loose_colocator. Do not invent a tight LL: pin.

PAC_* and other rows with a street line run Address.canonicalize_address
(PO Box colocator, suffix expand, ZIP split, AMBIG state/ZIP). Empty VARCHAR
cells become NULL so colocator='' stops looking processed.

`--step address` calls run() first. Street-less FEC rows stay out of the
geocoding work queue (need a line1/line2).
"""

from __future__ import annotations

import argparse
import csv
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from logging_utils import log_info, log_warning
from models.address import Address
from us_zip_lookup import loose_colocator_sql

# City+ZIP only. fec_committee has a street and goes through canonicalize.
FEC_PARTIAL_TYPES = (
    "fec_contributor",
    "fec_committee_transaction",
    "fec_operating_expenditure",
    "fec_candidate_spending",
)

NO_STREET_SQL = (
    "(address_line1 IS NULL OR TRIM(address_line1) = '')"
    " AND (address_line2 IS NULL OR TRIM(address_line2) = '')"
)
HAS_STREET_SQL = (
    "((address_line1 IS NOT NULL AND TRIM(address_line1) <> '')"
    " OR (address_line2 IS NOT NULL AND TRIM(address_line2) <> ''))"
)

# Geocoding record creation needs a street. FEC partials are ZIP-grid only.
STREET_GEOCODING_WHERE = f"""
    geocoding_id IS NULL
    AND (po_box IS NULL OR po_box = '')
    AND colocator IS NULL
    AND master_id IS NULL
    AND canonical_address IS NOT NULL AND canonical_address <> ''
    AND {HAS_STREET_SQL}
"""

EMPTY_VARCHAR_COLS = (
    "colocator",
    "canonical_address",
    "po_box",
    "address_line1",
    "address_line2",
    "city",
    "state",
    "zip_code",
    "zip4",
)

ZIP_PREFIXES = [f"{i:02d}" for i in range(100)]
CANON_BATCH = 20000
LOOSE_SQL = loose_colocator_sql("z.lat", "z.lon")


def zip_prefix_batches() -> List[Tuple[str, str]]:
    """(label, WHERE fragment on Addresses.zip_code). Last bucket is leftovers."""
    batches = [(p, f"zip_code LIKE '{p}%'") for p in ZIP_PREFIXES]
    batches.append(
        (
            "other",
            "(zip_code IS NULL OR zip_code = '' "
            "OR NOT regexp_matches(zip_code, '^[0-9]{2}'))",
        )
    )
    return batches


class AddressCanonicalizeProcessor:
    def __init__(self, conn, *, checkpoint: bool = True):
        self.conn = conn
        self.checkpoint = checkpoint

    def run(self, *, streets_only: bool = False) -> Dict[str, int]:
        log_info("=== address canonicalize + FEC ZIP loose_colocator ===")
        self._ensure_schema()
        ids = self._fill_null_address_ids()
        if streets_only:
            nulled, loose = 0, 0
        else:
            nulled = self._null_empty_strings()
            loose = self._zip_loose_fec_partial()
        canon = self._canonicalize_streets()
        self._maybe_checkpoint("end")
        stats = {
            "ids_filled": ids,
            "nulled_batches": nulled,
            "zip_loose": loose,
            "canonicalized": canon,
        }
        log_info(f"address canonicalize done {stats}")
        return stats

    def _fill_null_address_ids(self) -> int:
        n = self.conn.execute(
            "SELECT COUNT(*) FROM Addresses WHERE address_id IS NULL"
        ).fetchone()[0]
        if not n:
            return 0
        self.conn.execute(
            "UPDATE Addresses SET address_id = uuidv7() WHERE address_id IS NULL"
        )
        log_info(f"  stamped address_id on {n:,} rows")
        self._maybe_checkpoint("address_id")
        return n

    def _ensure_schema(self) -> None:
        self.conn.execute(
            "ALTER TABLE Addresses ADD COLUMN IF NOT EXISTS loose_colocator VARCHAR"
        )

    def _maybe_checkpoint(self, label: str) -> None:
        if not self.checkpoint:
            return
        try:
            self.conn.execute("CHECKPOINT")
        except Exception as exc:
            log_warning(f"CHECKPOINT skipped after {label}: {exc}")

    def _null_empty_strings(self) -> int:
        """Turn '' into NULL on address VARCHAR fields, by type + ZIP prefix."""
        types = list(FEC_PARTIAL_TYPES) + ["fec_committee"]
        sets = ", ".join(f"{c} = NULLIF(TRIM({c}), '')" for c in EMPTY_VARCHAR_COLS)
        empty_any = " OR ".join(f"{c} = ''" for c in EMPTY_VARCHAR_COLS)
        n_batch = 0
        for at in types:
            for _label, zip_where in zip_prefix_batches():
                self.conn.execute(
                    f"""
                    UPDATE Addresses SET {sets}
                    WHERE address_type = ?
                      AND ({empty_any})
                      AND {zip_where}
                    """,
                    [at],
                )
                n_batch += 1
            log_info(f"  nulled empty strings type={at}")
            self._maybe_checkpoint(f"null_{at}")
        return n_batch

    def _zip_loose_fec_partial(self) -> int:
        """FEC city+ZIP rows: 0.5° grid from Zips.lat/lon. No tight colocator."""
        total = 0
        for at in FEC_PARTIAL_TYPES:
            for _label, zip_where in zip_prefix_batches():
                self.conn.execute(
                    f"""
                    UPDATE Addresses a
                    SET loose_colocator = {LOOSE_SQL}
                    FROM Zips z
                    WHERE a.address_type = ?
                      AND {NO_STREET_SQL}
                      AND (a.loose_colocator IS NULL OR TRIM(a.loose_colocator) = '')
                      AND a.zip_code = z.zip
                      AND z.lat IS NOT NULL AND z.lon IS NOT NULL
                      AND {zip_where}
                    """,
                    [at],
                )
            n = self.conn.execute(
                f"""
                SELECT COUNT(*) FROM Addresses
                WHERE address_type = ?
                  AND {NO_STREET_SQL}
                  AND loose_colocator IS NOT NULL
                """,
                [at],
            ).fetchone()[0]
            total += n
            log_info(f"  ZIP loose_colocator type={at} filled={n:,}")
            self._maybe_checkpoint(f"loose_{at}")
        return total

    def _canonicalize_streets(self) -> int:
        rows = self.conn.execute(
            f"""
            SELECT address_id, name, address_line1, address_line2, city, state,
                   zip_code, zip4, po_box, colocator, address_type
            FROM Addresses
            WHERE geocoding_id IS NULL
              AND (canonical_address IS NULL OR canonical_address = '')
              AND {HAS_STREET_SQL}
            """
        ).fetchall()
        if not rows:
            log_info("  canonicalize streets: 0 rows")
            return 0
        log_info(f"  canonicalize streets: {len(rows):,} rows")
        tmp_dir = os.environ.get(
            "DUCKDB_TEMP_DIRECTORY", tempfile.gettempdir()
        )
        os.makedirs(tmp_dir, exist_ok=True)
        tsv = Path(tmp_dir) / f"canon_upd_{uuid.uuid4().hex}.tsv"
        cols = [
            "address_id",
            "canonical_address",
            "po_box",
            "colocator",
            "zip_code",
            "zip4",
            "state",
            "address_line1",
            "address_line2",
        ]
        try:
            with tsv.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
                writer.writerow(cols)
                for row in rows:
                    writer.writerow(self._canon_tsv_row(row))
            self.conn.execute("DROP TABLE IF EXISTS canon_upd")
            self.conn.execute(
                """
                CREATE TEMP TABLE canon_upd AS
                SELECT * FROM read_csv(?, header := true, delim := chr(9),
                    quote := '"', escape := '"', all_varchar := true,
                    parallel := false)
                """,
                [str(tsv)],
            )
            self.conn.execute(
                """
                UPDATE Addresses a
                SET canonical_address = NULLIF(u.canonical_address, ''),
                    po_box = NULLIF(u.po_box, ''),
                    colocator = NULLIF(u.colocator, ''),
                    zip_code = NULLIF(u.zip_code, ''),
                    zip4 = NULLIF(u.zip4, ''),
                    state = NULLIF(u.state, ''),
                    address_line1 = NULLIF(u.address_line1, ''),
                    address_line2 = NULLIF(u.address_line2, '')
                FROM canon_upd u
                WHERE CAST(a.address_id AS VARCHAR) = u.address_id
                """
            )
            updated = self.conn.execute(
                """
                SELECT COUNT(*) FROM Addresses a
                JOIN canon_upd u ON CAST(a.address_id AS VARCHAR) = u.address_id
                WHERE a.canonical_address IS NOT NULL AND a.canonical_address <> ''
                """
            ).fetchone()[0]
            self.conn.execute("DROP TABLE IF EXISTS canon_upd")
        finally:
            try:
                tsv.unlink()
            except OSError:
                pass
        log_info(f"  canonicalize streets updated {updated:,} / {len(rows):,}")
        return updated

    @staticmethod
    def _canon_tsv_row(row: Sequence[Any]) -> List[str]:
        (
            address_id,
            name,
            line1,
            line2,
            city,
            state,
            zip_code,
            zip4,
            po_box,
            colocator,
            address_type,
        ) = row
        addr = Address(
            address_id=address_id,
            name=name or "",
            address_line1=line1,
            address_line2=line2,
            city=city,
            state=state,
            zip_code=zip_code,
            zip4=zip4,
            po_box=po_box,
            colocator=colocator,
            address_type=address_type or "filer",
        )
        addr.canonicalize_address()
        def cell(val: Optional[str]) -> str:
            return "" if val is None else str(val)
        return [
            str(address_id),
            cell(addr.canonical_address),
            cell(addr.po_box),
            cell(addr.colocator),
            cell(addr.zip_code),
            cell(addr.zip4),
            cell(addr.state),
            cell(addr.address_line1),
            cell(addr.address_line2),
        ]


def run_on_path(db_path: str, *, streets_only: bool = False) -> Dict[str, int]:
    import duckdb

    mem = os.environ.get("DUCKDB_MEMORY_LIMIT", "12GB")
    tmp = os.environ.get("DUCKDB_TEMP_DIRECTORY")
    config = {
        "memory_limit": mem,
        "threads": os.environ.get("DUCKDB_THREADS", "1"),
        "preserve_insertion_order": "false",
    }
    conn = duckdb.connect(db_path, config=config)
    try:
        if tmp:
            os.makedirs(tmp, exist_ok=True)
            conn.execute(f"SET temp_directory='{tmp}'")
            conn.execute("SET max_temp_directory_size='200GB'")
        return AddressCanonicalizeProcessor(conn).run(streets_only=streets_only)
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Canonicalize street Addresses; ZIP loose_colocator for FEC partials"
    )
    parser.add_argument(
        "--db-path",
        default=os.environ.get("DB", "/Volumes/Data/final/irs990.duckdb"),
    )
    parser.add_argument(
        "--streets-only",
        action="store_true",
        help="Skip FEC empty-string NULL and ZIP loose; stamp ids + canonicalize streets",
    )
    args = parser.parse_args()
    stats = run_on_path(args.db_path, streets_only=args.streets_only)
    print(stats, flush=True)


if __name__ == "__main__":
    main()
