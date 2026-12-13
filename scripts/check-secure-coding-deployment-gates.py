#!/usr/bin/env python3
"""Require both WK secure-coding macros to carry the 18.3.1 deployment-target clauses.

Source/WTF/wtf/PlatformHave.h in the 626 tree defines HAVE_WK_SECURE_CODING_NSURLREQUEST for every
PLATFORM(COCOA) at :1228-1230, with no deployment-target test. It also defines
HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE twice: once behind the version clause at :1240-1246
(macOS 15.4, iOS and macCatalyst 18.4, visionOS 2.4, watchOS 11.4, tvOS 18.4) and once more at
:1841-1843 behind `!defined(HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE) && PLATFORM(COCOA)`. The
tail block wins wherever the first would not fire: at a 16.1 deployment target the clause leaves
the macro undefined, which is exactly the state in which the tail's `!defined(...)` test passes,
so the effective answer is 1 on every Cocoa platform. Deleting the tail is what lets the clause
decide, which is why the second patch removes it rather than rewriting it.

The 18.3.1 tree carries the request clause at :1413-1419 keyed on macOS 15, iOS and macCatalyst 18,
visionOS 2, watchOS 11 and tvOS 18, with no !defined guard, and the patch copies that block
unchanged. 18.3.1 has no NSURLProtectionSpace macro at all, so the second patch cannot be a copy;
it removes the 626 tail and leaves the :1240-1246 clause to stand alone.

What the request macro decides: CoreIPCNSURLRequest.mm sits wholly inside
`#if PLATFORM(COCOA) && HAVE(WK_SECURE_CODING_NSURLREQUEST)`, and it encodes a request by
sending -_webKitPropertyListData at :189 and decodes with +_initWithWebKitPropertyListData: at :497.
Tower readings from 2026-12-13 on iPad14,4 (Darwin 22.1.0, iOS 16.1) via ctypes against
/usr/lib/libobjc.A.dylib report class_respondsToSelector: false for both, while the positive
controls -allHTTPHeaderFields and -[NSURL initWithString:] answer true in the same run. With the
macro at 0, WebCoreArgumentCodersCocoa.serialization.in:63 takes the
`[SecureCodingAllowed=[NSMutableURLRequest.class, NSURLRequest.class]]` dictionary arm, which 16.1
serves through webkit_secure_coding; that arm is the fallback the unpatched tree skips.

What the protection-space macro decides: CoreIPCNSURLProtectionSpace.mm sends
-[NSURLProtectionSpace _webKitPropertyListData] at :52 and +[NSURLProtectionSpace
_initWithWebKitPropertyListData:] at :129. No 16.1 reading was taken for that class, so the claim
that 16.1 cannot serve those sends is structural rather than measured: the private SPI is declared
only for the HAVE arm, the tail guarantees 16.1 takes it, and there is no evidence it works there.
With the macro at 0, CoreIPCNSURLProtectionSpace.serialization.in:23-36 declares the type as a
webkit_secure_coding dictionary carrying NSURLProtectionSpace.class and SupportWKKeyedCoder, and
generate-serializers.py:335-338 names the generated C++ struct `CoreIPCNSURLProtectionSpace` after
the type. That name is the same one the HAVE-arm wrapper class carries, which is why
WebCoreArgumentCodersCocoa.serialization.in:451 can name it under both arms.

This script evaluates every #define site of a macro against each platform and deployment target,
using the same `defined`-returning PLATFORM() the header expects, and ORs the sites the way the
preprocessor does: the macro is on if any block that reaches its #define fires. Evaluating the tail
in isolation reproduces its real effect, because the probe defines nothing before it. A ref that
folds the clause into the tail, or keeps only the bare-PLATFORM(COCOA) request block, fails the
16.1 case instead of shipping the private-SPI arm.

Usage:
  scripts/check-secure-coding-deployment-gates.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: every case answers as the deployment clause asks, or the tree never defines the macro
  # exit 1: a case answers wrong, a block cannot be read, or the header is missing

  # one macro only, for the post-apply check of the patch that just touched it
  scripts/check-secure-coding-deployment-gates.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h --macro NSURLPROTECTIONSPACE

  # the workflow's precheck: 0 needs the patches, 1 cannot tell, 3 needs nothing
  scripts/check-secure-coding-deployment-gates.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h --needs-gate

A macro the header never defines prints SKIP, and a run where any selected macro has no defining
block ends with `Result: PASS (skipped)` rather than the bare trailer, while still exiting 0 so the
workflow's `if ! python3 ...` test passes. That is the shape of both 18.3.1 answers and of every tag
before the wrapper classes existed, where the patches cannot apply and the workflow skips them.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NSURLREQUEST = "HAVE_WK_SECURE_CODING_NSURLREQUEST"
NSURLPROTECTIONSPACE = "HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE"
MACROS = (NSURLREQUEST, NSURLPROTECTIONSPACE)
# The --macro selector names the half a patch just fixed, so the post-apply check does not read the
# other half before its own patch has run.
SHORT_NAMES = {
    "NSURLREQUEST": NSURLREQUEST,
    "NSURLPROTECTIONSPACE": NSURLPROTECTIONSPACE,
}

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so a parse failure cannot be mistaken
# for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry supplies exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is invented that the real build would not
# supply. The request cases follow the 18.3.1 clause: off below 16.1's neighbours and on from the
# major the clause names. The protection-space cases follow 626 :1240-1246, whose boundaries sit at
# x.4 of each named major; 18.3 and 18.4 both appear so a clause narrowed to the wrong minor fails.
CASES: dict[str, tuple[tuple[str, dict[str, str], str], ...]] = {
    NSURLREQUEST: (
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
            "iOS 17.5",
            {
                "WTF_PLATFORM_IOS": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__IPHONE_OS_VERSION_MIN_REQUIRED": "170500",
            },
            "0",
        ),
        (
            "iOS 18.0",
            {
                "WTF_PLATFORM_IOS": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__IPHONE_OS_VERSION_MIN_REQUIRED": "180000",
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
            "macCatalyst 18.0",
            {
                "WTF_PLATFORM_MACCATALYST": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__IPHONE_OS_VERSION_MIN_REQUIRED": "180000",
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
            "macOS 15",
            {
                "WTF_PLATFORM_MAC": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000",
            },
            "1",
        ),
        (
            "visionOS 1.0",
            {
                "WTF_PLATFORM_VISION": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__VISION_OS_VERSION_MIN_REQUIRED": "10000",
            },
            "0",
        ),
        (
            "visionOS 2.0",
            {
                "WTF_PLATFORM_VISION": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__VISION_OS_VERSION_MIN_REQUIRED": "20000",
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
            "watchOS 11",
            {
                "WTF_PLATFORM_WATCHOS": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__WATCH_OS_VERSION_MIN_REQUIRED": "110000",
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
            "0",
        ),
        (
            "tvOS 18",
            {
                "WTF_PLATFORM_APPLETV": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__TV_OS_VERSION_MIN_REQUIRED": "180000",
            },
            "1",
        ),
    ),
    NSURLPROTECTIONSPACE: (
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
            "iOS 18.3",
            {
                "WTF_PLATFORM_IOS": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__IPHONE_OS_VERSION_MIN_REQUIRED": "180300",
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
            "macCatalyst 18.4",
            {
                "WTF_PLATFORM_MACCATALYST": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__IPHONE_OS_VERSION_MIN_REQUIRED": "180400",
            },
            "1",
        ),
        (
            "macOS 15.3",
            {
                "WTF_PLATFORM_MAC": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__MAC_OS_X_VERSION_MIN_REQUIRED": "150300",
            },
            "0",
        ),
        (
            "macOS 15.4",
            {
                "WTF_PLATFORM_MAC": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__MAC_OS_X_VERSION_MIN_REQUIRED": "150400",
            },
            "1",
        ),
        (
            "visionOS 2.3",
            {
                "WTF_PLATFORM_VISION": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__VISION_OS_VERSION_MIN_REQUIRED": "20300",
            },
            "0",
        ),
        (
            "visionOS 2.4",
            {
                "WTF_PLATFORM_VISION": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__VISION_OS_VERSION_MIN_REQUIRED": "20400",
            },
            "1",
        ),
        (
            "watchOS 11.3",
            {
                "WTF_PLATFORM_WATCHOS": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__WATCH_OS_VERSION_MIN_REQUIRED": "110300",
            },
            "0",
        ),
        (
            "watchOS 11.4",
            {
                "WTF_PLATFORM_WATCHOS": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__WATCH_OS_VERSION_MIN_REQUIRED": "110400",
            },
            "1",
        ),
        (
            "tvOS 18.3",
            {
                "WTF_PLATFORM_APPLETV": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__TV_OS_VERSION_MIN_REQUIRED": "180300",
            },
            "0",
        ),
        (
            "tvOS 18.4",
            {
                "WTF_PLATFORM_APPLETV": "1",
                "WTF_PLATFORM_IOS_FAMILY": "1",
                "WTF_PLATFORM_COCOA": "1",
                "__TV_OS_VERSION_MIN_REQUIRED": "180400",
            },
            "1",
        ),
    ),
}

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


def extract_blocks(header: Path, macro: str) -> list[str]:
    """Return every #if/#endif block that defines `macro`, in file order.

    Every site is returned because the 626 protection-space macro has two: the version clause and
    the tail redefinition. Reading only the first, or only the last, would miss the block that
    actually decides the answer at 16.1. An empty list is legitimate: 18.3.1 defines neither macro
    in this form for the protection space, and older tags define neither at all, which is why the
    patch cannot apply there and the workflow skips it.
    """
    lines = header.read_text(encoding="utf-8").splitlines()
    blocks: list[str] = []
    defines = [n for n, line in enumerate(lines) if line.strip().startswith(f"#define {macro} ")]
    for define in defines:
        start = define
        while start >= 0 and not lines[start].lstrip().startswith("#if"):
            start -= 1
        end = define
        while end < len(lines) and not lines[end].lstrip().startswith("#endif"):
            end += 1
        if start < 0 or end >= len(lines):
            raise SystemExit(f"Error: could not find the #if/#endif block around {macro} in {header}")
        blocks.append("\n".join(lines[start : end + 1]) + "\n")
    return blocks


def instrument(block: str, macro: str) -> str:
    """Return the block with a marker emitted right after its #define line.

    The marker only reaches the output when the block's own condition held, so it reports the
    block's answer without needing to know that condition. A trailing #ifndef writes 0 instead, so
    a block whose condition did not hold still produces exactly one marker line.
    """
    lines = block.splitlines()
    marked: list[str] = []
    inserted = False
    for line in lines:
        marked.append(line)
        if not inserted and line.strip().startswith(f"#define {macro} "):
            marked.append("H1_VALUE 1")
            inserted = True
    if not inserted:
        raise SystemExit(f"Error: block does not define {macro}")
    return "\n".join(marked) + f"\n#ifndef {macro}\nH1_VALUE 0\n#endif\n"


def evaluate_block(block: str, macro: str, defines: dict[str, str], work: Path, clang: str) -> str:
    """Preprocess one block under `defines` and return "1", "0", or "" if clang could not answer."""
    source = work / "probe.cpp"
    source.write_text(PROLOGUE + instrument(block, macro), encoding="utf-8")
    args = [clang, "-E", "-P", "-x", "c++", str(source)]
    args += [f"-D{name}={value}" for name, value in defines.items()]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return ""
    for line in result.stdout.splitlines():
        if line.startswith("H1_VALUE "):
            return line.split()[1]
    return ""


def evaluate_sites(
    blocks: list[str], macro: str, defines: dict[str, str], work: Path, clang: str
) -> str:
    """Answer the macro the way the preprocessor does: on if any defining block fires."""
    answer = "0"
    for block in blocks:
        value = evaluate_block(block, macro, defines, work, clang)
        if not value:
            return ""
        if value == "1":
            answer = "1"
    return answer


def fold_condition(block: str) -> str:
    """Fold the block's opening #if and its backslash continuations into one line."""
    parts: list[str] = []
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#define"):
            continue
        if stripped.endswith("\\"):
            parts.append(stripped[:-1])
            continue
        parts.append(stripped)
        break
    return " ".join(parts)


def bare_cocoa_redefinitions(blocks: list[str]) -> list[str]:
    """Return the defining blocks that key the macro on PLATFORM(COCOA) with no version term.

    That is the shape of the 626 tail at :1841: `!defined(HAVE_...) && PLATFORM(COCOA)`. The
    `!defined` test passes exactly where the version clause above it leaves the macro undefined,
    so the hardcoded Cocoa condition turns the macro back on at every deployment target the clause
    excludes. A block keyed on a platform and a version is the shape the clause wants, so it is
    not reported; the behavioural cases would catch such a block only if its version disagreed
    with the clause, which is a different fault.
    """
    reported: list[str] = []
    for block in blocks:
        condition = fold_condition(block)
        if "PLATFORM(COCOA)" in condition and "_VERSION_MIN_REQUIRED" not in condition:
            reported.append(condition)
    return reported


def needs_gate(header: Path, selected: tuple[str, ...], clang: str) -> int:
    """Answer whether an unpatched ref needs the patches, for the workflow's precheck.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Both patches share one flag because they come from one cause: a
    ref that answers 0 must take both, and a ref where one half is already gated but the other is
    not stops the apply loop instead of shipping a tree that matches neither baseline.
    """
    with tempfile.TemporaryDirectory(prefix="secure-coding-gate-") as tmp:
        work = Path(tmp)
        for macro in selected:
            blocks = extract_blocks(header, macro)
            if not blocks:
                print(f"not needed: {header} never defines {macro}")
                continue
            for label, defines, expected in CASES[macro]:
                value = evaluate_sites(blocks, macro, defines, work, clang)
                if not value:
                    print(f"cannot tell: {label} could not be evaluated for {macro}")
                    return CANNOT_TELL
                if value != expected:
                    print(f"needed: {label} evaluates {macro} to {value}, expected {expected}")
                    return NEEDED
    print("not needed: every deployment-target case already answers the way the clause asks")
    return NOT_NEEDED


def check(header: Path, selected: tuple[str, ...], clang: str) -> int:
    failures: list[str] = []
    # True once any selected macro had no defining block. A run that skipped a half has not decided
    # that half, so its trailer must not read as a plain pass to an operator or to the workflow.
    skipped = False
    print(f"== {header}")
    for macro in selected:
        blocks = extract_blocks(header, macro)
        if not blocks:
            print(f"SKIP: {header} never defines {macro}, so there is no arm to select")
            skipped = True
            continue
        print(f"\n-- {macro} blocks ({len(blocks)})")
        for n, block in enumerate(blocks, start=1):
            print(f"block {n}:")
            print(block.rstrip())
            print()
        bare = bare_cocoa_redefinitions(blocks)
        for condition in bare:
            failures.append(f"{macro}: a defining block keys it on PLATFORM(COCOA) alone: {condition}")
            print(f"FAIL {macro}: a defining block keys it on PLATFORM(COCOA) alone: {condition}")
        with tempfile.TemporaryDirectory(prefix="secure-coding-gate-") as tmp:
            work = Path(tmp)
            for label, defines, expected in CASES[macro]:
                value = evaluate_sites(blocks, macro, defines, work, clang)
                if not value:
                    failures.append(f"{label}: could not evaluate {macro}")
                    print(f"FAIL {label}: clang could not evaluate {macro}")
                    continue
                if value != expected:
                    failures.append(f"{label}: {macro} is {value}, expected {expected}")
                    print(f"FAIL {label}: {macro} is {value}, expected {expected}")
                else:
                    print(f"ok   {label}: {macro} is {value}")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    if skipped:
        print("\nResult: PASS (skipped)")
        return 0
    print("\nResult: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require HAVE_WK_SECURE_CODING_NSURLREQUEST and HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE "
            "to follow their deployment-target clauses."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--macro",
        choices=tuple(SHORT_NAMES),
        action="append",
        help="check this macro only; repeat to select several (default: both)",
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patches, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        raise SystemExit(f"Error: {args.platform_have} not found")

    selected = tuple(SHORT_NAMES[name] for name in args.macro) if args.macro else MACROS
    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, selected, clang)
    return check(args.platform_have, selected, clang)


if __name__ == "__main__":
    sys.exit(main())
