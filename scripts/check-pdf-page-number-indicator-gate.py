#!/usr/bin/env python3
"""Require the PDF page number indicator's fade-out to reach iOS 26's flush option only at 26.0.

Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm:167 in the 626 tree is the only line in the
tree that names UIViewAnimationOptionFlushUpdates:

    [UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 \\
        options:UIViewAnimationOptionFlushUpdates animations:animations completion:completion];

Run 50484199137 stopped `Build` on it, once the two earlier failures were gone and this translation
unit was reached for the first time:

    WKPDFPageNumberIndicator.mm:167:84: error: 'UIViewAnimationOptionFlushUpdates' is only available
    on iOS 26.0 or newer [-Werror,-Wunguarded-availability-new]

The constant is a plain enum value, not a message send, so no runtime capability test can reach it:
the error is clang reading the SDK's availability annotation, and only a preprocessor test clears it.
WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb records it twice, at :5715 and :26339, both as
{"access": "public", "introduced": "26", "name": "UIViewAnimationOptionFlushUpdates"}. The 18.3.1
tree has no Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm at all -- that directory holds
only WKPDFHUDView.h and WKPDFHUDView.mm there -- so there is no upstream shape to copy.

The file necessarily compiles at a 16.1 target. Its whole body sits inside
#if ENABLE(PDF_PAGE_NUMBER_INDICATOR), which PlatformEnableCocoa.h:744-745 defines as
ENABLE(UNIFIED_PDF) && PLATFORM(IOS_FAMILY), and :740-742 defines ENABLE_UNIFIED_PDF for
PLATFORM(COCOA) with no version term on either.

The patch guards the one call rather than adding a HAVE_* macro. The tree's eight iOS 26 gates that
live in PlatformHave.h each exist because a declaration or an SPI header has to disappear with the
macro; here nothing else in the tree names the constant, so a macro would have exactly one reader and
its own block in a header that is edited by every other gate. The file already carries a local
#if HAVE(UI_GLASS_EFFECT) for the iOS 26 button configuration at :79, so a local version test is the
shape this file already uses.

The 16.1 arm is the same five-argument call with options:0. The option set only decides when UIKit
hands the animation to CoreAnimation -- it does not change the duration, the delay, the animations
block or the completion block -- so the fade still runs and the completion block still sets the alpha
to 0, which is the cleanup the FIXME above it exists for.

This script preprocesses the file once per platform and deployment target and requires, in each of
them, that exactly one of the two calls survives: the 626 expression at every configuration that can
name the constant, and the options:0 arm below 26.0. It also requires the animations and completion
blocks to survive everywhere, since a gate that removed either would compile and then leave the
indicator at alpha 0.0101 forever.

Usage:
  scripts/check-pdf-page-number-indicator-gate.py \\
      --source WebKit/Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm \\
      --enable WebKit/Source/WTF/wtf/PlatformEnableCocoa.h

  # exit 0: every configuration keeps exactly one call, the 16.1 arm is the options:0 one, the
  #         26.0 arm is the 626 expression, and both fenced blocks survive -- or the tree never
  #         defines ENABLE_PDF_PAGE_NUMBER_INDICATOR and the file is therefore not compiled (SKIP,
  #         the 18.3.1 tree)
  # exit 1: a configuration disagrees, a block is gone, a file cannot be read, or a required input
  #         does not exist

  scripts/check-pdf-page-number-indicator-gate.py --needs-gate ...

  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read; the workflow stops the run on this code rather than reading
  #         it as a skip
  # exit 3: nothing to do, so the workflow may skip the patch

Exit 1 rather than 3 for a tree that defines ENABLE_PDF_PAGE_NUMBER_INDICATOR and has no such file:
that shape would compile some other caller of the same constant, and reading it as a skip is what
this code is kept distinct for.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

ENABLE_MACRO = "ENABLE_PDF_PAGE_NUMBER_INDICATOR"

# The constant, the one line the 626 tree writes, and the one fragment the 16.1 arm has to carry in
# its place. The 26.0 arm is compared against the 626 line as a whole rather than by fragment,
# because "keeps the exact 626 expression" is the property that makes the iOS 26 behaviour identical
# to the upstream tree's.
FLUSH_OPTION = "UIViewAnimationOptionFlushUpdates"
FADE_OUT = "indicatorFadeOutDuration.seconds()"
EXACT_626_LINE = (
    "[UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 "
    "options:UIViewAnimationOptionFlushUpdates animations:animations completion:completion];"
)
# Everything the 16.1 arm has to keep from the 626 call. The duration, the delay, both blocks and the
# selector itself decide the animation; only the option set changes.
WITHDRAWN_FRAGMENTS = (
    "animateWithDuration:",
    "indicatorFadeOutDuration.seconds()",
    "delay:0",
    "animations:animations",
    "completion:completion",
    "options:0",
)
OPTIONLESS = "options:0"
# The two fenced blocks. The animations block sets the near-transparent alpha the FIXME describes and
# the completion block is what settles on 0, so a gate that dropped either would leave the indicator
# on screen at 0.0101 for the rest of the session.
ANIMATIONS_LINE = "[view setAlpha:effectivelyTransparentAlpha];"
COMPLETION_LINE = "[view setAlpha:0];"

DIRECTIVE = re.compile(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b")
MARKER = "H1_REACHES_"

# Platform.h spells PLATFORM(x), HAVE(x) and ENABLE(x) as a test of a defined macro, so the prologue
# has to define all three for the file's own conditions to preprocess. The file's outer
# ENABLE(PDF_PAGE_NUMBER_INDICATOR) is supplied by every configuration below, because a tree that
# reaches this script with the macro defined is what makes the file compile at all.
PROLOGUE = """\
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define ENABLE(x) (defined ENABLE_##x && ENABLE_##x)
#define ENABLE_PDF_PAGE_NUMBER_INDICATOR 1
"""

IOS = {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"}
MACCATALYST = {
    "WTF_PLATFORM_MACCATALYST": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "WTF_PLATFORM_COCOA": "1",
}
WATCHOS = {"WTF_PLATFORM_WATCHOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"}
TVOS = {"WTF_PLATFORM_APPLETV": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"}
VISION = {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"}


def ios(minimum: str) -> dict[str, str]:
    return dict(IOS, __IPHONE_OS_VERSION_MIN_REQUIRED=minimum, __IPHONE_OS_VERSION_MAX_ALLOWED="270200")


def catalyst(minimum: str) -> dict[str, str]:
    return dict(
        MACCATALYST,
        __IPHONE_OS_VERSION_MIN_REQUIRED=minimum,
        __IPHONE_OS_VERSION_MAX_ALLOWED="270200",
    )


# (label, defines, which arm the configuration is expected to keep).
#
# "flush" is the 626 expression; "zero" is the options:0 arm. iOS 16.1 is the deployment target this
# build ships. iOS 25.0 is the release immediately before the SDK database records the constant, so an
# off-by-one on the threshold shows up as a failing 25.0 case rather than as a build error. 18.0 is in
# the table because the sibling gates on this tree are 18.0 gates and a reader may expect the same
# release here; the SDK database says this constant is not on it.
#
# visionOS, tvOS and watchOS expect "flush" at every version for the same reason: the patch names only
# the iOS and macCatalyst arms, so those platforms keep the answer 626 gave them. watchOS and tvOS
# carry __IPHONE_OS_VERSION_MIN_REQUIRED as 90000 through AvailabilityInternal.h, which is exactly why
# a bare version test would compile the constant out there; the matrix is what refuses that.
CASES: tuple[tuple[str, dict[str, str], str], ...] = (
    ("iOS 16.1", ios("160100"), "zero"),
    ("iOS 18.0", ios("180000"), "zero"),
    ("iOS 25.0", ios("250000"), "zero"),
    ("iOS 26.0", ios("260000"), "flush"),
    ("macCatalyst 16.1", catalyst("160100"), "zero"),
    ("macCatalyst 25.0", catalyst("250000"), "zero"),
    ("macCatalyst 26.0", catalyst("260000"), "flush"),
    ("tvOS 16.1", dict(TVOS, __TV_OS_VERSION_MIN_REQUIRED="160100"), "flush"),
    ("watchOS 9.0", dict(WATCHOS, __WATCH_OS_VERSION_MIN_REQUIRED="90000"), "flush"),
    ("visionOS 2.4", dict(VISION, __VISION_OS_VERSION_MIN_REQUIRED="24000"), "flush"),
)

# The configurations that must keep the options:0 arm. --needs-gate reads only these, because a ref
# whose other platforms lost the constant has a different defect from the one this patch fixes.
BELOW_26 = ("iOS 16.1", "iOS 18.0", "iOS 25.0", "macCatalyst 16.1", "macCatalyst 25.0")


def find_clang() -> str:
    """Resolve clang, preferring Xcode's copy on macOS."""
    if shutil.which("xcrun"):
        found = subprocess.run(
            ["xcrun", "--find", "clang"], capture_output=True, text=True, check=False
        )
        if found.returncode == 0 and found.stdout.strip():
            return found.stdout.strip()
    resolved = shutil.which("clang")
    if not resolved:
        raise SystemExit("Error: clang not found in PATH and xcrun could not locate it")
    return resolved


def strip_comments(lines: list[str]) -> list[str]:
    """Blank out // and /* */ comments while keeping one output line per input line.

    The patch explains the constant in a comment above the guard, so the name appears there as well as
    in code. Reading the comment would count it as a use, and line numbers have to stay equal to the
    file's for a report to name anything a reader can open.
    """
    output: list[str] = []
    in_block = False
    for line in lines:
        kept: list[str] = []
        index = 0
        while index < len(line):
            if in_block:
                end = line.find("*/", index)
                if end < 0:
                    index = len(line)
                    break
                in_block = False
                index = end + 2
                continue
            if line.startswith("/*", index):
                in_block = True
                index += 2
                continue
            if line.startswith("//", index):
                break
            kept.append(line[index])
            index += 1
        output.append("".join(kept))
    return output


def read_lines(path: Path) -> list[str]:
    """Return the file's comment-free lines, exiting 1 with its name when it cannot be read."""
    try:
        return strip_comments(path.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError as error:
        print(f"FAIL: cannot read {path}: {error.strerror or error}", file=sys.stderr)
        raise SystemExit(CANNOT_TELL) from error


def defines_enable(path: Path) -> bool | None:
    """Return whether `path` defines ENABLE_PDF_PAGE_NUMBER_INDICATOR, or None when unreadable.

    None is separate from False: a file that cannot be read is a finding, while a file that does not
    define the macro is the 18.3.1 shape, where the indicator file is not compiled at all.
    """
    try:
        lines = strip_comments(path.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return None
    pattern = re.compile(rf"^\s*#\s*define\s+{ENABLE_MACRO}\b")
    return any(pattern.match(line) for line in lines)


def preprocess(clang: str, text: str, defines: dict[str, str], work: Path) -> str:
    """Preprocess `text` under `defines` and return the output."""
    path = work / "probe.mm"
    try:
        path.write_text(PROLOGUE + text, encoding="utf-8")
    except OSError as error:
        raise SystemExit(f"Error: cannot write {path}: {error.strerror or error}") from error
    arguments = [clang, "-E", "-P", "-x", "objective-c++", str(path)]
    arguments += [f"-D{name}={value}" for name, value in defines.items()]
    result = subprocess.run(arguments, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"Error: clang could not preprocess a probe ({result.stderr.strip()})")
    return result.stdout


def reaches(clang: str, lines: list[str], defines: dict[str, str], work: Path) -> set[int]:
    """Return the 1-based line numbers clang's preprocessor keeps under `defines`.

    Every code line becomes a numbered marker and every directive passes through verbatim, so the
    probe keeps the file's real nesting and only the conditions are decided by `defines`. A directive
    wrapped onto the next line with a backslash passes that line through too, or clang would read half
    a condition. Preprocessing does not parse Objective-C, so a marker that would be a syntax error is
    fine.
    """
    probe: list[str] = []
    continuing = False
    for number, text in enumerate(lines, 1):
        if continuing or DIRECTIVE.match(text):
            probe.append(text)
            continuing = text.rstrip().endswith("\\")
            continue
        probe.append(f"{MARKER}{number}")
    kept: set[int] = set()
    for token in preprocess(clang, "\n".join(probe) + "\n", defines, work).split():
        if token.startswith(MARKER):
            kept.add(int(token[len(MARKER):]))
    return kept


def sites(lines: list[str], needle: str) -> list[int]:
    """Return the line numbers whose code contains `needle`."""
    return [number for number, text in enumerate(lines, 1) if needle in text]


def describe(lines: list[str], number: int) -> str:
    """Name the line, so a failure points at a place a reader can open.

    The statement's trailing `;` is dropped so a finding can end the quotation with its own
    punctuation.
    """
    return f"line {number}: {lines[number - 1].strip().rstrip(';')}"


def check(source: Path, clang: str, work: Path) -> tuple[list[str], list[str]]:
    """Return (failures, notes) for one WKPDFPageNumberIndicator.mm."""
    lines = read_lines(source)
    kept_by_case = {label: reaches(clang, lines, defines, work) for label, defines, _ in CASES}

    failures: list[str] = []
    notes: list[str] = []

    call_sites = sites(lines, FADE_OUT)
    if not call_sites:
        return (
            [
                f"{source} holds no fade-out call on indicatorFadeOutDuration, so neither arm of the "
                f"gate the patch installs exists"
            ],
            notes,
        )

    for label, _, expected in CASES:
        kept = [number for number in call_sites if number in kept_by_case[label]]
        if len(kept) != 1:
            failures.append(
                f"{label}: {len(kept)} fade-out calls survive preprocessing "
                f"({', '.join(describe(lines, number) for number in kept) or 'none'}); the gate has "
                f"to select exactly one arm, because two would run the fade twice and none would "
                f"leave the indicator on screen"
            )
            continue
        number = kept[0]
        text = lines[number - 1].strip()
        if expected == "flush":
            if FLUSH_OPTION not in text:
                failures.append(
                    f"{label}: the surviving fade-out call lost {FLUSH_OPTION}: "
                    f"{describe(lines, number)}; this configuration can name the constant, so it "
                    f"has to keep the 626 expression byte for byte"
                )
            elif text != EXACT_626_LINE:
                failures.append(
                    f"{label}: the surviving fade-out call is not the 626 expression: "
                    f"{describe(lines, number)}; expected {EXACT_626_LINE}"
                )
            else:
                notes.append(f"{label}: keeps the 626 expression")
        else:
            if FLUSH_OPTION in text:
                failures.append(
                    f"{label}: the surviving fade-out call still names {FLUSH_OPTION}: "
                    f"{describe(lines, number)}; clang reports "
                    f"-Wunguarded-availability-new here and Configurations/CommonBase.xcconfig:119 "
                    f"makes the group an error"
                )
                continue
            missing = [fragment for fragment in WITHDRAWN_FRAGMENTS if fragment not in text]
            if missing:
                failures.append(
                    f"{label}: the options:0 arm dropped {', '.join(missing)}: "
                    f"{describe(lines, number)}; it has to stay the same five-argument call with "
                    f"only the option set emptied"
                )
            else:
                notes.append(f"{label}: keeps the options:0 arm")

    for line, meaning in (
        (ANIMATIONS_LINE, "the animations block"),
        (COMPLETION_LINE, "the completion block that settles the alpha on 0"),
    ):
        where = sites(lines, line)
        if not where:
            failures.append(f"{source} holds no {meaning} ({line})")
            continue
        for label, _, _ in CASES:
            if not any(number in kept_by_case[label] for number in where):
                failures.append(
                    f"{label}: {meaning} is compiled out; without it the fade would stop at the "
                    f"near-transparent alpha {describe(lines, where[0])} sets"
                )
                break

    return failures, notes


def needs_gate(args: argparse.Namespace, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name. Three codes, kept distinct on purpose:
    sharing one between "no gate needed" and "could not tell" would let the precheck loop read a
    parse failure as a legitimate skip and build for hours before the compile stops.
    """
    defined = defines_enable(args.enable)
    if defined is None:
        print(f"cannot tell: {args.enable} cannot be read", file=sys.stderr)
        return CANNOT_TELL
    if not defined:
        print(f"not needed: {args.enable} never defines {ENABLE_MACRO}, so the file is not compiled")
        return NOT_NEEDED
    if not args.source.is_file():
        print(
            f"cannot tell: {ENABLE_MACRO} is defined but {args.source} does not exist, so whether "
            f"its fade-out call is gated cannot be read",
            file=sys.stderr,
        )
        return CANNOT_TELL
    with tempfile.TemporaryDirectory(prefix="pdf-page-number-indicator-gate-") as temporary:
        failures, _ = check(args.source, clang, Path(temporary))
    if not failures:
        print("not needed: every configuration already keeps its own arm of the fade-out call")
        return NOT_NEEDED
    for failure in failures:
        print(f"needed: {failure}")
    return NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require the PDF page number indicator's fade-out to name "
            "UIViewAnimationOptionFlushUpdates only at an iOS 26.0 deployment target."
        )
    )
    parser.add_argument(
        "--source",
        type=Path,
        required=True,
        help="WebKit/Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm",
    )
    parser.add_argument(
        "--enable",
        type=Path,
        required=True,
        help=(
            "WebKit/Source/WTF/wtf/PlatformEnableCocoa.h, which decides whether the file is "
            "compiled at all"
        ),
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.enable.is_file():
        print(
            f"FAIL: {args.enable} does not exist, so whether the file is compiled cannot be checked",
            file=sys.stderr,
        )
        return CANNOT_TELL

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args, clang)

    defined = defines_enable(args.enable)
    if defined is None:
        print(f"FAIL: {args.enable} cannot be read", file=sys.stderr)
        return CANNOT_TELL
    if not defined:
        # The 18.3.1 tree: PlatformEnableCocoa.h has neither ENABLE_UNIFIED_PDF's indicator macro nor
        # the file, so there is no call to gate and no patch to apply.
        print(f"SKIP: {args.enable} never defines {ENABLE_MACRO}, so the file is not compiled")
        print("\nResult: PASS (skipped)")
        return 0
    if not args.source.is_file():
        print(
            f"FAIL: {args.source} does not exist, but {args.enable} defines {ENABLE_MACRO}, so a unit "
            f"of that target compiles some caller of the constant and this gate cannot see it",
            file=sys.stderr,
        )
        return CANNOT_TELL

    print(f"== {args.source}")
    with tempfile.TemporaryDirectory(prefix="pdf-page-number-indicator-gate-") as temporary:
        failures, notes = check(args.source, clang, Path(temporary))
    for note in notes:
        print(f"   {note}")
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print(
        "ok   the fade-out call names UIViewAnimationOptionFlushUpdates at every configuration that "
        "can name it, takes options:0 below iOS 26.0, and keeps both fenced blocks everywhere"
    )
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
