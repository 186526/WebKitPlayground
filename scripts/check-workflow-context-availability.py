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
that block is located in the source slice instead, including an expression that spans source lines.
Keys are matched after list indices are dropped and the job id is replaced, so `jobs.build.steps[3].env`
resolves through the `jobs.<job_id>.steps.env` row. A mapping key is read as well as its value, under
the parent's row, because GitHub substitutes an expression in either position.

A context is named wherever one of the twelve names stands as a whole identifier, however it is used:
`runner.temp`, `runner['temp']`, `toJson(runner)`, `runner != null` and a bare `runner` all count.
Names are matched without regard to case, because GitHub resolves them in a case-insensitive
dictionary: `RUNNER.TEMP` is refused where `runner` is. A quoted string literal is data, not a name,
so it is blanked before the match and `contains(..., 'runner.temp')` passes.

An expression is read where GitHub substitutes one: inside `${{ ... }}` anywhere in a scalar, in a
mapping key as well as a value, and in the bare form `if:` and `continue-on-error:` accept. A `#` line
of YAML is not a scalar and is never read, so a commented-out gate does not fail the run. A file that
is not UTF-8, like one that does not parse, is a finding of its own rather than a traceback; so is a
`${{` with no closing `}}` outside a string literal, because GitHub refuses that file at load time
instead of substituting anything.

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
EXPRESSION_OPEN = "${{"

# GitHub's TemplateReader.ParseScalar keeps an inString flag and only closes an expression on `}}`
# outside a single-quoted string, so `'{"a":{"b":1}}'` stays inside the expression it belongs to.
# Matching the nearest `}}` instead would cut the expression at that literal and silently drop every
# context after it, which is the fail-open shape: `fromJSON('{"retry":{"max":3}}') || runner.temp`
# names runner in a job-level env and would pass. Double quotes do not drive that state machine.
QUOTE = "'"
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
    """The 1-based line where the expression `text` starts, `offset` into the scalar's value.

    A block scalar's value starts on the line after its `|` or `>` indicator. For a literal `|`
    block the value keeps every line break, so the newline count up to `offset` lands on the right
    line. A folded `>` block replaces those breaks with spaces, so the value has fewer newlines than
    the source and counting them would put every expression on the first content line; the source
    slice is searched instead, which finds the line the expression is written on. An expression may
    itself span source lines after folding, so the search treats each run of whitespace as a possible
    line break and reports the line the expression starts on. When the same text repeats, the
    expression's ordinal within the value picks the matching occurrence, so two copies on two lines
    report two different lines.
    """
    if node.style == ">":
        folded = text.strip()
        if folded:
            ordinal = node.value.count(folded, 0, offset)
            index = folded_source_line(folded, ordinal,
                                       source[node.start_mark.index:node.end_mark.index])
            if index is not None:
                return node.start_mark.line + index + 1
    base = node.start_mark.line + (1 if node.style in ("|", ">") else 0)
    return base + node.value.count("\n", 0, offset) + 1


def folded_source_line(text: str, ordinal: int, slice_text: str) -> int | None:
    """The line index within `slice_text` where the `ordinal`-th occurrence of `text` starts.

    Escaping the text and turning every run of whitespace into `\\s+` matches an expression that the
    source writes across several lines, which is the normal shape inside a folded block: the value
    carries `jobs.a .outputs.b` as one run, while the source holds `jobs.a.outputs` on one line and
    `.b }}` on the next. None means fewer occurrences than the ordinal, so the caller falls back.
    """
    parts = [re.escape(part) for part in text.split()]
    if not parts:
        return None
    matches = list(re.compile(r"\s+".join(parts)).finditer(slice_text))
    if ordinal >= len(matches):
        return None
    return slice_text.count("\n", 0, matches[ordinal].start())


def expression_spans(value: str) -> tuple[list[tuple[int, str]], list[int]]:
    """Every `${{ ... }}` in the scalar, as (spans, offsets of unclosed openers).

    A span is (offset of the expression body, its text). The closing `}}` is the first one outside
    a single-quoted string, which is what GitHub's TemplateReader does: a literal inside the
    expression may hold `}}` without ending it, so the contexts written after such a literal are
    still read instead of being dropped with the tail.

    An opening `${{` with no closing `}}` outside a literal is reported rather than skipped. GitHub
    refuses the file instead of substituting anything - TemplateReader.ParseScalar raises
    ExpressionNotClosed when it reaches the end without a closing token - so a checker that skipped
    it would pass a workflow that never loads. Its body is not applied to any table row either,
    because there is no body GitHub would evaluate.
    """
    spans: list[tuple[int, str]] = []
    unclosed: list[int] = []
    start = value.find(EXPRESSION_OPEN)
    while start != -1:
        index = start + len(EXPRESSION_OPEN)
        in_string = False
        while index < len(value):
            character = value[index]
            if character == QUOTE:
                in_string = not in_string
            elif not in_string and value.startswith("}}", index):
                spans.append((start + len(EXPRESSION_OPEN),
                              value[start + len(EXPRESSION_OPEN):index]))
                index += 2
                break
            index += 1
        else:
            unclosed.append(start + len(EXPRESSION_OPEN))
            break
        start = value.find(EXPRESSION_OPEN, index)
    return spans, unclosed


def expressions_in(node: yaml.ScalarNode, key: str, source: str) -> tuple[
        list[tuple[int, str]], list[int]]:
    """(line, expression text) for every span GitHub substitutes, and lines of unclosed openers.

    An `if:` or `continue-on-error:` value is an expression with or without the markers, so a value
    carrying none is read whole. A value that does carry them is read only through them, because
    reading it both ways would report the same offending context twice. A value holding an unclosed
    opener is not read as a bare expression either: GitHub refuses the file, so judging the text as
    a context would report a second finding for a statement it never evaluates.
    """
    spans, unclosed = expression_spans(node.value)
    marked = [(offset, text) for offset, text in spans]
    if key in BARE_KEYS and not marked and not unclosed:
        marked = [(0, node.value)]
    lines = [(scalar_line(node, offset, text, source), text) for offset, text in marked]
    unclosed_lines = [scalar_line(node, offset, node.value[offset:], source)
                      for offset in unclosed]
    return lines, unclosed_lines


def mask_string_literals(text: str) -> str:
    """Blank every quoted string literal, keeping each other character where it was.

    A literal is data, not a name GitHub resolves: `contains(github.event.title, 'runner.temp')`
    passes a string to contains() and does not name the runner context. Blanking rather than
    deleting keeps offsets valid, so a finding still points at the expression it came from.
    """
    return LITERAL.sub(lambda match: " " * len(match.group(0)), text)


def walk(node: yaml.Node, segments: list[str], visit) -> None:
    """Visit every scalar, keys included.

    GitHub substitutes an expression in a mapping key too: the env rows accept a key that is an
    expression, and the converter handles `pair.Key is ExpressionToken` explicitly. A key's
    expression is evaluated under its parent's row, not under a row of its own, so the key is
    visited with the segments collected so far and the key text never joins them - `env:` with
    `${{ runner.temp }}: value` is a finding against `env`.
    """
    if isinstance(node, yaml.MappingNode):
        for key_node, value_node in node.value:
            if isinstance(key_node, yaml.ScalarNode):
                visit(key_node, normalize(segments))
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
    a traceback. So is an expression that opens and never closes, which `visit` files per scalar so
    the finding keeps its line.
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
        lines, unclosed_lines = expressions_in(node, key, source)
        for line in unclosed_lines:
            failures.append(
                f"{path}:{line}: an expression opens with `${{{{` and never closes outside a "
                f"string literal, so GitHub refuses this file at load time"
            )
        for line, text in lines:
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
            print(f"  {'.'.join(key) if key else '<document root>'}")

    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
