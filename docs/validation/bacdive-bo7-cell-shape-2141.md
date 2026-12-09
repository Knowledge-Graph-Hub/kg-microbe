# Cell-shape source disposition for Acetobacter musti Bo7

The September BacDive record 132413 names Bo7, DSM 23824 and CECT 7722. At raw array index 55,485, the cell morphology field says coccus-shaped. Its own local reference 43764 resolves to Ferrer et al., DOI 10.1099/ijsem.0.000818, PMID 26637821. This observation produced the METPO:1000668 object in BacDive edge 712,342 and in September merged edge 3,401,987. The field describes individual cells. Colony appearance is a separate observation. [BacDive 132413](https://bacdive.dsmz.de/strain/132413) · [Producer issue](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2141)

The abstract on printed page 957 describes rods. The formal taxonomic description on printed page 960 identifies the same type strain and describes coccobacilli. The versioned shape sheet has a distinct child of METPO:1000666 named *coccobacillus shaped*, METPO:1000688. Its synonyms include *coccobacillus* and its frozen ontology entry has an empty definition. This is the literature-supported candidate. The authenticated five-page publisher PDF has SHA-256 020cffa14b36b00c103b96f4a988a8cdd023d334d1af2f52a60671ef48c0daf6. [Field-cited primary article](https://doi.org/10.1099/ijsem.0.000818)

The BacDive producer emits observations attributed to infores:bacdive. Within its shape route the candidate withholds only the contradicted, singly referenced coccus-shaped observation. The original downloaded record retains its literal value. The paper-derived coccobacillus candidate has separate authority. Other reference owners, raw values, strains and properties preserve their ordinary routing. The output from the source-specific replay is a candidate transform result. A subsequently assembled graph requires independent verification.

The offline checker reads exact byte intervals of the September download, authenticates the record and METPO input bytes used, and calls the source's cell-shape mapper and strain provenance writer. It reopens the private output and records the actual loaded producer and reference-parser module digests. Set RAW to the KG-Microbe raw directory and OUT to a new private directory. Run the one-source path first, then add BacDive 140557 as an independent coccus control. Running the same script with the original module on PYTHONPATH under master eea874265 reproduces the old output. The script does not rebuild the graph.

```bash
set -eu
umask 077
mkdir -m 700 "$OUT"
replay() {
  PYTHONPATH="$PWD" poetry run python scripts/adhoc/check_bacdive_bo7_shape_20261209.py --raw "$RAW" "$@"
}
replay --out "$OUT/one.json"
(cd "$OUT" && echo 'fc96bbea46032d6a72a3f355a4d67b13769fdfdd2fc45c42291cb29a61ebe5c5  one.json' | shasum -a 256 -c -)
jq -e '.cases[0].bacdive_id==132413 and .cases[0].native_edges==[] and .curator_candidate.id=="METPO:1000688"' "$OUT/one.json"
replay --with-control --out "$OUT/two.json"
(cd "$OUT" && echo 'aec6e2479e5b9121b8d6798830114a1662c35f20c376dc1f0652f5394c6358df  two.json' | shasum -a 256 -c -)
jq -e --slurpfile first "$OUT/one.json" '.cases[0]==$first[0].cases[0] and .cases[1].bacdive_id==140557 and .cases[1].native_edges[0][2]=="METPO:1000668"' "$OUT/two.json"
```

Original master produced one coccus edge for each strain. The original one-case and two-case receipts have SHA-256 93b25fb92e7bd4cb88587e6d824c4ad2d27980e799ec2db4517e3364244edd69 and 6d0b7301703acb4a2da85437eba83b7fa23bf7d0f1e2ef153cb47d919c6f1c22. The complete control record, source digest, node and edge rows match the candidate. A separate regression preserves a same-record coccus observation from a different reference.

The guard compares the field pointer and all reference entries using the producer’s numeric key normalization. Any second entry for that key preserves the original BacDive routing, including duplicates with an identical or missing DOI. The regression also exercises a single owner spelled with leading zeros and surrounding spaces. [Reference ambiguity review](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2143)
