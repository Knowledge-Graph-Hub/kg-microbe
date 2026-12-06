# CultureMech ingredient references in an identifier graph

The optional `kg_microbe.culturemech_ingredient_kgx` command takes a reviewed December ingredient KGX archive and the exact identifier-only JSON emitted by `kg_microbe.reviewed_culturemech_identifiers`. Each input must be independently admitted in `kg_microbe/profiles/december_2026_culturemech_identifier_graph.json`. The December catalog admits two MediaDive archives. The first has five reviewed links. The second covers eight reviewed identifiers, seven with a supported link and one withheld. Both can be combined with the reviewed transitions at original CultureMech positions 740 and 4662. Those two references retain their 565 ordered observation hashes.

```sh
python -m kg_microbe.culturemech_ingredient_kgx \
  --base /path/to/december-kgm-mim-identifiers-eight-reviewed.zip \
  --culturemech-identifiers /path/to/qualified-culturemech-identifiers.json \
  --archive /path/to/ingredient-identifiers-with-culturemech.zip
```

The command uses KGM’s native KGX reader and writes a new ZIP after checking all endpoints. Add `--verify` to check a previously written ZIP against the selected inputs. The combined archive contains the original registry and MediaDive evidence tables, the base manifest and the exact native CultureMech JSON in `culturemech/reviewed-identifiers.json`.

The combined `prefix-map.json` adds the reference IRI prefix defined by the original source, `https://culturebotai.github.io/MediaIngredientMech/source-material-reference/v1/culturemech/`. The archived reader expands and contracts each CultureMech source reference and permanent MIM ingredient. The original prefix map is preserved in `base-identifier-prefix-map.json`.

Each reviewed `MIMCMREFv1:` source retains its opaque identifier, previous and reviewed dispositions, original source position, transition-entry hash, both report hashes and its ordered observation hashes. A supported decision must use a registered MIM owner and produce the native `skos:exactMatch` in its original direction. A withheld decision keeps the source declaration and the evidence for withholding. The KGX edges use the native MIM review assertion provenance. The combined manifest records the independently pinned KGM producer revision, CultureMech source manifest and transition ledger.

To enroll a subsequently qualified result, add its exact scalar result checksum, native source-manifest checksum, transition-ledger checksum and KGM producer commit to the catalog through review. Admission requires the maintained KGM producer to validate the source review and emit the transferable identifier result.
