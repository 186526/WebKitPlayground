#!/usr/bin/env python3
"""Require the WKWebViewIOS.mm isInteractivelyResizing read to keep its capability test and polarity.

Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm:1247 in the 626 tree reads

    if (WTF::IOSApplication::isSafariViewService() && !self.window.windowScene.effectiveGeometry.isInteractivelyResizing)

inside -_didCommitLayerTree:mainFrameData:pageData:transactionID: (starts :1195). The method carries no
BEGIN_BLOCK_OBJC_EXCEPTIONS, so a missing selector is uncaught in the UI process. The 16.1 device does
not implement it: class_copyMethodList on UIWindowSceneGeometry returns exactly seven instance methods
(_init, _setInterfaceOrientation:, _setSystemFrame:, copyWithZone:, interfaceOrientation, isEqual:,
systemFrame) and isInteractivelyResizing is not among them, while the positive controls
interfaceOrientation, systemFrame and -[UIView layer] all report present in the same run.

patches/ios16-ui-window-scene-geometry-coordinate-space-gate.patch already rewrites :1247 with a
respondsToSelector: test, and scripts/check-ui-window-scene-geometry-coordinate-space.py requires such
a test in front of every isInteractivelyResizing read. Neither pins what the guard *answers*: that
checker accepts an inverted test the way it accepts the correct one.

The polarity matters because the guarded expression decides whether a deferred geometry update is
dispatched. The line exists so SFSafariViewController does not misplace content (rdar://157669095). A
missing selector has to mean "not resizing", so the read is false and the `if` returns true and
dispatches. Written the other way round,

    [sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] && !sceneGeometry.isInteractivelyResizing

means "dispatch only when the system implements the getter", which removes the dispatch on exactly the
generation the line was added for. Both spellings pass a presence-only check. Dropping the parentheses
around the guard does too, and is a third way to reach the read without the test, because `&&` binds
tighter than `||`; this checker requires the parenthesised form.

Usage:
  scripts/check-interactive-resize-guard.py --webkit-m WebKit/Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm
  # exit 0: the site tests the selector, uses the same receiver, answers false when the selector is
  #         absent, and every other read is guarded; or the read is absent (SKIP)
  # exit 1: an unguarded or inverted read, or the file cannot be read

  scripts/check-interactive-resize-guard.py --needs-gate --webkit-m <WKWebViewIOS.mm>
  # exit 0: the ref needs the guard
  # exit 3: it does not (already guarded with the neutral polarity, or no such read)
  # exit 1: neither answer is known, including a path that does not exist

A tree with no isInteractivelyResizing read at all prints SKIP and exits 0: that is the 18.3.1 shape,
where the whole block, its rdar comment and the isSafariViewService test are absent.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

GETTER = "isInteractivelyResizing"
# The statement this mission is about is the only one that also names the host application, so the
# anchor survives line drift that a line number would not. :4840 tests the same getter inside
# HAVE(UI_WINDOW_SCENE_LIVE_RESIZE) and has no isSafariViewService in its statement.
SITE_ANCHOR = "isSafariViewService"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

STATEMENT_BREAKS = ";{}"


def read_offsets(text: str) -> list[int]:
    """Return the offsets of every GETTER property read, excluding @selector(...) spellings."""
    reads: list[int] = []
    for match in re.finditer(rf"\.\s*{GETTER}\b", text):
        prefix = text[max(0, match.start() - 40) : match.start()]
        if "@selector(" in prefix and ")" not in prefix[len("@selector(") :]:
            continue
        reads.append(match.start())
    return reads


def receiver_at(text: str, read: int) -> str:
    """Return the dotted expression the read is sent to, for `<receiver>.isInteractivelyResizing`."""
    start = read
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] in "_.:"):
        start -= 1
    return text[start:read].strip()


def read_end(text: str, read: int) -> int:
    """Return the offset just past the GETTER name of the read that starts at `read`."""
    index = read + 1
    while index < len(text) and text[index].isspace():
        index += 1
    return index + len(GETTER)


def statement_bounds(text: str, offset: int) -> tuple[int, int]:
    """Return the offsets of the `;`-to-`;` statement that contains `offset`."""
    start = offset
    while start > 0 and text[start - 1] not in STATEMENT_BREAKS:
        start -= 1
    end = offset
    while end < len(text) and text[end] not in STATEMENT_BREAKS:
        end += 1
    return start, end


def selector_test_offsets(text: str) -> list[int]:
    """Return the offsets of every respondsToSelector: test naming GETTER."""
    return [
        m.start()
        for m in re.finditer(rf"respondsToSelector\s*:\s*@selector\s*\(\s*{GETTER}\s*\)", text)
    ]


def match_brace(text: str, opening: int) -> int | None:
    """Return the offset of the `}` matching the `{` at `opening`, or None when it never closes."""
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return None


def guarded_ranges(text: str) -> list[tuple[int, int]]:
    """Return the offset ranges a respondsToSelector: test protects.

    Two shapes count: the `&&`/`||` shape keeps the read in the same condition as the test, and the
    block shape puts the read in the braces the test's `if` opens. :1247 is the condition shape and
    :4840 the block shape, so both have to be recognised.
    """
    ranges: list[tuple[int, int]] = []
    for test in selector_test_offsets(text):
        index = test
        depth = 0
        while index < len(text):
            character = text[index]
            if character in "([":
                depth += 1
            elif character in ")]":
                depth = max(0, depth - 1)
            elif depth == 0 and character == "{":
                end = match_brace(text, index)
                if end is not None:
                    ranges.append((index, end))
                break
            elif depth == 0 and character in ";}":
                break
            index += 1
        statement_end = text.find(";", test)
        if statement_end >= 0:
            brace_after_test = text.find("{", test, statement_end)
            limit = brace_after_test if brace_after_test >= 0 else statement_end
            ranges.append((test, limit))
    return ranges


def neutral_shape(receiver: str) -> str:
    """Return the spelled-out guard that answers false when the selector is absent.

    `![r respondsToSelector:@selector(isInteractivelyResizing)] || !r.isInteractivelyResizing` gives a
    false read when the selector is missing, which is what the dispatch depends on. Comparing on a
    whitespace-free form rather than on a regex keeps a re-spelled hunk working while still rejecting
    the inverted operand order, a dropped `!`, a `&&` in place of the `||`, and a second, different
    receiver. This spelling carries the spaces so the failure message reads as C; neutral_spans()
    strips them, and check_site() prints it unchanged.
    """
    return (
        f"![{receiver} respondsToSelector:@selector({GETTER})]"
        f" || !{receiver}.{GETTER}"
    )


def neutral_spans(text: str, start: int, end: int, receiver: str) -> list[tuple[int, int]]:
    """Return the original-text spans of parenthesised neutral guards for `receiver` inside a statement.

    The parentheses are part of the requirement, not decoration: `A && !test || !read` reaches the read
    without running the test, because `&&` binds tighter than `||`, and a substring search that ignores
    the parentheses accepts that rewrite. They also bound the guard, so a second read of the same
    receiver in the same statement cannot borrow the first read's guard.
    """
    stripped, offsets = [], []
    for offset in range(start, end):
        character = text[offset]
        if not character.isspace():
            stripped.append(character)
            offsets.append(offset)
    needle = re.sub(r"\s+", "", f"({neutral_shape(receiver)})")
    joined = "".join(stripped)
    found: list[tuple[int, int]] = []
    position = joined.find(needle)
    while position != -1:
        found.append((offsets[position + 1], offsets[position + len(needle) - 2] + 1))
        position = joined.find(needle, position + 1)
    return found


def neutral_span_for(text: str, read: int, receiver: str) -> tuple[int, int] | None:
    """Return the span that guards `read`, or None when the read stands outside every neutral guard."""
    start, end = statement_bounds(text, read)
    read_stop = read_end(text, read)
    for span_start, span_stop in neutral_spans(text, start, end, receiver):
        if span_start <= read and read_stop <= span_stop:
            return span_start, span_stop
    return None


def check_site(text: str, read: int, failures: list[str]) -> None:
    """Require the anchored read to test the selector on its own receiver and answer false when absent."""
    line = text.count("\n", 0, read) + 1
    start, end = statement_bounds(text, read)
    statement = text[start:end]
    receiver = receiver_at(text, read)
    if not receiver:
        failures.append(f"line {line}: the {GETTER} read has no receiver to compare the test against")
        return
    stripped = re.sub(r"\s+", "", statement)
    expected = neutral_shape(receiver)
    if neutral_span_for(text, read, receiver) is not None:
        return
    tests = [t for t in selector_test_offsets(text) if start <= t < read]
    if not tests:
        failures.append(f"line {line}: {GETTER} is read with no respondsToSelector: test")
    elif f"[{receiver}respondsToSelector:@selector({GETTER})]" not in stripped:
        failures.append(
            f"line {line}: the respondsToSelector: test in this statement names a different "
            f"receiver than {receiver}"
        )
    else:
        failures.append(
            f"line {line}: the test before {receiver}.{GETTER} is not the parenthesised neutral "
            f"shape `({expected})`, so an absent selector does not read as false and the deferred "
            "geometry update is not dispatched"
        )


def site_reads(text: str) -> list[int]:
    """Return the reads whose statement also names the host application."""
    found: list[int] = []
    for read in read_offsets(text):
        start, end = statement_bounds(text, read)
        if SITE_ANCHOR in text[start:end]:
            found.append(read)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require the {SITE_ANCHOR} arm's {GETTER} read to keep its capability test and its "
            "polarity, and every other read to keep a test too."
        )
    )
    parser.add_argument("--webkit-m", type=Path, required=True, help="WKWebViewIOS.mm")
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the guard, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.webkit_m.is_file():
        print(f"Error: {args.webkit_m} not found", file=sys.stderr)
        return CANNOT_TELL

    text = args.webkit_m.read_text(encoding="utf-8")
    reads = read_offsets(text)

    if not reads:
        print(f"SKIP: {args.webkit_m} has no {GETTER} read, so there is no guard to keep")
        if args.needs_gate:
            return NOT_NEEDED
        print("\nResult: PASS (skipped)")
        return 0

    guarded = guarded_ranges(text)
    unguarded = [read for read in reads if not any(start <= read < end for start, end in guarded)]
    sites = site_reads(text)

    failure: str | None = None
    for read in sites:
        failures: list[str] = []
        check_site(text, read, failures)
        if failures:
            failure = failures[0]
            break
    if failure is None and unguarded:
        line = text.count("\n", 0, unguarded[0]) + 1
        failure = f"line {line}: {GETTER} is read with no respondsToSelector: test"

    if args.needs_gate:
        if failure is None:
            print(f"not needed: every {GETTER} read carries the neutral guard")
            return NOT_NEEDED
        print(f"needed: {failure}")
        return NEEDED

    if failure is not None:
        print(f"FAIL {failure}", file=sys.stderr)
        print("\nResult: FAIL (1 finding)", file=sys.stderr)
        return 1

    for read in sites:
        line = text.count("\n", 0, read) + 1
        print(f"ok   line {line}: {receiver_at(text, read)}.{GETTER} is behind the neutral test")
    for read in reads:
        if read in sites:
            continue
        line = text.count("\n", 0, read) + 1
        print(f"ok   line {line}: {GETTER} read is behind respondsToSelector:")
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
