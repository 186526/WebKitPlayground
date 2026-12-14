#!/usr/bin/env python3
"""Refuse a workflow expression that names a context its key does not make available.

GitHub evaluates an expression against the contexts the workflow key allows, and rejects the file at
load time when it names one that key does not carry. The run never reaches a step. A job-level
`env:` value of `${{ runner.temp }}` is the shape that does this: the table allows github, needs,
strategy, matrix, vars, secrets and inputs there, and runner is not among them, so
`.github/workflows/override-deb-test.yml` never loaded and no checker in this repository said so.
The same expression under `jobs.<job_id>.steps.env` is correct, because that key carries runner.

The allowed sets are the Context availability table, transcribed row by row into ROWS and compared
against docs/ios16-workflow-context-availability.md by the suite, so the document cannot drift from
the code. Every row is enforced, including the ones no workflow here uses yet (container, services,
workflow_call), because the table is the specification rather than a list of the keys this tree
happens to write.

The walk reads yaml.compose rather than yaml.safe_load. Both go through the same parser and
resolver; only compose keeps the source position of every scalar, which is what turns a finding into
`file:line`. compose also keeps the literal key text, where safe_load resolves `on:` to the boolean
`True`, so the table's `on.workflow_call.*` rows match the key as written. A value inside a literal
`|` block is reported through its newline count; a folded `>` block folds those newlines to spaces, so
that block is located in the source slice instead. Keys are matched after list indices are dropped
and the job id is replaced, so `jobs.build.steps[3].env` resolves through the
`jobs.<job_id>.steps.env` row.

A context is named wherever one of the twelve names stands as a whole identifier, however it is used:
`runner.temp`, `runner['temp']`, `toJson(runner)`, `runner != null` and a bare `runner` all count.
Names are matched without regard to case, because GitHub resolves them in a case-insensitive
dictionary: `RUNNER.TEMP` is refused where `runner` is. A quoted string literal is data, not a name,
so it is blanked before the match and `contains(..., 'runner.temp')` passes.

An expression is read where GitHub substitutes one: inside `${{ ... }}` anywhere in a scalar, and in
the bare form `if:` and `continue-on-error:` accept. A `#` line of YAML is not a scalar and is never
read, so a commented-out gate does not fail the run. A file that is not UTF-8, like one that does not
parse, is a finding of its own rather than a traceback.

Two counts are printed and both must be non-zero for the run to pass: workflow files read, and
expressions the table governs. A tree that lost its workflows, or a row set that stopped matching
the keys these files write, would otherwise report a clean pass over nothing.

Usage:
  scripts/check-workflow-context-availability.py
  scripts/check-workflow-context-availability.py --workflow-root path/to/workflows
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

JOB_ID = "<job_id>"
SERVICE_ID = "<service_id>"

# The set the table gives every `jobs.<job_id>.steps.*` row except the seven below, which carry the
# same list. `secrets` is the one difference: the table omits it from `steps.if`.
STEP_CONTEXTS = frozenset({"github", "needs", "strategy", "matrix", "job", "runner", "env", "vars",
                           "secrets", "steps", "inputs"})

# The Context availability table, one entry per workflow key, with the contexts that key allows.
# A row whose segment starts with '<' matches any one path segment. Rows are matched by longest
# prefix, so `jobs.<job_id>.env.foo` resolves through `jobs.<job_id>.env`.
ROWS: tuple[tuple[tuple[str, ...], frozenset[str]], ...] = (
    (("run-name",), frozenset({"github", "inputs", "vars"})),
    (("concurrency",), frozenset({"github", "inputs", "vars"})),
    (("env",), frozenset({"github", "secrets", "inputs", "vars"})),
    (("jobs", JOB_ID, "concurrency"),
     frozenset({"github", "needs", "strategy", "matrix", "inputs", "vars"})),
    (("jobs", JOB_ID, "container"),
     frozenset({"github", "needs", "strategy", "matrix", "vars", "inputs"})),
    (("jobs", JOB_ID, "container", "credentials"),
     frozenset({"github", "needs", "strategy", "matrix", "env", "vars", "secrets", "inputs"})),
    (("jobs", JOB_ID, "container", "env"),
     frozenset({"github", "needs", "strategy", "matrix", "job", "runner", "env", "vars", "secrets",
                "inputs"})),
    (("jobs", JOB_ID, "container", "image"),
     frozenset({"github", "needs", "strategy", "matrix", "vars", "inputs"})),
    (("jobs", JOB_ID, "continue-on-error"),
     frozenset({"github", "needs", "strategy", "vars", "matrix", "inputs"})),
    (("jobs", JOB_ID, "defaults", "run"),
     frozenset({"github", "needs", "strategy", "matrix", "env", "vars", "inputs"})),
    (("jobs", JOB_ID, "env"),
     frozenset({"github", "needs", "strategy", "matrix", "vars", "secrets", "inputs"})),
    (("jobs", JOB_ID, "environment"),
     frozenset({"github", "needs", "strategy", "matrix", "vars", "inputs"})),
    (("jobs", JOB_ID, "environment", "url"),
     frozenset({"github", "needs", "strategy", "matrix", "job", "runner", "env", "vars", "steps",
                "inputs"})),
    (("jobs", JOB_ID, "if"), frozenset({"github", "needs", "vars", "inputs"})),
    (("jobs", JOB_ID, "name"),
     frozenset({"github", "needs", "strategy", "matrix", "vars", "inputs"})),
    (("jobs", JOB_ID, "outputs"),
     frozenset({"github", "needs", "strategy", "matrix", "job", "runner", "env", "vars", "secrets",
                "steps", "inputs"})),
    (("jobs", JOB_ID, "runs-on"),
     frozenset({"github", "needs", "strategy", "matrix", "vars", "inputs"})),
    (("jobs", JOB_ID, "secrets", "<secret_id>"),
     frozenset({"github", "needs", "strategy", "matrix", "secrets", "inputs", "vars"})),
    (("jobs", JOB_ID, "services"),
     frozenset({"github", "needs", "strategy", "matrix", "vars", "inputs"})),
    (("jobs", JOB_ID, "services", SERVICE_ID, "credentials"),
     frozenset({"github", "needs", "strategy", "matrix", "env", "vars", "secrets", "inputs"})),
    (("jobs", JOB_ID, "services", SERVICE_ID, "env"),
     frozenset({"github", "needs", "strategy", "matrix", "job", "runner", "env", "vars", "secrets",
                "inputs"})),
    (("jobs", JOB_ID, "steps", "continue-on-error"), STEP_CONTEXTS),
    (("jobs", JOB_ID, "steps", "env"), STEP_CONTEXTS),
    (("jobs", JOB_ID, "steps", "if"), STEP_CONTEXTS - {"secrets"}),
    (("jobs", JOB_ID, "steps", "name"), STEP_CONTEXTS),
    (("jobs", JOB_ID, "steps", "run"), STEP_CONTEXTS),
    (("jobs", JOB_ID, "steps", "timeout-minutes"), STEP_CONTEXTS),
    (("jobs", JOB_ID, "steps", "with"), STEP_CONTEXTS),
    (("jobs", JOB_ID, "steps", "working-directory"), STEP_CONTEXTS),
    (("jobs", JOB_ID, "strategy"), frozenset({"github", "needs", "vars", "inputs"})),
    (("jobs", JOB_ID, "timeout-minutes"),
     frozenset({"github", "needs", "strategy", "matrix", "vars", "inputs"})),
    (("jobs", JOB_ID, "with"),
     frozenset({"github", "needs", "strategy", "matrix", "inputs", "vars"})),
    (("on", "workflow_call", "inputs", "<inputs_id>", "default"),
     frozenset({"github", "inputs", "vars"})),
    (("on", "workflow_call", "outputs", "<output_id>", "value"),
     frozenset({"github", "jobs", "vars", "inputs"})),
)

CONTEXTS = ("github", "env", "vars", "job", "jobs", "steps", "runner", "secrets", "strategy",
            "matrix", "needs", "inputs")

# A context is named when one of the twelve names stands as a whole identifier. The lookbehind keeps
# `my_secrets.x` and `github.event.runner` out; the lookahead does the same on the right, so
# `runner.temp`, `runner['temp']`, `toJson(runner)`, `runner != null` and a bare `runner` ending the
# expression all count. Matching is case-insensitive because GitHub resolves these names in a
# case-insensitive dictionary: `RUNNER.TEMP` is the runner context and is refused where runner is.
CONTEXT_REFERENCE = re.compile(
    r"(?<![\w.$-])(" + "|".join(CONTEXTS) + r")(?![\w$-])", re.IGNORECASE)
# `${{ ... }}` with any character inside, because an expression may wrap across lines.
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
# A single- or double-quoted string literal inside an expression, with GitHub's own escapes.
LITERAL = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"")
# `if:` and `continue-on-error:` accept an expression without the markers.
BARE_KEYS = frozenset({"if", "continue-on-error"})
WORKFLOW_SUFFIXES = ("*.yml", "*.yaml")


def row_for(path: tuple[str, ...]) -> tuple[str, ...] | None:
    """Return the longest table row that prefixes this key path, or None.

    List indices are dropped before matching, because the table names `steps` without them. The job
    id is replaced with the placeholder the table uses. A placeholder segment matches anything.
    """
    best: tuple[str, ...] | None = None
    for row, _ in ROWS:
        if len(row) > len(path):
            continue
        if all(table == key or table.startswith("<") for table, key in zip(row, path)):
            if best is None or len(row) > len(best):
                best = row
    return best


def allowed_for(row: tuple[str, ...]) -> frozenset[str]:
    for table, allowed in ROWS:
        if table == row:
            return allowed
    raise KeyError(row)


def normalize(segments: list[str]) -> tuple[str, ...]:
    """Drop list indices and replace the job id, so a concrete key resolves to a table row."""
    kept = [segment for segment in segments if not segment.isdigit()]
    if kept and kept[0] == "jobs" and len(kept) > 1:
        kept[1] = JOB_ID
    return tuple(kept)


def scalar_line(node: yaml.ScalarNode, offset: int, text: str, source: str) -> int:
    """The 1-based line of the expression `text`, which starts at `offset` in the scalar's value.

    A block scalar's value starts on the line after its `|` or `>` indicator. For a literal `|`
    block the value keeps every line break, so the newline count up to `offset` lands on the right
    line. A folded `>` block replaces those breaks with spaces, so the value has fewer newlines than
    the source and counting them would put every expression on the first content line; the source
    slice is searched instead, which finds the line the expression is actually written on. When the
    same text repeats, the expression's ordinal within the value picks the matching occurrence, so
    two copies on two lines report two different lines.
    """
    if node.style == ">":
        needle = text.split("\n", 1)[0].strip()
        if needle:
            ordinal = node.value.count(needle, 0, offset)
            raw = source[node.start_mark.index:node.end_mark.index]
            seen = 0
            for index, raw_line in enumerate(raw.split("\n")):
                if needle in raw_line:
                    if seen == ordinal:
                        return node.start_mark.line + index + 1
                    seen += 1
    base = node.start_mark.line + (1 if node.style in ("|", ">") else 0)
    return base + node.value.count("\n", 0, offset) + 1


def expressions_in(node: yaml.ScalarNode, key: str, source: str) -> list[tuple[int, str]]:
    """Return (line, expression text) for every span GitHub substitutes in this scalar.

    An `if:` or `continue-on-error:` value is an expression with or without the markers, so a value
    carrying none is read whole. A value that does carry them is read only through them, because
    reading it both ways would report the same offending context twice.
    """
    marked = [(match.start(1), match.group(1)) for match in EXPRESSION.finditer(node.value)]
    if key in BARE_KEYS and not marked:
        marked = [(0, node.value)]
    return [(scalar_line(node, offset, text, source), text) for offset, text in marked]


def mask_string_literals(text: str) -> str:
    """Blank every quoted string literal, keeping each other character where it was.

    A literal is data, not a name GitHub resolves: `contains(github.event.title, 'runner.temp')`
    passes a string to contains() and does not name the runner context. Blanking rather than
    deleting keeps offsets valid, so a finding still points at the expression it came from.
    """
    return LITERAL.sub(lambda match: " " * len(match.group(0)), text)


def walk(node: yaml.Node, segments: list[str], visit) -> None:
    if isinstance(node, yaml.MappingNode):
        for key_node, value_node in node.value:
            walk(value_node, segments + [str(key_node.value)], visit)
        return
    if isinstance(node, yaml.SequenceNode):
        for index, item in enumerate(node.value):
            walk(item, segments + [str(index)], visit)
        return
    if isinstance(node, yaml.ScalarNode) and node.value:
        visit(node, normalize(segments))


def check_workflow(path: Path, failures: list[str]) -> tuple[int, int, set[tuple[str, ...]]]:
    """Check one workflow. Returns (expressions governed, expressions read, ungoverned key paths).

    A file that does not parse is a finding of its own: GitHub rejects it at load time for the same
    reason, and a checker that skipped it would report a pass over a file it never read. A file that
    is not UTF-8 is the same case one step earlier, and is reported the same way rather than raising
    a traceback.
    """
    try:
        source = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        failures.append(f"{path}: not readable as UTF-8: {error}")
        return (0, 0, set())
    try:
        document = yaml.compose(source)
    except yaml.YAMLError as error:
        failures.append(f"{path}: not loadable as YAML: {error}")
        return (0, 0, set())
    if document is None:
        failures.append(f"{path}: holds no YAML document")
        return (0, 0, set())

    governed = 0
    mentions = 0
    ungoverned: set[tuple[str, ...]] = set()

    def visit(node: yaml.ScalarNode, path_segments: tuple[str, ...]) -> None:
        nonlocal governed, mentions
        key = path_segments[-1] if path_segments else ""
        row = row_for(path_segments)
        for line, text in expressions_in(node, key, source):
            for match in CONTEXT_REFERENCE.finditer(mask_string_literals(text)):
                mentions += 1
                context = match.group(1).lower()
                if row is None:
                    ungoverned.add(path_segments)
                    continue
                governed += 1
                allowed = allowed_for(row)
                if context in allowed:
                    continue
                failures.append(
                    f"{path}:{line}: {'.'.join(row)} does not allow the {context} context "
                    f"(allowed: {', '.join(sorted(allowed))})"
                )

    walk(document, [], visit)
    return (governed, mentions, ungoverned)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Refuse a workflow expression that names a context its key does not allow.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--workflow-root", type=Path, default=Path(".github/workflows"),
                        help="directory holding the workflow files to check")
    args = parser.parse_args()

    if not args.workflow_root.is_dir():
        print(f"FAIL: {args.workflow_root} is not a directory, so no workflow was read",
              file=sys.stderr)
        return 1
    files = sorted({path for pattern in WORKFLOW_SUFFIXES
                    for path in args.workflow_root.glob(pattern)})
    if not files:
        print(f"FAIL: no *.yml or *.yaml under {args.workflow_root}, so no workflow was read",
              file=sys.stderr)
        return 1

    failures: list[str] = []
    governed = 0
    mentions = 0
    ungoverned: set[tuple[str, ...]] = set()
    for path in files:
        file_governed, file_mentions, file_ungoverned = check_workflow(path, failures)
        governed += file_governed
        mentions += file_mentions
        ungoverned |= file_ungoverned
        print(f"read {path}: {file_governed} governed expression(s), {file_mentions} context "
              f"mention(s)")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        return 1

    # The guard runs after the findings, so a file that does not parse is reported as the finding it
    # is rather than as a tree that checked nothing.
    if governed == 0:
        print(f"FAIL: {len(files)} workflow file(s) were read and no expression sat under a key the "
              f"Context availability table governs, so this run checked nothing", file=sys.stderr)
        return 1

    print(f"\n{len(files)} workflow file(s), {mentions} context mention(s), {governed} governed by "
          f"the table")
    if ungoverned:
        print(f"{len(ungoverned)} key(s) the table does not list, so their expressions were read "
              f"and not judged:")
        for key in sorted(ungoverned):
            print(f"  {'.'.join(key)}")

    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
