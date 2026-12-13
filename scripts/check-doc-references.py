#!/usr/bin/env python3
"""Fail on a repository path a document cites that does not exist.

The documents in docs/ are the record of what was measured on the device, and a citation is the
only thread from a claim back to its evidence. When that thread names a file the repository does
not hold, the claim cannot be checked: docs/webkit-ios16-viability.md and, on a different tree,
docs/safari-injection-plan.md:888-898 were cited by four sentences whose evidence lives nowhere
in this repository's history. `git log --all` on each of them returns no commit.

This script reads every docs/*.md and the root README.md, extracts each repository path citation,
resolves it, and fails on the ones that do not exist. Only these forms count as citations:

  docs/<name>.md     an in-repository document
  scripts/<name>     a repository script, as named in the repository
  tools/<name>       a file under tools/

A path is resolved, not pattern-matched. A citation is read as written from the repository root
first (`./docs/x.md`, `docs/x.md` and `../../docs/x.md` all land on the same file), and when that
misses, from the directory of the document that cites it. The second attempt is what keeps a
document which lives in a subdirectory from turning its own neighbour into a missing file: a
README at `tools/idevice-webkit/` that writes `docs/rewrite-payload.md` means
`tools/idevice-webkit/docs/rewrite-payload.md`, which is a real file. The scan reads docs/*.md and
the root README.md, so that shape reaches this script through its unit test rather than through
the scan; the resolver and the scan are deliberately independent so widening the scan cannot
change how a citation that already resolves is read. A line range or anchor after a citation
(`docs/x.md:888-898`) is not part of the path, and a glob is not a citation, whether it starts
with the wildcard (`scripts/*.sh`) or with a literal prefix (`scripts/test-*.py`): neither names
a file. A path wrapped in markdown emphasis (`**docs/x.md**`, `_docs/x.md_`) or followed by a
footnote marker (`docs/x.md[^1]`) is a citation, because the path itself is complete.

Two kinds of exception exist, and both are declared at the citation rather than listed here:

  - A path under tools/ is cited by its full path, e.g. tools/basebin-persist/README.md. That is
    a real file and needs no exception.

  - A path that is deliberately historical is marked with the marker on the citation line:

        HISTORICAL_PATH_MARKER = "<!-- doc-reference: historical -->"

    docs/ios16-launchdhook-basebin-install-panic.md exists only on
    feat/y2-inner-record-the-launchdhook-panic-outcome and was never merged, and the two documents
    that quote it say so in prose. Marking the citation keeps that statement visible where the
    reader meets it, instead of hiding the exception in this file.

Usage:
  scripts/check-doc-references.py
  scripts/check-doc-references.py --root <repo>       # check another checkout

Regression tests (synthetic documents, no build and no device needed):
  python3 scripts/test-check-doc-references.py
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ("docs/*.md", "README.md")
HISTORICAL_PATH_MARKER = "<!-- doc-reference: historical -->"
# The line range or anchor that follows a citation (docs/x.md:888-898, scripts/y.sh:329-342) is not
# part of the path. The path therefore stops at the first character that cannot appear in one, and
# a match needs a real basename so a bare directory prefix never counts on its own. `_` is a word
# character to `\w` but not part of a path here: in `_docs/gone.md_` it is markdown emphasis, so it
# is kept out of both boundaries and the path inside reads as the citation it is.
#
# A glob is not a citation either, and the character class alone does not settle it: it starts a
# match after any letter prefix, so `scripts/test-*.py` would be read as the truncated path
# `scripts/test-` and `scripts/foo[0-9].py` as `scripts/foo`. A glob metacharacter right after a
# match settles those truncated forms, but not a path wrapped in markdown emphasis: in
# `**docs/gone.md**` and `docs/gone.md[^1]` the metacharacter follows a complete path. A match is
# therefore dropped only when the tail is a glob metacharacter and the match itself does not end
# in a file extension. The tail must be non-empty: at end of file it is "", and "" is a substring
# of every string, so a citation that ends the file with no trailing newline would be dropped
# instead of checked.
GLOB = "*?["
EXTENSION = re.compile(r"\.[A-Za-z0-9]+$")
CITATION = re.compile(
    r"(?<![A-Za-z0-9/.:$-])"
    r"(?:\.\.?/)*"
    r"("
    r"docs/[A-Za-z0-9_.-]+\.md"
    r"|scripts/[A-Za-z0-9_@+][A-Za-z0-9_./@+-]*"
    r"|tools/[A-Za-z0-9_@+][A-Za-z0-9_./@+-]*"
    r")"
    r"(?![A-Za-z0-9/.-])"
)


@dataclass(frozen=True)
class Citation:
    cited: str
    source: str
    line: int
    marked: bool


def document_and_line(text: str, offset: int) -> tuple[int, bool]:
    """Return the 1-based line number at `offset` and whether that line carries the marker."""
    line = text.count("\n", 0, offset) + 1
    lines = text.splitlines()
    return line, HISTORICAL_PATH_MARKER in lines[line - 1]


def citations_in(text: str, source: str) -> list[Citation]:
    found = []
    for match in CITATION.finditer(text):
        tail = text[match.end():match.end() + 1]
        if tail and tail in GLOB and not EXTENSION.search(match.group(1)):
            continue
        line, marked = document_and_line(text, match.start())
        found.append(Citation(match.group(1), source, line, marked))
    return found


def documents(root: Path) -> list[Path]:
    seen: list[Path] = []
    for pattern in SOURCES:
        seen.extend(sorted(root.glob(pattern)))
    return sorted(set(seen))


def resolves(root: Path, citation: Citation) -> bool:
    """Resolve a citation from the repository root, then from the citing document's directory.

    The first attempt covers every document in docs/ and the root README.md, which write their
    paths from the repository root. The second covers a document that lives in a subdirectory and
    names its neighbour as it sees it: a README under tools/idevice-webkit/ that writes
    `docs/rewrite-payload.md` means tools/idevice-webkit/docs/rewrite-payload.md.
    """
    cited = PurePosixPath(citation.cited)
    if (root / cited).exists():
        return True
    return (root / PurePosixPath(citation.source).parent / cited).exists()


def collect(root: Path) -> list[Citation]:
    found: list[Citation] = []
    for document in documents(root):
        found.extend(citations_in(document.read_text(encoding="utf-8"), document.relative_to(root).as_posix()))
    return found


def check(root: Path) -> tuple[list[Citation], list[Citation], list[Citation]]:
    """Return the resolved citations, the missing ones and the marked ones, in that order.

    A marked citation is checked like every other one: the marker says the file is deliberately
    absent, not that the path may be wrong. A marked path that exists is reported so the marker
    gets removed with the sentence that needed it.
    """
    found = collect(root)
    marked = [citation for citation in found if citation.marked]
    resolved = [citation for citation in found if resolves(root, citation) and not citation.marked]
    missing = [citation for citation in found if not resolves(root, citation) and not citation.marked]
    return resolved, missing, marked


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check that every repository path the documents cite exists.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root to check")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        print(f"FAIL: {root} is not a directory", file=sys.stderr)
        return 1
    resolved, missing, marked = check(root)
    total = len(resolved) + len(missing) + len(marked)
    if not resolved and not missing and not marked:
        print(f"FAIL: no citation was found under {root}; the extraction is not reading the documents", file=sys.stderr)
        return 1
    print(f"{root}: {total} citation(s) in {len(documents(root))} document(s)")
    for citation in marked:
        state = "resolves" if resolves(root, citation) else "deliberately absent"
        print(f"NOTE: {citation.source}:{citation.line} cites {citation.cited} [{state}]")
    if missing:
        for citation in missing:
            print(f"FAIL: {citation.source}:{citation.line} cites {citation.cited}, which does not exist",
                  file=sys.stderr)
        print(f"FAIL: {len(missing)} citation(s) name a file this repository does not hold; retarget each one "
              f"to the document that holds the material, or rewrite the sentence to state the conclusion "
              f"without a path. Mark a deliberately historical path with {HISTORICAL_PATH_MARKER} on its line.",
              file=sys.stderr)
        return 1
    resolving = len(resolved) + sum(1 for citation in marked if resolves(root, citation))
    print(f"OK: every cited path resolves ({resolving} of {total}, {len(marked)} marked historical)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
