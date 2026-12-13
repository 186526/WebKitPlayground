#!/usr/bin/env python3
"""Regression tests for scripts/check-workflow-anchors.py.

Every case copies the real documents and the real workflow into a temporary checkout, so the manifest
is exercised against the text it ships with and each mutation is applied to a copy. The cases pin the
behaviours the checker needs and the scope it must not exceed:

  clean        the registered documents as committed pass, so the cases below fail for their mutation
               alone;
  commented    a construct whose only line is commented out is gone, not registered — a gate disabled
               by a leading ``#`` must not keep resolving;
  benign       a comment that quotes a registered construct adds no match, so a note written above a
               gate does not turn into an ambiguity finding;
  renamed      a step title the manifest lists and the workflow no longer carries fails;
  numbered     a line number, a step position or an absolute total written into a registration
               section fails, while the same text outside the sections is not this checker's subject;
  unnamed      a step with neither ``name`` nor ``uses`` is a legal step element, so the line scanner
               must count it and the parsed YAML must still agree;
  citations    a full-path ``.github/workflows/build-webkit.yml:NNN`` or ``README.md:NNN`` citation
               anywhere in docs/ is resolved against the file it names: the range must exist, be
               non-blank, and hold a code span the citing clause quotes. The mutation cases run on a
               document and a README the suite writes itself, so a docs edit cannot leave them editing
               nothing; the real tree is also checked, and it must report a citation exactly when docs/
               still carries one.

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


def registered_docs() -> list[str]:
    """The documents the section scans read, taken from the checker so the two cannot disagree."""
    spec = importlib.util.spec_from_file_location("check_workflow_anchors", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return [doc for doc, _ in module.SECTIONS]


def copy_tree(root: Path) -> None:
    """Copy the documents the section scans read, the workflow, and the README they cite by line."""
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


def citation_fixture(root: Path) -> None:
    """The clean tree plus one document the test owns, holding a single resolvable citation.

    It is written at an unregistered document's path, so the section scans never read it while the
    citation scan covers every markdown file under docs/ — which is why a resolvable citation can be
    proven green, and why each mutation below edits text that nothing outside this suite can rewrite.
    """
    copy_tree(root)
    (root / BOOTSTRAP_DOC).parent.mkdir(parents=True, exist_ok=True)
    (root / BOOTSTRAP_DOC).write_text(CITATION_FIXTURE, encoding="utf-8")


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
         once: str | None = None, seed=copy_tree) -> None:
    with tempfile.TemporaryDirectory(prefix="workflow-anchors-test-") as directory:
        root = Path(directory)
        seed(root)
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

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
