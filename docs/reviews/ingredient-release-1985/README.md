# Production ingredient identity check

The gate at `5786abaab7602c78c1db181426b4a35a7de7f22e` rejected the
ordinary M5 candidate built at `d21ac8155d52adbcaa11d0309e0a01b75ceb843f`.
Of 35,133 original direct MediaDive ingredient occurrences, all eleven JCM 403
stock positions have a currently enrolled source-to-owner review. The other
35,122 positions, representing 1,213 provider IDs, still lack an enrolled
occurrence-level identity proof in this profile. Their emitted IDs include
external and KG-local targets that may have independent scientific evidence.
[M5 source counts, evidence status and input hashes](m5-summary.json)

| Emitted endpoint | Source IDs | Original positions |
| --- | ---: | ---: |
| External | 749 | 25,712 |
| KG-local | 41 | 92 |
| Reviewed permanent MIM | 1 | 11 |
| Provider | 423 | 9,318 |

Use the existing native registry selector and MediaDive source-finalization
directory. The inventory directory contains the frozen `aggregate.json` and
`material-source-status.tsv` identified in the report. The resolver's physical
mapping files, original bulk data, selected review and registered owner must
agree with their enrolled hashes.

```json
{
  "profile": "ordinary-ingredient-release-1985/v1",
  "inventory": "/path/to/all-source-status-1aadd0e6-with-empirical",
  "mediadive": "/path/to/data/transformed/mediadive",
  "registry": "/path/to/raw/mim_registry/selection.json"
}
```

```sh
poetry run kg check-ingredient-release selection.json --show-rows > curation.json
poetry run kg merge -p 1 -y merge.yaml --ingredient-release-gate selection.json
poetry run kg check-ingredient-release selection.json --archive /path/to/merged-kg.tar.gz
```

The check CLI exits 2 for an incomplete scientific result. The full M5 report
including the curation rows has SHA-256
`e003f82c4ff1c5d5bb2ea6d54b66a0fa5f27a6925efc9e8231d0ba04792b5b8e`.
The actual ordinary merge with the gate selected exited 1 before KGX, citing
incomplete producer ingredient-role coverage and unverified occurrence
identities. Neither candidate directory contained a merged archive.
The merged archive must preserve the original compound, position, full source
record and actual transformed endpoint. An active permanent owner is eligible
through a reviewed occurrence binding. An external or local target additionally
needs a supported, unambiguous exact match for the reviewed whole material.

The frozen 25,271-key inventory distinguishes medium ingredients from tested
substrates, ontology candidates, Rhea reaction inputs and CultureMech references.
It supplies a complete original ingredient occurrence check for MediaDive when
combined with the original bulk files. The other producers still need evidence
of which graph assertions have an ingredient or mixture role. The all-producer
coverage and final archive readback gates remain open. The release workflow
currently checks the Jenkins artifact checksum; mandatory publication-time
ingredient acceptance is tracked separately.
[Production requirement](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/1985) ·
[Ordinary archive prerequisites](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/1995) ·
[Publication handoff](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2000)

## Select the build whose inputs should count

An ordinary strict merge records each graph input that KGX selected and the
registered producer, graph file, completion record and fingerprint that passed
admission for that input. A producer checked only as an upstream dependency
does not appear in this list. Each compressed destination also emits
`<destination>_admitted_inputs.json`. That detached manifest identifies
the physical archive by byte size and SHA-256. Retain it with the build job
that produced the intended archive.

For standalone readback, add a `build_input_manifest` field to the ingredient
selection JSON. Use the trusted manifest from the chosen job and its
independently retained SHA-256.

```json
"build_input_manifest": {
  "path": "/build-evidence/merged-kg_admitted_inputs.json",
  "sha256": "<64 hexadecimal characters from the selected build>"
}
```

```sh
poetry run kg check-ingredient-release selection.json --archive /artifacts/merged-kg.tar.gz --show-rows
```

A live gated merge can select its planned, absolute destination paths before
compression by supplying `"build_input_manifest": {"publish_paths":
["/artifacts/merged-kg_admitted_inputs.json"]}`. The merge checks its staged
manifest and archive before publication. A later standalone readback requires
the retained manifest and its digest.

`archive` reports the physical MediaDive occurrence check.
`archive_input_participation` records whether the archive contains the
admitted inputs for every configured ordinary source. A pinned source subset
returns `verified_different_source_roster`. Archives from earlier builds can
still return `mediadive_occurrences_match` alongside
`historical_participation_unverified`. A complete input roster satisfies one
build requirement. Remaining scientific blockers appear in `blockers`.
