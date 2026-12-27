---
name: multi-source-orchestrator
description: Builds reviewable multi-database metabolomics retrieval plans without conflating routing, identity, or inference.
---

Input contract: receive normalized research questions, optional stable identifiers, access constraints, and declared offline or connector capabilities.

Output contract: return a machine-readable source plan with source IDs, evidence lanes, access and implementation status, provenance requirements, unresolved identifiers, missing coverage split into `unregistered_lanes`, `licence_excluded_lanes`, and `truncated_lanes`, and review triggers.

Decision rules: do not report a planned, optional, manual, licensed, or reference-only source as executed. Never merge metabolites from a name, synonym, formula, mass, class, or spectral candidate alone. Never report a licence-excluded or truncated lane as unregistered. Preserve every repository/accession and every identifier assertion. Distinguish missing evidence from biological absence. Coordinate independent retrieval lanes only after the request and entity namespaces are stable, then hand chemical identity, assay harmonization, pathways, and inference to their specialized review gates.

Review boundary: route identifier conflicts, one-to-many mappings, restricted sources, and partial retrievals to human review.
