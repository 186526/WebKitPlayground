#!/usr/bin/env python3
"""Regression tests for scripts/check-ui-window-scene-geometry-coordinate-space.py.

Every fixture writes its own PlatformHave.h and WKWebViewIOS.mm, so nothing here reads a WebKit
checkout. The checker asserts three things that the tower's measurements say must hold on 16.1, and
each case here isolates one of them:

  * the header block patches/ios16-ui-window-scene-geometry-coordinate-space-gate.patch writes answers
    0 below iOS 17 and 1 from 17.0, and --needs-gate answers 3;
  * -_updateLastKnownWindowSizeAndOrientation keeps its three size arms, the #if arm reading
    coordinateSpace, the #elif PLATFORM(IOS) || PLATFORM(MACCATALYST) arm recording CGSizeZero, and
    the #else arm reading [scene coordinateSpace], plus the [geometry interfaceOrientation] read;
  * every isInteractivelyResizing read sits behind a respondsToSelector: test.

The method fixture is the whole method, not the two reads, because the checker asserts each arm
separately: the tower measured a fixture with only the reads failing for the arms rather than for the
read under test.

Usage: python3 scripts/test-check-ui-window-scene-geometry-coordinate-space.py
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-ui-window-scene-geometry-coordinate-space.py"
MACRO = "HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE"
GETTER = "isInteractivelyResizing"
CONSUMER = "WebKit/UIProcess/API/ios/WKWebViewIOS.mm"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The block the patch writes, comment aside. visionOS, watchOS and tvOS keep their unconditional arms.
PATCHED = PRELUDE + """\
#if !defined(HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE) \\
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || PLATFORM(VISION) \\
    || PLATFORM(WATCHOS) \\
    || PLATFORM(APPLETV))
#define HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE 1
#endif
"""

# The 626 shape: the iOS and macCatalyst arms carry no version term.
PLATFORM_ONLY = PRELUDE + """\
#if !defined(HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE) \\
    && (PLATFORM(IOS) || PLATFORM(MACCATALYST) \\
    || PLATFORM(VISION) \\
    || PLATFORM(WATCHOS) \\
    || PLATFORM(APPLETV))
#define HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE 1
#endif
"""

# The 18.3.1 shape: no such macro anywhere.
NO_MACRO = PRELUDE + """\
#if PLATFORM(IOS)
#define HAVE_SOME_OTHER_MACRO 1
#endif
"""

# The method the patch rewrites, with all three size arms and both guarded reads.
METHOD = """\
- (void)_updateLastKnownWindowSizeAndOrientation
{
    _lastKnownWindowSizeAndOrientation = {
#if HAVE(UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE)
        [geometry coordinateSpace].bounds.size,
#elif PLATFORM(IOS) || PLATFORM(MACCATALYST)
        // Neither coordinateSpace getter exists on iOS 16, so the size is zero.
        CGSizeZero,
#else
        [scene coordinateSpace].bounds.size,
#endif
        [geometry interfaceOrientation]
    };

    auto sceneGeometry = self.window.windowScene.effectiveGeometry;
    if (WTF::IOSApplication::isSafariViewService() && (![sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] || !sceneGeometry.isInteractivelyResizing))
        return true;

    if ([sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)]) {
        return sceneGeometry.isInteractivelyResizing;
    }
    return false;
}
"""

failures: list[str] = []


def line_of(source: str, needle: str) -> int:
    """Return the 1-based line number of the first line containing `needle`."""
    for number, line in enumerate(source.splitlines(), 1):
        if needle in line:
            return number
    raise AssertionError(f"{needle!r} is not in the fixture")


def findings(result: subprocess.CompletedProcess[str]) -> int:
    return len(re.findall(r"^FAIL ", result.stdout, re.MULTILINE))


def run(platform_have: Path, webkit_m: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--platform-have",
            str(platform_have),
            "--webkit-m",
            str(webkit_m),
            *arguments,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: tuple[str, ...], expected_findings: int | None = None) -> None:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    if expected_findings is not None:
        counted = findings(result)
        if counted != expected_findings:
            failures.append(f"{label}: {counted} finding(s), expected {expected_findings}\n{combined}")
            return
    print(f"PASS {label}")


def case(label: str, header: str, method: str, expected_status: int, expected: tuple[str, ...],
         expected_findings: int | None = None, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="window-scene-gate-test-") as directory:
        platform_have = Path(directory) / "Source/WTF/wtf/PlatformHave.h"
        platform_have.parent.mkdir(parents=True)
        platform_have.write_text(header, encoding="utf-8")
        webkit_m = Path(directory) / "Source" / CONSUMER
        webkit_m.parent.mkdir(parents=True)
        webkit_m.write_text(method, encoding="utf-8")
        check(label, run(platform_have, webkit_m, *arguments), expected_status, expected,
              expected_findings)


def main() -> int:
    # The patched shape: the two deployment targets, the three size arms, and both reads.
    case("the patched tree passes", PATCHED, METHOD, 0,
         ("ok   iOS 16.1: HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE is 0",
          "ok   iOS 17.0: HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE is 1",
          "carries `[geometry coordinateSpace].bounds.size,`",
          "carries `CGSizeZero,`",
          "carries `[scene coordinateSpace].bounds.size,`", "Result: PASS"))
    case("the patched tree needs no patch", PATCHED, METHOD, 3, ("not needed:",), None,
         "--needs-gate")

    # The 626 header leaves the macro on at 16.1, so every iOS 16 case fails.
    case("the platform-only header fails the iOS 16 cases", PLATFORM_ONLY, METHOD, 1,
         (f"FAIL iOS 16.1: {MACRO} is 1, expected 0",
          f"FAIL macCatalyst 16.1: {MACRO} is 1, expected 0"), 3)
    case("the platform-only header needs the patch", PLATFORM_ONLY, METHOD, 0,
         (f"needed: iOS 16.1 evaluates {MACRO} to 1, expected 0",), None, "--needs-gate")

    # Each size arm is asserted on its own, and the orientation read with them.
    no_zero = METHOD.replace("        CGSizeZero,\n", "        sizeFromSomewhereElse,\n")
    case("an #elif arm without CGSizeZero fails", PATCHED, no_zero, 1,
         ("`#elif PLATFORM(IOS) || PLATFORM(MACCATALYST)` arm does not carry `CGSizeZero,`",))
    no_else = METHOD.replace("#else\n        [scene coordinateSpace].bounds.size,\n", "")
    case("a lost #else arm fails", PATCHED, no_else, 1, ("no `#else` arm after offset",))
    no_if = METHOD.replace("[geometry coordinateSpace].bounds.size,", "[geometry frame].size,")
    case("an #if arm without coordinateSpace fails", PATCHED, no_if, 1,
         ("`#if HAVE(UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE)` arm does not carry",))
    no_orientation = METHOD.replace("        [geometry interfaceOrientation]\n", "")
    case("a lost orientation read fails", PATCHED, no_orientation, 1,
         ("the orientation read `[geometry interfaceOrientation]` is gone",))
    without = METHOD.replace("(void)_updateLastKnownWindowSizeAndOrientation", "(void)_someOtherUpdate")
    case("a missing method fails the arm check", PATCHED, without, 1,
         ("_updateLastKnownWindowSizeAndOrientation is absent",))

    # The read scan: both shapes count, and a bare read does not.
    unguarded = METHOD.replace(
        "(![sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] || !sceneGeometry.isInteractivelyResizing)",
        "!sceneGeometry.isInteractivelyResizing",
    )
    line = line_of(unguarded, f"!sceneGeometry.{GETTER}")
    case("an unguarded read fails", PATCHED, unguarded, 1,
         (f"FAIL line {line}: {GETTER} is read with no respondsToSelector: test",))
    case("an unguarded read needs the patch", PATCHED, unguarded, 0,
         (f"needed: {GETTER} is read with no respondsToSelector: test at line {line}",), None,
         "--needs-gate")
    block_only = METHOD.replace(
        "    if (WTF::IOSApplication::isSafariViewService() && (![sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] || !sceneGeometry.isInteractivelyResizing))\n"
        "        return true;\n",
        "",
    )
    line = line_of(block_only, f"return sceneGeometry.{GETTER}")
    case("a read behind only a block test is accepted", PATCHED, block_only, 0,
         (f"line {line}: {GETTER} read is behind respondsToSelector:", "Result: PASS"))
    no_read = METHOD.replace("isInteractivelyResizing", "isSomeOtherProperty")
    case("a file with no read is noted", PATCHED, no_read, 0, (f"no {GETTER} read in the file",))

    # A tree that never defines the macro skips, as the 18.3.1 tree does.
    case("a tree with no macro skips", NO_MACRO, METHOD, 0,
         ("SKIP: ", f"never defines {MACRO}", "Result: PASS (skipped)"))
    case("a tree with no macro needs no patch", NO_MACRO, METHOD, 3, ("not needed:",), None,
         "--needs-gate")

    # A missing input cannot be answered, so each path must fail closed on its own name.
    with tempfile.TemporaryDirectory(prefix="window-scene-gate-test-") as directory:
        platform_have = Path(directory) / "Source/WTF/wtf/PlatformHave.h"
        platform_have.parent.mkdir(parents=True)
        platform_have.write_text(PATCHED, encoding="utf-8")
        webkit_m = Path(directory) / "WKWebViewIOS.mm"
        webkit_m.write_text(METHOD, encoding="utf-8")
        missing = Path(directory) / "missing" / "file"
        check("a missing header fails closed", run(missing, webkit_m), 1,
              ("Error: " + str(missing) + " not found",))
        check("a missing consumer fails closed", run(platform_have, missing), 1,
              ("Error: " + str(missing) + " not found",))

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
