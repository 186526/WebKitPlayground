#!/usr/bin/env python3
"""Require HAVE_MATERIAL_HOSTING to be off below iOS 26.0 and the file that names those APIs to sit behind it.

Source/WTF/wtf/PlatformHave.h:1730-1734 in the 626 tree defines that macro for macOS 16, every iOS
build and every macCatalyst build, with no deployment-target test on the iOS family, so a build at
IPHONEOS_DEPLOYMENT_TARGET=16.1 still defines it. Its whole body sits under `#if HAVE_MATERIAL_HOSTING`
at Source/WebKit/Platform/cocoa/WKMaterialHostingSupport.swift:24, so that file compiles, and it names
three families of API the 16.1 SDK does not have:

    :99, :101, :103, :105, :107  SwiftUI Material._glass            iOS 26.0
    :138                         View.materialEffect(_:in:)        iOS 26.0
    :184, :197                   CAHostingLayer                    iOS 18.0

The file carries no @available annotation and no inner availability condition, so every one of those
eight sites is an error at a 16.1 deployment target rather than a runtime abort: CI run 49618991221
stopped Build with exit 65 on exactly these eight sites, each printed twice.

The strictest family sets the floor. CAHostingLayer is 18.0 and the other two are 26.0, so the test
is __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000 and not 180000: a gate at 18.0 would still compile the
five _glass arms and the materialEffect call. The case table below pins that direction -- iOS 18.4
has to answer 0 even though CAHostingLayer alone would be satisfied there.

Gating the macro is safe because nothing else reaches the Swift symbols when it is off. The
Objective-C surface in WKMaterialHostingSupport.h:31-73 is wrapped in #if HAVE(MATERIAL_HOSTING), and
every caller of it sits in the same block, which is what GUARDED_SITES records: the Swift file itself,
the header, and the five Objective-C translation units that import or send to the class. A call site
that drops its guard reintroduces a reference to a class the Swift file no longer provides, so the
scan reports it by line rather than trusting the macro.

The five glass cases in AppleVisualEffect.h:46-52 and their switch arms in
RemoteLayerTreePropertyApplier.mm:173-179 carry the same macro, so they preprocess out with it and no
case is left without an arm. That is why closing this macro costs the 16.1 build no switch warning
either.

The 18.3.1 tree at /home/real186/project/ipad-pro-m2/.tmp183/wk183 has no HAVE_MATERIAL_HOSTING
anywhere and no WKMaterialHostingSupport.swift, so the patch cannot apply there and the workflow
skips it.

Usage:
  scripts/check-material-hosting-gate.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
    --source-root WebKit/Source

  # exit 0: every case answers as iOS 26 asks and every listed site sits behind the macro, or the tree
  #         never defines the macro (SKIP)
  # exit 1: a case disagrees, a site is unguarded or its file is gone, the block cannot be read,
  #         PlatformHave.h is missing or cannot be read, or the block dropped the !defined(HAVE_...)
  #         guard

  scripts/check-material-hosting-gate.py --needs-gate --platform-have ... --source-root ...

  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read, or the block dropped the !defined(HAVE_...) guard; the workflow
  #         stops the run on this code rather than reading it as a skip
  # exit 3: nothing to do, so the workflow may skip the patch
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_MATERIAL_HOSTING"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform. iOS 16.1 is the deployment target this build ships;
# 17.0, 18.4 and 25.0 are the versions a reader might expect each API family to appear on, and 18.4
# is the case that separates this gate from one written at 180000. iOS 26.0 is the version the patch
# selects and 26.4 guards against a patch that widens the clause to a later release. The macOS arm
# keeps the 16.0 test upstream gives it, which is why macOS 15 answers 0 and macOS 16 answers 1;
# visionOS, watchOS and tvOS have no arm at all in this block, and the patch leaves that as upstream
# wrote it.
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
        "macOS 15",
        {
            "WTF_PLATFORM_MAC": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000",
        },
        "0",
    ),
    (
        "macOS 16",
        {
            "WTF_PLATFORM_MAC": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__MAC_OS_X_VERSION_MIN_REQUIRED": "160000",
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
        "0",
    ),
    (
        "watchOS 25.0",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "0",
    ),
    (
        "tvOS 25.0",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "0",
    ),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

# (relative path under --source-root, tokens to look for, what the file carries). A token outside a
# positive HAVE_MATERIAL_HOSTING branch is a reference the macro-off build still makes, which is what
# makes a 0 unsafe: the Swift file it points at is not compiled then.
GUARDED_SITES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "WebKit/Platform/cocoa/WKMaterialHostingSupport.swift",
        ("._glass", "materialEffect(", "CAHostingLayer"),
        "the eight API sites run 49618991221 stopped on",
    ),
    (
        "WebKit/Platform/cocoa/WKMaterialHostingSupport.h",
        ("WKMaterialHostingSupport",),
        "the Objective-C surface the callers import",
    ),
    (
        "WebKit/Shared/RemoteLayerTree/RemoteLayerTreePropertyApplier.mm",
        ("WKMaterialHostingSupport",),
        "the host-side call sites",
    ),
    (
        "WebKit/UIProcess/RemoteLayerTree/RemoteLayerTreeHost.mm",
        ("WKMaterialHostingSupport",),
        "the layer creation call site",
    ),
    (
        "WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeHostIOS.mm",
        ("WKMaterialHostingSupport",),
        "the iOS layer creation call site",
    ),
    (
        "WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeViews.h",
        ("WKMaterialHostingSupport",),
        "the hosting view declaration",
    ),
    (
        "WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeViews.mm",
        ("WKMaterialHostingSupport",),
        "the hosting view call sites",
    ),
)

# The Swift file's whole body is one #if. Requiring that line is what pins the enclosure: with it
# gone, the tokens below are either unguarded or guarded by something else.
SWIFT_ANCHOR = re.compile(
    r"^\s*#\s*if\s+(?:HAVE_MATERIAL_HOSTING|HAVE\s*\(\s*MATERIAL_HOSTING\s*\))\s*$"
)
SWIFT_FILE = "WebKit/Platform/cocoa/WKMaterialHostingSupport.swift"

CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
# The macro may be spelled HAVE(MATERIAL_HOSTING) or HAVE_MATERIAL_HOSTING; Platform.h expands the
# first to the second, and the Swift file can only write the second.
GUARD = re.compile(r"HAVE\s*\(\s*MATERIAL_HOSTING\s*\)|\b" + MACRO + r"\b")
# The same two spellings under a negation. Such a branch compiles when the macro is off, so it is the
# opposite of a fence. The search is not anchored to the first term, because `#if A || !HAVE(...)` is
# the same miss as `#if !HAVE(...)`.
NEGATED_GUARD = re.compile(
    r"!\s*\(*\s*(?:defined\s*\(\s*" + MACRO + r"\s*\)"
    r"|HAVE\s*\(\s*MATERIAL_HOSTING\s*\)"
    r"|\b" + MACRO + r"\b)"
)


def is_guard_branch(kind: str, condition: str) -> bool:
    """Say whether a branch compiles only when the macro is on.

    `#ifndef HAVE_X`, `#if !HAVE(...)` and `#elif !defined(HAVE_X)` compile when the macro is off, so
    they do not fence a site even though the macro name appears in the condition. `#ifdef` counts:
    PlatformHave.h defines this macro either to 1 or not at all, so testing definedness is testing
    the value. `#else` counts for nothing on its own; one nested inside a positive arm stays fenced
    because the enclosing entry is still on the stack.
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
    would lose the file name and the loop could not tell the failure from a crash.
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
    `!defined(...)` still passes every case below, yet a `-D` on the command line or an earlier
    defining block would win. The patch and README both promise the guard, so the checker sees it.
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


def unguarded_sites(source_root: Path) -> list[str]:
    """Return each listed token that is not under HAVE_MATERIAL_HOSTING.

    The walk tracks the condition of the branch each line sits in, not merely the outer #if, so a
    token moved into an `#elif HAVE(MATERIAL_HOSTING)` arm counts as guarded while one under
    `#if !HAVE(MATERIAL_HOSTING)` does not. A listed file that exists but cannot be read exits 1
    instead of being read as guarded.
    """
    findings: list[str] = []
    for relative, tokens, _ in GUARDED_SITES:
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
            for token in tokens:
                if token in line:
                    if not any(branches):
                        findings.append(f"{relative}:{number}: {line.strip()}")
                    break
    return findings


def missing_sites(source_root: Path) -> list[str]:
    """Return every GUARDED_SITES file that does not exist under `source_root`."""
    return [relative for relative, _, _ in GUARDED_SITES if not (source_root / relative).is_file()]


def missing_anchor(source_root: Path) -> bool:
    """Whether the Swift file exists but no longer opens its body with #if HAVE_MATERIAL_HOSTING.

    Without this, a file whose outer #if was deleted and whose tokens were left alone reads as a
    single unguarded site rather than as the removed enclosure it is, and a file whose outer #if was
    moved below the tokens reports only the tokens above it. The line itself is the contract.
    """
    path = source_root / SWIFT_FILE
    if not path.is_file():
        return False
    return not any(SWIFT_ANCHOR.match(line) for line in read_source(path, errors="replace").splitlines())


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
    skip and build for hours before the compile stops.
    """
    block = extract_block(header)
    if block is not None:
        with tempfile.TemporaryDirectory(prefix="material-hosting-gate-") as tmp:
            failures, _ = compare_cases(block, clang, Path(tmp))
        if failures:
            for failure in failures:
                print(f"needed: {failure}")
            return NEEDED
    findings = unguarded_sites(source_root)
    missing = missing_sites(source_root)
    if findings:
        for finding in findings:
            print(f"needed: unguarded material hosting site at {finding}")
        return NEEDED
    if block is not None and (missing or missing_anchor(source_root)):
        # The header still opens the surface, so a lost file could hide a site the macro has to
        # fence. Neither answer is known, and guessing "not needed" would skip the patch.
        for relative in missing:
            print(f"cannot tell: {relative} is not under {source_root}, so its material hosting "
                  f"site cannot be checked")
        if missing_anchor(source_root):
            print(f"cannot tell: {SWIFT_FILE} no longer opens with #if HAVE_MATERIAL_HOSTING")
        return CANNOT_TELL
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
    else:
        print("not needed: every deployment-target case already answers the way iOS 26 asks")
    if len(missing) == len(GUARDED_SITES):
        print(f"not needed: no listed site file exists under {source_root}")
    elif missing:
        print(f"not needed: only {len(GUARDED_SITES) - len(missing)} of the {len(GUARDED_SITES)} "
              f"listed site files were read under {source_root}")
    else:
        print(f"not needed: every material hosting site already sits behind {MACRO}")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off below iOS 26.0 and every material hosting site to sit "
            f"behind it."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--source-root",
        type=Path,
        required=True,
        help="WebKit/Source, to check that the listed sites sit behind the macro",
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

    findings = unguarded_sites(args.source_root)
    missing = missing_sites(args.source_root)
    anchor_lost = missing_anchor(args.source_root)
    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        for relative in missing:
            print(f"note: {relative} is not under {args.source_root}, and {MACRO} is never "
                  f"defined, so there is no site to check there")
        if findings or anchor_lost:
            print("FAIL: a material hosting site exists in a tree that never defines the macro:")
            for finding in findings:
                print(f"  {finding}")
            if anchor_lost:
                print(f"  {SWIFT_FILE}: no #if HAVE_MATERIAL_HOSTING opening the file")
            print("\nResult: FAIL", file=sys.stderr)
            return 1
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="material-hosting-gate-") as tmp:
        case_failures, passes = compare_cases(block, clang, Path(tmp))
        failures.extend(case_failures)
        for failure in case_failures:
            print(f"FAIL {failure}")
        for passed in passes:
            print(f"ok   {passed}")

    print(f"== material hosting sites under {args.source_root}")
    for finding in findings:
        failures.append(f"unguarded material hosting site at {finding}")
        print(f"FAIL unguarded material hosting site at {finding}")
    for relative in missing:
        failures.append(f"{relative}: not found under {args.source_root}, so its material hosting "
                        f"site is not checked")
        print(f"FAIL {relative}: not found under {args.source_root}, so its material hosting site "
              f"is not checked")
    if anchor_lost:
        failures.append(f"{SWIFT_FILE}: no #if HAVE_MATERIAL_HOSTING opening the file")
        print(f"FAIL {SWIFT_FILE}: no #if HAVE_MATERIAL_HOSTING opening the file")
    if not findings and not missing and not anchor_lost:
        print(f"ok   every site sits behind {MACRO}")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
