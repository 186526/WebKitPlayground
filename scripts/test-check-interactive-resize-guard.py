#!/usr/bin/env python3
"""Regression tests for scripts/check-interactive-resize-guard.py.

Every fixture writes its own WKWebViewIOS.mm, so nothing here reads a WebKit checkout. The cases pin
the answer the guard has to give, not merely that a test is present:

  * the patched shape, `isSafariViewService() && (![g respondsToSelector:@selector(isInteractivelyResizing)]
    || !g.isInteractivelyResizing)`, passes and --needs-gate answers 3;
  * a read with no test at all fails, and --needs-gate answers 0;
  * the inverted test, which dispatches only when the system implements the getter, fails even though
    a presence-only check would accept it; the same holds for the dropped-parentheses spelling,
    where `&&` binding tighter than `||` reaches the read without running the test;
  * a test naming a different receiver fails;
  * a second, unguarded read elsewhere in the file fails;
  * a file with no read skips, and a missing file fails closed.

Usage: python3 scripts/test-check-interactive-resize-guard.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-interactive-resize-guard.py"
GETTER = "isInteractivelyResizing"

failures: list[str] = []


def run(source: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--webkit-m", str(source), *arguments],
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


def case(label: str, source_text: str, expected_status: int, expected: str | tuple[str, ...],
         absent: str | None = None, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="interactive-resize-guard-test-") as directory:
        source = Path(directory) / "WKWebViewIOS.mm"
        source.write_text(source_text, encoding="utf-8")
        check(label, run(source, *arguments), expected_status, expected, absent)


# The patched site, as patches/ios16-ui-window-scene-geometry-coordinate-space-gate.patch writes it.
GUARDED = """\
                auto sceneGeometry = self.window.windowScene.effectiveGeometry;
                if (WTF::IOSApplication::isSafariViewService() && (![sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] || !sceneGeometry.isInteractivelyResizing))
                    return true;
                return false;
"""

UNGUARDED = """\
                if (WTF::IOSApplication::isSafariViewService() && !self.window.windowScene.effectiveGeometry.isInteractivelyResizing)
                    return true;
                return false;
"""

INVERTED = """\
                auto sceneGeometry = self.window.windowScene.effectiveGeometry;
                if (WTF::IOSApplication::isSafariViewService() && ([sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] && !sceneGeometry.isInteractivelyResizing))
                    return true;
                return false;
"""

DROPPED_PARENTHESES = """\
                auto sceneGeometry = self.window.windowScene.effectiveGeometry;
                if (WTF::IOSApplication::isSafariViewService() && ![sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] || !sceneGeometry.isInteractivelyResizing)
                    return true;
                return false;
"""

OTHER_RECEIVER = """\
                auto sceneGeometry = self.window.windowScene.effectiveGeometry;
                if (WTF::IOSApplication::isSafariViewService() && (![self respondsToSelector:@selector(isInteractivelyResizing)] || !sceneGeometry.isInteractivelyResizing))
                    return true;
                return false;
"""


def main() -> int:
    # The patched shape answers the way the dispatch needs: absent selector reads as false.
    case("the patched site passes", GUARDED, 0,
         ("ok   line 2: sceneGeometry.isInteractivelyResizing is behind the neutral test", "Result: PASS"))
    case("the patched site needs no guard", GUARDED, 3,
         "not needed: every isInteractivelyResizing read carries the neutral guard", None, "--needs-gate")

    # A read with no test is the 626 shape the patch exists to fix.
    case("an unguarded read fails", UNGUARDED, 1,
         (f"line 1: {GETTER} is read with no respondsToSelector: test", "Result: FAIL (1 finding)"))
    case("an unguarded read needs the guard", UNGUARDED, 0,
         f"needed: line 1: {GETTER} is read with no respondsToSelector: test", None, "--needs-gate")

    # The inverted and parenthesis-free spellings both pass a presence-only check and both fail here.
    case("the inverted test fails on polarity", INVERTED, 1,
         (f"line 2: the test before sceneGeometry.{GETTER} is not the parenthesised neutral shape",
          "an absent selector does not read as false"))
    case("the inverted test needs the guard", INVERTED, 0,
         f"needed: line 2: the test before sceneGeometry.{GETTER} is not the parenthesised neutral shape",
         None, "--needs-gate")
    case("dropping the parentheses fails", DROPPED_PARENTHESES, 1,
         (f"line 2: the test before sceneGeometry.{GETTER} is not the parenthesised neutral shape",
          "Result: FAIL (1 finding)"))
    case("a test naming another receiver fails", OTHER_RECEIVER, 1,
         "line 2: the respondsToSelector: test in this statement names a different receiver than sceneGeometry")

    # The site check is not the whole file: a second read still needs its own test.
    extra_read = GUARDED + "                auto other = geometry.isInteractivelyResizing;\n"
    case("a second unguarded read fails", extra_read, 1,
         (f"line 5: {GETTER} is read with no respondsToSelector: test", "Result: FAIL (1 finding)"))
    case("a second read behind a block test is accepted", GUARDED
         + "                if ([geometry respondsToSelector:@selector(isInteractivelyResizing)]) {\n"
           "                    return geometry.isInteractivelyResizing;\n"
           "                }\n", 0,
         "ok   line 6: isInteractivelyResizing read is behind respondsToSelector:")

    # The 18.3.1 shape has no such read, so the whole block and its rdar comment are absent.
    case("a file with no read skips", "int x = 1;\n", 0,
         ("SKIP: ", f"has no {GETTER} read", "Result: PASS (skipped)"))
    case("a file with no read needs no guard", "int x = 1;\n", 3, "SKIP: ", None, "--needs-gate")

    # A missing file cannot be answered, so it must fail closed on both paths.
    with tempfile.TemporaryDirectory(prefix="interactive-resize-guard-test-") as directory:
        missing = Path(directory) / "missing" / "WKWebViewIOS.mm"
        check("a missing file fails closed", run(missing), 1, "Error: " + str(missing) + " not found")
        check("a missing file fails the precheck closed", run(missing, "--needs-gate"), 1,
              "Error: " + str(missing) + " not found")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
