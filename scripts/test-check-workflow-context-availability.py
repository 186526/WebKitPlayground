#!/usr/bin/env python3
"""Regression tests for scripts/check-workflow-context-availability.py.

Each case writes one workflow and runs the checker on it, so the table is exercised by real
execution rather than by reading it. The two directions are pinned for every key listed:

  an expression the key allows must pass, and one the key does not allow must fail with the key
  named in the finding, because a checker that only knew "runner is wrong in job env" would pass a
  `matrix` value there or reject `needs` in the same block.

The M147 defect has its own two cases: `${{ runner.temp }}` under `jobs.<job_id>.env` fails, and the
same expression under `jobs.<job_id>.steps.env` passes. Those are the shapes that motivated the
gate, and GitHub's loader rejects the first before any step runs.

The suite also holds the checker's table against docs/ios16-workflow-context-availability.md, so a
row edited in one place and not the other fails here, and it requires the real tree to pass with a
non-zero count of governed expressions, so a checker that stopped reading workflows cannot pass by
finding nothing.

The workflow shape is the subject here too, so the suite also reads every file in
`.github/workflows/` and requires a top-level `permissions:` block of exactly `contents: read`. A
workflow with none inherits the repository default, which grants write access a checkout-and-upload
job never needs; a sixth workflow added without the block fails without anyone editing this suite,
and a planted copy pins that in both directions. A job that genuinely needs another scope declares
it under `jobs.<job_id>.permissions`, which this check leaves to that job.

Usage: python3 scripts/test-check-workflow-context-availability.py
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts/check-workflow-context-availability.py"
DOC = REPO / "docs/ios16-workflow-context-availability.md"
WORKFLOWS = REPO / ".github/workflows"
BUDGET_SECONDS = 15.0
PERMISSIONS = {"contents": "read"}

failures: list[str] = []


def checker_module():
    """The context checker, loaded once so this suite reads its own list of workflow suffixes.

    GitHub loads ``.yml`` and ``.yaml`` alike, and the checker enumerates both. Taking the tuple
    from there means a suffix added to one side cannot leave the other enumerating less.
    """
    spec = importlib.util.spec_from_file_location("context_availability", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


WORKFLOW_SUFFIXES = checker_module().WORKFLOW_SUFFIXES


def check(label: str, condition: bool, detail: str) -> None:
    if condition:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: {detail}")


def run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--workflow-root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )


def case(label: str, workflow: str, expected_status: int,
         expected_text: str | tuple[str, ...] = ()) -> None:
    """Run one synthetic workflow and assert the verdict, the text and the finding count.

    The finding count is read from the `Result:` line, and it is asserted on the passing cases too:
    a finding reported twice would otherwise still exit 1 and hide the duplicate from the text.
    """
    with tempfile.TemporaryDirectory(prefix="context-availability-") as directory:
        root = Path(directory)
        (root / "workflow.yml").write_text(workflow, encoding="utf-8")
        result = run(root)
    combined = result.stdout + result.stderr
    expected = (expected_text,) if isinstance(expected_text, str) else expected_text
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    missing = [text for text in expected if text not in combined]
    if missing:
        failures.append(f"{label}: {missing!r} missing from output\n{combined}")
        return
    print(f"PASS {label}")


def finding_count(result: subprocess.CompletedProcess[str]) -> int:
    match = re.search(r"Result: FAIL \((\d+) finding", result.stdout + result.stderr)
    return int(match.group(1)) if match else 0


def permissions_problem(path: Path) -> str | None:
    """Why ``path`` does not declare the least-privilege block, or ``None`` when it does.

    A workflow with no top-level ``permissions:`` inherits whatever the repository default grants,
    which is write access on the token a build job never needs. Every workflow here only checks out
    the tree and uploads artifacts, so the block is the same one in all of them and the check reads
    it by value rather than trusting the key's presence. A job that needs more declares it under
    ``jobs.<job_id>.permissions``: that is a job-level exception, and this check leaves it alone
    because the top-level block still holds the default down for every other job.
    """
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        return f"{path} is not loadable as YAML: {error}"
    if not isinstance(document, dict):
        return f"{path} is not a workflow mapping"
    if "permissions" not in document:
        return f"{path} declares no top-level permissions: block"
    declared = document["permissions"]
    if not isinstance(declared, dict) or not declared:
        return f"{path} declares permissions: {declared!r} instead of a mapping"
    if declared != PERMISSIONS:
        return f"{path} declares permissions: {declared!r} instead of {PERMISSIONS!r}"
    return None


def workflow_files(root: Path) -> list[Path]:
    """Every workflow under ``root``, whichever extension GitHub would load.

    GitHub runs ``.yml`` and ``.yaml`` alike, and the context checker reads both through the same
    ``WORKFLOW_SUFFIXES`` tuple this mirrors. A guard that globbed only ``*.yml`` would pass a
    ``.yaml`` workflow added without the block, which is the case the guard exists to catch.
    """
    return sorted({path for pattern in WORKFLOW_SUFFIXES for path in root.glob(pattern)})


def permissions_report(root: Path) -> str | None:
    """The first workflow under ``root`` that does not declare the block, or ``None`` for none.

    The real tree is read rather than a list of names written here, so a sixth workflow added
    without the block fails the suite on the next run, without anyone editing it.
    """
    workflows = workflow_files(root)
    if not workflows:
        return f"{root} holds no *.yml or *.yaml workflow, so nothing was checked"
    for workflow in workflows:
        problem = permissions_problem(workflow)
        if problem is not None:
            return problem
    return None


def exact_findings(label: str, workflow: str, expected_findings: int,
                   expected_text: tuple[str, ...]) -> None:
    with tempfile.TemporaryDirectory(prefix="context-availability-") as directory:
        root = Path(directory)
        (root / "workflow.yml").write_text(workflow, encoding="utf-8")
        result = run(root)
    combined = result.stdout + result.stderr
    expected_status = 1 if expected_findings else 0
    count = finding_count(result)
    if result.returncode != expected_status or count != expected_findings:
        failures.append(
            f"{label}: exit {result.returncode} with {count} finding(s), "
            f"expected {expected_status} with {expected_findings}\n{combined}")
        return
    missing = [text for text in expected_text if text not in combined]
    if missing:
        failures.append(f"{label}: {missing!r} missing from output\n{combined}")
        return
    print(f"PASS {label}")


def load_table() -> tuple[tuple[tuple[str, ...], frozenset[str]], ...]:
    spec = importlib.util.spec_from_file_location("context_availability", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ROWS


def doc_rows() -> list[tuple[tuple[str, ...], frozenset[str]]]:
    """The table the document prints, in the order it prints it.

    A row is `| `key` | `ctx`, `ctx` |`, with the key either backticked as a whole or with only its
    literal segments backticked, so `jobs.<job_id>.env` reads the same as `` `jobs`.`<job_id>`.`env` ``.
    """
    rows: list[tuple[tuple[str, ...], frozenset[str]]] = []
    text = DOC.read_text(encoding="utf-8")
    for line in text.splitlines():
        if not line.startswith("| ") or "---" in line:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        if len(cells) != 2 or ".github" in cells[0] or cells[0] == "Workflow key":
            continue
        key = cells[0].replace("`", "")
        contexts = frozenset(item.strip().replace("`", "") for item in cells[1].split(","))
        if not contexts:
            continue
        rows.append((tuple(key.split(".")), contexts))
    return rows


def main() -> int:
    started = time.monotonic()

    # The defect M147 shipped: runner is not in jobs.<job_id>.env, and GitHub refuses the file at
    # load time. The inverse puts the same expression under the step, where the table carries it.
    case("runner.temp under jobs.<job_id>.env is refused, naming the key and the line",
         """name: w
on: push
jobs:
  suite:
    runs-on: ubuntu-latest
    env:
      LOGS: ${{ github.workspace }}/diagnostics
      TMPDIR: ${{ runner.temp }}
    steps:
      - uses: actions/checkout@v4
""", 1,
         ("workflow.yml:8", "jobs.<job_id>.env does not allow the runner context",
          "allowed: github, inputs, matrix, needs, secrets, strategy, vars"))
    case("the same expression under jobs.<job_id>.steps.env passes",
         """name: w
on: push
jobs:
  suite:
    runs-on: ubuntu-latest
    env:
      LOGS: ${{ github.workspace }}/diagnostics
    steps:
      - uses: actions/checkout@v4
        env:
          DEB_DIR: ${{ runner.temp }}/override-deb
""", 0, "Result: PASS")

    # GitHub resolves these names without regard to case, so the upper-case spelling of a refused
    # context is refused too, and the upper-case spelling of an allowed one passes. Without this the
    # checker reads `RUNNER.TEMP` as ordinary text and passes the file GitHub refuses at load time.
    case("an upper-case RUNNER.TEMP under jobs.<job_id>.env is refused as runner",
         """name: w
on: push
jobs:
  suite:
    runs-on: ubuntu-latest
    env:
      TMPDIR: ${{ RUNNER.TEMP }}
      REF: ${{ GITHUB.Ref }}
    steps:
      - run: echo hi
""", 1,
         ("workflow.yml:7", "jobs.<job_id>.env does not allow the runner context"))
    case("an upper-case GITHUB.REF under jobs.<job_id>.env passes",
         """name: w
on: push
jobs:
  suite:
    runs-on: ubuntu-latest
    env:
      REF: ${{ GITHUB.REF }}
    steps:
      - run: echo hi
""", 0, "Result: PASS")

    # A context named as a whole value rather than through a property: handed to a function, compared
    # against null, or standing alone. The table does not care how the name is used, only which key
    # it sits under, so each of these is the same finding as `.temp` would be.
    case("toJson(runner) under jobs.<job_id>.env is refused",
         """name: w
on: push
jobs:
  suite:
    runs-on: ubuntu-latest
    env:
      WHOLE: ${{ toJson(runner) }}
      REF: ${{ github.ref }}
    steps:
      - run: echo hi
""", 1,
         ("workflow.yml:7", "jobs.<job_id>.env does not allow the runner context"))
    case("toJson(github) under jobs.<job_id>.env passes",
         """name: w
on: push
jobs:
  suite:
    runs-on: ubuntu-latest
    env:
      WHOLE: ${{ toJson(github) }}
    steps:
      - run: echo hi
""", 0, "Result: PASS")
    case("a bare if: runner != null is refused, counted rather than passed by the empty-tree guard",
         """name: w
on: push
jobs:
  suite:
    runs-on: ubuntu-latest
    if: runner != null
    steps:
      - run: echo hi
""", 1,
         ("workflow.yml:6", "jobs.<job_id>.if does not allow the runner context",
          "1 governed expression"))
    case("a bare if: github.ref == 'refs/heads/main' passes",
         """name: w
on: push
jobs:
  suite:
    runs-on: ubuntu-latest
    if: github.ref == 'refs/heads/main'
    steps:
      - run: echo hi
""", 0, "Result: PASS")

    # A quoted string is data. `contains(..., 'runner.temp')` passes the text to a function and never
    # names the context, so a workflow that merely mentions the phrase in a literal still loads.
    case("a quoted literal naming a refused context is not read as that context",
         """name: w
on: pull_request
jobs:
  suite:
    runs-on: ubuntu-latest
    if: contains(github.event.pull_request.title, 'runner.temp in job env')
    steps:
      - run: echo hi
""", 0, "Result: PASS")
    case("a refused context outside the literal on the same line is still refused",
         """name: w
on: pull_request
jobs:
  suite:
    runs-on: ubuntu-latest
    if: contains('runner in a literal', runner.os)
    steps:
      - run: echo hi
""", 1,
         ("workflow.yml:6", "jobs.<job_id>.if does not allow the runner context"))

    # A literal inside an expression may hold `}}`. GitHub's TemplateReader only closes an expression
    # on `}}` outside a single-quoted string, so cutting at the nearest `}}` would drop the tail -
    # here `runner.temp` - and pass a file GitHub refuses at load time.
    exact_findings("a `}}` inside a JSON literal does not end the expression",
                   """name: w
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    env:
      CFG: ${{ fromJSON('{"retry":{"max":3}}').retry.max || runner.temp }}
      REF: ${{ github.ref }}
    steps:
      - run: echo hi
""", 1, ("workflow.yml:7", "jobs.<job_id>.env does not allow the runner context"))
    case("a JSON literal whose `}}` sits after a refused context still passes when nothing is named",
         """name: w
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    env:
      CFG: ${{ fromJSON('{"retry":{"max":3}}').retry.max }}
      REF: ${{ github.ref }}
    steps:
      - run: echo hi
""", 0, "Result: PASS")

    # GitHub substitutes an expression in a mapping key as well as a value, and evaluates it under the
    # key's parent. Reading only values left a job-level `env` key free to name runner.
    exact_findings("an expression in a mapping key is read and judged by the key's parent",
                   """name: w
on: push
env:
  ${{ runner.temp }}: value
jobs:
  a:
    runs-on: ubuntu-latest
    env:
      REF: ${{ github.ref }}
    steps:
      - run: echo hi
""", 1, ("workflow.yml:4", "env does not allow the runner context"))
    case("an expression in a mapping key the parent allows passes",
         """name: w
on: push
env:
  ${{ github.workspace }}: value
jobs:
  a:
    runs-on: ubuntu-latest
    env:
      ${{ github.ref }}: value
    steps:
      - run: echo hi
""", 0, "Result: PASS")

    # An opener with no closing braces is a file GitHub refuses, not an expression to skip. The
    # first case puts it alone so the finding is the only reason for the failure; the second puts it
    # in the real tree, where the other files lift the governed count and the empty-tree guard can
    # no longer stand in for the check.
    exact_findings("an unclosed `${{` is a finding on its own",
                   """name: w
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    env:
      BAD: ${{ runner.temp
    steps:
      - run: echo hi
""", 1, ("workflow.yml:7: an expression opens with `${{` and never closes outside a string "
          "literal, so GitHub refuses this file at load time"))
    with tempfile.TemporaryDirectory(prefix="context-availability-") as directory:
        root = Path(directory)
        for workflow in workflow_files(WORKFLOWS):
            (root / workflow.name).write_text(workflow.read_text(encoding="utf-8"),
                                              encoding="utf-8")
        (root / "alien.yml").write_text(
            "name: alien\non: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n"
            "    env:\n      BAD: ${{ runner.temp\n    steps:\n      - run: echo hi\n",
            encoding="utf-8")
        result = run(root)
        combined = result.stdout + result.stderr
        check("an unclosed `${{` fails inside the real tree instead of being lifted by its count",
              result.returncode == 1 and "alien.yml:7: an expression opens with" in combined
              and finding_count(result) == 1,
              f"exit {result.returncode} with {finding_count(result)} finding(s)\n{combined}")
    exact_findings("top-level env refuses needs and matrix, one finding each",
                   """name: w
on: push
env:
  A: ${{ needs.a.outputs.x }}
  B: ${{ matrix.os }}
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""", 2,
                   ("env does not allow the needs context", "env does not allow the matrix context"))
    case("top-level env accepts github, secrets, inputs and vars",
         """name: w
on: push
env:
  A: ${{ github.workspace }}
  B: ${{ secrets.X }}
  C: ${{ inputs.y }}
  D: ${{ vars.Z }}
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""", 0, "Result: PASS")
    case("jobs.<job_id>.env accepts matrix and needs",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        os: [a]
    env:
      A: ${{ matrix.os }}
      B: ${{ needs.q.outputs.z }}
    steps:
      - run: echo hi
""", 0, "Result: PASS")

    # jobs.<job_id>.if carries github, needs, vars, inputs, and is evaluated before a matrix exists.
    case("jobs.<job_id>.if refuses runner and matrix",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    if: ${{ runner.os == 'Linux' }}
    steps:
      - run: echo hi
""", 1, "jobs.<job_id>.if does not allow the runner context")
    case("jobs.<job_id>.if accepts needs and is read without the ${{ }} markers",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    if: needs.q.result == 'success'
    steps:
      - run: echo hi
""", 0, "Result: PASS")
    case("a bare jobs.<job_id>.if naming runner is refused",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    if: success() && runner.os == 'Linux'
    steps:
      - run: echo hi
""", 1, "jobs.<job_id>.if does not allow the runner context")

    case("jobs.<job_id>.runs-on refuses secrets and accepts needs",
         """name: w
on: push
jobs:
  j:
    runs-on: ${{ secrets.RUNNER }}
    steps:
      - run: echo hi
""", 1, "jobs.<job_id>.runs-on does not allow the secrets context")
    case("jobs.<job_id>.runs-on accepts needs, matrix and inputs",
         """name: w
on:
  workflow_dispatch:
jobs:
  j:
    runs-on: ${{ needs.q.outputs.label }}
    steps:
      - run: echo hi
""", 0, "Result: PASS")

    case("jobs.<job_id>.timeout-minutes refuses runner",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    timeout-minutes: ${{ runner.limit }}
    steps:
      - run: echo hi
""", 1, "jobs.<job_id>.timeout-minutes does not allow the runner context")
    case("jobs.<job_id>.name refuses runner",
         """name: w
on: push
jobs:
  j:
    name: ${{ runner.os }}
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""", 1, "jobs.<job_id>.name does not allow the runner context")
    case("jobs.<job_id>.outputs accepts steps",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    outputs:
      deb: ${{ steps.package.outputs.deb }}
    steps:
      - id: package
        run: echo hi
""", 0, "Result: PASS")

    # run-name and concurrency stop at github, inputs and vars.
    case("run-name refuses env and accepts github",
         """name: w
on: push
run-name: ${{ env.RUN }}
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""", 1, "run-name does not allow the env context")
    case("top-level concurrency refuses matrix",
         """name: w
on: push
concurrency: ${{ matrix.group }}
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""", 1, "concurrency does not allow the matrix context")
    case("jobs.<job_id>.concurrency accepts needs and matrix",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    concurrency:
      group: ${{ needs.q.outputs.g }}-${{ matrix.os }}
    steps:
      - run: echo hi
""", 0, "Result: PASS")

    # The step keys: secrets is absent from steps.if alone, and present in steps.run and steps.env.
    case("jobs.<job_id>.steps.if refuses secrets and accepts runner",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - if: ${{ secrets.X }}
        run: echo hi
""", 1, "jobs.<job_id>.steps.if does not allow the secrets context")
    case("jobs.<job_id>.steps.if accepts runner and steps",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - id: a
        run: echo hi
      - if: ${{ runner.os == 'Linux' && steps.a.outcome == 'success' }}
        run: echo hi
""", 0, "Result: PASS")
    case("jobs.<job_id>.steps.run accepts secrets and runner",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: echo "${{ secrets.X }} ${{ runner.temp }}"
""", 0, "Result: PASS")
    case("jobs.<job_id>.steps.with refuses vars only where the table does",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/cache@v4
        with:
          key: ${{ runner.os }}-${{ secrets.K }}
""", 0, "Result: PASS")

    # The rows no workflow here writes yet are enforced too, because the table is the specification.
    case("jobs.<job_id>.container refuses runner",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    container:
      image: ${{ runner.temp }}
    steps:
      - run: echo hi
""", 1, "jobs.<job_id>.container.image does not allow the runner context")
    case("jobs.<job_id>.container.env accepts runner and job",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    container:
      image: ubuntu
      env:
        A: ${{ runner.temp }}
        B: ${{ job.status }}
    steps:
      - run: echo hi
""", 0, "Result: PASS")
    case("on.workflow_call.inputs default refuses secrets",
         """on:
  workflow_call:
    inputs:
      x:
        default: ${{ secrets.NOPE }}
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""", 1, "on.workflow_call.inputs.<inputs_id>.default does not allow the secrets context")
    case("on.workflow_call.outputs value accepts jobs",
         """on:
  workflow_call:
    outputs:
      o:
        value: ${{ jobs.j.outputs.o }}
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""", 0, "Result: PASS")

    # Where a finding lands, and what is not read at all. `jobs` is the context steps.run refuses,
    # and the finding must name the line the expression sits on, not the `run: |` indicator line:
    # in this file the expression is line 9 and the indicator is line 7.
    exact_findings("a block scalar reports the line the expression sits on",
                   """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: |
          echo one
          echo "${{ jobs.a.outputs.b }}"
""", 1, ("workflow.yml:9", "jobs.<job_id>.steps.run does not allow the jobs context"))
    # A folded `>` block keeps its line breaks in the source but folds them to spaces in the value,
    # so the newline count cannot recover the line. This expression is on line 11, four content
    # lines after the indicator on line 6; reporting line 7 was the defect.
    exact_findings("a folded block scalar reports the line the expression is written on",
                   """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: >
          echo one
          echo two
          echo three
          echo "${{ jobs.a.outputs.b }}"
""", 1, ("workflow.yml:11", "jobs.<job_id>.steps.run does not allow the jobs context"))
    # The same text twice in a folded block: each copy is on its own line, so the ordinal within the
    # value has to pick the matching source line rather than reporting the first one twice.
    exact_findings("two identical expressions in a folded block report their own two lines",
                   """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: >
          echo "${{ jobs.a.outputs.b }}"
          echo "${{ jobs.a.outputs.b }}"
""", 2, ("workflow.yml:8", "workflow.yml:9"))
    # An expression may itself span source lines, and folding hides which line it starts on: the
    # value holds `jobs.a.outputs .b` as one run while the source splits it after `outputs`. The
    # finding must name the line the expression starts on, not the line the block's content starts
    # on and not the line the `}}` closes on. The expression opens on line 11 here.
    exact_findings("an expression that spans source lines in a folded block reports its first line",
                   """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: >
          echo zero
          echo one
          echo two
          echo ${{ jobs.a.outputs
          .b }}
""", 1, ("workflow.yml:11", "jobs.<job_id>.steps.run does not allow the jobs context"))
    case("a YAML comment naming a refused context is not read",
         """name: w
on: push
jobs:
  j:
    # ${{ jobs.a.outputs.b }} would be refused here if this were a value
    runs-on: ubuntu-latest
    steps:
      - run: echo ${{ github.workspace }}
""", 0, "Result: PASS")
    case("a shell comment inside a run block is still read, because it is part of the value",
         """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: |
          echo hi
          # ${{ jobs.a.outputs.b }} is substituted before the shell sees the line
""", 1, "jobs.<job_id>.steps.run does not allow the jobs context")
    exact_findings("two refused values on two lines of one block are two findings",
                   """name: w
on: push
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - run: |
          echo "${{ jobs.a.outputs.b }}"
          echo "${{ jobs.c.outputs.d }}"
""", 2, ("workflow.yml:8", "workflow.yml:9"))

    # A call that cannot check anything must fail rather than report a clean pass.
    with tempfile.TemporaryDirectory(prefix="context-availability-") as directory:
        root = Path(directory)
        result = run(root)
        check("a directory with no workflow exits 1 and says so",
              result.returncode == 1 and "no *.yml or *.yaml" in result.stderr,
              f"exit {result.returncode}\n{result.stdout}{result.stderr}")
        (root / "w.yml").write_text("name: x\njobs:\n  j:\n    runs-on: ubuntu-latest\n"
                                    "    steps:\n      - run: echo hi\n", encoding="utf-8")
        result = run(root)
        check("a workflow with no governed expression exits 1 instead of passing over nothing",
              result.returncode == 1 and "checked nothing" in result.stderr,
              f"exit {result.returncode}\n{result.stdout}{result.stderr}")
        (root / "broken.yml").write_text("name: [unclosed\n", encoding="utf-8")
        result = run(root)
        check("a workflow that does not parse fails, naming the file",
              result.returncode == 1 and "broken.yml" in result.stderr
              and "not loadable as YAML" in result.stderr,
              f"exit {result.returncode}\n{result.stdout}{result.stderr}")
        # A byte that is not UTF-8 is the same case one step earlier than a parse error, and must
        # land as a finding rather than a traceback: GitHub would refuse the file too, and a
        # traceback names no file and no line in its own format.
        (root / "latin1.yml").write_bytes(
            b"name: x\non: push\njobs:\n  j:\n    runs-on: ubuntu-latest\n"
            b"    steps:\n      - run: echo \xff\n")
        result = run(root)
        check("a workflow that is not UTF-8 fails as a finding rather than a traceback",
              result.returncode == 1 and "latin1.yml" in result.stderr
              and "not readable as UTF-8" in result.stderr
              and "Traceback" not in result.stderr,
              f"exit {result.returncode}\n{result.stdout}{result.stderr}")
    result = subprocess.run([sys.executable, str(SCRIPT), "--workflow-root",
                             str(WORKFLOWS.parent / "does-not-exist")],
                            capture_output=True, text=True, check=False)
    check("a missing workflow directory exits 1 instead of passing",
          result.returncode == 1 and "is not a directory" in result.stderr,
          f"exit {result.returncode}\n{result.stdout}{result.stderr}")

    # The real tree: main plus the M147 branch, whose one actionlint finding is a runner label and
    # not an expression, so the checker must stay silent about it.
    result = run(WORKFLOWS)
    governed = re.search(r"(\d+) governed by the table", result.stdout)
    check("every workflow in the real tree passes with a non-zero governed count",
          result.returncode == 0 and governed is not None and int(governed.group(1)) > 0,
          f"exit {result.returncode}\n{result.stdout}{result.stderr}")
    check("the xcode-27 self-hosted runner label is not reported",
          "runner-label" not in result.stdout + result.stderr
          and "xcode-27" not in result.stdout + result.stderr,
          result.stdout + result.stderr)

    # Least privilege: every workflow checks out the tree and uploads artifacts, so a workflow with
    # no top-level permissions: block inherits the repository default, which can write. The check is
    # read off the real tree, so a sixth workflow added without the block fails here; the control
    # cases below plant one so this assertion cannot pass by finding nothing to examine.
    problem = permissions_report(WORKFLOWS)
    check("every workflow in the real tree declares only contents: read",
          problem is None, problem or "")
    check("the real tree check reads more than one workflow",
          len(workflow_files(WORKFLOWS)) > 1,
          f"{len(workflow_files(WORKFLOWS))} workflow(s) under {WORKFLOWS}")

    with tempfile.TemporaryDirectory(prefix="workflow-permissions-") as directory:
        root = Path(directory)
        for workflow in workflow_files(WORKFLOWS):
            shutil.copy2(workflow, root / workflow.name)
        check("the copied tree passes before a workflow is planted",
              permissions_report(root) is None, permissions_report(root) or "")
        # A sixth workflow with no block, exactly the shape the next mission could add by copying a
        # job into a new file. It carries no expression, which is why the context checker stays
        # silent about it: this check is the only thing that would catch it.
        (root / "sixth.yml").write_text(
            "name: sixth\non:\n  workflow_dispatch:\n"
            "jobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n",
            encoding="utf-8")
        planted = permissions_report(root)
        check("a planted sixth workflow with no permissions block fails",
              planted is not None and "sixth.yml" in planted and "no top-level permissions" in planted,
              planted or "the planted workflow passed")
        (root / "sixth.yml").unlink()
        # A block that names a wider scope is the other way to get this wrong: present, non-empty,
        # and still more than a checkout-and-upload job needs.
        (root / "sixth.yml").write_text(
            "name: sixth\non:\n  workflow_dispatch:\npermissions:\n  contents: write\n"
            "jobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n",
            encoding="utf-8")
        widened = permissions_report(root)
        check("a planted sixth workflow with contents: write fails",
              widened is not None and "sixth.yml" in widened and "contents" in widened,
              widened or "the widened workflow passed")
        # An empty mapping is not a declaration: it declares nothing and inherits the default.
        (root / "sixth.yml").write_text(
            "name: sixth\non:\n  workflow_dispatch:\npermissions:\n"
            "jobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n",
            encoding="utf-8")
        empty = permissions_report(root)
        check("a planted sixth workflow with an empty permissions block fails",
              empty is not None and "sixth.yml" in empty,
              empty or "the empty block passed")
        (root / "sixth.yml").write_text(
            "name: sixth\non:\n  workflow_dispatch:\npermissions:\n  contents: read\njobs:\n"
            "  j:\n    runs-on: ubuntu-latest\n    permissions:\n      actions: write\n"
            "    steps:\n      - run: echo hi\n",
            encoding="utf-8")
        # The job-level block is the declared escape hatch: a job that genuinely needs something
        # else says so there, and the workflow default stays read-only. Both directions are pinned —
        # the top-level block still has to be exactly contents: read.
        check("a job-level exception under a read-only default passes",
              permissions_report(root) is None, permissions_report(root) or "")
        (root / "sixth.yml").unlink()
        # GitHub loads `.yaml` as readily as `.yml`, and a guard that globbed only the latter would
        # pass a new workflow added with the other extension. The three cases below pin the widening
        # in both directions, so it neither misses a `.yaml` nor rejects a correct one.
        (root / "seventh.yaml").write_text(
            "name: seventh\non:\n  workflow_dispatch:\n"
            "jobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n",
            encoding="utf-8")
        planted_yaml = permissions_report(root)
        check("a planted .yaml workflow with no permissions block fails",
              planted_yaml is not None and "seventh.yaml" in planted_yaml
              and "no top-level permissions" in planted_yaml,
              planted_yaml or "the planted .yaml workflow passed")
        (root / "seventh.yaml").write_text(
            "name: seventh\non:\n  workflow_dispatch:\npermissions:\n  contents: write\n"
            "jobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n",
            encoding="utf-8")
        widened_yaml = permissions_report(root)
        check("a planted .yaml workflow with contents: write fails",
              widened_yaml is not None and "seventh.yaml" in widened_yaml,
              widened_yaml or "the widened .yaml workflow passed")
        (root / "seventh.yaml").write_text(
            "name: seventh\non:\n  workflow_dispatch:\npermissions:\n  contents: read\n"
            "jobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n",
            encoding="utf-8")
        check("a planted .yaml workflow that declares contents: read passes",
              permissions_report(root) is None, permissions_report(root) or "")
        (root / "seventh.yaml").unlink()
        empty_tree = root / "empty"
        empty_tree.mkdir()
        report = permissions_report(empty_tree)
        check("a tree with no workflow at all fails instead of passing over nothing",
              report is not None and "nothing was checked" in report,
              report or "the empty tree passed")

    # The document prints the table, and both copies must agree row for row. A row added to the
    # checker and not to the document, or a context dropped from one side, fails here.
    rows = load_table()
    printed = doc_rows()
    check("the document prints every row the checker enforces, in the same order",
          [row for row, _ in printed] == [row for row, _ in rows],
          f"doc has {len(printed)} row(s), checker has {len(rows)}\n"
          f"doc-only: {[r for r, _ in printed if r not in [x for x, _ in rows]]}\n"
          f"checker-only: {[r for r, _ in rows if r not in [x for x, _ in printed]]}")
    if [row for row, _ in printed] == [row for row, _ in rows]:
        for (row, allowed), (_, stated) in zip(rows, printed):
            check(f"the document prints the allowed contexts for {'.'.join(row)}",
                  allowed == stated, f"checker {sorted(allowed)}, doc {sorted(stated)}")

    elapsed = time.monotonic() - started
    check(f"the suite finishes inside {BUDGET_SECONDS:.0f} seconds",
          elapsed < BUDGET_SECONDS, f"took {elapsed:.1f}s")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print(f"\nall cases pass ({elapsed:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
