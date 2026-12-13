#!/usr/bin/env python3
"""Require HAVE(UITOUCH_ROLLANGLE) to be off below iOS 17.5.

Source/WTF/wtf/PlatformHave.h defines that macro for every PLATFORM(IOS), PLATFORM(MACCATALYST) and
PLATFORM(VISION) build in the 626 tree, with no deployment-target test, so
Source/WebKit/UIProcess/ios/WKTouchEventsGestureRecognizer.mm:241 compiles
`return touch.rollAngle;` into a build whose deployment target is 16.1. The property is iOS 17.5:
WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb marks the UITouch property with
"introduced": "17.5", and a probe of the UITouch class on the 16.1 device lists 89 instance methods
with neither rollAngle nor setRollAngle: among them, while force, maximumPossibleForce,
altitudeAngle, timestamp, type, locationInView: and azimuthAngleInView: are all present in the same
run. The 18.3.1 tree has no such macro and no rollAngle reference at all.

The seam is the macro rather than a respondsToSelector: test at the read, because the same macro also
guards the ExposeRollAngleAsTwistEnabled preference at
Source/WTF/Scripts/Preferences/UnifiedWebPreferences.yaml:2154. Turning the macro off removes the
setting together with the read, which is the wanted shape on 16.1: a user-visible preference that
cannot do anything is a second answer to the same question.

The threshold is 170500, not 175000. Apple encodes __IPHONE_OS_VERSION_MIN_REQUIRED as
major * 10000 + minor * 100, so 17.5 is 170500; 175000 would decode as 17.50 and is unreachable
from any real SDK. The 18.3.1 tree never gained this macro, so the clause is this patch's own.

Usage:
  scripts/check-uitouch-rollangle-gate.py --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: the macro is off below iOS 17.5 and on from 17.5, or the tree never defines it (SKIP)
  # exit 1: the macro is on below iOS 17.5, the block cannot be read, or the block dropped the
  #         !defined(HAVE_...) guard

  scripts/check-uitouch-rollangle-gate.py --needs-gate \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: the tree still defines the macro unconditionally, so the patch is needed
  # exit 1: the block could not be read, which must not be read as a skip, or the block dropped the
  #         !defined(HAVE_...) guard
  # exit 3: the tree never defines the macro, or the block already answers the way iOS 17.5 asks

A tree with no such block prints SKIP and exits 0 in the plain mode, and answers 3 in --needs-gate.
That is the shape of the 18.3.1 tree, where the macro never existed and the read in
WKTouchEventsGestureRecognizer.mm does not compile at all, so the patch cannot apply and the workflow
skips it. A block that exists but whose condition dropped the !defined(HAVE_...) guard is a failure,
not a skip: the macro would then be defined on any tree that already set it, including the deployment
targets this gate keeps it off.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_UITOUCH_ROLLANGLE"

# --needs-gate's three answers. NOT_NEEDED is distinct from 0 so that a parse failure cannot be
# mistaken for either a skip or a required patch.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is supplied that the real build would not
# supply. 16.1 is the deployment target this build ships, 17.5 is the version the SDKDB records, and
# 17.4 is the last target below it. The other platforms hold the values the kept arms give them:
# visionOS is unconditional because the 626 tree and this patch both keep it so, and macOS, watchOS
# and tvOS are 0 because none of the three platform arms names them.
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
        "iOS 17.4",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170400",
        },
        "0",
    ),
    (
        "iOS 17.5",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170500",
        },
        "1",
    ),
    (
        "iOS 18.3",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "180300",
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
        "macCatalyst 17.5",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170500",
        },
        "1",
    ),
    (
        "macOS 14",
        {
            "WTF_PLATFORM_MAC": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__MAC_OS_X_VERSION_MIN_REQUIRED": "140000",
        },
        "0",
    ),
    (
        "visionOS 1.0",
        {
            "WTF_PLATFORM_VISION": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
        },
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
        "0",
    ),
    (
        "tvOS 17",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "0",
    ),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""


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
    the workflow skips it. The callers report that as SKIP or NOT_NEEDED instead of failing.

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


def needs_gate(header: Path, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. The iOS and macCatalyst cases are the ones that can be wrong in the
    unpatched tree, so only those decide; the others are the plain mode's business.
    """
    block = extract_block(header)
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
        return NOT_NEEDED
    with tempfile.TemporaryDirectory(prefix="uitouch-rollangle-gate-") as tmp:
        work = Path(tmp)
        for label, defines, expected in CASES:
            if not (defines.get("WTF_PLATFORM_IOS") or defines.get("WTF_PLATFORM_MACCATALYST")):
                continue
            value, diagnostics = evaluate_block(block, defines, work, clang)
            if not value:
                print(f"cannot tell: {label} could not be evaluated ({diagnostics})")
                return CANNOT_TELL
            if value != expected:
                print(f"needed: {label} evaluates {MACRO} to {value}, expected {expected}")
                return NEEDED
    print("not needed: every iOS and macCatalyst case already answers the way iOS 17.5 asks")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"Require {MACRO} to be off below iOS 17.5 and on from 17.5."
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        raise SystemExit(f"Error: {args.platform_have} not found")

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, clang)

    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="uitouch-rollangle-gate-") as tmp:
        work = Path(tmp)
        for label, defines, expected in CASES:
            value, diagnostics = evaluate_block(block, defines, work, clang)
            if not value:
                failures.append(f"{label}: could not evaluate the block ({diagnostics})")
                print(f"FAIL {label}: {diagnostics}")
                continue
            if value != expected:
                failures.append(f"{label}: {MACRO} is {value}, expected {expected}")
                print(f"FAIL {label}: {MACRO} is {value}, expected {expected}")
            else:
                print(f"ok   {label}: {MACRO} is {value}")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
