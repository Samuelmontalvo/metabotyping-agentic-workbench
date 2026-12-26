import unittest

from scripts.audit_mw_lung_cancer import (
    build_audit,
    json_sha256,
    records,
    validated_rat_summary,
    validated_records,
)
from scripts.fetch_mw_lung_cancer_candidates import (
    build_candidates,
    context_records,
    fetch_candidate_bundle,
    query_records,
)
from scripts.fetch_mw_lung_cancer_manual_evidence import build_manual_evidence
from scripts.fetch_mw_lung_cancer_supplements import (
    ENDPOINTS as SUPPLEMENT_ENDPOINTS,
)
from scripts.fetch_mw_lung_cancer_supplements import (
    _lung_cell_line,
    build_supplement_evidence,
    fetch_supplement_bundle,
)


class AuditMwLungCancerTests(unittest.TestCase):
    def test_manual_evidence_cards_bind_four_reviewed_accessions_to_fields(self):
        def result(study_id: str, analysis_id: str, sections: dict[str, dict[str, str]]):
            source_url = f"https://example.test/{analysis_id}/mwtab/json"
            return {
                "study_id": study_id,
                "retrieval_complete": True,
                "classification_sufficient": True,
                "analysis_index": {
                    "source_url": f"https://example.test/{study_id}/analysis",
                    "analysis_ids": [analysis_id],
                },
                "merged_sections": {
                    section: [
                        {
                            "analysis_id": analysis_id,
                            "source_url": source_url,
                            "metadata": metadata,
                        }
                    ]
                    for section, metadata in sections.items()
                },
            }

        retrievals = {
            "ST000076": result(
                "ST000076",
                "AN000121",
                {
                    "PROJECT": {"PROJECT_TITLE": "CESB Lung Cancer Project"},
                    "SUBJECT": {
                        "SUBJECT_TYPE": "cell culture",
                        "SUBJECT_SPECIES": "Homo sapiens",
                        "GENOTYPE_STRAIN": "A549",
                    },
                },
            ),
            "ST001527": result(
                "ST001527",
                "AN002548",
                {
                    "STUDY": {
                        "STUDY_SUMMARY": (
                            "fresh, patient-derived non-small cell lung cancer (NSCLC) "
                            "core biopsies before initial treatment with 13C-glucose "
                            "enrichment"
                        )
                    },
                    "COLLECTION": {
                        "COLLECTION_SUMMARY": "Tissue was incubated in medium for 24h.",
                        "SAMPLE_TYPE": "Tumor cells",
                    },
                },
            ),
            "ST002120": result(
                "ST002120",
                "AN003471",
                {
                    "PROJECT": {
                        "PROJECT_SUMMARY": (
                            "UPLC-HRMS based metabolic profiling of 227 tissue samples "
                            "from 79 lung cancer patients."
                        )
                    }
                },
            ),
            "ST004375": result(
                "ST004375",
                "AN007310",
                {
                    "SUBJECT": {"SUBJECT_SPECIES": "Homo sapiens"},
                    "STUDY": {
                        "STUDY_SUMMARY": (
                            "A 393P syngeneic model of radioresistant lung cancer."
                        )
                    },
                    "COLLECTION": {
                        "COLLECTION_SUMMARY": "393P epithelial cells were cultured."
                    },
                },
            ),
        }

        evidence = build_manual_evidence(
            retrievals,
            retrieved_at_utc="2026-09-06T00:00:00+00:00",
        )

        self.assertEqual(
            [record["study_id"] for record in evidence["records"]],
            ["ST000076", "ST001527", "ST002120", "ST004375"],
        )
        cards = {record["study_id"]: record for record in evidence["records"]}
        self.assertEqual(
            cards["ST002120"]["claims"][
                "project_reported_tissue_sample_count"
            ]["value"],
            227,
        )
        self.assertEqual(
            cards["ST004375"]["claims"]["repository_subject_species"]["value"],
            "Homo sapiens",
        )

    def test_records_normalizes_numbered_mw_response(self):
        payload = {
            "1": {"Study ID": "ST000001", "Sample source": "Lung"},
            "2": {"Study ID": "ST000002", "Sample source": "Blood"},
        }

        self.assertEqual(
            records(payload),
            [
                {"Study ID": "ST000001", "Sample source": "Lung"},
                {"Study ID": "ST000002", "Sample source": "Blood"},
            ],
        )

    def test_json_sha256_is_stable_across_mapping_order(self):
        self.assertEqual(
            json_sha256({"b": [2, 1], "a": "value"}),
            json_sha256({"a": "value", "b": [2, 1]}),
        )

    def test_validated_records_rejects_http_200_error_object(self):
        with self.assertRaisesRegex(ValueError, "malformed/error rows"):
            validated_records(
                {"error": "backend unavailable"},
                required_fields=("Study ID", "Latin name"),
                endpoint="https://example.test/species",
            )

    def test_validated_rat_summary_requires_one_matching_rat_record(self):
        valid = {
            "study_id": "ST005086",
            "study_title": "Rat cardiac-arrest plasma metabolomics",
            "species": "Rattus norvegicus",
        }
        self.assertEqual(
            validated_rat_summary(
                valid,
                expected_study_id="ST005086",
                endpoint="https://example.test/ST005086",
            ),
            valid,
        )
        with self.assertRaisesRegex(ValueError, "identity/species mismatch"):
            validated_rat_summary(
                {**valid, "study_id": "ST005014"},
                expected_study_id="ST005086",
                endpoint="https://example.test/ST005086",
            )
        with self.assertRaisesRegex(ValueError, "returned 2 rows"):
            validated_rat_summary(
                {"1": valid, "2": valid},
                expected_study_id="ST005086",
                endpoint="https://example.test/ST005086",
            )
        multi_species = {
            **valid,
            "species": "Homo sapiens;Rattus norvegicus",
        }
        self.assertEqual(
            validated_rat_summary(
                multi_species,
                expected_study_id="ST005086",
                endpoint="https://example.test/ST005086",
            ),
            multi_species,
        )
        with self.assertRaisesRegex(ValueError, "malformed/error rows"):
            validated_records(
                {"Study ID": "ST000001"},
                required_fields=("Study ID",),
                required_keys=("Latin name",),
                endpoint="https://example.test/species",
            )

    def test_structured_rat_intersection_separates_direct_and_near_misses(self):
        audit = build_audit(
            species_rows=[
                {"Study ID": "ST000001", "Latin name": "Rattus norvegicus"},
                {"Study ID": "ST000002", "Latin name": "Rattus norvegicus"},
                {"Study ID": "ST000003", "Latin name": "Rattus norvegicus"},
                {"Study ID": "ST000004", "Latin name": "Mus musculus"},
            ],
            disease_rows=[
                {"Study ID": "ST000001", "Disease": "Pulmonary adenocarcinoma"},
                {"Study ID": "ST000002", "Disease": "Radiation injury"},
                {"Study ID": "ST000003", "Disease": "Colon cancer"},
                {"Study ID": "ST000004", "Disease": "Lung cancer"},
            ],
            source_rows=[
                {"Study ID": "ST000001", "Sample source": "Blood"},
                {"Study ID": "ST000002", "Sample source": "Lung"},
                {"Study ID": "ST000003", "Sample source": "Colon"},
                {"Study ID": "ST000004", "Sample source": "Lung"},
            ],
            summaries=[
                {
                    "study_id": "ST000001",
                    "study_title": "Untargeted metabolomics",
                    "species": "Rattus norvegicus",
                },
                {
                    "study_id": "ST000002",
                    "study_title": "Rat pulmonary radiation injury",
                    "species": "Rattus norvegicus",
                },
                {
                    "study_id": "ST000003",
                    "study_title": "Rat colon tumor study",
                    "species": "Rattus norvegicus",
                },
            ],
            frozen_summary_ids={"ST000001", "ST000002"},
            title_provenance={"query_expressions": [], "rat_result": "fixture"},
            snapshot_manifest={"retrieved_at_utc": "2026-01-01T00:00:00+00:00"},
            retrieved_at_utc="2026-09-04T00:00:00+00:00",
        )

        self.assertEqual(audit["coverage"]["rat_study_count"], 3)
        self.assertEqual(audit["schema_version"], "mw-rat-lung-cancer-structured-audit-1.2")
        self.assertEqual(audit["coverage"]["rat_studies_missing_frozen_summary_count"], 1)
        self.assertEqual(
            audit["coverage"]["rat_studies_missing_frozen_summary_ids"],
            ["ST000003"],
        )
        self.assertEqual(audit["result"]["rat_lung_cancer_candidate_count"], 1)
        self.assertEqual(
            [row["study_id"] for row in audit["result"]["rat_lung_cancer_candidates"]],
            ["ST000001"],
        )
        self.assertEqual(
            [
                row["study_id"]
                for row in audit["near_misses"][
                    "rat_lung_or_pulmonary_context_without_oncology_evidence"
                ]
            ],
            ["ST000002"],
        )
        self.assertEqual(
            [
                row["study_id"]
                for row in audit["near_misses"][
                    "rat_oncology_records_without_lung_evidence"
                ]
            ],
            ["ST000003"],
        )
        self.assertEqual(
            audit["result"]["rat_lung_cancer_candidates"][0]["sample_sources"],
            ["Blood"],
        )
        self.assertIn("require accession-level review", audit["result"]["interpretation"])
        self.assertEqual(
            audit["result"]["rat_lung_cancer_candidates"][0][
                "metadata_coverage_status"
            ],
            {
                "title": "title_present",
                "disease_index": "values_present",
                "sample_source_index": "values_present",
            },
        )

    def test_rat_audit_distinguishes_missing_index_rows_from_blank_values(self):
        audit = build_audit(
            species_rows=[
                {"Study ID": "ST000010", "Latin name": "Rattus norvegicus"},
                {"Study ID": "ST000011", "Latin name": "Rattus norvegicus"},
            ],
            disease_rows=[{"Study ID": "ST000010", "Disease": ""}],
            source_rows=[{"Study ID": "ST000010", "Sample source": "Lung"}],
            summaries=[
                {
                    "study_id": "ST000010",
                    "study_title": "Rat pulmonary injury",
                    "species": "Rattus norvegicus",
                },
                {
                    "study_id": "ST000011",
                    "study_title": "",
                    "species": "Rattus norvegicus",
                },
            ],
            title_provenance={"query_expressions": [], "rat_result": "fixture"},
            snapshot_manifest={"retrieved_at_utc": "2026-01-01T00:00:00+00:00"},
            retrieved_at_utc="2026-09-06T00:00:00+00:00",
        )

        coverage = audit["coverage"]
        self.assertEqual(coverage["rat_studies_missing_title_ids"], ["ST000011"])
        self.assertEqual(
            coverage["rat_studies_with_blank_only_disease_rows_ids"],
            ["ST000010"],
        )
        self.assertEqual(
            coverage["rat_studies_missing_disease_index_ids"],
            ["ST000011"],
        )
        self.assertEqual(
            coverage["rat_studies_missing_sample_source_index_ids"],
            ["ST000011"],
        )
        self.assertEqual(coverage["rat_screening_metadata_coverage_status"], "coverage_gaps_present")

    def test_cross_field_lung_and_oncology_evidence_is_a_candidate_not_two_near_misses(self):
        audit = build_audit(
            species_rows=[{"Study ID": "ST000005", "Latin name": "Rattus norvegicus"}],
            disease_rows=[{"Study ID": "ST000005", "Disease": "Cancer"}],
            source_rows=[{"Study ID": "ST000005", "Sample source": "Plasma"}],
            summaries=[
                {
                    "study_id": "ST000005",
                    "study_title": "Pulmonary metabolomics after treatment",
                    "species": "Rattus norvegicus",
                }
            ],
            title_provenance={"query_expressions": [], "rat_result": "fixture"},
            snapshot_manifest={"retrieved_at_utc": "2026-01-01T00:00:00+00:00"},
            retrieved_at_utc="2026-09-06T00:00:00+00:00",
        )

        self.assertEqual(audit["result"]["rat_lung_cancer_candidate_count"], 1)
        candidate = audit["result"]["rat_lung_cancer_candidates"][0]
        self.assertEqual(candidate["study_id"], "ST000005")
        self.assertEqual(candidate["lung_evidence"], ["title:Pulmonary metabolomics after treatment"])
        self.assertEqual(candidate["oncology_evidence"], ["disease:Cancer"])
        self.assertEqual(
            audit["near_misses"][
                "rat_lung_or_pulmonary_context_without_oncology_evidence"
            ],
            [],
        )
        self.assertEqual(
            audit["near_misses"]["rat_oncology_records_without_lung_evidence"],
            [],
        )

    def test_title_candidate_builder_deduplicates_queries_and_aggregates_context(self):
        query_rows = {
            "lung cancer": [
                {
                    "study_id": "ST000001",
                    "study_title": "Human lung cancer plasma",
                    "species": "Homo sapiens",
                    "number_of_samples": "12",
                }
            ],
            "NSCLC": [
                {
                    "study_id": "ST000001",
                    "study_title": "Human lung cancer plasma",
                    "species": "Homo sapiens",
                    "number_of_samples": "12",
                },
                {
                    "study_id": "ST000002",
                    "study_title": "Mouse NSCLC cells",
                    "species": "Mus musculus",
                    "number_of_samples": "6",
                },
            ],
        }
        rows = build_candidates(
            query_rows,
            source_rows=[
                {"Study ID": "ST000001", "Sample source": "Plasma"},
                {"Study ID": "ST000001", "Sample source": "Blood"},
                {"Study ID": "ST000002", "Sample source": "Cultured cells"},
            ],
            disease_rows=[
                {"Study ID": "ST000001", "Disease": "Lung cancer"},
                {"Study ID": "ST000002", "Disease": "Cancer"},
            ],
        )

        self.assertEqual([row["study_id"] for row in rows], ["ST000001", "ST000002"])
        self.assertEqual(rows[0]["matched_queries"], "NSCLC; lung cancer")
        self.assertEqual(rows[0]["sample_sources"], "Blood; Plasma")
        self.assertEqual(rows[0]["species_lane"], "human_candidate")
        self.assertEqual(rows[1]["species_lane"], "mouse_candidate_not_rat")

    def test_title_and_bulk_response_validation_distinguishes_no_hits_from_errors(self):
        self.assertEqual(
            query_records(
                {"error": "No results"}, endpoint="https://example.test/title"
            ),
            [],
        )
        with self.assertRaisesRegex(ValueError, "malformed/error"):
            query_records(
                {"message": "temporary backend failure"},
                endpoint="https://example.test/title",
            )
        with self.assertRaisesRegex(ValueError, "malformed/error"):
            context_records(
                {"error": "temporary backend failure"},
                endpoint="https://example.test/source",
                value_field="Sample source",
            )
        with self.assertRaisesRegex(ValueError, "all-blank"):
            context_records(
                {"Study ID": "ST000001", "Sample source": ""},
                endpoint="https://example.test/source",
                value_field="Sample source",
            )

    def test_title_fetch_bundle_persists_no_sample_factor_or_quantitative_rows(self):
        requested: list[str] = []

        def fetcher(url: str):
            requested.append(url)
            if url.endswith("/source"):
                return {"1": {"Study ID": "ST000001", "Sample source": "Plasma"}}
            if url.endswith("/disease"):
                return {"1": {"Study ID": "ST000001", "Disease": "Lung cancer"}}
            if "/study_title/lung%20cancer/summary" in url:
                return {
                    "1": {
                        "study_id": "ST000001",
                        "study_title": "Human lung cancer plasma",
                        "species": "",
                        "number_of_samples": "12",
                    }
                }
            return {"error": "No results"}

        rows, provenance = fetch_candidate_bundle(
            fetcher=fetcher,
            retrieved_at_utc="2026-09-06T00:00:00+00:00",
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(provenance["unique_candidate_count"], 1)
        self.assertRegex(provenance["candidate_ids_sha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(provenance["candidate_rows_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(len(requested), 9)
        serialized = str((rows, provenance))
        self.assertNotIn("local_sample_id", serialized)
        self.assertNotIn("SUBJECT_SAMPLE_FACTORS", serialized)
        self.assertNotIn("MS_METABOLITE_DATA", serialized)

    def test_supplement_fetch_persists_only_aggregate_factor_evidence(self):
        def fetcher(url: str):
            if url == SUPPLEMENT_ENDPOINTS["summary"]:
                return {
                    "study_id": "ST005114",
                    "study_title": "Pan-cancer lipidomes",
                    "species": "Homo sapiens",
                    "analysis_type": "MS(Dir. Inf.)",
                    "number_of_samples": "123",
                    "release_date": "2026-08-27",
                    "license": "CC BY 4.0",
                }
            if url == SUPPLEMENT_ENDPOINTS["analysis"]:
                return {
                    "analysis_id": "AN008703",
                    "study_id": "ST005114",
                    "analysis_type": "MS",
                    "ms_instrument_name": "Q Exactive Orbitrap",
                    "units": "pmol",
                }
            if url == SUPPLEMENT_ENDPOINTS["factors"]:
                lung_ids = (
                    "A5491",
                    "A5492",
                    "NCI-H12991",
                    "NCI-H12992",
                    "NCI-H4411",
                    "NCI-H4412",
                )
                rows = {
                    str(index): {
                        "study_id": "ST005114",
                        "local_sample_id": sample_id,
                        "sample_source": "Cultured cells",
                        "species": "",
                        "factors": "Cancer type:Lung | Batch:fixture",
                        "raw_data": "private.raw" if index == 1 else "",
                    }
                    for index, sample_id in enumerate(lung_ids, start=1)
                }
                rows.update(
                    {
                        str(index): {
                            "study_id": "ST005114",
                            "local_sample_id": f"private-breast-sample-{index}",
                            "sample_source": "Cultured cells",
                            "species": "",
                            "factors": "Cancer type:Breast | Cell line:MCF7",
                            "raw_data": "",
                        }
                        for index in range(7, 124)
                    }
                )
                return rows
            if url == SUPPLEMENT_ENDPOINTS["source"]:
                return {"Study ID": "ST005114", "Sample source": "Cancer cells"}
            if url == SUPPLEMENT_ENDPOINTS["disease"]:
                return {"Study ID": "ST005114", "Disease": "Cancer"}
            raise AssertionError(f"Unexpected URL: {url}")

        result = fetch_supplement_bundle(
            fetcher=fetcher,
            availability_probe=lambda url: {
                "status": (
                    "http_error"
                    if url == SUPPLEMENT_ENDPOINTS["structured_data"]
                    else "available"
                ),
                "http_status": (
                    406 if url == SUPPLEMENT_ENDPOINTS["structured_data"] else 200
                ),
                "has_content": url != SUPPLEMENT_ENDPOINTS["structured_data"],
            },
            retrieved_at_utc="2026-09-06T00:00:00+00:00",
        )

        record = result["records"][0]
        aggregates = record["aggregate_factor_evidence"]
        self.assertEqual(aggregates["factor_row_count"], 123)
        self.assertEqual(aggregates["lung_cancer_type_factor_row_count"], 6)
        self.assertEqual(
            aggregates["lung_cell_lines"], ["A549", "NCI-H1299", "NCI-H441"]
        )
        self.assertEqual(aggregates["factor_rows_with_raw_data_filename"], 1)
        self.assertEqual(aggregates["factor_rows_with_blank_raw_data_value"], 122)
        self.assertEqual(aggregates["factor_rows_without_raw_data_key"], 0)
        self.assertEqual(aggregates["lung_cell_line_unresolved_row_count"], 0)
        self.assertEqual(
            {
                line: evidence["row_count"]
                for line, evidence in aggregates["lung_cell_line_evidence"].items()
            },
            {"A549": 2, "NCI-H1299": 2, "NCI-H441": 2},
        )
        self.assertEqual(
            record["structured_context"]["sample_sources"], ["Cancer cells"]
        )
        self.assertEqual(
            record["availability"]["structured_data_endpoint"]["http_status"],
            406,
        )
        self.assertFalse(
            record["availability"]["structured_data_endpoint"]["has_content"]
        )
        self.assertIn("factor_species", record["missing_or_unknown_evidence"])
        serialized = str(result)
        self.assertNotIn("A5491", serialized)
        self.assertNotIn("private-breast-sample", serialized)
        self.assertNotIn("private.raw", serialized)

    def test_lung_cell_line_prefix_fallback_requires_a_complete_known_identifier(self):
        self.assertEqual(
            _lung_cell_line(
                {
                    "factors": "Cancer type:Lung",
                    "local_sample_id": "NCI-H12991",
                }
            ),
            ("NCI-H1299", "local_sample_id_exact_or_numeric_suffix"),
        )
        self.assertEqual(
            _lung_cell_line(
                {
                    "factors": "Cancer type:Lung",
                    "local_sample_id": "A549-derived",
                }
            ),
            (None, "unresolved"),
        )

    def test_supplement_blocks_species_drift_before_assigning_human_cell_lane(self):
        with self.assertRaisesRegex(ValueError, "species drifted"):
            build_supplement_evidence(
                summary_rows=[
                    {
                        "study_id": "ST005114",
                        "species": "Mus musculus",
                        "license": "CC BY 4.0",
                    }
                ],
                analysis_rows=[],
                factor_rows=[],
                source_rows=[],
                disease_rows=[],
                availability={},
                retrieved_at_utc="2026-09-06T00:00:00+00:00",
            )


if __name__ == "__main__":
    unittest.main()
