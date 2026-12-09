# Reproducing a physical KG graph archive

The two source archives verified in [KG #2092](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2092) have the same 12 member contents and the same embedded manifest. Their gzip headers contain different modification times and different temporary filenames. All 12 staged data members also had different tar modification times. The other recorded tar metadata fields agree, apart from the header checksums derived from those times.

Using the ordinary archive writer with `SOURCE_DATE_EPOCH=1796835719` produced the same gzip bytes from both runs, SHA-256 `8259b570c97f4f3ae775d7480f79813d2d49d6846331c55e15999fcbfea0d32e`. The complete embedded manifest retained its original SHA-256 `c8f112b7e8659f8a5370658d43810d2e8d5c89bf13d347621a2913ab1e10f875`. Both runs verified all 12 member hashes, with different filesystem modification times, permissions, destination names and input order. The retained private archive was independently reopened and hashed. [Complete physical receipt](complete.json)

The epoch is the committer timestamp of the frozen native source revision, `1cd708253d877b17edda21cbf4f97274022db9ee`. The canary used one authentic 5,332-byte input-manifest member and verified the full compressed output before running the complete set. [Canary receipt](canary.json)

With both original archives and a private scratch directory, the following commands reproduce the receipts on the M1 build runtime.

```sh
export SOURCE_DATE_EPOCH=1796835719
python scripts/adhoc/check_reproducible_graph_archive_2091.py \
  --canary --scratch "$SCRATCH" "$ORIGINAL_ARCHIVE" "$REPEAT_ARCHIVE"
python scripts/adhoc/check_reproducible_graph_archive_2091.py \
  --scratch "$SCRATCH" --keep "$PRIVATE_OUTPUT" "$ORIGINAL_ARCHIVE" "$REPEAT_ARCHIVE"
```

The scope is one finalized MediaDive source with fixed member contents and scientific provenance. Fresh graph generation, qualification of other producers and whole-build KGX archive admission remain separate. The ordinary writer keeps first-write member verification, atomic installation and the existing metadata policy when no epoch is set. [Reproducibility issue](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2091)
