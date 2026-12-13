#!/usr/bin/env python3
"""Regression tests for scripts/check-uikit-scrollbar-color-guard.py.

Every fixture writes its own WKWebViewIOS.mm, so nothing here reads a WebKit checkout. The cases pin
the guard patches/ios16-uiscrollview-scroll-indicator-color-guard.patch adds:

  * the patched block, with both setters tested in one `&&`, passes with 4 guarded sends and
    --needs-guard answers 3;
  * the 626 block, with no test, fails with one finding per send (4) and --needs-guard answers 0 on
    the first, naming `_setHorizontalScrollIndicatorColor:`;
  * a test for only the horizontal setter leaves both vertical sends reachable and fails on those
    two, because one unguarded vertical send aborts the process;
  * a block that sends neither setter fails, so the checker cannot pass a block it did not read;
  * the comment above the guard names both selectors and is not read as a send: removing the real
    sends leaves only the comment, and the block then fails;
  * a file with no macro block skips.

The checker scans inside the HAVE(UIKIT_SCROLLBAR_COLOR_SPI) block only. A send outside it is not
this checker's business; the SPI gate covers the file-wide shape.

Usage: python3 scripts/test-check-uikit-scrollbar-color-guard.py
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-uikit-scrollbar-color-guard.py"
MACRO = "HAVE(UIKIT_SCROLLBAR_COLOR_SPI)"
HORIZONTAL = "_setHorizontalScrollIndicatorColor:"
VERTICAL = "_setVerticalScrollIndicatorColor:"

# The patched block, as patches/ios16-uiscrollview-scroll-indicator-color-guard.patch leaves it.
GUARDED = """\
#import "config.h"

- (void)_updateScrollViewForPageScaleFactor
{
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    // -[UIScrollView _setHorizontalScrollIndicatorColor:] and -[_setVerticalScrollIndicatorColor:]
    // are iOS 17 SPI: the 16.1 device implements neither.
    if ([_scrollView respondsToSelector:@selector(_setHorizontalScrollIndicatorColor:)] && [_scrollView respondsToSelector:@selector(_setVerticalScrollIndicatorColor:)]) {
        auto scrollbarColor = scrollingCoordinator->mainFrameScrollbarColor();
        if (scrollbarColor) {
            RetainPtr thumbColor = cocoaColor(scrollbarColor->thumbColor);
            [_scrollView _setHorizontalScrollIndicatorColor:thumbColor.get()];
            [_scrollView _setVerticalScrollIndicatorColor:thumbColor.get()];
        } else {
            [_scrollView _setHorizontalScrollIndicatorColor:nil];
            [_scrollView _setVerticalScrollIndicatorColor:nil];
        }
    }
#endif
}
"""

UNGUARDED = """\
#import "config.h"

- (void)_updateScrollViewForPageScaleFactor
{
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    auto scrollbarColor = scrollingCoordinator->mainFrameScrollbarColor();
    if (scrollbarColor) {
        RetainPtr thumbColor = cocoaColor(scrollbarColor->thumbColor);
        [_scrollView _setHorizontalScrollIndicatorColor:thumbColor.get()];
        [_scrollView _setVerticalScrollIndicatorColor:thumbColor.get()];
    } else {
        [_scrollView _setHorizontalScrollIndicatorColor:nil];
        [_scrollView _setVerticalScrollIndicatorColor:nil];
    }
#endif
}
"""

failures: list[str] = []


def selector_lines(source: str) -> list[tuple[int, str]]:
    """Return (line, selector) for every send of either setter in the block, comments excluded."""
    found: list[tuple[int, str]] = []
    for number, line in enumerate(source.splitlines(), 1):
        if line.lstrip().startswith("//"):
            continue
        for selector in (HORIZONTAL, VERTICAL):
            if f"[_scrollView {selector}" in line:
                found.append((number, selector))
    return found


def findings(result: subprocess.CompletedProcess[str]) -> int:
    return len(re.findall(r"^FAIL ", result.stdout, re.MULTILINE))


def run(source: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--source", str(source), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: tuple[str, ...], expected_findings: int | None = None,
          absent: str | None = None) -> None:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    if absent is not None and absent in combined:
        failures.append(f"{label}: {absent!r} should not be in the output\n{combined}")
        return
    if expected_findings is not None:
        counted = findings(result)
        if counted != expected_findings:
            failures.append(f"{label}: {counted} finding(s), expected {expected_findings}\n{combined}")
            return
    print(f"PASS {label}")


def case(label: str, source_text: str, expected_status: int, expected: tuple[str, ...],
         expected_findings: int | None = None, absent: str | None = None, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="scrollbar-color-guard-test-") as directory:
        source = Path(directory) / "WKWebViewIOS.mm"
        source.write_text(source_text, encoding="utf-8")
        check(label, run(source, *arguments), expected_status, expected, expected_findings, absent)


def main() -> int:
    sends = selector_lines(GUARDED)

    # The patched block: every send sits behind the test for that selector.
    case("the patched block passes", GUARDED, 0,
         (f"ok   line {sends[0][0]}: {HORIZONTAL} is behind respondsToSelector:",
          f"ok   line {sends[1][0]}: {VERTICAL} is behind respondsToSelector:",
          "Result: PASS (4 guarded send(s))"))
    case("the patched block needs no guard", GUARDED, 3,
         ("not needed: every send already sits behind a respondsToSelector: test",), None,
         None, "--needs-guard")
    comment_only = GUARDED
    for line_number, _ in reversed(sends):
        lines = comment_only.splitlines(keepends=True)
        del lines[line_number - 1]
        comment_only = "".join(lines)
    case("a comment naming both selectors is not a send", comment_only, 1,
         (f"the {MACRO} block sends neither {HORIZONTAL} nor {VERTICAL}",))

    # The 626 block: four sends, each reachable, and the precheck stops on the first.
    unguarded = selector_lines(UNGUARDED)
    case("the 626 block fails on four sends", UNGUARDED, 1,
         (f"FAIL line {unguarded[0][0]}: {HORIZONTAL} is reachable with no respondsToSelector: test",
          f"FAIL line {unguarded[1][0]}: {VERTICAL} is reachable with no respondsToSelector: test"),
         4)
    case("the 626 block needs the guard", UNGUARDED, 0,
         (f"needed: line {unguarded[0][0]} sends {HORIZONTAL} with no respondsToSelector: test",),
         None, None, "--needs-guard")

    # Testing only the horizontal setter leaves both vertical sends reachable.
    half = GUARDED.replace(f" && [_scrollView respondsToSelector:@selector({VERTICAL})]", "")
    vertical = [(number, selector) for number, selector in selector_lines(half) if selector == VERTICAL]
    case("a test for one setter leaves the other reachable", half, 1,
         tuple(f"FAIL line {number}: {VERTICAL} is reachable" for number, _ in vertical), 2)
    case("a test for one setter needs the guard", half, 0,
         (f"needed: line {vertical[0][0]} sends {VERTICAL}",), None, None, "--needs-guard")

    # A block with no send at all is a failure, not a pass: the checker did not read a block. The
    # comment above the guard names both selectors, so this case also pins that comments are blanked
    # before the scan rather than read as sends.
    # The 18.3.1 shape has no such block.
    no_block = GUARDED.replace(f"#if {MACRO}", "#if ENABLE(SOMETHING_ELSE)")
    case("a file with no block skips", no_block, 0,
         ("SKIP: ", f"has no {MACRO} block", "Result: PASS (skipped)"))
    case("a file with no block needs no guard", no_block, 3, ("not needed: ", f"has no {MACRO} block"),
         None, None, "--needs-guard")

    # A missing file cannot be read, so it must fail closed on both paths.
    with tempfile.TemporaryDirectory(prefix="scrollbar-color-guard-test-") as directory:
        missing = Path(directory) / "missing" / "WKWebViewIOS.mm"
        check("a missing file fails closed", run(missing), 1,
              ("Error: " + str(missing) + " not found",))
        check("a missing file fails the precheck closed", run(missing, "--needs-guard"), 1,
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
