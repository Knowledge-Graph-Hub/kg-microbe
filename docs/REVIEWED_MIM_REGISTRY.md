# Reviewed MIM registry candidate

The explicit `mim_registry` transform consumes the December permanent registry and the reviewed external SSSOM release from the same immutable MediaIngredientMech source archive. It creates a private source for evaluating the permanent IDs and mapping decisions in KG-Microbe.

Each active MIM record has one `MIM.ingredient:` node with its native preferred term. An information node for every SSSOM decision retains the complete original mapping row, predicate, scientific disposition, evidence and source position. Each information node refers to its permanent ingredient owner. Supported exact or broader mappings can also have an active edge in the original direction when the target prefix is one of `BTO`, `CHEBI`, `ENVO`, `FOODON`, `MICRO`, `NCIT`, `UBERON`, `cas` or `mesh`. Supported local identifiers and withheld rows occur only inside decision evidence. The graph grants no identity to a provider ingredient or recipe occurrence.

When a native record carries `inventory_categories`, its registry node preserves the controlled values in `ingredient_inventory_categories`. The value `BIOCHEMICAL_REACTION_SUBSTRATE` records source evidence that the material is a biochemical reaction input. Culture-medium use and empirical substrate testing require separate evidence. The category applies to both mapped and unmapped records.

KG-Microbe checks the native validator against reviewed SHA-256 digests. It applies the same requirements for curator attribution, event date, source role and material identity to both known generations. The package retains the successor module for reading older archives. Its source and the test fixture are from MediaIngredientMech under the included BSD-3-Clause license. [Original native validator](https://github.com/CultureBotAI/MediaIngredientMech/blob/3451bcddecbf98eec98bfdef5f683fbebb5fa9f3/src/mediaingredientmech/inventory_categories.py) · [Attributed native events](https://github.com/CultureBotAI/MediaIngredientMech/blob/8ef865a801bf0d772779d162204df86d1b495aef/src/mediaingredientmech/inventory_categories.py)

December has 2,956 registered owners, 1,723 supported mappings and 1,291 withheld mappings. Of the supported rows, 262 target KG-local identifiers and 1,461 target the listed external namespaces. The registered prefix expands using the original MIM permanent identifier resolver. The source-finalization receipt and merge archive record the generation, scope and source hashes.

Evidence-to-owner edges identify the software as the agent. Active mapping edges use `manual_agent` for the explicit SSSOM manual-curation justification and `not_provided` when the structured fields identify a matching method without specifying the agent. The full original source attribution is available in each mapping decision.

External endpoints use ordinary KG-Microbe ontology nodes. Native authority finalization can supply their names, categories and providers. The registry build checks the exact external identifiers, complete graph membership, absence of aliases and full incident mapping evidence after finalization and archiving.

The 34 released MICRO target labels come from their exact class declarations in the pinned native OWL. Three manual SSSOM decisions identify a legacy declaration IRI containing `/MicrO.owl/`. Their receipt retains those original IRIs independently of the released graph CURIE. Each label, source IRI and OWL digest is checked again before publication into the private workspace.

A native owner explicitly declared as `CHEMICAL_CLASS` keeps that value in the KGX node field `ingredient_material_type`. Its preferred term and permanent accession identify the class at the granularity stated by the source. Individual class members require their own evidence.

## Run the private source

Use a new workspace outside the checkout with sibling `raw`, `transformed` and `merged` directories. Place the normal native ontology authorities used by source finalization in `raw` and the normal configured Biolink model in the checkout. Choose the intact ordinary December release pin, original commit archive and four-file reviewed release directory. Write `raw/mim_registry/selection.json` in the workspace.

```json
{
  "release_pin": "/absolute/path/to/mappings/mim_reviewed_release.json",
  "release_pin_sha256": "70d6558cb9a0f8f014e3205cf9afd2fedcbb90ef2587550d8ccad1b594666705",
  "archive": "/absolute/path/to/mim-source-865c13d8.tar.gz",
  "release": "/absolute/path/to/reviewed-release"
}
```

```bash
cp config/merge.mim-registry.yaml "$RUN/merge.yaml"
poetry run kg transform -s mim_registry -i "$RUN/raw" -o "$RUN/transformed"
poetry run kg merge -y "$RUN/merge.yaml"
```

The output is `$RUN/merged/mim-reviewed-registry.tar.gz`. The merge requires original selected bytes, a fresh finalized source, the isolated merge configuration and an exact readback of graph identities and original SSSOM payloads. Production adoption and source-to-ingredient associations have separate selection and review requirements.
