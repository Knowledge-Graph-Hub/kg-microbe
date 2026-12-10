# BacDive item-level publication evidence

The metabolite-utilization emitter resolves each item's `@ref` against that record's `Reference` entries. The reference and utilization blocks both accept dictionary or list shapes; reference keys may be numeric strings or integers. Explicit multiple-reference lists are supported. Unresolved pointers do not borrow another item's citation.

`primary_knowledge_source` remains the scalar `infores:bacdive`. The `publications` field contains the existing BacDive record-page URL and the referenced publication DOI. Plain DOI, `doi:` CURIE, and DOI resolver-URL spellings normalize to one lower-case DOI token. Repeated equivalent evidence is deduplicated; different papers supporting the same predicate/object remain separate observations through source finalization and KGX serialization.

Catalogue URLs, malformed DOI fields, and BacDive's own record DOI are not treated as scientific publication citations. Conflicting publication DOIs for the same reference key are left unresolved rather than selected by input order. This performs identifier validation, not live DOI registration verification.

The utilization route replaces the unsafe provenance approach proposed in PR #776. Issue #770 tracks broader statement-level citation coverage.

Offline utilization fixtures exercise the production emitter and record writer, source finalization, and a KGX archive roundtrip.

## Gram-stain observations

For the routed `Morphology.cell morphology.gram stain` field, the finalized edge carries the normalized numeric `@ref` keys from the source items that produced that same assertion. The `bacdive_gram_reference_ids` column stores them as a JSON array of strings. Look up each key in the subject record’s `Reference` entries. A key can identify a collection catalogue, point to conflicting definitions, or lack a matching entry. The column is empty when the source supplied no usable key.

The edge’s `publications` retains the strain page and adds each distinct DOI for which every reference entry bearing that normalized key supplies the same publication DOI. A key shared by a catalogue-only entry and an article therefore remains source evidence without assigning that article. Opposing observations retain separate edges and source keys. The independently generated conflict report from #795 continues to describe disagreements. A synthetic normal-transform fixture covers repeated observations, catalogue references, conflicting or missing keys and the separate record bibliography.
