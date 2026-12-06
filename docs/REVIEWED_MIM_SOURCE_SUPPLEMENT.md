# Two reviewed MediaDive provider links

The explicit December source supplement joins two original provider identifiers to registered ingredients. MediaDive ingredient 1977 maps to MIM:0000761 and ingredient 2024 maps to MIM:0000760. Both source assertions were reviewed independently against the original records. Their withdrawn external identifications remain in the registry’s evidence partition.

Copy `config/merge.mim-registry-source-supplement.yaml` to the private registry workspace. Supply the absolute persisted candidate directory, its SHA-256 manifest pin and the two original finalized MediaDive paths. Run `poetry run kg merge -y "$RUN/merge.mim-registry-source-supplement.yaml"`. The output goes to `$RUN/merged-registry-mediadive-source-supplement/`. Both input producers must pass strict source finalization in the selected checkout. [Registry and ordinary graph inputs](REVIEWED_MIM_MEDIADIVE.md)

KGM reloads the complete native candidate and compares its four external release members with the registry. It checks the two original provider JSON pointers, both entire graph observations and both entire declarations at their reviewed positions. The resulting graph adds the two native source-identity edges, retaining their evidence envelopes and every original edge and node. The graph manifest carries the two complete native source decisions and their reviews. The native package and archived graph are checked again before normal publication to the private output directory.

## Complete KGM graph

Place this selection in `../reviewed-mim-source-supplements/selection.json` next to the isolated KGM checkout. Supply the absolute native package directory that passed review.

```json
{
  "profile": "kg-microbe-reviewed-source-supplements/v1",
  "packages": {
    "mediadive-1977-2024": {
      "directory": "/absolute/path/to/kgm/candidate",
      "manifest_sha256": "a33b02a5f1787fb1b010b8df00d638c51c811a1847e3db63bc85d84376a6769e"
    }
  }
}
```

Run `poetry run kg merge -y merge.reviewed-source-supplement.yaml` from the checkout. KGM admits all 55 ordinary members from the 15 original producers and the native registry. It checks ordinary rows against an ordinary-only KGX merge and indexes the two source edges alongside the previously qualified assertions. Both loose and archived output must match that complete membership. The archive is `data/merged-reviewed-source-supplement/merged-kg-reviewed-source-supplement.tar.gz`. Its native source edges can be queried from the original provider identifier to the corresponding permanent ingredient owner.

The full selector can also admit either of two independently reviewed singleton packages. Add a member under `packages` with the corresponding scope name, absolute candidate directory and pinned manifest digest. Each singleton checks its own complete native package, all four released mapping members, registered owner, original provider generation and every native occurrence against the current MediaDive graph. The graph publishes one identity edge per provider. Selecting both singletons and the two-case package yields four source links covering five original observations.

| Scope name | Permanent owner | Original MediaDive recipe assertions | Candidate manifest SHA-256 |
|---|---|---|---|
| `mediadive-1315` | `MIM.ingredient:0002290` | `3033#recipe/6` | `08d40211ab71394e12d25b12b9d93db3035b8f1d865140675f16b2bc068030ec` |
| `mediadive-2364` | `MIM.ingredient:0002870` | `6086#recipe/1`, `6233#recipe/1` | `a9343479e8c207bea9dd790523c5731247f54f6afc8b367c815f1c854b4c95e9` |

Ingredient 2364 maps to the permanent nutrient-agar owner. Its external mapping status remains `UNMAPPED`.
