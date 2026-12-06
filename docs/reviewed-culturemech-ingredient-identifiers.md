# Reviewed CultureMech ingredient identifiers

The optional `kg_microbe.reviewed_culturemech_identifiers` CLI checks an explicitly selected MIM original-position subset and its complete CultureMech transition ledger before reporting source-to-ingredient identities. An empty committed review policy keeps the profile closed while scientific reports are in preparation.

The JSON selector contains `profile` with value `kg-microbe-reviewed-culturemech-ingredient-identifiers/v1`, the absolute `registry` selection, and the `native_subset` declaration documented for the original-position native reader. Supply a dedicated native subset whose source positions, whole selected ledger and independent report pairs match the committed data policy. Each scientific report must bind the selected ledger, the complete source evidence and the canonical digest of its specific transition entry. The verifier compares historical before and current after claims using the same transition reconciliation as the full-source consumer.

```sh
python -m kg_microbe.reviewed_culturemech_identifiers --selection selected.json
```

The JSON output contains source and permanent ingredient identifiers, dispositions, observation counts and evidence hashes. Supported local identities produce `skos:exactMatch` edges. Withheld decisions produce zero edges. Original source files and reports are read in their selected private root. The graph remains a candidate until separately admitted.
