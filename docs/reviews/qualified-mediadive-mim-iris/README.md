# Permanent MIM IRIs in qualified MediaDive builds

All seven permanent ingredient nodes in the frozen v6 MediaDive graph expanded to the historical filename URI under the ordinary KGX configuration at `3ef9a1d20`. The seven permanent URIs from the paired registry also failed to contract to those KG identifiers. The original one-node and seven-node readbacks are retained in `before-one.json` and `before-all.json`. The diagnostic in Git revision `d3fcff36c` produced them. [Production namespace finding](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2147)

The strict merge now takes its numeric-ingredient namespace from the admitted MediaDive graph qualification and passes it to each selected KGX parser. A dependency-only source does not select the namespace. Historical filename endpoints conflict with this selection. Biomedical MIM keeps its existing URI. The private registry and source selections retain their separate contracts. [Original isolated namespace change](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/1927)

One actual v6 node and then all seven were checked against their registry declarations. The parent used KGX's own expansion and contraction. A fresh spawned KGX parser read the selected original node rows and exposed its effective prefix. Parent and worker agreed on the permanent URI in every case. Both retained JSON files record the source, registry, model and physical node projection digests. The source marker is `16ee32e192b1b859f356893adeb3371babdb52fabad00b488d0aa1810d66a260`.

Run the following from the KG checkout using its project Python. Set `KG_MICROBE_BIOLINK_MODEL` and `KG_MICROBE_BIOLINK_PREDICATE_MAP` to the original model and predicate map from the v6 raw input directory. The helper verifies both plus the imported attributes file.

```sh
python scripts/adhoc/check_mediadive_mim_kgx_iris.py --source "$V6_MEDIADIVE" \
  --registry "$PAIRED_REGISTRY" --qualified --id MIM.ingredient:0000963
python scripts/adhoc/check_mediadive_mim_kgx_iris.py --source "$V6_MEDIADIVE" \
  --registry "$PAIRED_REGISTRY" --qualified
```

The integration test also runs the ordinary KGX merger and two source parsers on a small fixture. The production archive still requires all selected source producers and complete ingredient coverage. This namespace correction contributes zero additional ingredient admissions.

Independent parser review found that an expanded permanent URI could bypass the positive seven-digit check. The qualified reader now applies the same rule to compact and expanded IDs on nodes and both ends of edges. The regression exercises both spellings for a valid ID, zero and a filename through the KGX parser. After the fix, the original one-node and seven-node readbacks reproduced exactly. [Expanded URI finding](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2152)
