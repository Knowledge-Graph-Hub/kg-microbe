# Qualified permanent-identifier review

The read-only review of [PR 2149](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2149) at `93bb1f9f279859e622bc7fefa47ab75156e25a25` found one parser guard inconsistency, recorded in [issue 2152](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2152).

The actual qualified KGX worker rejects compact zero and filename identifiers, while accepting their expanded permanent-URI spellings. These are identifier-only negative controls; the review does not claim they occur in the frozen v6 source. The valid compact and expanded `0000963` controls both resolve to the same correct permanent URI and CURIE. KGX preserves each input's lexical spelling in its graph store. That behavior is not the reported validation defect.

The [receipt](receipt.json) has SHA-256 `cee0944f8f02ae2ca0484000f4c2722dfe32f7ffbb48095c187b0ae28d065224`. The [helper](../../../scripts/adhoc/review_expanded_mim_endpoint_2149.py) checks the original code and fixture bytes against the reviewed commit, writes new tiny TSVs, invokes the real qualified reader, and records both storage and namespace resolution. It uses CPython 3.11.5 and the locked KG environment. From this branch, with the project dependencies available:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python scripts/adhoc/review_expanded_mim_endpoint_2149.py .temp/fresh-identifier-review
```

This is a worker-parser check, not strict source admission or a production archive test; new admissions remain zero. The author checkout was not modified. Earlier development attempts had readback errors and remain in private scratch directories; only the successful complete readback is presented here.

The separate read-only pass found no additional defect in the admitted graph-versus-dependency selection, explicit parent and spawned-worker scope propagation, active prefix-map refusal, or existing isolated registry selection. The production merge contract still requires finalized TSV inputs and refuses semantic remapping. Full-project gates and the actual source-to-archive path remain separate checks.

The final read-only diff review of the author's fix at `1624958a048a16d950b0b1262d95532ef1a747a9` found the reported guard inconsistency resolved: compact and expanded permanent IDs both enter the existing identity validator from node and edge readers. The six added actual-reader regressions cover accepted valid spellings and rejection of zero/filename forms. This follow-up was a code review, with no additional suite or source edit by this reviewer; the original reproducer and receipt above remain unchanged.
