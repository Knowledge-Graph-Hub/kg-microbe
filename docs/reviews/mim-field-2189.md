# MIM consumer lint repair and changed-code replay

Issue #2189 identifies a loop variable that shadows `dataclasses.field` in
`_supported_partition`. Renaming it to `binding_field` preserves the three
source-binding checks and their error messages. The maintained consumer base is
`a91475679b95cfaf73927b28279b761a078320b8` (#2156).

The frozen rehearsal (#2188, `1926346162a41301be4ea950f49dafa46f0fc219`) stays
unchanged. This repair does not change either checked-in MIM pin, any mapping
input, or the downstream hold policy.

## Reproduce the comparison

Use an owned idle checkout, the same interpreter and thirteen scientific inputs
as the [frozen reproduction packet](https://github.com/Knowledge-Graph-Hub/kg-microbe/tree/1926346162a41301be4ea950f49dafa46f0fc219/docs/reviews/mim-55f29309e-rehearsal),
its verified hosted package/source archive, and its original candidate directory.
That packet supplies public artifact download instructions and hashes; the
matching authority snapshots are still required separately.

Set `KGM_PYTHON` to the retained interpreter, then run the committed helper with
five paths: package directory, source archive, authority data root, frozen
candidate directory, and an unused output directory. For example:

```bash
bash scripts/adhoc/replay_mim2189.sh "$PACKAGE" "$SOURCE_ARCHIVE" "$KGM_DATA" \
  "$FROZEN_CANDIDATE" "$NEW_CANDIDATE"
```

The helper requires clean tracked files, at least 15 GiB free on both the
checkout and output filesystems, verified frozen output hashes, identical native
environment and scientific inputs, and exactly one changed consumer file. It
temporarily selects the frozen opt-in pin through the native supported path,
saves the prior pin beside the output, and restores it in `finally`. The default
production pin never moves. If the process is forcibly killed before cleanup,
restore `mappings/mim_reviewed_successor.json` from that saved backup before
using this checkout again.

Both output files embed the exporter SHA-256 in `mapping_tool_version`, so the
rename changes their full-file hashes. The helper rehashes the actual files and
compares every decompressed line, permitting exactly that one metadata line to
change in each output. It also verifies native counts, all thirteen input
digests and the new code-context hash. The portable receipt is
`changed-code-comparison.json` in the new candidate directory.

This is candidate validation, not graph-release acceptance or production
authorization. Final graph and material endpoint gates remain separate (#1985).

## Observed result

The [portable replay receipt](mim-field-2189-replay.json) records the single
successful native replay at `f0ec49c080091ff8b85eeaacf25ac3c8e06a848a`.
All 591,599 candidate rows and 48,487 quarantine rows are identical to the frozen
rehearsal. Each decompressed file differs in exactly one line: the expected
`mapping_tool_version` metadata. Its new full-file hashes are in the receipt.

The new native code-context SHA-256 is
`0f51dcdbd9b4622cf2038de7df4f9137188c43557b0a6e5ecde1217aaddb7290`.
Exactly one of the 186 consumer files changed; the environment and all thirteen
scientific inputs matched. Both checked-in pins and the canonical supported
and baseline unified mapping bytes were unchanged after the helper returned.

Lint and all 200 affected tests passed. Independent adversarial review findings
[#2193](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2193) and
[#2194](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2194) were fixed
and re-reviewed. A missing frozen file was rejected before backup, pin mutation
or build output. The final repository gate and hosted CI results are recorded in
[draft PR #2192](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2192).
