#!/usr/bin/env python3
"""FEC ZIP loose_colocator + street canonicalize + empty-string NULL."""

import unittest
import uuid

import duckdb

from address_canonicalize_processor import (
    STREET_GEOCODING_WHERE,
    AddressCanonicalizeProcessor,
)
from us_zip_lookup import loose_colocator_sql


def _mem():
    conn = duckdb.connect(":memory:")
    conn.execute(
        """
        CREATE TABLE Addresses (
            address_id UUID,
            name VARCHAR,
            address_line1 VARCHAR,
            address_line2 VARCHAR,
            city VARCHAR,
            state VARCHAR,
            zip_code VARCHAR,
            zip4 VARCHAR,
            po_box VARCHAR,
            canonical_address VARCHAR,
            address_type VARCHAR,
            geocoding_id UUID,
            master_id UUID,
            colocator VARCHAR,
            loose_colocator VARCHAR
        )
        """
    )
    conn.execute("CREATE TABLE Zips (zip VARCHAR PRIMARY KEY, lat DOUBLE, lon DOUBLE)")
    conn.execute("INSERT INTO Zips VALUES ('02143', 42.3876, -71.0995)")
    return conn


class AddressCanonicalizeProcessorTest(unittest.TestCase):
    def test_loose_sql_half_degree(self):
        conn = duckdb.connect(":memory:")
        expr = loose_colocator_sql("42.3876", "-71.0995")
        got = conn.execute(f"SELECT {expr}").fetchone()[0]
        self.assertEqual(got, "LL:42.5:-71.0")

    def test_fec_partial_zip_loose_and_null_empty(self):
        conn = _mem()
        aid = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO Addresses (
                address_id, name, address_line1, city, state, zip_code,
                canonical_address, address_type, colocator, po_box
            ) VALUES (?, 'JANE Q', '', 'SOMERVILLE', 'MA', '02143',
                      'Somerville, Ma, 02143', 'fec_contributor', '', '')
            """,
            [aid],
        )
        AddressCanonicalizeProcessor(conn, checkpoint=False).run()
        row = conn.execute(
            """
            SELECT colocator, po_box, address_line1, loose_colocator, canonical_address
            FROM Addresses WHERE address_id = ?
            """,
            [aid],
        ).fetchone()
        self.assertIsNone(row[0])
        self.assertIsNone(row[1])
        self.assertIsNone(row[2])
        self.assertEqual(row[3], "LL:42.5:-71.0")
        self.assertEqual(row[4], "Somerville, Ma, 02143")
        queued = conn.execute(
            f"SELECT COUNT(*) FROM Addresses WHERE {STREET_GEOCODING_WHERE}"
        ).fetchone()[0]
        self.assertEqual(queued, 0)

    def test_pac_street_canonicalizes_po_box(self):
        conn = _mem()
        aid = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO Addresses (
                address_id, name, address_line1, city, state, zip_code,
                address_type
            ) VALUES (?, 'PAC ONE', 'PO Box 445', 'Austin', 'TX', '78701',
                      'PAC_mailing')
            """,
            [aid],
        )
        AddressCanonicalizeProcessor(conn, checkpoint=False).run()
        row = conn.execute(
            """
            SELECT canonical_address, po_box, colocator
            FROM Addresses WHERE address_id = ?
            """,
            [aid],
        ).fetchone()
        self.assertTrue(row[0])
        self.assertEqual(row[1], "445")
        self.assertEqual(row[2], "PO:445:78701")
        queued = conn.execute(
            f"SELECT COUNT(*) FROM Addresses WHERE {STREET_GEOCODING_WHERE}"
        ).fetchone()[0]
        self.assertEqual(queued, 0)

    def test_null_address_id_is_stamped_then_canonicalized(self):
        conn = _mem()
        conn.execute(
            """
            INSERT INTO Addresses (
                address_id, name, address_line1, city, state, zip_code,
                address_type
            ) VALUES (NULL, 'PAC THREE', '728 W Edna Place', 'Covina', 'CA',
                      '91722', 'PAC_contact')
            """
        )
        stats = AddressCanonicalizeProcessor(conn, checkpoint=False).run(
            streets_only=True
        )
        self.assertEqual(stats["ids_filled"], 1)
        row = conn.execute(
            """
            SELECT address_id, canonical_address FROM Addresses
            WHERE address_type = 'PAC_contact'
            """
        ).fetchone()
        self.assertIsNotNone(row[0])
        self.assertIn("Covina", row[1])

    def test_street_without_po_enters_geocoding_queue(self):
        conn = _mem()
        aid = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO Addresses (
                address_id, name, address_line1, city, state, zip_code,
                address_type
            ) VALUES (?, 'PAC TWO', '10420 173rd Ave SW', 'Rochester', 'WA',
                      '98579', 'PAC_mailing')
            """,
            [aid],
        )
        AddressCanonicalizeProcessor(conn, checkpoint=False).run()
        queued = conn.execute(
            f"SELECT COUNT(*) FROM Addresses WHERE {STREET_GEOCODING_WHERE}"
        ).fetchone()[0]
        self.assertEqual(queued, 1)
        canon = conn.execute(
            "SELECT canonical_address FROM Addresses WHERE address_id = ?",
            [aid],
        ).fetchone()[0]
        self.assertIn("Rochester", canon)


if __name__ == "__main__":
    unittest.main()
