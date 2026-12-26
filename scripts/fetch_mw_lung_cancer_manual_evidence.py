#!/usr/bin/env python3
"""Preserve metadata-only evidence for exact manually reviewed MW claims.

Only scalar fields from the adapter's explicit mwTab classification allowlist
are inspected. Sample-factor rows and quantitative data sections are excluded
upstream and are never persisted by this refresher.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from metabotyping_agentic.live_sources.metabolomics_workbench import (
    fetch_mwtab_classification_metadata,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = (
    REPO_ROOT
    / "data"
    / "live"
    / "lung_cancer_search"
    / "manual_metadata_evidence.json"
)
STUDY_IDS = ("ST000076", "ST001527", "ST002120", "ST004375")
EXPECTED_PROJECT_TITLE = "CESB Lung Cancer Project"
PROJECT_SAMPLE_PATTERN = re.compile(
    r"metabolic profiling of\s+(\d+)\s+tissue samples from\s+"
    r"(\d+)\s+lung cancer patients",
    re.I,
)

MetadataFetcher = Callable[[str], dict[str, Any]]


def json_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _field_evidence(
    result: dict[str, Any],
    *,
    section: str,
    field: str,
) -> tuple[str, list[dict[str, str]]]:
    entries = result.get("merged_sections", {}).get(section, [])
    observed: list[tuple[str, str, str]] = []
    for entry in entries:
        metadata = entry.get("metadata", {})
        value = str(metadata.get(field) or "").strip()
        analysis_id = str(entry.get("analysis_id") or "").strip()
        source_url = str(entry.get("source_url") or "").strip()
        if value and analysis_id and source_url:
            observed.append((value, analysis_id, source_url))
    values = {value for value, _analysis_id, _source_url in observed}
    if len(values) != 1:
        raise ValueError(
            f"{result.get('study_id')} {section}.{field} has {len(values)} "
            "nonblank distinct values"
        )
    value = next(iter(values))
    locators = [
        {
            "analysis_id": analysis_id,
            "source_url": source_url,
            "section": section,
            "field": field,
        }
        for _value, analysis_id, source_url in sorted(observed)
    ]
    return value, locators


def _claim(value: str, locators: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "value": value,
        "field_value_sha256": json_sha256(value),
        "source_locators": locators,
    }


def _derived_claim(
    value: str,
    *,
    evidence_excerpt: str,
    full_field_value: str,
    locators: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "value": value,
        "evidence_excerpt": evidence_excerpt,
        "full_field_value_sha256": json_sha256(full_field_value),
        "source_locators": locators,
    }


def build_manual_evidence(
    retrievals: dict[str, dict[str, Any]],
    *,
    retrieved_at_utc: str,
) -> dict[str, Any]:
    """Validate and reduce safe mwTab metadata to the exact report claims."""

    if set(retrievals) != set(STUDY_IDS):
        raise ValueError("manual-evidence retrieval IDs do not match the reviewed rule")
    for study_id, result in retrievals.items():
        if str(result.get("study_id") or "").strip().upper() != study_id:
            raise ValueError(f"manual-evidence identity mismatch for {study_id}")
        if not result.get("retrieval_complete"):
            raise ValueError(f"manual-evidence retrieval is incomplete for {study_id}")
        if not result.get("classification_sufficient"):
            raise ValueError(f"manual-evidence classification is incomplete for {study_id}")

    st76 = retrievals["ST000076"]
    project_title, project_title_locators = _field_evidence(
        st76, section="PROJECT", field="PROJECT_TITLE"
    )
    subject_type, subject_type_locators = _field_evidence(
        st76, section="SUBJECT", field="SUBJECT_TYPE"
    )
    subject_species, subject_species_locators = _field_evidence(
        st76, section="SUBJECT", field="SUBJECT_SPECIES"
    )
    cell_line, cell_line_locators = _field_evidence(
        st76, section="SUBJECT", field="GENOTYPE_STRAIN"
    )
    if project_title != EXPECTED_PROJECT_TITLE:
        raise ValueError("ST000076 project-title evidence drifted")
    if subject_type.casefold() != "cell culture":
        raise ValueError("ST000076 subject-type evidence drifted")
    if subject_species != "Homo sapiens" or cell_line != "A549":
        raise ValueError("ST000076 species/cell-line evidence drifted")

    st2120 = retrievals["ST002120"]
    project_summary, project_summary_locators = _field_evidence(
        st2120, section="PROJECT", field="PROJECT_SUMMARY"
    )
    match = PROJECT_SAMPLE_PATTERN.search(project_summary)
    if not match:
        raise ValueError("ST002120 project summary lacks the reviewed count phrase")
    tissue_sample_count, patient_count = map(int, match.groups())
    if (tissue_sample_count, patient_count) != (227, 79):
        raise ValueError("ST002120 reviewed project counts drifted")
    evidence_excerpt = match.group(0)
    project_summary_digest = json_sha256(project_summary)

    st1527 = retrievals["ST001527"]
    st1527_study_summary, st1527_study_locators = _field_evidence(
        st1527, section="STUDY", field="STUDY_SUMMARY"
    )
    st1527_collection, st1527_collection_locators = _field_evidence(
        st1527, section="COLLECTION", field="COLLECTION_SUMMARY"
    )
    st1527_sample_type, st1527_sample_type_locators = _field_evidence(
        st1527, section="COLLECTION", field="SAMPLE_TYPE"
    )
    required_st1527_phrases = (
        "fresh, patient-derived non-small cell lung cancer (NSCLC) core biopsies",
        "before initial treatment",
        "13C-glucose enrichment",
    )
    if any(
        phrase.casefold() not in st1527_study_summary.casefold()
        for phrase in required_st1527_phrases
    ):
        raise ValueError("ST001527 study-context evidence drifted")
    if "incubated" not in st1527_collection.casefold() or "24h" not in st1527_collection:
        raise ValueError("ST001527 ex-vivo collection evidence drifted")

    st4375 = retrievals["ST004375"]
    st4375_species, st4375_species_locators = _field_evidence(
        st4375, section="SUBJECT", field="SUBJECT_SPECIES"
    )
    st4375_study_summary, st4375_study_locators = _field_evidence(
        st4375, section="STUDY", field="STUDY_SUMMARY"
    )
    st4375_collection, st4375_collection_locators = _field_evidence(
        st4375, section="COLLECTION", field="COLLECTION_SUMMARY"
    )
    if st4375_species != "Homo sapiens":
        raise ValueError("ST004375 repository subject-species evidence drifted")
    if "393P syngeneic model" not in st4375_study_summary:
        raise ValueError("ST004375 repository model-context evidence drifted")
    if "393P epithelial cells" not in st4375_collection:
        raise ValueError("ST004375 repository collection-context evidence drifted")

    cards = [
        {
            "study_id": "ST000076",
            "evidence_role": "project_and_human_cell_line_classification",
            "analysis_ids": st76["analysis_index"]["analysis_ids"],
            "analysis_index_url": st76["analysis_index"]["source_url"],
            "safe_metadata_sha256": json_sha256(st76),
            "claims": {
                "project_title": _claim(project_title, project_title_locators),
                "subject_type": _claim(subject_type, subject_type_locators),
                "subject_species": _claim(subject_species, subject_species_locators),
                "cell_line": _claim(cell_line, cell_line_locators),
            },
        },
        {
            "study_id": "ST001527",
            "evidence_role": "patient_derived_pre_treatment_ex_vivo_context",
            "analysis_ids": st1527["analysis_index"]["analysis_ids"],
            "analysis_index_url": st1527["analysis_index"]["source_url"],
            "safe_metadata_sha256": json_sha256(st1527),
            "claims": {
                "study_context": _derived_claim(
                    "patient-derived NSCLC core biopsies collected before initial treatment",
                    evidence_excerpt=(
                        "fresh, patient-derived non-small cell lung cancer (NSCLC) core "
                        "biopsies; before initial treatment"
                    ),
                    full_field_value=st1527_study_summary,
                    locators=st1527_study_locators,
                ),
                "isotope_context": _derived_claim(
                    "13C-glucose enrichment",
                    evidence_excerpt="13C-glucose enrichment",
                    full_field_value=st1527_study_summary,
                    locators=st1527_study_locators,
                ),
                "ex_vivo_collection_context": _derived_claim(
                    "tissue placed in labeled-glucose medium and incubated for 24 hours",
                    evidence_excerpt=(
                        "placed into 1mL 13C labeled glucose medium; incubated ... for 24h"
                    ),
                    full_field_value=st1527_collection,
                    locators=st1527_collection_locators,
                ),
                "repository_sample_type": _claim(
                    st1527_sample_type, st1527_sample_type_locators
                ),
            },
        },
        {
            "study_id": "ST002120",
            "evidence_role": "project_reported_sample_and_patient_counts",
            "analysis_ids": st2120["analysis_index"]["analysis_ids"],
            "analysis_index_url": st2120["analysis_index"]["source_url"],
            "safe_metadata_sha256": json_sha256(st2120),
            "claims": {
                "project_reported_tissue_sample_count": {
                    "value": tissue_sample_count,
                    "evidence_excerpt": evidence_excerpt,
                    "full_field_value_sha256": project_summary_digest,
                    "source_locators": project_summary_locators,
                },
                "project_reported_patient_count": {
                    "value": patient_count,
                    "evidence_excerpt": evidence_excerpt,
                    "full_field_value_sha256": project_summary_digest,
                    "source_locators": project_summary_locators,
                },
            },
        },
        {
            "study_id": "ST004375",
            "evidence_role": "repository_species_identity_concern",
            "analysis_ids": st4375["analysis_index"]["analysis_ids"],
            "analysis_index_url": st4375["analysis_index"]["source_url"],
            "safe_metadata_sha256": json_sha256(st4375),
            "claims": {
                "repository_subject_species": _claim(
                    st4375_species, st4375_species_locators
                ),
                "repository_model_context": _derived_claim(
                    "393P syngeneic model",
                    evidence_excerpt="393P syngeneic model of radioresistant lung cancer",
                    full_field_value=st4375_study_summary,
                    locators=st4375_study_locators,
                ),
                "repository_collection_context": _derived_claim(
                    "393P epithelial cells",
                    evidence_excerpt="393P epithelial cells were cultured",
                    full_field_value=st4375_collection,
                    locators=st4375_collection_locators,
                ),
            },
        },
    ]
    return {
        "schema_version": "mw-lung-cancer-manual-metadata-evidence-1.0",
        "retrieved_at_utc": retrieved_at_utc,
        "records": cards,
        "persistence_boundary": (
            "Only scalar allowlisted mwTab classification fields, field-level locators, "
            "excerpts, and digests are represented. No sample-factor row, sample ID, raw "
            "filename, or quantitative value is persisted."
        ),
    }


def fetch_manual_evidence_bundle(
    *,
    metadata_fetcher: MetadataFetcher = fetch_mwtab_classification_metadata,
    retrieved_at_utc: str | None = None,
) -> dict[str, Any]:
    retrievals = {study_id: metadata_fetcher(study_id) for study_id in STUDY_IDS}
    timestamp = retrieved_at_utc or datetime.now(UTC).replace(microsecond=0).isoformat()
    return build_manual_evidence(retrievals, retrieved_at_utc=timestamp)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    evidence = fetch_manual_evidence_bundle()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "out": str(args.out),
                "study_ids": [record["study_id"] for record in evidence["records"]],
                "retrieved_at_utc": evidence["retrieved_at_utc"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
