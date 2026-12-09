# Original MediaDive and ChEBI graph inputs

The M5 strict merge at `4a632db9ca812303a6d30cb0442d3405603092ba` stopped on `CHEBI:60004` after writing a temporary MediaDive graph with 32,071 nodes and 114,163 edges. Its final archive was absent. The terminal log hashes to `7335280e699de210002f6d33924744653828bcd0bb945f0efd00e1f4a0abb02b`.

`physical-graph-pair.json` records the result of reading the four original graph tables. MediaDive contains 5,442 `biolink:subclass_of` assertions involving `CHEBI:60004` and supplies no node for it. ChEBI supplies its name, `mixture`, and category, `biolink:ChemicalEntity`. Together the two inputs declare every referenced endpoint. The check ends at those input tables. A successful native merge must produce and verify its own archive.

The original M5 finalization records identify 23 raw files across the MediaDive and BacDive producers. The original BacDive raw directory also contains the assay metadata used by its ordinary writer. `original-provider-inputs.json` authenticates the local copies of all 24 files. The 24 count excludes resources the operator resolves outside the supplied raw directory, such as the selected NCBITaxon and ChEBI node files. The original M5 operator loaded those two files. Its SHA-256 values were `f76fdbed252beeba9f48fe9780efa39afb40df3e19b036317a73fe94e6d5da56` and `02024ca0a29cafaac16b43a06a786edd0368a8a646b75ab1002b6239c1219f60`, respectively. The corresponding M1 ontology outputs match both values.

Run `scripts/adhoc/check_two_source_declarations_2053.py` with both original node and edge files for each source. Run `scripts/adhoc/stage_source_rehearsal_inputs_2053.py` with the two finalization records, one or more physical raw roots and a fresh output path to reproduce the raw-input inventory. Both helpers require the original artifact digests.

## ChEBI-only archive

M1 ran the ordinary strict merger for `chebi` on the completed native ontology source. `strict-chebi-archive.json` records all three physical member identities, the source and schema fingerprints and the archive digest. The archived node table is byte-identical to the source. The edge table has a different order and contains precisely the same 417,073 edge rows, including multiplicities. The archived `CHEBI:60004` row declares `mixture` as `biolink:ChemicalEntity`. Native reference resolution passed on all 218,284 nodes with zero unnamed native nodes reported.

The selected source for this archive was ChEBI alone. The two-source strict merge and full-build archive still require their own completed receipts. Reopen the physical evidence with `scripts/adhoc/check_chebi_only_archive_2053.py` using the ontology transform directory and the native merge directory.

[Closure finding](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2053) · [Assay input provenance](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2058)
