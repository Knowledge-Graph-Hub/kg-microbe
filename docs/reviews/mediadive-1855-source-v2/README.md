# MediaDive ingredient 1855 in the successor KG-Microbe build

The native KG-Microbe consumer resolved all eleven original assertions
for `mediadive.ingredient:1855` to `MIM.ingredient:0002625`, “JCM 403
vitamin solution”. The private candidate archive retains a source node
with an empty name, one positive source identity edge, the qualified MIM
node, and separate evidence for both withheld external mappings. The
source ledger preserves the original provider key, position and full-row
digest for each assertion. [Native candidate readback](native-readback.json) ·
[Original position ledger](source-ledger.tsv)

The ordinary successor MediaDive transform at
`5d731c0c55fb0061a9a3c3fe7d4a0648f2e15c66` used the same complete
provider dictionary. Its finalized graph still uses the original
provider ID at every one of the eleven positions. The provider node has
the display name “Vitamin solution see Medium No. 403” with empty
synonym and cross-reference fields. The next ordinary build must select
the reviewed ledger, apply the permanent ingredient endpoint and qualified
name, preserve each original source coordinate, and verify the result in the
complete merged archive. [Ordinary graph readback](ordinary-readback.json) ·
[KG-Microbe integration issue](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/1986)

## Reproduction

Run from the KG-Microbe checkout in its dependency environment. The native
MIM runtime, source package and original MediaDive bulk data are recorded in the
MIM case review. Use a fresh directory for the candidate. The ordinary
comparison reads the separately finalized MediaDive output and its complete
source graph readback from the same successor generation.
[MIM source case and native input pins](https://github.com/CultureBotAI/MediaIngredientMech/pull/1717)

```sh
PYTHONPATH=. python -B scripts/adhoc/replay_mediadive_1855_source.py --mim-root "$MIM_ROOT" --package "$MIM_PACKAGE" --python "$MIM_PYTHON" --raw "$MEDIADIVE_RAW" --output "$KGM_CASE"
PYTHONPATH=. python -B scripts/adhoc/check_ordinary_mediadive_1855.py "$ORDINARY_MEDIADIVE" "$ORDINARY_READBACK" "$KGM_CASE"
```
