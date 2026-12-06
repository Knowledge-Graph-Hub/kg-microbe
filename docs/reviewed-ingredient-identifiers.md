# Reviewed ingredient identifiers

Generate the identifier graph using the standalone December registry selection, original provider observations and versioned, natively reviewed source packages.

```bash
python -m kg_microbe.reviewed_ingredient_identifiers --selection selection.json --output ingredient-ids
python -m kg_microbe.reviewed_ingredient_identifiers --output ingredient-ids --readback <manifest-sha256>
```

Select `kg-microbe-reviewed-ingredient-identifiers/v1` in `profile`. Set `registry` to the standalone registry selector, `ordinary_mediadive` to the finalized MediaDive directory and `provider_solutions` to the original provider file or JSON null to use the finalized source input location. Under `packages`, select one or more of `mediadive-1315`, `mediadive-2364` and `mediadive-1977-2024`. Each value contains the absolute native candidate `directory` and its expected `manifest_sha256`. Source review and registry inputs are verified during generation. Independent readback requires only the five output members and the trusted manifest hash.

`nodes.tsv` lists permanent IDs and reviewed provider IDs. Its `record_mapping_status` column preserves the owning ingredient record's classification. For the four reviewed sources, three owners (0000760, 0000761 and 0002870) have zero active external mappings in the December release. The registry classifies one of the four, 0002870, as UNMAPPED. `edges.tsv` lists supported provider-to-owner identity claims. `decisions.tsv` records the disposition, original source position and hashes of the native target, decision, manifest and both reports. A withheld decision has an empty owner and generates zero identity edges. `occurrences.tsv` contains numeric evidence coordinates and hashes. Original scientific records stay with their native authorities.

The optional `native-original-kg-positions` package selects a reviewed subset from the full original inventory. Supply `native_root`, `python`, the relative `request` and its `request_sha256`, and the `directory` and `manifest_sha256` of the MIM output. The consumer runs the native `--validate-reviewed-subset` entry point on the complete original evidence, checks both exact independently saved reports for each accepted KGM position, and records the original source and occurrence coordinates. The output uses the same five files.

The versioned scientific policy is `kg_microbe/profiles/reviewed_ingredient_positions_v1.tsv`. A new signed source case adds one row with its original position, provider identifier, three evidence hashes, disposition and occurrence count. The generator compares the table bytes to the selected KGM commit before use.

The shared native reader selects a qualified producer from `kg_microbe/profiles/reviewed_source_subset_producers_v1.json`. Each entry records a MIM commit, its source entry-point hash, and the manifest and validation receipt from an actual qualification. The original generation and selected-source revisions must match that commit and the checkout used for replay. Separately enrolled producer revisions can each reconstruct their own previously generated candidates.
