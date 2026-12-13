#!/usr/bin/env python3
"""Require both proxyConfigurations writes in NetworkSessionCocoa.mm to sit behind one runtime guard.

Source/WebKit/NetworkProcess/cocoa/NetworkSessionCocoa.mm assigns
`configuration.proxyConfigurations` in two branches of
NetworkSessionCocoa::applyProxyConfigurationToSessionConfiguration: the non-empty branch builds an
NSMutableArray from m_nwProxyConfigs, the empty branch assigns @[ ]. Both sit under one compile-time
HAVE(NW_PROXY_CONFIG) block, and that macro is not a deployment-target test: Source/WTF/wtf/PlatformHave.h
keys it on __IPHONE_OS_VERSION_MAX_ALLOWED, the SDK version, so a 16.1 build against an 18.x SDK
compiles both writes and IPHONEOS_DEPLOYMENT_TARGET cannot switch them off.

-[NSURLSessionConfiguration setProxyConfigurations:] exists from iOS 17 / macOS 14, and no header in
this tree and none in a 16.x SDK declares it, so the compiler emits a warning-level send with no
link-time symbol requirement. On a 16.1 device the message reaches a class that does not implement it
and the process aborts:

  -[NSURLSessionConfiguration setProxyConfigurations:]: unrecognized selector sent to instance
  NSInvalidArgumentException

M55 reproduced that on the device; the process is com.apple.WebKit.Networking, and every NSURLSession
it creates reaches the function through SessionWrapper::initialize.

patches/ios16-network-session-proxy-configurations-guard.patch adds a runtime capability test at the
entry of the function, above both assignments. This script reads the patched file and requires
exactly that shape:

  one runtime guard, respondsToSelector: on the configuration for setProxyConfigurations: or
  @available(iOS 17.0, *), is the first statement of the function body;
  every proxyConfigurations assignment is behind that same guard, either inside its block or after
  its early return.

A guard at the entry is what the crash needs, because the empty branch writes the property too and
that write alone aborts the process, so a guard inside the non-empty branch leaves the crash in
place. The check also reads the early return's polarity: respondsToSelector: has to be negated, or
iOS 17 would skip writes it can perform, and an early return on @available(iOS 17.0, *) is rejected
for the same reason.

Both spellings pass, because either one tests the runtime capability. The patch uses
respondsToSelector: and its comment says why; @available is accepted so that a ref or a future patch
spelling the guard that way is judged on whether it guards, not on style.

Usage:
  scripts/check-network-session-proxy-configurations.py \
    --source WebKit/Source/WebKit/NetworkProcess/cocoa/NetworkSessionCocoa.mm

  # Decide whether an unpatched ref needs the patch, for the workflow's precheck loop:
  scripts/check-network-session-proxy-configurations.py --needs-guard --source <file>
  # exit 0: an unguarded write exists, so the patch is required
  # exit 3: no such function, no such write, or every write already guarded, so a skip is correct
  # exit 1: the file is missing, cannot be read or cannot be parsed, so neither answer is known

The three --needs-guard codes are distinct on purpose. Sharing one code between "no guard needed"
and "could not tell" would let the precheck loop read a parse failure as a legitimate skip and build
for five hours before the device aborted. A file that exists but cannot be opened is reported the
same way, with the errno text on one line, so the workflow log shows the diagnostic the loop matches
instead of a traceback.

Regression tests write their own fixtures and need no checkout:
  python3 scripts/test-check-network-session-proxy-configurations.py
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

FUNCTION = "applyProxyConfigurationToSessionConfiguration"
WRITE = "proxyConfigurations"
# --needs-guard's answer for a file that needs no patch. Distinct from 1 so that a parse failure
# cannot be mistaken for a skip.
NOT_NEEDED = 3
ASSIGNMENT = re.compile(r"\bconfiguration\s*\.\s*proxyConfigurations\s*=")
RETURN = re.compile(r"\breturn\s*;")
DIRECTIVE = re.compile(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b")

# The runtime capability tests the guard may use. Both name the setter selector, the name the
# receiver either implements or does not.
GUARD_SPELLINGS = (
    (
        "respondsToSelector:",
        re.compile(
            r"respondsToSelector:\s*(?:"
            r"NSSelectorFromString\(\s*@\"setProxyConfigurations:\"\s*\)"
            r"|@selector\(\s*setProxyConfigurations:\s*\)"
            r")"
        ),
    ),
    ("@available(iOS 17.0, *)", re.compile(r"@available\s*\(\s*iOS\s+17(?:\.\d+)?\s*,")),
)


@dataclass(frozen=True)
class Guard:
    """One runtime capability test, and which offsets it actually protects.

    `start`/`end` bound the guard's own statement. `else_start`/`else_end` bound an else arm when the
    guard has one. Which side of the test an arm runs on depends on the condition's polarity, so the
    arm is recorded separately instead of being folded into the extent: for a negated test the else
    arm is the side where the setter exists.
    """

    kind: str
    condition: str
    start: int
    end: int
    leaves: bool
    else_start: int | None = None
    else_end: int | None = None

    @property
    def negated(self) -> bool:
        return self.condition.strip().startswith("!")

    @property
    def wrong_polarity(self) -> bool:
        """Whether the early return skips the writes on the systems that do have the API."""
        if not self.leaves:
            return False
        if self.kind == "respondsToSelector:":
            return not self.negated
        return self.negated

    def in_else_arm(self, offset: int) -> bool:
        return (
            self.else_start is not None
            and self.else_end is not None
            and self.else_start <= offset < self.else_end
        )

    def protects(self, offset: int) -> bool:
        """Whether a write at `offset` runs only where the setter exists.

        An early return protects what follows it and a wrapping block protects what is inside it, so
        both are the same question: is this the arm where the test came out true. The condition's
        polarity decides which arm that is. `![configuration respondsToSelector:…]` makes the else
        arm the side where the setter exists, and a write there is as safe as one inside the block
        of the un-negated spelling, so the polarity has to be applied rather than assuming the else
        arm is always the unsafe one.
        """
        in_else = self.in_else_arm(offset)
        if self.leaves:
            # An early return leaves the arm it is written in; what follows is the other arm.
            if in_else:
                return self.negated
            return offset >= self.end
        if in_else:
            return self.negated
        if not self.start <= offset < self.end:
            return False
        # The block itself is the side where the test came out true.
        return not self.negated


@dataclass
class Analysis:
    function_line: int | None
    writes: list[int]
    guard: Guard | None
    guard_line: int | None
    covered: list[int]
    failures: list[str]

    @property
    def needs_guard(self) -> bool:
        """Whether a 16.1 build would still reach an unguarded send from this file."""
        return len(self.covered) < len(self.writes)


def scan_literal(text: str, index: int) -> int | None:
    """Return the offset just past the literal at `index`, or None when it never closes.

    A C string or character literal cannot contain a raw newline, and a backslash continues one, so
    reaching a line end (or the end of input) without the closing quote means the literal is broken
    and the rest of the file cannot be read as code. Returning None is what lets strip_comments fail
    loudly instead of running to the end of the input and reporting a file with no such function.
    """
    quote = text[index]
    cursor = index + 1
    while cursor < len(text):
        character = text[cursor]
        if character == "\\":
            # Covers the escaped quote and the backslash-newline continuation.
            cursor += 2
            continue
        if character == quote:
            return cursor + 1
        if character == "\n":
            return None
        cursor += 1
    return None


def is_digit_separator(text: str, index: int) -> bool:
    """Whether the `'` at `index` is a C++14 digit separator such as `1'000'000`."""
    if index == 0 or index + 1 >= len(text):
        return False
    hexadecimal = "0123456789abcdefABCDEF"
    return text[index - 1] in hexadecimal and text[index + 1] in hexadecimal


def strip_comments(text: str) -> str:
    """Return the file with // and /* */ comments removed, newlines and order kept.

    Two things have to be read before a `/*` or `//` is taken as comment syntax: string and character
    literals, whose contents are not comment syntax at all, and the `://` of a URL. A literal that
    opens a block comment would otherwise swallow the rest of the file, which reads as a file with no
    such function and turns every later check into a pass. That is the direction that must never
    happen, so an unterminated literal raises instead of running to the end of the input.

    Literal contents are kept exactly as written, because the guard spells the selector inside a
    literal (`NSSelectorFromString(@"setProxyConfigurations:")`) and dropping it would leave nothing
    for the check to match. Only comment syntax is removed. Lines are preserved one for one, so every
    offset and line number computed later still refers to the real file.
    """
    output: list[str] = []
    index = 0
    end = len(text)
    in_block = False
    while index < end:
        character = text[index]
        if in_block:
            if text.startswith("*/", index):
                in_block = False
                index += 2
                continue
            if character == "\n":
                output.append("\n")
            index += 1
            continue
        if character in "\"'" and not (character == "'" and is_digit_separator(text, index)):
            finish = scan_literal(text, index)
            if finish is None:
                raise ValueError(
                    f"unterminated {character} literal on line "
                    f"{text.count(chr(10), 0, index) + 1}, so the file cannot be read to its end"
                )
            output.append(text[index:finish])
            index = finish
            continue
        if text.startswith("/*", index):
            in_block = True
            index += 2
            continue
        # `//` inside a URL such as rdar:// is not a comment.
        if text.startswith("//", index) and not (index > 0 and text[index - 1] == ":"):
            newline = text.find("\n", index)
            if newline < 0:
                break
            index = newline
            continue
        output.append(character)
        index += 1
    if in_block:
        raise ValueError("unterminated /* comment, so the file cannot be read to its end")
    return "".join(output)


def skip_space(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t\r\n":
        index += 1
    return index


def at_boundary(text: str, index: int) -> bool:
    return index >= len(text) or not (text[index].isalnum() or text[index] == "_")


def skip_literal(text: str, index: int) -> int:
    """Return the offset just past an Objective-C string or character literal."""
    quote = text[index]
    cursor = index + 1
    while cursor < len(text):
        if text[cursor] == "\\":
            cursor += 2
            continue
        if text[cursor] == quote:
            return cursor + 1
        cursor += 1
    return len(text)


def match_pair(text: str, index: int, opening: str, closing: str, end: int | None = None) -> int:
    """Return the offset of the bracket that closes the one at `index`."""
    limit = len(text) if end is None else end
    depth = 0
    cursor = index
    while cursor < limit:
        character = text[cursor]
        if character in "\"'":
            cursor = skip_literal(text, cursor)
            continue
        if character == opening:
            depth += 1
        elif character == closing:
            depth -= 1
            if depth == 0:
                return cursor
        cursor += 1
    raise ValueError(f"unbalanced {opening}{closing} starting at offset {index}")


def skip_statement(text: str, index: int, end: int) -> int:
    """Return the offset just past the statement that starts at `index`, stopping before any else.

    Braces and semicolons both end a statement here, which is all the guard needs to know: where the
    first statement of the body stops. An else arm is deliberately left outside that extent, because
    a write in it runs where the capability test came out false.
    """
    cursor = index
    depth = 0
    while cursor < end:
        character = text[cursor]
        if character in "\"'":
            cursor = skip_literal(text, cursor)
            continue
        if character in "([{":
            depth += 1
        elif character in ")]}":
            if depth == 0:
                return cursor
            depth -= 1
            if depth == 0 and character == "}":
                return cursor + 1
        elif character == ";" and depth == 0:
            return cursor + 1
        cursor += 1
    return end


def guard_spelling(condition: str) -> str | None:
    """Name the runtime capability test in `condition`, or None when it is not one."""
    for name, pattern in GUARD_SPELLINGS:
        if pattern.search(condition):
            return name
    return None


def read_guard(text: str, index: int, end: int) -> Guard | None:
    """Parse the `if` statement at `index` as a runtime capability guard, or return None."""
    if not (text.startswith("if", index) and at_boundary(text, index + 2)):
        return None
    parenthesis = skip_space(text, index + 2)
    if parenthesis >= end or text[parenthesis] != "(":
        return None
    try:
        closing = match_pair(text, parenthesis, "(", ")", end)
    except ValueError:
        return None
    condition = text[parenthesis + 1:closing]
    kind = guard_spelling(condition)
    if kind is None:
        return None
    body = skip_space(text, closing + 1)
    finish = skip_statement(text, body, end)
    leaves = body < end and text[body] != "{" and RETURN.search(text[body:finish]) is not None
    else_start = else_end = None
    alternative = skip_space(text, finish)
    if text.startswith("else", alternative) and at_boundary(text, alternative + 4):
        else_start = skip_space(text, alternative + 4)
        else_end = skip_statement(text, else_start, end)
    return Guard(kind, condition, index, finish, leaves, else_start, else_end)


def find_body(text: str) -> tuple[int, int] | None:
    """Return the offsets of the method body's braces, or None when the method is absent.

    A call site reads the same up to the argument list, so the definition is the occurrence whose
    argument list is followed by a brace. The brace is matched with the preprocessor-aware matcher,
    because an arm of a conditional may open the brace that a later line closes: a plain scan would
    run past the real end of the function.

    A definition whose body cannot be bounded raises rather than returning None. Returning None would
    report "no such function" for a file that does have one, which every caller reads as nothing to
    guard, and that is the one wrong direction: the device would still abort. That covers a signature
    cut off before its closing paren too: such a file cannot be compiled, but reading it as "no such
    function" would still be the wrong answer, so it is reported as unreadable instead.
    """
    found: tuple[int, int] | None = None
    unterminated: ValueError | None = None
    for match in re.finditer(rf"\b{FUNCTION}\s*\(", text):
        try:
            closing = match_pair(text, match.end() - 1, "(", ")")
        except ValueError as error:
            # A call site is only ever a call, so an unterminated argument list keeps looking like a
            # call until the end of the file. Only report it once no definition was found, so a file
            # with both a definition and a truncated call elsewhere still reads normally.
            unterminated = unterminated or error
            continue
        after = skip_space(text, closing + 1)
        if after < len(text) and text[after] == "{":
            found = (after, match_brace_conditional(text, after) + 1)
    if found is None and unterminated is not None:
        raise ValueError(
            f"the argument list after {FUNCTION} never closes ({unterminated}), so whether the "
            f"method is present cannot be decided"
        )
    return found


def nested_guards(text: str, start: int, end: int) -> list[Guard]:
    """Return every runtime capability guard inside the body, to name a misplaced one."""
    found: list[Guard] = []
    for match in re.finditer(r"\bif\b", text[start:end]):
        guard = read_guard(text, start + match.start(), end)
        if guard is not None:
            found.append(guard)
    return found


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def match_brace_conditional(text: str, index: int) -> int:
    """Return the offset of the `}` that closes the body opening at `index`.

    Preprocessor conditionals are read the way the preprocessor reads them: exactly one arm is
    compiled. Each arm is measured for the brackets it contributes relative to the state at the
    `#if`, and the arms have to agree, so `#if A / if (a) { / #else / if (b) { / #endif ... }`
    closes at the same brace either way. An arm that contributes a different shape means the
    function's structure depends on a macro this check cannot evaluate, and that raises rather than
    picking one arm's answer.
    """
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[str] = []
    conditionals: list[Conditional] = []
    body_end = _matching_body_end(text, index, stack, conditionals, pairs)
    return body_end - 1


def _matching_body_end(
    text: str, index: int, stack: list[str], conditionals: list[Conditional], pairs: dict[str, str]
) -> int:
    cursor = index
    line_start = False
    while cursor < len(text):
        character = text[cursor]
        if line_start and character in " \t":
            cursor += 1
            continue
        if line_start and character == "#":
            newline = text.find("\n", cursor)
            line_end = len(text) if newline < 0 else newline
            keyword = directive_keyword(text[cursor:line_end])
            if keyword in ("if", "ifdef", "ifndef"):
                conditionals.append(Conditional(cursor, list(stack), []))
            elif keyword in ("elif", "else"):
                if not conditionals:
                    raise ValueError(
                        f"#{keyword} with no open #if at line {line_of(text, cursor)}"
                    )
                _close_arm(text, conditionals, stack)
            elif keyword == "endif":
                if not conditionals:
                    raise ValueError(f"#endif with no open #if at line {line_of(text, cursor)}")
                stack.extend(_close_arm(text, conditionals, stack))
                conditionals.pop()
            cursor = line_end
            line_start = False
            continue
        line_start = character == "\n"
        if character in "\"'":
            cursor = skip_literal(text, cursor)
            continue
        if character in "([{":
            stack.append(character)
            line_start = False
            cursor += 1
            continue
        if character in ")]}":
            if not stack or stack[-1] != pairs[character]:
                raise ValueError(
                    f"unbalanced '{character}' at line {line_of(text, cursor)}"
                )
            stack.pop()
            if not stack:
                return cursor + 1
        cursor += 1
    raise ValueError("unbalanced {}: the body never closes")


def _close_arm(text: str, conditionals: list[Conditional], stack: list[str]) -> list[str]:
    """Record one arm's bracket contribution and reset the stack to the state the `#if` saw."""
    conditional = conditionals[-1]
    contribution = list(stack[len(conditional.saved):])
    if conditional.arm and contribution != conditional.arm:
        raise ValueError(
            f"the arms of the #if at line {line_of(text, conditional.start)} contribute different "
            f"brackets ({''.join(conditional.arm) or 'none'} vs "
            f"{''.join(contribution) or 'none'}), so the body's structure depends on a macro this "
            f"check cannot evaluate"
        )
    conditional.arm = contribution
    del stack[len(conditional.saved):]
    return contribution


@dataclass
class Conditional:
    """One open preprocessor conditional, with the bracket state each arm started from."""

    start: int
    saved: list[str]
    arm: list[str]


def directive_keyword(line: str) -> str | None:
    match = DIRECTIVE.match(line)
    return match.group(1) if match else None


def validate_brackets(text: str, start: int, end: int) -> None:
    """Raise when a bracket inside the function body is unclosed or closed out of order.

    `skip_statement` walks to the end of its range when it never finds the statement's terminator,
    and then reports the guard as extending over everything that follows. Without this pass a body
    whose array literal or block is truncated would read as fully guarded and pass, which is the one
    wrong direction that matters: the device would still abort.

    The body's extent is already conditional-aware (find_body refuses a body it cannot bound), so
    this pass re-runs the same matcher over the exact body and adds the function-specific wording.
    It catches what a truncated literal does to the inside of the body even when the braces still
    balance.
    """
    try:
        match_brace_conditional(text, start)
    except ValueError as error:
        raise ValueError(f"{error} inside the body of {FUNCTION}") from error
    del end

def analyse(path: Path) -> Analysis:
    text = strip_comments(path.read_text(encoding="utf-8"))
    found = find_body(text)
    if found is None:
        return Analysis(None, [], None, None, [], [])

    body_start, body_end = found
    validate_brackets(text, body_start, body_end)
    writes = [
        body_start + match.start() for match in ASSIGNMENT.finditer(text[body_start:body_end])
    ]
    if not writes:
        return Analysis(line_of(text, body_start), [], None, None, [], [])

    entry = read_guard(text, skip_space(text, body_start + 1), body_end)
    covered: list[int] = []
    failures: list[str] = []
    guard_line = line_of(text, entry.start) if entry is not None else None

    if entry is None:
        misplaced = nested_guards(text, body_start + 1, body_end)
        if misplaced:
            failures.append(
                f"the runtime guard on {WRITE} is not at the entry of {FUNCTION}: it sits inside "
                f"the body at line {line_of(text, misplaced[0].start)}, so the write outside that "
                f"branch still sends setProxyConfigurations: on iOS 16"
            )
        else:
            failures.append(
                f"{FUNCTION} writes {WRITE} at lines "
                f"{', '.join(map(str, (line_of(text, offset) for offset in writes)))} with no "
                f"runtime guard; HAVE(NW_PROXY_CONFIG) keys on the SDK version rather than the "
                f"deployment target, so a 16.1 device aborts with "
                f"-[NSURLSessionConfiguration setProxyConfigurations:]: unrecognized selector "
                f"sent to instance"
            )
    else:
        if entry.wrong_polarity:
            failures.append(
                f"the runtime guard at line {guard_line} has the wrong polarity: "
                f"'{entry.condition.strip()}' leaves the function where the API exists, so iOS 17 "
                f"and later would stop applying the proxy configuration"
            )
        for offset in writes:
            if entry.protects(offset):
                covered.append(offset)
            else:
                failures.append(
                    f"the {WRITE} write on line {line_of(text, offset)} is not behind the runtime "
                    f"guard at line {guard_line}; a guard around one branch leaves this send "
                    f"reachable on iOS 16, and the empty branch's write alone aborts the process"
                )

    return Analysis(
        function_line=line_of(text, body_start),
        writes=[line_of(text, offset) for offset in writes],
        guard=entry,
        guard_line=guard_line,
        covered=[line_of(text, offset) for offset in covered],
        failures=failures,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require both proxyConfigurations writes in NetworkSessionCocoa.mm to sit behind one "
            f"runtime guard at the entry of {FUNCTION}."
        )
    )
    parser.add_argument("--source", required=True, type=Path,
                        help="NetworkSessionCocoa.mm, patched, in the build tree")
    parser.add_argument("--needs-guard", action="store_true",
                        help="answer whether the file needs the patch: exit 0 when it does, 3 when "
                             "a skip is correct, 1 when the file cannot be read")
    args = parser.parse_args(argv)

    if not args.source.is_file():
        print(f"FAIL: {args.source} does not exist, so the guard cannot be checked", file=sys.stderr)
        return 1

    try:
        analysis = analyse(args.source)
    except OSError as error:
        print(f"cannot read {args.source}: {error}", file=sys.stderr)
        if args.needs_guard:
            print(f"neither answer is known, so the precheck loop must not read this as a skip "
                  f"(exit {NOT_NEEDED} would mean that)", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"FAIL: {args.source} cannot be parsed: {error}", file=sys.stderr)
        if args.needs_guard:
            print(f"FAIL: neither answer is known, so the precheck loop must not read this as a "
                  f"skip (exit {NOT_NEEDED} would mean that)", file=sys.stderr)
        return 1

    if args.needs_guard:
        if analysis.needs_guard:
            print(f"NEEDS GUARD: {FUNCTION} writes {WRITE} at lines "
                  f"{', '.join(map(str, analysis.writes))} with only "
                  f"{len(analysis.covered)} behind a runtime guard, so the patch is required for a "
                  f"16.1 build")
            return 0
        if analysis.function_line is None:
            print(f"NO GUARD NEEDED: {args.source} has no {FUNCTION}, so there is nothing to guard")
        elif not analysis.writes:
            print(f"NO GUARD NEEDED: {FUNCTION} never writes {WRITE}")
        else:
            print(f"NO GUARD NEEDED: every {WRITE} write is already behind a runtime guard")
        return NOT_NEEDED

    if analysis.function_line is None:
        print(f"SKIP: {args.source} has no {FUNCTION}, so there is no proxy configuration write to "
              f"guard")
        print("\nResult: PASS (skipped)")
        return 0
    if not analysis.writes:
        print(f"SKIP: {FUNCTION} in {args.source} never writes {WRITE}, so there is nothing to guard")
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {args.source}")
    print(f"   {FUNCTION} at line {analysis.function_line}")
    print(f"   {WRITE} writes at lines {', '.join(map(str, analysis.writes))}")
    if analysis.guard is not None:
        print(f"   runtime guard {analysis.guard.kind} at line {analysis.guard_line}")
        print(f"   behind it: {', '.join(map(str, analysis.covered)) or 'nothing'}")
    if analysis.failures:
        # Flush first, so the FAIL lines land after the readings that explain them instead of ahead
        # of them when the two streams are interleaved into one log.
        sys.stdout.flush()
        for failure in analysis.failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        print(f"\nResult: FAIL ({len(analysis.failures)} finding(s))", file=sys.stderr)
        return 1
    print(
        f"OK: every {WRITE} write is behind the runtime guard {analysis.guard.kind} at the entry of "
        f"{FUNCTION}, so iOS 16 never sends setProxyConfigurations:"
    )
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
