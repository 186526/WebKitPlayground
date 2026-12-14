#!/usr/bin/env python3
"""Regression tests for scripts/check-content-swipe-gesture-recognizer-gate.py.

Every fixture writes its own PlatformHave.h and ViewGestureControllerIOS.mm, so nothing here reads a
WebKit checkout. The cases pin the two answers the gate turns on:

  * the block patches/ios16-content-swipe-gesture-recognizer-deployment-gate.patch writes passes the
    case table and the send scan, and --needs-gate answers 3;
  * the 626 platform-only block answers 1 at iOS 16.1, which is the arm that compiles the sends;
  * a send outside any macro block, under a negated block, or in an #else arm is reported by line;
  * a header that never defines the macro skips, but a send in that tree still fails, because it
    compiles at every target;
  * a missing --source-root fails closed.

The suite pins the positive direction of the !defined guard only: the patched block carries it and
must pass. It does not assert that a block without it passes, because a later checker change may
make that shape fail, and this suite should keep holding either way.

Usage: python3 scripts/test-check-content-swipe-gesture-recognizer-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-content-swipe-gesture-recognizer-gate.py"
MACRO = "HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER"
CONSUMER = "WebKit/UIProcess/ios/ViewGestureControllerIOS.mm"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The block the patch writes, comment aside. visionOS, watchOS and tvOS stay unconditional arms, so
# those cases keep the answers upstream gave them.
PATCHED = PRELUDE + """\
#if !defined(HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER) \\
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \\
    || PLATFORM(VISION) \\
    || PLATFORM(WATCHOS) \\
    || PLATFORM(APPLETV))
#define HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER 1
#endif
"""

# The 626 shape: keyed on the platform alone, so iOS 16.1 compiles both sends.
PLATFORM_ONLY = PRELUDE + """\
#if !defined(HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER) \\
    && (PLATFORM(IOS) || PLATFORM(MACCATALYST) \\
    || PLATFORM(VISION) \\
    || PLATFORM(WATCHOS) \\
    || PLATFORM(APPLETV))
#define HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER 1
#endif
"""

# The 18.3.1 shape: the macro, the SPI declaration and the sends do not exist.
NO_MACRO = PRELUDE + """\
#if PLATFORM(IOS)
#define HAVE_SOME_OTHER_MACRO 1
#endif
"""

# The method the two sends live in, with the guarded arm the patch leaves.
GUARDED_CONSUMER = """\
#import "config.h"

- (id)initWithViewGestureController:(ViewGestureController&)controller
{
#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)
    [[_backTransitionController contentSwipeGestureRecognizer] setEnabled:NO];
    [[_forwardTransitionController contentSwipeGestureRecognizer] setEnabled:NO];
#endif
    return self;
}
"""

failures: list[str] = []


def send_lines(source: str) -> list[int]:
    """Return the fixture line numbers of the two content-swipe sends."""
    return [
        number
        for number, line in enumerate(source.splitlines(), 1)
        if "contentSwipeGestureRecognizer] setEnabled:NO]" in line
    ]


def reported(source: str, index: int = 0) -> list[str]:
    """Return the output fragments for the send at `index` being reported."""
    return [f"FAIL unguarded content-swipe send at {CONSUMER}:{send_lines(source)[index]}:", "Result: FAIL"]


def write_tree(root: Path, header: str, consumer: str) -> tuple[Path, Path]:
    platform_have = root / "Source/WTF/wtf/PlatformHave.h"
    platform_have.parent.mkdir(parents=True)
    platform_have.write_text(header, encoding="utf-8")
    source = root / "Source" / CONSUMER
    source.parent.mkdir(parents=True)
    source.write_text(consumer, encoding="utf-8")
    return platform_have, root / "Source"


def run(platform_have: Path, source_root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--platform-have",
            str(platform_have),
            "--source-root",
            str(source_root),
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


def case(label: str, header: str, consumer: str, expected_status: int,
         expected: str | tuple[str, ...], absent: str | None = None, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="content-swipe-gate-test-") as directory:
        platform_have, source_root = write_tree(Path(directory), header, consumer)
        check(label, run(platform_have, source_root, *arguments), expected_status, expected, absent)


def absent_source_root(label: str, header: str, expected_status: int,
                       expected: str | tuple[str, ...], absent: str | None = None,
                       *arguments: str) -> None:
    """Run against a source root that holds no caller file at all."""
    with tempfile.TemporaryDirectory(prefix="content-swipe-gate-test-") as directory:
        platform_have, source_root = write_tree(Path(directory), header, GUARDED_CONSUMER)
        (source_root / CONSUMER).unlink()
        check(label, run(platform_have, source_root, *arguments), expected_status, expected, absent)


def main() -> int:
    # The patched shape: the two cases the gate turns on, the pass line, and the precheck answer.
    case("the patched block answers 0 at iOS 16.1", PATCHED, GUARDED_CONSUMER, 0,
         "ok   iOS 16.1: HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER is 0")
    case("the patched block answers 1 at iOS 26.0", PATCHED, GUARDED_CONSUMER, 0,
         "ok   iOS 26.0: HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER is 1")
    case("the patched block answers 1 on visionOS", PATCHED, GUARDED_CONSUMER, 0,
         "ok   visionOS 25.0: HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER is 1")
    case("the patched block passes", PATCHED, GUARDED_CONSUMER, 0,
         ("ok   every send sits behind HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER", "Result: PASS"))
    case("the patched block needs no patch", PATCHED, GUARDED_CONSUMER, 3, "not needed:",
         None, "--needs-gate")

    # The 626 shape is the one that compiles the sends at 16.1.
    case("the platform-only block fails the iOS 16.1 case", PLATFORM_ONLY, GUARDED_CONSUMER, 1,
         "FAIL iOS 16.1: HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER is 1, expected 0")
    case("the platform-only block needs the patch", PLATFORM_ONLY, GUARDED_CONSUMER, 0,
         "needed: iOS 16.1: HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER is 1, expected 0",
         None, "--needs-gate")

    # The send scan, on the patched header so only the send decision differs.
    unguarded = GUARDED_CONSUMER.replace("#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)\n", "")
    unguarded = unguarded.replace("#endif\n    return self;", "    return self;")
    case("a send outside any guard is reported", PATCHED, unguarded, 1, reported(unguarded))
    case("a send outside any guard needs the patch", PATCHED, unguarded, 0,
         f"needed: unguarded content-swipe send at {CONSUMER}:{send_lines(unguarded)[0]}:",
         None, "--needs-gate")

    negated = GUARDED_CONSUMER.replace("#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)",
                                       "#if !HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)")
    case("a send under a negated block is reported", PATCHED, negated, 1, reported(negated))

    else_arm = GUARDED_CONSUMER.replace(
        "#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)\n", "#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)\n#else\n"
    )
    case("a send in an #else arm is reported", PATCHED, else_arm, 1, reported(else_arm))

    # A guarded send does not cover a second, bare one. The guard covers the two sends at lines 6
    # and 7, so the bare send is the third match in the fixture.
    mixed = GUARDED_CONSUMER.replace(
        "#endif\n    return self;", "#endif\n    [[_backTransitionController contentSwipeGestureRecognizer] setEnabled:NO];\n    return self;"
    )
    case("a guarded send does not cover a bare one", PATCHED, mixed, 1, reported(mixed, 2),
         f"{CONSUMER}:{send_lines(mixed)[0]}:")

    # A tree that never defines the macro skips, but a send there still compiles at every target.
    case("a tree with no macro skips", NO_MACRO, GUARDED_CONSUMER, 0,
         ("SKIP: ", "never defines HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER", "Result: PASS (skipped)"))
    case("a tree with no macro needs no patch", NO_MACRO, GUARDED_CONSUMER, 3, "not needed:",
         None, "--needs-gate")
    case("a send in a tree with no macro fails", NO_MACRO, unguarded, 1,
         ("FAIL: a content-swipe send exists in a tree that never defines the macro:",
          f"  {CONSUMER}:{send_lines(unguarded)[0]}:"))

    # A missing source root cannot be answered, so it must fail closed.
    with tempfile.TemporaryDirectory(prefix="content-swipe-gate-test-") as directory:
        platform_have, _ = write_tree(Path(directory), PATCHED, GUARDED_CONSUMER)
        missing = Path(directory) / "missing"
        check("a missing source root fails closed", run(platform_have, missing), 1,
              "Error: " + str(missing) + " not found")

    # A tree that defines the macro but lost the caller file cannot be checked. The plain run names
    # the file and exits 1, and --needs-gate answers 1 instead of the "not needed" 3 that the workflow
    # reads as permission to skip the patch.
    absent_source_root("an absent caller file is a finding", PATCHED, 1,
                       (f"FAIL {CONSUMER}: not found under", "so its content-swipe send is not checked",
                        "FAIL no listed caller file exists under"),
                       "ok   every send sits behind")
    absent_source_root("an absent caller file cannot be told for --needs-gate", PATCHED, 1,
                       f"cannot tell: {CONSUMER} is not under", "not needed: every content-swipe send",
                       "--needs-gate")

    # Without the macro the absent file is the 18.3.1 shape: a note, then the documented skip.
    absent_source_root("an absent caller file in a tree with no macro is noted and skipped", NO_MACRO, 0,
                       (f"note: {CONSUMER} is not under", "Result: PASS (skipped)"))
    absent_source_root("an absent caller file in a tree with no macro needs no patch", NO_MACRO, 3,
                       "not needed: no listed caller file exists under", None, "--needs-gate")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
