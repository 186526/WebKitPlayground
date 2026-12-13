#!/usr/bin/env python3
"""Regression tests for scripts/check-uitouch-rollangle-gate.py.

Every fixture writes its own PlatformHave.h, so nothing here reads a WebKit checkout. The cases pin
the answers that decide whether a 16.1 build compiles `return touch.rollAngle;` at
WKTouchEventsGestureRecognizer.mm:241:

  * the block patches/ios16-uitouch-rollangle-deployment-gate.patch writes answers 0 at iOS 16.1
    and 1 from iOS 17.5, keeps visionOS unconditional, and leaves macOS, watchOS and tvOS at 0;
  * the 626 block, keyed on the platform alone, answers 1 at iOS 16.1 and fails four cases;
  * the same 626 block stops the workflow's precheck at iOS 16.1 rather than skipping;
  * a threshold of 170000 lets iOS 17.0 in, and 175000, the spelling the doc warns about, shuts
    17.5 out;
  * a header with no macro at all skips, as the 18.3.1 tree does;
  * a missing header fails closed rather than skipping.

The guard direction is asserted only where the patch writes it: the patched block carries
`!defined(...)` and passes, and no case here claims a block without the guard passes. The 626
fixture keeps the guard because the 626 tree has it too, so these cases hold whatever the checker
makes of a guard-less block.

Usage: python3 scripts/test-check-uitouch-rollangle-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-uitouch-rollangle-gate.py"
MACRO = "HAVE_UITOUCH_ROLLANGLE"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The block the patch writes, comment aside. VISION stays unconditional, as both the 626 tree and
# the patch keep it.
PATCHED = PRELUDE + """\
#if !defined(HAVE_UITOUCH_ROLLANGLE) \\
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170500) \\
    || PLATFORM(VISION))
#define HAVE_UITOUCH_ROLLANGLE 1
#endif
"""

# The 626 shape: every iOS-family platform, no deployment-target term, guard kept.
PRE_PATCH = PRELUDE + """\
#if !defined(HAVE_UITOUCH_ROLLANGLE) && (PLATFORM(IOS) || PLATFORM(MACCATALYST) || PLATFORM(VISION))
#define HAVE_UITOUCH_ROLLANGLE 1
#endif
"""

# The patch with the threshold moved one version down: iOS 17.0 and 17.4 now answer 1.
THRESHOLD_17_0 = PATCHED.replace(">= 170500", ">= 170000")

# The spelling the doc warns about: 175000 would decode as 17.50, so 17.5 answers 0.
THRESHOLD_17_50 = PATCHED.replace(">= 170500", ">= 175000")

# The 18.3.1 shape: the macro never existed, so the patch cannot apply and the workflow skips.
NO_MACRO = PRELUDE + """\
#if PLATFORM(COCOA)
#define HAVE_WEB_PRIVACY_FRAMEWORK 1
#endif
"""

failures: list[str] = []


def write_header(root: Path, text: str) -> Path:
    header = root / "Source/WTF/wtf/PlatformHave.h"
    header.parent.mkdir(parents=True)
    header.write_text(text, encoding="utf-8")
    return header


def run(header: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--platform-have", str(header), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: str | tuple[str, ...]) -> None:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    print(f"PASS {label}")


def case(label: str, header_text: str, expected_status: int, expected: str | tuple[str, ...],
         *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="uitouch-rollangle-gate-test-") as directory:
        header = write_header(Path(directory), header_text)
        check(label, run(header, *arguments), expected_status, expected)


def main() -> int:
    # The patched shape: the two sides of the threshold, the arm that never tests a version, and
    # the three platforms no arm names.
    case("the patched block answers 0 at iOS 16.1", PATCHED, 0,
         f"ok   iOS 16.1: {MACRO} is 0")
    case("the patched block answers 0 at iOS 17.4", PATCHED, 0,
         f"ok   iOS 17.4: {MACRO} is 0")
    case("the patched block answers 1 at iOS 17.5", PATCHED, 0,
         f"ok   iOS 17.5: {MACRO} is 1")
    case("the patched block keeps visionOS unconditional", PATCHED, 0,
         f"ok   visionOS 1.0: {MACRO} is 1")
    case("the patched block leaves watchOS and tvOS at 0", PATCHED, 0,
         (f"ok   watchOS 10: {MACRO} is 0", f"ok   tvOS 17: {MACRO} is 0"))
    case("the patched block passes every case", PATCHED, 0, "Result: PASS")
    case("the patched block needs no patch", PATCHED, 3,
         "not needed: every iOS and macCatalyst case already answers the way iOS 17.5 asks",
         "--needs-gate")

    # The 626 shape is what the gate exists to catch, on both the plain and the precheck path.
    case("the 626 shape fails at iOS 16.1", PRE_PATCH, 1,
         f"FAIL iOS 16.1: {MACRO} is 1, expected 0")
    case("the 626 shape fails four cases", PRE_PATCH, 1, "Result: FAIL (4 finding(s))")
    case("the 626 shape needs the patch", PRE_PATCH, 0,
         f"needed: iOS 16.1 evaluates {MACRO} to 1, expected 0", "--needs-gate")

    # A threshold one version too low and the Apple-encoding spelling both have to fail.
    case("a 170000 threshold fails at iOS 17.0", THRESHOLD_17_0, 1,
         f"FAIL iOS 17.0: {MACRO} is 1, expected 0")
    case("a 170000 threshold needs the patch", THRESHOLD_17_0, 0,
         f"needed: iOS 17.0 evaluates {MACRO} to 1, expected 0", "--needs-gate")
    case("a 175000 threshold fails at iOS 17.5", THRESHOLD_17_50, 1,
         f"FAIL iOS 17.5: {MACRO} is 0, expected 1")

    # A tree older than this gate never defines the macro, so the plain run must skip and the
    # precheck must answer 3 rather than stopping the workflow on an unappliable patch.
    case("a tree with no macro skips", NO_MACRO, 0,
         ("SKIP: ", f"never defines {MACRO}", "Result: PASS (skipped)"))
    case("a tree with no macro needs no patch", NO_MACRO, 3,
         "not needed: ", "--needs-gate")

    # A missing header cannot be read, so it must not be mistaken for a skip.
    with tempfile.TemporaryDirectory(prefix="uitouch-rollangle-gate-test-") as directory:
        missing = Path(directory) / "missing" / "PlatformHave.h"
        check("a missing header fails closed", run(missing), 1, "Error:")
        check("a missing header fails the precheck closed", run(missing, "--needs-gate"), 1, "Error:")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
