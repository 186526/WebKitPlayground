#!/usr/bin/env python3
"""Require HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER) to be off below iOS 26.0 and the two sends to sit behind it.

Source/WTF/wtf/PlatformHave.h:1699-1706 in the 626 tree defines that macro for five Apple platforms
with no deployment-target test, so a build at IPHONEOS_DEPLOYMENT_TARGET=16.1 compiles both sends in
Source/WebKit/UIProcess/ios/ViewGestureControllerIOS.mm:86-89:

    [[_backTransitionController contentSwipeGestureRecognizer] setEnabled:NO];
    [[_forwardTransitionController contentSwipeGestureRecognizer] setEnabled:NO];

They run inside -[WKSwipeTransitionController initWithViewGestureController:gestureRecognizerView:],
which -[WKWebView setAllowsBackForwardNavigationGestures:] reaches through
ViewGestureController::installSwipeHandler (WKWebView.mm:1711-1713, ViewGestureControllerIOS.mm:196-200),
so any app that turns the back-forward swipe on takes this path. Nothing on it sits inside
BEGIN_BLOCK_OBJC_EXCEPTIONS.

Measured 2026-12-13 on iPad14,4 (Darwin 22.1.0, iOS 16.1) with /var/jb/usr/bin/python3 and ctypes
against /usr/lib/libobjc.A.dylib: class_getInstanceMethod reports null for
contentSwipeGestureRecognizer on _UINavigationInteractiveTransitionBase and on its subclass
_UINavigationInteractiveTransition, while the positive control -[UIScrollView setBounces:] answers
true in the same harness. The class exists and only the selector is missing, which is why the sends
are not messages to nil: the getter raises doesNotRecognizeSelector: before it can return anything.

No sdkdb records the selector -- grep returns nothing for it across
WebKitLibraries/SDKDBs/iphoneos/*.sdkdb -- so the SDK database cannot date it. The release number
comes from the 26 numbering the same UIKit generation gives the liquid glass APIs, which
UIKitCore.partial.sdkdb records with "introduced": "26", and from the HAVE_LIQUID_GLASS block at
PlatformHave.h:1769 that already keys its macOS arm on __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000.

The seam is the macro rather than the two sends. Source/WebKit/Platform/spi/ios/UIKitSPI.h:821-823
declares the getter inside #if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER), so turning the macro off drops
the declaration and both sends in the same edit: a call-site guard would be a second place to keep in
step with this one. Source/WebKit/Configurations/AllowedSPI.toml:156-161 registers the selector with
requires = ["HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER"]. Turning the macro off deactivates that block:
_add_allowlist (sdkdb.py:381-439) stores the requirement as a condition_chain row,
_materialize_active_conditions (sdkdb.py:478-493) walks the chain and inserts the entry into
active_cond only when the condition holds, and _query_allowed_imports (sdkdb.py:520-539) joins
allow.cond_id to active_cond and keeps a row only under HAVING allow_found > 0. An entry whose macro
is absent from the build's defines therefore never reaches the unused-name report, so gating the
macro cannot fail the SPI audit with an unused selector.

The 18.3.1 tree at /home/real186/project/ipad-pro-m2/.tmp183/wk183 has no such macro and no
contentSwipeGestureRecognizer anywhere, so there is no upstream shape to copy and the version gate is
the only correct fix.

Usage:
  scripts/check-content-swipe-gesture-recognizer-gate.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
    --source-root WebKit/Source

  # exit 0: every case answers as iOS 26 asks and both sends sit behind the macro, or the tree never
  #         defines the macro (SKIP); a send source that does not exist is skipped too, because the
  #         18.3.1 tree has no such caller and a renamed file is caught by the compile
  # exit 1: a case disagrees, a send is unguarded, the block cannot be read, PlatformHave.h is
  #         missing or cannot be read, or a send source exists and cannot be read, or the block
  #         dropped the !defined(HAVE_...) guard

  scripts/check-content-swipe-gesture-recognizer-gate.py --needs-gate --platform-have ... --source-root ...

  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read, so PlatformHave.h or a send source could not be opened, or the
  #         block dropped the !defined(HAVE_...) guard; the workflow stops the run on this code
  #         rather than reading it as a skip
  # exit 3: nothing to do, so the workflow may skip the patch

A tree with no HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER block prints SKIP and exits 0: that is the shape
of the 18.3.1 tree, where the macro, the SPI declaration and both sends do not exist and the patch
cannot apply. A block that exists but whose condition dropped the !defined(HAVE_...) guard is a
failure, not a skip: the macro would then be defined on any tree that already set it, including the
deployment targets this gate keeps it off.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is supplied that the real build would not
# supply. iOS 16.1 is the deployment target this build ships, and the device readings come from it.
# 17.0, 18.4 and 25.0 are the versions a reader might expect the UIKit SPI to appear on; the 26.0
# case is the one the patch selects, and 26.4 guards against a patch that widens the clause to a
# later release. macCatalyst, visionOS, watchOS and tvOS keep the answers their own version
# numbering gives them: the patch only puts a test on the iOS arm.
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
        "iOS 17.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "0",
    ),
    (
        "iOS 18.4",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "180400",
        },
        "0",
    ),
    (
        "iOS 25.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "0",
    ),
    (
        "iOS 26.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "260000",
        },
        "1",
    ),
    (
        "iOS 26.4",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "260400",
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
        "macCatalyst 25.0",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "0",
    ),
    (
        "macCatalyst 26.0",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "260000",
        },
        "1",
    ),
    (
        "visionOS 25.0",
        {
            "WTF_PLATFORM_VISION": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__VISION_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "1",
    ),
    (
        "watchOS 25.0",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "1",
    ),
    (
        "tvOS 25.0",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "1",
    ),
    (
        "macOS 26",
        {
            "WTF_PLATFORM_MAC": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__MAC_OS_X_VERSION_MIN_REQUIRED": "260000",
        },
        "0",
    ),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

# The two sends the macro guards, relative to --source-root, and the token that identifies each one.
# A tree that never defines the macro has no such lines; the scan is then empty and the tree passes.
SEND_SOURCES: tuple[tuple[str, str], ...] = (
    ("WebKit/UIProcess/ios/ViewGestureControllerIOS.mm", "contentSwipeGestureRecognizer"),
)

CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
# The macro may be spelled HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER) or HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER;
# Platform.h expands the first to the second, and a patch is free to write either inside an #if.
GUARD = re.compile(r"HAVE\s*\(\s*" + MACRO.removeprefix("HAVE_") + r"\s*\)|\b" + MACRO + r"\b")
# The same two spellings under a negation. Such a branch compiles when the macro is off, so it is the
# opposite of a fence: reading it as one would pass the shape this gate exists to catch. The search is
# not anchored to the first term, because `#if A || !HAVE(...)` and `#if (!HAVE(...))` are the same
# miss as `#if !HAVE(...)`; a branch that tests the macro both ways cannot be a fence either.
NEGATED_GUARD = re.compile(
    r"!\s*\(*\s*(?:defined\s*\(\s*" + MACRO + r"\s*\)"
    r"|HAVE\s*\(\s*" + MACRO.removeprefix("HAVE_") + r"\s*\)"
    r"|\b" + MACRO + r"\b)"
)


def is_guard_branch(kind: str, condition: str) -> bool:
    """Say whether a branch compiles only when the macro is on.

    `#ifndef HAVE_X`, `#if !HAVE(...)` and `#elif !defined(HAVE_X)` compile when the macro is off,
    so they do not fence a send even though the macro name appears in the condition. The test is not
    anchored to the first term, so `#if (!HAVE(...))` and `#if A || !HAVE(...)` are caught too.
    `#ifdef` counts: PlatformHave.h defines this macro either to 1 or not at all, so testing
    definedness is testing the value. `#else` counts for nothing on its own; an `#else` nested inside
    a positive arm stays fenced because the enclosing entry is still on the stack.
    """
    if kind in ("if", "elif"):
        return bool(GUARD.search(condition)) and not NEGATED_GUARD.search(condition)
    if kind == "ifdef":
        return bool(GUARD.search(condition))
    return False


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


def read_source(path: Path, errors: str = "strict") -> str:
    """Return the file's text, or exit 1 naming it when it cannot be read.

    The precheck loop reads this script's --needs-gate answer and treats exit 1 as "neither answer is
    known". An OSError allowed to escape would still exit 1, but as a traceback: the workflow log
    would lose the file name and the loop could not tell the failure from a crash. So the read is
    turned into the documented diagnostic here.
    """
    try:
        return path.read_text(encoding="utf-8", errors=errors)
    except OSError as error:
        raise SystemExit(f"Error: cannot read {path}: {error.strerror or error}") from error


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
    lines = read_source(header).splitlines()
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
    # The #define line is kept and a marker is emitted after it, so the marker only exists when the
    # block's own condition held. A trailing #ifndef writes 0 for the other arm.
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


def unguarded_sends(source_root: Path) -> list[str]:
    """Return each send of the macro-guarded getter that is not under HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER).

    The walk tracks the condition of the branch each line sits in, not merely the outer #if, so a
    send moved into an `#elif HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)` arm counts as guarded, while
    one under `#if !HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)` does not: that arm compiles exactly when
    the macro is off. An `#else` never fences on its own, because the send in it compiles only when
    the `#if` above did not; an `#else` nested inside a positive arm stays fenced through the outer
    entry still on the stack. A caller file that exists but cannot be read is a different answer:
    is_file() cannot tell the two apart, so the read is attempted and an OSError there exits 1
    instead of reading the file as guarded.
    """
    findings: list[str] = []
    for relative, token in SEND_SOURCES:
        path = source_root / relative
        if not path.is_file():
            continue
        branches: list[bool] = []
        for number, line in enumerate(read_source(path, errors="replace").splitlines(), 1):
            conditional = CONDITIONAL.match(line)
            if conditional:
                kind, rest = conditional.group(1), conditional.group(2).strip()
                if kind in ("if", "ifdef", "ifndef"):
                    branches.append(is_guard_branch(kind, rest))
                elif kind == "elif":
                    if branches:
                        branches[-1] = is_guard_branch(kind, rest)
                elif kind == "else":
                    if branches:
                        branches[-1] = False
                elif branches:
                    branches.pop()
                continue
            if token not in line:
                continue
            if not any(branches):
                findings.append(f"{relative}:{number}: {line.strip()}")
    return findings


def missing_sends(source_root: Path) -> list[str]:
    """Return every SEND_SOURCES file that does not exist under `source_root`.

    The 18.3.1 tree has neither the macro nor the file, so an absent file is expected there and the
    caller only notes it. A tree that still defines the macro and has lost the file cannot be checked
    for a send, so the caller reports the name instead of reading an empty scan as "all guarded".
    """
    return [relative for relative, _ in SEND_SOURCES if not (source_root / relative).is_file()]


def compare_cases(block: str, clang: str, work: Path) -> tuple[list[str], list[str]]:
    """Return (failures, passes) for every case, comparing the block's value with the table."""
    failures: list[str] = []
    passes: list[str] = []
    for label, defines, expected in CASES:
        value, diagnostics = evaluate_block(block, defines, work, clang)
        if not value:
            failures.append(f"{label}: could not evaluate the block ({diagnostics})")
        elif value != expected:
            failures.append(f"{label}: {MACRO} is {value}, expected {expected}")
        else:
            passes.append(f"{label}: {MACRO} is {value}")
    return failures, passes


def needs_gate(header: Path, source_root: Path, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.
    """
    block = extract_block(header)
    if block is not None:
        with tempfile.TemporaryDirectory(prefix="content-swipe-gate-") as tmp:
            failures, _ = compare_cases(block, clang, Path(tmp))
        if failures:
            for failure in failures:
                print(f"needed: {failure}")
            return NEEDED
    findings = unguarded_sends(source_root)
    missing = missing_sends(source_root)
    if findings:
        for finding in findings:
            print(f"needed: unguarded content-swipe send at {finding}")
        return NEEDED
    if block is not None and missing:
        # The header still opens the surface, so a lost caller file could hide a send the patch has
        # to guard. Neither answer is known, and guessing "not needed" would skip the patch.
        for relative in missing:
            print(f"cannot tell: {relative} is not under {source_root}, so its content-swipe send "
                  f"cannot be checked")
        return CANNOT_TELL
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
    else:
        print("not needed: every deployment-target case already answers the way iOS 26 asks")
    for relative in missing:
        print(f"note: {relative} is not under {source_root}, and {MACRO} is never defined, so there "
              f"is no send to check there")
    if len(missing) == len(SEND_SOURCES):
        print(f"not needed: no listed caller file exists under {source_root}")
    elif missing:
        print(f"not needed: only {len(SEND_SOURCES) - len(missing)} of the {len(SEND_SOURCES)} listed "
              f"caller files were read under {source_root}")
    else:
        print("not needed: every content-swipe send already sits behind HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off below iOS 26.0 and every content-swipe send to sit behind it."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--source-root",
        type=Path,
        required=True,
        help="WebKit/Source, to check that the guarded sends sit behind the macro",
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        raise SystemExit(f"Error: {args.platform_have} not found")
    if not args.source_root.is_dir():
        raise SystemExit(f"Error: {args.source_root} not found")

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, args.source_root, clang)

    findings = unguarded_sends(args.source_root)
    missing = missing_sends(args.source_root)
    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        for relative in missing:
            print(f"note: {relative} is not under {args.source_root}, and {MACRO} is never defined, "
                  f"so there is no send to check there")
        if findings:
            print("FAIL: a content-swipe send exists in a tree that never defines the macro:")
            for finding in findings:
                print(f"  {finding}")
            print("\nResult: FAIL", file=sys.stderr)
            return 1
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="content-swipe-gate-") as tmp:
        case_failures, passes = compare_cases(block, clang, Path(tmp))
        failures.extend(case_failures)
        for failure in case_failures:
            print(f"FAIL {failure}")
        for passed in passes:
            print(f"ok   {passed}")

    print(f"== content-swipe sends under {args.source_root}")
    for finding in findings:
        failures.append(f"unguarded content-swipe send at {finding}")
        print(f"FAIL unguarded content-swipe send at {finding}")
    for relative in missing:
        failures.append(f"{relative}: not found under {args.source_root}, so its content-swipe send "
                        f"is not checked")
        print(f"FAIL {relative}: not found under {args.source_root}, so its content-swipe send "
              f"is not checked")
    if not findings and not missing:
        print(f"ok   every send sits behind {MACRO}")
    elif not findings and len(missing) == len(SEND_SOURCES):
        print(f"FAIL no listed caller file exists under {args.source_root}")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
