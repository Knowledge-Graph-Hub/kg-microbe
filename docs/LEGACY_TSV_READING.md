# Reading preserved January 2026 graph TSVs

Some preserved January 2026 merged graphs contain a Rhea carriage return (CR,
byte `0x0d`) inside an edge field. Their physical edge rows end with line feed
(LF, byte `0x0a`). A reader that recognizes CR as another record boundary can
split one graph edge into two apparent rows. Reading these originals correctly
does not repair them or admit them to the current canonical graph pipeline.

## Identity and observed format

The following identities name preserved downstream files, not newly generated
replacements. The downstream reconciliation records associate the current pair
with build `20260120` by byte identity, and the historical edges with build
`20260117` by sorted `(subject, predicate, object)` digest. **Historical edge
byte identity is not claimed**: their per-merge UUID columns differ.

| Preserved file | SHA-256 | Bytes | Data rows | Embedded-CR data rows |
| --- | --- | ---: | ---: | ---: |
| Current `merged-kg_edges.tsv` | `d13812a436bd0b1c51cfe20c97076912a131f72b2b8e8ca3bb2db15095ab9ebb` | 1,034,256,091 | 6,134,514 | 190,505 |
| Historical `merged-kg_edges.tsv` | `22ba418c21809b67691eac3cf9d394f6c57a6cf336bd52ad3cc1a679b9ce8568` | 1,077,184,974 | 6,369,983 | 425,974 |
| Current `merged-kg_nodes.tsv` | `8b4cda73ca7e9d021a05277863446e13d065b8a1e8e22db58d42600923d595e5` | 209,545,218 | 1,511,670 | 0 |
| Historical `merged-kg_nodes.tsv` | `e7f82ff13d2aa6019208551716179ef8a81ff30a3e1ab83056f2bdde00eba78f` | 209,096,591 | 1,509,390 | 0 |

A read-only scan on 2026-12-01 verified these four file hashes and counts. Every
edge row has 11 TAB-separated fields and ends in LF; every node row has 10
fields and ends in CRLF. All are UTF-8. The scan found none of the additional
control/Unicode separators listed below. Counts exclude the header.

The [downstream reconciliation](https://github.com/CultureBotAI/MicroGrowAgents/issues/435#issuecomment-5248455024)
records the earlier archive comparison. The original January build archives were
not available for a new member-by-member comparison in this check. The current-file upstream byte match and historical
triple match remain the earlier recorded comparisons, not a fresh archive check.
The recorded historical sorted-triple SHA-256 is
`4ad4456be10ab476e49306daf5c90c1f922a687e1e66ac3b597d95fa9085d696`.
The historical nodes are recorded as a subset of `20260117`, missing 28 annotation
property nodes; they are not an identical node release. These dated build labels
are not GitHub release tags in the published release inventory checked on
2026-12-01. Do not substitute an unrelated GitHub release to make a hash match.

## Exact physical-row convention

For these preserved **edge** files:

1. Split records on the single LF byte only. Remove exactly that terminal LF.
2. Decode the remaining bytes as UTF-8 and split fields on literal TAB.
3. Preserve field positions, empty fields and all remaining characters. In
   particular, an embedded CR remains part of its original field.
4. Retain the original file and its SHA-256. This interpretation writes nothing.

The raw edge header includes two distinct cells at one-based positions 6 and 7:
`agent_type` and `agent_type\r` (the latter contains an actual CR, not two printed
characters). Each CR-bearing data row has its CR at the end of the seventh field, before
the next TAB. Both headers and all data rows have 11 fields. The header itself has
one embedded CR, in addition to the data-row counts above.

Do not normalize both column names and then construct a dictionary: removing the
CR makes them collide, so one value can silently replace the other. Keep the two
positional columns until a separately reviewed reconciliation defines how their
values are to be represented.

For these preserved **node** files, remove exactly the terminal CRLF pair after
binary LF iteration. Their CR is a record terminator, not the Rhea defect. This
specific terminator removal must not become a blanket removal of CR from fields.

### Streaming example

The terminator is selected from the verified file format; it is not guessed.
This is a literal physical-row reader for the files above, not a general CSV
parser with quoted multiline fields.

```python
from pathlib import Path


def legacy_tsv_rows(path, *, terminator):
    if terminator not in (b"\n", b"\r\n"):
        raise ValueError("Select the verified LF or CRLF record terminator")
    with Path(path).open("rb") as stream:
        for number, raw in enumerate(stream, 1):  # binary iteration splits only at LF
            if not raw.endswith(terminator):
                raise ValueError(f"Unexpected terminator at physical row {number}")
            body = raw[:-len(terminator)]  # remove exactly one selected terminator
            yield body.decode("utf-8").split("\t")


rows = legacy_tsv_rows("merged-kg_edges.tsv", terminator=b"\n")
header = next(rows)
for fields in rows:
    if len(fields) != len(header):
        raise ValueError("Unexpected physical row width")
    subject, predicate, object_id = fields[1:4]
    # Use positional fields; header[6] and its Rhea values still contain CR.
```

Use `terminator=b"\r\n"` for the pinned node files. Preserve the raw files even
when an analysis chooses a different in-memory representation.

Avoid the following shortcuts:

- `str.splitlines()` recognizes CR, VT (`U+000B`), FF (`U+000C`), FS/GS/RS
  (`U+001C`–`U+001E`), NEL (`U+0085`), line separator (`U+2028`) and paragraph
  separator (`U+2029`) as additional boundaries. They must not become new TSV
  records. Their absence in these four scanned files does not make the shortcut
  a reliable general contract.
- Default text-file iteration uses universal newlines and also splits at CR.
  `newline=""` preserves characters but still recognizes CR as a line boundary.
  Explicit `newline="\n"` restricts text iteration to LF, but does not change a
  parser's separate rules.
- Python's `csv.reader` recognizes CR and LF itself. Passing an LF-only iterator
  does not make raw embedded-CR rows safe for it. Do not assume its writer-side
  `lineterminator` setting changes reader behavior.
- `.strip()`, unrestricted `.rstrip()` and global CR replacement can erase field
  content, empty trailing columns or the distinction between the two headers.

## Producer status and separately identified derivatives

The old Rhea writer used bare `csv.writer`, whose default record terminator is
CRLF. The historical edge header ended with `agent_type`. The January source
lock selected [KGX 2.4.2](https://pypi.org/project/kgx/2.4.2/); its wheel SHA-256
`87875d9a6f5d595ed84c99516abd6a6edf5b8d1f9a2dee493ed4e2d7d2a1e3fd`
was independently checked against that lock and PyPI. In that exact source,
`TsvSource.parse` passes `lineterminator="\n"` to pandas and keeps the resulting
column names. `TsvSink` joins column names and values with TAB and ends records
with LF. This combination retains the former terminal CR as part of the
`agent_type\r` field and moves it into an interior column of the merged schema.
The source trace establishes the mechanism; it is not a replay of the original
January build environment.

The Rhea writer was changed to the LF TSV helpers in
[commit 5f1c4dfe](https://github.com/Knowledge-Graph-Hub/kg-microbe/commit/5f1c4dfe4265959ef30451f98495e680768e70f5)
([PR #1047](https://github.com/Knowledge-Graph-Hub/kg-microbe/pull/1047)). At the
checked master `eea874265c1a08d02aa84ed55f61350b30eb4407`, Rhea uses canonical
headers and `tsv_dict_writer` on `newline=""` handles. The canonical TSV validator
rejects CR and malformed headers, and the canonical KGX sink rejects CR-bearing
values. Merge validation does not silently clean an existing graph. The existing
Rhea producer and schema controls verify those protections. **Fixed in code does
not mean fixed in the preserved January graph bytes.**

A cleaned deposit copy is a separately identified derivative. Preserve the
original hash and location; record the exact transformation, derivative hash,
row/field counts and the decision for the two `agent_type` columns. Removing CR
alone creates duplicate column names, so a cleaned-file reader still needs an
explicit positional or collision-handling contract. Do not replace an original
release, update its old checksum, or describe a derivative as byte-identical.
Downstream candidate preparation, deposit publication and production graph
installation remain separate workflows; this note performs none of them.
