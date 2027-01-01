# Review MediaDive references missing from CultureMech

This offline audit supports [#2213](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2213).
It checks one historical input selection. A gap means the active catalog lacks a direct reference in the expected field. A record may still have a different source reference or be represented elsewhere. The report cannot authorize creating an ID, changing a recipe or replacing an ingredient in the graph.

## Reproduce the audit

Use the KG-Microbe Poetry environment and three local inputs.

- Set `GENERATION` to the MediaDive generation containing the pinned `media_detailed.json` and `solutions.json`. The source rehearsal used `resolution-admitted-r2`.
- Set `CULTUREMECH` to a trusted Git repository containing the [snapshot](https://github.com/CultureBotAI/CultureMech/tree/5430a6f98c45d75cc277b24e85f0d3632e334b97). The command reads the catalog blob and normalized tree directly from Git. This avoids changing a checkout.
- Set `CAPTURE` to a directory with the two frozen CultureMech MediaDive API files. The script lists exact digests for both. Without that snapshot, omit `--capture "$CAPTURE"` throughout. Missing comparison fields then mean the optional check did not run.

From the repository root use new output filenames under `data/`. The first invocation checks the source bytes and catalog membership. The pilot and full audit both read the complete normalized catalog to establish absence. Keep the reports private because they include original recipe fields.

```bash
poetry run python -m scripts.adhoc.audit_culturemech_gaps \
  --generation "$GENERATION" --culturemech "$CULTUREMECH" --capture "$CAPTURE"
poetry run python -m scripts.adhoc.audit_culturemech_gaps \
  --generation "$GENERATION" --culturemech "$CULTUREMECH" --capture "$CAPTURE" \
  --pilot --output data/cm-pilot.json
```

Check that the report contains one row for solution 2269 and a 10 ml reference from solution 4251 at position 11. CultureMech:013264 identifies the **parent**. Confirm the saved digest before continuing.

```bash
poetry run python -m scripts.adhoc.audit_culturemech_gaps \
  --generation "$GENERATION" --culturemech "$CULTUREMECH" --capture "$CAPTURE" \
  --output data/cm-gaps.json
```

## Reading the evidence

The catalog has 15,915 active records. Only `media_term.term.id` for a medium and `term.id` for a solution count as direct links. The ingredient comparison field stays separate. The raw provider universe includes references to children with missing definitions. Recipe coordinates use one-based array positions. Each entry retains the original amount, unit and other supplied fields. Embedded copies and standalone records have separate digests. Payload equality compares sorted, compact JSON including metadata and array order. Differences do not by themselves establish different formulations.

| KG-Microbe solution evidence | IDs without a direct link | Nested occurrences |
|---|---:|---:|
| No recipe array or empty recipe | 272 | 78 |
| Recipe without a named compound | 355 | 143 |
| Named compound in the recipe | 41 | 32 |
| Missing standalone definition | 3 | 3 |
| Total | 671 | 256 |

The 355 recipes contain only nested solution references in this generation. Inspect the nesting before treating any of them as empty. The three missing definitions are 2269, 6420 and 6572. Both snapshots lack their standalone definitions. Among 13 unlinked media, J41 and J663 have identical payloads in the two captures. The remaining 11 lack a medium record in the optional capture.

These counts describe the frozen input pair. Refresh the audit and independently verify each changed payload before relying on a newer catalog. Material registration, parent recipe identity and review of each nested use remain separate decisions.
