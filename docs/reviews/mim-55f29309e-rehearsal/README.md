# Reproduce the MIM 55f29309e mapping candidate

This draft rehearsal branch selects MIM
`55f29309edbf171d7c8c47bb3bb63c5689473a36` through the existing **opt-in,
candidate-only** successor importer. It is based on KGM
`a91475679b95cfaf73927b28279b761a078320b8` ([#2156](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/2156)),
the exact consumer used in the 11 December rehearsal. The production pin,
vendored supported mappings and baseline unified mappings are unchanged.

The preceding successor pin selected `783620bb`; its history remains in the
parent commit. The new pin changes only the source commit/archive URL/archive
hash and successful upstream run URL. The scientific manifest and all three
partition hashes are identical. The branch is deliberately dependent on the
tested consumer stack, rather than claiming the same result on current master.

## Available upstream artifacts

- [Public producer draft #1999](https://github.com/CultureBotAI/MediaIngredientMech/pull/1999)
- [Successful run 48717614463](https://github.com/CultureBotAI/MediaIngredientMech/actions/runs/48717614463)
- [Hosted artifact 16488896805](https://github.com/CultureBotAI/MediaIngredientMech/actions/runs/48717614463/artifacts/16488896805),
  `mim-reviewed-sssom-package`; recorded expiry 11 March 2027.
- [Source archive](https://codeload.github.com/CultureBotAI/MediaIngredientMech/tar.gz/55f29309edbf171d7c8c47bb3bb63c5689473a36)

These are different objects:

| Object | SHA-256 |
| --- | --- |
| Git source tarball | `c2d80ac150ea1f002b330a5ae4d1392fd6982a4e810b61a9a144ce1082dedc26` |
| Hosted artifact ZIP | `d0e20a58dd7da22ad03439485b36e54bbb24f8f92b4395de63955a98061e009a` |
| Hosted inner release tarball | `0b5c821693d8428688a6bccbb5cdc9d1076f801923641a199a5864c73bcb8e75` |
| Earlier locally packed release tarball | `a600c9cc5104a6d22821bde9b13ec4ec2c4febfdade9818b00bfb76cf7e6596a` |

The earlier local package and hosted package have byte-identical supported,
withheld, dispositions, manifest, ID-migration and data-license payloads. Their
packaging and README differ. A package tarball must never be substituted for
the separately authenticated Git source archive.

## Download

From this branch in an isolated checkout, use an unused directory. GitHub CLI
authentication may be needed for the Actions artifact. Preserve the downloaded
archive if long-term replay is needed; an expired artifact is not a reason to
substitute a newer run silently.

```bash
(
set -euo pipefail
df -h .
test "$(df -k . | awk 'NR==2 {print $4}')" -ge 15728640
mkdir -p data
mkdir data/mim55-review
gh api repos/CultureBotAI/MediaIngredientMech/actions/artifacts/16488896805/zip \
  > data/mim55-review/producer.zip
curl --fail --location \
  https://codeload.github.com/CultureBotAI/MediaIngredientMech/tar.gz/55f29309edbf171d7c8c47bb3bb63c5689473a36 \
  --output data/mim55-review/source.tar.gz
shasum -a 256 -c <<'SUMS'
d0e20a58dd7da22ad03439485b36e54bbb24f8f92b4395de63955a98061e009a  data/mim55-review/producer.zip
c2d80ac150ea1f002b330a5ae4d1392fd6982a4e810b61a9a144ce1082dedc26  data/mim55-review/source.tar.gz
SUMS
unzip -q data/mim55-review/producer.zip -d data/mim55-review/package
(cd data/mim55-review/package && shasum -a 256 -c SHA256SUMS && \
  shasum -a 256 -c mim-reviewed-sssom.tar.gz.sha256)
)
```

The importer reads and validates the source archive without executing its code.
The source recipe's Python 3.13 is the MIM producer runtime; it is not KGM's
runtime. The retained KGM replay used CPython 3.11.5 on macOS arm64.

## Exact consumer and scientific inputs

[consumer-context.json](consumer-context.json) records all 186 native-fingerprinted
code/configuration members and the observed installed distributions. These
members are unchanged from the tested consumer. The shell helper is outside
that native `.py`/`.json`/`.yaml` fingerprint set and does not change the importer.
The preflight uses the same native builder imports before collecting environment
metadata. It refuses a different code set, environment, input or production pin.

[scientific-inputs.json](scientific-inputs.json) binds thirteen original inputs:
nine ontology authority tables, three mapping inputs and the baseline unified
SSSOM. Paths starting with `data/` are relative to the explicitly selected data
root; other paths are relative to this checkout. This packet publishes hashes,
not those scientific tables or private row evidence. Exact replay requires the
retained authority snapshots matching these hashes. The public producer download
alone is insufficient to reproduce the recorded KGM counts. Fresh ontology
downloads or another mapping baseline require their own candidate evidence.

Set `KGM_PYTHON` to the matching KGM interpreter and `KGM_DATA` to those retained
authority inputs; neither is supplied by an unrelated sibling checkout.

```bash
(
set -euo pipefail
export KGM_PYTHON=/path/to/matching/kgm/environment/bin/python
export KGM_DATA=/path/to/verified/authority-snapshot
bash scripts/adhoc/check_mim55_rehearsal.sh check "$KGM_DATA"
df -h .
test "$(df -k . | awk 'NR==2 {print $4}')" -ge 15728640
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. "$KGM_PYTHON" -m scripts.refresh_reviewed_mim \
  --release-pin mappings/mim_reviewed_successor.json \
  --release-directory data/mim55-review/package \
  --source-archive data/mim55-review/source.tar.gz \
  --data-root "$KGM_DATA" \
  --output-directory data/mim55-review/candidate
bash scripts/adhoc/check_mim55_rehearsal.sh compare data/mim55-review/candidate/report.json
)
```

The candidate output path must not already exist. The native importer rechecks
the actual input and code bytes and emits `CANDIDATE_REQUIRES_REVIEW`.

## Retained result and limits

[original-result.json](original-result.json) contains the native rehearsal's
counts and output hashes, without local paths or row payloads. Its public
metadata was selected by the committed helper's `snapshot` mode from the actual
native report and independently retained thirteen-input digest list. The helper
checks their agreement before writing new evidence files.

| Measure | Rows |
| --- | ---: |
| Baseline | 591,914 |
| Preserved | 543,427 |
| Rebuilt | 48,172 |
| Candidate | 591,599 |
| Historical quarantine | 48,487 |
| Native supported exact / broader | 8,310 / 2 |
| Native withheld | 1,308 |

Fourteen historical lexical entities were not reconstructed. The original
held-pair audit found none of the 1,308 held pairs in the candidate and found
32 pairs affecting 31 owners in the historical quarantine; that audit is not
new source-to-material acceptance. Default mappings remain untouched.

Whole-source transform replay, complete ingredient endpoint coverage, final
archive/model checks and any production promotion remain separate, including
[#1985](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/1985).
A successful mapping replay does not certify the KG or authorize publication.

## Review and validation

The [fresh hosted-package replay](hosted-replay-check.json) on this branch matched the original candidate
and quarantine SHA-256 values, all thirteen inputs and the complete consumer
context. The 97 focused successor, immutable-pin and CLI tests passed.

The local repository gate and hosted CI both stopped at inherited Ruff F402 in
`scripts/mim_conservative_refresh.py:575`, before full pytest ran
([#2189](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2189)). This is
not a passing final gate. Fix that consumer file on the maintained integration
branch and regenerate its changed-code evidence; this rehearsal preserves the
exact earlier consumer bytes.

Adversarial findings [#2190](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2190)
and [#2191](https://github.com/Knowledge-Graph-Hub/kg-microbe/issues/2191) are
addressed here: each command block stops on failure and enforces the disk floor,
and preflight validates the complete native pin against the retained result.
`scripts/adhoc/verify_mim55_review.sh` passed the pin-mutation and command-stop
regressions using the same `KGM_PYTHON` and `KGM_DATA` variables. Run that helper
only in an owned, idle checkout: it temporarily changes the successor pin and
restores its original bytes in a `finally` block.
