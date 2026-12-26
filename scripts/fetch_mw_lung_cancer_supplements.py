#!/usr/bin/env python3
"""Refresh metadata-only evidence for reviewed lung-cancer supplements.

The current rule targets ST005114, a post-snapshot pan-cancer cell-line study.
Sample-factor rows are inspected in memory only; the saved artifact contains
study/analysis metadata, aggregate factor counts, endpoint locators, and hashes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from metabotyping_agentic.live_sources.metabolomics_workbench import (
    fetch_json,
    probe_endpoint,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = (
    REPO_ROOT
    / "data"
    / "live"
    / "lung_cancer_search"
    / "current_supplemental_evidence.json"
)
STUDY_ID = "ST005114"
BASE = f"https://www.metabolomicsworkbench.org/rest/study/study_id/{STUDY_ID}"
ENDPOINTS = {
    "summary": f"{BASE}/summary",
    "analysis": f"{BASE}/analysis",
    "factors": f"{BASE}/factors",
    "source": f"{BASE}/source",
    "disease": f"{BASE}/disease",
    "structured_data": f"{BASE}/data",
    "study_page": (
        "https://www.metabolomicsworkbench.org/data/DRCCMetadata.php?"
        f"Mode=Study&StudyID={STUDY_ID}"
    ),
    "project_doi": "https://doi.org/10.21228/M8X29C",
    "named_metabolite_download": (
        "https://www.metabolomicsworkbench.org/data/data_table_output.php?"
        f"STUDY_ID={STUDY_ID}&STUDY_TYPE=MS&RESULT_TYPE=1"
    ),
    "supplementary_archive": (
        f"https://www.metabolomicsworkbench.org/studydownload/{STUDY_ID}_SUPPLEMENTARY.zip"
    ),
}

Fetch = Callable[[str], Any]
AvailabilityProbe = Callable[[str], dict[str, Any]]
LUNG_FACTOR_PATTERN = re.compile(r"\bcancer\s*type\s*:\s*lung\b", re.I)
CELL_LINE_PATTERN = re.compile(r"\bcell\s*line\s*:\s*([^|;]+)", re.I)
KNOWN_LUNG_CELL_LINES = ("A549", "NCI-H1299", "NCI-H441")
EXPECTED_FACTOR_ROW_COUNT = 123
EXPECTED_LUNG_FACTOR_ROW_COUNT = 6
EXPECTED_LUNG_CELL_LINES = frozenset(KNOWN_LUNG_CELL_LINES)
EXPECTED_LUNG_CELL_LINE_COUNTS = {
    "A549": 2,
    "NCI-H1299": 2,
    "NCI-H441": 2,
}


def records(payload: Any, *, endpoint: str) -> list[dict[str, Any]]:
    """Normalize numbered MW mappings and reject malformed/error responses."""

    if isinstance(payload, list):
        rows = [row for row in payload if isinstance(row, dict)]
    elif isinstance(payload, dict):
        values = list(payload.values())
        rows = values if values and all(isinstance(row, dict) for row in values) else [payload]
    else:
        rows = []
    if not rows:
        raise ValueError(f"MW endpoint returned no usable rows: {endpoint}")
    return rows


def json_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _selected(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, str]:
    return {
        field: str(row.get(field) or "").strip()
        for field in fields
        if str(row.get(field) or "").strip()
    }


def _lung_cell_line(row: dict[str, Any]) -> tuple[str | None, str]:
    """Resolve one canonical line and its derivation without returning a sample ID."""

    factors = str(row.get("factors") or "")
    if match := CELL_LINE_PATTERN.search(factors):
        observed = match.group(1).strip()
        for cell_line in KNOWN_LUNG_CELL_LINES:
            if observed.casefold() == cell_line.casefold():
                return cell_line, "factor_cell_line_field"
        return None, "unresolved_factor_cell_line"
    sample_id = str(row.get("local_sample_id") or "").strip()
    for cell_line in KNOWN_LUNG_CELL_LINES:
        # MW currently appends a numeric replicate suffix (for example A5491).
        # Full matching prevents a merely shared prefix from assigning a line.
        pattern = rf"^{re.escape(cell_line)}(?:[-_. ]?\d+)?$"
        if re.fullmatch(pattern, sample_id, flags=re.I):
            return cell_line, "local_sample_id_exact_or_numeric_suffix"
    return None, "unresolved"


def build_supplement_evidence(
    *,
    summary_rows: list[dict[str, Any]],
    analysis_rows: list[dict[str, Any]],
    factor_rows: list[dict[str, Any]],
    source_rows: list[dict[str, Any]],
    disease_rows: list[dict[str, Any]],
    availability: dict[str, dict[str, Any]],
    retrieved_at_utc: str,
) -> dict[str, Any]:
    """Build a provenance-rich aggregate without returning any sample row."""

    matching_summaries = [
        row
        for row in summary_rows
        if str(row.get("study_id") or "").strip().upper() == STUDY_ID
    ]
    if len(matching_summaries) != 1:
        raise ValueError(f"expected one {STUDY_ID} summary, found {len(matching_summaries)}")
    summary_row = matching_summaries[0]
    if str(summary_row.get("species") or "").strip() != "Homo sapiens":
        raise ValueError(f"{STUDY_ID} summary species drifted from Homo sapiens")
    if str(summary_row.get("license") or "").strip() != "CC BY 4.0":
        raise ValueError(f"{STUDY_ID} summary licence requires renewed review")
    if not analysis_rows:
        raise ValueError(f"{STUDY_ID} analysis response is empty")
    if any(
        str(row.get("study_id") or "").strip().upper() != STUDY_ID
        for row in analysis_rows + factor_rows
    ):
        raise ValueError(f"analysis/factor response contains a study other than {STUDY_ID}")
    source_labels = sorted(
        {
            str(row.get("Sample source") or "").strip()
            for row in source_rows
            if str(row.get("Study ID") or "").strip().upper() == STUDY_ID
            and str(row.get("Sample source") or "").strip()
        }
    )
    disease_labels = sorted(
        {
            str(row.get("Disease") or "").strip()
            for row in disease_rows
            if str(row.get("Study ID") or "").strip().upper() == STUDY_ID
            and str(row.get("Disease") or "").strip()
        }
    )
    if not source_labels or not disease_labels:
        raise ValueError(f"{STUDY_ID} source/disease context is missing or malformed")
    if not any("cell" in value.casefold() for value in source_labels):
        raise ValueError(f"{STUDY_ID} structured source no longer establishes a cell model")
    if not any("cancer" in value.casefold() for value in disease_labels):
        raise ValueError(f"{STUDY_ID} structured disease no longer establishes oncology context")

    lung_rows = [
        row
        for row in factor_rows
        if LUNG_FACTOR_PATTERN.search(str(row.get("factors") or ""))
    ]
    if not lung_rows:
        raise ValueError(f"{STUDY_ID} has no aggregate Cancer type:Lung factor evidence")
    lung_line_resolutions = [_lung_cell_line(row) for row in lung_rows]
    unresolved_lung_row_count = sum(
        cell_line is None for cell_line, _mode in lung_line_resolutions
    )
    lung_line_counts = Counter(
        cell_line
        for cell_line, _mode in lung_line_resolutions
        if cell_line is not None
    )
    lung_line_derivation_counts: dict[str, Counter[str]] = {}
    for cell_line, mode in lung_line_resolutions:
        if cell_line is not None:
            lung_line_derivation_counts.setdefault(cell_line, Counter())[mode] += 1
    lung_cell_lines = sorted(lung_line_counts)
    factor_source_counts = Counter(
        str(row.get("sample_source") or "not_reported").strip() or "not_reported"
        for row in factor_rows
    )
    factor_species_counts = Counter(
        str(row.get("species") or "not_reported").strip() or "not_reported"
        for row in factor_rows
    )
    raw_data_key_absent_count = sum("raw_data" not in row for row in factor_rows)
    raw_data_blank_count = sum(
        "raw_data" in row and not str(row.get("raw_data") or "").strip()
        for row in factor_rows
    )
    rows_with_raw_filename = sum(
        "raw_data" in row and bool(str(row.get("raw_data") or "").strip())
        for row in factor_rows
    )
    observed_lung_cell_lines = frozenset(lung_cell_lines)
    if len(factor_rows) != EXPECTED_FACTOR_ROW_COUNT:
        raise ValueError(
            f"{STUDY_ID} factor-row count drifted: {len(factor_rows)} != "
            f"{EXPECTED_FACTOR_ROW_COUNT}"
        )
    if len(lung_rows) != EXPECTED_LUNG_FACTOR_ROW_COUNT:
        raise ValueError(
            f"{STUDY_ID} lung-factor count drifted: {len(lung_rows)} != "
            f"{EXPECTED_LUNG_FACTOR_ROW_COUNT}"
        )
    if unresolved_lung_row_count:
        raise ValueError(
            f"{STUDY_ID} has {unresolved_lung_row_count} unresolved lung cell-line row(s)"
        )
    if observed_lung_cell_lines != EXPECTED_LUNG_CELL_LINES:
        raise ValueError(
            f"{STUDY_ID} lung cell-line set drifted: {sorted(observed_lung_cell_lines)}"
        )
    if dict(lung_line_counts) != EXPECTED_LUNG_CELL_LINE_COUNTS:
        raise ValueError(
            f"{STUDY_ID} lung cell-line row counts drifted: {dict(lung_line_counts)}"
        )
    try:
        summary_row_count = int(str(summary_row.get("number_of_samples") or ""))
    except ValueError as exc:
        raise ValueError(f"{STUDY_ID} summary sample-row count is not an integer") from exc
    if summary_row_count != len(factor_rows):
        raise ValueError(
            f"{STUDY_ID} summary/factor row counts disagree: "
            f"{summary_row_count} != {len(factor_rows)}"
        )

    summary = _selected(
        summary_row,
        (
            "study_id",
            "study_title",
            "species",
            "analysis_type",
            "number_of_samples",
            "release_date",
            "license",
        ),
    )
    analyses = [
        _selected(
            row,
            (
                "study_id",
                "analysis_id",
                "analysis_type",
                "analysis_summary",
                "chromatography_type",
                "ms_instrument_name",
                "ms_instrument_type",
                "ion_source",
                "units",
            ),
        )
        for row in analysis_rows
    ]
    return {
        "schema_version": "mw-lung-cancer-current-supplements-1.1",
        "retrieved_at_utc": retrieved_at_utc,
        "records": [
            {
                "study_id": STUDY_ID,
                "review_class": "human_in_vitro_cell_post_snapshot_factor_verified",
                "inclusion_status": "supplemental_candidate_requires_human_review",
                "discovery_basis": (
                    "reviewer-nominated post-snapshot accession plus current structured "
                    "metadata and aggregate factor verification"
                ),
                "summary": summary,
                "analyses": analyses,
                "aggregate_factor_evidence": {
                    "factor_row_count": len(factor_rows),
                    "lung_cancer_type_factor_row_count": len(lung_rows),
                    "lung_cell_lines": lung_cell_lines,
                    "lung_cell_line_evidence": {
                        cell_line: {
                            "row_count": lung_line_counts[cell_line],
                            "derivation_counts": dict(
                                sorted(lung_line_derivation_counts[cell_line].items())
                            ),
                        }
                        for cell_line in lung_cell_lines
                    },
                    "lung_cell_line_unresolved_row_count": unresolved_lung_row_count,
                    "sample_source_counts": dict(sorted(factor_source_counts.items())),
                    "species_counts": dict(sorted(factor_species_counts.items())),
                    "factor_rows_with_raw_data_filename": rows_with_raw_filename,
                    "factor_rows_with_blank_raw_data_value": raw_data_blank_count,
                    "factor_rows_without_raw_data_key": raw_data_key_absent_count,
                },
                "structured_context": {
                    "sample_sources": source_labels,
                    "disease_values": disease_labels,
                },
                "availability": {
                    "structured_data_endpoint": availability["structured_data"],
                    "named_metabolite_download": availability[
                        "named_metabolite_download"
                    ],
                    "supplementary_archive": availability["supplementary_archive"],
                    "interpretation_boundary": (
                        "Each probe records a nonempty 2xx response, empty 2xx response, exact "
                        "HTTP error, timeout, or transport error. Probe failure is not converted "
                        "to asset absence, and blank or absent factor raw_data fields (as "
                        "recorded by the field-state counts) do not establish that raw files "
                        "are globally absent."
                    ),
                },
                "source_urls": ENDPOINTS,
                "response_checksums_sha256": {
                    "summary": json_sha256(summary_rows),
                    "analysis": json_sha256(analysis_rows),
                    "factors": json_sha256(factor_rows),
                    "source": json_sha256(source_rows),
                    "disease": json_sha256(disease_rows),
                },
                "missing_or_unknown_evidence": {
                    "factor_species": (
                        f"not reported in {factor_species_counts.get('not_reported', 0)} of "
                        f"{len(factor_rows)} factor rows; Homo sapiens comes from the summary"
                    ),
                    "analysis_fields_not_reported": sorted(
                        field
                        for field in (
                            "analysis_type",
                            "chromatography_type",
                            "ms_instrument_name",
                            "ms_instrument_type",
                            "ion_source",
                            "units",
                        )
                        if not any(str(row.get(field) or "").strip() for row in analysis_rows)
                    ),
                    "raw_file_availability": (
                        "unknown/incomplete; observed "
                        f"{rows_with_raw_filename} nonblank, {raw_data_blank_count} blank, "
                        f"and {raw_data_key_absent_count} absent raw_data field(s) across "
                        f"{len(factor_rows)} factor rows; this metadata-only probe does not "
                        "establish repository-wide absence"
                    ),
                    "post_snapshot_discovery_universe": (
                        "not preserved by this targeted supplement refresher"
                    ),
                },
                "review_questions": [
                    "Confirm the lung-line assignments and whether all six rows are biological or technical replicates.",
                    "Determine whether raw instrument files exist despite blank or absent factor raw_data fields.",
                    "Keep this cultured-cell evidence separate from human-participant cohorts.",
                ],
            }
        ],
        "persistence_boundary": (
            "No local_sample_id, mb_sample_id, raw filename, sample-level factor row, or "
            "quantitative metabolite value is persisted; full responses are represented only "
            "by aggregate counts and SHA-256 digests."
        ),
    }


def fetch_supplement_bundle(
    *,
    fetcher: Fetch = fetch_json,
    availability_probe: AvailabilityProbe = probe_endpoint,
    retrieved_at_utc: str | None = None,
) -> dict[str, Any]:
    summary_rows = records(fetcher(ENDPOINTS["summary"]), endpoint=ENDPOINTS["summary"])
    analysis_rows = records(fetcher(ENDPOINTS["analysis"]), endpoint=ENDPOINTS["analysis"])
    factor_rows = records(fetcher(ENDPOINTS["factors"]), endpoint=ENDPOINTS["factors"])
    source_rows = records(fetcher(ENDPOINTS["source"]), endpoint=ENDPOINTS["source"])
    disease_rows = records(fetcher(ENDPOINTS["disease"]), endpoint=ENDPOINTS["disease"])
    availability = {
        "structured_data": availability_probe(ENDPOINTS["structured_data"]),
        "named_metabolite_download": availability_probe(
            ENDPOINTS["named_metabolite_download"]
        ),
        "supplementary_archive": availability_probe(ENDPOINTS["supplementary_archive"]),
    }
    timestamp = retrieved_at_utc or datetime.now(UTC).replace(microsecond=0).isoformat()
    return build_supplement_evidence(
        summary_rows=summary_rows,
        analysis_rows=analysis_rows,
        factor_rows=factor_rows,
        source_rows=source_rows,
        disease_rows=disease_rows,
        availability=availability,
        retrieved_at_utc=timestamp,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    evidence = fetch_supplement_bundle()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    record = evidence["records"][0]
    print(
        json.dumps(
            {
                "out": str(args.out),
                "study_id": record["study_id"],
                "factor_rows": record["aggregate_factor_evidence"]["factor_row_count"],
                "lung_factor_rows": record["aggregate_factor_evidence"][
                    "lung_cancer_type_factor_row_count"
                ],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
