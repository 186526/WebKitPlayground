#!/usr/bin/env python3
"""Regression tests for packaging/validate-pages.py and its call in packaging/publish-pages.sh.

The published site reads two data files: pages/catalog.json and pages/macos-availability.json.
pages/index.html fetches the second one with a .catch that substitutes {releases: {}} on any
failure, so a missing or malformed file used to publish a site whose macOS column is empty and
whose page reports no error. These cases pin the gate that now stands between the two files and
the gh-pages commit:

  the real checkout passes and the pass line carries the documented counts, so a pass over an
  empty or truncated tree cannot be mistaken for a pass over the site data;
  a planted missing probe key, an unknown feature id, a bad release key and a macOS name absent
  from its own quote each exit 1 naming the file that holds the violation;
  publish-pages.sh names macos-availability.json among its required files and calls the
  validator before it builds the tree: with the file deleted, and with a catalog.json that
  violates a criterion, the script exits 1 and no commit object exists in the repository
  afterwards, so a bad data file cannot reach gh-pages.

Every planted case copies pages/ into a temporary directory and mutates the copy, so the checkout
is never written and the cases do not depend on it being clean. The publish cases copy the two
packaging scripts and pages/ into a temporary git repository, because publish-pages.sh resolves
the pages directory from its own location.

Usage: python3 scripts/test-validate-pages.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VALIDATOR = REPO / "packaging/validate-pages.py"
PUBLISH = REPO / "packaging/publish-pages.sh"
PAGES = REPO / "pages"

PROBE_COUNT = 63
TABLE_COUNT = 51
RELEASE_COUNT = 23

failures: list[str] = []


def check(label: str, condition: bool, detail: str) -> None:
    if condition:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: {detail}")


def validate(pages: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(VALIDATOR), str(pages)],
        capture_output=True,
        text=True,
        check=False,
    )


def planted_pages(work: Path) -> Path:
    """A copy of pages/ that a case may mutate without touching the checkout."""
    copy = work / "pages"
    shutil.copytree(PAGES, copy)
    return copy


def rewrite(path: Path, mutate) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    mutate(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def rejected(label: str, mutate, filename: str) -> None:
    """Run the validator over a mutated copy and require exit 1 naming filename."""
    with tempfile.TemporaryDirectory() as work:
        pages = planted_pages(Path(work))
        target = pages / filename
        rewrite(target, mutate)
        result = validate(pages)
    combined = result.stdout + result.stderr
    check(f"{label} exits 1", result.returncode == 1,
          f"exit {result.returncode}\n{combined}")
    check(f"{label} names {filename}", str(pages / filename) in combined,
          f"{filename} missing from\n{combined}")


def publish_repo(work: Path) -> Path:
    """A temporary git repository holding the two scripts and pages/."""
    root = work / "repo"
    (root / "packaging").mkdir(parents=True)
    shutil.copy2(VALIDATOR, root / "packaging/validate-pages.py")
    shutil.copy2(PUBLISH, root / "packaging/publish-pages.sh")
    shutil.copytree(PAGES, root / "pages")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    return root


def run_publish(root: Path) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment.update({
        "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
    })
    return subprocess.run(
        ["bash", str(root / "packaging/publish-pages.sh")],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )


def commits_in(root: Path) -> list[str]:
    """分号字段让类型独立成列，行尾不再带 size，因此只能按第二列筛 commit。"""
    listing = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch-all-objects",
         "--batch-check=%(objectname) %(objecttype)"],
        capture_output=True, text=True, check=True,
    ).stdout
    return [line.split(" ")[0] for line in listing.splitlines() if line.split(" ")[1:] == ["commit"]]


def objects_in(root: Path) -> set[str]:
    listing = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch-all-objects",
         "--batch-check=%(objectname) %(objecttype)"],
        capture_output=True, text=True, check=True,
    ).stdout
    return {line.split(" ")[0] for line in listing.splitlines() if line.strip()}


def publish_success_case() -> None:
    """一次成功的 dry run 恰好留下一个新提交对象，否则下面的零提交断言是空断言。"""
    with tempfile.TemporaryDirectory() as work:
        root = publish_repo(Path(work))
        before = objects_in(root)
        result = run_publish(root)
        after = objects_in(root)
        commits = commits_in(root)
    check("publish success exits 0", result.returncode == 0,
          f"exit {result.returncode}\n{result.stdout}{result.stderr}")
    check("publish success creates exactly one commit object", len(commits) == 1,
          f"commit objects: {commits}")
    check("publish success writes that commit object", all(c in after - before for c in commits),
          f"new objects: {sorted(after - before)} commits: {commits}")


def publish_case(label: str, mutate=None, remove: str | None = None) -> None:
    """Mutate or delete a data file in a temporary repository, then run publish-pages.sh."""
    with tempfile.TemporaryDirectory() as work:
        root = publish_repo(Path(work))
        if mutate is not None:
            rewrite(root / "pages" / "catalog.json", mutate)
        if remove is not None:
            (root / "pages" / remove).unlink()
        result = run_publish(root)
        commits = commits_in(root)
    combined = result.stdout + result.stderr
    check(f"publish {label} exits 1", result.returncode == 1,
          f"exit {result.returncode}\n{combined}")
    check(f"publish {label} creates no commit", not commits,
          f"commit objects: {commits}")
    if remove is not None:
        check(f"publish {label} names {remove}", remove in combined,
              f"{remove} missing from\n{combined}")


def main() -> int:
    # The real checkout passes, and the pass line states the counts the documents give.
    result = validate(PAGES)
    check("real checkout passes", result.returncode == 0,
          f"exit {result.returncode}\n{result.stdout}{result.stderr}")
    for fragment in (f"{PROBE_COUNT} 条", f"{TABLE_COUNT} 行", f"{RELEASE_COUNT} 个键"):
        check(f"real checkout reports {fragment}", fragment in result.stdout, result.stdout)

    # Each criterion is pinned in both directions: the real file passes above, and one violation
    # below exits 1 naming the file that holds it.
    def drop_probe(data):
        probe_id = data["probes"][0]["id"]
        for row in data["safari"]:
            del row["features"][probe_id]

    rejected("a missing probe key", drop_probe, "catalog.json")

    def add_unknown_feature(data):
        data["safariIos"][0]["features"]["notAProbe"] = True

    rejected("an unknown feature id", add_unknown_feature, "catalog.json")

    with tempfile.TemporaryDirectory() as work:
        pages = planted_pages(Path(work))
        (pages / "catalog.json").write_text("{not json", encoding="utf-8")
        result = validate(pages)
    check("malformed JSON exits 1", result.returncode == 1,
          f"exit {result.returncode}\n{result.stdout}{result.stderr}")
    check("malformed JSON names catalog.json", str(Path(work) / "pages/catalog.json") in result.stdout + result.stderr,
          result.stdout + result.stderr)

    # load() must reject a value that parses but is not the mapping each file is built on, on the
    # same file-naming path as every other violation, instead of raising AttributeError from .get.
    for label, filename, text in (
        ("a JSON list at the top level", "catalog.json", "[]"),
        ("a JSON null at the top level", "macos-availability.json", "null"),
    ):
        with tempfile.TemporaryDirectory() as work:
            pages = planted_pages(Path(work))
            (pages / filename).write_text(text, encoding="utf-8")
            result = validate(pages)
        combined = result.stdout + result.stderr
        check(f"{label} exits 1", result.returncode == 1,
              f"exit {result.returncode}\n{combined}")
        check(f"{label} names {filename}", str(pages / filename) in combined, combined)
        check(f"{label} prints no traceback", "Traceback" not in combined, combined)

    # A probe id that is itself a list is unhashable, so the uniqueness test must not run before the
    # type test, or the process dies inside set() instead of naming the file.
    def list_probe_id(data):
        data["probes"][0]["id"] = ["x"]

    rejected("a probe id that is a list", list_probe_id, "catalog.json")

    with tempfile.TemporaryDirectory() as work:
        pages = planted_pages(Path(work))
        rewrite(pages / "catalog.json", list_probe_id)
        result = validate(pages)
    check("a probe id that is a list names the probe position", "第 1 条" in result.stdout,
          result.stdout + result.stderr)

    # Row versions carry the same set() shape: a list version is unhashable, and a numeric version
    # would sort and match as if it were a string, so both have to be refused before uniqueness.
    def list_version(data):
        data["safariIos"][2]["version"] = ["15"]

    rejected("a version that is a list", list_version, "catalog.json")

    with tempfile.TemporaryDirectory() as work:
        pages = planted_pages(Path(work))
        rewrite(pages / "catalog.json", list_version)
        result = validate(pages)
    check("a version that is a list names the row", "第 3 行" in result.stdout,
          result.stdout + result.stderr)

    def numeric_version(data):
        data["safari"][4]["version"] = 15.0

    rejected("a numeric version", numeric_version, "catalog.json")

    with tempfile.TemporaryDirectory() as work:
        pages = planted_pages(Path(work))
        rewrite(pages / "catalog.json", numeric_version)
        result = validate(pages)
    check("a numeric version names the row", "第 5 行" in result.stdout,
          result.stdout + result.stderr)

    # A successful dry run must leave exactly one commit object. Without this, commits_in() could
    # return [] for a real commit and both 'creates no commit' checks below would pass vacuously.
    publish_success_case()

    def bad_release_key(data):
        first = next(iter(data["releases"]))
        data["releases"]["99.9"] = data["releases"].pop(first)

    rejected("a release key absent from catalog.json", bad_release_key, "macos-availability.json")

    def misquoted_name(data):
        first = next(iter(data["releases"]))
        data["releases"][first]["macos"] = ["macOS Absent"]

    rejected("a macOS name absent from its own quote", misquoted_name, "macos-availability.json")

    # publish-pages.sh must require macos-availability.json and must call the validator before it
    # builds the tree, or the two files above would only be checked when a human ran them by hand.
    script = PUBLISH.read_text(encoding="utf-8")
    check("publish-pages.sh requires macos-availability.json",
          '-f "$PAGES/macos-availability.json"' in script, script)
    check("publish-pages.sh calls the validator", "validate-pages.py" in script, script)

    publish_case("with macos-availability.json missing", remove="macos-availability.json")
    publish_case("with a catalog.json that lacks a probe key", mutate=drop_probe)

    if failures:
        print()
        for failure in failures:
            print(f"FAIL {failure}")
        print(f"失败 {len(failures)} 项")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
