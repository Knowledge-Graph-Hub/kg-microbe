# Cell-shape source disposition for Acetobacter musti Bo7

The September BacDive record 132413 names Bo7, DSM 23824 and CECT 7722. At raw array index 55,485, the cell morphology field says coccus-shaped. Its own local reference 43764 resolves to Ferrer et al., DOI 10.1099/ijsem.0.000818, PMID 26637821. This observation produced the METPO:1000668 object in BacDive edge 712,342 and in September merged edge 3,401,987. The field describes individual cells. Colony appearance is a separate observation. [BacDive 132413](https://bacdive.dsmz.de/strain/132413) · [Producer issue](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2141)

The abstract on printed page 957 describes rods. The formal taxonomic description on printed page 960 identifies the same type strain and describes coccobacilli. The versioned shape sheet has a distinct child of METPO:1000666 named *coccobacillus shaped*, METPO:1000688. Its synonyms include *coccobacillus* and its frozen ontology entry has an empty definition. This is the literature-supported candidate. The authenticated five-page publisher PDF has SHA-256 020cffa14b36b00c103b96f4a988a8cdd023d334d1af2f52a60671ef48c0daf6. [Field-cited primary article](https://doi.org/10.1099/ijsem.0.000818)

The BacDive producer emits observations attributed to infores:bacdive. Within its shape route the candidate withholds only the contradicted, singly referenced coccus-shaped observation. The original downloaded record retains its literal value. The paper-derived coccobacillus candidate has separate authority. Other reference owners, raw values, strains and properties preserve their ordinary routing. The output from the source-specific replay is a candidate transform result. A subsequently assembled graph requires independent verification.

The offline checker reads exact byte intervals of the September download, authenticates the record and METPO input bytes used, and calls the source's cell-shape mapper and strain provenance writer. It reopens the private output and records the actual loaded producer module digest. Set RAW to the KG-Microbe raw directory and OUT to a new private directory. Run the one-source path first, then add BacDive 140557 as an independent coccus control. Running the same script with the original module on PYTHONPATH under master eea874265 reproduces the old output. The script does not rebuild the graph.

```bash
set -eu
umask 077
mkdir -m 700 "$OUT"
replay() {
  PYTHONPATH="$PWD" poetry run python scripts/adhoc/check_bacdive_bo7_shape_20261209.py --raw "$RAW" "$@"
}
replay --out "$OUT/one.json"
(cd "$OUT" && echo '40be209b7de6ced63efa57a35d2ab1c6bdc95ab24bb7917ea22789588f3a249a  one.json' | shasum -a 256 -c -)
jq -e '.cases[0].bacdive_id==132413 and .cases[0].native_edges==[] and .curator_candidate.id=="METPO:1000688"' "$OUT/one.json"
replay --with-control --out "$OUT/two.json"
(cd "$OUT" && echo 'b8b5f2b9c2b1f67afc783e4e6215ac7cfa5c3cf3ee0c300e9c5d4812e5a8a91f  two.json' | shasum -a 256 -c -)
jq -e --slurpfile first "$OUT/one.json" '.cases[0]==$first[0].cases[0] and .cases[1].bacdive_id==140557 and .cases[1].native_edges[0][2]=="METPO:1000668"' "$OUT/two.json"
```

Original master produced one coccus edge for each strain. The original one-case and two-case receipts have SHA-256 af4cfdeaf0a50331b7a0296971f5d3ad344cbc0fadf9668df575eedcba2b8cce and f9d92077696d4355939b687787b2a8a3c4039c440f94014d1406a19a7b868167. The complete control record, source digest, node and edge rows match the candidate. A separate regression preserves a same-record coccus observation from a different reference.
