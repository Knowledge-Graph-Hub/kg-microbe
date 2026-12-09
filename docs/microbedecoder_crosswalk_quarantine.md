# Finite MicrobeDecoder crosswalk quarantine (#1224)

The producer can withhold individually reviewed, authority-contradicted
`NCBI_Taxonomy_ID` and `GOLD_Organism_ID` claims. This is a source-quality
disposition, not a replacement-taxonomy mapping or a rule for inferring traits.
Assembly, IMG, unreviewed and insufficiently supported links retain their
existing behavior. A link that remains in the graph is not thereby certified.

## Reviewed contract

Three canonical files form one reviewed input:

- `mappings/canonical/microbedecoder_crosswalk_quarantine.json`: exact raw CSV
  SHA-256/record count, decision-table filename/hash/count, evidence filename,
  compressed hash, and decoded evidence hash/byte count.
- `microbedecoder_crosswalk_quarantine.tsv`: one rule for each exact record,
  original field and source token, complete raw-record hash, original complete
  field as base64, raw and effective LPSN identifiers, original pre-fold target,
  unchanged predicate/relation/provenance, disposition, witness ID and rationale.
- `microbedecoder_crosswalk_quarantine_evidence.json.gz`: lossless historical
  authority witnesses, with SHA-addressed shared composite values. Decompression
  is bounded by the declared length and a 256 MiB safety ceiling; compressed
  hash, gzip CRC, decoded size and decoded hash are checked before JSON parsing.

The record hash is SHA-256 of the complete `csv.DictReader` record serialized
with sorted keys, compact separators and `ensure_ascii=True`. The raw CSV is
decoded using UTF-8 with `surrogateescape`; this preserves rare non-UTF8 bytes.
Record ordinals count CSV records, not physical lines. There are no wildcard
aliases or namespace-wide deletion instructions.

Each nonempty disposition requires machine-checked saved evidence of an
accepted LPSN chain, an independent explicit BacDive type-strain record and its
LPSN/name/taxid supports, complete active NCBI lineages, original authority edge
provenance, raw taxdump genus/phylum rank rows and retired-ID hops. The target
must disagree with both supporting authorities at both genus and phylum, with
no explicit source/target native-name or synonym agreement. GOLD rules also
retain and validate their original raw organism declaration and explicit taxid
link, native link or fold witness. Original emitted claims remain in evidence.

These are **historical reviewed authority snapshots**, not an assertion that
all current taxonomy releases are identical. File/member hashes identify the
authority snapshots used for review; necessary saved rows, paths and claims
are checked for internal consistency. Runtime does not discover new conflicts,
redo a whole-authority uniqueness search, or silently upgrade the policy from
fresh external taxonomy. A changed raw CSV must receive a newly reviewed pin.
Current accepted-LPSN drift affecting any selected subject also fails preflight.
Authority updates affecting a historical decision require explicit curation.

## Producer and publication lifecycle

The producer reads one immutable consumed raw snapshot. It loads the policy,
table and evidence as consumed inputs, then preflights the **entire** CSV before
opening any graph output. Missing/duplicate headers, ragged records, changed
counts, altered selected records, changed reference cells or effective LPSN
subjects abort. Reordering rows or blanking a selected cell cannot evade review.

During emission a rule matches the original column/token/target **before** GOLD
folding or assembly side effects. It suppresses only that single claim and
does not emit a replacement edge. Every declared rule must dispatch exactly
once. Other edges preserve their existing context and provenance.

`crosswalk_quarantine.tsv` is mandatory, including when an explicitly injected
synthetic test policy has zero rules. It contains the rule/witness IDs, complete
raw source record, full original pre-fold edge row, reversible JSON/base64
versions, original field/token/target, evidence URI/rationale and compressed
and decoded evidence identities. The raw-record JSON preserves source
citations and otherwise unused fields; the original edge JSON preserves all
edge columns. The sidecar is outside the assertion graph and is not another
scientific edge source.

The producer records the report identity after successfully closing it.
Source finalization copies and verifies that original identity before and after
staging and before publication. The completion record includes it in both
`producer_audit_members` and `audit_members`. Repeat finalization and merge
admission enforce current registered required-sidecar declarations; deleting
the sidecar or deleting its receipt entries does not bypass this contract.
Consumed input guards continue through source finalization and merge admission.

## Hermetic tests

Tests inject an ordinary policy with `crosswalk_quarantine_policy=Path(...)`.
`tests.microbedecoder_quarantine_fixtures.write_fixture_quarantine_policy` creates
a hash-bound policy for a specific tiny fixture; it is not a runtime bypass.
The producer never invents an empty policy when files or evidence are missing.
`canonical_names=True` writes the canonical three filenames, including gzip,
for isolated finalization/fingerprint tests.

Focused coverage is in `test_microbedecoder_crosswalk_quarantine.py`,
`test_microbedecoder_crosswalk_witnesses.py`,
`test_microbedecoder_crosswalk_quarantine_emission.py`, and
`test_producer_audit_lifecycle.py`. New production acceptance still requires a
fresh producer run, finalization, guarded merge, and graph/model/path reviews;
passing these hermetic tests does not certify an existing release artifact.

## Four assembly-corroborated source joins

For two native records, the September admission inventory held the NCBI and GOLD tokens at its LPSN status check. The GSS terminal says “correct name, recommended for medical use”. The independently identified assemblies establish a different genus from the NCBI and GOLD targets on both records. The producer now consumes a separate hash-bound four-occurrence evidence file and uses the existing pre-fold quarantine, including its original-claim audit and exactly-once dispatch check. The original 10,066 decision and witness files retain their original bytes. [Source issue and assembly accessions](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2109)

| Native record | Strain and reported assembly | Original September occurrences withheld |
| --- | --- | --- |
| 19969 | JW 200, GCA_000192295.2 | 7,773,542 (NCBI) and 7,773,543 (GOLD folded to the same NCBI taxid) |
| 19976 | SR4, GCF_000262445.1 | 7,773,541 (NCBI) and 7,773,544 (GOLD) |

The evidence file contains four eligible September occurrence IDs, exact row digests, the finalized producer rows, and the two original NCBI report digests with paired accession versions. On M1 the original-release audit can be reproduced with the EdgeMech environment's maintained occurrence ID function. Run one JW 200 case before checking both.

```sh
python scripts/adhoc/audit_two_microbedecoder_ncbi_source_rows_20261209.py \
  --data "$KG_DATA" --scope "$EDGE_ELIGIBILITY" \
  --jw200-report "$JW200_NCBI_JSON" --sr4-report "$SR4_NCBI_JSON" --phase canary
```

Use `--phase both` to recreate the complete reviewed evidence file. The KG-Microbe environment can separately run `scripts/adhoc/replay_assembly_crosswalk_quarantine_2109.py --data "$KG_DATA" --phase canary --arm candidate`, then `--phase neighbors`. This samples the native crosswalk emitter after complete input preflight. The original September graph still contains these four links. Verifying a successor graph requires a new release artifact.

## Four additional assembly-supported corrections

The frozen September CSV assigns an NCBI taxid and a GOLD organism from a different genus to each of four identified strains. The original GOLD declarations independently match the erroneous taxids. The producer withholds only the two literal source fields of each named record. It retains the source rows, the original GOLD declarations and the four directional assembly-to-taxon assertions. The previously reviewed rules retain their original evidence hashes. [Occurrence and bibliographic evidence](https://github.com/CultureBotAI/EdgeMech/issues/470)

| Native record | Assembly of the identified strain | September numeric / GOLD occurrence | GOLD organism |
| ---: | --- | --- | --- |
| 15,348 | GCF_014654535.1 | 7,682,711 / 7,682,712 | Go0009442 |
| 15,362 | GCF_039539845.1 | 7,750,708 / 7,750,709 | Go0001315 |
| 20,503 | GCF_014284275.1 | 7,961,830 / 7,961,831 | Go0014597 |
| 20,527 | GCF_014636315.1 | 7,779,193 / 7,779,194 | Go0022704 |

September occurrence 7,750,709 carries the folded taxid 707183 and the original object `gold:Go0001315`. Its neighboring direct numeric occurrence has an empty original object. The candidate quarantines those sources separately before identifier folding.

Use the EdgeMech environment to reproduce the curated file with `scripts/adhoc/audit_four_native_taxonomy_crosswalks_20261209.py`. Supply the original CSV, GSS, pinned September and GOLD projections and the original NCBI Datasets JSON reports in the table order. Run `--phase canary` with only the first report, reopen its output and verify the two original occurrences and assembly. Then run `--phase four` with all four reports and compare the output with `mappings/canonical/microbedecoder_four_source_crosswalk_reviews.json`.

To compare the actual pre-fold producers, use the launcher from this change for all three runs. Set `MASTER` to a clean checkout of `eea874265`, `PR2111` to the reviewed predecessor `ea26eb780`, and `CANDIDATE` to this correction. Use a KG-Microbe interpreter with the locked dependencies and set `OUT` to a new private directory. Each arm records the original policy hashes and the exact supplementary bytes passed to the guard. The new supplementary digest appears only in the corrected arm. A subsequent published graph requires its own release verification.

```bash
set -euC
umask 077
mkdir -m 700 "$OUT"
launcher="$CANDIDATE/scripts/adhoc/replay_assembly_crosswalk_quarantine_2109.py"
for arm in default-master reviewed-2109 reviewed-four; do
  case "$arm" in
    default-master) checkout="$MASTER" ;;
    reviewed-2109) checkout="$PR2111" ;;
    reviewed-four) checkout="$CANDIDATE" ;;
  esac
  for phase in four-source-canary four-source-controls; do
    PYTHONPATH="$checkout" "$KG_PYTHON" "$launcher" --data "$KG_DATA" \
      --arm "$arm" --phase "$phase" > "$OUT/$arm-$phase.json"
    jq -e --arg arm "$arm" --arg phase "$phase" '
      .arm == $arm and .phase == $phase and
      ((.records | length) == (if $phase=="four-source-canary" then 1 else 9 end)) and
      (.records["15348"].claims | any(.subject=="ncbi.assembly:GCF_014654535.1" and .predicate=="biolink:in_taxon")) and
      ((.records["15348"].refused | map(.source_column) | sort) ==
        (if $arm=="reviewed-four" then ["GOLD_Organism_ID","NCBI_Taxonomy_ID"] else [] end))
    ' "$OUT/$arm-$phase.json" >/dev/null
  done
done
```
