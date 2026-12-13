#!/usr/bin/env python3
"""Regression tests for scripts/check-coregraphics-deployment-gates.py.

The checker answers two questions. Macro mode reads PlatformHave.h and requires
HAVE_CGSTYLE_COLORMATRIX_BLUR and HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT to be 0 below
iOS 17 and 1 from 17.0. Allowlist mode reads the two AllowedSPI-legacy.toml files and requires
CGStyleCreateColorMatrix, CGStyleCreateGaussianBlur and CGPDFPageLayoutGetAreaOfInterestAtPoint to
sit once each in a symbols block gated at iOS >= 17.00.

The first case in each group is the shape the two patches remove, because a checker that only ever
passes proves nothing. The threshold cases move one clause at a time, so a rewrite that narrowed a
platform arm without changing the iOS answer still fails. The skip cases pin exit 3 against exit 1:
the workflow reads 3 as "this ref needs no patch", so a parse failure that answered 3 would skip a
patch that was needed.

Every fixture writes its own header or toml into a temporary directory, so nothing here reads a
WebKit checkout. Macro mode needs clang, which the checker resolves itself.

Usage: python3 scripts/test-check-coregraphics-deployment-gates.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-coregraphics-deployment-gates.py"

PROLOGUE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

COLOUR_MACRO = "HAVE_CGSTYLE_COLORMATRIX_BLUR"
PDF_MACRO = "HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT"

# The 18.3.1 clauses the two macro patches copy. The PDF block keeps its !defined guard.
COLOUR_PATCHED = """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || PLATFORM(VISION) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_CGSTYLE_COLORMATRIX_BLUR 1
#endif

"""

PDF_PATCHED = """\
#if !defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \\
    || PLATFORM(VISION))
#define HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT 1
#endif

"""

# The two 626 conditions, which key on the platform alone.
COLOUR_UNPATCHED = """\
#if PLATFORM(COCOA)
#define HAVE_CGSTYLE_COLORMATRIX_BLUR 1
#endif

"""

PDF_UNPATCHED = """\
#if !defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT) && PLATFORM(COCOA)
#define HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT 1
#endif

"""

NEITHER = PROLOGUE + """\
#if PLATFORM(COCOA)
#define HAVE_SOMETHING_ELSE 1
#endif
"""

WATCH_RAISED = COLOUR_PATCHED.replace(
    "__WATCH_OS_VERSION_MIN_REQUIRED >= 100000", "__WATCH_OS_VERSION_MIN_REQUIRED >= 110000")

IOS_LOWERED = COLOUR_PATCHED.replace(
    "__IPHONE_OS_VERSION_MIN_REQUIRED >= 170000", "__IPHONE_OS_VERSION_MIN_REQUIRED >= 160000")

GUARDLESS_PDF = PDF_PATCHED.replace(
    "!defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT) \\\n    && ", "")

GUARDED_COLOUR = COLOUR_PATCHED.replace(
    "#if (PLATFORM(MAC)", "#if !defined(HAVE_CGSTYLE_COLORMATRIX_BLUR) \\\n    && (PLATFORM(MAC)")

WEBKIT_NAME = "CGPDFPageLayoutGetAreaOfInterestAtPoint"
WEBCORE_NAMES = ("CGStyleCreateColorMatrix", "CGStyleCreateGaussianBlur")

# The patched WebCore file: the two names sit in an appended block gated at iOS 17.00.
WEBCORE_PATCHED = f"""\
symbols = [
    "CGStyleCreateShadow2",
    "CGStyleCreateFocusRingWithColor",
]

[[legacy]]
symbols = [
    "CGStyleCreateColorMatrix",
    "CGStyleCreateGaussianBlur",
]
requires-os = ["iOS >= 17.00"]
"""

# The unpatched shape: both names in the one ungated block the file opened with.
WEBCORE_UNPATCHED = f"""\
[[legacy]]
symbols = [
    "CGStyleCreateShadow2",
    "CGStyleCreateColorMatrix",
    "CGStyleCreateFocusRingWithColor",
    "CGStyleCreateGaussianBlur",
]
"""

WEBKIT_PATCHED = f"""\
symbols = [
    "CGPDFDocumentIsTaggedPDF",
    "CGSVGDocumentCreateFromData",
]

[[legacy]]
symbols = [
    "{WEBKIT_NAME}",
]
requires-os = ["iOS >= 17.00"]
"""

WEBKIT_UNPATCHED = f"""\
[[legacy]]
symbols = [
    "CGPDFDocumentIsTaggedPDF",
    "{WEBKIT_NAME}",
    "CGSVGDocumentCreateFromData",
]
"""

failures: list[str] = []


def write_header(root: Path, text: str) -> Path:
    header = root / "Source/WTF/wtf/PlatformHave.h"
    header.parent.mkdir(parents=True)
    header.write_text(PROLOGUE + text, encoding="utf-8")
    return header


def write_allowlists(root: Path, webcore: str, webkit: str) -> tuple[Path, Path]:
    webcore_path = root / "Source/WebCore/Configurations/AllowedSPI-legacy.toml"
    webkit_path = root / "Source/WebKit/Configurations/AllowedSPI-legacy.toml"
    webcore_path.parent.mkdir(parents=True)
    webkit_path.parent.mkdir(parents=True)
    webcore_path.write_text(webcore, encoding="utf-8")
    webkit_path.write_text(webkit, encoding="utf-8")
    return webcore_path, webkit_path


def run(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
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


def header_case(label: str, text: str, expected_status: int,
                expected: str | tuple[str, ...], *arguments: str,
                absent: str | None = None) -> None:
    with tempfile.TemporaryDirectory(prefix="coregraphics-gate-test-") as directory:
        header = write_header(Path(directory), text)
        check(label, run("--platform-have", str(header), *arguments), expected_status, expected, absent)


def allowlist_case(label: str, webcore: str, webkit: str, expected_status: int,
                   expected: str | tuple[str, ...], *arguments: str,
                   absent: str | None = None) -> None:
    with tempfile.TemporaryDirectory(prefix="coregraphics-gate-test-") as directory:
        webcore_path, webkit_path = write_allowlists(Path(directory), webcore, webkit)
        check(label, run("--webcore-toml", str(webcore_path), "--webkit-toml", str(webkit_path),
                         *arguments), expected_status, expected, absent)


def main() -> int:
    # The 626 header must fail, or the checker certifies nothing.
    header_case("the 626 conditions fail at an iOS 16 deployment target",
                COLOUR_UNPATCHED + PDF_UNPATCHED, 1,
                ["FAIL HAVE_CGSTYLE_COLORMATRIX_BLUR iOS 16.1: HAVE_CGSTYLE_COLORMATRIX_BLUR is 1, expected 0",
                 "FAIL HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT iOS 16.1: "
                 "HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT is 1, expected 0",
                 "Result: FAIL"])

    # The patched header passes every platform and deployment target.
    header_case("the patched header passes", COLOUR_PATCHED + PDF_PATCHED, 0,
                ["ok   HAVE_CGSTYLE_COLORMATRIX_BLUR iOS 16.1: HAVE_CGSTYLE_COLORMATRIX_BLUR is 0",
                 "ok   HAVE_CGSTYLE_COLORMATRIX_BLUR iOS 17.0: HAVE_CGSTYLE_COLORMATRIX_BLUR is 1",
                 "ok   HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT macOS 14: "
                 "HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT is 1",
                 "Result: PASS"])

    # One clause moved is enough to fail. The iOS 16.1 answer stays 0 in the first case, so only the
    # watchOS entry can report it.
    header_case("a raised watchOS threshold fails", WATCH_RAISED + PDF_PATCHED, 1,
                "FAIL HAVE_CGSTYLE_COLORMATRIX_BLUR watchOS 10: HAVE_CGSTYLE_COLORMATRIX_BLUR is 0, expected 1")
    header_case("a lowered iOS threshold fails", IOS_LOWERED + PDF_PATCHED, 1,
                "FAIL HAVE_CGSTYLE_COLORMATRIX_BLUR iOS 16.1: HAVE_CGSTYLE_COLORMATRIX_BLUR is 1, expected 0")

    # Only the PDF block carries the guard in both trees, so only that block is required to keep it.
    header_case("a PDF block without the !defined guard fails", COLOUR_PATCHED + GUARDLESS_PDF, 1,
                "no longer carries the !defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT) guard")
    header_case("a colour-matrix block with a !defined guard still passes", GUARDED_COLOUR + PDF_PATCHED, 0,
                "Result: PASS")

    # --macro narrows the run, because the two patches land one at a time.
    header_case("--macro evaluates only the block that patch wrote", COLOUR_PATCHED + PDF_UNPATCHED, 0,
                ["ok   HAVE_CGSTYLE_COLORMATRIX_BLUR tvOS 17", "Result: PASS"], "--macro", COLOUR_MACRO)
    header_case("--macro does not evaluate the block still carrying the 626 clause",
                COLOUR_PATCHED + PDF_UNPATCHED, 0,
                "Result: PASS", "--macro", COLOUR_MACRO,
                absent="HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT")
    header_case("--macro names a macro the header does not define", NEITHER, 1,
                f"does not define {COLOUR_MACRO}", "--macro", COLOUR_MACRO)
    header_case("--macro rejects a name outside MACROS", COLOUR_PATCHED, 1,
                "unknown macro HAVE_NOT_A_GATE", "--macro", "HAVE_NOT_A_GATE")

    # A header without either block is a ref that predates both macros: nothing to gate, so SKIP.
    header_case("a header without either block skips", NEITHER, 0,
                ["SKIP:", "Result: PASS (skipped)"])
    header_case("a header without either block answers 3 for --needs-gate", NEITHER, 3,
                "not needed: the header defines neither macro", "--needs-gate")

    # --needs-gate is what the workflow's precheck reads: 0 means the ref needs the patches.
    header_case("--needs-gate reports the 626 header as needing the patches",
                COLOUR_UNPATCHED + PDF_UNPATCHED, 0,
                "needed: iOS 16.1 evaluates HAVE_CGSTYLE_COLORMATRIX_BLUR to 1, expected 0",
                "--needs-gate")
    header_case("--needs-gate reports the patched header as needing nothing",
                COLOUR_PATCHED + PDF_PATCHED, 3,
                "not needed: both blocks already answer the way the 17.0 clauses ask", "--needs-gate")

    # A missing header is a broken path, never a skip.
    with tempfile.TemporaryDirectory(prefix="coregraphics-gate-test-") as directory:
        missing = Path(directory) / "Source/WTF/wtf/Absent.h"
        check("a missing header fails", run("--platform-have", str(missing)), 1, "not found")
        check("a missing header fails for --needs-gate",
              run("--needs-gate", "--platform-have", str(missing)), 1, "not found")

    # The two allowlists. The unpatched pair reports one finding per name.
    allowlist_case("the unpatched allowlists fail", WEBCORE_UNPATCHED, WEBKIT_UNPATCHED, 1,
                   ["FAIL: ", "CGStyleCreateColorMatrix sits in block 1 with requires-os = None",
                    "CGStyleCreateGaussianBlur sits in block 1",
                    f"{WEBKIT_NAME} sits in block 1", "Result: FAIL (3 finding(s))"])
    allowlist_case("the patched allowlists pass", WEBCORE_PATCHED, WEBKIT_PATCHED, 0,
                   ["OK: the three CoreGraphics names sit once each in symbols blocks gated at "
                    "iOS >= 17.00", "Result: PASS"])

    # --needs-allowlist is the other half of the precheck, with the same three-way exits.
    allowlist_case("--needs-allowlist reports the unpatched pair as needing the patch",
                   WEBCORE_UNPATCHED, WEBKIT_UNPATCHED, 0,
                   "needed: the three CoreGraphics names are not all gated (3 finding(s))",
                   "--needs-allowlist")
    allowlist_case("--needs-allowlist reports the patched pair as needing nothing",
                   WEBCORE_PATCHED, WEBKIT_PATCHED, 3,
                   "not needed: all three CoreGraphics names already sit in blocks gated at iOS >= 17.00",
                   "--needs-allowlist")

    # A duplicated name is the exact entry the audit rejects, so it must not pass as one gate.
    allowlist_case("a name in two blocks fails", WEBCORE_PATCHED + f"""
[[legacy]]
symbols = [
    "{WEBCORE_NAMES[0]}",
]
requires-os = ["iOS >= 17.00"]
""", WEBKIT_PATCHED, 1, "appears 2 times")

    # A block that also carries requires is a switch the audit cannot read, so it fails too.
    allowlist_case("a gated block that also carries requires fails",
                   WEBCORE_PATCHED + 'requires = ["ENABLE_FOO"]\n', WEBKIT_PATCHED, 1,
                   "which also carries requires = ['ENABLE_FOO']")

    # An ungated block fails even when the name sits in the right list.
    allowlist_case("a name in an ungated block fails", WEBCORE_UNPATCHED, WEBKIT_PATCHED, 1,
                   "an ungated entry is compiled in at 16.1 and reported as not used")

    # A name in the selectors list is not a symbols entry.
    allowlist_case("a name in the wrong list fails", WEBCORE_PATCHED, f"""\
[[legacy]]
symbols = [
    "CGPDFDocumentIsTaggedPDF",
]

[[legacy]]
selectors = [
    "{WEBKIT_NAME}",
]
requires-os = ["iOS >= 17.00"]
""", 1, f"{WEBKIT_NAME} is in the selectors list of block 2")

    # A shape the reader does not understand fails closed instead of reading as satisfied.
    allowlist_case("an unreadable allowlist fails", "[[legacy]]\nnot a key assignment\n",
                   WEBKIT_PATCHED, 1, "cannot read the [[legacy]] blocks")

    # Neither file is a ref that runs no CoreGraphics audit at all: SKIP, and 3 for --needs-allowlist.
    with tempfile.TemporaryDirectory(prefix="coregraphics-gate-test-") as directory:
        absent = Path(directory) / "Source"
        webcore = absent / "WebCore/Configurations/AllowedSPI-legacy.toml"
        webkit = absent / "WebKit/Configurations/AllowedSPI-legacy.toml"
        check("neither allowlist skips",
              run("--webcore-toml", str(webcore), "--webkit-toml", str(webkit)), 0,
              "SKIP: neither")
        check("neither allowlist answers 3 for --needs-allowlist",
              run("--needs-allowlist", "--webcore-toml", str(webcore), "--webkit-toml", str(webkit)), 3,
              "SKIP: neither")

    # A half-present pair is a broken path, not a skip: one file exists, so the audit runs.
    with tempfile.TemporaryDirectory(prefix="coregraphics-gate-test-") as directory:
        webcore, webkit = write_allowlists(Path(directory), WEBCORE_PATCHED, WEBKIT_PATCHED)
        webkit.unlink()
        check("one absent allowlist fails",
              run("--webcore-toml", str(webcore), "--webkit-toml", str(webkit)), 1,
              "not found")

    # The two modes are mutually exclusive at the argument level.
    with tempfile.TemporaryDirectory(prefix="coregraphics-gate-test-") as directory:
        header = write_header(Path(directory), COLOUR_PATCHED + PDF_PATCHED)
        webcore, webkit = write_allowlists(Path(directory), WEBCORE_PATCHED, WEBKIT_PATCHED)
        check("passing both modes is rejected",
              run("--platform-have", str(header), "--webcore-toml", str(webcore),
                  "--webkit-toml", str(webkit)), 2,
              "pass either --platform-have or --webcore-toml/--webkit-toml")
        check("passing one allowlist is rejected",
              run("--webcore-toml", str(webcore)), 2, "read both --webcore-toml and --webkit-toml")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
