#!/usr/bin/env python3
"""Regression tests for scripts/check-uikit-scrollbar-color-spi-gate.py.

Every fixture writes its own PlatformHave.h and the five source files the checker walks, so nothing
here reads a WebKit checkout. The checker has two halves and the cases pin both:

  * the header block patches/ios16-uikit-scrollbar-color-spi-deployment-gate.patch writes answers 0
    below iOS 26.0 and 1 from 26.0 on each platform arm, and --needs-gate answers 3;
  * the 626 platform-only block leaves seven case findings, since every iOS, macCatalyst, watch and
    TV target answers 1 below 26.0;
  * with --source-root, each of the eight sends and six reads reports one row. A line inside the
    macro block passes when the block answers 0 at 16.1, and a line outside every such block fails
    with `sits outside every HAVE_UIKIT_SCROLLBAR_COLOR_SPI block`;
  * a send behind respondsToSelector: inside the block says so in its row;
  * the five-file fixture is the patched shape: seven case passes, nine site passes, no findings;
  * the macOS 26 case stays 0, because this macro is the UIKit one and not the AppKit twin.

The site fixture uses the same relative paths the checker walks, so a renamed file would read as
absent rather than as a pass: the eight-line count is asserted.

Usage: python3 scripts/test-check-uikit-scrollbar-color-spi-gate.py
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-uikit-scrollbar-color-spi-gate.py"
MACRO = "HAVE_UIKIT_SCROLLBAR_COLOR_SPI"

SEND_BLOCK = "WebKit/UIProcess/API/ios/WKWebViewIOS.mm"
DELEGATE = "WebKit/UIProcess/RemoteLayerTree/ios/ScrollingTreeScrollingNodeDelegateIOS.mm"
FRAME_NODE = "WebKit/UIProcess/RemoteLayerTree/ios/ScrollingTreeFrameScrollingNodeRemoteIOS.mm"
OVERFLOW_NODE = "WebKit/UIProcess/RemoteLayerTree/ios/ScrollingTreeOverflowScrollingNodeIOS.mm"
TESTING = "WebKit/UIProcess/API/ios/WKWebViewTestingIOS.mm"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The block the patch writes, comment aside.
PATCHED = PRELUDE + """\
#if !defined(HAVE_UIKIT_SCROLLBAR_COLOR_SPI) \\
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 260000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 260000))
#define HAVE_UIKIT_SCROLLBAR_COLOR_SPI 1
#endif
"""

# The 626 shape: the platform arms carry no version term.
PLATFORM_ONLY = PRELUDE + """\
#if !defined(HAVE_UIKIT_SCROLLBAR_COLOR_SPI) \\
    && (PLATFORM(IOS) || PLATFORM(MACCATALYST) \\
    || PLATFORM(WATCHOS) \\
    || PLATFORM(APPLETV))
#define HAVE_UIKIT_SCROLLBAR_COLOR_SPI 1
#endif
"""

# The 18.3.1 shape: the macro and the scrollbar colour code do not exist.
NO_MACRO = PRELUDE + """\
#if PLATFORM(IOS)
#define HAVE_SOME_OTHER_MACRO 1
#endif
"""

# The five files the checker walks, in the patched shape: the two send blocks are inside the macro
# block and the two WKWebView sends add the respondsToSelector: arm; the three read sites and the
# exception-wrapped delegate block are inside the macro block alone.
SITES = {
    SEND_BLOCK: """\
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    if ([_scrollView respondsToSelector:@selector(_setHorizontalScrollIndicatorColor:)] && [_scrollView respondsToSelector:@selector(_setVerticalScrollIndicatorColor:)]) {
        [_scrollView _setHorizontalScrollIndicatorColor:thumbColor.get()];
        [_scrollView _setVerticalScrollIndicatorColor:thumbColor.get()];
    }
#endif
""",
    DELEGATE: """\
BEGIN_BLOCK_OBJC_EXCEPTIONS
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    [scrollView _setHorizontalScrollIndicatorColor:nil];
    [scrollView _setVerticalScrollIndicatorColor:nil];
#endif
END_BLOCK_OBJC_EXCEPTIONS
""",
    FRAME_NODE: """\
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    auto horizontal = [scrollView _horizontalScrollIndicatorColor];
    auto vertical = [scrollView _verticalScrollIndicatorColor];
#endif
""",
    OVERFLOW_NODE: """\
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    auto horizontal = [scrollView _horizontalScrollIndicatorColor];
    auto vertical = [scrollView _verticalScrollIndicatorColor];
#endif
""",
    TESTING: """\
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    auto horizontal = [scrollView _horizontalScrollIndicatorColor];
#endif
""",
}

failures: list[str] = []


def findings(result: subprocess.CompletedProcess[str]) -> int:
    return len(re.findall(r"^FAIL ", result.stdout, re.MULTILINE))


def write_tree(root: Path, header: str, sites: dict[str, str]) -> tuple[Path, Path]:
    platform_have = root / "Source/WTF/wtf/PlatformHave.h"
    platform_have.parent.mkdir(parents=True)
    platform_have.write_text(header, encoding="utf-8")
    for relative, text in sites.items():
        source = root / "Source" / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(text, encoding="utf-8")
    return platform_have, root / "Source"


def run(platform_have: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--platform-have", str(platform_have), *arguments],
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


def case(label: str, header: str, sites: dict[str, str], expected_status: int,
         expected: tuple[str, ...], expected_findings: int | None = None, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="uikit-scrollbar-color-spi-test-") as directory:
        platform_have, source_root = write_tree(Path(directory), header, sites)
        check(label, run(platform_have, "--source-root", str(source_root), *arguments),
              expected_status, expected, expected_findings)


def header_only(label: str, header: str, expected_status: int, expected: tuple[str, ...],
                expected_findings: int | None = None, *arguments: str) -> None:
    """Run without --source-root, so the header table is the whole answer."""
    with tempfile.TemporaryDirectory(prefix="uikit-scrollbar-color-spi-test-") as directory:
        platform_have, _ = write_tree(Path(directory), header, {})
        check(label, run(platform_have, *arguments), expected_status, expected, expected_findings)


def main() -> int:
    # The patched header and the patched sites: seven platform cases, nine site rows, no findings.
    case("the patched tree passes", PATCHED, SITES, 0,
         ("ok   iOS 16.1: HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 0",
          "ok   iOS 26.0: HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 1",
          "ok   watchOS 26: HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 1",
          "ok   macOS 26: HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 0",
          f"ok   {SEND_BLOCK}:3: _setHorizontalScrollIndicatorColor: is compiled out at iOS 16.1 "
          "and behind respondsToSelector:",
          "Result: PASS"))
    case("the patched tree needs no patch", PATCHED, SITES, 3,
         ("not needed: every deployment-target case already answers the way iOS 26 asks",
          "not needed: every use of the four selectors is compiled out at iOS 16.1"),
         None, "--needs-gate")

    # The 626 header: seven platform cases fail, and without a source root that is the whole run.
    header_only("the platform-only header fails seven cases", PLATFORM_ONLY, 1,
                ("FAIL iOS 16.1: HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 1, expected 0",
                 "FAIL watchOS 25: HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 1, expected 0",
                 "FAIL tvOS 25: HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 1, expected 0"), 7)
    case("the platform-only header needs the patch", PLATFORM_ONLY, {}, 0,
         ("needed: iOS 16.1: HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 1, expected 0",), None,
         "--needs-gate")

    # A listed site file that is absent under a tree that still defines the macro cannot be checked:
    # the plain run names it and exits 1, and --needs-gate answers CANNOT_TELL rather than "not needed".
    absent = dict(SITES)
    del absent[FRAME_NODE]
    case("an absent site file is a finding", PATCHED, absent, 1,
         (f"FAIL {FRAME_NODE}: not found under", "so its use of the four selectors is not checked",
          "Result: FAIL"))
    case("an absent site file cannot be told for --needs-gate", PATCHED, absent, 1,
         (f"cannot tell: {FRAME_NODE} is not under",), None, "--needs-gate")
    case("no site file at all names every absent file", PATCHED, {}, 1,
         ("FAIL no listed source file exists under",
          f"FAIL {SEND_BLOCK}: not found"),
         None)

    # The never-covering sentence must not appear when a file was not read.
    clean = {relative: "// nothing here\n" for relative in SITES}
    case("the all-covered sentence appears when every site file was read", PATCHED, clean, 0,
         ("ok   no line uses any of the four selectors", "Result: PASS"))
    with tempfile.TemporaryDirectory(prefix="uikit-scrollbar-color-spi-test-") as directory:
        platform_have, source_root = write_tree(Path(directory), PATCHED, {})
        result = run(platform_have, "--source-root", str(source_root))
        check("the all-covered sentence does not appear when no site file was read",
              result, 1, ("FAIL no listed source file exists under",))
        if "no line uses any of the four selectors" in result.stdout + result.stderr:
            failures.append("an all-absent source root still prints 'no line uses any of the four selectors'")

    # With the platform-only header every patched site compiles at 16.1: seven cases and nine rows.
    case("the platform-only header fails every site too", PLATFORM_ONLY, SITES, 1,
         (f"FAIL {SEND_BLOCK}:3: _setHorizontalScrollIndicatorColor: compiles at iOS 16.1, which "
          "does not implement it, because HAVE_UIKIT_SCROLLBAR_COLOR_SPI is 1 there",
          f"FAIL {FRAME_NODE}:2: _horizontalScrollIndicatorColor compiles at iOS 16.1"), 16)

    # A send outside the macro block is the one row that fails while the header is patched.
    outside = dict(SITES)
    outside[SEND_BLOCK] = SITES[SEND_BLOCK] + "    [_scrollView _setHorizontalScrollIndicatorColor:nil];\n"
    case("a send outside the block fails", PATCHED, outside, 1,
         (f"FAIL {SEND_BLOCK}:7: _setHorizontalScrollIndicatorColor: sits outside every "
          f"{MACRO} block",), 1)
    case("a send outside the block needs the patch", PATCHED, outside, 0,
         (f"needed: {SEND_BLOCK}:7: _setHorizontalScrollIndicatorColor: sits outside every {MACRO} block",),
         None, "--needs-gate")

    # A line outside the block but not a send is still a read of one of the four selectors.
    read_outside = dict(SITES)
    read_outside[TESTING] = SITES[TESTING] + "    auto leaked = [scrollView _verticalScrollIndicatorColor];\n"
    case("a read outside the block fails", PATCHED, read_outside, 1,
         (f"FAIL {TESTING}:4: _verticalScrollIndicatorColor sits outside every {MACRO} block",))

    # The send block with its respondsToSelector: arm removed still passes, without the extra note.
    plain = dict(SITES)
    plain[SEND_BLOCK] = """\
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    [_scrollView _setHorizontalScrollIndicatorColor:thumbColor.get()];
    [_scrollView _setVerticalScrollIndicatorColor:thumbColor.get()];
#endif
"""
    case("a send without the respondsToSelector: arm still passes", PATCHED, plain, 0,
         (f"ok   {SEND_BLOCK}:2: _setHorizontalScrollIndicatorColor: is compiled out at iOS 16.1",))

    # An absent source tree is a skip of the site half, not a failure: the header half still decides.
    case("a header with no macro skips the header half", NO_MACRO, {}, 0,
         ("SKIP: ", f"never defines {MACRO}",
          f"note: {SEND_BLOCK} is not under", "Result: PASS (skipped)"))
    case("a header with no macro needs no patch", NO_MACRO, {}, 3, ("not needed:",), None,
         "--needs-gate")
    case("a send in a tree with no macro fails", NO_MACRO, SITES, 1,
         ("FAIL: a line uses one of the four selectors in a tree that never defines the macro:",))

    # A missing source root cannot be walked, so it must fail closed rather than skip.
    with tempfile.TemporaryDirectory(prefix="uikit-scrollbar-color-spi-test-") as directory:
        platform_have, _ = write_tree(Path(directory), PATCHED, {})
        missing = Path(directory) / "missing" / "Source"
        check("a missing source root fails closed",
              run(platform_have, "--source-root", str(missing)), 1,
              ("Error: " + str(missing) + " not found",))
        check("a missing header fails closed", run(missing / "PlatformHave.h"), 1,
              ("Error: " + str(missing / "PlatformHave.h") + " not found",))

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
