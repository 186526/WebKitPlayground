#!/usr/bin/env python3
"""Regression tests for scripts/check-liquid-glass-gate.py.

The cases pin the two ways the send scan could certify the failure shape it exists to catch, plus
the positive shapes it must keep accepting. Every fixture writes its own PlatformHave.h and consumer
file, so nothing here reads a WebKit checkout.

The negated arms come first. A branch that opens by negating the macro is the arm where the macro
is 0, which is exactly where the send still compiles on a 16.1 target, so the scan must report it.
All nine spellings are covered, including the bare `!HAVE_LIQUID_GLASS` one, which GUARD matches as
a gate while a NEGATED_GUARD that only reads the `HAVE(...)` and `defined(...)` spellings misses it,
and the three comparison shapes, which spell the same arm without a leading `!`.

The setter case pins the token itself. The real line at WKWebView.mm:3766 is
`[_scrollView _setPrefersSolidColorHardPocket:useSolidColor forEdge:UIRectEdgeTop];`, so a token of
`_setPrefersSolidColorHardPocket:forEdge:` never occurs in it; a tree with the getter guarded and
the setter bare has to fail, or a whole SPI send can sit outside the macro unnoticed.

Usage: python3 scripts/test-check-liquid-glass-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-liquid-glass-gate.py"

# The patched shape: every deployment target below 26.0 answers 0, so the macro table passes and a
# failure can only come from the send scan.
PLATFORM_HAVE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

#if !defined(HAVE_LIQUID_GLASS) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \\
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= 260000) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 260000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 260000))
#define HAVE_LIQUID_GLASS 1
#endif
"""

SETTER = "- (void)_updatePrefersSolidColorHardPocket\n{\n"
GETTER = "- (BOOL)_usesHardTopScrollEdgeEffect\n{\n"


def body(*lines: str) -> str:
    return "\n".join(lines) + "\n"


failures: list[str] = []


def write_tree(root: Path, consumer: str) -> tuple[Path, Path]:
    platform_have = root / "Source/WTF/wtf/PlatformHave.h"
    platform_have.parent.mkdir(parents=True)
    platform_have.write_text(PLATFORM_HAVE, encoding="utf-8")
    source = root / "Source/WebKit/UIProcess/API/Cocoa/WKWebView.mm"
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


def case(label: str, consumer: str, expected_status: int, expected: str | tuple[str, ...],
         absent: str | None = None, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="liquid-glass-gate-test-") as directory:
        platform_have, source_root = write_tree(Path(directory), consumer)
        check(label, run(platform_have, source_root, *arguments), expected_status, expected, absent)


def main() -> int:
    send = "    [_scrollView _setPrefersSolidColorHardPocket:useSolidColor forEdge:UIRectEdgeTop];\n"

    # The five spellings that open with a negation. The bare one is the P2 case: GUARD matches
    # HAVE_LIQUID_GLASS, so a NEGATED_GUARD that omits that spelling leaves the arm reading as a gate.
    case("a send under #if !HAVE(LIQUID_GLASS) is unguarded",
         SETTER + "#if !HAVE(LIQUID_GLASS)\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:", "Result: FAIL"])
    case("a send under #if !HAVE_LIQUID_GLASS is unguarded",
         SETTER + "#if !HAVE_LIQUID_GLASS\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:"])
    case("a send under #if !defined(HAVE_LIQUID_GLASS) is unguarded",
         SETTER + "#if !defined(HAVE_LIQUID_GLASS)\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:"])
    case("a send under #ifndef HAVE_LIQUID_GLASS is unguarded",
         SETTER + "#ifndef HAVE_LIQUID_GLASS\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:"])
    case("a send under #elif !HAVE(LIQUID_GLASS) is unguarded",
         SETTER + "#if PLATFORM(IOS_FAMILY)\n#elif !HAVE(LIQUID_GLASS)\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:5:"])

    # Four more negated shapes: the argument wrapped in a parenthesis, a comparison against zero in
    # either order, and `defined` with no parenthesis. Each opens the arm where the macro is 0, so
    # each must report.
    case("a send under #if !(HAVE(LIQUID_GLASS)) is unguarded",
         SETTER + "#if !(HAVE(LIQUID_GLASS))\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:"])
    case("a send under #if HAVE(LIQUID_GLASS) == 0 is unguarded",
         SETTER + "#if HAVE(LIQUID_GLASS) == 0\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:"])
    case("a send under #if 0 == HAVE(LIQUID_GLASS) is unguarded",
         SETTER + "#if 0 == HAVE(LIQUID_GLASS)\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:"])
    case("a send under #if !defined HAVE_LIQUID_GLASS is unguarded",
         SETTER + "#if !defined HAVE_LIQUID_GLASS\n" + send + "#endif\n}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:"])

    # The positive shapes must keep passing.
    case("a send under #if HAVE(LIQUID_GLASS) is guarded",
         SETTER + "#if HAVE(LIQUID_GLASS)\n" + send + "#endif\n}\n", 0,
         ["ok   every consumer sits behind HAVE_LIQUID_GLASS", "Result: PASS"])
    case("a send under #if HAVE(LIQUID_GLASS) == 1 is guarded",
         SETTER + "#if HAVE(LIQUID_GLASS) == 1\n" + send + "#endif\n}\n", 0,
         "Result: PASS")
    case("a send under #if 1 == HAVE(LIQUID_GLASS) is guarded",
         SETTER + "#if 1 == HAVE(LIQUID_GLASS)\n" + send + "#endif\n}\n", 0,
         "Result: PASS")
    case("a conjunction starting with HAVE(LIQUID_GLASS) is guarded",
         SETTER + "#if HAVE(LIQUID_GLASS) && ENABLE(CONTENT_INSET_BACKGROUND_FILL)\n" + send
         + "#endif\n}\n", 0, "Result: PASS")
    case("a positive #elif arm is guarded",
         SETTER + "#if PLATFORM(MAC)\n#elif HAVE(LIQUID_GLASS)\n" + send + "#endif\n}\n", 0,
         "Result: PASS")
    case("a #else inside a positive #if is guarded",
         SETTER + "#if HAVE(LIQUID_GLASS)\n#if ENABLE(CONTENT_INSET_BACKGROUND_FILL)\n#else\n"
         + send + "#endif\n#endif\n}\n", 0, "Result: PASS")
    case("a flat HAVE_LIQUID_GLASS guard is guarded",
         SETTER + "#ifdef HAVE_LIQUID_GLASS\n" + send + "#endif\n}\n", 0, "Result: PASS")

    # The P2 setter case: the getter is guarded and the setter is not, which the old token could not
    # see because `_setPrefersSolidColorHardPocket:forEdge:` never occurs in the real line.
    case("a guarded getter does not cover an unguarded setter",
         SETTER + "#if HAVE(LIQUID_GLASS)\n" + GETTER
         + "    return [_scrollView _usesHardTopScrollEdgeEffect];\n}\n#endif\n"
         + send + "}\n", 1,
         ["FAIL unguarded HAVE_LIQUID_GLASS consumer at "
          "WebKit/UIProcess/API/Cocoa/WKWebView.mm:9:",
          "Result: FAIL"],
         "WKWebView.mm:6:")

    # --needs-gate answers 0 for the same tree, so the workflow's precheck does not skip the patch.
    case("--needs-gate reports the negated arm as needing the patch",
         SETTER + "#if !HAVE(LIQUID_GLASS)\n" + send + "#endif\n}\n", 0,
         "needed: unguarded HAVE(LIQUID_GLASS) consumer at "
         "WebKit/UIProcess/API/Cocoa/WKWebView.mm:4:", None, "--needs-gate")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
