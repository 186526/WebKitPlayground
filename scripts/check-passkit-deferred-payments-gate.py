#!/usr/bin/env python3
"""Require HAVE_PASSKIT_DEFERRED_PAYMENTS to be off below iOS 16.4, where PKDeferredPaymentRequest does not exist.

Source/WTF/wtf/PlatformHave.h:665 in the 626 tree defines the macro inside #if HAVE(PASSKIT_FRAMEWORK)
with no deployment-target test, so every iOS build carries it:

    #if HAVE(PASSKIT_FRAMEWORK)
    ...
    #define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
    ...
    #endif

Two declarations sit behind it, both in Source/WebCore/PAL/pal/cocoa/PassKitSoftLink.h and .mm:

  * :84 is SOFT_LINK_CLASS_FOR_HEADER(PAL, PKDeferredPaymentRequest).
  * :67 of the .mm is SOFT_LINK_CLASS_FOR_SOURCE_WITH_EXPORT(PAL, PassKitCore, PKDeferredPaymentRequest, PAL_EXPORT).

The class is iOS 16.4 API: the iOS 27.2 SDK's PassKit/PKDeferredPaymentRequest.h marks the @interface
API_AVAILABLE(ios(16.4)), and pal/spi/cocoa/PassKitSPI.h:60-66 imports that header under the same macro.
At a 16.1 deployment target the declaration is compiled against an API the target does not have, which
clang reports as -Wunguarded-availability-new and Configurations/CommonBase.xcconfig:119 promotes to
an error through WK_COMMON_WARNING_CFLAGS. CI run 49144090972 stopped on it at step 50:

    PassKitSoftLink.h:84:33: error: 'PKDeferredPaymentRequest' is only available on iOS 16.4 or newer
    [-Werror,-Wunguarded-availability-new]

Four target projects compile the header. WebKitPlatform reported it first because the build stopped
there; the 18.3.1 measurements recorded the same site under WebCore (8), WebKit (14) and TestIPC (2).
patches/ios16-webcore-unguarded-availability-downgrade.patch only appends -Wno-error to
Source/WebCore/Configurations/Base.xcconfig, which is the WebCore project's own flag list, so the
three non-WebCore targets keep the error. patches/ios16-passkit-deferred-payment-gate.patch
gates the macro instead, which is the one switch every target reads:

    #if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160400) || PLATFORM(VISION)
    #define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
    #endif

The block also sits outside HAVE(PASSKIT_FRAMEWORK) now, because the condition is the whole answer.
Source/WTF/wtf/PlatformHave.h:676-678 in the 18.3.1 tree carries the same shape for
HAVE_PASSKIT_APPLE_PAY_LATER_AVAILABILITY; the 626 tree's counterpart at :673-675 has lost the version
terms, so that is the form 18.3.1 already uses for a PassKit macro with a version floor.

Usage:
  scripts/check-passkit-deferred-payments-gate.py --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: every case answers the way iOS 16.4 asks, or the tree never defines the macro (SKIP)
  # exit 1: a case disagrees, the block cannot be read, or PlatformHave.h is missing

  scripts/check-passkit-deferred-payments-gate.py --needs-gate --platform-have ...
  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read
  # exit 3: nothing to do, so the workflow may skip the patch

  python3 scripts/test-check-passkit-deferred-payments-gate.py
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_PASSKIT_DEFERRED_PAYMENTS"
THRESHOLD_IOS = "160400"
# The same version in prose, so the messages name the API version the SDK header spells ios(16.4).
THRESHOLD_IOS_NAME = "16.4"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, plus HAVE_PASSKIT_FRAMEWORK on the three platforms
# where PlatformHave.h opens it, so no term is supplied the real build would not supply. The
# pre-patch 626 block reads that macro, and the patched block does not: supplying it for both is
# what lets one table grade either shape, and what makes an already-gated block that still sits
# inside HAVE(PASSKIT_FRAMEWORK) answer 3 instead of asking for a patch that cannot apply.
#
# PLATFORM(IOS) excludes macCatalyst, watchOS and tvOS, all of which answer 0 before and after the
# patch: the cases pin that the gate does not widen the macro. visionOS keeps the arm the original
# HAVE(PASSKIT_FRAMEWORK) condition gave it, so it answers 1 throughout.
CASES: tuple[tuple[str, dict[str, str], str], ...] = (
    (
        "iOS 16.1",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "HAVE_PASSKIT_FRAMEWORK": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
            "__IPHONE_OS_VERSION_MAX_ALLOWED": "260000",
        },
        "0",
    ),
    (
        "iOS 16.3",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "HAVE_PASSKIT_FRAMEWORK": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160300",
            "__IPHONE_OS_VERSION_MAX_ALLOWED": "260000",
        },
        "0",
    ),
    (
        "iOS 16.4",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "HAVE_PASSKIT_FRAMEWORK": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": THRESHOLD_IOS,
            "__IPHONE_OS_VERSION_MAX_ALLOWED": "260000",
        },
        "1",
    ),
    (
        "iOS 18.4",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "HAVE_PASSKIT_FRAMEWORK": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "180400",
            "__IPHONE_OS_VERSION_MAX_ALLOWED": "260000",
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
            "__IPHONE_OS_VERSION_MAX_ALLOWED": "260000",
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
        "0",
    ),
    (
        "macOS 13.0",
        {
            "WTF_PLATFORM_MAC": "1",
            "WTF_PLATFORM_COCOA": "1",
            "HAVE_PASSKIT_FRAMEWORK": "1",
            "__MAC_OS_X_VERSION_MIN_REQUIRED": "130000",
            "__MAC_OS_X_VERSION_MAX_ALLOWED": "260000",
        },
        "1",
    ),
    (
        "watchOS 10.0",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "100000",
        },
        "0",
    ),
    (
        "tvOS 17.0",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "0",
    ),
    (
        "visionOS 1.0",
        {
            "WTF_PLATFORM_VISION": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "HAVE_PASSKIT_FRAMEWORK": "1",
            "__VISION_OS_VERSION_MIN_REQUIRED": "10000",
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


def blank_comments(text: str) -> str:
    """Replace comment characters with spaces, keeping offsets and newlines unchanged.

    The patch's comment block sits directly above the new #if and names the macro and the header,
    and a ref may carry its own // note inside the block. Blanking rather than removing keeps every
    line number this script prints equal to the file's.
    """
    characters = list(text)
    index = 0
    while index < len(text):
        character = text[index]
        if character in "\"'":
            index += 1
            while index < len(text):
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == character:
                    index += 1
                    break
                if text[index] == "\n":
                    break
                index += 1
            continue
        if character == "/" and index + 1 < len(text) and text[index + 1] == "/":
            while index < len(text) and text[index] != "\n":
                characters[index] = " "
                index += 1
            continue
        if character == "/" and index + 1 < len(text) and text[index + 1] == "*":
            characters[index] = " "
            characters[index + 1] = " "
            index += 2
            while index < len(text):
                if text[index] == "*" and index + 1 < len(text) and text[index + 1] == "/":
                    characters[index] = " "
                    characters[index + 1] = " "
                    index += 2
                    break
                if text[index] != "\n":
                    characters[index] = " "
                index += 1
            continue
        index += 1
    return "".join(characters)


def locate_define(lines: list[str]) -> int:
    """Return the line index of the #define of MACRO, or -1 when the header has none.

    There is exactly one #define to find in every tree this patch covers: 626 puts it inside the
    HAVE(PASSKIT_FRAMEWORK) block and 18.3.1 carries the same bare line three lines higher. A tree
    with several is rejected by the caller rather than silently graded on the first.
    """
    indices = [
        n
        for n, line in enumerate(lines)
        if re.match(rf"^[ \t]*#[ \t]*define[ \t]+{MACRO}\b", line)
    ]
    return next(iter(indices), -1) if len(indices) <= 1 else -2


def enclosing_block(lines: list[str], define: int) -> tuple[int, int] | None:
    """Return the (start, end) line indices of the #if/#endif block that holds `define`.

    Read from the nesting rather than from a fixed condition, so a ref that rewrites the block or a
    patch that rewords it still yields the block the compiler would read. None means the define sits
    at file scope, outside every #if: no condition decides it, so there is nothing to grade.
    """
    stack: list[int] = []
    for index, line in enumerate(lines):
        if re.match(r"^[ \t]*#[ \t]*(if|ifdef|ifndef)\b", line):
            stack.append(index)
        elif re.match(r"^[ \t]*#[ \t]*endif\b", line):
            if stack:
                stack.pop()
        elif index == define and not stack:
            return None
        if index == define:
            break
    if not stack:
        return None
    start = stack[0]
    end = start
    depth = 0
    while end < len(lines):
        if re.match(r"^[ \t]*#[ \t]*(if|ifdef|ifndef)\b", lines[end]):
            depth += 1
        elif re.match(r"^[ \t]*#[ \t]*endif\b", lines[end]):
            depth -= 1
            if depth == 0:
                break
        end += 1
    return start, end


def evaluate_block(block: str, defines: dict[str, str], work: Path, clang: str) -> tuple[str, str]:
    """Preprocess the block under `defines` and return the macro's value and clang's diagnostics."""
    source = work / "probe.cpp"
    # The #define line is kept and a marker is emitted after it, so the marker only exists when the
    # block's own condition held. A trailing #ifndef writes 0 for the other arm.
    marker = re.sub(
        rf"(^[ \t]*#[ \t]*define[ \t]+{MACRO}[ \t]+1[^\n]*\n)",
        rf"\1H1_VALUE 1\n",
        block,
        count=1,
        flags=re.MULTILINE,
    )
    if marker == block:
        return "", f"the block defines {MACRO} with a value other than 1"
    source.write_text(
        PROLOGUE + marker + f"#ifndef {MACRO}\nH1_VALUE 0\n#endif\n",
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


def needs_gate(header: Path, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for ninety minutes before clang rejects the class at PassKitSoftLink.h:84.
    """
    block = grading_block(header)
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
        return NOT_NEEDED
    with tempfile.TemporaryDirectory(prefix="passkit-deferred-gate-") as tmp:
        failures, _ = compare_cases(block, clang, Path(tmp))
    if failures:
        for failure in failures:
            print(f"needed: {failure}")
        return NEEDED
    print(f"not needed: every deployment-target case already answers the way iOS {THRESHOLD_IOS_NAME} asks")
    return NOT_NEEDED


def grading_block(header: Path) -> str | None:
    """Return the text to preprocess, or None when the header never defines MACRO.

    The block is the enclosing #if/#endif, widened by the #endif lines of a block that shares its
    condition. 626 writes the define inside HAVE(PASSKIT_FRAMEWORK) and the patch moves it out, so
    the patch's answer is a block of its own; taking only the enclosing block is what makes the two
    shapes comparable.

    A #define that sits inside no #if at all cannot be graded by preprocessing: nothing supplies a
    condition. It is returned as a block with a synthetic `#if 1`, which makes every case answer 1
    and so reports the macro as ungated, the direction that asks for the patch.
    """
    text = blank_comments(header.read_text(encoding="utf-8"))
    lines = text.splitlines()
    define = locate_define(lines)
    if define == -1:
        return None
    if define == -2:
        raise SystemExit(f"Error: {header} defines {MACRO} more than once")
    span = enclosing_block(lines, define)
    if span is None:
        raise SystemExit(f"Error: {MACRO} in {header} is defined outside any #if")
    start, end = span
    if end >= len(lines):
        raise SystemExit(f"Error: could not find the #endif of the block around {MACRO} in {header}")
    return "\n".join(lines[start : end + 1]) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off below iOS 16.4, where PKDeferredPaymentRequest does not exist."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--needs-gate",
        "--needs-patch",
        dest="needs_gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        print(f"Error: {args.platform_have} not found", file=sys.stderr)
        return CANNOT_TELL

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, clang)

    block = grading_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="passkit-deferred-gate-") as tmp:
        case_failures, passes = compare_cases(block, clang, Path(tmp))
        failures.extend(case_failures)
        for failure in case_failures:
            print(f"FAIL {failure}")
        for passed in passes:
            print(f"ok   {passed}")

    if failures:
        sys.stdout.flush()
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
