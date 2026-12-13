#!/usr/bin/env python3
"""Regression tests for scripts/check-advanced-privacy-protections-gate.py.

Every fixture writes its own PlatformHave.h, so nothing here reads a WebKit checkout. The cases pin
the three answers that decide whether a 16.1 build compiles the four privacy-proxy sends:

  * the block patches/ios16-advanced-privacy-protections-deployment-gate.patch writes passes every
    platform case, and --needs-gate answers 3 so a second run skips the patch;
  * the 626 pre-patch block, `#if PLATFORM(COCOA)`, fails on the case table;
  * a block that keeps the version clause but drops `!defined(...)` fails on the guard instead,
    because a `-D` on the command line would then win over the clause;
  * a block whose iOS arm lost its version term fails the 16.1 case;
  * a header with no macro at all skips, as the pre-17.0 tags do;
  * a missing header fails closed rather than skipping.

The case table prints one `ok` line per platform; the fixtures below assert on the two cases that
decide this gate, iOS 16.1 and iOS 17.0, plus the macOS 14 boundary for the whole-table pass, rather
than on all twelve.

Usage: python3 scripts/test-check-advanced-privacy-protections-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-advanced-privacy-protections-gate.py"
MACRO = "HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The block the patch writes, comment aside. The platform arms are the ones the patch keeps, so the
# macOS, watchOS, tvOS and visionOS cases hold their own answers.
PATCHED = PRELUDE + """\
#if !defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || PLATFORM(VISION))
#define HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS 1
#endif
"""

# The 626 pre-patch shape: every Cocoa platform, no deployment-target term and no guard.
PRE_PATCH = PRELUDE + """\
#if PLATFORM(COCOA)
#define HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS 1
#endif
"""

# The version clause with the guard removed, which is the shape the patch's own comment promises.
NO_GUARD = PRELUDE + """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || PLATFORM(VISION)
#define HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS 1
#endif
"""

# The guard kept, the iOS arm widened back to the platform alone: the arm that compiles the sends.
IOS_ARM_OPEN = PRELUDE + """\
#if !defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || (PLATFORM(IOS) || PLATFORM(MACCATALYST)) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || PLATFORM(VISION))
#define HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS 1
#endif
"""

# The pre-17.0 shape: the macro never existed, so the patch cannot apply and the workflow skips.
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
    with tempfile.TemporaryDirectory(prefix="advanced-privacy-gate-test-") as directory:
        header = write_header(Path(directory), header_text)
        check(label, run(header, *arguments), expected_status, expected)


def main() -> int:
    # The patched shape: the two cases the gate turns on, and the pass line the workflow reads.
    case("the patched block answers 0 at iOS 16.1", PATCHED, 0,
         "ok   iOS 16.1: HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS is 0")
    case("the patched block answers 1 at iOS 17.0", PATCHED, 0,
         "ok   iOS 17.0: HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS is 1")
    # The skip path prints "Result: PASS (skipped)", so the pass line alone also holds for a header
    # the checker never found the macro in; the 14.0 boundary line is printed only by a real pass.
    case("the patched block passes every case", PATCHED, 0,
         ("ok   macOS 14: HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS is 1",
          "\nResult: PASS\n"))
    case("the patched block needs no patch", PATCHED, 3, "not needed:", "--needs-gate")

    # The pre-patch shape is what the gate exists to catch, on both the plain and the precheck path.
    case("the 626 PLATFORM(COCOA) block fails on the guard", PRE_PATCH, 1,
         "no longer carries the !defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) guard")
    case("the 626 PLATFORM(COCOA) block needs the patch", PRE_PATCH, 1, "Error:", "--needs-gate")

    # A block that gates on deployment target but drops the guard still has to fail: the workflow
    # passes no -D today, but the guard is what keeps an earlier define from winning.
    case("a version clause without !defined fails on the guard", NO_GUARD, 1,
         "no longer carries the !defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) guard")

    # An iOS arm with no version term is the arm that compiles the sends at 16.1.
    case("an iOS arm without a version term fails at 16.1", IOS_ARM_OPEN, 1,
         "FAIL iOS 16.1: HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS is 1, expected 0")
    case("an iOS arm without a version term needs the patch", IOS_ARM_OPEN, 0,
         "needed: iOS 16.1 evaluates HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS to 1, expected 0",
         "--needs-gate")

    # A tree older than 17.0 never defines the macro, so the plain run must skip and the precheck
    # must answer 3 rather than stopping the workflow on an unappliable patch.
    case("a tree with no macro skips", NO_MACRO, 0,
         ("SKIP: ", "never defines HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS",
          "Result: PASS (skipped)"))
    case("a tree with no macro needs no patch", NO_MACRO, 3, "not needed:", "--needs-gate")

    # A missing header cannot be read, so it must not be mistaken for a skip.
    with tempfile.TemporaryDirectory(prefix="advanced-privacy-gate-test-") as directory:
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
