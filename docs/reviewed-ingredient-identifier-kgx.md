# Importable December ingredient identifiers

`kg_microbe.reviewed_ingredient_kgx` builds an isolated graph from two independently reviewed December downloads, the registry identifier archive and the four-provider identifier profile. It checks the original MIM registry selection for mapping provenance. The resulting ZIP exposes `nodes.tsv`, `edges.tsv`, `prefix-map.json` and `manifest.json`.

```sh
python -m kg_microbe.reviewed_ingredient_kgx \
  --registry-selection /path/to/raw/mim_registry/selection.json \
  --registry-archive /path/to/december-mim-registry-identifiers.zip \
  --provider-directory /path/to/reviewed-ingredient-identifiers \
  --archive /path/to/december-ingredient-kgx.zip
```

Add `--verify` to compare an existing archive against the same admitted sources. Configure KGM's ordinary local Biolink model and predicate map for the KGX readback. A new archive is published only after the native parser has checked every ID and predicate and the registered ingredient prefix has round-tripped.

New archives use profile `kg-microbe-reviewed-identifier-kgx/v3`. The prefix map preserves the nine external identifier namespaces and SKOS from the signed December SSSOM, the MediaDive namespace from its source binding and the permanent ingredient namespace. The reader checks every endpoint, predicate, relation, category and source attribution against its declared IRI, including lowercase `cas:` and `mesh:`. The Biolink namespace follows the pinned KGM model and the InfoRes namespace follows the registry schema. [InfoRes schema](https://github.com/biolink/information-resource-registry/blob/e19d7913c05c7ea5bf62a6519c33cc8c2549363b/src/information_resource_registry/schema/information_resource_registry.yaml)

When importing with KGX, install the complete map on the reader with `reader.prefix_manager.set_prefix_map(context)`. The additive TSV prefix setter retains uppercase MeSH synonyms from the ambient model and can change the original case on IRI contraction. The same `--verify` command recognizes the original v1 and v2 archives. Use `--legacy-prefixes` during creation to reproduce those original formats and bytes. The default v3 archive includes the registry and provider evidence members for every selection.

The December profile declares 2,956 permanent ingredient owners, 1,460 external target IDs and four approved provider IDs. It contains 1,461 released external mapping assertions and four reviewed provider links. Every edge uses the original predicate direction. The separately available registry and provider downloads retain the official dispositions, legacy lookup and reviewed evidence references.

To include a separately qualified MediaDive review, repeat `--provider-directory` once for each enrolled, independently pinned identifier directory. Each must use the same December registry release and reproduce every registered owner and record status. Each reviewed provider ID and each original MediaDive observation can occur in only one selected profile. The assembler refuses an unknown manifest, an overlapping review or a different registry.

An extended archive includes the four authenticated registry tables and their manifest under `registry/` and each intact identifier profile under `providers/<manifest SHA-256>/`. Its manifest lists the selected source pins and the number of reviewed decisions, withheld decisions and original observations. A provider with a WITHHOLD decision receives a node declaration and keeps its evidence in its original profile. Only supported decisions contribute edges.

The enrolled single-provider profile covers `mediadive.ingredient:2439` at original source position 5368. Its reviewed owner is `MIM.ingredient:0002858`, a registered `UNMAPPED` ingredient with zero active external mappings. Selecting this profile alongside the original four adds one provider node and one exact-match edge.

For a subsequent independently admitted MediaDive profile, add its manifest SHA-256 to `additional_manifests_sha256` in `kg_microbe/profiles/december_2026_reviewed_mediadive_identifiers.json` through review. The loader checks the catalog against the executing Git revision, the registry archive and the official SSSOM release. When reproducing a legacy archive, the original manifest selects the initial four-provider format.
