#!/usr/bin/env python3
"""Regression tests for scripts/check-workflow-anchors.py.

Every case copies the registered documents and the real workflow into a temporary checkout, so the
manifest is exercised against the text it ships with and each mutation is applied to a copy. Only the
registered documents are copied, so a stale cross-reference in another document of the real docs/
tree cannot fail a case whose mutation is somewhere else; the cases that need a cross-reference write
both the citing and the cited document themselves. The cases pin the behaviours the checker needs and
the scope it must not exceed:

  clean        the registered documents as committed pass, so the cases below fail for their mutation
               alone;
  commented    a construct whose only line is commented out is gone, not registered — a gate disabled
               by a leading ``#`` must not keep resolving;
  benign       a comment that quotes a registered construct adds no match, so a note written above a
               gate does not turn into an ambiguity finding;
  renamed      a step title the manifest lists and the workflow no longer carries fails;
  numbered     a line number or a step position written into a registration section fails, while the
               same text outside the sections is not the section scans' subject;
  totals       an absolute step or run-block total fails outside every registration section, in any
               document under docs/ and in the README, and a total whose clause names a past run id or
               a past commit/tip is exempt there. A registration section keeps its own stricter rule:
               any total fails, dated or not. The two scans split the lines of a document, so one
               total yields exactly one finding, and the finding count is asserted rather than the
               wording. Both directions are pinned: an undated total inside a section and one outside
               it each report one finding naming their owner, a dated reading passes outside a section
               and fails inside one, a bare 7-digit number or an 8-digit date does not date anything
               while a real tip does, and an ordinal stays with the position scan;
  unnamed      a step with neither ``name`` nor ``uses`` is a legal step element, so the line scanner
               must count it and the parsed YAML must still agree;
  citations    a full-path ``.github/workflows/build-webkit.yml:NNN`` or ``README.md:NNN`` citation
               anywhere in docs/ is resolved against the file it names: the range must exist, be
               non-blank, and hold a code span the citing clause quotes. The lookup reads the range's
               first line only, and a patch-table row whose first cell is the patch name is read by
               that cell, so a one-line shift above a cited row fails instead of resolving against
               the neighbour that moved into the range. A citation written directly after a Han
               character is still a citation. The mutation cases run on a document and a README the
               suite writes itself, so a docs edit cannot leave them editing nothing; the real tree
               is also checked, and it must report a citation exactly when docs/ still carries one;
  doclines     a ``docs/<file>.md:NNN`` citation is resolved against that document under docs/ by
               basename: the range must exist and be non-blank, and once the citing clause carries a
               code span, the span must appear on the range's first line. A cross-referencing clause
               that quotes nothing is accepted on bounds and blank lines alone, because it points at
               a passage rather than quoting it, and that is the shape most of docs/ takes. Both
               directions are pinned: the same wrong number fails under both shapes, a span off the
               first line fails, a path-like span is skipped, and a citation of a document docs/
               does not hold fails rather than resolving to nothing;
  workflows    a citation of a workflow the manifest does not describe is resolved against that
               file, by its path from the root or by its bare file name: the range must exist and
               open where its scope says, and the quoted span must appear somewhere in it, because
               such a citation names a step or a line inside one. A range holding a ``^      - ``
               boundary must open on one — that is what a deleted line above the step breaks — while
               a run-block range only has to open on code, and a comment-only opening always fails.
               An out-of-bounds bare-name citation fails naming the resolved path, and a citation
               naming a workflow the checkout does not hold fails naming it;
  sources      a ``patches/<name>.patch``, ``dopamine-basebin/<name>.patch`` or a file under
               ``scripts/``, ``tools/`` or ``packaging/`` citation in docs/ or the README is resolved
               against that file at the root: it must exist, the number or range must be in bounds, and
               a range must cover one non-blank line. The landing line is not required to hold code and
               no quoted span is required, because a document may describe a patch's own comment on
               purpose. Both a patch and a script are pinned in both directions, and so is a tool and a
               packaging file, whose nested paths are the shape docs/ cites: a stale tools/ line fails,
               a valid one passes, and a packaging/ citation is read at all. A ``..`` segment inside a
               matched key is refused with a finding rather than resolved above the checkout or
               silently skipped, and the refusal is pinned through both a ``tools/`` and a
               ``packaging/`` spelling. A blank single line and a blank range fail, a missing file
               fails naming it, and a ``../``-prefixed citation is skipped rather than failed, since it
               names the outer repository this checkout does not hold;
  registered   the three sections M146 added to the manifest each name their constructs by text, so
               deleting one construct from the workflow fails the registration that names it, and
               deleting the cite from the section fails the other way. One construct per document is
               pinned, which is enough to prove the section is read at all;
  family       a heading in the registration family — 工作流里的注册, 工作流的注册位置, 工作流接入点,
               工作流在N个点注册, 工作流中的N个注册点, 工作流的注册方式, 工作流的两个判定条件 — files a
               Registration, or the section it opens is read by nothing. A fixture document carrying
               such a heading with no entry fails, the real tree must pass, and a neighbouring heading
               of the same document shape (「没有执行的部分」) is left alone so the family stays narrow.

Usage: python3 scripts/test-check-workflow-anchors.py
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-workflow-anchors.py"
REPO_ROOT = SCRIPT.parent.parent
WORKFLOW = ".github/workflows/build-webkit.yml"
README = "README.md"
LIQUID_GLASS_DOC = "docs/ios16-liquid-glass-deployment-gate.md"
LIQUID_GLASS_SECTION = "## 8. 工作流里的注册"
LIQUID_GLASS_STEP = "Check the Liquid Glass scroll-pocket API is behind a 26.0 deployment target"
BOOTSTRAP_DOC = "docs/ios16-bootstrap-contract.md"
CGALPHAGATE_DOC = "docs/ios16-cgalphagate-deployment-gates.md"
IMAGEIO_HDR_DOC = "docs/ios16-imageio-hdr-surface-gate.md"
NSURL_ENCODING_DOC = "docs/ios16-nsurl-encoding-invalid-characters-gate.md"

# The ten citations M114 rewrote. docs/ on this tip carries none of them, so the real-tree case below
# requires a clean exit; if one of these tokens reappears in docs/, the case requires it to be reported
# again. The list is the known-stale contract for the tree, not a permanent exemption.
STALE_CITATIONS = (
    ".github/workflows/build-webkit.yml:905-907",
    ".github/workflows/build-webkit.yml:1712",
    ".github/workflows/build-webkit.yml:631",
    ".github/workflows/build-webkit.yml:86",
    ".github/workflows/build-webkit.yml:109",
    ".github/workflows/build-webkit.yml:1151-1152",
    ".github/workflows/build-webkit.yml:1847",
    ".github/workflows/build-webkit.yml:632",
    ".github/workflows/build-webkit.yml:1183-1199",
    ".github/workflows/build-webkit.yml:736-750",
)

failures: list[str] = []


def cited_once(token: str, text: str) -> bool:
    """Whether ``text`` carries ``token`` as a whole citation, so ``:86`` does not match ``:865``."""
    return re.search(re.escape(token) + r"(?![\d-])", text) is not None


def checker():
    """The checker module, loaded once so a case can read its patterns and document reader.

    The module is registered in ``sys.modules`` before it executes because it declares a frozen
    dataclass, and that decorator resolves the class's module by name at import time.
    """
    spec = importlib.util.spec_from_file_location("check_workflow_anchors", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def registered_docs() -> list[str]:
    """The documents the section scans read, taken from the checker so the two cannot disagree."""
    return [doc for doc, _ in checker().SECTIONS]


# The document a docs-cross-reference fixture cites, and the line it cites. Line 3 is a heading and
# line 2 is blank, so a citation of either is rejected; the passage opens on line 4, so an inserted
# line above it moves the span the citing clause quotes onto the wrong line.
DOC_TARGET = "docs/docline-target-fixture.md"
DOC_TARGET_BODY = """# 目标文档

## 一段被引用的正文
前半句写着 `anchor-symbol`，后半句在下一行继续。
第二行也属于这一段，没有别的符号。
"""

# The citing documents. The span form quotes ``anchor-symbol``, which sits on the first line of the
# range when the number is right; the spanning form carries no code span at all, which is the shape
# most cross-references take: it points at a passage without quoting it.
# A patch and a script the suite writes itself, plus the sentences that cite them. The patch is six
# lines and line 5 is blank, so a range that reaches it still passes (one non-blank line is enough)
# while a range of line 5 alone fails. The script is four lines and line 3 is blank, which is the
# shape a range of ``:3`` takes when an edit leaves the cited code two lines lower.
#
# A tool and a packaging file are cited by their nested paths, the shape docs/ uses for a source file
# under ``tools/<tool>/src/``. The tool is five lines and its comment opens on line 3, so a citation
# that opens on line 1 — the ``#include`` the doc meant to skip — is in bounds but the wrong line,
# which is the mistake ``claim_images.c:6-52`` made in the real doc. The packaging file is five lines
# and line 3 is blank, so a range that reaches it still passes while a citation of line 3 alone fails.
SOURCE_TOOL = "tools/idevice-webkit/src/tool-citation-fixture.c"
SOURCE_TOOL_BODY = """#include "tool-citation-fixture.h"

/* The comment the document cites.
   It opens on line 3, not line 1. */
int tool_fixture_symbol;
"""

SOURCE_PACKAGING = "packaging/override/fixture.plist"
SOURCE_PACKAGING_BODY = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">

<dict><key>com.apple.mobilesafari</key></dict>
</plist>
"""
SOURCE_PATCH = "patches/source-citation-fixture.patch"
SOURCE_PATCH_BODY = """diff --git a/fixture b/fixture
@@ -1,2 +1,3 @@
 unchanged
+added

 unchanged again
"""

SOURCE_SCRIPT = "scripts/source-citation-fixture.sh"
SOURCE_SCRIPT_BODY = """#!/bin/sh
PREFIX="/var/jb"

LIBRARY_NAMES="WebKit WebCore"
"""

# The citing document. It carries one patch citation and one script citation, both in bounds and both
# covering a non-blank line, so the clean case proves the rule accepts the shape docs/ uses.
SOURCE_DOC = "docs/source-citation-fixture.md"
SOURCE_CITATION = """# 引用

补丁在 `patches/source-citation-fixture.patch:2-5` 加了一行；脚本在 `scripts/source-citation-fixture.sh:2` 设 `PREFIX`。
"""

# The tool and packaging document. It cites the tool by its nested path and the packaging file by its
# own, both in bounds and both covering a non-blank line, so the clean case proves the two directories
# are read at all: before the pattern knew them, this sentence produced no match and the checker
# reported nothing. The tool citation opens on the comment line the doc discusses, exactly the shape
# ``claim_images.c:7-52`` takes.
SOURCE_TOOL_DOC = "docs/tool-citation-fixture.md"
SOURCE_TOOL_CITATION = """# 引用

注释在 `tools/idevice-webkit/src/tool-citation-fixture.c:3-5`；策略文件在 `packaging/override/fixture.plist:4` 里写着 `com.apple.mobilesafari`。
"""

DOC_SPAN_DOC = "docs/docline-span-fixture.md"
DOC_SPAN_BODY = """# 引用

见 `docs/docline-target-fixture.md:4` 里记的 `anchor-symbol` 那一段。
"""

DOC_SPAN_RANGE_BODY = """# 引用

见 `docs/docline-target-fixture.md:4-5` 里记的 `anchor-symbol` 那一段。
"""

DOC_SPAN_PATH_BODY = """# 引用

见 `docs/docline-target-fixture.md:4` 里记的 `Source/WTF/wtf/PlatformUse.h:411-413` 那一处。
"""

DOC_SPANNING_DOC = "docs/docline-spanning-fixture.md"
DOC_SPANNING_BODY = """# 引用

那一段的全文在 `docs/docline-target-fixture.md:4`。
"""

DOC_MISSING_DOC = "docs/docline-missing-fixture.md"
DOC_MISSING_BODY = """# 引用

那一段的全文在 `docs/docline-absent.md:4`。
"""

# A workflow the suite owns, so the numbers below are the fixture's and no edit to the real
# basebin-build.yml moves them. Its shape is the real citation's: a step that opens on ``- name:``,
# a shell block whose parts are separated by blank lines (10, 12, 20), and the two script invocations
# five and fifteen lines below the step title. A range that opens on line 7 and runs to line 21 is
# therefore the shape docs/ios16-patched-dyld-install-and-verify.md:272 cites, blank lines included.
BASEBIN_WORKFLOW = ".github/workflows/basebin-build.yml"
BASEBIN_WORKFLOW_BODY = """name: basebin build fixture
on: [push]
jobs:
  build:
    runs-on: macos-14
    steps:
      - name: Dump dyldhook symbols
        run: |
          set -euo pipefail

          sh "$BASEDIR/dopamine-basebin/verify-dyldhook-merge.sh" BaseBin/dyldhook

          missing=''
          for sym in \\
            '_ZNK5dyld413ProcessConfig9DyldCache17isOverridablePathEPKc' \\
            '__fcntl'; do
            n=$(llvm-nm "$input_dyld" | awk -v w="_$sym" '$NF == w { c++ } END { print c + 0 }')
            [ "$n" -gt 0 ] || missing="$missing $sym"
          done

          sh "$BASEDIR/dopamine-basebin/verify-merged-dyld.sh" "$merger" "$input_dyld"
"""

# The sentence that cites it, in both spellings a document may use: the path from the repository
# root, and the bare file name. The quoted span sits on line 11, four lines inside the range, so a
# lookup that read only the range's first line would reject it.
BASEBIN_DOC = "docs/basebin-citation-fixture.md"
BASEBIN_CITATION = """# 引用

CI 在 `.github/workflows/basebin-build.yml:7-21` 对构建出的 hook 跑 `verify-dyldhook-merge.sh`。
"""

BASEBIN_BARE_CITATION = """# 引用

CI 在 `basebin-build.yml:7-21` 对构建出的 hook 跑 `verify-dyldhook-merge.sh`。
"""

BASEBIN_MISSING_DOC = """# 引用

CI 在 `.github/workflows/basebin-absent.yml:7` 对构建出的 hook 跑 `verify-dyldhook-merge.sh`。
"""

# The drift shape. A blank line above the step is what a merge leaves behind, and deleting it slides
# the whole step up by one: the range then opens on ``run: |`` while the next step's boundary moves
# into it. The second step is what makes that detectable; with one step the boundary would simply fall
# outside the range. Line 11 is a comment-only line, one above the code that follows it.
DRIFT_WORKFLOW_BODY = """name: basebin drift fixture
on: [push]
jobs:
  build:
    runs-on: macos-14
    steps:

      - name: Dump dyldhook symbols
        run: |
          set -euo pipefail
          # verifies the hook merge
          sh "$BASEDIR/dopamine-basebin/verify-dyldhook-merge.sh" BaseBin/dyldhook
          for sym in \\
            '_ZNK5dyld413ProcessConfig9DyldCache17isOverridablePathEPKc' \\
            '__fcntl'; do
            echo "$sym"
          done

      - name: Verify the shipped dylibs and the tar
        run: echo verified
"""

DRIFT_DOC = "docs/basebin-drift-fixture.md"
DRIFT_STEP_CITATION = """# 引用

CI 在 `.github/workflows/basebin-build.yml:8-18` 对构建出的 hook 跑 `verify-dyldhook-merge.sh`。
"""

DRIFT_SPAN_CITATION = """# 引用

CI 在 `.github/workflows/basebin-build.yml:13-15` 断言 `_ZNK5dyld413ProcessConfig9DyldCache17isOverridablePathEPKc`。
"""

DRIFT_COMMENT_CITATION = """# 引用

CI 在 `.github/workflows/basebin-build.yml:11-12` 跑 `verify-dyldhook-merge.sh`。
"""

# A patch the suite writes itself, so its numbers are the fixture's and no edit to the real patches/
# moves them. It cites ``basebin-build.yml`` from inside its own comment, the shape a real patch uses:
# the citation names a construct in backticks, which is how a patch comment quotes one. The workflow
# is the one the suite already writes for the citation cases, and line 7 of it is
# ``      - name: Dump dyldhook symbols`` while line 14 is the ``for sym in \\`` loop header. A
# citation on a ``-`` line is read the same way as one on a ``+`` line, so one citation sits on each
# to prove that in the clean case. ``PATCH_STALE_BODY`` cites the same step at line 9, which is in
# bounds and holds code but not the construct the clause quotes; the loop copies it onto both
# columns.
PATCH_FIXTURE = "patches/patch-citation-fixture.patch"
PATCH_CITATION_BODY = """diff --git a/fixture b/fixture
--- a/fixture
+++ b/fixture
@@ -1,3 +1,9 @@
 context
-// An earlier draft counted the loop (basebin-build.yml:14, `for sym in`) first.
+// The dump step (basebin-build.yml:7, `Dump dyldhook symbols`) runs
+// before the loop below.
+//
+// The loop (basebin-build.yml:14, `for sym in`) counts what the
+// step dumped.
 index
"""
PATCH_STALE_BODY = """diff --git a/fixture b/fixture
--- a/fixture
+++ b/fixture
@@ -1,3 +1,5 @@
 context
+// The dump step (basebin-build.yml:9, `Dump dyldhook symbols`).
 index
"""
PATCH_MISSING_NAME_BODY = """diff --git a/fixture b/fixture
--- a/fixture
+++ b/fixture
@@ -1,3 +1,5 @@
 context
+// The dump step (.github/workflows/basebin-absent.yml:7, `Dump dyldhook symbols`).
 index
"""
# A workflow holding one macro assignment, and the patch that names it bare rather than in
# backticks — the shape the two ``:77`` citations in the real patches take. The bare name is read
# because a C comment names a macro that way, and the two cases below pin both directions against
# this fixture's own lines 4 and 5.
PATCH_MACRO_WORKFLOW = ".github/workflows/patch-macro-fixture.yml"
PATCH_MACRO_WORKFLOW_BODY = """name: macro fixture
on: [push]
env:
  WK_FIXTURE_TARGET: '16.1'
  WK_FIXTURE_ARCH: arm64e
"""
PATCH_MACRO_BODY = """diff --git a/fixture b/fixture
--- a/fixture
+++ b/fixture
@@ -1,3 +1,5 @@
 context
+// The target is read either way (patch-macro-fixture.yml:4, WK_FIXTURE_TARGET).
 index
"""
PATCH_MACRO_STALE_BODY = """diff --git a/fixture b/fixture
--- a/fixture
+++ b/fixture
@@ -1,3 +1,5 @@
 context
+// The target is read either way (patch-macro-fixture.yml:5, WK_FIXTURE_TARGET).
 index
"""

DOC_FIXTURES: dict[str, str] = {
    "span": DOC_SPAN_BODY,
    "span-range": DOC_SPAN_RANGE_BODY,
    "span-path": DOC_SPAN_PATH_BODY,
    "spanning": DOC_SPANNING_BODY,
}


def doc_fixture(body: str, path: str = DOC_SPAN_DOC):
    """The clean tree plus a target document and one document that cites it."""

    def seed(root: Path) -> None:
        copy_tree(root)
        (root / DOC_TARGET).write_text(DOC_TARGET_BODY, encoding="utf-8")
        (root / path).write_text(body, encoding="utf-8")

    return seed


def doc_missing_fixture(root: Path) -> None:
    """The clean tree plus a document whose docs citation names a file docs/ does not hold."""
    copy_tree(root)
    (root / DOC_MISSING_DOC).write_text(DOC_MISSING_BODY, encoding="utf-8")


def basebin_fixture(body: str):
    """The clean tree plus a workflow and one document that cites it by path from the root."""

    def seed(root: Path) -> None:
        copy_tree(root)
        (root / BASEBIN_WORKFLOW).write_text(BASEBIN_WORKFLOW_BODY, encoding="utf-8")
        (root / BASEBIN_DOC).write_text(body, encoding="utf-8")

    return seed


def basebin_bare_fixture(root: Path) -> None:
    """The clean tree plus the same workflow, cited by its bare file name."""
    copy_tree(root)
    (root / BASEBIN_WORKFLOW).write_text(BASEBIN_WORKFLOW_BODY, encoding="utf-8")
    (root / BASEBIN_DOC).write_text(BASEBIN_BARE_CITATION, encoding="utf-8")


def basebin_missing_fixture(root: Path) -> None:
    """The clean tree plus a document that cites a workflow file the checkout does not hold."""
    copy_tree(root)
    (root / BASEBIN_DOC).write_text(BASEBIN_MISSING_DOC, encoding="utf-8")


def drift_fixture(body: str):
    """The clean tree plus the drift workflow and one document that cites it."""

    def seed(root: Path) -> None:
        copy_tree(root)
        (root / BASEBIN_WORKFLOW).write_text(DRIFT_WORKFLOW_BODY, encoding="utf-8")
        (root / DRIFT_DOC).write_text(body, encoding="utf-8")

    return seed


def copy_tree(root: Path) -> None:
    """Copy the documents the section scans read, the workflow, and the README they cite by line.

    Only the registered documents are copied, because the citation scan reads whatever documents the
    copy holds: a case that copied the whole docs/ directory would fail on a stale cross-reference in
    an unrelated document, and its own mutation would then be reported beside the other documents' findings.
    A case that needs a document to cite writes both files itself, under the fixture's own paths.
    """
    for doc in registered_docs():
        (root / doc).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / doc, root / doc)
    (root / ".github/workflows").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / WORKFLOW, root / WORKFLOW)
    shutil.copy2(REPO_ROOT / README, root / README)


# The fixture's own sentence. It carries exactly one resolvable citation: line 13 of the workflow is
# ``      webkit_ref:``, and ``webkit_ref`` is the span the clause quotes. The text is written here
# rather than copied from the real document, so a docs mission that rewrites that sentence cannot
# leave every mutation below editing nothing.
CITATION_FIXTURE = """# 构建身份

本工程只在 18.3 一侧构建（派发时在 `.github/workflows/build-webkit.yml:13` 的 `webkit_ref` 里写明 tag）。
"""

# The README fixture. Line 3 is ``| WebKit `main` at the 626 generation | `deadbeefcafe` |``, so a
# citation of line 3 quotes a construct that is on it; line 4 is blank, so a range that reaches it is
# rejected; line 5 is a second row, so a stale citation that lands there quotes nothing. The commit
# string and the row label are written here, so the case pins the rule rather than the tree's README.
README_FIXTURE = """# README

| WebKit `main` at the 626 generation | `deadbeefcafe` |

| `ios16-example-gate` | the patch row |
"""

README_CITATION_DOC = "docs/readme-citation-fixture.md"
README_CITATION = """# 引用

那条读数出自 `README.md:3`，也就是 `deadbeefcafe` 那一行。
"""

# A patch table and the sentences that cite its rows. Line 6 is the beta row, and the alpha row above
# it names `ios16-beta-gate` in its own prose: a one-line shift puts the alpha row on line 6, where a
# lookup over the whole range still finds the name the sentence quotes.
PATCH_TABLE_FIXTURE = """# README

| Patch | Fault |
| --- | --- |
| `ios16-alpha-gate` | fences the `ios16-beta-gate` switch |
| `ios16-beta-gate` | turns the switch on |
"""

PATCH_TABLE_DOC = """# 引用

补丁表里 `README.md:6` 是 `ios16-beta-gate` 那一行。
"""

# An index whose bullets wrap. The beta entry opens on line 7 and runs to line 8, and the line above it
# is the tail of the alpha entry, so a one-line shift makes the range open on that tail.
INDEX_FIXTURE = """# README

## Documentation

- [`ios16-alpha.md`](docs/ios16-alpha.md) — why the alpha gate
  exists, and what it fences.
- [`ios16-beta.md`](docs/ios16-beta.md) — why the beta gate
  exists.
"""

INDEX_DOC = """# 引用

本文在索引里的条目是 `README.md:7-8`，即 `ios16-beta.md` 那一项。
"""

# A build table row whose first cell is prose and whose quoted commit sits in the second cell, the
# shape of the README row cited as ``README.md:56``. The row is not a patch row, so the lookup reads
# the whole line; a rule that read only the first cell would fail the unshifted citation. The first
# data row sits above the cited one, so an inserted line puts it in the cited range's place.
BUILD_TABLE_FIXTURE = """# README

| WebKit source | Commit |
| --- | --- |
| `releases/Apple/Safari-18.3.1-iOS-18.3.2` | `1b670a0c038dd7c909cca0c46346670f43c6334d` |
| WebKit `main` at the 626 generation | `2c78fb2b073dfc40602c0080f4707063b543b8d0` |
"""

BUILD_TABLE_DOC = """# 引用

那一行是 `README.md:6`，提交为 `2c78fb2b073dfc40602c0080f4707063b543b8d0`。
"""

# The same sentence with the citation written straight after a Han character and with a space. Both
# name a line the file does not have, so both must be reported; the first is only reported when the
# lookbehind treats the Han character as a neighbour rather than as part of a filename.
CJK_DOC = """# 引用

见README.md:9999，`ios16-beta-gate` 是那一行。
"""

CJK_SPACED_DOC = """# 引用

见 README.md:9999，`ios16-beta-gate` 是那一行。
"""

ANCHOR_DOC = "docs/anchor-citation-fixture.md"

ANCHOR_FIXTURES: dict[str, tuple[str, str]] = {
    "patch-row": (PATCH_TABLE_FIXTURE, PATCH_TABLE_DOC),
    "index-entry": (INDEX_FIXTURE, INDEX_DOC),
    "build-row": (BUILD_TABLE_FIXTURE, BUILD_TABLE_DOC),
    "cjk": (PATCH_TABLE_FIXTURE, CJK_DOC),
    "cjk-spaced": (PATCH_TABLE_FIXTURE, CJK_SPACED_DOC),
}


def citation_fixture(root: Path) -> None:
    """The clean tree plus one document the test owns, holding a single resolvable citation.

    It is written at an unregistered document's path, so the section scans never read it while the
    citation scan covers every markdown file under docs/ — which is why a resolvable citation can be
    proven green, and why each mutation below edits text that nothing outside this suite can rewrite.
    """
    copy_tree(root)
    (root / BOOTSTRAP_DOC).parent.mkdir(parents=True, exist_ok=True)
    (root / BOOTSTRAP_DOC).write_text(CITATION_FIXTURE, encoding="utf-8")


def source_citation_fixture(root: Path) -> None:
    """The clean tree plus a patch, a script and a document that cites both.

    The patch and the script are written here rather than copied from the tree under test, so an edit
    to a real patch or script cannot leave these cases checking numbers the fixture no longer holds.
    """
    copy_tree(root)
    (root / SOURCE_PATCH).parent.mkdir(parents=True, exist_ok=True)
    (root / SOURCE_PATCH).write_text(SOURCE_PATCH_BODY, encoding="utf-8")
    (root / SOURCE_SCRIPT).parent.mkdir(parents=True, exist_ok=True)
    (root / SOURCE_SCRIPT).write_text(SOURCE_SCRIPT_BODY, encoding="utf-8")
    (root / SOURCE_DOC).write_text(SOURCE_CITATION, encoding="utf-8")


def source_tool_fixture(root: Path) -> None:
    """The clean tree plus a tool, a packaging file and a document that cites both.

    Both targets are written under the nested paths docs/ cites tools/ and packaging/ by, so a case
    that mutates a citation edits text nothing outside this suite can rewrite. Neither directory
    exists in the copied tree — ``copy_tree`` copies only the registered documents, the workflow and
    the README — so a target that this fixture fails to write leaves the citation naming no file
    rather than resolving against a real one.
    """
    copy_tree(root)
    (root / SOURCE_TOOL).parent.mkdir(parents=True, exist_ok=True)
    (root / SOURCE_TOOL).write_text(SOURCE_TOOL_BODY, encoding="utf-8")
    (root / SOURCE_PACKAGING).parent.mkdir(parents=True, exist_ok=True)
    (root / SOURCE_PACKAGING).write_text(SOURCE_PACKAGING_BODY, encoding="utf-8")
    (root / SOURCE_TOOL_DOC).write_text(SOURCE_TOOL_CITATION, encoding="utf-8")


def source_absent_fixture(root: Path) -> None:
    """The clean tree plus the same document, with no patch and no script beside it."""
    copy_tree(root)
    (root / SOURCE_DOC).write_text(SOURCE_CITATION, encoding="utf-8")


# A document no registration section lives in, so whatever the count scan reports on it comes from the
# whole-docs/ scan and not from a section scan. Both totals are the shape the real tree carried: a
# step count and the run-block count beside it.
UNREGISTERED_DOC = "docs/unregistered-count-fixture.md"
UNREGISTERED_STALE_BODY = """# 记录

工作流改动的验证是静态的：YAML 能被 `yaml.safe_load` 解析，共 60 个步骤，其中 54 个带 `run:` 块。
"""

UNREGISTERED_HISTORICAL_BODY = """# 记录

这一节没有跑过 CI。run 47853899900 在 Build 步骤开始 2 分钟后停下，此前的 26 个步骤全部通过。
"""

UNREGISTERED_ORDINAL_BODY = """# 记录

那一段里有两个下标 13 的条目。
"""

# A document at a path no registration section names whose heading belongs to the registration
# family but carries no Registration. The scan must report it, because such a section names workflow
# constructs that nothing in the manifest resolves.
FAMILY_UNREGISTERED_DOC = "docs/registration-family-fixture.md"
FAMILY_UNREGISTERED_BODY = """# 记录

## 5. 工作流接入点

本节说明门禁在工作流里的接入点，每处按构件命名，不写行号。

- 标志初始化：`ref_needs_family_fixture_gate=0`。
"""

# A neighbouring heading of the same document shape that is not a registration section: the scan must
# leave it alone, or every document's closing section would need an entry in the manifest.
FAMILY_OTHER_DOC = "docs/registration-family-other-fixture.md"
FAMILY_OTHER_BODY = """# 记录

## 8. 没有执行的部分

这一节记录没有跑过的验证。
"""


def unregistered_fixture(body: str):
    """The clean tree plus one document at a path no registration section names."""

    def seed(root: Path) -> None:
        copy_tree(root)
        (root / UNREGISTERED_DOC).write_text(body, encoding="utf-8")

    return seed


def family_fixture(path: str, body: str):
    """The clean tree plus one document carrying a heading the registration-family scan reads."""

    def seed(root: Path) -> None:
        copy_tree(root)
        (root / path).write_text(body, encoding="utf-8")

    return seed


def patch_citation_fixture(body: str):
    """The clean tree plus a workflow and one patch whose comment cites it.

    The basebin workflow is written for every body, and the macro workflow only when the body names
    it, so the basebin cases carry a file they never cite without turning that into a finding.
    """

    def seed(root: Path) -> None:
        copy_tree(root)
        (root / BASEBIN_WORKFLOW).parent.mkdir(parents=True, exist_ok=True)
        (root / BASEBIN_WORKFLOW).write_text(BASEBIN_WORKFLOW_BODY, encoding="utf-8")
        (root / PATCH_FIXTURE).parent.mkdir(parents=True, exist_ok=True)
        (root / PATCH_FIXTURE).write_text(body, encoding="utf-8")
        if "patch-macro-fixture" in body:
            (root / PATCH_MACRO_WORKFLOW).write_text(PATCH_MACRO_WORKFLOW_BODY, encoding="utf-8")

    return seed


def readme_fixture(root: Path) -> None:
    """The clean tree plus a README and a citing document the test owns.

    The README citations in the real docs/ name rows that the tree's own edits move, so their numbers
    are part of the tree under test rather than something a regression case can shift. The suite
    therefore writes its own README and its own citing document: an inserted line shifts the citation
    exactly as it does in the real file, and no docs edit can leave these cases editing nothing.
    """
    copy_tree(root)
    (root / README).write_text(README_FIXTURE, encoding="utf-8")
    (root / README_CITATION_DOC).write_text(README_CITATION, encoding="utf-8")


def anchor_fixture(kind: str):
    """The clean tree plus one README shape and the sentence that cites it."""

    def seed(root: Path) -> None:
        readme, doc = ANCHOR_FIXTURES[kind]
        copy_tree(root)
        (root / README).write_text(readme, encoding="utf-8")
        (root / ANCHOR_DOC).write_text(doc, encoding="utf-8")

    return seed


def insert_above(needle: str):
    """Insert one line above the line that starts with ``needle``."""

    def change(text: str) -> str:
        lines = text.splitlines(keepends=True)
        for index, line in enumerate(lines):
            if line.startswith(needle):
                lines.insert(index, "An inserted paragraph.\n")
                return "".join(lines)
        raise SystemExit(f"Error: no line starts with {needle!r}")

    return change


def run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo-root", str(root), "--workflow", str(root / WORKFLOW)],
        capture_output=True,
        text=True,
        check=False,
    )


def run_real() -> subprocess.CompletedProcess[str]:
    """Run the checker against this checkout, so the citation case reads the real docs/."""
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )


def edit(path: Path, change) -> None:
    text = path.read_text(encoding="utf-8")
    revised = change(text)
    if revised == text:
        raise SystemExit(f"Error: the mutation left {path} unchanged")
    path.write_text(revised, encoding="utf-8")


def replace(needle: str, replacement: str):
    def change(text: str) -> str:
        return text.replace(needle, replacement, 1)

    return change


def insert_after_section_heading(body: str):
    return replace(LIQUID_GLASS_SECTION + "\n", f"{LIQUID_GLASS_SECTION}\n\n{body}\n")


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: str | tuple[str, ...] = (), absent: str | None = None,
          once: str | None = None, findings: int | None = None) -> None:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    if absent is not None and absent in combined:
        failures.append(f"{label}: {absent!r} should not be in the output\n{combined}")
        return
    if once is not None and combined.count(once) != 1:
        failures.append(f"{label}: {once!r} appears {combined.count(once)} times, expected once\n{combined}")
        return
    if findings is not None:
        # The summary line counts what the checker reported, so a duplicate finding shows up here even
        # when a substring assertion cannot tell the two wordings apart.
        found = re.search(r"Result: FAIL \((\d+) finding", combined)
        actual = int(found.group(1)) if found else 0
        if actual != findings:
            failures.append(f"{label}: {actual} finding(s) reported, expected {findings}\n{combined}")
            return
    print(f"PASS {label}")


def case(label: str, target: str, change, expected_status: int,
         expected: str | tuple[str, ...] = (), absent: str | None = None,
         once: str | None = None, seed=copy_tree, findings: int | None = None) -> None:
    """Run one case: seed a temporary checkout, apply ``change`` to ``target``, then check the exit.

    ``change`` of ``None`` leaves the seeded tree untouched, for a case whose whole content is what
    the fixture's own document holds; ``target`` is then unused.
    """
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        seed(root)
        if change is not None:
            edit(root / target, change)
        check(label, run(root), expected_status, expected, absent, once, findings)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        copy_tree(root)
        check(
            "the committed tree passes",
            run(root),
            0,
            ["Result: PASS", f"ok   docs/ios16-liquid-glass-deployment-gate.md §8. 工作流里的注册 "
             f"step {LIQUID_GLASS_STEP}"],
        )

    # P1: prefixing the precheck with `#` disables it, and the construct is then absent.
    case(
        "a commented-out gate no longer resolves",
        WORKFLOW,
        replace(
            "            python3 scripts/check-liquid-glass-gate.py --needs-gate \\\n",
            "            # python3 scripts/check-liquid-glass-gate.py --needs-gate \\\n",
        ),
        1,
        ["matches no line of the workflow", "Result: FAIL"],
    )

    # P1 in the other direction: an accurate note above the gate quotes the same text.
    case(
        "a comment quoting a registered construct adds no match",
        WORKFLOW,
        replace(
            "            liquid_glass_gate_status=0\n",
            "            # the next line runs scripts/check-liquid-glass-gate.py --needs-gate\n"
            "            liquid_glass_gate_status=0\n",
        ),
        0,
        "Result: PASS",
    )

    case(
        "a renamed step fails",
        WORKFLOW,
        replace(f"      - name: {LIQUID_GLASS_STEP}\n", f"      - name: {LIQUID_GLASS_STEP} (renamed)\n"),
        1,
        [f"workflow has no step named 「{LIQUID_GLASS_STEP}」", "Result: FAIL"],
    )

    case(
        "a line number in a registration section fails",
        LIQUID_GLASS_DOC,
        insert_after_section_heading("预检在 workflow:1218 调用。"),
        1,
        ["quotes :1218", "Result: FAIL"],
    )

    case(
        "a line number outside the sections passes",
        LIQUID_GLASS_DOC,
        lambda text: "参见 workflow:1218。\n\n" + text,
        0,
        "Result: PASS",
    )

    case(
        "a step position in a registration section fails",
        LIQUID_GLASS_DOC,
        insert_after_section_heading("这是第 31 个步骤。"),
        1,
        ["states a step position", "Result: FAIL"],
    )

    case(
        "an absolute total in a registration section fails",
        LIQUID_GLASS_DOC,
        insert_after_section_heading("工作流一共 51 个步骤。"),
        1,
        ["states an absolute count", "Result: FAIL"],
        findings=1,
    )

    # The section scan owns the lines inside a registered section, and the document-wide scan skips
    # them, so one total yields one finding. Two findings would mean both scans read the line and the
    # remedy in the output stopped identifying which rule was broken.
    case(
        "a total in a registration section yields exactly one finding",
        LIQUID_GLASS_DOC,
        insert_after_section_heading("工作流一共 51 个步骤。"),
        1,
        "§8. 工作流里的注册 states an absolute count 「51 个步骤」",
        "the document states an absolute count",
        findings=1,
    )

    # The section scan is strict: a section must not quote a total at all, so a dated reading there is
    # still refused. The same sentence outside every section is exempt, because it reports one run.
    case(
        "a dated total in a registration section still fails",
        LIQUID_GLASS_DOC,
        insert_after_section_heading("run 47853899900 报告此前的 26 个步骤全部通过。"),
        1,
        ["§8. 工作流里的注册 states an absolute count 「26 个步骤」", "a registration section must not quote a total at all"],
        "the document states an absolute count",
        findings=1,
    )

    case(
        "the same dated total outside the sections passes",
        LIQUID_GLASS_DOC,
        lambda text: "run 47853899900 报告此前的 26 个步骤全部通过。\n\n" + text,
        0,
        "Result: PASS",
    )

    # The same total outside a registration section is refused too: a total is stale wherever it is
    # written, and a sentence outside the sections is the one nobody re-reads.
    case(
        "an undated absolute total outside the sections fails",
        LIQUID_GLASS_DOC,
        lambda text: "工作流一共 51 个步骤。\n\n" + text,
        1,
        ["the document states an absolute count", "「51 个步骤」", "Result: FAIL"],
        findings=1,
    )

    # The same shape in the README, which the scan reads beside docs/.
    case(
        "an undated absolute total in the README fails",
        README,
        lambda text: text + "\n整条工作流共 52 个步骤。\n",
        1,
        ["README.md:", "「52 个步骤」", "Result: FAIL"],
    )

    # A clause that names the run it measured reports what that run saw, so its total is not a claim
    # about the tip. The count is absurd on purpose: the exemption is the run id, not the number.
    case(
        "a total in a clause naming a past run passes",
        LIQUID_GLASS_DOC,
        lambda text: "run 47853899900 走到 Build 步骤时，此前的 26 个步骤全部通过。\n\n" + text,
        0,
        "Result: PASS",
    )

    # The same two halves on one line, split by a clause ending: the dated reading is exempt and the
    # undated claim beside it is still refused, because a total written next to a dated one is not
    # dated by it.
    case(
        "an undated total beside a dated one on the same line fails",
        LIQUID_GLASS_DOC,
        lambda text: "run 47853899900 里此前的 26 个步骤全部通过；现在工作流一共 62 个步骤。\n\n" + text,
        1,
        ["the document states an absolute count 「62 个步骤」", "Result: FAIL"],
    )

    # A commit or a tip dates a reading the same way a run id does.
    case(
        "a total in a clause naming a past commit passes",
        LIQUID_GLASS_DOC,
        lambda text: "在 commit 4774fff 上，工作流共 62 个步骤。\n\n" + text,
        0,
        "Result: PASS",
    )

    # A long hex string is a commit only when it carries a letter among its digits. A bare decimal and
    # a date are both seven or eight digits, and neither dates anything, so the total beside them must
    # still be refused.
    case(
        "a bare 7-digit number does not date a total",
        LIQUID_GLASS_DOC,
        lambda text: "按 1000000 次构建的统计，工作流一共 62 个步骤。\n\n" + text,
        1,
        ["the document states an absolute count 「62 个步骤」", "Result: FAIL"],
    )

    case(
        "an 8-digit date does not date a total",
        LIQUID_GLASS_DOC,
        lambda text: "20261214 测得工作流共 61 个步骤。\n\n" + text,
        1,
        ["the document states an absolute count 「61 个步骤」", "Result: FAIL"],
    )

    # A real tip is seven or more hex digits with a letter in it, introduced as a tip. Bare, the same
    # token is just a word in the prose, so the introduction is what dates the reading.
    case(
        "an introduced seven-digit tip dates a total",
        LIQUID_GLASS_DOC,
        lambda text: "在 4774fff 上测得工作流共 62 个步骤。\n\n" + text,
        0,
        "Result: PASS",
    )

    # The unrelated-token shapes the reviewer reproduced. A word spelled only from a-f letters, an
    # address, and a bare hex constant are all ordinary prose or values, not a commit, so none of them
    # dates the total beside it.
    for label, sentence in (
        ("a word spelled from hex letters does not date a total", "关于 effaced 的记录，工作流一共 62 个步骤。"),
        ("a second hex-spelled word does not date a total", "关于 acceded 的记录，工作流一共 62 个步骤。"),
        ("a hex address does not date a total", "镜像清单 0x2c78fb2b07 记录工作流一共 62 个步骤。"),
        ("a bare hex constant does not date a total", "镜像清单 cafebabe 记录工作流一共 62 个步骤。"),
    ):
        case(
            label,
            LIQUID_GLASS_DOC,
            lambda text, s=sentence: s + "\n\n" + text,
            1,
            ["the document states an absolute count 「62 个步骤」", "Result: FAIL"],
        )

    # The other direction: the forms docs/ actually writes still exempt. A bare backticked token is a
    # name the document marks as a value, so it dates the reading without a word in front of it.
    case(
        "a bare backticked tip dates a total",
        LIQUID_GLASS_DOC,
        lambda text: "当时读数取自 `deadbeefcafe`，工作流共 62 个步骤。\n\n" + text,
        0,
        "Result: PASS",
    )

    case(
        "HEAD with a backticked commit dates a total",
        LIQUID_GLASS_DOC,
        lambda text: "HEAD `2c78fb2b07` 上测得工作流共 62 个步骤。\n\n" + text,
        0,
        "Result: PASS",
    )

    # A step position is still section-limited: outside the sections it names a position in a past
    # reading, which is not what this scan measures.
    case(
        "a step position outside the sections passes",
        LIQUID_GLASS_DOC,
        lambda text: "早期记录：这是第 31 个步骤。\n\n" + text,
        0,
        "Result: PASS",
    )

    # An ordinal is a position, not a total, so it stays with the position scan: inside a section it
    # is reported once, by that scan, and not a second time as a total.
    case(
        "an ordinal is reported by the position scan, not as a total",
        LIQUID_GLASS_DOC,
        insert_after_section_heading("这是第 31 个步骤。"),
        1,
        ["states a step position", "Result: FAIL"],
        "states an absolute count",
    )

    # The three sections M146 registered. Each names its constructs by text, so each case deletes one
    # construct from the workflow and requires the registration that names it to fail. The liquid-glass
    # cases above cover the shared shape; these pin that each new document's own construct is read at
    # all, which is what a section outside SECTIONS loses.
    case(
        "deleting the CG/CT/IOSurface recheck condition fails the cgalphagate section",
        WORKFLOW,
        replace('if [ "$cgalphagate_applied" = 1 ]; then\n',
                'if [ "$cgalphagate_applied_renamed" = 1 ]; then\n'),
        1,
        ["docs/ios16-cgalphagate-deployment-gates.md §8. 工作流里的注册",
         '「if [ "$cgalphagate_applied" = 1 ]」 matches no line of the workflow'],
    )

    case(
        "deleting the ImageIO HDR case arm fails the imageio section",
        WORKFLOW,
        replace("                ios16-imageio-hdr-surface-gate.patch)\n",
                "                ios16-imageio-hdr-surface-renamed.patch)\n"),
        1,
        ["docs/ios16-imageio-hdr-surface-gate.md §9. 工作流里的注册",
         "「ios16-imageio-hdr-surface-gate.patch)」 matches no line of the workflow"],
    )

    case(
        "deleting the NSURL encoding skip condition fails the nsurl section",
        WORKFLOW,
        replace('if [ "$ref_needs_nsurl_encoding_gate" = 1 ]; then\n',
                'if [ "$ref_needs_nsurl_encoding_gate_renamed" = 1 ]; then\n'),
        1,
        ["docs/ios16-nsurl-encoding-invalid-characters-gate.md §7. 工作流的注册位置",
         '「if [ "$ref_needs_nsurl_encoding_gate" = 1 ]」 matches no line of the workflow'],
    )

    # A registration is only half the contract: the section has to keep citing the construct it names.
    # The three cases below delete the cite text from each new document, so a section rewritten to
    # describe something else cannot pass against the workflow it no longer describes.
    case(
        "a cgalphagate section that stops citing the recheck condition fails",
        CGALPHAGATE_DOC,
        replace('循环后 `if [ "$cgalphagate_applied" = 1 ]` 以普通模式重跑检查脚本',
                "循环后以普通模式重跑检查脚本"),
        1,
        ['「if [ "$cgalphagate_applied" = 1 ]」'],
    )

    case(
        "an imageio section that stops citing the case arm fails",
        IMAGEIO_HDR_DOC,
        replace("| `case` 臂 | `ios16-imageio-hdr-surface-gate.patch)`；", "| `case` 臂 | 补丁不套用时进这个臂；"),
        1,
        ["「ios16-imageio-hdr-surface-gate.patch)」"],
    )

    case(
        "an nsurl section that stops citing the skip condition fails",
        NSURL_ENCODING_DOC,
        replace('臂里的 `if [ "$ref_needs_nsurl_encoding_gate" = 1 ]`', "臂里的 flag 判断"),
        1,
        ['「if [ "$ref_needs_nsurl_encoding_gate" = 1 ]」'],
    )

    # The registration-family scan: a heading in the family files no Registration is a section nothing
    # reads, which is how three sections went unchecked. The first case pins the failure, the second
    # pins the boundary — a neighbouring heading of the same document shape is not a registration
    # section — and the third pins the real tree, where every family heading is registered.
    case(
        "a registration section no Registration covers fails",
        FAMILY_UNREGISTERED_DOC,
        None,
        1,
        ["docs/registration-family-fixture.md:3: section 「5. 工作流接入点」 registers a gate in the workflow",
         "Result: FAIL"],
        seed=family_fixture(FAMILY_UNREGISTERED_DOC, FAMILY_UNREGISTERED_BODY),
    )

    case(
        "a non-registration heading of the same shape passes the family scan",
        FAMILY_OTHER_DOC,
        None,
        0,
        "Result: PASS",
        seed=family_fixture(FAMILY_OTHER_DOC, FAMILY_OTHER_BODY),
    )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        copy_tree(root)
        check("the real tree registers every registration-family heading", run(root), 0, "Result: PASS")

    # A document no registration section lives in is read too: the finding names that document, which
    # is what proves the whole-docs/ scan ran rather than the section scan. The fixture line states two
    # totals, so it yields two findings; both belong to the document scan, not to a section scan.
    case(
        "an undated absolute total in an unregistered document fails",
        UNREGISTERED_DOC,
        None,
        1,
        ["docs/unregistered-count-fixture.md:3: the document states an absolute count 「60 个步骤」",
         "Result: FAIL"],
        seed=unregistered_fixture(UNREGISTERED_STALE_BODY),
        findings=2,
    )

    # The real tree's own historical reading, in a document no section names, still passes: the
    # exemption is read on the clause, not on the file.
    case(
        "a past run's reading in an unregistered document passes",
        UNREGISTERED_DOC,
        None,
        0,
        "Result: PASS",
        seed=unregistered_fixture(UNREGISTERED_HISTORICAL_BODY),
    )

    # An ordinal such as 下标 13 is not a total, so the whole-docs/ scan leaves it alone.
    case(
        "an ordinal in an unregistered document passes",
        UNREGISTERED_DOC,
        None,
        0,
        "Result: PASS",
        seed=unregistered_fixture(UNREGISTERED_ORDINAL_BODY),
    )

    # P2-A: the real invocation is deleted and only a trailing comment names the construct. A line
    # whose code portion is harmless must not register the construct the comment quotes.
    case(
        "a trailing comment does not register a deleted invocation",
        WORKFLOW,
        replace(
            "            python3 scripts/check-liquid-glass-gate.py --needs-gate \\\n",
            "            # gate disabled in this test\n"
            "            echo noting  # check-liquid-glass-gate.py --needs-gate\n",
        ),
        1,
        ["「check-liquid-glass-gate.py --needs-gate」 matches no line of the workflow", "Result: FAIL"],
    )

    # The same shape with the invocation still present: the trailing comment adds no second match.
    case(
        "a trailing comment beside the real invocation adds no match",
        WORKFLOW,
        replace(
            "            liquid_glass_gate_status=0\n",
            "            liquid_glass_gate_status=0  # then check-liquid-glass-gate.py --needs-gate\n",
        ),
        0,
        "Result: PASS",
    )

    case(
        "a renamed section fails",
        LIQUID_GLASS_DOC,
        replace(LIQUID_GLASS_SECTION + "\n", "## 8. 工作流注册\n"),
        1,
        ["section 「8. 工作流里的注册」 not found"],
        None,
        "section 「8. 工作流里的注册」 not found",
    )

    # The two step scanners must agree once a step carries no name and no uses key.
    case(
        "an unnamed step keeps the two step scanners in agreement",
        WORKFLOW,
        replace(
            f"      - name: {LIQUID_GLASS_STEP}\n",
            f"      - run: echo unnamed-step\n      - name: {LIQUID_GLASS_STEP}\n",
        ),
        0,
        "Result: PASS",
    )

    # The two-tree contract. M114 has rewritten the ten citations this suite once pinned, so the real
    # docs/ now carries none of them and the checker must exit 0. The case still reads the real tree
    # through run_real(), so if any listed token reappears it must be reported, and any citation
    # outside the list fails outright.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        citation_fixture(root)
        check("a resolvable citation passes", run(root), 0, "Result: PASS")

    documents = "\n".join(
        path.read_text(encoding="utf-8") for path in (REPO_ROOT / "docs").glob("*.md")
    )
    present = [token for token in STALE_CITATIONS if cited_once(token, documents)]
    result = run_real()
    combined = result.stdout + result.stderr
    reported = [token for token in STALE_CITATIONS if cited_once(token, combined)]
    foreign = [
        line for line in combined.splitlines()
        if "cites .github/workflows/build-webkit.yml:" in line
        and not any(cited_once(token, line) for token in STALE_CITATIONS)
    ]
    if foreign:
        failures.append(f"the real tree: a citation outside the known set is reported: {foreign}\n{combined}")
    elif reported != present:
        failures.append(
            f"the real tree: reported {reported} but docs/ still carry {present}\n{combined}"
        )
    elif result.returncode != (1 if present else 0):
        failures.append(f"the real tree: exit {result.returncode} with {len(present)} stale citations\n{combined}")
    else:
        print(f"PASS the real tree reports exactly the {len(present)} stale citations it still carries")

    # The real exemption, read from this checkout rather than from a fixture: the count scan over the
    # real docs/ must pass, and the one line the review measured must still be exempt by its run id.
    real_result = run_real()
    if real_result.returncode != 0:
        failures.append(f"the real tree: the count scan over the real docs/ exits {real_result.returncode}\n"
                        f"{real_result.stdout + real_result.stderr}")
    else:
        print("PASS the real tree's count scan passes")

    ccache = REPO_ROOT / "docs/ios16-ccache-cross-run-reuse.md"
    ccache_lines = ccache.read_text(encoding="utf-8").splitlines()
    measured = [line for line in ccache_lines if "此前的 26 个步骤全部通过" in line]
    if len(measured) != 1:
        failures.append(f"the real tree: docs/ios16-ccache-cross-run-reuse.md carries "
                        f"{len(measured)} lines with the 26-step reading, expected one")
    elif not checker().PAST_MEASUREMENT.search(measured[0]):
        failures.append("the real tree: the ccache document's 26-step reading is no longer exempt, "
                        "so its run id stopped dating it")
    else:
        print("PASS the real tree's ccache reading is still exempt by its run id")

    # A citation that moved: the line exists and is non-blank, but does not hold the quoted span.
    case(
        "a citation whose target line moved fails",
        BOOTSTRAP_DOC,
        replace("build-webkit.yml:13` 的 `webkit_ref`", "build-webkit.yml:14` 的 `webkit_ref`"),
        1,
        ["cites .github/workflows/build-webkit.yml:14", "does not hold the code the sentence quotes"],
        seed=citation_fixture,
    )

    # A citation past the end of the file.
    case(
        "a citation past the end of the workflow fails",
        BOOTSTRAP_DOC,
        replace("build-webkit.yml:13`", "build-webkit.yml:99999`"),
        1,
        ["cites .github/workflows/build-webkit.yml:99999", "out of bounds"],
        seed=citation_fixture,
    )

    # A citation onto a blank line.
    case(
        "a citation onto a blank line fails",
        BOOTSTRAP_DOC,
        replace("build-webkit.yml:13`", "build-webkit.yml:2`"),
        1,
        ["cites .github/workflows/build-webkit.yml:2", "at least one line in the range is blank"],
        seed=citation_fixture,
    )

    # The span quoted beside a correct line is not the construct on it.
    case(
        "a citation whose quoted span is absent from the line fails",
        BOOTSTRAP_DOC,
        replace("的 `webkit_ref` 里", "的 `webkit_commit` 里"),
        1,
        ["cites .github/workflows/build-webkit.yml:13", "「webkit_commit」"],
        seed=citation_fixture,
    )

    # The tolerance that keeps the check off the citing prose: quotes and a trailing space around the
    # span are stripped before the lookup, so the same citation still resolves.
    case(
        "quotes around a quoted span do not change the answer",
        BOOTSTRAP_DOC,
        replace("的 `webkit_ref` 里", "的 `“webkit_ref” ` 里"),
        0,
        "Result: PASS",
        seed=citation_fixture,
    )

    # A README citation is resolved the same way a workflow citation is: the line must exist, be
    # non-blank, and hold the construct the citing clause quotes.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        readme_fixture(root)
        check("a README citation that lands on its row passes", run(root), 0, "Result: PASS")

    # The regression this gate exists for: an edit above the cited row inserts lines and the citation
    # keeps its old number. The gate must name the citation and fail, not pass because the line exists.
    case(
        "a README citation whose row moved fails",
        README,
        lambda text: text.replace("# README\n", "# README\n\nAn inserted paragraph.\n", 1),
        1,
        [
            "cites README.md:3",
            "does not hold the code the sentence quotes (「deadbeefcafe」)",
            "Result: FAIL",
        ],
        seed=readme_fixture,
    )

    # The other direction of the same edit: the README gains the inserted lines and the document
    # carries the new number, so the citation resolves again. Without this the case above could pass
    # by failing every README citation.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        readme_fixture(root)
        edit(
            root / README,
            lambda text: text.replace("# README\n", "# README\n\nAn inserted paragraph.\n", 1),
        )
        edit(root / README_CITATION_DOC, replace("README.md:3`", "README.md:5`"))
        check("a README citation renumbered to the moved row passes", run(root), 0, "Result: PASS")

    case(
        "a README citation past the end of the file fails",
        README_CITATION_DOC,
        replace("README.md:3`", "README.md:9999`"),
        1,
        ["cites README.md:9999", "README.md has 5 lines, so the range is out of bounds"],
        seed=readme_fixture,
    )

    case(
        "a README citation onto a blank line fails",
        README_CITATION_DOC,
        replace("README.md:3`", "README.md:4`"),
        1,
        ["cites README.md:4", "at least one line in the range is blank"],
        seed=readme_fixture,
    )

    # A citation is read with its own prose, not with the prose of the citation beside it. Here the
    # second citation quotes a span that the first citation's row holds; if the two shared a lookup,
    # the first would pass on a span its own words never name.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        readme_fixture(root)
        edit(
            root / README_CITATION_DOC,
            replace("也就是 `deadbeefcafe` 那一行。", "是那一行，`README.md:5` 的 `deadbeefcafe`。"),
        )
        check(
            "a citation cannot borrow the next citation's span",
            run(root),
            1,
            ["cites README.md:3", "does not hold the code the sentence quotes (no code span)"],
        )

    case(
        "a README citation quoting a span from another row fails",
        README_CITATION_DOC,
        replace("`deadbeefcafe` 那一行", "`ios16-example-gate` 那一行"),
        1,
        ["cites README.md:3", "does not hold the code the sentence quotes (「ios16-example-gate」)"],
        seed=readme_fixture,
    )

    # A clause whose quoted construct sits on the sentence's second line still resolves, because a
    # wrapped paragraph is joined before the clause is read.
    case(
        "a README citation whose span wraps onto the next line still resolves",
        README_CITATION_DOC,
        replace("也就是 `deadbeefcafe` 那一行", "也就是\n`deadbeefcafe` 那一行"),
        0,
        "Result: PASS",
        seed=readme_fixture,
    )

    # A one-line shift above a patch table puts the row above the cited one in the cited row's place.
    # That row's own cell-2 prose names the patch the sentence quotes, so a lookup over any span in
    # the range would pass; the row is identified by its first cell instead.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        anchor_fixture("patch-row")(root)
        check("a patch-table citation that lands on its row passes", run(root), 0, "Result: PASS")

    case(
        "a patch-table citation whose row shifted by one line fails",
        README,
        insert_above("| Patch | Fault |"),
        1,
        ["cites README.md:6", "「ios16-beta-gate」", "Result: FAIL"],
        seed=anchor_fixture("patch-row"),
    )

    # A one-line shift inside a wrapped index makes the cited range open on the previous entry's
    # continuation line, which still falls inside the range. The lookup reads the range's first line.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        anchor_fixture("index-entry")(root)
        check("a wrapped index citation that lands on its entry passes", run(root), 0, "Result: PASS")

    case(
        "a wrapped index citation whose entry shifted by one line fails",
        README,
        insert_above("- [`ios16-alpha.md`]"),
        1,
        ["cites README.md:7-8", "「ios16-beta.md」", "Result: FAIL"],
        seed=anchor_fixture("index-entry"),
    )

    # The row cited as ``README.md:56`` holds a commit rather than a patch name, so the first-cell rule
    # must not apply to it. Both directions are pinned: the unshifted citation passes, and a shift above
    # it fails, which is what a first-cell lookup would report even before any edit.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        anchor_fixture("build-row")(root)
        check("a build-table citation that lands on its row passes", run(root), 0, "Result: PASS")

    case(
        "a build-table citation whose row shifted by one line fails",
        README,
        insert_above("| `releases/Apple/"),
        1,
        ["cites README.md:6", "「2c78fb2b073dfc40602c0080f4707063b543b8d0」", "Result: FAIL"],
        seed=anchor_fixture("build-row"),
    )

    # A citation written straight after a Han character is still a citation. Without ``re.ASCII`` the
    # lookbehind reads the Han character as a word character, drops the match, and the stale number is
    # never examined. The spaced form is the control that already worked. Both are pinned in both
    # directions: the stale number fails, and the same sentence pointed at the real row passes.
    for kind, label in (("cjk", "directly after a Han character"), ("cjk-spaced", "after a space")):
        with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
            root = Path(directory)
            anchor_fixture(kind)(root)
            check(f"a citation {label} on a stale number fails", run(root), 1,
                  ["cites README.md:9999", "out of bounds", "Result: FAIL"])
            edit(root / ANCHOR_DOC, replace("README.md:9999", "README.md:6"))
            check(f"a citation {label} on its row passes", run(root), 0, "Result: PASS")

    # A docs cross-reference is resolved against the document it names, by basename under docs/. The
    # bounds and blank-line checks are the whole contract when the clause quotes nothing; the
    # span-on-first-line rule joins them once the clause does quote something.
    for kind in ("span", "span-range"):
        with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
            root = Path(directory)
            doc_fixture(DOC_FIXTURES[kind])(root)
            check(f"a docs citation ({kind}) that lands on the quoted span passes", run(root), 0, "Result: PASS")

    case(
        "a docs citation whose quoted span is absent from the line fails",
        DOC_SPAN_DOC,
        replace("记的 `anchor-symbol`", "记的 `other-symbol`"),
        1,
        ["cites docs/docline-target-fixture.md:4", "does not hold the code the sentence quotes (「other-symbol」)"],
        seed=doc_fixture(DOC_FIXTURES["span"]),
    )

    case(
        "a docs citation whose quoted span sits on the next line fails",
        DOC_SPAN_DOC,
        replace("docline-target-fixture.md:4`", "docline-target-fixture.md:3`"),
        1,
        ["cites docs/docline-target-fixture.md:3", "「anchor-symbol」"],
        seed=doc_fixture(DOC_FIXTURES["span"]),
    )

    case(
        "a docs citation past the end of the target fails",
        DOC_SPAN_DOC,
        replace("docline-target-fixture.md:4`", "docline-target-fixture.md:999`"),
        1,
        ["cites docs/docline-target-fixture.md:999", "docs/docline-target-fixture.md has 5 lines, so the range is out of bounds"],
        seed=doc_fixture(DOC_FIXTURES["span"]),
    )

    case(
        "a docs citation onto a blank line fails",
        DOC_SPAN_DOC,
        replace("docline-target-fixture.md:4`", "docline-target-fixture.md:2`"),
        1,
        ["cites docs/docline-target-fixture.md:2", "at least one line in the range is blank"],
        seed=doc_fixture(DOC_FIXTURES["span"]),
    )

    # A clause whose only span is a path into another tree quotes no construct, so it is read like a
    # clause with no span at all: bounds and blank lines decide.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        doc_fixture(DOC_FIXTURES["span-path"])(root)
        check("a docs citation whose only span names other lines passes on bounds alone", run(root), 0, "Result: PASS")

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        doc_fixture(DOC_FIXTURES["spanning"], DOC_SPANNING_DOC)(root)
        check("a docs citation with no code span passes on bounds and blank lines", run(root), 0, "Result: PASS")

    # The same clause with a wrong number still fails: the exception is the span lookup, not the
    # bounds and blank-line checks.
    case(
        "a docs citation with no code span still fails on a wrong line",
        DOC_SPANNING_DOC,
        replace("docline-target-fixture.md:4`", "docline-target-fixture.md:2`"),
        1,
        ["cites docs/docline-target-fixture.md:2", "at least one line in the range is blank"],
        seed=doc_fixture(DOC_FIXTURES["spanning"], DOC_SPANNING_DOC),
    )

    case(
        "a docs citation with no code span fails past the end",
        DOC_SPANNING_DOC,
        replace("docline-target-fixture.md:4`", "docline-target-fixture.md:999`"),
        1,
        ["cites docs/docline-target-fixture.md:999", "out of bounds"],
        seed=doc_fixture(DOC_FIXTURES["spanning"], DOC_SPANNING_DOC),
    )

    # A stale number in the span form fails while the spanning form of the same sentence passes, which
    # is the difference between quoting a construct and pointing at a passage.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        doc_fixture(DOC_FIXTURES["span"])(root)
        edit(root / DOC_TARGET, insert_above("## 一段被引用的正文"))
        check("a docs citation whose target shifted by one line fails", run(root), 1,
              ["cites docs/docline-target-fixture.md:4", "「anchor-symbol」"])

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        doc_missing_fixture(root)
        check(
            "a docs citation naming a document that is not there fails",
            run(root),
            1,
            ["cites docs/docline-absent.md:4", "there is no docs/docline-absent.md under docs/"],
        )

    # A workflow the manifest does not describe is resolved against its own file. The cited range
    # spans a whole shell step, blank lines included, and the span it quotes sits inside the block, so
    # both the bounds and the blank-line rules have to hold without a first-line lookup being applied
    # to a step. The bare-file-name spelling resolves to the same file, and a citation of a workflow
    # the checkout does not hold is reported rather than skipped.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        basebin_fixture(BASEBIN_CITATION)(root)
        check("a citation of another workflow that lands on its step passes", run(root), 0, "Result: PASS")

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        basebin_bare_fixture(root)
        check("a citation of another workflow by bare file name passes", run(root), 0, "Result: PASS")

    case(
        "a citation of another workflow onto a blank line fails",
        BASEBIN_DOC,
        replace("basebin-build.yml:7-21`", "basebin-build.yml:12`"),
        1,
        [
            "cites .github/workflows/basebin-build.yml:12",
            ".github/workflows/basebin-build.yml:12; the range opens on a blank or comment-only line, "
            "so the citation names no construct",
            "Result: FAIL",
        ],
        seed=basebin_fixture(BASEBIN_CITATION),
    )

    case(
        "a citation of another workflow past its end fails",
        BASEBIN_DOC,
        replace("basebin-build.yml:7-21`", "basebin-build.yml:7-99`"),
        1,
        [
            "cites .github/workflows/basebin-build.yml:7-99",
            ".github/workflows/basebin-build.yml has 21 lines, so the range is out of bounds",
            "Result: FAIL",
        ],
        seed=basebin_fixture(BASEBIN_CITATION),
    )

    # The other direction: the same sentences are accepted above, so each failure below is the
    # mutation's and not the fixture's. A span that is not in the step, or a range that opens on the
    # step's last line and misses the script, fails on the construct lookup.
    case(
        "a citation of another workflow quoting a span the step lacks fails",
        BASEBIN_DOC,
        replace("跑 `verify-dyldhook-merge.sh`", "跑 `verify-other.sh`"),
        1,
        [
            "cites .github/workflows/basebin-build.yml:7-21",
            "no line of the cited range holds the code the sentence quotes (「verify-other.sh」)",
        ],
        seed=basebin_fixture(BASEBIN_CITATION),
    )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        basebin_missing_fixture(root)
        check(
            "a citation naming a workflow the checkout does not hold fails",
            run(root),
            1,
            [
                "cites .github/workflows/basebin-absent.yml:7",
                "this checkout holds no .github/workflows/basebin-absent.yml",
            ],
        )

    # The opening-line rule, in all three shapes it decides. A range that holds a step boundary must
    # open on one; a run-block range only has to open on code; a comment-only opening always fails.
    # Each is pinned in both directions, so the rule cannot be reduced to "opening line is non-blank"
    # without a case failing.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        drift_fixture(DRIFT_SPAN_CITATION)(root)
        check("a run-block citation off a step boundary passes", run(root), 0, "Result: PASS")

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        drift_fixture(DRIFT_STEP_CITATION)(root)
        check("a step citation that opens on its step passes", run(root), 0, "Result: PASS")
        # Deleting the blank line above the step is the one-line shift: the range now opens on
        # ``run: |`` and the next step's boundary moves inside it.
        edit(root / BASEBIN_WORKFLOW, lambda text: text.replace("    steps:\n\n      - name", "    steps:\n      - name", 1))
        check(
            "a step citation whose step slid up by one line fails",
            run(root),
            1,
            [
                "cites .github/workflows/basebin-build.yml:8-18",
                "the range holds a step boundary below its opening line, so a deleted line above it "
                "moved the step up",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        drift_fixture(DRIFT_COMMENT_CITATION)(root)
        check(
            "a citation that opens on a comment-only line fails",
            run(root),
            1,
            [
                "cites .github/workflows/basebin-build.yml:11-12",
                "the range opens on a blank or comment-only line, so the citation names no construct",
            ],
        )

    # The bare file name goes through the same resolver, so an out-of-bounds number there must fail
    # naming the resolved path. Without this case, deleting the bare branch of ``workflow_key`` leaves
    # the suite green because nothing cites a bare name that has to fail.
    case(
        "a bare-name citation past the end of the workflow fails",
        BASEBIN_DOC,
        replace("`basebin-build.yml:7-21`", "`basebin-build.yml:7-99`"),
        1,
        [
            "cites basebin-build.yml:7-99",
            ".github/workflows/basebin-build.yml has 21 lines, so the range is out of bounds",
            "Result: FAIL",
        ],
        seed=basebin_fixture(BASEBIN_BARE_CITATION),
    )

    # The patch and script rule, in both directions. A citation is resolved against the file it
    # names: in bounds and covering one non-blank line passes; past the end, on blank lines, or
    # naming a file the checkout does not hold fails. The last case is the ``../`` spelling, which
    # names the outer repository and is skipped rather than failed.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_citation_fixture(root)
        check(
            "a patch and a script citation in bounds passes",
            run(root),
            0,
            ["Result: PASS", "ok   every patch, script, tool and packaging citation in docs/ and README.md is in bounds and non-blank"],
        )
        edit(root / SOURCE_DOC, replace("patch:2-5", "patch:2-9"))
        check(
            "a patch citation past the end of the file fails",
            run(root),
            1,
            [
                "cites patches/source-citation-fixture.patch:2-9",
                "patches/source-citation-fixture.patch has 6 lines, so the range is out of bounds",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_citation_fixture(root)
        edit(root / SOURCE_DOC, replace("patch:2-5", "patch:5"))
        check(
            "a patch citation on a blank line fails",
            run(root),
            1,
            [
                "cites patches/source-citation-fixture.patch:5",
                "every line in the range is blank",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_citation_fixture(root)
        edit(root / SOURCE_DOC, replace(".sh:2", ".sh:3"))
        check(
            "a script citation on a blank line fails",
            run(root),
            1,
            [
                "cites scripts/source-citation-fixture.sh:3",
                "every line in the range is blank",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_citation_fixture(root)
        edit(root / SOURCE_DOC, replace(".sh:2", ".sh:9"))
        check(
            "a script citation past the end of the file fails",
            run(root),
            1,
            [
                "cites scripts/source-citation-fixture.sh:9",
                "scripts/source-citation-fixture.sh has 4 lines, so the range is out of bounds",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_absent_fixture(root)
        check(
            "a citation naming a patch the checkout does not hold fails",
            run(root),
            1,
            [
                "cites patches/source-citation-fixture.patch:2-5",
                "this checkout holds no patches/source-citation-fixture.patch, so the citation names no file",
                "this checkout holds no scripts/source-citation-fixture.sh, so the citation names no file",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_citation_fixture(root)
        (root / SOURCE_DOC).write_text(
            "# 引用\n\n"
            "补丁在 `../patches/source-citation-fixture.patch:2-5`，脚本在 `../../scripts/source-citation-fixture.sh:2`，"
            "同一句里还写着 `../patches/absent.patch:99`。\n",
            encoding="utf-8",
        )
        check(
            "a ../-prefixed citation is skipped rather than failed",
            run(root),
            0,
            ["Result: PASS"],
            absent="this checkout holds no ../",
        )

    # The tool and packaging directories, in both directions. A valid tool citation passes and a
    # stale one fails, and both are proven on the fixture's own nested path, so the case cannot pass
    # because the pattern happened to read some other file. The packaging citation is a single line
    # that resolves, which is the only thing that proves the directory is read at all: without a
    # match the checker reports nothing and this case's mutation would still exit 0. The last case
    # is the blank line inside the packaging file, which must fail rather than be skipped.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_tool_fixture(root)
        check(
            "a tool and a packaging citation in bounds passes",
            run(root),
            0,
            ["Result: PASS", "ok   every patch, script, tool and packaging citation in docs/ and README.md is in bounds and non-blank"],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_tool_fixture(root)
        edit(root / SOURCE_TOOL_DOC, replace("fixture.c:3-5", "fixture.c:999"))
        check(
            "a tool citation past the end of the file fails",
            run(root),
            1,
            [
                "cites tools/idevice-webkit/src/tool-citation-fixture.c:999",
                "tools/idevice-webkit/src/tool-citation-fixture.c has 5 lines, so the range is out of bounds",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_tool_fixture(root)
        (root / SOURCE_TOOL).unlink()
        check(
            "a tool citation naming a file the checkout does not hold fails",
            run(root),
            1,
            [
                "cites tools/idevice-webkit/src/tool-citation-fixture.c:3-5",
                "this checkout holds no tools/idevice-webkit/src/tool-citation-fixture.c, so the citation names no file",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_tool_fixture(root)
        edit(root / SOURCE_TOOL_DOC, replace("`tools/", "`../tools/"))
        check(
            "a ../-prefixed tools citation is skipped rather than failed",
            run(root),
            0,
            ["Result: PASS"],
            absent="this checkout holds no ../",
        )

    # A ``..`` segment inside a matched key is the one shape the nested allowance would otherwise read
    # out of tree: ``tools/../../outside.txt`` is not ``../tools/...``, so the lookbehind lets it
    # through and ``Path(repo_root) / key`` points above this checkout. The checker root is a
    # subdirectory of the temp dir and the escaping file is its sibling, so the citation still reaches
    # one level above ``--repo-root`` while both files stay inside the ``TemporaryDirectory``, which
    # removes them. It must be refused with a finding, not resolved and not silently skipped: a skip is
    # what the checker does for a ``../``-prefixed path, and that path never matches at all.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory) / "repo"
        root.mkdir()
        source_tool_fixture(root)
        (root.parent / "outside-tool-fixture.c").write_text(
            "".join(f"line {number}\n" for number in range(1, 12)), encoding="utf-8"
        )
        (root / SOURCE_TOOL_DOC).write_text(
            "# 引用\n\n见 `tools/../../outside-tool-fixture.c:5`。\n", encoding="utf-8"
        )
        check(
            "a tools citation that escapes the checkout with a .. segment fails",
            run(root),
            1,
            [
                "cites tools/../../outside-tool-fixture.c:5",
                "the path carries a .. segment, so it names a file outside this checkout rather than one of its tools/ files",
            ],
        )

    # The same escape through a deeper prefix, so the refusal cannot be a special case for ``tools/``:
    # ``packaging/sub/..`` still names a ``packaging/`` file, but the segment is what is refused and
    # the finding names the directory the citation started from.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_tool_fixture(root)
        (root / SOURCE_TOOL_DOC).write_text(
            "# 引用\n\n见 `packaging/sub/../fixture.plist:4`。\n", encoding="utf-8"
        )
        check(
            "a packaging citation with a .. segment fails",
            run(root),
            1,
            [
                "cites packaging/sub/../fixture.plist:4",
                "the path carries a .. segment, so it names a file outside this checkout rather than one of its packaging/ files",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        source_tool_fixture(root)
        edit(root / SOURCE_TOOL_DOC, replace("fixture.plist:4", "fixture.plist:3"))
        check(
            "a packaging citation on a blank line fails",
            run(root),
            1,
            [
                "cites packaging/override/fixture.plist:3",
                "every line in the range is blank",
            ],
        )

    # A citation written inside a patch is resolved against the workflow it names. The fixture patch
    # cites a workflow the suite writes itself, so no real patch or workflow edit can move these
    # numbers. Both diff columns are read: the fixture carries one citation on a ``+`` line and one
    # on a ``-`` line, and the clean case requires both to resolve. The three failures below are the
    # three a stale number takes: in bounds but off the construct, past the end, and naming a
    # workflow the checkout does not hold.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        patch_citation_fixture(PATCH_CITATION_BODY)(root)
        check(
            "a patch citation that lands on its line passes",
            run(root),
            0,
            ["Result: PASS", "ok   every workflow and README citation inside patches/ lands on the line it quotes"],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        patch_citation_fixture(PATCH_CITATION_BODY)(root)
        # Line 9 of basebin-build.yml is in bounds and holds code (``set -euo pipefail``), but not
        # the step title the clause quotes, so an opening-line-only rule would pass it.
        edit(root / PATCH_FIXTURE, replace("basebin-build.yml:7,", "basebin-build.yml:9,"))
        check(
            "a patch citation that lands in bounds but off the construct fails",
            run(root),
            1,
            [
                "cites basebin-build.yml:9",
                "does not hold the code the patch quotes (「Dump dyldhook symbols」)",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        patch_citation_fixture(PATCH_CITATION_BODY)(root)
        edit(root / PATCH_FIXTURE, replace("basebin-build.yml:14,", "basebin-build.yml:999,"))
        check(
            "a patch citation past the end of the workflow fails",
            run(root),
            1,
            [
                "cites basebin-build.yml:999",
                ".github/workflows/basebin-build.yml has 21 lines, so the range is out of bounds",
            ],
        )

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        patch_citation_fixture(PATCH_MISSING_NAME_BODY)(root)
        check(
            "a patch citation naming a workflow the checkout does not hold fails",
            run(root),
            1,
            [
                "cites .github/workflows/basebin-absent.yml:7",
                "this checkout holds no .github/workflows/basebin-absent.yml, so the citation names no workflow",
            ],
        )

    # A macro named bare rather than in backticks, which is how the two ``:77`` citations in the real
    # patches name WK_BUILD_DEPLOYMENT_TARGET. Both directions are pinned against the fixture's own
    # line 4: the assignment passes, and the neighbouring line 5, in bounds but a different macro,
    # fails.
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        patch_citation_fixture(PATCH_MACRO_BODY)(root)
        check("a patch citation naming a macro bare that lands on its assignment passes", run(root), 0, "Result: PASS")

    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        patch_citation_fixture(PATCH_MACRO_STALE_BODY)(root)
        check(
            "a patch citation naming a macro bare that lands on the neighbouring line fails",
            run(root),
            1,
            [
                "cites patch-macro-fixture.yml:5",
                "does not hold the code the patch quotes (「WK_FIXTURE_TARGET」)",
            ],
        )

    # The same number on a ``-`` line and on a ``+`` line reads identically: the diff column says
    # what the patch does to the line, not what the line says. Both stale forms below must fail on
    # the same finding, so the scan cannot be reading one column and ignoring the other.
    for column, label in (("+", "an added line"), ("-", "a removed line")):
        with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
            root = Path(directory)
            patch_citation_fixture(PATCH_STALE_BODY)(root)
            (root / PATCH_FIXTURE).write_text(
                PATCH_STALE_BODY.replace("+//", f"{column}//"), encoding="utf-8"
            )
            check(
                f"a stale citation on {label} fails",
                run(root),
                1,
                ["cites basebin-build.yml:9", "Result: FAIL"],
            )

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
