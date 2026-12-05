#!/usr/bin/env python3
"""FEC bulk zip naming and data-dir env (no network)."""

import os
import unittest
from pathlib import Path

import duckdb

from fec_processor import (
    FEC_FILE_TYPES,
    FECProcessor,
    cycle_zip_names,
    default_data_dir,
    extract_is_stale,
    force_ingest_enabled,
    ingest_is_stale,
    ingest_marker_path,
    parse_cycles,
    parse_only_prefixes,
    should_reload_cycle,
    write_extract_marker,
    write_ingest_marker,
    zip_url,
)


class TestFecNaming(unittest.TestCase):
    def test_cycle_zip_names_2024(self):
        self.assertEqual(
            cycle_zip_names(2024),
            ["cm24.zip", "indiv24.zip", "oth24.zip", "pas224.zip", "oppexp24.zip"],
        )

    def test_cycle_zip_names_2026(self):
        self.assertEqual(
            cycle_zip_names(2026),
            ["cm26.zip", "indiv26.zip", "oth26.zip", "pas226.zip", "oppexp26.zip"],
        )

    def test_zip_url(self):
        self.assertEqual(
            zip_url(2024, "indiv24.zip"),
            "https://www.fec.gov/files/bulk-downloads/2024/indiv24.zip",
        )

    def test_parse_cycles(self):
        self.assertEqual(parse_cycles("2024,2026"), [2024, 2026])
        self.assertIsNone(parse_cycles(""))
        self.assertIsNone(parse_cycles("nope"))

    def test_reload_when_extract_stale_or_downloaded(self):
        # unzip / join-fix only. DuckDB replace follows ingest_is_stale.
        self.assertTrue(should_reload_cycle(False, True))
        self.assertTrue(should_reload_cycle(True, False))
        self.assertFalse(should_reload_cycle(False, False))

    def test_extract_marker_tracks_zip_identity(self):
        import tempfile

        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            z = d / "cm24.zip"
            t = d / "cm.txt"
            z.write_bytes(b"zip")
            t.write_bytes(b"txt")
            self.assertTrue(extract_is_stale(z, t))
            write_extract_marker(z, t)
            self.assertFalse(extract_is_stale(z, t))
            z.write_bytes(b"zip2")
            self.assertTrue(extract_is_stale(z, t))

    def test_ingest_marker_stale_until_written(self):
        import tempfile

        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            z = d / "indiv24.zip"
            z.write_bytes(b"zip")
            marker = ingest_marker_path(d, "fec_raw_individuals", 2024)
            self.assertTrue(ingest_is_stale(z, marker))
            write_ingest_marker(z, marker)
            self.assertFalse(ingest_is_stale(z, marker))

    def test_batched_delete_clears_cycle(self):
        con = duckdb.connect(":memory:")
        con.execute("CREATE TABLE owners (id INTEGER, report_year INTEGER)")
        con.execute(
            "CREATE TABLE Addresses (address_id INTEGER, address_type VARCHAR, owner_id INTEGER)"
        )
        con.execute("INSERT INTO owners VALUES (1, 2024), (2, 2024), (3, 2022)")
        con.execute(
            "INSERT INTO Addresses VALUES (10, 'fec_individual_contribution', 1), "
            "(11, 'fec_individual_contribution', 2), (12, 'other', 1)"
        )
        proc = FECProcessor.__new__(FECProcessor)
        proc._batched_delete(
            con,
            table="Addresses",
            pk="address_id",
            id_select=(
                "SELECT a.address_id FROM Addresses a "
                "INNER JOIN owners o ON a.owner_id = o.id "
                "WHERE a.address_type = ? AND o.report_year = ?"
            ),
            params=("fec_individual_contribution", 2024),
            label="addr",
            batch=1,
        )
        proc._batched_delete(
            con,
            table="owners",
            pk="id",
            id_select="SELECT id FROM owners WHERE report_year = ?",
            params=(2024,),
            label="owners",
            batch=1,
        )
        years = [r[0] for r in con.execute("SELECT report_year FROM owners").fetchall()]
        self.assertEqual(years, [2022])
        left = con.execute("SELECT address_id FROM Addresses ORDER BY address_id").fetchall()
        self.assertEqual(left, [(12,)])

    def test_rewrite_keep_clears_cycle(self):
        import tempfile

        con = duckdb.connect(":memory:")
        con.execute("CREATE TABLE owners (id INTEGER, report_year INTEGER, name VARCHAR)")
        con.execute(
            "CREATE TABLE Addresses ("
            "address_id INTEGER, address_type VARCHAR, owner_id INTEGER, city VARCHAR)"
        )
        con.execute(
            "INSERT INTO owners VALUES (1, 2026, 'drop'), (2, 2026, 'drop2'), (3, 2024, 'keep')"
        )
        con.execute(
            "INSERT INTO Addresses VALUES "
            "(10, 'fec_contributor', 1, 'Boston'), "
            "(11, 'fec_contributor', 2, 'Austin'), "
            "(12, 'fec_contributor', 3, 'Denver'), "
            "(13, 'charity', 1, 'Boston')"
        )
        with tempfile.TemporaryDirectory() as raw:
            proc = FECProcessor.__new__(FECProcessor)
            proc.data_dir = Path(raw)
            proc._delete_cycle(
                con,
                "fec_contributor",
                "owners",
                2026,
                rewrite_min=1,
            )
            leftovers = list(Path(raw).glob("_fec_keep_*"))
        years = [r[0] for r in con.execute("SELECT report_year FROM owners").fetchall()]
        self.assertEqual(years, [2024])
        left = con.execute(
            "SELECT address_id FROM Addresses ORDER BY address_id"
        ).fetchall()
        self.assertEqual(left, [(12,), (13,)])
        self.assertEqual(leftovers, [])

    def test_rewrite_keep_survives_quotes_in_name(self):
        import tempfile

        con = duckdb.connect(":memory:")
        con.execute("CREATE TABLE owners (id INTEGER, report_year INTEGER, name VARCHAR)")
        con.execute(
            "CREATE TABLE Addresses ("
            "address_id INTEGER, address_type VARCHAR, owner_id INTEGER, city VARCHAR)"
        )
        con.execute(
            "INSERT INTO owners VALUES (1, 2026, 'drop'), (3, 2024, 'B & P \"TOWING\", INC.')"
        )
        con.execute(
            "INSERT INTO Addresses VALUES "
            "(10, 'fec_contributor', 1, 'Boston'), "
            "(12, 'fec_contributor', 3, '\"\"')"
        )
        with tempfile.TemporaryDirectory() as raw:
            proc = FECProcessor.__new__(FECProcessor)
            proc.data_dir = Path(raw)
            proc._delete_cycle(
                con,
                "fec_contributor",
                "owners",
                2026,
                rewrite_min=1,
            )
        names = [r[0] for r in con.execute("SELECT name FROM owners").fetchall()]
        self.assertEqual(names, ['B & P "TOWING", INC.'])
        cities = [r[0] for r in con.execute("SELECT city FROM Addresses").fetchall()]
        self.assertEqual(cities, ['""'])

    def test_copy_empty_contributor_name(self):
        from database_operations import insert_tsv_via_copy, write_bulk_tsv

        con = duckdb.connect(":memory:")
        con.execute(
            """
            CREATE TABLE fec_individual_contributions (
                id VARCHAR,
                fec_sub_id VARCHAR NOT NULL,
                fec_cmte_id VARCHAR NOT NULL,
                contributor_name VARCHAR NOT NULL,
                contribution_amount DOUBLE NOT NULL,
                report_year INTEGER NOT NULL
            )
            """
        )
        cols = [
            "id",
            "fec_sub_id",
            "fec_cmte_id",
            "contributor_name",
            "contribution_amount",
            "report_year",
        ]
        types = ["VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR", "DOUBLE", "INTEGER"]
        path = write_bulk_tsv(cols, [("u", "s1", "C001", "", 0.0, 2024)])
        insert_tsv_via_copy(con, "fec_individual_contributions", cols, types, path)
        name = con.execute(
            "SELECT contributor_name FROM fec_individual_contributions"
        ).fetchone()[0]
        self.assertEqual(name, "")

    def test_data_dir_env(self):
        prev = os.environ.get("FEC_DATA_DIR")
        os.environ["FEC_DATA_DIR"] = "/tmp/fec-test-dir"
        try:
            self.assertEqual(default_data_dir("/Volumes/Data/final"), Path("/tmp/fec-test-dir"))
        finally:
            if prev is None:
                del os.environ["FEC_DATA_DIR"]
            else:
                os.environ["FEC_DATA_DIR"] = prev

    def test_cm_expected_fields_match_header(self):
        by_prefix = {t[1]: t[2] for t in FEC_FILE_TYPES}
        self.assertEqual(by_prefix["cm"], 15)
        self.assertEqual(by_prefix["indiv"], 21)
        self.assertEqual(by_prefix["oth"], 21)
        self.assertEqual(by_prefix["pas2"], 22)
        self.assertEqual(by_prefix["oppexp"], 25)

    def test_parse_only_and_force(self):
        self.assertIsNone(parse_only_prefixes(""))
        self.assertEqual(parse_only_prefixes("cm"), {"cm"})
        self.assertEqual(parse_only_prefixes("cm,indiv"), {"cm", "indiv"})
        self.assertFalse(force_ingest_enabled(""))
        self.assertTrue(force_ingest_enabled("1"))

    def test_cm_line_fixer_keeps_third_committee(self):
        import tempfile

        def row(cmte_id, name):
            # 15 fields / 14 pipes — real cm.txt layout
            return "|".join(
                [
                    cmte_id,
                    name,
                    "TREAS",
                    "PO BOX 1",
                    "",
                    "BOSTON",
                    "MA",
                    "02196",
                    "U",
                    "V",
                    "",
                    "M",
                    "",
                    "NONE",
                    "",
                ]
            )

        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            src = d / "cm.txt"
            src.write_text(
                "\n".join(
                    [
                        row("C00401083", "FIRST PAC"),
                        row("C00401125", "SECOND PAC"),
                        row("C00401224", "ACTBLUE"),
                        row("C00873851", "MOONEYHAM"),
                        row("C00873877", "SOLIDARITY"),
                        row("C00873893", "TRUMP NATIONAL COMMITTEE JFC, INC."),
                    ]
                )
                + "\n",
                encoding="latin1",
            )
            header = (
                "CMTE_ID|CMTE_NM|TRES_NM|CMTE_ST1|CMTE_ST2|CMTE_CITY|CMTE_ST|"
                "CMTE_ZIP|CMTE_DSGN|CMTE_TP|CMTE_PTY_AFFILIATION|CMTE_FILING_FREQ|"
                "ORG_TP|CONNECTED_ORG_NM|CAND_ID"
            )
            proc = FECProcessor.__new__(FECProcessor)
            fixed = proc._fix_dangling_lines(src, 15, header)
            lines = fixed.read_text(encoding="utf-8").splitlines()
            ids = [ln.split("|")[0] for ln in lines[1:]]
            self.assertEqual(len(ids), 6)
            self.assertIn("C00401224", ids)
            self.assertIn("C00873893", ids)
            glued = proc._fix_dangling_lines(src, 31, header)
            glued_ids = [ln.split("|")[0] for ln in glued.read_text(encoding="utf-8").splitlines()[1:]]
            self.assertNotIn("C00401224", glued_ids)
            self.assertNotIn("C00873893", glued_ids)


if __name__ == "__main__":
    unittest.main()
