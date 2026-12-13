#!/usr/bin/env python3
"""Require the two iOS 17 window-scene geometry reads to be unreachable at an iOS 16 deployment target.

Two facts on the 16.1 device (readings from tower, 2026-12-13, iPad14,4, Darwin 22.1.0, ctypes against
/usr/lib/libobjc.A.dylib):

  -[UIWindowSceneGeometry coordinateSpace]   absent. class_copyMethodList lists seven instance methods
                                             on the class (interfaceOrientation, copyWithZone:, _init,
                                             isEqual:, systemFrame, _setInterfaceOrientation:,
                                             _setSystemFrame:) and coordinateSpace is not among them.
  -[UIScene coordinateSpace]                 absent too, so the 16.1 tree has no second way to ask.
  -[UIWindowSceneGeometry isInteractivelyResizing]
                                             absent.
  -[UIWindowSceneGeometry interfaceOrientation], -systemFrame, -[UIView layer]
                                             present, the positive controls in the same run.

Source/WTF/wtf/PlatformHave.h defines HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE for every
PLATFORM(IOS) with no deployment-target test in the 626 tree, so two reads compile into a 16.1 build:

  WKWebViewIOS.mm:1941  [scene coordinateSpace].bounds.size inside the #else arm of that macro.
                        -didMoveToWindow calls -_updateLastKnownWindowSizeAndOrientation
                        unconditionally, so every WKWebView added to a window reaches it. The #else
                        arm sends coordinateSpace to UIScene, which 16.1 does not implement either.
  WKWebViewIOS.mm:1247  self.window.windowScene.effectiveGeometry.isInteractivelyResizing, sent with
                        no capability test for Safari and SFSafariViewController on every deferred
                        geometry update.

patches/ios16-ui-window-scene-geometry-coordinate-space-gate.patch fixes both: the macro gains
__IPHONE_OS_VERSION_MIN_REQUIRED >= 170000 for the iOS family, a new #elif PLATFORM(IOS) ||
PLATFORM(MACCATALYST) arm records CGSizeZero for the size while still reading
-[UIWindowSceneGeometry interfaceOrientation], and :1247 tests respondsToSelector: the way :4840
already tests the same getter.

Why not copy 18.3.1: that tree has no such macro at all and reads scene.coordinateSpace at its own
:1941 against an iOS 18 system, so the read is correct there and unavailable on 16.1. The 626 tree
also reads [scene coordinateSpace] in the #else arm rather than scene.coordinateSpace, which is the
same send spelled differently.

Usage:
  scripts/check-ui-window-scene-geometry-coordinate-space.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
    --webkit-m WebKit/Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm

  # exit 0: the macro is off below iOS 17 and on from 17.0, and every isInteractivelyResizing send
  #         sits behind a respondsToSelector: test; or the tree never defines the macro (SKIP)
  # exit 1: an unguarded read remains, the file shapes cannot be read, or the block dropped the
  #         !defined(HAVE_...) guard

  scripts/check-ui-window-scene-geometry-coordinate-space.py --needs-gate \
    --platform-have <PlatformHave.h> --webkit-m <WKWebViewIOS.mm>
  # exit 0: the ref needs the patch
  # exit 3: it does not (already gated, or no such macro/send)
  # exit 1: neither answer is known, including when the block dropped the !defined(HAVE_...) guard

A tree with no HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE macro prints SKIP and exits 0: that is
the 18.3.1 shape, where the patch cannot apply and the workflow skips it. A block that exists but whose
condition dropped the !defined(HAVE_...) guard is a failure, not a skip: the macro would then be
defined on any tree that already set it, including the deployment targets this gate keeps it off.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE"
GETTER = "isInteractivelyResizing"
FUNCTION = "_updateLastKnownWindowSizeAndOrientation"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). The iOS-family entries are the two deployment targets this
# question turns on; the rest hold the values the 18.3.1 clause gives those platforms, so a patch
# that drops one of them fails here rather than on that platform later.
CASES: tuple[tuple[str, dict[str, str], str], ...] = (
    (
        "iOS 16.1",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
        },
        "0",
    ),
    (
        "iOS 16.7",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160700",
        },
        "0",
    ),
    (
        "iOS 17.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "1",
    ),
    (
        "macCatalyst 16.1",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
        },
        "0",
    ),
    (
        "macCatalyst 17.0",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "1",
    ),
    (
        "visionOS",
        {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"},
        "1",
    ),
    (
        "watchOS 10",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "100000",
        },
        "1",
    ),
    (
        "tvOS 17",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "1",
    ),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

# The three arms the patched method has to keep. Matched on the line's own text rather than on a
# line number, because the patch shifts the method as other patches land above it.
SIZE_ARMS = (
    ("#if HAVE(UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE)", "[geometry coordinateSpace].bounds.size,"),
    ("#elif PLATFORM(IOS) || PLATFORM(MACCATALYST)", "CGSizeZero,"),
    ("#else", "[scene coordinateSpace].bounds.size,"),
)


def find_clang() -> str:
    """Resolve clang, preferring Xcode's copy on macOS."""
    if shutil.which("xcrun"):
        found = subprocess.run(
            ["xcrun", "--find", "clang"], capture_output=True, text=True, check=False
        )
        candidate = found.stdout.strip()
        if found.returncode == 0 and candidate:
            return candidate
    resolved = shutil.which("clang")
    if not resolved:
        raise SystemExit("Error: clang not found in PATH")
    return resolved


def if_condition(lines: list[str], start: int) -> str:
    """Fold the #if at `start` and its backslash continuations into one line."""
    parts: list[str] = []
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.endswith("\\"):
            parts.append(stripped[:-1])
            continue
        parts.append(stripped)
        break
    return " ".join(parts)


def require_not_defined_guard(condition: str, header: Path) -> None:
    """Fail unless the block's condition keeps the "only define when not already defined" guard.

    Without this assertion a header that gates the macro correctly on deployment target but drops
    `!defined(...)` still passes: every case below evaluates as intended, yet a `-D` on the command
    line or an earlier defining block would win. The patch and README both promise the guard, so the
    checker has to see it. `#ifndef MACRO` is the same guard written the other way.
    """
    if f"!defined({MACRO})" in condition or f"#ifndef {MACRO}" in condition:
        return
    raise SystemExit(
        f"Error: the #if block around {MACRO} in {header} no longer carries the "
        f"!defined({MACRO}) guard: {condition}"
    )


def extract_block(header: Path) -> str | None:
    """Return the #if/#endif block that defines MACRO, or None when the header has no such macro.

    Anchored on the #define rather than on a fixed condition, so a ref that rewrites the condition,
    or a patch that rewords it, still yields the block the compiler would read. None is a legitimate
    answer: the 18.3.1 tree never defines this macro, which is why the patch cannot apply there and
    the workflow skips it.

    A block that exists but whose condition dropped `!defined(MACRO)` is a failure, not a skip: the
    macro would then be defined on any tree that already set it, including the deployment targets
    this gate is meant to keep it off.
    """
    lines = header.read_text(encoding="utf-8").splitlines()
    defines = [n for n, line in enumerate(lines) if line.strip().startswith(f"#define {MACRO} ")]
    if not defines:
        return None
    define = defines[0]
    start = define
    while start >= 0 and not lines[start].lstrip().startswith("#if"):
        start -= 1
    end = define
    while end < len(lines) and not lines[end].lstrip().startswith("#endif"):
        end += 1
    if start < 0 or end >= len(lines):
        raise SystemExit(f"Error: could not find the #if/#endif block around {MACRO} in {header}")
    condition = re.sub(r"/\*.*?\*/|//.*$", " ", if_condition(lines, start))
    require_not_defined_guard(condition, header)
    return "\n".join(lines[start : end + 1]) + "\n"


def evaluate_block(block: str, defines: dict[str, str], work: Path, clang: str) -> tuple[str, str]:
    """Preprocess the block under `defines` and return the macro's value and clang's diagnostics."""
    source = work / "probe.cpp"
    source.write_text(
        PROLOGUE
        + block.replace(f"#define {MACRO} 1", f"#define {MACRO} 1\nH1_VALUE 1", 1)
        + f"#ifndef {MACRO}\nH1_VALUE 0\n#endif\n",
        encoding="utf-8",
    )
    args = [clang, "-E", "-P", "-x", "c++", str(source)]
    args += [f"-D{name}={value}" for name, value in defines.items()]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return "", result.stderr.strip() or f"clang exited {result.returncode}"
    for line in result.stdout.splitlines():
        if line.startswith("H1_VALUE "):
            return line.split()[1], result.stderr.strip()
    return "", "clang produced no H1_VALUE line"


def method_body(text: str, name: str) -> tuple[int, int] | None:
    """Return the offsets of an Objective-C method's body braces, or None when the method is absent."""
    match = re.search(rf"^-\s*\(\s*void\s*\)\s*{re.escape(name)}\s*\n?\s*\{{", text, re.MULTILINE)
    if not match:
        return None
    opening = text.rindex("{", match.start(), match.end())
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return opening, index
    return None


def preprocessor_conditionals(text: str) -> list[tuple[str, str, int]]:
    """Return (keyword, condition, offset) for every #if/#elif/#else/#endif in the text."""
    directives: list[tuple[str, str, int]] = []
    for match in re.finditer(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b(.*)$", text, re.MULTILINE):
        directives.append((match.group(1), match.group(2).strip(), match.start()))
    return directives


def check_method(text: str, failures: list[str], notes: list[str]) -> None:
    """Require the method's size block to have the three arms the patch leaves behind."""
    body = method_body(text, FUNCTION)
    if body is None:
        failures.append(f"{FUNCTION} is absent, so the patch's second hunk has no anchor")
        return
    start, end = body
    region = text[start:end]
    position = 0
    for directive, expected in SIZE_ARMS:
        found = region.find(directive, position)
        if found < 0:
            failures.append(f"{FUNCTION}: no `{directive}` arm after offset {position}")
            continue
        following = region.find(expected, found)
        if following < 0:
            failures.append(f"{FUNCTION}: `{directive}` arm does not carry `{expected}`")
            continue
        notes.append(f"{FUNCTION}: `{directive}` carries `{expected}`")
        position = found + 1
    if "[geometry interfaceOrientation]" not in region:
        failures.append(f"{FUNCTION}: the orientation read `[geometry interfaceOrientation]` is gone")


def selector_test_offsets(text: str) -> list[int]:
    """Return the offsets of every respondsToSelector: test naming GETTER."""
    return [m.start() for m in re.finditer(rf"respondsToSelector\s*:\s*@selector\s*\(\s*{GETTER}\s*\)", text)]


def send_offsets(text: str) -> list[int]:
    """Return the offsets of every GETTER property read, excluding @selector(...) spellings.

    A property read is the `.<GETTER>` form the two sites use. `@selector(isInteractivelyResizing)`
    is a string, not a read, so the match has to skip those.
    """
    sends: list[int] = []
    for match in re.finditer(rf"\.{GETTER}\b", text):
        prefix = text[max(0, match.start() - 40) : match.start()]
        if "@selector(" in prefix and ")" not in prefix[len("@selector(") :]:
            continue
        sends.append(match.start())
    return sends


def guarded_ranges(text: str) -> list[tuple[int, int]]:
    """Return the offset ranges a respondsToSelector: test protects.

    Two shapes count. The `&&` shape keeps the read in the same condition as the test, so any read
    between the test and the end of that statement is protected. The block shape puts the read in
    the braces the test's `if` opens, so the whole matched brace range is protected. Both forms
    appear in the tree: :1247 is the `&&` shape and :4840 the block shape.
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
        # The `&&` shape protects up to the end of its statement, whether or not a block follows.
        statement_end = text.find(";", test)
        if statement_end >= 0:
            brace_after_test = text.find("{", test, statement_end)
            limit = brace_after_test if brace_after_test >= 0 else statement_end
            ranges.append((test, limit))
    return ranges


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


def check_sends(text: str, failures: list[str], notes: list[str]) -> None:
    """Require every GETTER read in the file to sit behind a respondsToSelector: test."""
    sends = send_offsets(text)
    if not sends:
        notes.append(f"no {GETTER} read in the file")
        return
    ranges = guarded_ranges(text)
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
    for send in sends:
        line = sum(1 for start in line_starts if start <= send)
        if any(start <= send < end for start, end in ranges):
            notes.append(f"line {line}: {GETTER} read is behind respondsToSelector:")
        else:
            failures.append(f"line {line}: {GETTER} is read with no respondsToSelector: test")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off at an iOS 16 deployment target and every {GETTER} read to be "
            "behind a runtime capability test."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument("--webkit-m", type=Path, required=True, help="WKWebViewIOS.mm")
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    for path in (args.platform_have, args.webkit_m):
        if not path.is_file():
            raise SystemExit(f"Error: {path} not found")

    clang = find_clang()
    text = args.webkit_m.read_text(encoding="utf-8")
    block = extract_block(args.platform_have)

    unguarded = [send for send in send_offsets(text) if not any(
        start <= send < end for start, end in guarded_ranges(text)
    )]

    if args.needs_gate:
        if block is None:
            print(f"not needed: {args.platform_have} never defines {MACRO}")
            return NOT_NEEDED
        keyed_platforms = ("WTF_PLATFORM_IOS", "WTF_PLATFORM_MACCATALYST")
        with tempfile.TemporaryDirectory(prefix="window-scene-geometry-gate-") as tmp:
            work = Path(tmp)
            for label, defines, expected in CASES:
                if not any(defines.get(name) for name in keyed_platforms):
                    continue
                value, diagnostics = evaluate_block(block, defines, work, clang)
                if not value:
                    print(f"cannot tell: {label} could not be evaluated ({diagnostics})")
                    return CANNOT_TELL
                if value != expected:
                    print(f"needed: {label} evaluates {MACRO} to {value}, expected {expected}")
                    return NEEDED
        if unguarded:
            line = text.count("\n", 0, unguarded[0]) + 1
            print(f"needed: {GETTER} is read with no respondsToSelector: test at line {line}")
            return NEEDED
        print("not needed: the gate and both runtime tests already hold")
        return NOT_NEEDED

    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no iOS 16 read to gate")
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    entries: list[tuple[bool, str]] = []
    failures: list[str] = []
    notes: list[str] = []
    with tempfile.TemporaryDirectory(prefix="window-scene-geometry-gate-") as tmp:
        work = Path(tmp)
        for label, defines, expected in CASES:
            value, diagnostics = evaluate_block(block, defines, work, clang)
            if not value:
                ok = False
                entry = f"{label}: could not evaluate the block ({diagnostics})"
            elif value != expected:
                ok = False
                entry = f"{label}: {MACRO} is {value}, expected {expected}"
            else:
                ok = True
                entry = f"{label}: {MACRO} is {value}"
            if not ok:
                failures.append(entry)
            entries.append((ok, entry))

    check_method(text, failures, notes)
    check_sends(text, failures, notes)

    for ok, entry in entries:
        print(f"{'ok  ' if ok else 'FAIL'} {entry}")
    for note in notes:
        print(f"ok   {note}")
    for failure in failures[sum(1 for ok, _ in entries if not ok) :]:
        print(f"FAIL {failure}")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
