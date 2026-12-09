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

## Ordinary successor source on M5

The ordinary transform at `d21ac8155d52adbcaa11d0309e0a01b75ceb843f`
selected the original-position ledger and the same successor mapping pair.
The source run at `31e8004bc06e10be91c1fa116546b1623f88a8de` and a fresh
run at the corrected revision produced identical graph member hashes. Native source
finalization succeeded for 32,069 nodes and 114,163 edges. Comparing every
original ingredient assertion against the preceding ordinary graph found
35,133 occurrences across 1,214 source IDs. Exactly eleven changed endpoints,
all from provider 1855 to `MIM.ingredient:0002625`. All 35,122 other
occurrences and every complete original provider record agree. The number
of IDs using only the provider endpoint falls from 424 to 423.
[Identifier counts and physical graph member hashes](ordinary-selected-comparison.json)

```sh
poetry run kg transform -s mediadive -i "$MEDIADIVE_RAW" -o data/transformed --reviewed-mediadive-ingredient mediadive-1855-source-v2
PYTHONPATH=. python -B scripts/adhoc/compare_ordinary_jcm_403_graphs.py "$PREVIOUS_MEDIADIVE" data/transformed/mediadive
poetry run kg merge -p 1 -y merge.yaml --require-reviewed-mediadive-ingredient mediadive-1855-source-v2
```

The last command stopped before KGX. The retained ontology generation binds
the UPA policy to its historical checkout. With only MediaDive selected, strict
freshness also rejected the historical ontology producer directory as an
upstream of the freshly finalized source. A complete candidate archive therefore
requires regenerated upstreams, a successful strict merge, and readback of all
eleven positions from its compressed graph members. The compressed and loose
publication checks have regression coverage for a changed endpoint.
[Upstream regeneration](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/1995) ·
[Complete graph and registry admission](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/1939)
