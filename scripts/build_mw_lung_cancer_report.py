#!/usr/bin/env python3
"""Build the review-gated Metabolomics Workbench lung-cancer report.

This script is deliberately offline.  It combines preserved Metabolomics
Workbench (MW) metadata artifacts, applies an explicit 75-accession core review
partition plus separately provenanced supplements, and writes a Markdown report
plus machine-readable review tables.
It never treats MW sample rows as participant or animal counts.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = REPO_ROOT / "data" / "live" / "lung_cancer_search"
DEFAULT_REPORT = (
    REPO_ROOT / "reports_live" / "lung_cancer" / "mw_lung_cancer_human_rat_report.md"
)

TITLE_CSV = Path("data/live/lung_cancer_search/mw_lung_cancer_studies.csv")
TITLE_PROVENANCE = Path("data/live/lung_cancer_search/provenance.json")
RAT_AUDIT = Path("data/live/lung_cancer_search/rat_structured_audit.json")
CURRENT_SUPPLEMENTAL_EVIDENCE = Path(
    "data/live/lung_cancer_search/current_supplemental_evidence.json"
)
MANUAL_METADATA_EVIDENCE = Path(
    "data/live/lung_cancer_search/manual_metadata_evidence.json"
)
SNAPSHOT_SUMMARIES = Path("data/live/mw_corpus_snapshot/study_summaries.json")
SNAPSHOT_MANIFEST = Path("data/live/mw_corpus_snapshot/manifest.json")
SOURCE_INCLUSIVE_REPORT = Path(
    "reports_live/cancer_activity/mw_cancer_exercise_screen.md"
)

REVIEWED_CSV_NAME = "mw_lung_cancer_reviewed.csv"
RAT_NEAR_MISSES_NAME = "rat_near_misses.csv"
MANIFEST_NAME = "manifest.json"

HUMAN_PARTICIPANT_OR_PATIENT_DERIVED = frozenset(
    """
    ST000104 ST000220 ST000367 ST000368 ST000369 ST000385 ST000386 ST000388
    ST000389 ST000390 ST000391 ST000392 ST000396 ST001269 ST001527 ST001937
    ST002082 ST002120 ST002773 ST002996 ST003322 ST003581 ST003599 ST003740
    ST003950 ST003989 ST004177 ST004184 ST004818 ST004975
    """.split()
)

HUMAN_IN_VITRO_CELL = frozenset(
    """
    ST000010 ST000142 ST001610 ST001779 ST002703 ST002719 ST002755 ST003286
    ST003287 ST003370 ST003578 ST003623 ST003624 ST003625 ST004220 ST004221
    ST004225 ST004253 ST004447 ST004449 ST004458
    """.split()
)

SPECIES_IDENTITY_UNRESOLVED = frozenset({"ST004375"})
HUMAN_ADJACENT_FALSE_POSITIVE = frozenset({"ST003193"})

MOUSE_LUNG_CANCER_CANDIDATE = frozenset(
    """
    ST002066 ST002962 ST002963 ST002999 ST003883 ST003884 ST003885 ST003886
    ST003887 ST003888 ST003889 ST003890 ST003891 ST003893 ST004109 ST004182
    ST004203 ST004457 ST005097
    """.split()
)

MOUSE_ADJACENT_FALSE_POSITIVE = frozenset(
    {"ST002058", "ST002223", "ST002851"}
)

# This record was found only after reading MW's project-level metadata.  It is
# intentionally outside the 75-accession source-inclusive core partition so the
# discovery-path recall gap remains visible rather than silently changing that
# previously reviewed denominator.
SUPPLEMENTAL_PROJECT_METADATA_ONLY = frozenset({"ST000076"})
EXPECTED_SUPPLEMENTAL_PROJECT_TITLE = "CESB Lung Cancer Project"
SUPPLEMENTAL_POST_SNAPSHOT_FACTOR_VERIFIED = frozenset({"ST005114"})

CATEGORY_IDS: dict[str, frozenset[str]] = {
    "human_participant_or_patient_derived": HUMAN_PARTICIPANT_OR_PATIENT_DERIVED,
    "human_in_vitro_cell": HUMAN_IN_VITRO_CELL,
    "species_identity_unresolved_blocked": SPECIES_IDENTITY_UNRESOLVED,
    "human_adjacent_false_positive": HUMAN_ADJACENT_FALSE_POSITIVE,
    "mouse_lung_cancer_candidate_not_rat": MOUSE_LUNG_CANCER_CANDIDATE,
    "mouse_adjacent_false_positive": MOUSE_ADJACENT_FALSE_POSITIVE,
}

CATEGORY_ORDER = tuple(CATEGORY_IDS)

HUMAN_SERIES_GROUPS: tuple[tuple[str, ...], ...] = (
    ("ST000104",),
    ("ST000220",),
    ("ST000367",),
    ("ST000368", "ST000369", "ST000385", "ST000386"),
    ("ST000388", "ST000389"),
    ("ST000390", "ST000391"),
    ("ST000392",),
    ("ST000396",),
    ("ST001269",),
    ("ST001527",),
    ("ST001937",),
    ("ST002082",),
    ("ST002120", "ST002996"),
    ("ST002773",),
    ("ST003322",),
    ("ST003581",),
    ("ST003599",),
    ("ST003740",),
    ("ST003950", "ST003989", "ST004177", "ST004184"),
    ("ST004818",),
    ("ST004975",),
)

SPECIAL_NOTES = {
    "ST000104": (
        "Former-smoker epigenetic-risk context; the preserved metadata does not "
        "establish confirmed lung-cancer cases. Keep separate from case cohorts."
    ),
    "ST000367": (
        "Patient-derived matched tumour/non-tumour lung slices studied ex vivo; "
        "not a population biofluid cohort."
    ),
    "ST003193": (
        "Fibrolamellar liver carcinoma with a lung metastasis site; not primary lung cancer."
    ),
    "ST002058": (
        "4T1 breast-cancer cachexia model with lung tissue; not primary lung cancer."
    ),
    "ST002223": "Normal mouse tissue profiling; no lung-cancer model established.",
    "ST002851": (
        "Liver-metastasis organotropism study; not a primary lung-cancer model."
    ),
}

FAMILY_NOTES = {
    frozenset({"ST000368", "ST000369", "ST000385", "ST000386"}): (
        "Provisional group based on aligned adenocarcinoma biomarker and "
        "training/validation metadata; verify participant independence before summing."
    ),
    frozenset({"ST000388", "ST000389"}): (
        "Provisional LC-MS/GC-MS group based on matching pulmonary-nodule metadata; "
        "verify specimen overlap before treating as independent."
    ),
    frozenset({"ST000390", "ST000391"}): (
        "Provisional GC-MS/LC-MS group based on matching tumour/adjacent-tissue "
        "metadata; verify specimen overlap."
    ),
    frozenset({"ST002120", "ST002996"}): (
        "Provisional related NSCLC tissue-deposit group; verify cohort and local-identifier "
        "overlap before combining rows."
    ),
    frozenset({"ST003950", "ST003989", "ST004177", "ST004184"}): (
        "Provisional four-panel Thai EGFR-mutated NSCLC group based on aligned metadata; "
        "verify participant/specimen identifiers before combining."
    ),
}

RAT_SPECIAL_NOTES = {
    "ST000253": "Pulmonary-hypertension context; oncology evidence is not present in the audited fields.",
    "ST002721": "Wood-smoke pulmonary exposure; oncology evidence is not present in the audited fields.",
    "ST002765": "Gestational asthma/fetal-lung context; oncology evidence is not present in the audited fields.",
    "ST002794": (
        "Whole-thorax radiation-injury context; oncology evidence is not present in the "
        "audited fields. MW source says Blood while the title reports plasma and lung tissue."
    ),
    "ST001075": "Colon-cancer record, not lung cancer.",
    "ST002354": (
        "Oncology-labeled eicosanoid record; lung-cancer context is not established "
        "by the audited fields."
    ),
    "ST002585": "Esophageal-carcinoma record, not lung cancer.",
    "ST004603": (
        "Chemotherapy-related brain/chemobrain record; the primary cancer model or "
        "site is not established by the audited fields."
    ),
}

MW_STUDY_URL = (
    "https://www.metabolomicsworkbench.org/data/DRCCMetadata.php?"
    "Mode=Study&StudyID={study_id}"
)

EXTRA_CLASSIFICATION_EVIDENCE_URLS: dict[str, tuple[str, ...]] = {
    "ST001527": (
        "https://www.metabolomicsworkbench.org/rest/study/analysis_id/AN002548/mwtab/json",
        "https://pubmed.ncbi.nlm.nih.gov/33882406/",
    ),
    "ST004375": (
        "https://aacrjournals.org/cancerdiscovery/article/7/7/694/6001/"
        "A-Combined-PD-1-C5a-Blockade-Synergistically",
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC6521201/",
    ),
}

MANUAL_METADATA_BASIS_SUFFIX = {
    "ST001527": "+current_checksum_backed_mwtab_metadata",
    "ST004375": "+current_checksum_backed_mwtab_metadata",
}

CHECKSUM_BACKED_BIOSPECIMEN_CONTEXT = {
    "ST001527": "Patient-derived NSCLC core-biopsy material, incubated ex vivo",
    "ST004375": "393P epithelial cells (organism unresolved)",
}


def sha256(path: Path) -> str:
    """Return the SHA-256 digest of a file."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def json_sha256(value: Any) -> str:
    """Hash a JSON-compatible value using the retrieval scripts' encoding."""

    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _clean_text(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return (
        text.replace("\x91", "‘")
        .replace("\x92", "’")
        .replace("\x93", "“")
        .replace("\x94", "”")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _load_manual_metadata_evidence(
    path: Path,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Load the two checksum-backed manual-claim cards and fail closed on drift."""

    bundle = _read_json(path)
    if bundle.get("schema_version") != "mw-lung-cancer-manual-metadata-evidence-1.0":
        raise ValueError("manual metadata evidence schema is not the reviewed version")
    items = bundle.get("records")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError("manual metadata evidence records must be a list of objects")
    ids = [str(item.get("study_id") or "") for item in items]
    expected_ids = {"ST000076", "ST001527", "ST002120", "ST004375"}
    if len(ids) != len(set(ids)) or set(ids) != expected_ids:
        raise ValueError("manual metadata evidence IDs do not match the reviewed rule")
    if not _clean_text(bundle.get("retrieved_at_utc")):
        raise ValueError("manual metadata evidence lacks a retrieval timestamp")
    cards = {str(item["study_id"]): item for item in items}
    for study_id, card in cards.items():
        if not re.fullmatch(r"[0-9a-f]{64}", str(card.get("safe_metadata_sha256") or "")):
            raise ValueError(f"{study_id} manual evidence lacks a safe-metadata digest")
        claims = card.get("claims")
        if not isinstance(claims, dict) or not claims:
            raise ValueError(f"{study_id} manual evidence has no claims")
        for claim_name, claim in claims.items():
            locators = claim.get("source_locators") if isinstance(claim, dict) else None
            if not isinstance(locators, list) or not locators:
                raise ValueError(f"{study_id}/{claim_name} lacks field-level locators")
            if any(
                not all(
                    _clean_text(locator.get(field))
                    for field in ("analysis_id", "source_url", "section", "field")
                )
                for locator in locators
                if isinstance(locator, dict)
            ) or any(not isinstance(locator, dict) for locator in locators):
                raise ValueError(f"{study_id}/{claim_name} has malformed locators")
            field_digest = str(claim.get("field_value_sha256") or "")
            full_field_digest = str(claim.get("full_field_value_sha256") or "")
            if field_digest:
                if field_digest != json_sha256(claim.get("value")):
                    raise ValueError(
                        f"{study_id}/{claim_name} field-value digest does not match"
                    )
            elif not re.fullmatch(r"[0-9a-f]{64}", full_field_digest):
                raise ValueError(
                    f"{study_id}/{claim_name} lacks a valid source-field digest"
                )
    return bundle, cards


def _parse_source_inclusive_appendix(path: Path) -> dict[str, dict[str, str]]:
    """Parse the preserved seven-column Appendix A table."""

    text = path.read_text(encoding="utf-8")
    start_marker = "## Appendix A &mdash; the lung-cancer set"
    end_marker = "\n## Appendix B"
    if start_marker not in text:
        raise ValueError(f"missing Appendix A in {path}")
    section = text.split(start_marker, 1)[1].split(end_marker, 1)[0]
    parsed: dict[str, dict[str, str]] = {}
    for line in section.splitlines():
        if not line.startswith("| [ST"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 7:
            raise ValueError(f"unexpected Appendix A row: {line}")
        match = re.search(r"\[(ST\d{6})\]", cells[0])
        if not match:
            raise ValueError(f"missing study ID in Appendix A row: {line}")
        study_id = match.group(1)
        parsed[study_id] = {
            "appendix_species": cells[1],
            "mw_sample_source": cells[2],
            "mw_sample_rows": cells[3],
            "analysis_type": cells[4],
            "release_date": cells[5],
            "appendix_title": cells[6],
        }
    return parsed


def _series_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for index, group in enumerate(HUMAN_SERIES_GROUPS, start=1):
        series_id = f"H{index:02d}"
        for study_id in group:
            if study_id in mapping:
                raise ValueError(f"study assigned to two human review groups: {study_id}")
            mapping[study_id] = series_id
    if set(mapping) != set(HUMAN_PARTICIPANT_OR_PATIENT_DERIVED):
        raise ValueError("human review groups do not cover the reviewed human set")
    return mapping


def _validate_partition() -> set[str]:
    all_ids: set[str] = set()
    for category, ids in CATEGORY_IDS.items():
        overlap = all_ids & set(ids)
        if overlap:
            raise ValueError(f"overlap in category {category}: {sorted(overlap)}")
        all_ids.update(ids)
    if len(all_ids) != 75:
        raise ValueError(f"expected 75 source-inclusive candidates, found {len(all_ids)}")
    return all_ids


def _category_for(study_id: str) -> str:
    matches = [category for category, ids in CATEGORY_IDS.items() if study_id in ids]
    if len(matches) != 1:
        raise ValueError(f"expected one review category for {study_id}, found {matches}")
    return matches[0]


def _family_note(study_id: str) -> str | None:
    for family, note in FAMILY_NOTES.items():
        if study_id in family:
            return note
    return None


def _inclusion_status(study_id: str, category: str) -> str:
    if study_id == "ST000104":
        return "adjacent_human_risk_context"
    return {
        "human_participant_or_patient_derived": "candidate_human_clinical_or_patient_derived",
        "human_in_vitro_cell": "human_in_vitro_only",
        "species_identity_unresolved_blocked": "blocked_pending_species_resolution",
        "human_adjacent_false_positive": "excluded_not_primary_lung_cancer",
        "mouse_lung_cancer_candidate_not_rat": "mouse_only_not_rat",
        "mouse_adjacent_false_positive": "excluded_mouse_false_positive",
    }[category]


def _review_note(study_id: str, category: str) -> str:
    if study_id in SPECIAL_NOTES:
        return SPECIAL_NOTES[study_id]
    family_note = _family_note(study_id)
    if family_note:
        return family_note
    if category == "human_participant_or_patient_derived":
        return (
            "Human clinical or patient-derived lung-cancer candidate; verify design, "
            "cohort identity, and deposited variables before analysis."
        )
    if category == "human_in_vitro_cell":
        return "Human-derived lung-cancer cell model; not a human-participant study."
    if category == "mouse_lung_cancer_candidate_not_rat":
        return "Mouse lung-cancer candidate context; mouse is not rat."
    return "Requires human adjudication."


def _classification_evidence_urls(study_id: str) -> str:
    return MW_STUDY_URL.format(study_id=study_id)


def _reviewed_biospecimen_context(study_id: str, repository_source: str) -> str:
    return CHECKSUM_BACKED_BIOSPECIMEN_CONTEXT.get(study_id, repository_source)


def build_reviewed_records(repo_root: Path = REPO_ROOT) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Load preserved inputs and build the core plus supplemental catalog."""

    all_reviewed_ids = _validate_partition()
    series_by_study = _series_map()
    appendix = _parse_source_inclusive_appendix(repo_root / SOURCE_INCLUSIVE_REPORT)
    if set(appendix) != all_reviewed_ids:
        missing = sorted(all_reviewed_ids - set(appendix))
        extra = sorted(set(appendix) - all_reviewed_ids)
        raise ValueError(f"Appendix A/review partition mismatch; missing={missing}, extra={extra}")

    summaries = _read_json(repo_root / SNAPSHOT_SUMMARIES)
    summary_rows = [
        row for row in summaries if isinstance(row, dict) and row.get("study_id")
    ]
    summary_ids = [str(row["study_id"]) for row in summary_rows]
    if len(summary_ids) != len(set(summary_ids)):
        duplicates = sorted(
            study_id for study_id, count in Counter(summary_ids).items() if count > 1
        )
        raise ValueError(f"duplicate frozen summary study IDs: {duplicates}")
    summary_by_id = {str(row["study_id"]): row for row in summary_rows}
    missing_summaries = sorted(all_reviewed_ids - set(summary_by_id))
    if missing_summaries:
        raise ValueError(f"reviewed IDs absent from frozen summaries: {missing_summaries}")

    title_provenance = _read_json(repo_root / TITLE_PROVENANCE)
    title_rows = _read_csv(repo_root / TITLE_CSV)
    current_title_ids = {row["study_id"] for row in title_rows}
    if len(title_rows) != len(current_title_ids):
        raise ValueError("current title-search CSV contains duplicate study IDs")
    if not current_title_ids <= all_reviewed_ids:
        raise ValueError(
            "current title search contains IDs outside the source-inclusive review set: "
            f"{sorted(current_title_ids - all_reviewed_ids)}"
        )
    expected_title_count = title_provenance.get("unique_candidate_count")
    if expected_title_count is None:
        raise ValueError("title-search provenance does not declare unique_candidate_count")
    if len(current_title_ids) != int(expected_title_count):
        raise ValueError(
            "title-search CSV/provenance count mismatch: "
            f"csv={len(current_title_ids)}, provenance={expected_title_count}"
        )
    observed_species_counts = Counter(
        (row.get("species_reported") or "not_reported") for row in title_rows
    )
    if dict(sorted(observed_species_counts.items())) != title_provenance.get(
        "candidate_species_counts"
    ):
        raise ValueError("title-search CSV/provenance species counts do not match")
    candidate_ids = sorted(current_title_ids)
    if title_provenance.get("candidate_ids_sha256") != json_sha256(candidate_ids):
        raise ValueError("title-search CSV/provenance candidate ID digest does not match")
    if title_provenance.get("candidate_rows_sha256") != json_sha256(title_rows):
        raise ValueError("title-search CSV/provenance candidate row digest does not match")

    manual_evidence, manual_cards = _load_manual_metadata_evidence(
        repo_root / MANUAL_METADATA_EVIDENCE
    )
    st76_claims = manual_cards["ST000076"]["claims"]
    for claim_name in ("project_title", "subject_type", "subject_species", "cell_line"):
        claim = st76_claims.get(claim_name, {})
        if claim.get("field_value_sha256") != json_sha256(claim.get("value")):
            raise ValueError(f"ST000076/{claim_name} field-value digest does not match")
    supplemental_project_title = _clean_text(st76_claims["project_title"]["value"])
    supplemental_subject_type = _clean_text(st76_claims["subject_type"]["value"])
    supplemental_subject_species = _clean_text(st76_claims["subject_species"]["value"])
    supplemental_cell_line = _clean_text(st76_claims["cell_line"]["value"])
    if supplemental_project_title != EXPECTED_SUPPLEMENTAL_PROJECT_TITLE:
        raise ValueError("ST000076 project title drifted")
    if (
        supplemental_subject_type.casefold() != "cell culture"
        or supplemental_subject_species != "Homo sapiens"
        or supplemental_cell_line != "A549"
    ):
        raise ValueError("ST000076 human cell-line evidence drifted")
    st2120_claims = manual_cards["ST002120"]["claims"]
    st2120_project_sample_count = int(
        st2120_claims["project_reported_tissue_sample_count"]["value"]
    )
    st2120_project_patient_count = int(
        st2120_claims["project_reported_patient_count"]["value"]
    )
    if (st2120_project_sample_count, st2120_project_patient_count) != (227, 79):
        raise ValueError("ST002120 project-reported counts drifted")
    st2120_digests = {
        str(st2120_claims[name].get("full_field_value_sha256") or "")
        for name in (
            "project_reported_tissue_sample_count",
            "project_reported_patient_count",
        )
    }
    if len(st2120_digests) != 1 or not re.fullmatch(
        r"[0-9a-f]{64}", next(iter(st2120_digests), "")
    ):
        raise ValueError("ST002120 project-summary field digest is missing or inconsistent")
    st1527_claims = manual_cards["ST001527"]["claims"]
    expected_st1527_claims = {
        "study_context": (
            "patient-derived NSCLC core biopsies collected before initial treatment"
        ),
        "isotope_context": "13C-glucose enrichment",
        "ex_vivo_collection_context": (
            "tissue placed in labeled-glucose medium and incubated for 24 hours"
        ),
        "repository_sample_type": "Tumor cells",
    }
    if {
        name: _clean_text(st1527_claims.get(name, {}).get("value"))
        for name in expected_st1527_claims
    } != expected_st1527_claims:
        raise ValueError("ST001527 checksum-backed context claims drifted")
    st4375_claims = manual_cards["ST004375"]["claims"]
    expected_st4375_claims = {
        "repository_subject_species": "Homo sapiens",
        "repository_model_context": "393P syngeneic model",
        "repository_collection_context": "393P epithelial cells",
    }
    if {
        name: _clean_text(st4375_claims.get(name, {}).get("value"))
        for name in expected_st4375_claims
    } != expected_st4375_claims:
        raise ValueError("ST004375 checksum-backed repository claims drifted")
    manual_source_urls = {
        study_id: sorted(
            {
                _clean_text(locator["source_url"])
                for claim in card["claims"].values()
                for locator in claim["source_locators"]
            }
        )
        for study_id, card in manual_cards.items()
    }

    records: list[dict[str, str]] = []
    for category in CATEGORY_ORDER:
        for study_id in sorted(CATEGORY_IDS[category]):
            summary = summary_by_id[study_id]
            source = appendix[study_id]
            snapshot_rows = _clean_text(summary.get("number_of_samples"))
            if snapshot_rows != source["mw_sample_rows"]:
                raise ValueError(
                    f"MW sample-row mismatch for {study_id}: snapshot={snapshot_rows!r}, "
                    f"appendix={source['mw_sample_rows']!r}"
                )
            review_note = _review_note(study_id, category)
            if study_id == "ST002120":
                review_note = (
                    f"MW summary reports {snapshot_rows} sample rows, while current MW "
                    f"project metadata reports {st2120_project_sample_count} tissue samples "
                    f"from {st2120_project_patient_count} patients; resolve before "
                    "quantitative use."
                )
            elif study_id == "ST001527":
                review_note = (
                    f"Current checksum-backed MW metadata describes "
                    f"{st1527_claims['study_context']['value']} with "
                    f"{st1527_claims['isotope_context']['value']}; collection metadata "
                    f"describes {st1527_claims['ex_vivo_collection_context']['value']}. "
                    f"The {snapshot_rows} MW rows are not a participant denominator."
                )
            elif study_id == "ST004375":
                review_note = (
                    f"Blocked species-identity concern: MW reports "
                    f"{st4375_claims['repository_subject_species']['value']} while the "
                    f"same metadata describe a {st4375_claims['repository_model_context']['value']} "
                    f"and {st4375_claims['repository_collection_context']['value']}; "
                    "the repository fields do not safely resolve organism identity."
                )
            classification_urls = [MW_STUDY_URL.format(study_id=study_id)]
            classification_urls.extend(manual_source_urls.get(study_id, []))
            records.append(
                {
                    "study_id": study_id,
                    "study_title": _clean_text(summary.get("study_title")),
                    "species_reported": _clean_text(summary.get("species")),
                    "review_class": category,
                    "inclusion_status": _inclusion_status(study_id, category),
                    "series_id": series_by_study.get(study_id, ""),
                    "mw_sample_source": _clean_text(source["mw_sample_source"]),
                    "reviewed_biospecimen_context": _reviewed_biospecimen_context(
                        study_id, _clean_text(source["mw_sample_source"])
                    ),
                    "reviewed_context_status": (
                        "current_mwtab_metadata_supported_requires_human_review"
                        if study_id in CHECKSUM_BACKED_BIOSPECIMEN_CONTEXT
                        else "repository_source_only_no_specimen_adjudication"
                    ),
                    "mw_sample_rows": snapshot_rows,
                    "analysis_type": _clean_text(summary.get("analysis_type")),
                    "release_date": _clean_text(summary.get("release_date")),
                    "license": _clean_text(summary.get("license")),
                    "returned_by_current_title_queries": (
                        "true" if study_id in current_title_ids else "false"
                    ),
                    "study_url": MW_STUDY_URL.format(study_id=study_id),
                    "metadata_basis": (
                        "frozen_summary+source_inclusive_appendix"
                        + ("+current_title_search" if study_id in current_title_ids else "")
                        + (
                            "+checksum_backed_mwtab_biospecimen_context"
                            if study_id in CHECKSUM_BACKED_BIOSPECIMEN_CONTEXT
                            else ""
                        )
                        + MANUAL_METADATA_BASIS_SUFFIX.get(study_id, "")
                    ),
                    "classification_evidence_urls": "; ".join(
                        dict.fromkeys(classification_urls)
                    ),
                    "review_note": review_note,
                }
            )

    for study_id in sorted(SUPPLEMENTAL_PROJECT_METADATA_ONLY):
        summary = summary_by_id.get(study_id)
        if summary is None:
            raise ValueError(f"supplemental project record absent from frozen summary: {study_id}")
        records.append(
            {
                "study_id": study_id,
                "study_title": _clean_text(summary.get("study_title")),
                "species_reported": _clean_text(summary.get("species")),
                "review_class": "human_in_vitro_cell_project_metadata_only",
                "inclusion_status": "human_in_vitro_only_supplemental",
                "series_id": "",
                "mw_sample_source": "not preserved in the current source inputs",
                "reviewed_biospecimen_context": _reviewed_biospecimen_context(
                    study_id, f"{supplemental_cell_line} {supplemental_subject_type}"
                ),
                "reviewed_context_status": (
                    "current_mwtab_metadata_supported_requires_human_review"
                ),
                "mw_sample_rows": _clean_text(summary.get("number_of_samples")),
                "analysis_type": _clean_text(summary.get("analysis_type")),
                "release_date": _clean_text(summary.get("release_date")),
                "license": _clean_text(summary.get("license")),
                "returned_by_current_title_queries": "false",
                "study_url": MW_STUDY_URL.format(study_id=study_id),
                "metadata_basis": "frozen_summary+current_checksum_backed_mwtab_metadata",
                "classification_evidence_urls": "; ".join(
                    manual_source_urls[study_id]
                ),
                "review_note": (
                    f"Supplemental project-metadata-only record: MW project title "
                    f"‘{supplemental_project_title}’; {supplemental_cell_line} "
                    f"{supplemental_subject_type}. This record "
                    "exposes a recall gap in title/disease/source discovery and is outside "
                    "the 75-accession core partition."
                ),
            }
        )

    supplemental_bundle = _read_json(repo_root / CURRENT_SUPPLEMENTAL_EVIDENCE)
    if supplemental_bundle.get("schema_version") != (
        "mw-lung-cancer-current-supplements-1.1"
    ):
        raise ValueError("current supplemental evidence schema is not reviewed version 1.1")
    supplemental_items = supplemental_bundle.get("records")
    if not isinstance(supplemental_items, list) or any(
        not isinstance(item, dict) for item in supplemental_items
    ):
        raise ValueError("current supplemental evidence records must be a list of objects")
    supplemental_ids = [str(item.get("study_id") or "") for item in supplemental_items]
    if len(supplemental_ids) != len(set(supplemental_ids)):
        raise ValueError("current supplemental evidence contains duplicate study IDs")
    if len(supplemental_items) != len(SUPPLEMENTAL_POST_SNAPSHOT_FACTOR_VERIFIED):
        raise ValueError(
            "current supplemental evidence record count does not match the reviewed rule"
        )
    supplemental_by_id = {
        str(item.get("study_id") or ""): item
        for item in supplemental_items
        if item.get("study_id")
    }
    if set(supplemental_by_id) != set(SUPPLEMENTAL_POST_SNAPSHOT_FACTOR_VERIFIED):
        raise ValueError(
            "current supplemental evidence IDs do not match the reviewed rule: "
            f"{sorted(supplemental_by_id)}"
        )
    for study_id in sorted(SUPPLEMENTAL_POST_SNAPSHOT_FACTOR_VERIFIED):
        evidence = supplemental_by_id[study_id]
        summary = evidence.get("summary", {})
        aggregates = evidence.get("aggregate_factor_evidence", {})
        structured_context = evidence.get("structured_context", {})
        expected_lung_lines = {"A549", "NCI-H1299", "NCI-H441"}
        if evidence.get("review_class") != (
            "human_in_vitro_cell_post_snapshot_factor_verified"
        ):
            raise ValueError(f"{study_id} supplemental review class drifted")
        if _clean_text(summary.get("species")) != "Homo sapiens":
            raise ValueError(f"{study_id} is not validated as a human-derived record")
        if int(aggregates.get("factor_row_count", 0)) != 123:
            raise ValueError(f"{study_id} aggregate factor-row count drifted")
        if int(aggregates.get("lung_cancer_type_factor_row_count", 0)) != 6:
            raise ValueError(f"{study_id} aggregate lung-factor evidence drifted")
        if set(aggregates.get("lung_cell_lines", [])) != expected_lung_lines:
            raise ValueError(f"{study_id} aggregate lung cell-line evidence drifted")
        if int(aggregates.get("lung_cell_line_unresolved_row_count", -1)) != 0:
            raise ValueError(f"{study_id} has unresolved lung cell-line rows")
        lung_line_evidence = aggregates.get("lung_cell_line_evidence", {})
        expected_line_counts = {"A549": 2, "NCI-H1299": 2, "NCI-H441": 2}
        if {
            line: int(evidence.get("row_count", 0))
            for line, evidence in lung_line_evidence.items()
            if isinstance(evidence, dict)
        } != expected_line_counts:
            raise ValueError(f"{study_id} lung cell-line row-count evidence drifted")
        if any(
            sum(int(count) for count in evidence.get("derivation_counts", {}).values())
            != int(evidence.get("row_count", 0))
            for evidence in lung_line_evidence.values()
            if isinstance(evidence, dict)
        ):
            raise ValueError(f"{study_id} lung cell-line derivation counts disagree")
        raw_field_state_total = sum(
            int(aggregates.get(key, -1))
            for key in (
                "factor_rows_with_raw_data_filename",
                "factor_rows_with_blank_raw_data_value",
                "factor_rows_without_raw_data_key",
            )
        )
        if raw_field_state_total != int(aggregates.get("factor_row_count", 0)):
            raise ValueError(f"{study_id} raw_data field-state counts disagree")
        if _clean_text(summary.get("number_of_samples")) != str(
            aggregates["factor_row_count"]
        ):
            raise ValueError(f"{study_id} summary/factor row counts disagree")
        if not any(
            "cell" in str(value).casefold()
            for value in structured_context.get("sample_sources", [])
        ):
            raise ValueError(f"{study_id} structured source no longer supports a cell lane")
        if "missing_or_unknown_evidence" not in evidence:
            raise ValueError(f"{study_id} lacks an explicit unknown-evidence inventory")
        source_labels = "; ".join(structured_context.get("sample_sources", []))
        factor_sources = "; ".join(aggregates.get("sample_source_counts", {}))
        cell_lines = ", ".join(aggregates.get("lung_cell_lines", []))
        source_urls = evidence.get("source_urls", {})
        records.append(
            {
                "study_id": study_id,
                "study_title": _clean_text(summary.get("study_title")),
                "species_reported": _clean_text(summary.get("species")),
                "review_class": "human_in_vitro_cell_post_snapshot_factor_verified",
                "inclusion_status": "supplemental_candidate_requires_human_review",
                "series_id": "",
                "mw_sample_source": (
                    f"structured source: {source_labels or 'not reported'}; "
                    f"factor aggregate: {factor_sources or 'not reported'}"
                ),
                "reviewed_biospecimen_context": (
                    f"Cultured human cancer cells; lung subset {cell_lines or 'not resolved'}"
                ),
                "reviewed_context_status": (
                    "aggregate_factor_supported_requires_human_review"
                ),
                "mw_sample_rows": _clean_text(summary.get("number_of_samples")),
                "analysis_type": _clean_text(summary.get("analysis_type")),
                "release_date": _clean_text(summary.get("release_date")),
                "license": _clean_text(summary.get("license")),
                "returned_by_current_title_queries": "false",
                "study_url": _clean_text(source_urls.get("study_page")),
                "metadata_basis": (
                    "current_summary+structured_source_disease+aggregate_factor_review"
                ),
                "classification_evidence_urls": "; ".join(
                    _clean_text(source_urls.get(key))
                    for key in ("summary", "source", "disease", "factors", "study_page")
                    if source_urls.get(key)
                ),
                "review_note": (
                    f"Post-snapshot pan-cancer cell-line candidate: {aggregates.get('lung_cancer_type_factor_row_count')} "
                    f"MW factor rows carry Cancer type:Lung across {cell_lines}. Keep outside "
                    "participant and 75-accession core denominators; verify replicate structure "
                    "and raw-file availability."
                ),
            }
        )

    rat_audit = _read_json(repo_root / RAT_AUDIT)
    if rat_audit.get("schema_version") != "mw-rat-lung-cancer-structured-audit-1.2":
        raise ValueError("rat audit schema is not the expected reviewed version")
    rat_result = rat_audit.get("result", {})
    rat_candidates = rat_result.get("rat_lung_cancer_candidates", [])
    if rat_result.get("rat_lung_cancer_candidate_count") != len(rat_candidates):
        raise ValueError("rat audit candidate count does not match its candidate records")
    rat_candidate_ids = {str(item.get("study_id") or "") for item in rat_candidates}
    rat_near_miss_lanes = rat_audit.get("near_misses", {})
    rat_lung_near_miss_ids = {
        str(item.get("study_id") or "")
        for item in rat_near_miss_lanes.get(
            "rat_lung_or_pulmonary_context_without_oncology_evidence", []
        )
    }
    rat_oncology_near_miss_ids = {
        str(item.get("study_id") or "")
        for item in rat_near_miss_lanes.get(
            "rat_oncology_records_without_lung_evidence", []
        )
    }
    if (
        rat_candidate_ids & rat_lung_near_miss_ids
        or rat_candidate_ids & rat_oncology_near_miss_ids
        or rat_lung_near_miss_ids & rat_oncology_near_miss_ids
    ):
        raise ValueError("rat candidate and near-miss lanes are not disjoint")
    expected_rat_inputs = {
        TITLE_PROVENANCE.as_posix(): sha256(repo_root / TITLE_PROVENANCE),
        SNAPSHOT_SUMMARIES.as_posix(): sha256(repo_root / SNAPSHOT_SUMMARIES),
        SNAPSHOT_MANIFEST.as_posix(): sha256(repo_root / SNAPSHOT_MANIFEST),
    }
    rat_input_checksums = rat_audit.get("input_checksums", {})
    mismatched_rat_inputs = sorted(
        path
        for path, expected in expected_rat_inputs.items()
        if rat_input_checksums.get(path) != expected
    )
    if mismatched_rat_inputs:
        raise ValueError(
            "rat audit was not generated from the current preserved inputs: "
            f"{mismatched_rat_inputs}"
        )
    if rat_audit.get("title_keyword_source", {}).get("retrieved_at_utc") != (
        title_provenance.get("retrieved_utc")
    ):
        raise ValueError("rat audit/title-search retrieval timestamps do not match")
    retrieval_order = [
        str(title_provenance.get("retrieved_utc") or ""),
        str(manual_evidence.get("retrieved_at_utc") or ""),
        str(supplemental_bundle.get("retrieved_at_utc") or ""),
        str(rat_audit.get("retrieved_at_utc") or ""),
    ]
    if any(not timestamp for timestamp in retrieval_order) or retrieval_order != sorted(
        retrieval_order
    ):
        raise ValueError(
            "evidence retrieval order must be title search, current supplement, then rat audit"
        )

    context = {
        "core_reviewed_ids": all_reviewed_ids,
        "current_title_ids": current_title_ids,
        "supplemental_source_inclusive_ids": all_reviewed_ids - current_title_ids,
        "supplemental_project_metadata_only_ids": set(SUPPLEMENTAL_PROJECT_METADATA_ONLY),
        "supplemental_post_snapshot_ids": set(
            SUPPLEMENTAL_POST_SNAPSHOT_FACTOR_VERIFIED
        ),
        "title_provenance": title_provenance,
        "rat_audit": rat_audit,
        "current_supplemental_evidence": supplemental_bundle,
        "current_supplemental_record": supplemental_by_id["ST005114"],
        "manual_metadata_evidence": manual_evidence,
        "supplemental_project_title": supplemental_project_title,
        "st002120_project_sample_count": st2120_project_sample_count,
        "st002120_project_patient_count": st2120_project_patient_count,
        "snapshot_manifest": _read_json(repo_root / SNAPSHOT_MANIFEST),
    }
    return records, context


def build_rat_near_miss_records(rat_audit: dict[str, Any]) -> list[dict[str, str]]:
    """Flatten the two rat near-miss lanes without changing their evidence tier."""

    lanes = (
        (
            "rat_lung_or_pulmonary_context_without_oncology_evidence",
            "rat_lung_context_oncology_not_established",
        ),
        (
            "rat_oncology_records_without_lung_evidence",
            "rat_oncology_lung_context_not_established",
        ),
    )
    result: list[dict[str, str]] = []
    for source_key, review_class in lanes:
        for card in rat_audit["near_misses"][source_key]:
            study_id = str(card["study_id"])
            if study_id.startswith("ST0026") and "MoTrPAC" in str(card.get("study_title")):
                note = "Rat exercise-lung profile; oncology evidence is not present in audited metadata."
            else:
                note = RAT_SPECIAL_NOTES.get(
                    study_id,
                    "Near miss only; lung-cancer context is not established by the audited metadata.",
                )
            result.append(
                {
                    "near_miss_class": review_class,
                    "study_id": study_id,
                    "study_title": _clean_text(card.get("study_title")),
                    "species_reported": _clean_text(card.get("species")),
                    "sample_sources": "; ".join(
                        _clean_text(value) for value in card.get("sample_sources", [])
                    ),
                    "disease_values": "; ".join(
                        _clean_text(value) for value in card.get("disease_values", [])
                    ),
                    "title_metadata_status": _clean_text(
                        card.get("metadata_coverage_status", {}).get("title")
                    ),
                    "disease_metadata_status": _clean_text(
                        card.get("metadata_coverage_status", {}).get("disease_index")
                    ),
                    "sample_source_metadata_status": _clean_text(
                        card.get("metadata_coverage_status", {}).get(
                            "sample_source_index"
                        )
                    ),
                    "mw_sample_rows": _clean_text(card.get("number_of_samples")),
                    "analysis_type": _clean_text(card.get("analysis_type")),
                    "release_date": _clean_text(card.get("release_date")),
                    "study_url": _clean_text(card.get("study_url")),
                    "review_note": note,
                }
            )
    source_count = sum(len(rat_audit["near_misses"][source_key]) for source_key, _ in lanes)
    if len(result) != source_count or len({row["study_id"] for row in result}) != source_count:
        raise ValueError("rat near-miss lanes contain a missing or duplicate study ID")
    return result


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    if not rows:
        raise ValueError(f"refusing to write empty CSV: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _md_escape(value: Any) -> str:
    return _clean_text(value).replace("|", "\\|")


def _short(value: str, length: int = 76) -> str:
    value = _clean_text(value)
    if len(value) <= length:
        return value
    return value[: length - 1].rstrip() + "…"


def _study_link(study_id: str) -> str:
    return f"[{study_id}]({MW_STUDY_URL.format(study_id=study_id)})"


def _probe_label(probe: dict[str, Any]) -> str:
    status = _clean_text(probe.get("status")) or "unknown"
    http_status = probe.get("http_status")
    if status == "available":
        return (
            f"nonempty 2xx response (HTTP {http_status})"
            if http_status
            else "nonempty 2xx response"
        )
    if status == "empty_success":
        return f"an empty 2xx response (HTTP {http_status})"
    if status == "http_error":
        return f"HTTP error {http_status}" if http_status else "HTTP error"
    return status.replace("_", " ")


def _markdown_table(headers: Iterable[str], rows: Iterable[Iterable[Any]]) -> str:
    headers = list(headers)
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for row in rows:
        values = [_md_escape(value) for value in row]
        if len(values) != len(headers):
            raise ValueError("Markdown table row has the wrong number of cells")
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def render_report(
    records: list[dict[str, str]],
    rat_rows: list[dict[str, str]],
    context: dict[str, Any],
) -> str:
    """Render the evidence inventory as a self-contained Markdown report."""

    by_category: dict[str, list[dict[str, str]]] = {
        category: [row for row in records if row["review_class"] == category]
        for category in CATEGORY_ORDER
    }
    title_provenance = context["title_provenance"]
    rat_audit = context["rat_audit"]
    snapshot_manifest = context["snapshot_manifest"]

    human_rows = by_category["human_participant_or_patient_derived"]
    clinical_rows = [row for row in human_rows if row["study_id"] != "ST000104"]
    cell_rows = by_category["human_in_vitro_cell"] + [
        row
        for row in records
        if row["review_class"]
        in {
            "human_in_vitro_cell_project_metadata_only",
            "human_in_vitro_cell_post_snapshot_factor_verified",
        }
    ]
    rat_lung_rows = [
        row
        for row in rat_rows
        if row["near_miss_class"] == "rat_lung_context_oncology_not_established"
    ]
    rat_cancer_rows = [
        row
        for row in rat_rows
        if row["near_miss_class"] == "rat_oncology_lung_context_not_established"
    ]

    query_table = _markdown_table(
        ("Title expression", "Status", "Reported hits"),
        (
            (query["keyword"], query["status"], query["reported_hits"])
            for query in title_provenance["query_expressions"]
        ),
    )
    newest_clinical = sorted(
        clinical_rows,
        key=lambda row: (row["release_date"], row["study_id"]),
        reverse=True,
    )[:3]
    newest_clinical_text = ", ".join(
        f"{_study_link(row['study_id'])} (released {row['release_date']})"
        for row in newest_clinical
    )

    human_table = _markdown_table(
        (
            "Study",
            "Title",
            "MW source",
            "Review context (source unless evidence-backed)",
            "MW sample rows",
            "MW analysis type",
            "Released",
            "Provisional family",
            "Review note",
        ),
        (
            (
                _study_link(row["study_id"]),
                _short(row["study_title"]),
                row["mw_sample_source"],
                row["reviewed_biospecimen_context"],
                row["mw_sample_rows"],
                row["analysis_type"],
                row["release_date"],
                row["series_id"],
                row["review_note"],
            )
            for row in human_rows
        ),
    )

    cell_table = _markdown_table(
        (
            "Study",
            "Title",
            "MW source",
            "Review context (source unless evidence-backed)",
            "MW sample rows",
            "MW analysis type",
            "Released",
        ),
        (
            (
                _study_link(row["study_id"]),
                _short(row["study_title"]),
                row["mw_sample_source"],
                row["reviewed_biospecimen_context"],
                row["mw_sample_rows"],
                row["analysis_type"],
                row["release_date"],
            )
            for row in cell_rows
        ),
    )

    mouse_rows = (
        by_category["mouse_lung_cancer_candidate_not_rat"]
        + by_category["mouse_adjacent_false_positive"]
    )
    mouse_table = _markdown_table(
        ("Study", "Review class", "Title", "MW source", "MW sample rows", "Review note"),
        (
            (
                _study_link(row["study_id"]),
                (
                    "mouse lung-cancer candidate"
                    if row["study_id"] in MOUSE_LUNG_CANCER_CANDIDATE
                    else "false positive"
                ),
                _short(row["study_title"]),
                row["mw_sample_source"],
                row["mw_sample_rows"],
                row["review_note"],
            )
            for row in mouse_rows
        ),
    )

    rat_table = _markdown_table(
        (
            "Study",
            "Near-miss class",
            "Title",
            "Source",
            "Disease",
            "MW sample rows",
            "Why excluded",
        ),
        (
            (
                _study_link(row["study_id"]),
                (
                    "lung/pulmonary; oncology not established"
                    if row["near_miss_class"]
                    == "rat_lung_context_oncology_not_established"
                    else "oncology-labeled; lung context not established"
                ),
                _short(row["study_title"]),
                row["sample_sources"] or "not reported",
                row["disease_values"] or "not reported",
                row["mw_sample_rows"],
                row["review_note"],
            )
            for row in rat_rows
        ),
    )

    shortlist = _markdown_table(
        ("Use case", "MW study/accession family", "Why it rises to the top"),
        (
            (
                "Prospective risk",
                _study_link("ST002773"),
                "Nested case-control plasma study in never-smoking women.",
            ),
            (
                "Largest circulating atlas",
                _study_link("ST004975"),
                "Serum atlas across lung-adenocarcinoma progression; 2,268 MW sample rows.",
            ),
            (
                "Multicentre pulmonary nodules",
                _study_link("ST001937"),
                "Plasma metabolomics/lipidomics nodule-classification deposit.",
            ),
            (
                "Tissue detection/subtyping",
                f"{_study_link('ST002120')}, {_study_link('ST002996')}",
                "Large NSCLC tissue deposits; resolve the ST002120 row-count discrepancy.",
            ),
            (
                "Training/validation blood family",
                ", ".join(
                    _study_link(study_id)
                    for study_id in ("ST000368", "ST000369", "ST000385", "ST000386")
                ),
                "Provisional review group for adenocarcinoma biomarker development; verify "
                "whether accessions represent independent cohorts.",
            ),
            (
                "Non-invasive matrices",
                f"{_study_link('ST003581')} (saliva), {_study_link('ST003322')} (EBC)",
                "Large saliva deposit and exhaled-breath-condensate deposit.",
            ),
            (
                "Treatment response ex vivo",
                _study_link("ST001527"),
                "Checksum-backed MW metadata describes pre-treatment patient-derived "
                "NSCLC core biopsies with ex-vivo isotope context.",
            ),
            (
                "Recent whole blood",
                _study_link("ST004818"),
                "Pilot whole-blood NSCLC deposit with redox/one-carbon focus.",
            ),
        ),
    )

    title_timestamp = _clean_text(title_provenance.get("retrieved_utc"))
    rat_timestamp = _clean_text(rat_audit.get("retrieved_at_utc"))
    snapshot_timestamp = _clean_text(snapshot_manifest.get("retrieved_at_utc"))
    manual_evidence = context["manual_metadata_evidence"]
    manual_evidence_timestamp = _clean_text(manual_evidence.get("retrieved_at_utc"))
    supplemental_project_title = context["supplemental_project_title"]
    st2120_project_sample_count = context["st002120_project_sample_count"]
    st2120_project_patient_count = context["st002120_project_patient_count"]
    current_supplemental = context["current_supplemental_evidence"]
    current_supplement_timestamp = _clean_text(
        current_supplemental.get("retrieved_at_utc")
    )
    current_supplement_record = context["current_supplemental_record"]
    current_supplement_availability = current_supplement_record["availability"]
    current_supplement_aggregates = current_supplement_record[
        "aggregate_factor_evidence"
    ]
    lung_factor_count = int(
        current_supplement_aggregates["lung_cancer_type_factor_row_count"]
    )
    lung_cell_line_text = ", ".join(
        current_supplement_aggregates["lung_cell_lines"]
    )
    supplemental_unknown_inventory = current_supplement_record[
        "missing_or_unknown_evidence"
    ]
    supplemental_unknown_lines = "\n".join(
        f"- `{key}`: "
        + (
            ", ".join(str(item) for item in value) or "none"
            if isinstance(value, list)
            else str(value)
        )
        for key, value in sorted(supplemental_unknown_inventory.items())
    )
    named_asset_status = _probe_label(
        current_supplement_availability["named_metabolite_download"]
    )
    supplemental_asset_status = _probe_label(
        current_supplement_availability["supplementary_archive"]
    )
    structured_data_status = _probe_label(
        current_supplement_availability["structured_data_endpoint"]
    )
    coverage = rat_audit["coverage"]
    rat_candidates = rat_audit["result"]["rat_lung_cancer_candidates"]
    rat_candidate_count = len(rat_candidates)
    rat_candidate_table = (
        _markdown_table(
            ("Study", "Title", "Lung evidence", "Oncology evidence", "Review status"),
            (
                (
                    _study_link(str(card["study_id"])),
                    _short(str(card.get("study_title") or "")),
                    "; ".join(card.get("lung_evidence", [])),
                    "; ".join(card.get("oncology_evidence", [])),
                    "candidate; accession-level review required",
                )
                for card in rat_candidates
            ),
        )
        if rat_candidates
        else "No rat records met the structured candidate rule at this evidence cut."
    )
    rat_result_summary = (
        "No rat records met the structured lung-plus-oncology candidate rule"
        if rat_candidate_count == 0
        else f"{rat_candidate_count} rat record(s) met the structured candidate rule"
    )
    current_summary_supplements = rat_audit.get("current_summary_supplements", [])
    supplement_status_counts = Counter(
        str(item.get("status") or "unknown") for item in current_summary_supplements
    )
    supplement_descriptions = "; ".join(
        f"{_study_link(str(item['study_id']))}: {_short(str(item.get('study_title') or ''))} "
        f"(released {item.get('release_date') or 'not reported'}; "
        f"{item.get('status', 'unknown')})"
        for item in current_summary_supplements
    ) or "none"
    unresolved_summary_supplements = sum(
        str(item.get("status") or "unknown") != "ok"
        for item in current_summary_supplements
    )
    supplement_resolution_statement = (
        "Thus the current rat set has no unresolved title gap from the frozen-snapshot "
        "lag at this evidence cut."
        if unresolved_summary_supplements == 0
        else (
            f"{unresolved_summary_supplements} current rat summary supplement(s) remain "
            "unresolved, so title-based recall is incomplete."
        )
    )

    report = f"""# Metabolomics Workbench lung-cancer studies: human and rat review

**Evidence cut:** current title-keyword retrieval {title_timestamp}; checksum-backed manual-field review {manual_evidence_timestamp}; current supplemental review {current_supplement_timestamp}; structured rat audit {rat_timestamp}; frozen all-study summaries {snapshot_timestamp}. This is a repository metadata review, not a claim about all published lung-cancer metabolomics.

## Bottom line

- **Human clinical or patient-derived candidates:** {len(clinical_rows)} accessions remain candidate lung-cancer records, plus [{"ST000104"}]({MW_STUDY_URL.format(study_id='ST000104')}) as a former-smoker epigenetic-risk study whose metadata does not establish confirmed cancer cases. They are organized into {len(HUMAN_SERIES_GROUPS) - 1} provisional review groups plus the distinct risk-context record; these are triage groupings, not proof of cohort identity or independence.
- **Human-derived cells:** {len(cell_rows)} accessions are in-vitro lung-cancer cell candidates: 21 in the source-inclusive core, [{"ST000076"}]({MW_STUDY_URL.format(study_id='ST000076')}) from project-level metadata, and [{"ST005114"}]({MW_STUDY_URL.format(study_id='ST005114')}) from a reviewer-nominated post-snapshot follow-up with aggregate lung-factor evidence. They are mechanistic resources, not human-participant studies.
- **Rat:** {rat_result_summary} among {coverage['rat_study_count']} rat records in the audited MW structured indexes. There are {len(rat_lung_rows)} lung/pulmonary records without oncology evidence and {len(rat_cancer_rows)} oncology-labeled records without lung evidence. This bounded screen is not proof of global absence or proof that an unannotated MW record cannot exist.
- **Mouse, reported separately:** {len(by_category['mouse_lung_cancer_candidate_not_rat'])} mouse lung-cancer candidate accessions were found, plus {len(by_category['mouse_adjacent_false_positive'])} mouse false positives. **Mouse records are not rat evidence.**
- **Blocking concern:** [{"ST004375"}]({MW_STUDY_URL.format(study_id='ST004375')}) has checksum-backed MW fields reporting `Homo sapiens` while the same metadata describe a `393P syngeneic model` and `393P epithelial cells`. Those repository fields do not safely resolve organism identity, so the accession remains blocked pending source correction/adjudication.

All {len(records)} reviewed catalog rows currently report **CC BY 4.0**: 76 from the frozen summaries and ST005114 from its current summary. Licensing does not resolve biological identity, cohort independence, or fitness for harmonization.

The newest human clinical/patient-derived candidate deposits at this evidence cut are {newest_clinical_text}.

## Most useful human starting points

{shortlist}

These are curation priorities, not readiness scores. Except where explicitly described as checksum-backed, shortlist rationales are reviewer prioritization annotations requiring source-level confirmation. A high row count or recent release is not itself evidence that covariates, codebooks, raw files, or endpoint definitions are adequate.

## Human clinical and patient-derived inventory

The table includes 29 lung-cancer candidate accessions plus the ST000104 risk-context record. **MW sample rows are analytical/sample-table rows, not participant counts.** They may include blanks/QC injections, repeated specimens, multiple analytical panels, or paired accessions. The `MW source` field is preserved separately from the provisional reviewed biospecimen interpretation.

The review-context column defaults to the preserved MW source label. Only ST001527 and ST004375 extend that label with the current checksum-backed manual-field artifact; provisional family labels remain reviewer annotations requiring source-level reverification and are not promoted to extracted facts.

Public MW metadata were present for these candidates, but accession-level raw-file and download availability were not systematically captured in a checksum-bound artifact. Availability therefore remains unknown here and must be checked before analysis.

{human_table}

## Human-derived in-vitro lung-cancer models

These {len(cell_rows)} accessions are retained as a separate mechanistic lane. ST000076 is project-metadata-only, and ST005114 is a post-snapshot supplemental candidate with {lung_factor_count} MW factor rows labeled `Cancer type:Lung` across {lung_cell_line_text}. Neither is folded into the 75-accession core denominator. For ST005114, the named-metabolite endpoint produced a {named_asset_status}, the supplementary archive produced a {supplemental_asset_status}, and the standard structured-data probe produced {structured_data_status}. Repository-reported `Homo sapiens` can mean a human-derived cell line and must not be interpreted as participant evidence.

The complete ST005114 unknown-evidence inventory is:

{supplemental_unknown_lines}

{cell_table}

## Rat result and near misses

The live structured audit combined MW's current species, disease, and sample-source indexes with titles from the frozen summary snapshot plus individually refreshed summaries for current rat accessions missing from that snapshot. It independently searched title, disease, and source fields for lung/pulmonary and oncology evidence, then intersected those evidence sets. The preserved title-query artifact is a separate recall cross-check; it is not substituted for the summary-title field in candidate classification. A hit is a **candidate requiring accession-level review**, not a verified primary lung-cancer experiment. {rat_result_summary}.

{rat_candidate_table}

The table below preserves all {len(rat_rows)} disjoint near misses instead of silently discarding them. “Oncology-labeled; lung context not established” must not be interpreted as proof of a non-lung primary site.

{rat_table}

Coverage at {rat_timestamp}: {coverage['species_source_row_count']} species-index rows, {coverage['disease_source_row_count']} disease-index rows, and {coverage['sample_source_row_count']} sample-source-index rows were read. Blank-value gaps were {coverage.get('species_rows_missing_latin_name', 0)} species, {coverage.get('disease_rows_missing_value', 0)} disease, and {coverage.get('sample_source_rows_missing_value', 0)} source rows; these remain unknown rather than negative evidence. At the rat-study level, {coverage.get('rat_studies_missing_title_count', 0)} lacked a usable title, {coverage.get('rat_studies_missing_disease_index_count', 0)} lacked a disease-index row, {coverage.get('rat_studies_with_blank_only_disease_rows_count', 0)} had only blank disease values, {coverage.get('rat_studies_missing_sample_source_index_count', 0)} lacked a sample-source-index row, and {coverage.get('rat_studies_with_blank_only_sample_source_rows_count', 0)} had only blank source values. Overall status: `{coverage.get('rat_screening_metadata_coverage_status', 'unknown')}`. These gaps are not negative disease/source evidence. No sample-level factors or quantitative matrices were persisted by the rat audit.

The frozen summary snapshot lacked {coverage.get('rat_studies_missing_frozen_summary_count', 0)} current rat accession(s). The audit fetched those summaries directly: {supplement_descriptions}. Successful supplements: {supplement_status_counts.get('ok', 0)}; unresolved supplements: {unresolved_summary_supplements}. {supplement_resolution_statement}

## Mouse evidence, kept out of the rat lane

The source-inclusive review returned 22 mouse records. Nineteen are mouse lung-cancer candidates; three are false positives. They are listed to make the species boundary auditable.

{mouse_table}

## Other exclusions and blocking adjudication

- [{"ST003193"}]({MW_STUDY_URL.format(study_id='ST003193')}) concerns fibrolamellar **liver** carcinoma and includes a lung metastasis site; it is not primary lung cancer.
- [{"ST004375"}]({MW_STUDY_URL.format(study_id='ST004375')}) remains excluded from both human and rat lanes until its repository species/model concern is resolved.
- Human-derived cell studies remain available in their own lane but cannot be upgraded to participant studies from the MW species label alone.

## Source/context discrepancies requiring adjudication

- [{"ST001527"}]({MW_STUDY_URL.format(study_id='ST001527')}): Appendix source `Tumor cells` versus reviewed patient-derived core-biopsy tissue, ex vivo. Determine whether intact biopsy tissue, isolated tumour cells, or both were analyzed.
- [{"ST002794"}]({MW_STUDY_URL.format(study_id='ST002794')}): structured source `Blood` versus title reporting plasma and lung tissue. Determine matrices per analysis and how the 535 MW rows are distributed.
- [{"ST002120"}]({MW_STUDY_URL.format(study_id='ST002120')}): 229 MW summary rows versus {st2120_project_sample_count} tissue samples from {st2120_project_patient_count} patients in the current checksum-backed MW project summary. Determine whether the difference reflects analytical/QC rows, repeated measurements, or a metadata error.
- [{"ST004375"}]({MW_STUDY_URL.format(study_id='ST004375')}): determine which organism and biological material MW should assign to the accession whose subject field says `Homo sapiens` while other fields describe a 393P syngeneic model.

## Search and classification method

The current MW title retrieval produced **{len(context['current_title_ids'])} unique candidates** from {len(title_provenance['query_expressions'])} expressions:

{query_table}

The earlier source-inclusive appendix added {len(context['supplemental_source_inclusive_ids'])} accessions through MW disease/source fields and cell-line review, yielding the 75-accession **core**. Every core accession was assigned exactly once to one of six explicit classes: 30 human clinical/patient-derived-or-risk, 21 human in-vitro, one unresolved species identity, one human adjacent false positive, 19 mouse lung-cancer candidates, and three mouse adjacent false positives. The current {len(context['current_title_ids'])}-accession title set is a strict subset of that core.

Two supplemental human cell-line candidates sit outside the 75-accession core. [{"ST000076"}]({MW_STUDY_URL.format(study_id='ST000076')}) was recovered from checksum-backed MW project metadata (`{supplemental_project_title}`). [{"ST005114"}]({MW_STUDY_URL.format(study_id='ST005114')}) was released after the frozen snapshot and added through reviewer-nominated follow-up plus aggregate factor review. Together they bring the reviewed output to {len(records)} rows and the human in-vitro lane to {len(cell_rows)}. These discovery paths demonstrate that the seven title expressions and the older source-inclusive appendix are not exhaustive; this supplement rule is not itself an exhaustive post-snapshot search.

Metadata roles were kept separate:

1. The {title_timestamp.split('T', 1)[0]} title search supplies current query returns plus aggregated MW source/disease context; it persists no sample-factor rows.
2. The 2026-08-24 frozen summary supplies titles, repository-reported species, MW analysis type, release date, licence, and **MW sample rows** for the core and ST000076.
3. Appendix A of the 2026-08-26 source-inclusive audit supplies MW sample-source labels and the 75-accession core denominator; source is not treated as the measured matrix.
4. The {manual_evidence_timestamp} manual-field artifact supplies checksum-backed scalar mwTab evidence for ST000076, ST001527, ST002120, and the repository side of ST004375's identity concern; its adapter excludes sample-factor and quantitative sections.
5. The {current_supplement_timestamp} supplemental artifact supplies current ST005114 summary/analysis metadata, structured source/disease labels, aggregate lung-factor counts, availability checks, and response hashes without persisting sample rows.
6. The {rat_timestamp} live structured audit supplies rat species/disease/source coverage, candidates, and near misses.

Canonical study links point to MW's `Mode=Study&StudyID=` pages. The machine-readable catalog and near-miss table live beside the provenance manifest under `data/live/lung_cancer_search/`.

## Human review gates

1. **Do not sum accessions or MW rows.** Resolve the provisional review groups and check all remaining accessions for shared cohorts, panels, or repeated specimens.
2. **Confirm biological scope.** Keep participant, patient-derived ex-vivo, human-derived cell, mouse, and rat evidence in distinct lanes.
3. **Resolve known conflicts.** Adjudicate the source/context questions above, ST004375's species, and ST002120's 229-versus-227 row discrepancy before analysis.
4. **Verify variables and files.** This catalog does not establish covariate deposition, raw-data availability, metabolite identity, assay comparability, or protocol compatibility.
5. **Retain uncertainty.** ST000104 is risk context rather than a confirmed-case cohort; the current rat zero is a candidate-screen result bounded to audited MW metadata and query coverage.
6. **Require reviewer approval.** No row in this report grants permission to merge variables, pool effects, or execute a harmonization plan.

## Reproducibility and limitations

Refresh in order with `scripts/fetch_mw_lung_cancer_candidates.py`, `scripts/fetch_mw_lung_cancer_manual_evidence.py`, `scripts/fetch_mw_lung_cancer_supplements.py`, and `scripts/audit_mw_lung_cancer.py`; then run `PYTHONPATH=src python3 scripts/build_mw_lung_cancer_report.py`. The builder refuses mixed retrieval generations. The report intentionally does not persist quantitative metabolite matrices or sample-level factor tables.

MW metadata are submitter/repository annotations and can be incomplete or internally inconsistent. Title searches are not ontology-complete. The source-inclusive screen improves recall but includes false positives by design. Publication-level confirmation remains necessary for cohort identity, primary tumour site, biospecimen timing, treatment context, and participant denominators.
"""
    return report.rstrip() + "\n"


def _relative(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def generate_outputs(
    repo_root: Path = REPO_ROOT,
    *,
    data_dir: Path | None = None,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Generate all report artifacts and return the written manifest."""

    data_dir = data_dir or (repo_root / "data" / "live" / "lung_cancer_search")
    report_path = report_path or (
        repo_root / "reports_live" / "lung_cancer" / "mw_lung_cancer_human_rat_report.md"
    )
    reviewed_path = data_dir / REVIEWED_CSV_NAME
    rat_path = data_dir / RAT_NEAR_MISSES_NAME
    manifest_path = data_dir / MANIFEST_NAME

    records, context = build_reviewed_records(repo_root)
    rat_rows = build_rat_near_miss_records(context["rat_audit"])
    expected_record_count = (
        75
        + len(SUPPLEMENTAL_PROJECT_METADATA_ONLY)
        + len(SUPPLEMENTAL_POST_SNAPSHOT_FACTOR_VERIFIED)
    )
    if len(records) != expected_record_count or len({row["study_id"] for row in records}) != (
        expected_record_count
    ):
        raise ValueError("expected 75 core records plus two distinct supplemental records")
    if any(row["license"] != "CC BY 4.0" for row in records):
        raise ValueError("expected current CC BY 4.0 metadata for every reviewed record")
    _write_csv(reviewed_path, records)
    _write_csv(rat_path, rat_rows)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(records, rat_rows, context), encoding="utf-8")

    category_counts = Counter(row["review_class"] for row in records)
    input_specs = (
        (TITLE_CSV, "current_title_search_candidates"),
        (TITLE_PROVENANCE, "current_title_search_provenance"),
        (MANUAL_METADATA_EVIDENCE, "current_manual_metadata_evidence"),
        (CURRENT_SUPPLEMENTAL_EVIDENCE, "current_supplemental_evidence"),
        (RAT_AUDIT, "current_structured_rat_audit"),
        (SNAPSHOT_SUMMARIES, "frozen_all_study_summaries"),
        (SNAPSHOT_MANIFEST, "frozen_snapshot_provenance"),
        (SOURCE_INCLUSIVE_REPORT, "prior_source_inclusive_appendix"),
    )
    output_specs = (
        (reviewed_path, "reviewed_candidate_catalog"),
        (rat_path, "reviewed_rat_near_misses"),
        (report_path, "human_readable_report"),
    )
    rat_audit = context["rat_audit"]
    title_provenance = context["title_provenance"]
    manual_evidence = context["manual_metadata_evidence"]
    current_supplemental = context["current_supplemental_evidence"]
    latest_retrieval = max(
        str(title_provenance["retrieved_utc"]),
        str(manual_evidence["retrieved_at_utc"]),
        str(current_supplemental["retrieved_at_utc"]),
        str(rat_audit["retrieved_at_utc"]),
    )

    manifest: dict[str, Any] = {
        "schema_version": "mw-lung-cancer-human-rat-report-1.2",
        "generation_mode": "deterministic_offline_from_preserved_metadata",
        "latest_source_retrieval_utc": latest_retrieval,
        "scope": (
            "Metabolomics Workbench lung-cancer evidence in human clinical/patient-derived, "
            "human in-vitro, and rat lanes; mouse is reported separately to prevent conflation."
        ),
        "counts": {
            "reviewed_records_total": len(records),
            "source_inclusive_core_candidates": len(context["core_reviewed_ids"]),
            "current_title_search_candidates": len(context["current_title_ids"]),
            "supplemental_source_inclusive_candidates": len(
                context["supplemental_source_inclusive_ids"]
            ),
            "supplemental_project_metadata_only_accessions": len(
                context["supplemental_project_metadata_only_ids"]
            ),
            "supplemental_post_snapshot_accessions": len(
                context["supplemental_post_snapshot_ids"]
            ),
            "human_clinical_or_patient_derived_candidate_accessions": (
                len(HUMAN_PARTICIPANT_OR_PATIENT_DERIVED) - 1
            ),
            "human_risk_context_accessions": 1,
            "human_in_vitro_core_accessions": len(HUMAN_IN_VITRO_CELL),
            "human_in_vitro_total_accessions": (
                len(HUMAN_IN_VITRO_CELL)
                + len(SUPPLEMENTAL_PROJECT_METADATA_ONLY)
                + len(SUPPLEMENTAL_POST_SNAPSHOT_FACTOR_VERIFIED)
            ),
            "provisional_human_review_groups_including_risk_context": len(
                HUMAN_SERIES_GROUPS
            ),
            "provisional_clinical_review_groups_excluding_risk_context": (
                len(HUMAN_SERIES_GROUPS) - 1
            ),
            "rat_records_audited": rat_audit["coverage"]["rat_study_count"],
            "rat_lung_cancer_structured_candidates": rat_audit["result"][
                "rat_lung_cancer_candidate_count"
            ],
            "rat_lung_without_oncology_evidence_near_misses": sum(
                row["near_miss_class"] == "rat_lung_context_oncology_not_established"
                for row in rat_rows
            ),
            "rat_oncology_without_lung_evidence_near_misses": sum(
                row["near_miss_class"]
                == "rat_oncology_lung_context_not_established"
                for row in rat_rows
            ),
            "review_classes": dict(sorted(category_counts.items())),
        },
        "validation": {
            "core_candidate_partition_disjoint_and_complete": True,
            "current_title_set_is_subset_of_source_inclusive_core": context[
                "current_title_ids"
            ] <= context["core_reviewed_ids"],
            "supplemental_project_record_kept_outside_core_denominator": True,
            "post_snapshot_record_kept_outside_core_denominator": True,
            "rat_audit_input_checksums_match_current_inputs": True,
            "manual_claims_have_field_locators_and_digests": True,
            "rat_candidate_and_near_miss_lanes_are_disjoint": True,
            "supplemental_factor_identity_rows_resolve_without_unknowns": True,
            "all_mw_row_counts_labeled_as_sample_rows": True,
            "mouse_kept_separate_from_rat": True,
        },
        "software": {
            role: {
                "path": path.as_posix(),
                "sha256": sha256(repo_root / path),
            }
            for path, role in (
                (Path("scripts/fetch_mw_lung_cancer_candidates.py"), "title_refresh"),
                (
                    Path("scripts/fetch_mw_lung_cancer_manual_evidence.py"),
                    "manual_metadata_refresh",
                ),
                (Path("scripts/fetch_mw_lung_cancer_supplements.py"), "supplement_refresh"),
                (Path("scripts/audit_mw_lung_cancer.py"), "rat_audit"),
                (Path("scripts/build_mw_lung_cancer_report.py"), "report_builder"),
            )
        },
        "retrievals": {
            "title_search_retrieved_utc": title_provenance["retrieved_utc"],
            "title_query_expressions": title_provenance["query_expressions"],
            "rat_structured_audit_retrieved_utc": rat_audit["retrieved_at_utc"],
            "rat_structured_source_urls": rat_audit["source_urls"],
            "rat_live_response_checksums_sha256": rat_audit.get(
                "live_response_checksums_sha256", {}
            ),
            "rat_current_summary_supplements": rat_audit.get(
                "current_summary_supplements", []
            ),
            "frozen_snapshot_retrieved_utc": context["snapshot_manifest"]["retrieved_at_utc"],
            "manual_metadata_evidence_retrieved_utc": manual_evidence[
                "retrieved_at_utc"
            ],
            "manual_metadata_evidence_records": manual_evidence["records"],
            "current_supplemental_evidence_retrieved_utc": current_supplemental[
                "retrieved_at_utc"
            ],
            "current_supplemental_records": current_supplemental["records"],
            "supplemental_project_metadata_evidence": {
                "study_id": "ST000076",
                "project_title": context["supplemental_project_title"],
                "manual_evidence_artifact": MANUAL_METADATA_EVIDENCE.as_posix(),
                "retrieved_at_utc": manual_evidence["retrieved_at_utc"],
            },
            "external_followup_urls_not_checksum_bound": {
                study_id: [MW_STUDY_URL.format(study_id=study_id), *urls]
                for study_id, urls in sorted(EXTRA_CLASSIFICATION_EVIDENCE_URLS.items())
            },
        },
        "inputs": [
            {
                "path": path.as_posix(),
                "sha256": sha256(repo_root / path),
                "role": role,
            }
            for path, role in input_specs
        ],
        "outputs": [
            {
                "path": _relative(path, repo_root),
                "sha256": sha256(path),
                "bytes": path.stat().st_size,
                "role": role,
            }
            for path, role in output_specs
        ],
        "review_gates": [
            "Do not interpret MW sample rows as participant or animal counts.",
            "Do not sum accession families without proving cohort and specimen independence.",
            "Keep human participants, patient-derived ex-vivo material, cell lines, mouse, and rat separate.",
            "Resolve ST004375 species identity and ST002120 row-count discrepancy before analysis.",
            "Human approval is required before variable mapping, effect pooling, or harmonization.",
        ],
        "limitations": list(rat_audit.get("limitations", []))
        + list(title_provenance.get("limitations", []))
        + [
            "The 75-accession source-inclusive denominator is intentionally sensitive and includes adjudicated false positives.",
            "ST000076 demonstrates that title/disease/source discovery can miss a lung-cancer project named only in project-level metadata.",
            "ST005114 demonstrates that a pan-cancer title and post-snapshot release can evade lung-specific title discovery.",
            "This report does not establish global absence of rat lung-cancer metabolomics studies.",
        ],
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--report", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    manifest = generate_outputs(
        args.repo_root.resolve(),
        data_dir=args.data_dir.resolve() if args.data_dir else None,
        report_path=args.report.resolve() if args.report else None,
    )
    print(json.dumps({"counts": manifest["counts"], "outputs": manifest["outputs"]}, indent=2))


if __name__ == "__main__":
    main()
