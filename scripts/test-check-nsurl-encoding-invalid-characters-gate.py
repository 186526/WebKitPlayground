#!/usr/bin/env python3
"""Regression tests for scripts/check-nsurl-encoding-invalid-characters-gate.py.

Every fixture writes its own PlatformHave.h and PlatformPasteboardIOS.mm, so nothing here reads a
WebKit checkout. The checker answers two questions, and the cases pin both:

  * the header block patches/ios16-nsurl-encoding-invalid-characters-gate.patch writes answers 0 at
    iOS 16.1 and 1 at iOS 17.0, and --needs-gate answers 3;
  * the 626 `#if PLATFORM(COCOA)` block answers 1 at 16.1, which is the arm that sends the iOS 17
    initializer;
  * the consumer keeps both arms, with the encodingInvalidCharacters: initializer in the #if arm only.
    A lost #else arm, an empty one, or an #else arm repeating the initializer each fail on the arm
    that matches the macro's off value, and an #if arm that stopped sending the initializer fails too.

The consumer is also checked on a tree that never defines the macro, because a pasteboard file that
lost its #else arm cannot build there either.

Usage: python3 scripts/test-check-nsurl-encoding-invalid-characters-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-nsurl-encoding-invalid-characters-gate.py"
MACRO = "HAVE_NSURL_ENCODING_INVALID_CHARACTERS"
CONSUMER = "WebKit/Source/WebCore/platform/ios/PlatformPasteboardIOS.mm"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The block the patch writes, comment aside.
PATCHED = PRELUDE + """\
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || PLATFORM(VISION) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_NSURL_ENCODING_INVALID_CHARACTERS 1
#endif
"""

# The 626 shape: every Cocoa platform, no deployment-target term.
PLATFORM_ONLY = PRELUDE + """\
#if PLATFORM(COCOA)
#define HAVE_NSURL_ENCODING_INVALID_CHARACTERS 1
#endif
"""

# The pre-17.0 shape: the macro never existed, so the patch cannot apply.
NO_MACRO = PRELUDE + """\
#if PLATFORM(COCOA)
#define HAVE_UI_PASTE_CONFIGURATION 1
#endif
"""

# The two arms PlatformPasteboardIOS.mm:455-459 carries, byte for byte from the patch's context.
CONSUMER_BOTH = """\
#if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get() encodingInvalidCharacters:NO]);
#else
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get()]);
#endif
"""

CONSUMER_NO_ELSE = """\
#if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get() encodingInvalidCharacters:NO]);
#endif
"""

CONSUMER_EMPTY_ELSE = """\
#if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get() encodingInvalidCharacters:NO]);
#else
#endif
"""

CONSUMER_REPEATS = """\
#if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get() encodingInvalidCharacters:NO]);
#else
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get() encodingInvalidCharacters:NO]);
#endif
"""

CONSUMER_IF_ARM_PLAIN = """\
#if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get()]);
#else
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get()]);
#endif
"""

# A consumer that does not reference the macro at all: the shape of a tag that never selects.
CONSUMER_NO_MACRO = """\
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get()]);
"""

failures: list[str] = []


def write_tree(root: Path, header: str, consumer: str) -> tuple[Path, Path]:
    platform_have = root / "Source/WTF/wtf/PlatformHave.h"
    platform_have.parent.mkdir(parents=True)
    platform_have.write_text(header, encoding="utf-8")
    pasteboard = root / "Source" / CONSUMER
    pasteboard.parent.mkdir(parents=True)
    pasteboard.write_text(consumer, encoding="utf-8")
    return platform_have, pasteboard


def run(platform_have: Path, pasteboard: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--platform-have",
            str(platform_have),
            "--pasteboard",
            str(pasteboard),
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
    with tempfile.TemporaryDirectory(prefix="nsurl-encoding-gate-test-") as directory:
        platform_have, pasteboard = write_tree(Path(directory), header, consumer)
        check(label, run(platform_have, pasteboard, *arguments), expected_status, expected, absent)


def main() -> int:
    # The patched shape: the two deployment targets this gate turns on, and the pass line.
    case("the patched block answers 0 at iOS 16.1", PATCHED, CONSUMER_BOTH, 0,
         "ok   iOS 16.1: HAVE_NSURL_ENCODING_INVALID_CHARACTERS is 0")
    case("the patched block answers 1 at iOS 17.0", PATCHED, CONSUMER_BOTH, 0,
         "ok   iOS 17.0: HAVE_NSURL_ENCODING_INVALID_CHARACTERS is 1")
    case("the patched block passes", PATCHED, CONSUMER_BOTH, 0,
         ("both arms present, the #else arm drops encodingInvalidCharacters:", "Result: PASS"))
    case("the patched block needs no patch", PATCHED, CONSUMER_BOTH, 3, "not needed:",
         None, "--needs-gate")

    # The 626 shape answers 1 at 16.1, so the #if arm that sends the iOS 17 initializer compiles.
    case("the PLATFORM(COCOA) block fails at iOS 16.1", PLATFORM_ONLY, CONSUMER_BOTH, 1,
         "FAIL iOS 16.1: HAVE_NSURL_ENCODING_INVALID_CHARACTERS is 1, expected 0")
    case("the PLATFORM(COCOA) block needs the patch", PLATFORM_ONLY, CONSUMER_BOTH, 0,
         "needed: iOS 16.1 evaluates HAVE_NSURL_ENCODING_INVALID_CHARACTERS to 1, expected 0",
         None, "--needs-gate")

    # The consumer's four mutations, each on the patched header so the header cases stay green.
    case("a lost #else arm fails", PATCHED, CONSUMER_NO_ELSE, 1,
         "the #else arm is gone, so a 16.1 build has no initializer for the macro's off value")
    case("an empty #else arm fails", PATCHED, CONSUMER_EMPTY_ELSE, 1,
         "the #else arm is gone, so a 16.1 build has no initializer for the macro's off value")
    case("an #else arm repeating the iOS 17 initializer fails", PATCHED, CONSUMER_REPEATS, 1,
         "the #else arm repeats the encodingInvalidCharacters: initializer")
    case("an #if arm without the iOS 17 initializer fails", PATCHED, CONSUMER_IF_ARM_PLAIN, 1,
         "the #if arm does not send an encodingInvalidCharacters: initializer")

    # On a tree that never defines the macro the header skips, but the consumer is still checked.
    case("a tree with no macro skips", NO_MACRO, CONSUMER_BOTH, 0,
         ("SKIP: ", "never defines HAVE_NSURL_ENCODING_INVALID_CHARACTERS", "Result: PASS (skipped)"))
    case("a tree with no macro needs no patch", NO_MACRO, CONSUMER_BOTH, 3, "not needed:",
         None, "--needs-gate")
    case("a lost #else arm fails in a tree with no macro", NO_MACRO, CONSUMER_NO_ELSE, 1,
         ("SKIP: ",
          "the #else arm is gone, so a 16.1 build has no initializer for the macro's off value"))
    case("a consumer with no macro reference is noted", NO_MACRO, CONSUMER_NO_MACRO, 0,
         "never selects on HAVE(NSURL_ENCODING_INVALID_CHARACTERS)")

    # A missing input cannot be answered, so each path must fail closed on its own name.
    with tempfile.TemporaryDirectory(prefix="nsurl-encoding-gate-test-") as directory:
        platform_have, pasteboard = write_tree(Path(directory), PATCHED, CONSUMER_BOTH)
        missing_header = Path(directory) / "missing" / "PlatformHave.h"
        missing_pasteboard = Path(directory) / "missing" / "PlatformPasteboardIOS.mm"
        check("a missing header fails closed", run(missing_header, pasteboard), 1,
              "Error: " + str(missing_header) + " not found")
        check("a missing pasteboard fails closed", run(platform_have, missing_pasteboard), 1,
              "Error: " + str(missing_pasteboard) + " not found")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
