# Which historical audits can be combined?

**Keep the catalogs separate.** The MediaDive edges and two KG-Microbe
captures agree. The historical ingredient table was built against a
different CultureMech catalog from the one used to audit gaps. A shared
name or provider key cannot transfer an assignment across these generations.

## Evidence from the January 2 comparison

| Evidence | Result |
|---|---|
| [Legacy keys](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2211) | 969 keys in the full report |
| [Source gaps](culturemech-source-gaps-2213.md) | 15,915 active December records |
| Native MediaDive source | KG-Microbe producer `c8f78174d0b8e17e00ee8167fe6c970f5cf735f2`, acceptance `09960e70dbe9f59aeb6e88b9bfbb090e6e3b7cf6` |
| Historical [MIM export](https://github.com/CultureBotAI/MediaIngredientMech/commit/48ce6c99e175a3e4dcea0b7040d66631169f7ed0) | 15,877 active September records, 3,994 ingredient names |

The native acceptance record binds the finalized edge and node members,
producer, source fingerprint and original inputs. For each KG-Microbe
capture the native input, recipe input and consumed input must agree with
the gap receipt and the file bytes. The CultureMech API captures have
their own digests. This comparison covers a finalized source only.

The historical MIM publication records producer `ab31b0175e` and
CultureMech `ca1406d9fa`. An independent replay kept the following inputs
fixed and ran the original producer with `--format tsv`.

| Replay input | Git object |
|---|---|
| culturebotai-claw revision | `ab31b0175ee8c56f045ae2371608659f1a215a56` |
| Producer `scripts/build_unified_ingredient_mapping.py` | `79d400df3bd6a16f0aec429aed60e1d90d9736da` |
| Producer `plugins/ingredient_name_normalizer.py` | `97fc72d50f54bea16be71d52c336d3ba6a603a70` |
| MIM `data/ingredients` tree | `538c5fe7d4059db6df5108b04fbc1b3576ec0ff1` |
| September CultureMech | `ca1406d9fa8752c66dfad50dc5f70459d3e235b7` |

The replay, published TSV and vendored TSV were byte-identical, with
SHA-256 `832dcda804efb66c0a4224b3c359091760e1c0df3f00a0582c33f0b3f538372f`.
The gap report used December CultureMech
`5430a6f98c45d75cc277b24e85f0d3632e334b97` for comparison.
The diagnostic checks the published TSV, both catalog revisions and the
path, object ID and type of the producer files and historical trees.
It does not execute the producer or verify every historical tree member.
The table's old `mim_id` field
predates permanent registry IDs.

## Verify the comparison

Use the retained complete receipts and snapshots. Some native receipts
contain local paths and are kept outside Git. The verifier pins exact
receipt bytes and reads inputs only from the supplied locations. Run from
the repository root with both CultureMech revisions, the MIM export and
the historical culturebotai-claw revision available in local Git object
databases.

```sh
poetry run python -m scripts.adhoc.verify_mim_audit_lineage \
  --legacy "$LEGACY_REPORT_DIRECTORY" --gaps "$GAP_REPORT_JSON" \
  --receipt "$GAP_RECEIPT_JSON" --source "$NATIVE_ACCEPTANCE_JSON" \
  --transformed "$FINALIZED_MEDIADIVE_DIRECTORY" \
  --generation "$KGM_MEDIADIVE_DIRECTORY" --capture "$CM_API_DIRECTORY" \
  --table mappings/culturebotai_reviewed_ingredients.tsv \
  --producer "$CLAW_REPOSITORY" --mim "$MIM_REPOSITORY" \
  --culturemech "$CM_REPOSITORY"
```

Exit 1 with `blocked_catalog_mismatch` is the expected historical result.
Exit 2 indicates missing or inconsistent evidence. Neither permits a join.
For [#2230](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2230),
obtain a same-revision pair and verify its producer inputs before assessing
a combined inventory. Keep historical receipts intact. Recheck assignments
and scientific holds separately.
