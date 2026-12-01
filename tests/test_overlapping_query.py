"""The overlapping-pairs query, checked against CDS rows read from the RefSeq phage MS2 GFF3."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_duckdb import build_database
from convert_features import import_source
from query_duckdb import overlapping_pairs

SOURCE = ROOT / "corpus/sources/ncbi-refseq/NC_001417.2_2026-10-30.gff3"
URI = "https://github.com/turbomam/feature-table-corpus/blob/main/corpus/sources/ncbi-refseq/NC_001417.2_2026-10-30.gff3"
SEQID = "NC_001417.2"

# Read from the CDS rows of the source file (columns 4, 5 and 7, and the ID attribute, which the
# importer keeps as feature_id), not from query output.
# CDSs YP_009640125.1 (1335..1727), YP_009640126.1 (1678..1905) and
# YP_009640127.1 (1761..3398) overlap in two pairs. YP_009640124.1 (130..1311) overlaps none.
EXPECTED = [
    ("cds-YP_009640125.1", "cds-YP_009640126.1", 1678, 1727, 50, "+", "+"),
    ("cds-YP_009640126.1", "cds-YP_009640127.1", 1761, 1905, 145, "+", "+"),
]


class OverlappingQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        bundle = import_source(SOURCE.read_bytes(), profile="gff3-contig/4.0.0", reference_context="refseq:" + SEQID,
                               source_uri=URI, metadata_profile="ncbi")
        data, cls.db = Path(cls.tmp.name) / "dataset.json", Path(cls.tmp.name) / "features.duckdb"
        data.write_text(json.dumps(bundle["dataset"]))
        build_database(ROOT / "model/schema/ber_feature_model.yaml", data, cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def query(self, *args, **kwargs):
        with duckdb.connect(str(self.db), read_only=True) as con:
            return overlapping_pairs(con, *args, **kwargs)

    def test_ms2_overlapping_cds_pairs(self):
        rows = self.query(SEQID)
        got = [(r["feature_a"], r["feature_b"], r["overlap_start"], r["overlap_end"], r["overlap_bases"],
                r["strand_a"], r["strand_b"]) for r in rows]
        self.assertEqual(got, EXPECTED)

    def test_a_type_with_no_overlaps_returns_nothing(self):
        self.assertEqual(self.query(SEQID, feature_type="no-such-type"), [])

    def test_uncertain_endpoints_are_refused(self):
        # The hypothetical protein's start made uncertain, as INSDC writes <1678..1905.
        location = {"operator": "single", "parts": [{"seqid": SEQID, "start": 1678, "end": 1905, "strand": "+",
                                                       "start_status": "before", "end_status": "exact"}]}
        with tempfile.TemporaryDirectory() as work:
            copy = Path(work) / "changed.duckdb"
            shutil.copy(self.db, copy)
            with duckdb.connect(str(copy)) as con:
                con.execute("UPDATE sequence_feature SET location = ?::JSON WHERE feature_id = 'cds-YP_009640126.1'",
                            [json.dumps(location)])
                with self.assertRaisesRegex(ValueError, "uncertain"):
                    overlapping_pairs(con, SEQID)
                # Other feature types on the same contig are still answered.
                self.assertIsInstance(overlapping_pairs(con, SEQID, feature_type="gene"), list)

    def test_protein_reference_is_refused(self):
        with duckdb.connect(":memory:") as con:
            con.execute("CREATE TABLE contig (contig_id VARCHAR, topology VARCHAR)")
            con.execute("CREATE TABLE sequence_feature (feature_id VARCHAR, seqid VARCHAR, type VARCHAR, "
                        "coordinate_system VARCHAR, start BIGINT, \"end\" BIGINT, strand VARCHAR, location JSON)")
            con.execute("INSERT INTO sequence_feature VALUES ('p1', 'cds1', 'PF00001', 'protein', 1, 10, NULL, NULL)")
            with self.assertRaises(ValueError):
                overlapping_pairs(con, "cds1")

    def test_circular_contig_is_refused(self):
        with duckdb.connect(":memory:") as con:
            con.execute("CREATE TABLE contig (contig_id VARCHAR, topology VARCHAR)")
            con.execute("INSERT INTO contig VALUES ('c1', 'circular')")
            with self.assertRaises(ValueError):
                overlapping_pairs(con, "c1")


if __name__ == "__main__":
    unittest.main()
