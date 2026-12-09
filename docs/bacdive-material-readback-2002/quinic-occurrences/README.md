# BacDive quinic acid source occurrences

Across 99,392 BacDive records, 96 original fields in 95 records contain both the literal material label `(-)-quinic acid` and the native chemical identifier `CHEBI:17521`. This is a count of typed metabolite-utilization items. The original source contains 881,958 dictionary items in that field. Every occurrence of either enrolled identifier or label agrees with the other. The prior 1,118-key inventory and 131 proposals count distinct materials at a different level. [Original material control](../README.md)

The focused replay of the ordinary utilization emitter serialized 94 of the 96 original fields to `CHEBI:17521`. Two fields have no eligible predicate under the frozen producer routing table. The first canary matched one original field to one serialized endpoint. All receipts use only the complete parent record hash, original field path and complete item hash. An entire repeated item at another list index has its own coordinate. The field path uses zero-based indexes and omits the index for a scalar object. [Source canary](source-canary.json) · [Writer canary](writer-canary.json) · [All 96 original fields](source-full.json) · [Writer decisions](writer-full.json)

This comparison used the original records and assay catalogue independently hashed on M5 and M1. Both machines had the input bytes recorded in the source receipt. The M1 replay used the native writer, its pinned local routing template and the TSV parser to reopen each written endpoint. It processed the complete utilization block for each selected parent with a neutral subject and temporary in-memory graph rows. The historical graph lacks the original item locator. Zero historical graph edges have coordinate-level provenance. The proposed permanent owner `MIM:0000002` still needs a source-identity decision. [Occurrence admission issue](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2007)

The complete producer exposes the same post-write observer through `BacDiveTransform.run(collect_material_occurrences=True)`. It checks the consumed original, then returns source-writer events after its ordinary validation. A future graph-finalization step can persist those events alongside the corresponding deduplicated graph rows and check the join after packaging.

## Reproduce

Use the source and catalogue identified by the prior control and the local `metpo-properties.tsv` identified in the writer receipt. Run from the project root with its KG environment active.

```sh
export KG_MICROBE_METPO_TEMPLATE_DIR="$RAW"
for pair in first:canary all:full; do
    coordinate=${pair%:*}
    name=${pair#*:}
    kg inspect-bacdive-material-occurrences --raw "$RAW/bacdive_strains.json" \
        --catalogue "$RAW/assay_kits_simple.json" \
        --control docs/bacdive-material-readback-2002/quinic-canary.json \
        --coordinate "$coordinate" > "source-$name.json"
    cmp "source-$name.json" "docs/bacdive-material-readback-2002/quinic-occurrences/source-$name.json" || exit 1
    PYTHONPATH=. python scripts/adhoc/probe_bacdive_quinic_writer.py \
        --raw "$RAW/bacdive_strains.json" --selection "source-$name.json" > "writer-$name.json"
    cmp "writer-$name.json" "docs/bacdive-material-readback-2002/quinic-occurrences/writer-$name.json" || exit 1
done
```
