#!/usr/bin/env python3
"""Refresh the Metabolomics Workbench lung-cancer title candidate set.

Network I/O is delegated to the allowlisted Metabolomics Workbench adapter.
This script persists only study-level summaries and aggregated public source and
disease labels; it never writes sample-factor rows or quantitative matrices.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from metabotyping_agentic.live_sources.metabolomics_workbench import fetch_json

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "data" / "live" / "lung_cancer_search" / "mw_lung_cancer_studies.csv"
DEFAULT_PROVENANCE = REPO_ROOT / "data" / "live" / "lung_cancer_search" / "provenance.json"

BASE_URL = "https://www.metabolomicsworkbench.org/rest/study"
TITLE_EXPRESSIONS = (
    "lung cancer",
    "lung adenocarcinoma",
    "lung carcinoma",
    "non-small cell lung",
    "NSCLC",
    "lung tumor",
    "lung neoplasm",
)
SOURCE_URL = f"{BASE_URL}/study_id/ST/source"
DISEASE_URL = f"{BASE_URL}/study_id/ST/disease"
Fetch = Callable[[str], Any]
NO_RESULTS_PATTERN = re.compile(
    r"^(?:no|zero) (?:matching )?(?:records?|results?|data)(?: (?:were )?found)?[.!]?$",
    re.I,
)


def records(payload: Any) -> list[dict[str, Any]]:
    """Normalize MW's list, single-object, and numbered-object responses."""

    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    values = list(payload.values())
    if values and all(isinstance(row, dict) for row in values):
        return values
    return [payload]


def query_records(payload: Any, *, endpoint: str) -> list[dict[str, Any]]:
    """Return title-query rows while distinguishing no hits from endpoint errors."""

    if payload == []:
        return []
    if isinstance(payload, dict) and set(payload) == {"error"}:
        message = str(payload["error"] or "").strip()
        if NO_RESULTS_PATTERN.fullmatch(message):
            return []
    rows = records(payload)
    if not rows or any(not str(row.get("study_id") or "").strip() for row in rows):
        raise ValueError(f"MW title endpoint returned a malformed/error response: {endpoint}")
    return rows


def context_records(
    payload: Any,
    *,
    endpoint: str,
    value_field: str,
) -> list[dict[str, Any]]:
    """Validate a bulk study context response before absence can be inferred."""

    rows = records(payload)
    if not rows or any(
        not str(row.get("Study ID") or "").strip() or value_field not in row
        for row in rows
    ):
        raise ValueError(f"MW bulk endpoint returned a malformed/error response: {endpoint}")
    if not any(str(row.get(value_field) or "").strip() for row in rows):
        raise ValueError(f"MW bulk endpoint returned an all-blank evidence lane: {endpoint}")
    return rows


def json_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _values_by_study(
    rows: list[dict[str, Any]],
    *,
    value_field: str,
) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for row in rows:
        study_id = str(row.get("Study ID") or "").strip().upper()
        value = str(row.get(value_field) or "").strip()
        if study_id and value:
            result.setdefault(study_id, set()).add(value)
    return result


def _species_lane(species: str) -> str:
    return {
        "Homo sapiens": "human_candidate",
        "Rattus norvegicus": "rat_candidate",
        "Mus musculus": "mouse_candidate_not_rat",
    }.get(species, "other_or_unreported_species_candidate")


def build_candidates(
    query_rows: dict[str, list[dict[str, Any]]],
    *,
    source_rows: list[dict[str, Any]],
    disease_rows: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Merge title-query results without upgrading them to reviewed studies."""

    summaries: dict[str, dict[str, Any]] = {}
    matched_queries: dict[str, set[str]] = {}
    summary_urls: dict[str, set[str]] = {}
    conflicting_fields: dict[str, set[str]] = {}
    compared_fields = (
        "study_title",
        "species",
        "analysis_type",
        "number_of_samples",
        "institute",
        "license",
        "release_date",
    )
    for expression, rows in query_rows.items():
        endpoint = f"{BASE_URL}/study_title/{quote(expression, safe='')}/summary"
        for row in rows:
            study_id = str(row.get("study_id") or "").strip().upper()
            if not study_id:
                continue
            if study_id in summaries:
                for field in compared_fields:
                    previous = str(summaries[study_id].get(field) or "").strip()
                    current = str(row.get(field) or "").strip()
                    if previous and current and previous != current:
                        conflicting_fields.setdefault(study_id, set()).add(field)
            else:
                summaries[study_id] = dict(row)
            matched_queries.setdefault(study_id, set()).add(expression)
            summary_urls.setdefault(study_id, set()).add(endpoint)

    sources = _values_by_study(source_rows, value_field="Sample source")
    diseases = _values_by_study(disease_rows, value_field="Disease")
    result: list[dict[str, str]] = []
    for study_id in sorted(summaries):
        summary = summaries[study_id]
        species = str(summary.get("species") or "").strip()
        result.append(
            {
                "study_id": study_id,
                "study_title": str(summary.get("study_title") or "").strip(),
                "species_reported": species,
                "species_lane": _species_lane(species),
                "sample_sources": "; ".join(sorted(sources.get(study_id, set()))),
                "disease_values": "; ".join(sorted(diseases.get(study_id, set()))),
                "mw_sample_rows": str(summary.get("number_of_samples") or "").strip(),
                "analysis_type": str(summary.get("analysis_type") or "").strip(),
                "institute": str(summary.get("institute") or "").strip(),
                "license": str(summary.get("license") or "").strip(),
                "release_date": str(summary.get("release_date") or "").strip(),
                "matched_queries": "; ".join(sorted(matched_queries[study_id])),
                "summary_source_urls": "; ".join(sorted(summary_urls[study_id])),
                "study_url": (
                    "https://www.metabolomicsworkbench.org/data/DRCCMetadata.php?"
                    f"Mode=Study&StudyID={study_id}"
                ),
                "summary_conflict_fields": "; ".join(
                    sorted(conflicting_fields.get(study_id, set()))
                ),
                "review_status": "title_candidate_requires_adjudication",
            }
        )
    return result


def fetch_candidate_bundle(
    *,
    fetcher: Fetch = fetch_json,
    retrieved_at_utc: str | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Fetch current title candidates and return rows plus provenance."""

    query_payloads: dict[str, list[dict[str, Any]]] = {}
    query_provenance: list[dict[str, Any]] = []
    for expression in TITLE_EXPRESSIONS:
        endpoint = f"{BASE_URL}/study_title/{quote(expression, safe='')}/summary"
        payload = fetcher(endpoint)
        rows = query_records(payload, endpoint=endpoint)
        query_payloads[expression] = rows
        query_provenance.append(
            {
                "keyword": expression,
                "endpoint": endpoint,
                "status": "ok" if rows else "no_hits",
                "reported_hits": len(rows),
                "response_sha256": json_sha256(rows),
            }
        )

    source_rows = context_records(
        fetcher(SOURCE_URL),
        endpoint=SOURCE_URL,
        value_field="Sample source",
    )
    disease_rows = context_records(
        fetcher(DISEASE_URL),
        endpoint=DISEASE_URL,
        value_field="Disease",
    )
    candidates = build_candidates(
        query_payloads,
        source_rows=source_rows,
        disease_rows=disease_rows,
    )
    species_counts: dict[str, int] = {}
    for row in candidates:
        species = row["species_reported"] or "not_reported"
        species_counts[species] = species_counts.get(species, 0) + 1

    timestamp = retrieved_at_utc or datetime.now(UTC).replace(microsecond=0).isoformat()
    rat_count = species_counts.get("Rattus norvegicus", 0)
    candidate_ids = [row["study_id"] for row in candidates]
    provenance = {
        "schema_version": "mw-lung-cancer-title-candidates-1.1",
        "retrieved_utc": timestamp,
        "source": "metabolomics_workbench_rest",
        "lane": "exploratory_disease_title_keyword_search",
        "query_expressions": query_provenance,
        "unique_candidate_count": len(candidates),
        "candidate_ids_sha256": json_sha256(candidate_ids),
        "candidate_rows_sha256": json_sha256(candidates),
        "candidate_species_counts": dict(sorted(species_counts.items())),
        "bulk_contexts": {
            "sample_source": {
                "endpoint": SOURCE_URL,
                "row_count": len(source_rows),
                "missing_value_row_count": sum(
                    not str(row.get("Sample source") or "").strip()
                    for row in source_rows
                ),
                "response_sha256": json_sha256(source_rows),
            },
            "disease": {
                "endpoint": DISEASE_URL,
                "row_count": len(disease_rows),
                "missing_value_row_count": sum(
                    not str(row.get("Disease") or "").strip() for row in disease_rows
                ),
                "response_sha256": json_sha256(disease_rows),
            },
        },
        "species_source": (
            "MW study-summary species field; repository-reported and not independently "
            "verified against publications."
        ),
        "rat_result": (
            f"{rat_count} Rattus norvegicus record(s) returned by the seven exact title "
            "expressions. This is title-query coverage, not proof of repository absence."
        ),
        "coverage": (
            "Seven exact MW study-title expressions plus source/disease labels for returned "
            "study IDs; no ontology expansion or project-title corpus sweep."
        ),
        "persistence_boundary": (
            "Only study summaries and aggregated source/disease values are persisted; no "
            "sample-factor rows or quantitative metabolite matrices are written."
        ),
        "limitations": [
            "A title hit is a candidate, not a reviewed lung-cancer study.",
            "Homo sapiens includes human-derived cell lines and does not establish participants.",
            "Project-only lung-cancer labels, uninformative titles, and missing annotations remain recall gaps.",
            "MW sample-row counts are not participant or animal counts.",
        ],
    }
    return candidates, provenance


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    if not rows:
        raise ValueError("refusing to write an empty lung-cancer candidate set")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--provenance", type=Path, default=DEFAULT_PROVENANCE)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    candidates, provenance = fetch_candidate_bundle()
    _write_csv(args.out, candidates)
    args.provenance.parent.mkdir(parents=True, exist_ok=True)
    args.provenance.write_text(
        json.dumps(provenance, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "candidates": len(candidates),
                "species": provenance["candidate_species_counts"],
                "out": str(args.out),
                "provenance": str(args.provenance),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
