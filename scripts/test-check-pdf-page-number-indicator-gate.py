#!/usr/bin/env python3
"""Regression tests for scripts/check-pdf-page-number-indicator-gate.py.

Each case writes its own PlatformEnableCocoa.h and WKPDFPageNumberIndicator.mm, so nothing here reads
a WebKit checkout. The first case is the patched shape and has to pass; every other case is one
failure mode the checker exists for, and each asserts on the fragment that names it rather than on the
exit code alone, so a checker that failed for the wrong reason does not read as a pass.

The failure modes, in the order the mission names them:

  unguarded       the guard removed entirely, so the bare 626 expression is the only call and every
                  configuration keeps it. This is the shape run 50484199137 stopped on.
  lost-option     the 26.0 arm without UIViewAnimationOptionFlushUpdates. The build would pass and
                  iOS 26 would silently lose the flush.
  arm-missing     the options:0 arm deleted, so the 16.1 configurations have no call at all. The
                  indicator would compile, never fade, and never settle on alpha 0.
  both-arms       the guard left with the 626 expression outside it, so the 16.1 arm and the 26.0 arm
                  both survive. Two fades run at once.
  no-completion   the completion block deleted. The fade stops at 0.0101 and the indicator stays on
                  screen.
  no-animations   the animations block deleted. The completion block still settles the alpha on 0, but
                  nothing animates it there.
  missing-source  a tree that defines the enable macro and has no such file. Exit 1, never 3: reading
                  it as a skip is the mistake the separate code exists for.
  missing-enable  a tree with a source and no PlatformEnableCocoa.h. Exit 1 in both modes.
  absent-183      the 18.3.1 shape: no enable macro and no file. The plain run prints SKIP and exits
                  0, and --needs-gate answers 3.

Usage: python3 scripts/test-check-pdf-page-number-indicator-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-pdf-page-number-indicator-gate.py"
ENABLE = "Source/WTF/wtf/PlatformEnableCocoa.h"
SOURCE = "Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm"

ENABLE_626 = """\
#pragma once

#if !defined(ENABLE_UNIFIED_PDF) && PLATFORM(COCOA) && !PLATFORM(APPLETV) && !PLATFORM(WATCHOS)
#define ENABLE_UNIFIED_PDF 1
#endif

#if !defined(ENABLE_PDF_PAGE_NUMBER_INDICATOR) && ENABLE(UNIFIED_PDF) && PLATFORM(IOS_FAMILY)
#define ENABLE_PDF_PAGE_NUMBER_INDICATOR 1
#endif
"""

# The 18.3.1 shape: the macro does not exist, so the file is not compiled and there is nothing to gate.
ENABLE_183 = """\
#pragma once

#if !defined(ENABLE_UNIFIED_PDF) && PLATFORM(COCOA) && !PLATFORM(APPLETV) && !PLATFORM(WATCHOS)
#define ENABLE_UNIFIED_PDF 1
#endif
"""

# The patched file. The 626 line is kept byte for byte in the #else arm, which is the property the
# 26.0 and the non-iOS configurations are asserted against.
PATCHED = """\
#import "config.h"

#if ENABLE(PDF_PAGE_NUMBER_INDICATOR)

- (void)hide:(NSTimer *)timer
{
    // UIViewAnimationOptionFlushUpdates is iOS 26.
    static constexpr auto effectivelyTransparentAlpha = 0.0101;
    auto animations = [view = retainPtr(self)] {
        [view setAlpha:effectivelyTransparentAlpha];
    };
    auto completion = [view = retainPtr(self)](BOOL) {
        [view setAlpha:0];
    };
#if (PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED < 260000
    [UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 options:0 animations:animations completion:completion];
#else
    [UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 options:UIViewAnimationOptionFlushUpdates animations:animations completion:completion];
#endif

    [std::exchange(_timer, nil) invalidate];
}

#endif
"""

FLUSH_LINE = ("    [UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 "
              "options:UIViewAnimationOptionFlushUpdates animations:animations completion:completion];")
ZERO_LINE = ("    [UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 "
             "options:0 animations:animations completion:completion];")
GUARD = ("#if (PLATFORM(IOS) || PLATFORM(MACCATALYST)) && "
         "__IPHONE_OS_VERSION_MIN_REQUIRED < 260000")
COMPLETION = """\
    auto completion = [view = retainPtr(self)](BOOL) {
        [view setAlpha:0];
    };
"""
ANIMATIONS = """\
    auto animations = [view = retainPtr(self)] {
        [view setAlpha:effectivelyTransparentAlpha];
    };
"""

failures: list[str] = []


def replace_once(text: str, old: str, new: str, label: str) -> str:
    """Replace `old` once, failing the case when the fixture no longer carries it."""
    if text.count(old) != 1:
        failures.append(f"{label}: the fixture no longer carries {old!r} exactly once")
        return text
    return text.replace(old, new)


def write_tree(root: Path, source: str | None, enable: str | None) -> tuple[Path, Path]:
    """Write a fixture tree and return (source, enable) paths, skipping the ones passed as None."""
    enable_path = root / ENABLE
    enable_path.parent.mkdir(parents=True, exist_ok=True)
    if enable is not None:
        enable_path.write_text(enable, encoding="utf-8")
    source_path = root / SOURCE
    source_path.parent.mkdir(parents=True, exist_ok=True)
    if source is not None:
        source_path.write_text(source, encoding="utf-8")
    return source_path, enable_path


def run(source: Path, enable: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--source",
            str(source),
            "--enable",
            str(enable),
            *arguments,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: str | tuple[str, ...], absent: str | None = None) -> None:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    if absent is not None and absent in combined:
        failures.append(f"{label}: {absent!r} should not be in the output\n{combined}")
        return
    print(f"PASS {label}")


def case(label: str, source: str | None, enable: str | None, expected_status: int,
         expected: str | tuple[str, ...], absent: str | None = None, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="pdf-gate-test-") as directory:
        source_path, enable_path = write_tree(Path(directory), source, enable)
        check(label, run(source_path, enable_path, *arguments), expected_status, expected, absent)


def main() -> int:
    # The patched shape passes, and each configuration keeps the arm the table says it keeps.
    case("the patched file passes", PATCHED, ENABLE_626, 0,
         ["iOS 16.1: keeps the options:0 arm", "iOS 26.0: keeps the 626 expression",
          "tvOS 16.1: keeps the 626 expression", "Result: PASS"])

    # The guard removed entirely: the bare 626 expression is the only call, so every configuration
    # names the constant, including the one run 50484199137 stopped on.
    unguarded = replace_once(
        PATCHED, GUARD + "\n" + ZERO_LINE + "\n#else\n", "", "unguarded")
    unguarded = replace_once(unguarded, FLUSH_LINE + "\n#endif\n", FLUSH_LINE + "\n", "unguarded")
    case("the guard removed entirely is a finding", unguarded, ENABLE_626, 1,
         ["iOS 16.1: the surviving fade-out call still names UIViewAnimationOptionFlushUpdates",
          "Result: FAIL"])
    case("the guard removed entirely needs the patch", unguarded, ENABLE_626, 0,
         ["needed: iOS 16.1: the surviving fade-out call still names"], None, "--needs-gate")

    # The 26.0 arm losing the option. Both arms then carry options:0, and the checker reports the
    # constant as missing from every configuration that has to name it: iOS and macCatalyst at 26.0,
    # plus tvOS, watchOS and visionOS, whose deployment targets are not pinned below 26.0. The
    # below-26.0 configurations are unaffected, because they expect the options:0 arm either way.
    lost = replace_once(PATCHED, FLUSH_LINE, ZERO_LINE, "lost-option")
    case("the 26.0 arm without the option is a finding", lost, ENABLE_626, 1,
         ["iOS 26.0: the surviving fade-out call lost UIViewAnimationOptionFlushUpdates",
          "Result: FAIL"])

    # The 16.1 arm removed, so the below-26.0 configurations have no call at all: the guard selects an
    # empty arm, and the fade never starts.
    missing_arm = replace_once(PATCHED, ZERO_LINE + "\n", "", "arm-missing")
    case("the 16.1 arm missing is a finding", missing_arm, ENABLE_626, 1,
         ["iOS 16.1: 0 fade-out calls survive preprocessing", "Result: FAIL"])
    case("the 16.1 arm missing needs the patch", missing_arm, ENABLE_626, 0,
         ["needed: iOS 16.1: 0 fade-out calls survive"], None, "--needs-gate")

    # The guard left with the 626 expression outside it, so the 16.1 arm and a second copy of the 626
    # expression both survive. Two fades run at once below 26.0.
    both = replace_once(PATCHED, "#endif\n\n    [std::exchange",
                        "#endif\n" + FLUSH_LINE + "\n\n    [std::exchange", "both-arms")
    case("both arms surviving is a finding", both, ENABLE_626, 1,
         ["iOS 16.1: 2 fade-out calls survive preprocessing", "Result: FAIL"])
    case("both arms surviving needs the patch", both, ENABLE_626, 0,
         ["needed: iOS 16.1: 2 fade-out calls survive"], None, "--needs-gate")

    # The two fenced blocks. Each one is a separate finding because each breaks the fade differently.
    no_completion = replace_once(PATCHED, COMPLETION, "", "no-completion")
    case("a missing completion block is a finding", no_completion, ENABLE_626, 1,
         ["holds no the completion block that settles the alpha on 0", "Result: FAIL"])
    no_animations = replace_once(PATCHED, ANIMATIONS, "", "no-animations")
    case("a missing animations block is a finding", no_animations, ENABLE_626, 1,
         ["holds no the animations block", "Result: FAIL"])

    # The enable macro defined with no file: some other unit of that target compiles a caller of the
    # constant, and neither mode may read that as a skip.
    case("a missing source under a defined enable macro fails closed", None, ENABLE_626, 1,
         ["does not exist, but", "defines ENABLE_PDF_PAGE_NUMBER_INDICATOR"])
    case("a missing source under a defined enable macro cannot be told for --needs-gate",
         None, ENABLE_626, 1,
         ["cannot tell: ENABLE_PDF_PAGE_NUMBER_INDICATOR is defined but", "does not exist"], None,
         "--needs-gate")

    # The enable header gone: the checker cannot say whether the file is compiled, so both modes stop.
    case("a missing enable header fails closed", PATCHED, None, 1,
         ["does not exist, so whether the file is compiled cannot be checked"])
    case("a missing enable header cannot be told for --needs-gate", PATCHED, None, 1,
         ["does not exist, so whether the file is compiled cannot be checked"], None, "--needs-gate")

    # The 18.3.1 shape: the macro and the file are both absent.
    case("the 18.3.1 shape is skipped", None, ENABLE_183, 0,
         ["SKIP:", "Result: PASS (skipped)"])
    case("the 18.3.1 shape needs no patch", None, ENABLE_183, 3,
         "not needed:", None, "--needs-gate")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
