#!/usr/bin/env python3
"""Regression tests for scripts/check-avaudioapplication-gate.py.

Every fixture writes its own PlatformHave.h, so nothing here reads a WebKit checkout. The cases pin
the answers that decide whether a 16.1 build compiles the three AVAudioApplication references, and
the shapes that must be rejected because they leave one platform arm open:

  * the 626 pre-patch block, `#if PLATFORM(MAC) || PLATFORM(IOS)`, which answers 1 at iOS 16.1;
  * the patched block, which answers 0 at 16.1 and 1 at 17.0;
  * each single-arm mutation that adds the version term to one platform and not the other;
  * the narrowing that drops `PLATFORM(MAC)` and so turns the macro off for every macOS target;
  * the reversed comparison, which turns the macro on below the threshold and off at it;
  * the widened `PLATFORM(IOS_FAMILY)` arm, which turns on macCatalyst, watchOS and tvOS;
  * the `#ifdef` spelling of the whole block, which is the other legal way to write it;
  * a header with no macro at all, which is the 18.3.1 shape and must skip;
  * a missing header, which must fail closed rather than skip.

Usage: python3 scripts/test-check-avaudioapplication-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-avaudioapplication-gate.py"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The 626 pre-patch block, copied from Source/WTF/wtf/PlatformHave.h:1298-1300.
PRE_PATCH = PRELUDE + """\
#if PLATFORM(MAC) || PLATFORM(IOS)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
"""

# The block patches/ios16-avaudioapplication-deployment-gate.patch writes, without its comment.
PATCHED = PRELUDE + """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
"""

# A tree newer than 18.3.1 would carry: no macro anywhere. .tmp183/wk183 answers this way.
NO_MACRO = PRELUDE + """\
#if PLATFORM(MAC) || PLATFORM(IOS)
#define HAVE_SOME_OTHER_MACRO 1
#endif
"""

failures: list[str] = []


def run(header: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--platform-have", str(header), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def check(label: str, condition: bool, detail: str) -> None:
    if condition:
        print(f"ok   {label}")
        return
    failures.append(label)
    print(f"FAIL {label}: {detail}")


def write(root: Path, text: str) -> Path:
    header = root / "Source/WTF/wtf/PlatformHave.h"
    header.parent.mkdir(parents=True)
    header.write_text(text, encoding="utf-8")
    return header


def expect(label: str, header: Path, code: int, *arguments: str, contains: str = "") -> None:
    result = run(header, *arguments)
    detail = f"exit {result.returncode}, wanted {code}\n{result.stdout}{result.stderr}"
    if contains:
        detail += f"\nwanted {contains!r} in the output"
        check(
            label,
            result.returncode == code and contains in result.stdout,
            detail,
        )
        return
    check(label, result.returncode == code, detail)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="test-avaudioapplication-gate-") as tmp:
        root = Path(tmp)

        # The pre-patch shape is what the gate exists to catch. Plain mode must fail, and
        # --needs-gate must answer 0 so the workflow applies the patch.
        pre = write(root / "pre" / "tree", PRE_PATCH)
        expect("pre-patch plain run fails", pre, 1, contains="HAVE_AVAUDIOAPPLICATION is 1, expected 0")
        expect("pre-patch --needs-gate answers 0", pre, 0, "--needs-gate", contains="needed:")

        # The patched shape passes every case, and --needs-gate answers 3 so a second run skips.
        post = write(root / "post" / "tree", PATCHED)
        expect("patched plain run passes", post, 0, contains="Result: PASS")
        expect("patched --needs-gate answers 3", post, 3, "--needs-gate", contains="not needed:")

        # Each of these keeps the macro on for a platform the SDK does not cover. Every one has to
        # be rejected, because the arm it leaves open is the arm that compiles the iOS 17 references.
        mutations = {
            "macOS arm keeps the version term, iOS arm drops it": """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) || PLATFORM(IOS)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
            "iOS arm keeps the version term, macOS arm drops it": """\
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
            "version term on iOS is one version too low": """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
            "version term on iOS is one version too high": """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
            "comparison is reversed": """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED <= 140000) \\
    || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED <= 170000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
            "macOS arm is dropped, so every macOS target loses the macro": """\
#if (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
            "arm is widened to IOS_FAMILY, so macCatalyst and tvOS turn on": """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || (PLATFORM(IOS_FAMILY) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
            "macOS threshold is one version too low": """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 130000) \\
    || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
        }
        for index, (label, block) in enumerate(mutations.items()):
            header = write(root / f"mutation-{index}" / "tree", PRELUDE + block)
            expect(f"rejects {label} (plain)", header, 1)
            expect(f"rejects {label} (--needs-gate)", header, 0, "--needs-gate")

        # The #ifdef spelling is the other legal shape and must pass the same way. A header that
        # already guards the macro with !defined keeps it: the block text is what gets preprocessed.
        guarded = write(
            root / "guarded" / "tree",
            PRELUDE
            + """\
#if !defined(HAVE_AVAUDIOAPPLICATION) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000))
#define HAVE_AVAUDIOAPPLICATION 1
#endif
""",
        )
        expect("accepts the !defined spelling", guarded, 0, contains="Result: PASS")

        # The 18.3.1 shape: no macro at all. Plain mode must say SKIP and pass, and --needs-gate
        # must answer 3 so the workflow skips the patch instead of stopping on it.
        absent = write(root / "absent" / "tree", NO_MACRO)
        expect("a tree with no macro skips (plain)", absent, 0, contains="SKIP:")
        expect("a tree with no macro skips (--needs-gate)", absent, 3, "--needs-gate")

        # A missing header cannot be read, so it must not be mistaken for either a skip or a pass.
        missing = root / "missing" / "PlatformHave.h"
        expect("a missing header fails closed (plain)", missing, 1)
        expect("a missing header fails closed (--needs-gate)", missing, 1, "--needs-gate")

    if failures:
        print(f"\n{len(failures)} failure(s)")
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
