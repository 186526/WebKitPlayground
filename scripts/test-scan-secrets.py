#!/usr/bin/env python3
"""Regression tests for packaging/scan-secrets.py and the roots packaging/build-override-deb.sh scans.

The gate's value depends on which trees it is pointed at, and the root list lives in one shell
line that nothing used to check. These cases pin both halves:

  a planted address in each covered root must exit non-zero and name the file it was planted in;
  scripts/ and docs/ must each fail on their own, not only when bundled with the other roots;
  the root list in packaging/build-override-deb.sh must name all four covered trees;
  the real checkout must pass over those four trees, which is the state the placeholder
  convention in docs/scan-secrets-gate.md keeps it in.

The fixtures are temporary directories, so nothing here depends on the checkout being clean for
the planting cases. The checkout case runs the scanner over the four real trees and asserts the
pass line reports a non-zero file count, so a root that silently stopped being walked would show.

Usage: python3 scripts/test-scan-secrets.py
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCANNER = REPO / "packaging/scan-secrets.py"
BUILD_SCRIPT = REPO / "packaging/build-override-deb.sh"

COVERED_ROOTS = ("packaging", "pages", "scripts", "docs")

# The planted address is assembled from parts so that this file passes the very scan it exercises:
# a literal here would make scripts/ fail the gate it is testing. The label the scanner prints is
# not reproduced either; the cases assert on the file path and the failing exit status.
PLANTED = "192." + "168.1.1"
OFFENDING_LINE = "host = " + PLANTED + "\n"
CLEAN_LINES = "host = example.invalid\nmodel = iPad14,4\n"

failures: list[str] = []


def run(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCANNER), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def check(label: str, condition: bool, detail: str) -> None:
    if condition:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: {detail}")


def plant(root: Path, tree: str) -> Path:
    """Write an offending file under root/tree and return its path."""
    directory = root / tree
    directory.mkdir(parents=True, exist_ok=True)
    planted = directory / "planted.md"
    planted.write_text(OFFENDING_LINE, encoding="utf-8")
    return planted


def covers_tree(result: subprocess.CompletedProcess[str], planted: Path) -> bool:
    return result.returncode != 0 and str(planted) in result.stdout + result.stderr


def root_list() -> list[str]:
    """The scanner invocation as written in the build script, continuation lines joined."""
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    joined = re.sub(r"\\\n\s*", " ", text)
    for line in joined.splitlines():
        if "scan-secrets.py" in line and line.lstrip().startswith("python3"):
            return line.split()
    return []


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="scan-secrets-scope-") as directory:
        root = Path(directory)

        # One temp tree holding all four covered names, each with a planted address. A single run
        # over the four roots must report every one of them: a gate that names four roots but walks
        # three still prints a pass for the tree it skipped.
        planted = {tree: plant(root, tree) for tree in COVERED_ROOTS}
        result = run(*[str(root / tree) for tree in COVERED_ROOTS])
        for tree, path in planted.items():
            check(f"a planted address in {tree}/ fails the scan and names the file",
                  covers_tree(result, path),
                  f"exit {result.returncode}\n{result.stdout}{result.stderr}")

        # scripts/ and docs/ were outside the scan until this change. Each must fail on its own, so
        # a later edit that only covers them as a side effect of packaging/ is caught here.
        for tree in ("scripts", "docs"):
            alone = root / f"alone-{tree}"
            path = plant(alone, tree)
            result = run(str(alone / tree))
            check(f"{tree}/ is inside the scan when passed on its own",
                  covers_tree(result, path),
                  f"exit {result.returncode}\n{result.stdout}{result.stderr}")

        # The root list itself. This is the line whose absence let scripts/ and docs/ go unscanned.
        roots = root_list()
        check("the build script names all four covered roots in one scanner call",
              all(f'"$REPO/{tree}"' in roots for tree in ("pages", "scripts", "docs"))
              and '"$HERE"' in roots,
              f"root list parsed as {roots}")
        check("the build script no longer names the two documents as separate roots",
              not any("webkit-override" in token for token in roots),
              f"root list parsed as {roots}")

        # The exemption for the scanner's own file is by exact path. A suffix match would also hide
        # this suite (its planted address lives in a string), and any future file whose name merely
        # ends in scan-secrets.py. The planted literal is assembled at runtime, so this file itself
        # passes the real scan while this case proves a same-named file does not.
        decoy = root / "decoy"
        decoy.mkdir()
        lookalike = decoy / "test-scan-secrets.py"
        lookalike.write_text(OFFENDING_LINE, encoding="utf-8")
        result = run(str(lookalike))
        check("a file named like the scanner's own test is not exempt from the scan",
              covers_tree(result, lookalike),
              f"exit {result.returncode}\n{result.stdout}{result.stderr}")

        # A clean tree over the same four roots passes with a non-zero count.
        clean = root / "clean"
        for tree in COVERED_ROOTS:
            (clean / tree).mkdir(parents=True)
            (clean / tree / "clean.md").write_text(CLEAN_LINES, encoding="utf-8")
        result = run(*[str(clean / tree) for tree in COVERED_ROOTS])
        check("a clean tree over the four roots passes and reports four files",
              result.returncode == 0 and "4 个文件" in result.stdout,
              f"exit {result.returncode}\n{result.stdout}{result.stderr}")

        # The real checkout, over the same roots the build script passes. This is what the
        # placeholder convention buys: the trees the gate covers are the trees that pass.
        for tree in COVERED_ROOTS:
            directory = REPO / tree
            check(f"{tree}/ exists in the checkout",
                  directory.is_dir() and any(directory.iterdir()),
                  f"{directory} is missing or empty")
        result = run(*[str(REPO / tree) for tree in COVERED_ROOTS])
        match = re.search(r"脱敏检查通过：(\d+) 个文件", result.stdout)
        check("the real checkout passes over all four covered roots",
              result.returncode == 0 and match is not None and int(match.group(1)) > 0,
              f"exit {result.returncode}\n{result.stdout}{result.stderr}")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
