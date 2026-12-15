#!/usr/bin/env python3
"""KB integrity check of the registries: duplicate IDs and dangling references.

Over the registries and every tracked markdown file:
1. No ID (R-/D-/F-/Q-/M-/I-####) is defined twice in its registry.
2. Every ID referenced anywhere in the KB exists in its registry.

Tasks are checked by `kb_tasks.py check` (`make check` runs both). Exit 1 on any error.
"""

import pathlib
import re
import sys

from kb_tasks import ROOT, tracked_markdown

REGISTRIES = {
    "R": ROOT / "registry" / "resources.md",
    "D": ROOT / "registry" / "decisions.md",
    "F": ROOT / "registry" / "findings.md",
    "Q": ROOT / "registry" / "questions.md",
    "M": ROOT / "registry" / "people.md",
    "I": ROOT / "registry" / "ideas.md",
}
ID_RE = re.compile(r"\b([RDFQMI])-(\d{4})\b")
ROW_RE = re.compile(r"^\|\s*([RDFQMI])-(\d{4})\s*\|")
# kb-framework.md uses illustrative IDs (e.g. D-0042) in its examples; templates/ show the
# format with placeholders. Neither holds real references.
SKIP_NAMES = {"kb-framework.md"}
SKIP_DIRS = {"templates"}
# A definition row has the full column set (>=7 pipes); the resources relations table has 5.
MIN_PIPES = 7


def is_skipped(rel: str) -> bool:
    """Whether a note only shows illustrative IDs."""
    parts = pathlib.PurePosixPath(rel).parts
    return parts[-1] in SKIP_NAMES or bool(SKIP_DIRS & set(parts))


def registry_ids(prefix: str, path: pathlib.Path) -> tuple[set[str], list[str]]:
    """The IDs a registry defines, and an error for each one defined twice.

    A KB may go without a registry: a missing file defines no IDs, so any reference to one is
    dangling.
    """
    seen: set[str] = set()
    errors = []
    if not path.exists():
        return seen, errors
    for line in path.read_text(encoding="utf-8").splitlines():
        m = ROW_RE.match(line)
        if not (m and m.group(1) == prefix and line.count("|") >= MIN_PIPES):
            continue
        rid = f"{m.group(1)}-{m.group(2)}"
        if rid in seen:
            errors.append(f"duplicate ID {rid} in {path.relative_to(ROOT)}")
        seen.add(rid)
    return seen, errors


def main() -> int:
    """Print every registry error; 1 if there is any."""
    errors: list[str] = []
    defined: dict[str, set[str]] = {}
    for prefix, path in REGISTRIES.items():
        defined[prefix], duplicates = registry_ids(prefix, path)
        errors += duplicates
    for rel in tracked_markdown():
        if is_skipped(rel):
            continue
        for m in ID_RE.finditer((ROOT / rel).read_text(encoding="utf-8")):
            ref = f"{m.group(1)}-{m.group(2)}"
            if ref not in defined[m.group(1)]:
                errors.append(f"dangling reference {ref} in {rel}")
    for e in sorted(set(errors)):
        print(f"ERROR {e}")
    if errors:
        print(f"\n{len(set(errors))} error(s).")
        return 1
    print("kb-check: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
