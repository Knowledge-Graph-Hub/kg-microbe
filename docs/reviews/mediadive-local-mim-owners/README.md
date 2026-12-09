# MediaDive ingredients with KG-Microbe-local endpoints

All 41 MediaDive ingredient IDs whose ordinary successor endpoint is KG-Microbe-local have a candidate permanent MIM owner for that local target. The 41 IDs account for 92 original ingredient occurrences and 38 distinct local endpoints. None of the 41 has an accepted provider-to-owner binding in the checked source package. [Production material identity issue](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/1985)

The audit compared every original occurrence against the finalized MediaDive graph at `5d731c0c55fb0061a9a3c3fe7d4a0648f2e15c66`. Keys, complete original records and emitted endpoints agree for all 92 occurrences. It then checked the [MIM successor candidate](https://github.com/CultureBotAI/MediaIngredientMech/pull/1704) at `783620bbf7b891aca8e849891b40f255c98f6e98`. Each local target is the primary identifier of one registered owner and has a supported exact mapping to that owner. Each historical migration entry has the same current owner path and a retained literal legacy identifier. The compressed KG-Microbe registry preserves all 38 local mapping decisions as evidence. It emits zero active edges to these local targets.

| Evidence on the 41 original provider IDs | Source IDs |
| --- | ---: |
| Unique registered owner with a supported exact mapping to the KG-Microbe-local target | 41 |
| Withheld mapping to that local target | 0 |
| Original catalogue name matches a current preferred name after case, Unicode and whitespace normalization | 38 |
| Original catalogue has a ChEBI, CAS or PubChem field | 16 |
| Catalogue identifier also has a current supported exact assertion to the nominated owner | 0 |
| Catalogue identifier has a supported exact assertion to another owner | 2 |
| Reviewed source binding in the eight-decision provider package | 0 |
| Open source disposition in the prior all-source review | 41 |

**Review priorities**

1. Resolve the two hydrated-salt conflicts against the original material form before proposing a source binding. A catalogue field points to a different MIM owner in each case.
2. Review the original material as a whole for 28 stock-solution IDs and five undefined-mixture IDs. A label shared across preparations or a component identifier cannot establish identity for the preparation. Check each provider independently when multiple IDs emit the same local endpoint.
3. For the remaining six single-ingredient IDs, compare the original source material and form with its registered owner. Record the result through the native provider review and independently verify the selected occurrences in the ordinary graph and final KG-Microbe archive. [Source review issue](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/1997)

The separate reviewed source change for MediaDive 1855 is outside this 41-ID population. The frozen ordinary graph emitted a provider-only endpoint for that source.

## Reproduction

Use the original build and release inputs pinned by SHA-256 in [the audit](../../../scripts/adhoc/audit_mediadive_local_mim_owners.py). Run it once with `--canary`, verify the private outputs, then repeat with a fresh output directory and no canary selector. The single provider canary binds seven original records to their finalized occurrences and reads one evidence-only decision from the registry archive. Both runs retain the individual source evidence locally. This audit adds zero binding decisions. [Original successor build](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/1980)
