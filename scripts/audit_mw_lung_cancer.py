#!/usr/bin/env python3
"""Audit the structured Metabolomics Workbench rat lane for lung cancer.

This live, metadata-only audit deliberately does not download quantitative data or
persist sample-level factor rows. Network I/O is performed by the allowlisted
``metabolomics_workbench`` adapter; this script only summarizes the public bulk
species, disease, and sample-source indexes.

The current title evidence comes from the separately preserved keyword retrieval
in ``data/live/lung_cancer_search``. A frozen corpus summary is used to name and
screen the rat records because the MW all-study summary response is large and can
time out; that limitation is recorded in the output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from metabotyping_agentic.live_sources.metabolomics_workbench import fetch_json

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "data" / "live" / "lung_cancer_search" / "rat_structured_audit.json"
DEFAULT_SNAPSHOT = REPO_ROOT / "data" / "live" / "mw_corpus_snapshot" / "study_summaries.json"
DEFAULT_SNAPSHOT_MANIFEST = (
    REPO_ROOT / "data" / "live" / "mw_corpus_snapshot" / "manifest.json"
)
DEFAULT_TITLE_PROVENANCE = (
    REPO_ROOT / "data" / "live" / "lung_cancer_search" / "provenance.json"
)

BASE = "https://www.metabolomicsworkbench.org/rest/study/study_id/ST"
SOURCE_URLS = {
    "species": f"{BASE}/species",
    "disease": f"{BASE}/disease",
    "source": f"{BASE}/source",
}

LUNG_PATTERN = re.compile(r"\b(lung|pulmonary|bronch(?:ial|ogenic|us)?)\b", re.I)
CANCER_PATTERN = re.compile(
    r"\b(cancer|carcin(?:oma|ogenesis)?|adenocarcinoma|neoplas\w*|tumou?r|nsclc|sclc)\b",
    re.I,
)


def records(payload: Any) -> list[dict[str, Any]]:
    """Normalize MW's single-row and numbered-row JSON shapes."""

    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    values = list(payload.values())
    if values and all(isinstance(row, dict) for row in values):
        return values
    return [payload]


def validated_records(
    payload: Any,
    *,
    required_fields: tuple[str, ...],
    required_keys: tuple[str, ...] = (),
    endpoint: str,
    allow_empty: bool = False,
) -> list[dict[str, Any]]:
    """Normalize an MW response and fail closed on error or malformed rows."""

    rows = records(payload)
    if not rows and allow_empty:
        return []
    if not rows:
        raise ValueError(f"MW endpoint returned no rows: {endpoint}")
    malformed = [
        index
        for index, row in enumerate(rows, start=1)
        if any(not str(row.get(field) or "").strip() for field in required_fields)
        or any(field not in row for field in required_keys)
    ]
    if malformed:
        raise ValueError(
            f"MW endpoint returned malformed/error rows at positions {malformed[:5]}: {endpoint}"
        )
    return rows


def validated_rat_summary(
    payload: Any,
    *,
    expected_study_id: str,
    endpoint: str,
) -> dict[str, Any]:
    """Require exactly one correctly identified rat summary row."""

    rows = validated_records(
        payload,
        required_fields=("study_id", "study_title", "species"),
        endpoint=endpoint,
    )
    if len(rows) != 1:
        raise ValueError(
            f"MW summary endpoint returned {len(rows)} rows for {expected_study_id}: {endpoint}"
        )
    row = rows[0]
    returned_study_id = str(row.get("study_id") or "").strip().upper()
    species = str(row.get("species") or "").strip()
    species_tokens = {
        token.strip().casefold()
        for token in re.split(r"[;,|]", species)
        if token.strip()
    }
    if (
        returned_study_id != expected_study_id
        or "rattus norvegicus" not in species_tokens
    ):
        raise ValueError(
            "MW summary identity/species mismatch: "
            f"expected {expected_study_id}/Rattus norvegicus, "
            f"received {returned_study_id}/{species}"
        )
    return row


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def json_sha256(value: Any) -> str:
    """Hash a JSON-compatible value using a stable canonical encoding."""

    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _values_by_study(rows: list[dict[str, Any]], field: str) -> dict[str, set[str]]:
    values: dict[str, set[str]] = {}
    for row in rows:
        study_id = str(row.get("Study ID") or "").strip()
        value = str(row.get(field) or "").strip()
        if study_id and value:
            values.setdefault(study_id, set()).add(value)
    return values


def _rat_study_ids(species_rows: list[dict[str, Any]]) -> set[str]:
    return {
        str(row.get("Study ID") or "").strip()
        for row in species_rows
        if str(row.get("Latin name") or "").strip().casefold() == "rattus norvegicus"
        and str(row.get("Study ID") or "").strip()
    }


def _study_ids(rows: list[dict[str, Any]], id_field: str = "Study ID") -> set[str]:
    """Return every nonblank study ID, including rows whose value is blank."""

    return {
        str(row.get(id_field) or "").strip()
        for row in rows
        if str(row.get(id_field) or "").strip()
    }


def build_audit(
    *,
    species_rows: list[dict[str, Any]],
    disease_rows: list[dict[str, Any]],
    source_rows: list[dict[str, Any]],
    summaries: list[dict[str, Any]],
    frozen_summary_ids: set[str] | None = None,
    title_provenance: dict[str, Any],
    snapshot_manifest: dict[str, Any],
    retrieved_at_utc: str,
) -> dict[str, Any]:
    """Build a deterministic rat structured-index audit."""

    rat_ids = _rat_study_ids(species_rows)
    disease_by_study = _values_by_study(disease_rows, "Disease")
    source_by_study = _values_by_study(source_rows, "Sample source")
    disease_index_ids = _study_ids(disease_rows)
    source_index_ids = _study_ids(source_rows)
    summary_by_study = {
        str(row.get("study_id") or "").strip(): row
        for row in summaries
        if row.get("study_id")
    }
    frozen_ids = set(summary_by_study) if frozen_summary_ids is None else frozen_summary_ids
    rat_ids_missing_frozen_summary = sorted(rat_ids - frozen_ids)

    def title(study_id: str) -> str:
        return str(summary_by_study.get(study_id, {}).get("study_title") or "")

    def evidence(study_id: str, pattern: re.Pattern[str]) -> list[str]:
        hits: list[str] = []
        study_title = title(study_id)
        if pattern.search(study_title):
            hits.append(f"title:{study_title}")
        hits.extend(
            f"disease:{value}"
            for value in sorted(disease_by_study.get(study_id, set()))
            if pattern.search(value)
        )
        hits.extend(
            f"source:{value}"
            for value in sorted(source_by_study.get(study_id, set()))
            if pattern.search(value)
        )
        return hits

    lung_evidence_by_study = {
        sid: hits for sid in rat_ids if (hits := evidence(sid, LUNG_PATTERN))
    }
    oncology_evidence_by_study = {
        sid: hits for sid in rat_ids if (hits := evidence(sid, CANCER_PATTERN))
    }
    rat_lung_ids = set(lung_evidence_by_study)
    rat_oncology_ids = set(oncology_evidence_by_study)
    # This intersection is a deliberately sensitive candidate screen. Evidence
    # may be split across fields (for example pulmonary in the title and cancer
    # in the disease index), so every hit still requires accession-level review.
    rat_candidate_ids = rat_lung_ids & rat_oncology_ids

    rat_ids_missing_title = sorted(sid for sid in rat_ids if not title(sid))
    rat_ids_missing_disease_index = sorted(rat_ids - disease_index_ids)
    rat_ids_blank_only_disease = sorted(
        (rat_ids & disease_index_ids) - set(disease_by_study)
    )
    rat_ids_missing_source_index = sorted(rat_ids - source_index_ids)
    rat_ids_blank_only_source = sorted(
        (rat_ids & source_index_ids) - set(source_by_study)
    )
    rat_ids_with_complete_screening_metadata = sorted(
        sid
        for sid in rat_ids
        if title(sid)
        and disease_by_study.get(sid)
        and source_by_study.get(sid)
    )
    coverage_gap_count = len(
        set(rat_ids_missing_title)
        | set(rat_ids_missing_disease_index)
        | set(rat_ids_blank_only_disease)
        | set(rat_ids_missing_source_index)
        | set(rat_ids_blank_only_source)
    )

    def card(study_id: str) -> dict[str, Any]:
        summary = summary_by_study.get(study_id, {})
        title_status = (
            "title_present"
            if title(study_id)
            else (
                "summary_present_title_blank"
                if study_id in summary_by_study
                else "summary_not_available"
            )
        )
        disease_status = (
            "values_present"
            if disease_by_study.get(study_id)
            else (
                "index_rows_present_values_blank"
                if study_id in disease_index_ids
                else "study_id_not_present_in_index"
            )
        )
        source_status = (
            "values_present"
            if source_by_study.get(study_id)
            else (
                "index_rows_present_values_blank"
                if study_id in source_index_ids
                else "study_id_not_present_in_index"
            )
        )
        return {
            "study_id": study_id,
            "study_title": summary.get("study_title") or "not_available_in_frozen_summary",
            "species": summary.get("species") or "Rattus norvegicus (species index)",
            "sample_sources": sorted(source_by_study.get(study_id, set())),
            "disease_values": sorted(disease_by_study.get(study_id, set())),
            "metadata_coverage_status": {
                "title": title_status,
                "disease_index": disease_status,
                "sample_source_index": source_status,
            },
            "lung_evidence": lung_evidence_by_study.get(study_id, []),
            "oncology_evidence": oncology_evidence_by_study.get(study_id, []),
            "analysis_type": summary.get("analysis_type") or "not_reported",
            "number_of_samples": summary.get("number_of_samples") or "not_reported",
            "release_date": summary.get("release_date") or "not_reported",
            "study_url": (
                "https://www.metabolomicsworkbench.org/data/DRCCMetadata.php?"
                f"Mode=Study&StudyID={study_id}"
            ),
        }

    lung_context_non_cancer = sorted(rat_lung_ids - rat_candidate_ids)
    oncology_non_lung = sorted(rat_oncology_ids - rat_candidate_ids)
    title_queries = title_provenance.get("query_expressions", [])
    title_query_rat_result = title_provenance.get("rat_result", "not_recorded")

    return {
        "schema_version": "mw-rat-lung-cancer-structured-audit-1.2",
        "retrieved_at_utc": retrieved_at_utc,
        "result": {
            "rat_lung_cancer_candidate_count": len(rat_candidate_ids),
            "rat_lung_cancer_candidates": [card(sid) for sid in sorted(rat_candidate_ids)],
            "candidate_definition": (
                "Rattus norvegicus record with at least one lung/pulmonary evidence hit and "
                "at least one oncology evidence hit across title, disease, or sample-source "
                "metadata. A candidate is not a verified primary lung-cancer experiment."
            ),
            "interpretation": (
                (
                    "No Rattus norvegicus lung-cancer candidate was identified by the "
                    "cross-field structured-metadata screen. "
                    if not rat_candidate_ids
                    else (
                        f"{len(rat_candidate_ids)} Rattus norvegicus structured-metadata "
                        "candidate(s) require accession-level review. "
                    )
                )
                + "This is a repository-coverage result, not proof that no such experiment "
                "exists or that an unannotated MW record cannot exist. "
                + (
                    f"{coverage_gap_count} rat record(s) have a missing/blank title, disease, "
                    "or sample-source screening field."
                    if coverage_gap_count
                    else "All rat records had nonblank title, disease, and sample-source fields."
                )
            ),
        },
        "coverage": {
            "rat_study_count": len(rat_ids),
            "rat_studies_with_oncology_evidence_count": len(rat_oncology_ids),
            "rat_studies_with_lung_evidence_count": len(rat_lung_ids),
            "rat_studies_missing_frozen_summary_count": len(rat_ids_missing_frozen_summary),
            "rat_studies_missing_frozen_summary_ids": rat_ids_missing_frozen_summary,
            "rat_studies_missing_title_count": len(rat_ids_missing_title),
            "rat_studies_missing_title_ids": rat_ids_missing_title,
            "rat_studies_missing_disease_index_count": len(
                rat_ids_missing_disease_index
            ),
            "rat_studies_missing_disease_index_ids": rat_ids_missing_disease_index,
            "rat_studies_with_blank_only_disease_rows_count": len(
                rat_ids_blank_only_disease
            ),
            "rat_studies_with_blank_only_disease_rows_ids": rat_ids_blank_only_disease,
            "rat_studies_missing_sample_source_index_count": len(
                rat_ids_missing_source_index
            ),
            "rat_studies_missing_sample_source_index_ids": rat_ids_missing_source_index,
            "rat_studies_with_blank_only_sample_source_rows_count": len(
                rat_ids_blank_only_source
            ),
            "rat_studies_with_blank_only_sample_source_rows_ids": rat_ids_blank_only_source,
            "rat_studies_with_complete_screening_metadata_count": len(
                rat_ids_with_complete_screening_metadata
            ),
            "rat_studies_with_any_screening_metadata_gap_count": coverage_gap_count,
            "rat_screening_metadata_coverage_status": (
                "complete_for_all_rat_studies"
                if coverage_gap_count == 0
                else "coverage_gaps_present"
            ),
            "species_source_row_count": len(species_rows),
            "disease_source_row_count": len(disease_rows),
            "sample_source_row_count": len(source_rows),
            "species_rows_missing_latin_name": sum(
                not str(row.get("Latin name") or "").strip() for row in species_rows
            ),
            "disease_rows_missing_value": sum(
                not str(row.get("Disease") or "").strip() for row in disease_rows
            ),
            "sample_source_rows_missing_value": sum(
                not str(row.get("Sample source") or "").strip() for row in source_rows
            ),
            "title_keyword_query_count": len(title_queries),
            "title_keyword_rat_result": title_query_rat_result,
        },
        "near_misses": {
            "rat_lung_or_pulmonary_context_without_oncology_evidence": [
                card(sid) for sid in lung_context_non_cancer
            ],
            "rat_oncology_records_without_lung_evidence": [
                card(sid) for sid in oncology_non_lung
            ],
        },
        "source_urls": SOURCE_URLS,
        "frozen_title_source": {
            "path": "data/live/mw_corpus_snapshot/study_summaries.json",
            "retrieved_at_utc": snapshot_manifest.get("retrieved_at_utc", "not_recorded"),
        },
        "title_keyword_source": {
            "path": "data/live/lung_cancer_search/provenance.json",
            "retrieved_at_utc": title_provenance.get("retrieved_utc", "not_recorded"),
            "query_expressions": title_queries,
        },
        "limitations": [
            "MW species, disease, and source values are submitter/repository metadata and may conflict.",
            "The frozen all-study summaries predate this audit; missing current rat summaries are fetched individually and current title-keyword results provide a second title-search layer.",
            "Records lacking both disease annotation and informative title/source text remain a recall gap.",
            "Blank structured-index annotation values are retained and counted as coverage gaps, not converted to negative evidence.",
            "Sample counts are MW sample rows, not participant or animal counts.",
            "No sample-level factor rows or quantitative matrices were persisted by this audit.",
        ],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--snapshot-manifest", type=Path, default=DEFAULT_SNAPSHOT_MANIFEST)
    parser.add_argument("--title-provenance", type=Path, default=DEFAULT_TITLE_PROVENANCE)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    retrieved_at = datetime.now(UTC).replace(microsecond=0).isoformat()
    # Blank annotation values are preserved as explicit coverage gaps; a row
    # without a study identifier (including HTTP-200 error objects) is fatal.
    required_keys = {
        "species": ("Latin name",),
        "disease": ("Disease",),
        "source": ("Sample source",),
    }
    live = {
        name: validated_records(
            fetch_json(url),
            required_fields=("Study ID",),
            required_keys=required_keys[name],
            endpoint=url,
        )
        for name, url in SOURCE_URLS.items()
    }
    for name, value_field in {
        "species": "Latin name",
        "disease": "Disease",
        "source": "Sample source",
    }.items():
        if not any(str(row.get(value_field) or "").strip() for row in live[name]):
            raise ValueError(f"MW {name} endpoint returned an all-blank evidence lane")
    frozen_summaries = json.loads(args.snapshot.read_text(encoding="utf-8"))
    frozen_summary_ids = {
        str(row.get("study_id") or "").strip()
        for row in frozen_summaries
        if isinstance(row, dict) and row.get("study_id")
    }
    summaries = list(frozen_summaries)
    current_summary_supplements: list[dict[str, Any]] = []
    missing_rat_summary_ids = sorted(_rat_study_ids(live["species"]) - frozen_summary_ids)
    for study_id in missing_rat_summary_ids:
        source_url = f"https://www.metabolomicsworkbench.org/rest/study/study_id/{study_id}/summary"
        try:
            payload = fetch_json(source_url)
            first_summary = validated_rat_summary(
                payload,
                expected_study_id=study_id,
                endpoint=source_url,
            )
        except Exception as exc:
            current_summary_supplements.append(
                {
                    "study_id": study_id,
                    "source_url": source_url,
                    "status": "fetch_error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        supplement_rows = [first_summary]
        summaries.extend(supplement_rows)
        current_summary_supplements.append(
            {
                "study_id": study_id,
                "source_url": source_url,
                "status": "ok",
                "response_sha256": json_sha256(supplement_rows),
                "study_title": str(first_summary.get("study_title") or ""),
                "species": str(first_summary.get("species") or ""),
                "release_date": str(first_summary.get("release_date") or ""),
                "analysis_type": str(first_summary.get("analysis_type") or ""),
                "number_of_samples": str(first_summary.get("number_of_samples") or ""),
            }
        )
    snapshot_manifest = json.loads(args.snapshot_manifest.read_text(encoding="utf-8"))
    title_provenance = json.loads(args.title_provenance.read_text(encoding="utf-8"))
    audit = build_audit(
        species_rows=live["species"],
        disease_rows=live["disease"],
        source_rows=live["source"],
        summaries=summaries,
        frozen_summary_ids=frozen_summary_ids,
        title_provenance=title_provenance,
        snapshot_manifest=snapshot_manifest,
        retrieved_at_utc=retrieved_at,
    )
    audit["input_checksums"] = {
        "data/live/mw_corpus_snapshot/study_summaries.json": sha256(args.snapshot),
        "data/live/mw_corpus_snapshot/manifest.json": sha256(args.snapshot_manifest),
        "data/live/lung_cancer_search/provenance.json": sha256(args.title_provenance),
    }
    audit["live_response_checksums_sha256"] = {
        name: json_sha256(rows) for name, rows in sorted(live.items())
    }
    audit["current_summary_supplements"] = current_summary_supplements
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(audit, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "out": str(args.out),
                "rat_studies": audit["coverage"]["rat_study_count"],
                "rat_lung_cancer_candidates": audit["result"][
                    "rat_lung_cancer_candidate_count"
                ],
                "rat_oncology_without_lung_evidence": len(
                    audit["near_misses"]["rat_oncology_records_without_lung_evidence"]
                ),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
