#!/usr/bin/env python3
"""Regression tests for scripts/check-secure-coding-deployment-gates.py.

Every fixture writes its own PlatformHave.h, so nothing here reads a WebKit checkout. The checker
reads every #define site of a macro and ORs them the way the preprocessor does, so the cases pin both
halves of that rule:

  * the patched header passes and --needs-gate answers 3;
  * the 626 shape, request on PLATFORM(COCOA) plus the protection-space tail, fails with the tail's
    own message `a defining block keys it on PLATFORM(COCOA) alone` and 16 findings;
  * keeping the tail after patching the request fails again, with 8 findings;
  * the protection-space tail alone is caught, on both the plain and the precheck path;
  * --macro selects one half, so the other does not decide;
  * a header that defines neither macro skips and answers 3;
  * a missing header fails closed.

Usage: python3 scripts/test-check-secure-coding-deployment-gates.py
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-secure-coding-deployment-gates.py"
REQUEST = "HAVE_WK_SECURE_CODING_NSURLREQUEST"
PROTECTION_SPACE = "HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The request block patches/ios16-secure-coding-nsurlrequest-gate.patch writes.
REQUEST_PATCHED = """\
#if ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) \\
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= 20000)) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 110000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 180000)
#define HAVE_WK_SECURE_CODING_NSURLREQUEST 1
#endif
"""

REQUEST_PLATFORM_ONLY = """\
#if PLATFORM(COCOA)
#define HAVE_WK_SECURE_CODING_NSURLREQUEST 1
#endif
"""

# The 626 :1240-1246 clause, which the protection-space patch leaves standing alone.
PROTECTION_SPACE_CLAUSE = """\
#if ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150400) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180400) \\
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= 20400) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 110400) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 180400))
#define HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE 1
#endif
"""

# The 626 :1841 tail the protection-space patch deletes.
PROTECTION_SPACE_TAIL = """\
#if !defined(HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE) && PLATFORM(COCOA)
#define HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE 1
#endif
"""

NO_MACROS = """\
#if PLATFORM(COCOA)
#define HAVE_WK_SECURE_CODING_AVOUTPUTCONTEXT 1
#endif
"""

failures: list[str] = []


def findings(result: subprocess.CompletedProcess[str]) -> int:
    return len(re.findall(r"^FAIL ", result.stdout, re.MULTILINE))


def run(header: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--platform-have", str(header), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: tuple[str, ...] = (), expected_findings: int | None = None) -> None:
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


def case(label: str, header_text: str, expected_status: int,
         expected: tuple[str, ...] = (), expected_findings: int | None = None,
         *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="secure-coding-gate-test-") as directory:
        header = Path(directory) / "Source/WTF/wtf/PlatformHave.h"
        header.parent.mkdir(parents=True)
        header.write_text(PRELUDE + header_text, encoding="utf-8")
        check(label, run(header, *arguments), expected_status, expected, expected_findings)


def main() -> int:
    patched = REQUEST_PATCHED + PROTECTION_SPACE_CLAUSE

    # The patched shape passes with the bare "\nResult: PASS\n" trailer. A header that defines
    # neither macro draws a SKIP line per macro and then "\nResult: PASS (skipped)" instead, so the
    # two outcomes are distinguishable, and each positive case pins the boundary lines as well.
    request_line = f"ok   iOS 16.1: {REQUEST} is 0"
    protection_space_line = f"ok   iOS 16.1: {PROTECTION_SPACE} is 0"
    passed = "\nResult: PASS\n"
    case("the patched header passes", patched, 0, (request_line, protection_space_line, passed))
    case("the patched header needs no patch", patched, 3, ("not needed:",), None, "--needs-gate")
    case("the patched header passes under --macro NSURLREQUEST", patched, 0,
         (request_line, passed), None, "--macro", "NSURLREQUEST")
    case("the patched header passes under --macro NSURLPROTECTIONSPACE", patched, 0,
         (protection_space_line, passed), None, "--macro", "NSURLPROTECTIONSPACE")

    # The 626 shape: the request block keyed on COCOA alone, plus the protection-space tail.
    unpatched = REQUEST_PLATFORM_ONLY + PROTECTION_SPACE_CLAUSE + PROTECTION_SPACE_TAIL
    case("the 626 shape fails on 16 findings", unpatched, 1,
         (f"FAIL {PROTECTION_SPACE}: a defining block keys it on PLATFORM(COCOA) alone:",), 16)
    case("the 626 shape fails at iOS 16.1", unpatched, 1,
         (f"FAIL iOS 16.1: {REQUEST} is 1, expected 0",))
    case("the 626 shape needs the patches", unpatched, 0,
         (f"needed: iOS 16.1 evaluates {REQUEST} to 1, expected 0",), None, "--needs-gate")

    # A tree that patches the request but keeps the tail still fails: the tail re-arms the macro at
    # every deployment target the clause above it excludes.
    kept_tail = REQUEST_PATCHED + PROTECTION_SPACE_CLAUSE + PROTECTION_SPACE_TAIL
    case("the tail restored after patching fails on 8 findings", kept_tail, 1,
         (f"FAIL {PROTECTION_SPACE}: a defining block keys it on PLATFORM(COCOA) alone:",), 8)
    case("the tail restored after patching needs the patch", kept_tail, 0,
         (f"needed: iOS 16.1 evaluates {PROTECTION_SPACE} to 1, expected 0",), None, "--needs-gate")

    # The tail alone is the whole defect for the protection-space half.
    case("the protection-space tail alone fails", PROTECTION_SPACE_TAIL, 1,
         (f"FAIL {PROTECTION_SPACE}: a defining block keys it on PLATFORM(COCOA) alone:",), 8,
         "--macro", "NSURLPROTECTIONSPACE")

    # --macro selects one half, so the other half does not decide the answer.
    case("--macro NSURLREQUEST ignores the protection-space tail", REQUEST_PATCHED + PROTECTION_SPACE_TAIL,
         0, (request_line, passed), 0, "--macro", "NSURLREQUEST")
    case("--macro NSURLREQUEST still fails the COCOA request block", REQUEST_PLATFORM_ONLY, 1,
         (f"FAIL iOS 16.1: {REQUEST} is 1, expected 0",), 8, "--macro", "NSURLREQUEST")

    # Neither macro present is the 18.3.1 shape and the shape of every tag before the wrappers. The
    # skip prints its own trailer, so a real pass and a skip stay distinguishable in the log.
    case("a tree with neither macro skips", NO_MACROS, 0,
         ("SKIP: ", f"never defines {REQUEST}", f"never defines {PROTECTION_SPACE}",
          "\nResult: PASS (skipped)"))
    case("a tree with neither macro skips under --macro NSURLREQUEST", NO_MACROS, 0,
         ("SKIP: ", f"never defines {REQUEST}", "\nResult: PASS (skipped)"),
         None, "--macro", "NSURLREQUEST")
    case("a half that has no block skips even when the other half passes",
         REQUEST_PATCHED, 0,
         (request_line, f"SKIP: ", f"never defines {PROTECTION_SPACE}", "\nResult: PASS (skipped)"))
    case("a tree with neither macro needs no patch", NO_MACROS, 3, ("not needed:",), None,
         "--needs-gate")

    # A missing header cannot be read, so it must not be mistaken for a skip.
    with tempfile.TemporaryDirectory(prefix="secure-coding-gate-test-") as directory:
        missing = Path(directory) / "missing" / "PlatformHave.h"
        check("a missing header fails closed", run(missing), 1, ("Error:",))
        check("a missing header fails the precheck closed", run(missing, "--needs-gate"), 1, ("Error:",))

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
