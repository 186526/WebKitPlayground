#!/usr/bin/env python3
"""Regression tests for scripts/check-passkit-deferred-payments-gate.py.

Every fixture writes its own PlatformHave.h, so nothing here reads a WebKit checkout. The cases pin
the two shapes the workflow has to tell apart, the answers each one has to give, and the blocks that
must be rejected because they leave an iOS arm open:

  * the 626 pre-patch block, which is #define HAVE_PASSKIT_DEFERRED_PAYMENTS 1 inside
    #if HAVE(PASSKIT_FRAMEWORK): plain mode fails and --needs-gate answers 0;
  * the patched block the patch writes, outside the framework block: plain mode passes and
    --needs-gate answers 3;
  * the same block still inside #if HAVE(PASSKIT_FRAMEWORK) with the gate written on the define
    line, which is the other legal way to write it and answers 3;
  * the 18.3.1 shape, which carries the same bare define eight lines higher: --needs-gate answers 0
    there too, because the patch applies to that tree;
  * a tree with no macro at all, which is a legitimate skip and answers 3;
  * a version test written as __IPHONE_OS_VERSION_MAX_ALLOWED, which answers 1 on every iOS case
    because it reads the SDK version rather than the target, so it is not a valid gate;
  * each single-arm mutation that adds the version term to one platform and not another, the
    reversed comparison, and the dropped macOS arm;
  * a missing header, which must fail closed rather than skip.

Usage: python3 scripts/test-check-passkit-deferred-payments-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-passkit-deferred-payments-gate.py"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

#if PLATFORM(IOS) || PLATFORM(MAC) || PLATFORM(VISION)
#define HAVE_PASSKIT_FRAMEWORK 1
#endif

"""

# The 626 pre-patch block, copied from Source/WTF/wtf/PlatformHave.h:669-681.
PRE_PATCH = PRELUDE + """\
#if HAVE(PASSKIT_FRAMEWORK)
#define HAVE_PASSKIT_PAYMENT_ORDER_DETAILS 1
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#define HAVE_PASSKIT_DEFAULT_SHIPPING_METHOD 1
#endif
"""

# The block patches/ios16-passkit-deferred-payment-gate.patch writes, without its comment.
PATCHED = PRELUDE + """\
#if HAVE(PASSKIT_FRAMEWORK)
#define HAVE_PASSKIT_PAYMENT_ORDER_DETAILS 1
#define HAVE_PASSKIT_DEFAULT_SHIPPING_METHOD 1
#endif

#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160400) || PLATFORM(VISION)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
"""

# A ref that gated the define line itself and left it inside the framework block.
GATED_INSIDE = PRELUDE + """\
#if HAVE(PASSKIT_FRAMEWORK)
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160400) || PLATFORM(VISION)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
#endif
"""

# The 18.3.1 shape: the same bare define, eight lines higher, and no HAVE_PASSKIT_APPLE_PAY_LATER
# version clause either. ..tmp183/wk183 answers this way.
SHAPE_183 = PRELUDE + """\
#if HAVE(PASSKIT_FRAMEWORK)
#define HAVE_PASSKIT_PAYMENT_ORDER_DETAILS 1
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#define HAVE_PASSKIT_DEFAULT_SHIPPING_METHOD 1
#endif
"""

# A tree older than the macro: Safari-16.6 has no such block, so there is nothing to gate.
NO_MACRO = PRELUDE + """\
#if PLATFORM(IOS) || PLATFORM(MAC)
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
            result.returncode == code and contains in (result.stdout + result.stderr),
            detail,
        )
        return
    check(label, result.returncode == code, detail)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="test-passkit-deferred-gate-") as tmp:
        root = Path(tmp)

        # The pre-patch shape is what the gate exists to catch. Plain mode must fail, and
        # --needs-gate must answer 0 so the workflow applies the patch.
        pre = write(root / "pre" / "tree", PRE_PATCH)
        expect(
            "pre-patch plain run fails",
            pre,
            1,
            contains="iOS 16.1: HAVE_PASSKIT_DEFERRED_PAYMENTS is 1, expected 0",
        )
        expect("pre-patch --needs-gate answers 0", pre, 0, "--needs-gate", contains="needed:")

        # --needs-patch is the same flag under the spelling the allowed-SPI checker uses.
        expect("pre-patch --needs-patch answers 0", pre, 0, "--needs-patch", contains="needed:")

        # The patched shape passes every case, and --needs-gate answers 3 so a second run skips.
        post = write(root / "post" / "tree", PATCHED)
        expect("patched plain run passes", post, 0, contains="Result: PASS")
        expect(
            "patched --needs-gate answers 3",
            post,
            3,
            "--needs-gate",
            contains="not needed: every deployment-target case",
        )

        # A ref whose gate already holds, written on the define line inside the framework block.
        inside = write(root / "inside" / "tree", GATED_INSIDE)
        expect("gated-inside plain run passes", inside, 0, contains="Result: PASS")
        expect("gated-inside --needs-gate answers 3", inside, 3, "--needs-gate")

        # The 18.3.1 tree: the bare define at a different line number. The patch applies there,
        # because the hunk is anchored on context that both trees carry, so the answer is 0.
        shape_183 = write(root / "183" / "tree", SHAPE_183)
        expect("18.3.1 shape --needs-gate answers 0", shape_183, 0, "--needs-gate")

        # The SDK-version spelling is what 18.3.1 uses for HAVE_PASSKIT_APPLE_PAY_LATER_AVAILABILITY.
        # It answers 1 on every iOS build, so it is not a gate on the deployment target.
        max_allowed = write(
            root / "max-allowed" / "tree",
            PRELUDE
            + """\
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MAX_ALLOWED >= 160400) || PLATFORM(VISION)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
""",
        )
        expect(
            "a __IPHONE_OS_VERSION_MAX_ALLOWED test is not accepted",
            max_allowed,
            0,
            "--needs-gate",
            contains="iOS 16.1: HAVE_PASSKIT_DEFERRED_PAYMENTS is 1, expected 0",
        )

        # Each of these keeps the macro on for a platform the SDK does not cover. Every one has to
        # be rejected, because the arm it leaves open is the arm that compiles the iOS 16.4 class.
        mutations = {
            "macOS arm keeps the version term, iOS arm drops it": """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 130000) || PLATFORM(IOS)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
""",
            "iOS arm keeps the version term, macOS arm drops it": """\
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160400)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
""",
            "version term on iOS is one version too low": """\
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160000) || PLATFORM(VISION)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
""",
            "version term on iOS is one version too high": """\
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) || PLATFORM(VISION)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
""",
            "comparison is reversed": """\
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED <= 160400) || PLATFORM(VISION)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
""",
            "arm is widened to IOS_FAMILY, so macCatalyst turns on": """\
#if PLATFORM(MAC) || (PLATFORM(IOS_FAMILY) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160400) || PLATFORM(VISION)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
""",
            "visionOS arm is dropped": """\
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160400)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
""",
        }
        for index, (label, block) in enumerate(mutations.items()):
            header = write(root / f"mutation-{index}" / "tree", PRELUDE + block)
            expect(f"rejects {label} (plain)", header, 1)
            expect(f"rejects {label} (--needs-gate)", header, 0, "--needs-gate")

        # A tree with no macro at all has nothing to gate. Plain mode must say SKIP and pass, and
        # --needs-gate must answer 3 so the workflow skips the patch instead of stopping on it.
        absent = write(root / "absent" / "tree", NO_MACRO)
        expect("a tree with no macro skips (plain)", absent, 0, contains="SKIP:")
        expect("a tree with no macro skips (--needs-gate)", absent, 3, "--needs-gate")

        # A define outside any #if cannot be graded by preprocessing. It is reported as an error
        # rather than as a pass, because the shape is not one this checker can answer for.
        bare = write(root / "bare" / "tree", PRELUDE + "#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1\n")
        expect("a define outside any #if fails closed", bare, 1, contains="outside any #if")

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
