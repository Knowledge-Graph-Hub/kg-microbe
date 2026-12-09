# Reviewed MediaDive ingredient inputs

The December candidate can reproduce the same 32,071 nodes and 114,163 edges from a single ingredient input manifest. The original enrolled manifest has SHA-256 `c7cbd0604d3ec2194cb3691e345882b302c1fbfef1f9caa689669363b6e365a2`. Both ordinary M1 source runs used the same frozen provider documents and the same MIM registry. The first used producer commit `6643cf223`. The second, at `e50855255`, used the version-aware material reader.

| Complete physical input or output | First version reader | Version-aware reader |
| --- | --- | --- |
| Graph nodes SHA-256 | `209ed5795d15404924ac4a87458b8dec5425c2aa842370c3a7818be41af13f7b` | Same |
| Graph edges SHA-256 | `7d38734fe9f4970dbd52761491c902e29aeb84dde1e8d50645b3bcbc3e8967f0` | Same |
| Finalized source receipt SHA-256 | `0b45d994303b47e0e83795a4c8b2627bef09640d8f06c910b0084e37ea51751f` | `fa0d0a3e82efc19f1b3008729c88083e85006385baad64c3c76563ff760302bd` |
| Source fingerprint SHA-256 | `8e3e571f499427a7fa32db48c954635fa324007d0b8aac830fa78e0546fdfd91` | `61cb7be47026dbaa5bc7c89c1f7cc42177edeff6bae91319b600b5e3c7d8f9b1` |
| Ordinary census SHA-256 | `c283080874e5b4cec11f4f370edb58cfb4858b14a3d168f653a72f6687f6a51c` | `1a6bccaee937ff4cb0c09729d57cd27e7a0e78649ee2b314bb98781c0589c5a0` |

Both registry-backed checks counted 35,133 original ingredient positions. They gave 161 positions credit for a permanent MIM ID and four for an exact external identity. Of the other 34,968 positions, each still lacks verified occurrence-level identity. The census found 1,213 of 1,214 source IDs with outstanding occurrences. The native gate returned exit status 2, reporting those unresolved identities, incomplete evidence across the other graph producers, and an unverified final archive.

The initial material canary resolved its original source row to `MIM.ingredient:0002661` and preserved external mapping hold 2976. Before and after the reader change its small receipt had SHA-256 `ead9563186c527c4b9c00b1a0edb3e7da45ea43b61038a608d653bc2fb9fa3f6`. A complete row comparison of the two sources produced the [graph readback](legacy-graph-comparison.json).

## Running the ordinary checks

Place the registered input manifest beside the files named in its `artifacts` table. Give the ordinary MediaDive transform its frozen provider input and the selected manifest.

```bash
kg transform -i data/raw -o data/transformed -s mediadive --reviewed-ingredient-manifest <path-to-reviewed-manifest>
kg check-ingredient-release --show-rows <path-to-release-selection.json>
```

The release selection includes `profile`, `inventory`, `mediadive`, `registry`, and the independently chosen `ingredient_input_manifest_sha256`. The census binds that digest to the source and to the physical archive when supplied. The merge retains the native source's admitted digest before producing either compressed or loose graph artifacts. Two water reviews cite a different physical SSSOM archive than the iron and material reviews. Each review binds its own archive and the common canonical mapping manifest.

The catalog registers each subsequent manifest as another version. Each material names its own source, permanent owner, coverage and native external assertion. Existing registered versions remain selectable by their exact bytes. Any newly reviewed material requires a new version and source replay. A test with two separately reviewed synthetic owners also covers conflicting coordinates, separate archived holds and alternative physical versions within the same graph profile.
