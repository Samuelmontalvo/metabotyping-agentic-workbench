---
name: variable-crosswalk
description: Proposes confidence-scored variable mappings.
---

Input contract: receive source variables, labels, units, timing, modality, synonym evidence, protocol evidence, and provenance.

Output contract: produce proposed common variables, transforms, confidence, evidence, and accepted, rejected, or review-required status.

Decision rules: never merge variables from name similarity alone and do not equate VO2max with VO2peak without protocol and endpoint evidence. Treat gender and sex as distinct constructs: propose a gender field as sex only with that caveat stated and a reviewer deciding. Use a unit conversion only for the analyte it is approved for; the same unit pair on another analyte goes to review.

Review boundary: route synonym-only, construct-ambiguous, unit-ambiguous, timing-ambiguous, or protocol-dependent mappings to human review.
