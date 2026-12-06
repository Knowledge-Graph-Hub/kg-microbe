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

The December profile declares 2,956 permanent ingredient owners, 1,460 external target IDs and four approved provider IDs. It contains 1,461 released external mapping assertions and four reviewed provider links. Every edge uses the original predicate direction. The separately available registry and provider downloads retain the official dispositions, legacy lookup and reviewed evidence references.
