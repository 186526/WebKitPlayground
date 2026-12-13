#!/usr/bin/env python3
"""Regression tests for scripts/check-workflow-anchors.py.

Every case copies the real documents and the real workflow into a temporary checkout, so the manifest
is exercised against the text it ships with and each mutation is applied to a copy. The cases pin the
behaviours the checker needs and the scope it must not exceed:

  clean        the tree as committed passes, so the cases below fail for their mutation alone;
  commented    a construct whose only line is commented out is gone, not registered — a gate disabled
               by a leading ``#`` must not keep resolving;
  benign       a comment that quotes a registered construct adds no match, so a note written above a
               gate does not turn into an ambiguity finding;
  renamed      a step title the manifest lists and the workflow no longer carries fails;
  numbered     a line number, a step position or an absolute total written into a registration
               section fails, while the same text outside the sections is not this checker's subject;
  unnamed      a step with neither ``name`` nor ``uses`` is a legal step element, so the line scanner
               must count it and the parsed YAML must still agree.

Usage: python3 scripts/test-check-workflow-anchors.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-workflow-anchors.py"
REPO_ROOT = SCRIPT.parent.parent
WORKFLOW = ".github/workflows/build-webkit.yml"
LIQUID_GLASS_DOC = "docs/ios16-liquid-glass-deployment-gate.md"
LIQUID_GLASS_SECTION = "## 8. 工作流里的注册"
LIQUID_GLASS_STEP = "Check the Liquid Glass scroll-pocket API is behind a 26.0 deployment target"

failures: list[str] = []


def copy_tree(root: Path) -> None:
    """Copy the documents the checker reads and the workflow it resolves against."""
    shutil.copytree(REPO_ROOT / "docs", root / "docs")
    (root / ".github/workflows").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / WORKFLOW, root / WORKFLOW)


def run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo-root", str(root), "--workflow", str(root / WORKFLOW)],
        capture_output=True,
        text=True,
        check=False,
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
          once: str | None = None) -> None:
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
    print(f"PASS {label}")


def case(label: str, target: str, change, expected_status: int,
         expected: str | tuple[str, ...] = (), absent: str | None = None,
         once: str | None = None) -> None:
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        copy_tree(root)
        edit(root / target, change)
        check(label, run(root), expected_status, expected, absent, once)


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
    )

    # The same tokens outside every registered section are not the checker's subject either; a
    # document-wide scan would fail here.
    case(
        "a step position outside the sections passes",
        LIQUID_GLASS_DOC,
        lambda text: "早期记录：这是第 31 个步骤。\n\n" + text,
        0,
        "Result: PASS",
    )

    case(
        "an absolute total outside the sections passes",
        LIQUID_GLASS_DOC,
        lambda text: "早期记录：工作流一共 51 个步骤。\n\n" + text,
        0,
        "Result: PASS",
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

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
