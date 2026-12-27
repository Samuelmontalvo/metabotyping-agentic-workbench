import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from metabotyping_agentic.io import read_csv_rows, read_json
from metabotyping_agentic.live_sources.metabolomics_workbench import (
    fetch_mwtab_classification_metadata,
    ingest_metabolomics_workbench_study,
    probe_endpoint,
)
from scripts import fetch_live_records


def fake_fetcher(url: str):
    if url.endswith("/summary"):
        return {
            "study_id": "ST001789",
            "study_title": "Acute metabolomic changes of plasma in response to endurance exercise",
            "species": "Homo sapiens",
            "analysis_type": "LC-MS",
            "number_of_samples": "3",
            "license": "CC BY 4.0",
            "study_url": "https://www.metabolomicsworkbench.org/data/DRCCMetadata.php?StudyID=ST001789",
        }
    if url.endswith("/analysis"):
        return {
            "1": {
                "study_id": "ST001789",
                "analysis_id": "AN002901",
                "analysis_type": "MS",
                "chromatography_type": "HILIC",
                "ms_instrument_type": "Triple quadrupole",
                "units": "peak area",
            }
        }
    if url.endswith("/factors"):
        return {
            "1": {
                "study_id": "ST001789",
                "local_sample_id": "sample-1",
                "sample_source": "Blood (plasma)",
                "factors": "Group:Pre",
                "mb_sample_id": "SA1",
            },
            "2": {
                "study_id": "ST001789",
                "local_sample_id": "sample-2",
                "sample_source": "Blood (plasma)",
                "factors": "Group:Time 0",
                "mb_sample_id": "SA2",
            },
            "3": {
                "study_id": "ST001789",
                "local_sample_id": "sample-3",
                "sample_source": "Blood (plasma)",
                "factors": "Group:Time 60",
                "mb_sample_id": "SA3",
            },
        }
    if url.endswith("/metabolites"):
        return {
            "1": {
                "study_id": "ST001789",
                "analysis_id": "AN002901",
                "metabolite_name": "Lactate",
                "refmet_name": "Lactic acid",
            },
            "2": {
                "study_id": "ST001789",
                "analysis_id": "AN002901",
                "metabolite_name": "Glucose",
                "refmet_name": "Glucose",
            },
        }
    raise AssertionError(f"Unexpected URL: {url}")


def non_blood_derived_fetcher(url: str):
    payload = fake_fetcher(url)
    if url.endswith("/factors"):
        return {
            key: {
                **record,
                "sample_source": "Skeletal muscle",
            }
            for key, record in payload.items()
        }
    return payload


class MetabolomicsWorkbenchLiveSourceTests(unittest.TestCase):
    def test_endpoint_probe_preserves_http_error_instead_of_reporting_empty(self):
        error = HTTPError(
            "https://example.test/data",
            406,
            "Not Acceptable",
            hdrs=None,
            fp=None,
        )
        with patch(
            "metabotyping_agentic.live_sources.metabolomics_workbench.urlopen",
            side_effect=error,
        ):
            result = probe_endpoint("https://example.test/data")
        error.close()

        self.assertEqual(result["status"], "http_error")
        self.assertEqual(result["http_status"], 406)
        self.assertFalse(result["has_content"])

    def test_mwtab_helper_keeps_only_classification_metadata_with_analysis_provenance(self):
        requested_urls: list[str] = []

        def mwtab_fetcher(url: str):
            requested_urls.append(url)
            if url.endswith("/study_id/ST000368/analysis"):
                return {
                    "1": {"analysis_id": "AN000608"},
                    "2": {"analysis_id": "AN000609"},
                    "duplicate": {"analysis_id": "AN000608"},
                }
            if url.endswith("/analysis_id/AN000608/mwtab/json"):
                return {
                    "#METABOLOMICS WORKBENCH": {
                        "STUDY_ID": "ST000368",
                        "ANALYSIS_ID": "AN000608",
                    },
                    "PROJECT": {"PROJECT_TITLE": "Lung cancer biomarker project"},
                    "STUDY": {"STUDY_TYPE": "Case-control"},
                    "SUBJECT": {
                        "SUBJECT_TYPE": "Human",
                        "SUBJECT_SPECIES": "Homo sapiens",
                    },
                    "COLLECTION": {"SAMPLE_TYPE": "Blood"},
                    "MS": {"INSTRUMENT_TYPE": "GC-TOF"},
                    "SUBJECT_SAMPLE_FACTORS": [
                        {"LOCAL_SAMPLE_ID": "private-sample-2", "DISEASE": "lung cancer"}
                    ],
                    "MS_METABOLITE_DATA": {
                        "MS_METABOLITE_DATA_START": [["private-sample-2", 42.0]]
                    },
                    "UNRECOGNIZED_SECTION": {"SHOULD_NOT": "be returned"},
                }
            if url.endswith("/analysis_id/AN000609/mwtab/json"):
                # Raw JSON text is accepted for testability, although fetch_json
                # normally performs this decoding before returning.
                return json.dumps(
                    {
                        "METABOLOMICS WORKBENCH": {
                            "STUDY_ID": "ST000368",
                            "ANALYSIS_ID": "AN000609",
                        },
                        "ANALYSIS": {"ANALYSIS_TYPE": "NMR"},
                        "NMR": {"INSTRUMENT_NAME": "600 MHz"},
                        "NMR_METABOLITE_DATA": {"private-sample-3": [1.2, 3.4]},
                    }
                )
            raise AssertionError(f"Unexpected URL: {url}")

        result = fetch_mwtab_classification_metadata(" st000368 ", fetcher=mwtab_fetcher)

        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["complete"])
        self.assertTrue(result["retrieval_complete"])
        self.assertTrue(result["classification_sufficient"])
        self.assertEqual(result["missing_classification_dimensions"], [])
        self.assertEqual(result["analysis_count"], 2)
        self.assertEqual(result["successful_analysis_count"], 2)
        self.assertEqual(result["failed_analysis_count"], 0)
        self.assertEqual(result["analysis_index"]["analysis_ids"], ["AN000608", "AN000609"])
        self.assertEqual([record["status"] for record in result["analyses"]], ["ok", "ok"])
        self.assertTrue(
            all(record["source_url"].endswith("/mwtab/json") for record in result["analyses"])
        )
        self.assertEqual(
            [entry["analysis_id"] for entry in result["merged_sections"]["METABOLOMICS WORKBENCH"]],
            ["AN000608", "AN000609"],
        )
        self.assertIn(
            "SUBJECT_SAMPLE_FACTORS",
            result["analyses"][0]["excluded_sections_found"],
        )
        self.assertIn("MS_METABOLITE_DATA", result["analyses"][0]["excluded_sections_found"])
        self.assertIn("UNRECOGNIZED_SECTION", result["analyses"][0]["omitted_sections_found"])

        serialized = json.dumps(result)
        self.assertNotIn("private-sample", serialized)
        self.assertNotIn("SHOULD_NOT", serialized)
        self.assertNotIn('"MS_METABOLITE_DATA": {', serialized)
        self.assertNotIn('"NMR_METABOLITE_DATA": {', serialized)
        self.assertEqual(
            requested_urls,
            [
                "https://www.metabolomicsworkbench.org/rest/study/study_id/ST000368/analysis",
                "https://www.metabolomicsworkbench.org/rest/study/analysis_id/AN000608/mwtab/json",
                "https://www.metabolomicsworkbench.org/rest/study/analysis_id/AN000609/mwtab/json",
            ],
        )

    def test_mwtab_helper_records_failed_and_unparseable_analyses_as_partial(self):
        def partial_fetcher(url: str):
            if url.endswith("/study_id/ST000392/analysis"):
                return [
                    {"analysis_id": "AN000648"},
                    {"analysis_id": "AN000649"},
                    {"analysis_id": "AN000650"},
                ]
            if url.endswith("/analysis_id/AN000648/mwtab/json"):
                return {
                    "METABOLOMICS WORKBENCH": {
                        "STUDY_ID": "ST000392",
                        "ANALYSIS_ID": "AN000648",
                    },
                    "STUDY": {"STUDY_TITLE": "Systemic metabolomic changes"},
                }
            if url.endswith("/analysis_id/AN000649/mwtab/json"):
                raise RuntimeError("source temporarily unavailable")
            if url.endswith("/analysis_id/AN000650/mwtab/json"):
                return "not-json"
            raise AssertionError(f"Unexpected URL: {url}")

        result = fetch_mwtab_classification_metadata("ST000392", fetcher=partial_fetcher)

        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["complete"])
        self.assertFalse(result["retrieval_complete"])
        self.assertFalse(result["classification_sufficient"])
        self.assertEqual(result["successful_analysis_count"], 1)
        self.assertEqual(result["failed_analysis_count"], 2)
        self.assertEqual(
            {record["analysis_id"]: record["status"] for record in result["analyses"]},
            {
                "AN000648": "ok",
                "AN000649": "fetch_error",
                "AN000650": "parse_error",
            },
        )
        self.assertIn("RuntimeError", result["analyses"][1]["error"])
        self.assertEqual(
            result["merged_sections"]["STUDY"][0]["analysis_id"],
            "AN000648",
        )

    def test_mwtab_helper_does_not_claim_completeness_when_index_has_no_analysis_ids(self):
        result = fetch_mwtab_classification_metadata(
            "ST000000",
            fetcher=lambda url: {"message": "No results"},
        )

        self.assertEqual(result["analysis_index"]["status"], "no_analysis_ids")
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["complete"])
        self.assertEqual(result["analyses"], [])

    def test_mwtab_helper_rejects_nested_sample_alias_without_leaking_values(self):
        def nested_fetcher(url: str):
            if url.endswith("/study_id/ST000111/analysis"):
                return {"analysis_id": "AN000111"}
            if url.endswith("/analysis_id/AN000111/mwtab/json"):
                return {
                    "METABOLOMICS WORKBENCH": {
                        "STUDY_ID": "ST000111",
                        "ANALYSIS_ID": "AN000111",
                    },
                    "STUDY": {"STUDY_TITLE": "A safe title"},
                    "SUBJECT": {
                        "SUBJECT_TYPE": "Human",
                        "SAMPLES": [
                            {"LOCAL_SAMPLE_ID": "private-sample", "VALUE": 42.0}
                        ],
                    },
                    "COLLECTION": {"SAMPLE_TYPE": "Plasma"},
                }
            raise AssertionError(f"Unexpected URL: {url}")

        result = fetch_mwtab_classification_metadata(
            "ST000111", fetcher=nested_fetcher
        )

        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["retrieval_complete"])
        self.assertFalse(result["classification_sufficient"])
        self.assertEqual(result["analyses"][0]["status"], "shape_error")
        self.assertEqual(
            result["analyses"][0]["shape_violations_found"],
            ["SUBJECT.SAMPLES"],
        )
        serialized = json.dumps(result)
        self.assertNotIn("private-sample", serialized)
        self.assertNotIn('"VALUE": 42.0', serialized)

    def test_mwtab_helper_rejects_wrong_response_identity(self):
        def wrong_identity_fetcher(url: str):
            if url.endswith("/study_id/ST000111/analysis"):
                return {"analysis_id": "AN000111"}
            if url.endswith("/analysis_id/AN000111/mwtab/json"):
                return {
                    "METABOLOMICS WORKBENCH": {
                        "STUDY_ID": "ST999999",
                        "ANALYSIS_ID": "AN999999",
                    },
                    "STUDY": {"STUDY_TITLE": "Wrong record"},
                }
            raise AssertionError(f"Unexpected URL: {url}")

        result = fetch_mwtab_classification_metadata(
            "ST000111", fetcher=wrong_identity_fetcher
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["analyses"][0]["status"], "identity_error")
        self.assertIn("ST999999/AN999999", result["analyses"][0]["error"])
        self.assertEqual(result["analyses"][0]["metadata_sections"], {})

    def test_mwtab_helper_does_not_treat_identity_only_as_classification_sufficient(self):
        def identity_only_fetcher(url: str):
            if url.endswith("/study_id/ST000111/analysis"):
                return {"analysis_id": "AN000111"}
            if url.endswith("/analysis_id/AN000111/mwtab/json"):
                return {
                    "METABOLOMICS WORKBENCH": {
                        "STUDY_ID": "ST000111",
                        "ANALYSIS_ID": "AN000111",
                    },
                    "STUDY": {},
                    "SUBJECT": {},
                    "COLLECTION": {},
                }
            raise AssertionError(f"Unexpected URL: {url}")

        result = fetch_mwtab_classification_metadata(
            "ST000111", fetcher=identity_only_fetcher
        )

        self.assertTrue(result["retrieval_complete"])
        self.assertFalse(result["classification_sufficient"])
        self.assertEqual(
            result["missing_classification_dimensions"],
            ["organism_context", "specimen_context", "study_context"],
        )

    def test_mwtab_helper_does_not_count_undocumented_fields_as_context(self):
        def classify(title, species, sample_type):
            mwtab = {
                "METABOLOMICS WORKBENCH": {
                    "STUDY_ID": "ST000111",
                    "ANALYSIS_ID": "AN000111",
                },
                "STUDY": {"STUDY_TITLE": title},
                "SUBJECT": {"SUBJECT_SPECIES": species},
                "COLLECTION": {"SAMPLE_TYPE": sample_type},
            }
            index = {"analysis_id": "AN000111"}
            return fetch_mwtab_classification_metadata(
                "ST000111",
                fetcher=lambda url: mwtab if url.endswith("/mwtab/json") else index,
            )

        every_dimension = ["organism_context", "specimen_context", "study_context"]
        for values, missing in (
            (("", None, "   "), every_dimension),
            (("-", "N/A", "Not reported"), every_dimension),
            (("A title", "-", "Blood"), ["organism_context"]),
            (("A title", "Homo sapiens", "Blood"), []),
        ):
            with self.subTest(values=values):
                result = classify(*values)

                self.assertEqual(result["missing_classification_dimensions"], missing)
                self.assertEqual(result["classification_sufficient"], not missing)
                # Retrieval still succeeded, and the source's own wording is kept.
                self.assertTrue(result["retrieval_complete"])
                subject = result["analyses"][0]["metadata_sections"]["SUBJECT"]
                self.assertEqual(subject["SUBJECT_SPECIES"], values[1])

    def test_live_intake_normalizes_metadata_without_persisting_sample_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = ingest_metabolomics_workbench_study(
                "ST001789",
                Path(tmp),
                fetcher=fake_fetcher,
                availability_checker=lambda url: True,
            )

            self.assertEqual(result.metabolite_count, 2)
            self.assertEqual(result.sample_count, 3)
            self.assertTrue(result.data_endpoint_available)
            self.assertTrue((result.extracted_dir / "dataset_cards.json").exists())
            self.assertTrue((result.extracted_dir / "variable_inventory.csv").exists())
            self.assertTrue((result.reports_dir / "motrpac_alignment_report.md").exists())

            source_summary = (Path(tmp) / "source_summaries/metabolomics_workbench_summary.json").read_text()
            self.assertNotIn("sample-1", source_summary)
            self.assertIn("Group:Time 60", source_summary)

    def test_live_intake_rejects_non_blood_derived_sample_matrix_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "blood-derived"):
                ingest_metabolomics_workbench_study(
                    "ST001789",
                    Path(tmp),
                    fetcher=non_blood_derived_fetcher,
                    availability_checker=lambda url: True,
                )

    def test_live_intake_can_allow_non_blood_derived_sample_matrix_for_manual_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = ingest_metabolomics_workbench_study(
                "ST001789",
                Path(tmp),
                fetcher=non_blood_derived_fetcher,
                availability_checker=lambda url: True,
                require_blood_derived_sample_matrix=False,
            )

            self.assertEqual(result.sample_count, 3)
            source_summary = (Path(tmp) / "source_summaries/metabolomics_workbench_summary.json").read_text()
            self.assertIn("Skeletal muscle", source_summary)


class LiveHumanStatusTests(unittest.TestCase):
    """Both live readers take human status from the species field, not from title words."""

    CASES = (
        # species, title, status written to publications.csv, readiness scope
        ("Homo sapiens", "Endurance exercise in plasma", "true", "in_scope_human"),
        ("Mus musculus", "Mice inoculated with human microbiota", "false", "out_of_scope_non_human"),
        ("", "Endurance exercise in human plasma", "unknown", "human_status_unknown"),
        ("Homo sapiens;Mus musculus", "Plasma lactate", "unknown", "human_status_unknown"),
    )

    @staticmethod
    def _study(species, title):
        """Return a fetcher for one study whose summary carries this species and title."""

        def fetch(url):
            payload = fake_fetcher(url)
            if url.endswith("/summary"):
                return {**payload, "species": species, "study_title": title}
            return payload

        return fetch

    def test_adapter_carries_species_evidence_through_to_scoring(self):
        for species, title, status, scope in self.CASES:
            with self.subTest(species=species), tempfile.TemporaryDirectory() as tmp:
                result = ingest_metabolomics_workbench_study(
                    "ST001789",
                    Path(tmp),
                    fetcher=self._study(species, title),
                    availability_checker=lambda url: True,
                )
                row = read_csv_rows(result.publications_path)[0]
                score = read_json(result.extracted_dir / "quality_scores.json")[0]

                self.assertEqual(row["human"].lower(), status)
                self.assertEqual(score["scope_status"], scope)
                self.assertEqual("Human status unknown" in row["notes"], status == "unknown")

    def test_fetch_script_writes_the_same_status_as_the_adapter(self):
        for species, title, status, _ in self.CASES:
            study = self._study(species, title)

            def fetch(study_id, scope, study=study):
                return study(f"/{scope}"), f"/{scope}"

            with self.subTest(species=species), patch.object(fetch_live_records, "fetch", fetch):
                _, publication, _ = fetch_live_records.derive_record("ST001789")
                self.assertEqual(publication["human"], status)


if __name__ == "__main__":
    unittest.main()
