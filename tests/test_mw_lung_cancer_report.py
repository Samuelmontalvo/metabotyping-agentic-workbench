"""Regression tests for the review-gated MW lung-cancer report."""

from __future__ import annotations

import csv
import hashlib
import json
import unittest
from collections import Counter
from pathlib import Path

from scripts.build_mw_lung_cancer_report import (
    CATEGORY_IDS,
    HUMAN_PARTICIPANT_OR_PATIENT_DERIVED,
    HUMAN_SERIES_GROUPS,
    build_rat_near_miss_records,
    build_reviewed_records,
    render_report,
)

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "live" / "lung_cancer_search"
REPORT = ROOT / "reports_live" / "lung_cancer" / "mw_lung_cancer_human_rat_report.md"
REVIEWED = DATA_DIR / "mw_lung_cancer_reviewed.csv"
RAT_NEAR_MISSES = DATA_DIR / "rat_near_misses.csv"
MANIFEST = DATA_DIR / "manifest.json"


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MWLungCancerReportTests(unittest.TestCase):
    def test_review_partition_is_exact_and_disjoint(self):
        observed: set[str] = set()
        for category, ids in CATEGORY_IDS.items():
            with self.subTest(category=category):
                self.assertFalse(observed & set(ids))
            observed.update(ids)

        self.assertEqual(len(observed), 75)
        self.assertEqual(
            {category: len(ids) for category, ids in CATEGORY_IDS.items()},
            {
                "human_participant_or_patient_derived": 30,
                "human_in_vitro_cell": 21,
                "species_identity_unresolved_blocked": 1,
                "human_adjacent_false_positive": 1,
                "mouse_lung_cancer_candidate_not_rat": 19,
                "mouse_adjacent_false_positive": 3,
            },
        )

    def test_provisional_human_families_cover_human_set_once(self):
        flattened = [study_id for group in HUMAN_SERIES_GROUPS for study_id in group]
        self.assertEqual(len(flattened), len(set(flattened)))
        self.assertEqual(set(flattened), set(HUMAN_PARTICIPANT_OR_PATIENT_DERIVED))
        self.assertEqual(len(HUMAN_SERIES_GROUPS), 21)
        self.assertTrue(
            {"ST002120", "ST002996"} <= next(
                set(group)
                for group in HUMAN_SERIES_GROUPS
                if "ST002120" in group
            )
        )

    def test_current_title_set_is_a_subset_of_source_inclusive_set(self):
        reviewed, context = build_reviewed_records(ROOT)
        reviewed_ids = {row["study_id"] for row in reviewed}
        provenance = json.loads((DATA_DIR / "provenance.json").read_text())
        self.assertEqual(len(reviewed_ids), 77)
        self.assertEqual(len(context["core_reviewed_ids"]), 75)
        self.assertEqual(
            len(context["current_title_ids"]), provenance["unique_candidate_count"]
        )
        self.assertLess(context["current_title_ids"], context["core_reviewed_ids"])
        self.assertEqual(len(context["supplemental_source_inclusive_ids"]), 17)
        self.assertEqual(context["supplemental_project_metadata_only_ids"], {"ST000076"})
        self.assertEqual(context["supplemental_post_snapshot_ids"], {"ST005114"})
        self.assertEqual(
            reviewed_ids - context["core_reviewed_ids"],
            {"ST000076", "ST005114"},
        )

    def test_key_review_decisions_remain_explicit(self):
        reviewed, _ = build_reviewed_records(ROOT)
        by_id = {row["study_id"]: row for row in reviewed}
        self.assertEqual(
            by_id["ST001527"]["review_class"],
            "human_participant_or_patient_derived",
        )
        self.assertIn("patient-derived NSCLC core biopsies", by_id["ST001527"]["review_note"])
        self.assertIn("AN002548/mwtab/json", by_id["ST001527"]["classification_evidence_urls"])
        self.assertEqual(
            by_id["ST001527"]["reviewed_biospecimen_context"],
            "Patient-derived NSCLC core-biopsy material, incubated ex vivo",
        )
        self.assertEqual(
            by_id["ST001527"]["reviewed_context_status"],
            "current_mwtab_metadata_supported_requires_human_review",
        )
        self.assertEqual(
            by_id["ST000104"]["inclusion_status"], "adjacent_human_risk_context"
        )
        self.assertEqual(
            by_id["ST004375"]["inclusion_status"],
            "blocked_pending_species_resolution",
        )
        self.assertIn("393P", by_id["ST004375"]["review_note"])
        self.assertEqual(
            by_id["ST004375"]["review_class"],
            "species_identity_unresolved_blocked",
        )
        self.assertIn(
            "AN007310/mwtab/json",
            by_id["ST004375"]["classification_evidence_urls"],
        )
        self.assertNotIn(
            "PMC6521201", by_id["ST004375"]["classification_evidence_urls"]
        )
        self.assertEqual(by_id["ST002120"]["series_id"], by_id["ST002996"]["series_id"])
        self.assertEqual(
            by_id["ST000076"]["review_class"],
            "human_in_vitro_cell_project_metadata_only",
        )
        self.assertIn("CESB Lung Cancer Project", by_id["ST000076"]["review_note"])
        self.assertEqual(
            by_id["ST005114"]["review_class"],
            "human_in_vitro_cell_post_snapshot_factor_verified",
        )
        self.assertIn("A549, NCI-H1299, NCI-H441", by_id["ST005114"]["review_note"])
        self.assertIn("structured source:", by_id["ST005114"]["mw_sample_source"])
        self.assertEqual(
            by_id["ST005114"]["reviewed_context_status"],
            "aggregate_factor_supported_requires_human_review",
        )

    def test_checked_in_catalog_and_rat_near_misses_match_builder(self):
        expected, context = build_reviewed_records(ROOT)
        observed = _csv_rows(REVIEWED)
        self.assertEqual(observed, expected)
        self.assertIn("mw_sample_source", observed[0])
        self.assertNotIn("sample_matrix", observed[0])
        self.assertEqual(
            Counter(row["review_class"] for row in observed),
            Counter(
                {
                    **{category: len(ids) for category, ids in CATEGORY_IDS.items()},
                    "human_in_vitro_cell_project_metadata_only": 1,
                    "human_in_vitro_cell_post_snapshot_factor_verified": 1,
                }
            ),
        )

        expected_rat = build_rat_near_miss_records(context["rat_audit"])
        observed_rat = _csv_rows(RAT_NEAR_MISSES)
        self.assertEqual(observed_rat, expected_rat)
        expected_lung = len(
            context["rat_audit"]["near_misses"][
                "rat_lung_or_pulmonary_context_without_oncology_evidence"
            ]
        )
        expected_cancer = len(
            context["rat_audit"]["near_misses"][
                "rat_oncology_records_without_lung_evidence"
            ]
        )
        self.assertEqual(len(observed_rat), expected_lung + expected_cancer)
        self.assertEqual(
            Counter(row["near_miss_class"] for row in observed_rat),
            Counter(
                {
                    "rat_lung_context_oncology_not_established": expected_lung,
                    "rat_oncology_lung_context_not_established": expected_cancer,
                }
            ),
        )

    def test_report_is_current_deterministic_render(self):
        reviewed, context = build_reviewed_records(ROOT)
        rat_rows = build_rat_near_miss_records(context["rat_audit"])
        expected = render_report(reviewed, rat_rows, context)
        observed = REPORT.read_text(encoding="utf-8")
        self.assertEqual(observed, expected)
        self.assertIn("No rat records met the structured lung-plus-oncology candidate rule", observed)
        self.assertIn("Mouse records are not rat evidence", observed)
        self.assertIn("MW sample rows", observed)
        self.assertIn("ST005114", observed)
        self.assertIn("MW source", observed)
        self.assertNotIn("cancer, non-lung", observed)
        self.assertNotIn("Participant n", observed)
        self.assertNotIn("Animal n", observed)

    def test_manifest_counts_and_hashes_are_consistent(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        provenance = json.loads((DATA_DIR / "provenance.json").read_text())
        rat_audit = json.loads((DATA_DIR / "rat_structured_audit.json").read_text())
        current_supplemental = json.loads(
            (DATA_DIR / "current_supplemental_evidence.json").read_text()
        )
        manual_evidence = json.loads(
            (DATA_DIR / "manual_metadata_evidence.json").read_text()
        )
        counts = manifest["counts"]
        self.assertEqual(counts["reviewed_records_total"], 77)
        self.assertEqual(counts["source_inclusive_core_candidates"], 75)
        self.assertEqual(
            counts["current_title_search_candidates"],
            provenance["unique_candidate_count"],
        )
        self.assertEqual(counts["supplemental_project_metadata_only_accessions"], 1)
        self.assertEqual(counts["supplemental_post_snapshot_accessions"], 1)
        self.assertEqual(
            counts["human_clinical_or_patient_derived_candidate_accessions"], 29
        )
        self.assertEqual(counts["human_risk_context_accessions"], 1)
        self.assertEqual(counts["human_in_vitro_total_accessions"], 23)
        self.assertEqual(
            counts["rat_records_audited"], rat_audit["coverage"]["rat_study_count"]
        )
        self.assertEqual(
            counts["rat_lung_cancer_structured_candidates"],
            rat_audit["result"]["rat_lung_cancer_candidate_count"],
        )
        self.assertEqual(
            counts["rat_lung_without_oncology_evidence_near_misses"],
            len(
                rat_audit["near_misses"][
                    "rat_lung_or_pulmonary_context_without_oncology_evidence"
                ]
            ),
        )
        self.assertEqual(
            counts["rat_oncology_without_lung_evidence_near_misses"],
            len(
                rat_audit["near_misses"][
                    "rat_oncology_records_without_lung_evidence"
                ]
            ),
        )
        self.assertEqual(
            rat_audit["input_checksums"][
                "data/live/lung_cancer_search/provenance.json"
            ],
            _sha256(DATA_DIR / "provenance.json"),
        )
        self.assertEqual(
            rat_audit["title_keyword_source"]["retrieved_at_utc"],
            provenance["retrieved_utc"],
        )
        self.assertEqual(
            manifest["latest_source_retrieval_utc"],
            max(
                provenance["retrieved_utc"],
                manual_evidence["retrieved_at_utc"],
                current_supplemental["retrieved_at_utc"],
                rat_audit["retrieved_at_utc"],
            ),
        )

        for entry in manifest["inputs"] + manifest["outputs"]:
            with self.subTest(path=entry["path"]):
                path = ROOT / entry["path"]
                self.assertTrue(path.is_file())
                self.assertEqual(entry["sha256"], _sha256(path))
        for entry in manifest["outputs"]:
            self.assertEqual(entry["bytes"], (ROOT / entry["path"]).stat().st_size)
        for entry in manifest["software"].values():
            with self.subTest(path=entry["path"]):
                path = ROOT / entry["path"]
                self.assertTrue(path.is_file())
                self.assertEqual(entry["sha256"], _sha256(path))


if __name__ == "__main__":
    unittest.main()
