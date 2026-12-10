# BacDive material-label provenance

KG-Microbe assigns an HTTPS fragment to the exact spelling in each BacDive material source key. The maintained expansion is in the project prefix map. The existing HTTPS documentation index returned HTTP 200 on December 10, 2026 UTC. The resolver in this draft is built by Sphinx from that same index and deployed by the existing master-to-gh-pages workflow after merge. [Project documentation](https://kghub.org/kg-microbe/index.html)

The original quinic-acid field passed through the ordinary utilization writer and its serialized endpoint was `CHEBI:17521`. Selecting provenance adds just `source_iri` to the prior receipt. The physical graph node, source spelling and candidate MIM correspondence have separate identifiers. [Writer receipt](quinic-writer.json)

The same source key then passed the installed Python functions and the built documentation's JavaScript. The full readback verified 4,698 frozen typed inventory rows, covering 1,118 distinct keys and 1,118 distinct IRIs. The 131 source-key/ChEBI pairs in the earlier data release retain 130 distinct ChEBI targets. `Salicin` and `salicin` have separate provenance IRIs. The prior frozen graph establishes native nodes for these targets. Its edges lack source coordinates. This namespace adds zero accepted MIM bindings. [One-key receipt](quinic.json) · [Inventory receipt](inventory.json)

`kg inspect-bacdive-materials --source-iris` includes the provenance IRI in the existing native source readback. The ordinary producer's optional material report accepts `BacDiveTransform.run(collect_material_occurrences=True, include_material_source_iri=True)`. The public Python functions `source_key`, `decode_key`, `expand` and `contract` live in `kg_microbe.transform_utils.bacdive.material_namespace`.

## Reproduce the source checks

Set `RAW` to the original BacDive input, `KG_MICROBE_METPO_TEMPLATE_DIR` to its routing-template directory and `TYPED` to the original 4a745aa2… inventory. The earlier native node readback and original single-field selection are retained in the repository. Use separate output paths to compare the checks with the committed receipts.

```sh
export PYTHONPATH=.
python scripts/adhoc/probe_bacdive_quinic_writer.py --raw "$RAW" \
  --selection docs/bacdive-material-readback-2002/quinic-occurrences/source-canary.json --source-iri
sphinx-build -b html docs "$SITE"
python scripts/adhoc/check_bacdive_material_namespace.py --inventory "$TYPED" \
  --readback docs/bacdive-material-readback-2002/131-materials.json --site "$SITE" --first
python scripts/adhoc/check_bacdive_material_namespace.py --inventory "$TYPED" \
  --readback docs/bacdive-material-readback-2002/131-materials.json --site "$SITE" --all
```

The checker authenticates both input files and compares the generated site's resolver script with the maintained source before passing real URL fragments through that script in Node.js. It emits aggregate digests and counts. The one-key result also gives the selected public example.
