"""KG-Microbe provenance identifiers for exact material spellings in BacDive."""

from urllib.parse import quote, unquote

PREFIX = "bacdive.material-label"
BASE = "https://kghub.org/kg-microbe/index.html#bacdive.material-label:"


def source_key(label: str) -> str:
    """Encode the original Unicode spelling as a canonical case-sensitive source key."""
    if not isinstance(label, str) or not label:
        raise ValueError("A nonempty literal material label is required")
    return PREFIX + ":" + quote(label, safe="", encoding="utf-8", errors="strict")


def decode_key(key: str) -> str:
    """Recover an exact source spelling and reject all noncanonical representations."""
    if not isinstance(key, str) or not key.startswith(PREFIX + ":"):
        raise ValueError("Expected a BacDive material-label source key")
    label = unquote(key[len(PREFIX) + 1 :], encoding="utf-8", errors="strict")
    if source_key(label) != key:
        raise ValueError("Noncanonical BacDive material-label source key")
    return label


def expand(key: str) -> str:
    """Expand a canonical source key into the project-owned HTTPS fragment IRI."""
    decode_key(key)
    return BASE + key[len(PREFIX) + 1 :]


def contract(iri: str) -> str:
    """Contract an exact project material-label IRI to its canonical source key."""
    if not isinstance(iri, str) or not iri.startswith(BASE):
        raise ValueError("Expected a KG-Microbe BacDive material-label IRI")
    key = PREFIX + ":" + iri[len(BASE) :]
    decode_key(key)
    return key
