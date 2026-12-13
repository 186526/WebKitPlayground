#!/usr/bin/env python3
"""Require every workflow line anchor in the registration sections to land on its construct.

The eleven documents that register their checker in .github/workflows/build-webkit.yml cite line
numbers for the flag initialisation, the precheck block, the echo line, the case arm, the post-apply
recheck and the standalone gate step. Every gate added to the workflow shifts the lines below it, so
anchors measured on an earlier tip go stale under documents written earlier. The numbers cannot be
remembered from the last mission: the workflow is 49 steps and 44 run blocks today, and a document
that still says otherwise is describing a file that no longer exists.

This script holds the manifest of (document, section, anchor, concrete line) and checks three things
for each entry:

  * the anchor token still appears in that section of the document, so a document edited back to a
    different number cannot pass against a stale manifest;
  * the workflow line the anchor names still holds the construct the document says it holds, so a
    workflow edit that moves the construct fails here instead of after a 90-minute build;
  * every line token in the section is either covered by the manifest or listed as an anchor into
    another file, so a new workflow anchor cannot be added to a section without a manifest row.

It also checks the step count and the run-block count the documents quote against the workflow, and
the 1-based step index of each standalone gate step the documents name.

Usage:
  scripts/check-workflow-anchors.py
  scripts/check-workflow-anchors.py --workflow .github/workflows/build-webkit.yml

  # exit 0: every anchor lands on its construct and every quoted count matches
  # exit 1: an anchor points at the wrong line, a count is stale, or a section gained an anchor the
  #         manifest does not list
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

STEP_TOTAL = 49
RUN_TOTAL = 44

COREGRAPHICS = "docs/ios16-coregraphics-deployment-gates.md"
LIQUID_GLASS = "docs/ios16-liquid-glass-deployment-gate.md"
SPI_AUDIT_SPLIT = "docs/ios16-spi-audit-legacy-allowlist-split.md"
SECURE_CODING = "docs/ios16-secure-coding-deployment-gates.md"
ADVANCED_PRIVACY = "docs/ios16-advanced-privacy-protections-deployment-gate.md"
VECTOR_DATA = "docs/ios16-vector-data-private-data.md"
UITOUCH_ROLLANGLE = "docs/ios16-uitouch-rollangle-gate.md"
UI_GLASS_EFFECT = "docs/ios16-ui-glass-effect-gate.md"
CONTENT_SWIPE = "docs/ios16-content-swipe-gesture-recognizer-gate.md"
CM_TAGGED = "docs/ios16-cm-tagged-buffer-group-gates.md"
IPC_TRANSLATION = "docs/ios16-ipc-message-number-translation.md"

# The heading each section carries. A renamed or renumbered section fails here, because the anchor
# manifest is filed under that title.
SECTIONS: tuple[tuple[str, str], ...] = (
    (COREGRAPHICS, "11. 工作流里的注册"),
    (LIQUID_GLASS, "8. 工作流里的注册"),
    (SPI_AUDIT_SPLIT, "9. 工作流里的注册"),
    (SECURE_CODING, "8. 工作流的注册位置与跳过条件"),
    (ADVANCED_PRIVACY, "8. 工作流的注册位置与跳过条件"),
    (VECTOR_DATA, "7. 工作流的两个判定条件与各树的答案"),
    (UITOUCH_ROLLANGLE, "6. 工作流在四个点注册"),
    (UI_GLASS_EFFECT, "9. 工作流中的四个注册点"),
    (CONTENT_SWIPE, "8. 工作流接入点"),
    (CM_TAGGED, "8. 工作流的注册方式"),
    (IPC_TRANSLATION, "4.2.1 工作流对补丁落盘结果的三条断言"),
)


@dataclass(frozen=True)
class Anchor:
    doc: str
    section: str
    token: str
    # (workflow line number, regular expression the line must match). Every pair in the tuple names
    # one line the section's anchor range covers, so the range cannot be widened without its inner
    # lines moving too.
    lines: tuple[tuple[int, str], ...]


ANCHORS: tuple[Anchor, ...] = (
    Anchor(
        COREGRAPHICS,
        "11. 工作流里的注册",
        ":643-644",
        (
            (643, r"ref_needs_coregraphics_gate=0"),
            (644, r"ref_needs_coregraphics_spi_allowlist=0"),
        ),
    ),
    Anchor(
        COREGRAPHICS,
        "11. 工作流里的注册",
        ":961-991",
        (
            (961, r"if \[ -f WebKit/Source/WTF/wtf/PlatformHave\.h \]; then"),
            (963, r"check-coregraphics-deployment-gates\.py --needs-gate"),
            (982, r"check-coregraphics-deployment-gates\.py --needs-allowlist"),
            (991, r"^\s*fi$"),
        ),
    ),
    Anchor(
        COREGRAPHICS,
        "11. 工作流里的注册",
        ":1348-1349",
        (
            (1348, r"the CoreGraphics colour-matrix and PDF area-of-interest gate patches"),
            (1349, r"the CoreGraphics SPI allowlist patch is required"),
        ),
    ),
    Anchor(
        COREGRAPHICS,
        "11. 工作流里的注册",
        ":1545",
        (
            (
                1545,
                r"ios16-cgstyle-colormatrix-blur-gate\.patch\|"
                r"ios16-coregraphics-pdf-area-of-interest-gate\.patch\)",
            ),
        ),
    ),
    Anchor(
        COREGRAPHICS,
        "11. 工作流里的注册",
        ":1559",
        ((1559, r"ios16-spi-audit-legacy-coregraphics-symbols\.patch\)"),),
    ),
    Anchor(
        COREGRAPHICS,
        "11. 工作流里的注册",
        ":2011-2026",
        (
            (2011, r'basename "\$p"\)" = ios16-cgstyle-colormatrix-blur-gate\.patch'),
            (2012, r"check-coregraphics-deployment-gates\.py"),
            (2019, r'basename "\$p"\)" = ios16-coregraphics-pdf-area-of-interest-gate\.patch'),
            (2020, r"check-coregraphics-deployment-gates\.py"),
            (2026, r"^\s*fi$"),
        ),
    ),
    Anchor(
        COREGRAPHICS,
        "11. 工作流里的注册",
        ":2072-2079",
        (
            (2072, r'basename "\$p"\)" = ios16-spi-audit-legacy-coregraphics-symbols\.patch'),
            (2073, r"check-coregraphics-deployment-gates\.py"),
            (2079, r"^\s*fi$"),
        ),
    ),
    Anchor(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        ":638",
        ((638, r"ref_needs_liquid_glass_gate=0"),),
    ),
    Anchor(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        ":1190-1201",
        (
            (1190, r"if \[ -f WebKit/Source/WTF/wtf/PlatformHave\.h \]; then"),
            (1192, r"check-liquid-glass-gate\.py --needs-gate"),
            (1196, r"ref_needs_liquid_glass_gate=1"),
        ),
    ),
    Anchor(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        ":1343",
        ((1343, r"the Liquid Glass deployment-target gate is required"),),
    ),
    Anchor(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        ":1798-1811",
        (
            (1798, r"ios16-liquid-glass-deployment-gate\.patch\)"),
            (1805, r'ref_needs_liquid_glass_gate" != 1'),
        ),
    ),
    Anchor(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        ":1993-2000",
        (
            (1993, r'basename "\$p"\)" = ios16-liquid-glass-deployment-gate\.patch'),
            (1994, r"check-liquid-glass-gate\.py"),
        ),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":634",
        ((634, r"ref_needs_spi_audit_legacy_split=0"),),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":1169-1173",
        (
            (1169, r"if \[ -f WebKit/Source/WebCore/Configurations/AllowedSPI-legacy\.toml \] && \\"),
            (1170, r"check-allowedspi-legacy-split\.py --needs-patch"),
            (1172, r"ref_needs_spi_audit_legacy_split=1"),
        ),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":1339",
        ((1339, r"the WebCore SPI audit allowlist split is required"),),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":1719",
        ((1719, r"ios16-spi-audit-legacy-allowlist-split\.patch\)"),),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":1727-1732",
        (
            (1727, r'ref_needs_spi_audit_legacy_split" != 1'),
            (1730, r"REQUIRED PATCH DOES NOT APPLY"),
            (1731, r"exit 1"),
        ),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":1941-1947",
        (
            (1941, r'basename "\$p"\)" = ios16-spi-audit-legacy-allowlist-split\.patch'),
            (1942, r"check-allowedspi-legacy-split\.py"),
        ),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":2385",
        ((2385, r"- name: Check the WebCore SPI allowlist gates the six legacy names behind iOS 17\.0"),),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":2421",
        ((2421, r"- name: Check the advanced privacy protections macro is off at an iOS 16 deployment target"),),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":2442",
        ((2442, r"- name: Check the window scene geometry reads are unreachable from the 16\.1 build"),),
    ),
    Anchor(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        ":2458",
        ((2458, r"- name: Check the scroll indicator color sends are behind a capability test"),),
    ),
    Anchor(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        ":645",
        ((645, r"ref_needs_secure_coding_gates=0"),),
    ),
    Anchor(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        ":1005-1015",
        (
            (1005, r"if \[ -f WebKit/Source/WTF/wtf/PlatformHave\.h \]; then"),
            (1007, r"check-secure-coding-deployment-gates\.py --needs-gate"),
            (1010, r"ref_needs_secure_coding_gates=1"),
        ),
    ),
    Anchor(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        ":1350",
        ((1350, r"the secure coding deployment gate patches are required"),),
    ),
    Anchor(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        ":1573",
        ((1573, r"ios16-secure-coding-nsurlrequest-gate\.patch\)"),),
    ),
    Anchor(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        ":1587",
        ((1587, r"ios16-secure-coding-protectionspace-gate\.patch\)"),),
    ),
    Anchor(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        ":2080-2099",
        (
            (2080, r"# The two secure coding patches need the same proof, one macro each"),
            (2084, r'basename "\$p"\)" = ios16-secure-coding-nsurlrequest-gate\.patch'),
            (2085, r"check-secure-coding-deployment-gates\.py"),
            (2092, r'basename "\$p"\)" = ios16-secure-coding-protectionspace-gate\.patch'),
            (2093, r"check-secure-coding-deployment-gates\.py"),
            (2099, r"^\s*fi$"),
        ),
    ),
    Anchor(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        ":2636-2659",
        (
            (2636, r"- name: Check both secure coding macros follow their deployment-target clauses"),
            (2658, r"check-secure-coding-deployment-gates\.py"),
        ),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":897",
        ((897, r"check-advanced-privacy-protections-gate\.py --needs-gate"),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":919",
        ((919, r"check-ui-window-scene-geometry-coordinate-space\.py --needs-gate"),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":939",
        ((939, r"check-uikit-scrollbar-color-guard\.py --needs-guard"),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":1170",
        ((1170, r"check-allowedspi-legacy-split\.py --needs-patch"),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":1953",
        ((1953, r'basename "\$p"\)" = ios16-advanced-privacy-protections-deployment-gate\.patch'),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":1973",
        ((1973, r'basename "\$p"\)" = ios16-ui-window-scene-geometry-coordinate-space-gate\.patch'),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":1981",
        ((1981, r'basename "\$p"\)" = ios16-uiscrollview-scroll-indicator-color-guard\.patch'),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":1941",
        ((1941, r'basename "\$p"\)" = ios16-spi-audit-legacy-allowlist-split\.patch'),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":2421",
        ((2421, r"- name: Check the advanced privacy protections macro is off at an iOS 16 deployment target"),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":2442",
        ((2442, r"- name: Check the window scene geometry reads are unreachable from the 16\.1 build"),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":2458",
        ((2458, r"- name: Check the scroll indicator color sends are behind a capability test"),),
    ),
    Anchor(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        ":2385",
        ((2385, r"- name: Check the WebCore SPI allowlist gates the six legacy names behind iOS 17\.0"),),
    ),
    Anchor(
        VECTOR_DATA,
        "6. 补丁的 hunk 上下文跨过了两棵树的分歧点",
        ":1875",
        ((1875, r"git -C WebKit apply --unidiff-zero -v \"\$PWD/\$p\""),),
    ),
    Anchor(
        VECTOR_DATA,
        "7. 工作流的两个判定条件与各树的答案",
        ":1029-1035",
        (
            (1029, r"if grep -qF 'magicCookie\.data\(\)'"),
            (1034, r"ref_needs_vector_data_gates=1"),
        ),
    ),
    Anchor(
        VECTOR_DATA,
        "7. 工作流的两个判定条件与各树的答案",
        ":1615-1630",
        (
            (1615, r"ios16-vector-data-private-callers\.patch\)"),
            (1625, r"does not write a Vector through the private data\(\)"),
        ),
    ),
)


@dataclass(frozen=True)
class StepIndex:
    doc: str
    section: str
    token: str
    title: str
    index: int


STEP_INDEXES: tuple[StepIndex, ...] = (
    StepIndex(COREGRAPHICS, "11. 工作流里的注册", ":2599", "Check the CoreGraphics macros are off at an iOS 16 deployment target", 33),
    StepIndex(COREGRAPHICS, "11. 工作流里的注册", ":2621", "Check the CoreGraphics SPI names are gated in the legacy allowlists", 34),
    StepIndex(LIQUID_GLASS, "8. 工作流里的注册", ":2472", "Check the Liquid Glass scroll-pocket API is behind a 26.0 deployment target", 28),
    StepIndex(SPI_AUDIT_SPLIT, "9. 工作流里的注册", ":2385", "Check the WebCore SPI allowlist gates the six legacy names behind iOS 17.0", 24),
    StepIndex(SPI_AUDIT_SPLIT, "9. 工作流里的注册", ":2421", "Check the advanced privacy protections macro is off at an iOS 16 deployment target", 25),
    StepIndex(SPI_AUDIT_SPLIT, "9. 工作流里的注册", ":2442", "Check the window scene geometry reads are unreachable from the 16.1 build", 26),
    StepIndex(SPI_AUDIT_SPLIT, "9. 工作流里的注册", ":2458", "Check the scroll indicator color sends are behind a capability test", 27),
    StepIndex(SECURE_CODING, "8. 工作流的注册位置与跳过条件", ":2636", "Check both secure coding macros follow their deployment-target clauses", 35),
)

# Tokens in these sections that cite a line in another file, not the workflow. They stay out of the
# completeness scan; every other line token must have a manifest row.
FOREIGN_ANCHORS: dict[tuple[str, str], frozenset[str]] = {
    (VECTOR_DATA, "7. 工作流的两个判定条件与各树的答案"): frozenset({":397", ":85", ":356"}),
}

COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(\d+)\s*个步骤"),
    re.compile(r"(\d+)\s*个\s*`run:`\s*块"),
    re.compile(r"(\d+)\s*个带\s*`run:`\s*块"),
)


def read_documents(repo_root: Path) -> dict[str, list[str]]:
    texts: dict[str, list[str]] = {}
    for doc, _ in SECTIONS:
        path = repo_root / doc
        if not path.is_file():
            raise SystemExit(f"Error: {path} not found")
        texts[doc] = path.read_text(encoding="utf-8").splitlines()
    return texts


def section_bounds(lines: list[str], heading: str) -> tuple[int, int] | None:
    start = None
    level = 0
    for index, line in enumerate(lines):
        match = re.match(r"^(#{2,4})\s+(.*)$", line)
        if not match:
            continue
        if start is None:
            if match.group(2).strip() == heading:
                start = index
                level = len(match.group(1))
            continue
        if len(match.group(1)) <= level:
            return start, index
    if start is None:
        return None
    return start, len(lines)


def section_text(lines: list[str], heading: str) -> str | None:
    bounds = section_bounds(lines, heading)
    if bounds is None:
        return None
    return "\n".join(lines[bounds[0] : bounds[1]])


def workflow_steps(lines: list[str]) -> list[tuple[int, str]]:
    steps: list[tuple[int, str]] = []
    for number, line in enumerate(lines, 1):
        match = re.match(r"^      - (?:name|uses):\s*(.*)$", line)
        if match:
            steps.append((number, match.group(1).strip()))
    return steps


def workflow_run_blocks(lines: list[str]) -> int:
    return sum(1 for line in lines if re.match(r"^\s*run:", line))


def check_anchor(anchor: Anchor, workflow: list[str], texts: dict[str, list[str]]) -> list[str]:
    failures: list[str] = []
    text = section_text(texts[anchor.doc], anchor.section)
    if text is None:
        return [f"{anchor.doc}: section 「{anchor.section}」 not found"]

    if anchor.token not in text:
        failures.append(
            f"{anchor.doc} §{anchor.section}: anchor {anchor.token} is not in the section, so the "
            f"manifest and the document disagree"
        )

    for number, pattern in anchor.lines:
        if number > len(workflow):
            failures.append(f"{anchor.token}: workflow has only {len(workflow)} lines, no line {number}")
            continue
        line = workflow[number - 1]
        if not re.search(pattern, line):
            failures.append(
                f"{anchor.token}: workflow:{number} does not match /{pattern}/: {line.strip()[:100]}"
            )
    return failures


def check_step_index(entry: StepIndex, steps: list[tuple[int, str]], texts: dict[str, list[str]]) -> list[str]:
    text = section_text(texts[entry.doc], entry.section)
    if text is None:
        return [f"{entry.doc}: section 「{entry.section}」 not found"]
    failures: list[str] = []
    if entry.token not in text:
        failures.append(f"{entry.doc} §{entry.section}: step anchor {entry.token} is not in the section")
    matches = [(number, title) for number, title in steps if title == entry.title]
    if not matches:
        return failures + [f"workflow has no step named 「{entry.title}」"]
    number, title = matches[0]
    index = [position for position, (_, candidate) in enumerate(steps, 1) if candidate == title][0]
    if entry.token != f":{number}":
        failures.append(
            f"{entry.doc} §{entry.section}: {title} is at workflow:{number}, but the document says {entry.token}"
        )
    if index != entry.index:
        failures.append(f"{title} is step {index} (1-based), but the document says {entry.index}")
    return failures


def check_counts(texts: dict[str, list[str]]) -> list[str]:
    failures: list[str] = []
    # An ordinal such as 「第 28 个步骤」 names a position, not a total; strip it before scanning so
    # it is not read as a step count.
    strip_ordinal = re.compile(r"第\s*\d+\s*个步骤")
    for doc, _ in SECTIONS:
        for number, line in enumerate(texts[doc], 1):
            line = strip_ordinal.sub("", line)
            for pattern in COUNT_PATTERNS:
                for match in pattern.finditer(line):
                    claimed = int(match.group(1))
                    expected = STEP_TOTAL if "步骤" in match.group(0) else RUN_TOTAL
                    if claimed != expected:
                        failures.append(
                            f"{doc}:{number}: claims {claimed} in 「{match.group(0)}」, measured {expected}"
                        )
    return failures


def check_completeness(anchor_list: tuple[Anchor, ...], texts: dict[str, list[str]]) -> list[str]:
    covered: dict[tuple[str, str], set[str]] = {}
    for anchor in anchor_list:
        covered.setdefault((anchor.doc, anchor.section), set()).add(anchor.token)
    for entry in STEP_INDEXES:
        covered.setdefault((entry.doc, entry.section), set()).add(entry.token)

    failures: list[str] = []
    for doc, heading in SECTIONS:
        text = section_text(texts[doc], heading)
        if text is None:
            continue
        ignored = FOREIGN_ANCHORS.get((doc, heading), frozenset())
        for token in re.findall(r":\d+(?:-\d+)?(?![\d])", text):
            if token in covered.get((doc, heading), set()) or token in ignored:
                continue
            failures.append(
                f"{doc} §{heading}: anchor {token} has no manifest row and is not a foreign-file anchor"
            )
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check the workflow line anchors the registration documents cite."
    )
    parser.add_argument(
        "--workflow",
        type=Path,
        default=Path(".github/workflows/build-webkit.yml"),
        help="the workflow file the anchors point into",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="the checkout the documents are read from",
    )
    args = parser.parse_args()

    workflow_path = args.workflow if args.workflow.is_file() else args.repo_root / args.workflow
    if not workflow_path.is_file():
        raise SystemExit(f"Error: {workflow_path} not found")
    workflow = workflow_path.read_text(encoding="utf-8").splitlines()
    texts = read_documents(args.repo_root)

    failures: list[str] = []

    print(f"== {workflow_path} ({len(workflow)} lines)")
    steps = workflow_steps(workflow)
    run_blocks = workflow_run_blocks(workflow)
    if len(steps) != STEP_TOTAL:
        failures.append(f"workflow has {len(steps)} steps, the manifest expects {STEP_TOTAL}")
    if run_blocks != RUN_TOTAL:
        failures.append(f"workflow has {run_blocks} run blocks, the manifest expects {RUN_TOTAL}")

    for anchor in ANCHORS:
        found = check_anchor(anchor, workflow, texts)
        if found:
            failures.extend(found)
        else:
            print(f"ok   {anchor.doc} §{anchor.section} {anchor.token}")

    for entry in STEP_INDEXES:
        found = check_step_index(entry, steps, texts)
        if found:
            failures.extend(found)
        else:
            print(f"ok   {entry.doc} §{entry.section} step {entry.token} is step {entry.index}")

    count_failures = check_counts(texts)
    failures.extend(count_failures)
    if not count_failures:
        print(f"ok   every quoted count is {STEP_TOTAL} steps and {RUN_TOTAL} run blocks")

    completeness = check_completeness(ANCHORS, texts)
    failures.extend(completeness)
    if not completeness:
        print("ok   every line anchor in the eleven sections has a manifest row")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
