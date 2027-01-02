# Review MediaDive references missing from CultureMech

This offline audit supports [#2213](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2213).
It checks one historical input selection. A gap means the active catalog lacks a direct reference in the expected field. A record may still have a different source reference or be represented elsewhere. The report cannot authorize creating an ID, changing a recipe or replacing an ingredient in the graph.

## Reproduce the audit

Use the KG-Microbe Poetry environment and three local inputs.

- Set `GENERATION` to the local directory containing the pinned `media_detailed.json` and `solutions.json` files. The source rehearsal used a directory named `resolution-admitted-r2`.
- Set `CULTUREMECH` to a trusted Git repository containing the [snapshot](https://github.com/CultureBotAI/CultureMech/tree/5430a6f98c45d75cc277b24e85f0d3632e334b97). The audit resolves the catalog file and normalized directory at that commit, checks both Git object IDs and records the revision and paths. It reads Git objects without changing the checkout.
- Set `CAPTURE` to a directory with the two frozen CultureMech MediaDive API files. The script lists exact digests for both. Without that snapshot, omit `--capture "$CAPTURE"` throughout. Missing comparison fields then mean the optional check did not run.

From the repository root use a new output directory inside the ignored report directory. Keep the reports private because they include original recipe fields. The writer creates each file with owner-only access and refuses to overwrite an existing report. The first invocation checks the source bytes and catalog membership. Both the pilot and the full audit read the complete normalized catalog to establish absence.

```bash
mkdir -p data/validation/culturemech-source-gaps
REPORTS=$(mktemp -d data/validation/culturemech-source-gaps/run.XXXXXXXX)
poetry run python -m scripts.adhoc.audit_culturemech_gaps \
  --generation "$GENERATION" --culturemech "$CULTUREMECH" --capture "$CAPTURE"
poetry run python -m scripts.adhoc.audit_culturemech_gaps \
  --generation "$GENERATION" --culturemech "$CULTUREMECH" --capture "$CAPTURE" \
  --pilot --output "$REPORTS/cm-pilot.json"
shasum -a 256 "$REPORTS/cm-pilot.json"
```

Compare the digest printed by `shasum` against the pilot receipt's `sha256` value. Check that the report contains one row for solution 2269 and a 10 ml reference from solution 4251 at position 11. CultureMech:013264 identifies the **parent**. Continue only when the file and checks agree.

```bash
poetry run python -m scripts.adhoc.audit_culturemech_gaps \
  --generation "$GENERATION" --culturemech "$CULTUREMECH" --capture "$CAPTURE" \
  --output "$REPORTS/cm-gaps.json"
shasum -a 256 "$REPORTS/cm-gaps.json"
```

## Reading the evidence

The catalog has 15,915 active records. Only `media_term.term.id` for a medium and `term.id` for a solution count as direct links. The audit includes `kg_microbe_match` in the projection digest only. It never assigns a source link from that field.

The receipt and saved report include counts of gaps and a breakdown by recipe shape. The `nested_positions` counts refer to incoming uses of each child, grouped by the child's own recipe shape. The 256 positions refer to 182 distinct children. They use one-based array positions in standalone solution recipes. Each position retains the original amount, unit and other supplied fields.

Within each input snapshot, the audit compares each embedded recipe to the full ordered recipe of the same standalone parent. It stops if they differ or if an embedded recipe contains a child without a standalone parent. This lets the audit count each standalone position once. An embedded leaf with no standalone definition remains separate evidence. The audit rejects mixed compound and solution references anywhere in either snapshot.

Embedded copies and standalone records have separate digests. With the optional capture, `parent_cm_sha256` and `parent_same_payload` compare the standalone parent even when it has a direct catalog link. Null values mean the earlier standalone parent was absent. Omitted fields mean the comparison was skipped. Equality compares sorted, compact JSON including metadata and array order. Differences alone cannot establish different formulations.

Each embedded use retains the full original solution entry in `item`, including usage quantities and any leaf recipe. Its coordinate ends in `#solutions/<position>` with a one-based position inside that medium. For the solution gaps, the KG-Microbe source has 748 such positions and the optional capture has 698. These are separate observations in each snapshot. Among the 256 nested recipe positions, comparison of the standalone parent gives 217 identical payloads, six different payloads and 33 missing earlier parents. A repeated parent counts at every position.

The receipt reports `cross_audit_lineage_verified` as false. A matching identifier in the legacy audit cannot establish a shared generation. Before combining evidence, verify the transform manifest connecting its KGX edges to these raw hashes and the review manifest connecting the historical table to this catalog revision. See [#2230](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2230).

| KG-Microbe solution evidence | IDs without a direct link | Nested occurrences |
|---|---:|---:|
| No recipe array or empty recipe | 272 | 78 |
| Every component references a nested solution | 355 | 143 |
| Named compound in the recipe | 41 | 32 |
| Missing standalone definition | 3 | 3 |
| Total | 671 | 256 |

The audit reports `nested_only` only when each component carries a solution ID without a compound label or ID. Untyped items or unnamed compound IDs cannot establish a nested recipe. The three missing definitions are 2269, 6420 and 6572. Both snapshots lack their standalone definitions. Among 13 unlinked media, J41 and J663 have identical payloads in the two captures. The remaining 11 lack a medium record in the optional capture.

These counts describe the frozen input pair. Refresh the audit and independently verify each changed payload before relying on a newer catalog. Material registration, parent recipe identity and review of each nested use remain separate decisions.
