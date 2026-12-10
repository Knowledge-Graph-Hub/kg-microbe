# BacDive item-level publication evidence

The metabolite-utilization emitter resolves each item's `@ref` against that record's `Reference` entries. The reference and utilization blocks both accept dictionary or list shapes; reference keys may be numeric strings or integers. Explicit multiple-reference lists are supported. Unresolved pointers do not borrow another item's citation.

`primary_knowledge_source` remains the scalar `infores:bacdive`. The `publications` field contains the existing BacDive record-page URL and the referenced publication DOI. Plain DOI, `doi:` CURIE, and DOI resolver-URL spellings normalize to one lower-case DOI token. Repeated equivalent evidence is deduplicated; different papers supporting the same predicate/object remain separate observations through source finalization and KGX serialization.

Catalogue URLs, malformed DOI fields, and BacDive's own record DOI are not treated as scientific publication citations. Conflicting publication DOIs for the same reference key are left unresolved rather than selected by input order. This performs identifier validation, not live DOI registration verification.

The original metabolite-utilization implementation replaced the approach proposed in PR #776. Issue #770 tracks broader statement-level citation coverage.

The metabolite-utilization tests use synthetic offline fixtures. They exercise the production utilization emitter and record writer, source finalization, and a public KGX archive roundtrip.

## API panels

Each dictionary in a repeated API panel supplies its own well readings and reference pointers. A single dictionary follows the same path. The producer resolves each physical panel's references within its BacDive record and attaches the resulting DOI identifiers to the edges derived from that panel. The record URL remains present. Record bibliography and references on sibling panels are separate sources. A linked identifier records source attribution; its resource type and support for the asserted activity require independent review.

Opposite signs produce their respective signed edges. Matching readings with different publication sets remain separate source rows. Identical complete edge rows collapse during normal deduplication. The producer's existing `bacdive_physiology_metabolism.tsv` scratch table preserves the ordered panel list, including repeated identical readings and their raw parent reference IDs even when those IDs have no DOI.

The API regression runs the native BacDive transform with synthetic records and a test kit. It checks signed edges, single and repeated panels, parent-specific DOI attribution, malformed readings and the preserved scratch rows. The separate private replay uses authenticated source records, complete kit mappings and a local GO authority to compare the parent and candidate producers. Its evidence covers the selected cases.
