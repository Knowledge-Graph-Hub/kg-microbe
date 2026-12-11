# Exact 55f native registry admission

This draft addresses [#2196](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2196).
It enrolls the exact reviewed MediaIngredientMech source
`55f29309edbf171d7c8c47bb3bb63c5689473a36` in the ordinary, isolated
`mim_registry` transform. The consumer is based on the paired registry reader
in [#2064](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2064).
The production/default mapping pins and the frozen proofs in
[#2188](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2188) and
[#2192](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2192) are unchanged.
The three-line lint repair from #2192 is retained on this separate consumer.

The added admission is the exact source commit, release manifest and source
archive digest together, under the existing successor recipe. Equal mapping
tables alone cannot enroll another registry edition. All ordinary immutable
archive path, digest, workflow, scientific disposition, owner-record, validator,
schema, category-evidence and held-owner checks still run.

The selected [candidate pin](mappings/mim_reviewed_successor.json) is byte-identical
to #2188's pin (SHA-256
`dc73a7ae7fdb5af5beb45484034caaab43b5358c6b975c920156ef538a685359`).
The [source archive](https://codeload.github.com/CultureBotAI/MediaIngredientMech/tar.gz/55f29309edbf171d7c8c47bb3bb63c5689473a36)
has SHA-256 `c2d80ac150ea1f002b330a5ae4d1392fd6982a4e810b61a9a144ce1082dedc26`.
The reviewed package is the `mim-reviewed-sssom-package` artifact from
[producer run 48717614463](https://github.com/CultureBotAI/MediaIngredientMech/actions/runs/48717614463),
[artifact 16488896805](https://github.com/CultureBotAI/MediaIngredientMech/actions/runs/48717614463/artifacts/16488896805).
Its downloaded ZIP digest is
`d0e20a58dd7da22ad03439485b36e54bbb24f8f92b4395de63955a98061e009a`;
the contained release tar digest is
`0b5c821693d8428688a6bccbb5cdc9d1076f801923641a199a5864c73bcb8e75`.
The manifest and all three scientific tables are pinned separately.

## Source and identity review

`scripts/adhoc/audit_mim_registry_2196.py` authenticated both source archives and
used the maintained native readers to compare all original records with the
previously enrolled `783620bbf` generation. Every one of the 9,980 current owner
paths, complete record digests and native fields is unchanged. The identity
ledgers, states, validators, schema and P3556 hold are unchanged. The complete
native immutable-export and scientific-disposition checks passed. This source
continuity check does not grant approval to the separate full native scientific
graph. The [compact source receipt](source-science-summary.json) contains the
input and full-receipt hashes and a digest of each complete identity roster.

| Disjoint current-owner partition | Count |
|---|---:|
| At least one supported decision | 8,264 |
| Withheld decisions only | 953 |
| No released decisions | 763 |

There are 8,312 supported decisions and 1,308 withheld decisions, totaling 9,620
evidence rows. The no-row group contains 476 MAPPED, 202 UNMAPPED, one AMBIGUOUS
and 84 REJECTED records. All 9,980 identities are active; none is retired or
merged in this selected source.

The exact new enrollment uses the native nonrejected owner rule independently
of a companion download: 9,896 material nodes are eligible. All 84 rejected IDs
remain explicitly recorded in the archive's native eligibility provenance and
are excluded from material nodes. This preserves the existing paired reader's
meaning without misusing its older companion archive. Historical unpaired and
paired selections retain their original behavior. The older companion remains
restricted to its original source and package.

## Validation status

The focused registry-generation, registry, paired-download, successor-release
and rehearsal tests passed: 84 passed and one optional native-fixture test skipped.
The source-only audit passed. Both independent PR reviewers cleared the fixes
at `365a3a98a08ff1392b13cf4e3208fa3a2ee952a0` before the canary.

Exactly one ordinary registry transform, required finalization and registry-only
merge completed at that commit using Python 3.11.5 on M1. Native archive validation
and the independent streamed readback passed. A separate read-only artifact review
then verified the physical archive and manifest, all owner partitions and rejected
IDs, and direct byte equality with the prior paired archive's three graph members.
No findings remained. Repository-gate and CI outcomes are recorded separately on
[#2201](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2201); this graph
canary does not substitute for those checks.

| Physical archive content | Count |
|---|---:|
| Material nodes | 9,896 |
| Decision-evidence nodes and edges | 9,620 each |
| Supported / withheld evidence | 8,312 / 1,308 |
| Active external mappings | 8,055 (8,053 exact; two broader) |
| External target nodes | 8,054 |
| Total nodes / edges | 27,570 / 17,675 |

All 9,980 registered IDs equal the union of the material-node IDs and the 84
rejected IDs retained in native provenance. Every one of the 953 withheld-only
owners and 679 nonrejected rowless owners survives as a material node. The 84
rejected identities are separately accounted for and absent from material nodes.

The [complete portable readback](archive-readback.json) records input hashes,
actual consumer files/runtime, full identity-roster digests and graph-member hashes.
Its SHA-256 is `c39aa9cbc96612b149f0026dac4878a7735f20bec4323384ecf5b9e5cbcedecb`.
The final archive SHA-256 is
`4de1aaf4d54ea9e5e499ea31218053a17c2d4e222e6847f89e8e5b060aaa068b`;
its embedded `manifest.json` SHA-256 is
`044c1e1e9dcfa975b529b338489e5b5d3d83d08719ab02b3c0c468c7613dd21b`.
The recorded registry-replay consumer-context hash is
`ebe853ea239d7d50774e4fbf493923db0d91b1c14a61995b31661c7eb99a4430`.
This context includes the full committed rehearsal files, interpreter/packages
and authenticated repository schema; it is distinct from the mapping-refresh
context used in #2188/#2192.

The native canary ran at `365a3a98a`; the subsequent evidence commit adds this
receipt and documentation only. Replay that recorded revision to reproduce its
consumer context. Source paths, timestamps and provenance may affect archive
packaging bytes; the complete node and edge member bytes are independently pinned.

## Reproduce the isolated candidate

Use the verified M1 Python 3.11.5 environment and a fresh absolute workspace
outside the checkout. `AUTHORITIES` selects the authentic native authority
directory; the helper binds all nine files to reviewed hashes. `SOURCE` is the
source archive above and `PACKAGE` is the unpacked reviewed package. Preparation
copies these inputs, validates the native source without building a graph, and
records the committed consumer context. Keep the checkout unchanged afterward.
Preparation also stages the three authenticated Biolink files in this isolated
checkout's `data/raw`, where the native archive writer reads schema provenance.
It refuses different existing bytes and does not overwrite an existing schema.

```bash
python scripts/adhoc/replay_mim_registry_2196.py prepare \
  --run "$RUN" --authorities "$AUTHORITIES" --archive "$SOURCE" --release "$PACKAGE"
python scripts/adhoc/replay_mim_registry_2196.py run --run "$RUN"
```

The runner checks a 15 GiB free-space floor before copies and builds, invokes
the ordinary registry-only transform and merge, and independently rereads the
physical archive. `merged/mim-reviewed-registry.tar.gz` is the final artifact;
`readback.json` records its complete node/edge membership, full original decision
payloads, rejected-owner accounting, member hashes and actual consumer context.
Local command logs and selectors contain machine paths; they are not public
release evidence.

Review finding [#2200](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2200)
is addressed by binding run/readback to the fixed authority/source/release
digest inventory, independently of the writable preparation receipt. A
regression attempts to change both an authority and its receipt digest together.

Independent review also filed [#2202](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2202)
for hidden code changes, [#2203](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2203)
for archive node metadata, and [#2204](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2204)
for weak consumer/configuration provenance checks. The helper now uses the
repository's committed-candidate guard, includes ignored consumer code in its
inventory, reapplies the full native archive contract alongside the independent
census, and requires exact consumer, merge configuration, Python and schema
provenance. The focused regressions cover these findings.

This draft selects only the material registry. It does not select organism or
recipe sources, change production mappings, authorize a merge, or establish
readiness of the full KGM graph.
