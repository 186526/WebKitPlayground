#!/usr/bin/env python3
"""Require HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) to be off at an iOS 16 deployment target.

Source/WTF/wtf/PlatformHave.h defines that macro for every PLATFORM(COCOA) in the 626 tree, with no
deployment-target test, so ResourceRequestCocoa.mm:55 and :254 and NetworkDataTaskCocoa.mm:92 and :95
compile into the build at IPHONEOS_DEPLOYMENT_TARGET=16.1. Those four sends reach
-[NSMutableURLRequest _useEnhancedPrivacyMode] and -[NSMutableURLRequest _blockTrackers], which the
16.1 CFNetwork does not implement: tower readings from 2026-12-13 on iPad14,4 (Darwin 22.1.0, iOS
16.1) via ctypes against /usr/lib/libobjc.A.dylib report class_respondsToSelector: false for both
getter/setter pairs on a real NSMutableURLRequest, while the positive controls
_privacyProxyFailClosedForUnreachableNonMainHosts, _setPrivacyProxyFailClosedForUnreachableNonMainHosts:,
_setProhibitPrivacyProxy:, attribution, URL and HTTPMethod all report true in the same run.

The 18.3.1 tree carries the missing clause: it keys the macro on __IPHONE_OS_VERSION_MIN_REQUIRED >=
170000 for the iOS-family platforms. patches/ios16-advanced-privacy-protections-deployment-gate.patch
restores that clause in the 626 tree, and this script evaluates the resulting #if block once per
platform and deployment target so a ref that rewrites the block, or a patch that stops applying,
fails here instead of as an unrecognized selector on the device. The block's condition must also keep
the !defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) guard the 18.3.1 tree and the patch
both carry: without it a tree that defines the macro earlier would still arm the sends, and the
per-platform cases below would not notice.

The seam is the macro rather than the four send sites because resource request construction and the
network data task both need one answer: ResourceRequest's NSURLRequest constructor runs for every
request built from a platform request, and NetworkDataTaskCocoa::enableAdvancedPrivacyProtections
runs for every task. Four call-site guards would each have to repeat the same version test, and the
next reader added upstream would start unguarded; the macro is where upstream states the answer.

Unlike the TOML allowlist audit M84 deals with, nothing outside the preprocessor interprets this
macro: the compiler reads PlatformHave.h directly, and the workflow passes no -DHAVE_... on the
command line, so the block below is the only switch.

Usage:
  scripts/check-advanced-privacy-protections-gate.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: the macro is off below iOS 17 and on from 17.0, or the tree never defines it (SKIP)
  # exit 1: the macro is still unconditional for a platform below iOS 17, the block cannot be read,
  #         or the block dropped the !defined(HAVE_...) guard

A tree with no such block prints SKIP and exits 0: that is the shape of the pre-17.0 tags, where the
macro never existed and the four sends do not compile at all, so the patch cannot apply and the
workflow skips it.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is supplied that the real build would not
# supply. iOS 16.1 is the deployment target this build ships, and 17.0 is the version CFNetwork
# gained both properties. The other platforms hold the values the 18.3.1 clause gives them, so a
# patch that widens the clause to one of them fails here rather than on that platform later.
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
        "macOS 13",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "130000"},
        "0",
    ),
    (
        "macOS 14",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "140000"},
        "1",
    ),
    (
        "visionOS",
        {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"},
        "1",
    ),
    (
        "tvOS 16",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "160000",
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
        "1",
    ),
    (
        "watchOS 9",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "90000",
        },
        "0",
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
    answer: the tags before Safari-17.0 never define this macro, which is why the patch cannot apply
    there and the workflow skips it. The caller prints SKIP in that case instead of failing.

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
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.
    """
    block = extract_block(header)
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
        return NOT_NEEDED
    keyed_platforms = ("WTF_PLATFORM_IOS", "WTF_PLATFORM_MACCATALYST", "WTF_PLATFORM_MAC")
    with tempfile.TemporaryDirectory(prefix="advanced-privacy-gate-") as tmp:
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
    print(f"not needed: every deployment-target case already answers the way iOS 17 asks")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off at an iOS 16 deployment target and on from iOS 17.0."
        )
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
    with tempfile.TemporaryDirectory(prefix="advanced-privacy-gate-") as tmp:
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
