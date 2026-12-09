"""
Extract native identity fields from a retained BacDive array for #2023 (2026-12-09).

Input: bacdive_strains.json. Output: one scoped JSON fixture to standard output.
"""

import argparse
import json
from pathlib import Path

import ijson


def main():
    """Require one explicit BacDive ID and preserve its literal identity fields."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    args = parser.parse_args()
    with args.raw.open("rb") as stream:
        matches = [r for r in ijson.items(stream, "item") if str(r["General"].get("BacDive-ID")) == "140893"]
    if len(matches) != 1:
        raise ValueError(f"Expected one BacDive 140893 record, found {len(matches)}")
    record = matches[0]
    fields = {
        "General": ("BacDive-ID", "NCBI tax id", "strain history"),
        "Name and taxonomic classification": ("strain designation", "species"),
        "External links": ("culture collection no.",),
    }
    result = {section: {key: record[section][key] for key in keys} for section, keys in fields.items()}
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
