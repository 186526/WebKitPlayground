#!/usr/bin/env python3
"""Require HAVE(NSURL_ENCODING_INVALID_CHARACTERS) to be off at an iOS 16 deployment target.

Source/WTF/wtf/PlatformHave.h defines that macro for every PLATFORM(COCOA) in the 626 tree, with no
deployment-target test, so Source/WebCore/platform/ios/PlatformPasteboardIOS.mm:455 compiles into the
build at IPHONEOS_DEPLOYMENT_TARGET=16.1:

  #if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
      RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get() encodingInvalidCharacters:NO]);
  #else
      RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get()]);
  #endif

The #if arm sends -[NSURL initWithString:encodingInvalidCharacters:], which tower readings from
2026-12-13 on iPad14,4 (Darwin 22.1.0, iOS 16.1), taken with ctypes against /usr/lib/libobjc.A.dylib,
report as absent: class_respondsToSelector: answers false for it and for
+[NSURL URLWithString:encodingInvalidCharacters:], while the control -[NSURL initWithString:] answers
true in the same run. The #else arm is a plain initializer 16.1 implements, and each tree already
carries one, so turning the macro off selects code the tree has rather than code this patch adds.

The 18.3.1 tree carries the missing clause: it keys the macro on __IPHONE_OS_VERSION_MIN_REQUIRED >=
170000 for the iOS-family platforms. patches/ios16-nsurl-encoding-invalid-characters-gate.patch
restores that clause in the 626 tree. This script checks two things, because either one alone leaves
a way for the 16.1 build to send the missing selector:

  - It evaluates the resulting #if block once per platform and deployment target, so a ref that
    rewrites the block, or a patch that stops applying, fails here.
  - It parses PlatformPasteboardIOS.mm and requires the #if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
    block to keep both arms: the #if arm sends an encodingInvalidCharacters: initializer and the
    #else arm sends one that does not. A consumer that lost its #else arm would have no initializer
    at all for the macro's off value, so a header that gates the macro correctly would be reported
    safe while the 16.1 build failed to compile the one arm it has. Both arms are checked by
    content rather than against a fixed expression, and the #else arm has to be non-empty and must
    not repeat that initializer, so either tree's 16.1 initializer satisfies the check.

The seam is the macro rather than the one send site: the send sits in a shared pasteboard helper, the
#else arm is the 16.1 shape, and the next pasteboard reader added upstream inherits the macro's
answer. A call-site respondsToSelector: test would have to be repeated at each new send.

Nothing outside the preprocessor interprets this macro: the compiler reads PlatformHave.h directly,
and the workflow passes no -DHAVE_... on the command line.

Usage:
  scripts/check-nsurl-encoding-invalid-characters-gate.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
    --pasteboard WebKit/Source/WebCore/platform/ios/PlatformPasteboardIOS.mm

  # exit 0: the macro is off below iOS 17 and on from 17.0 and the consumer keeps both arms, or the
  #         tree never defines the macro (SKIP)
  # exit 1: the macro is still unconditional for a platform below iOS 17, the block cannot be read,
  #         or the consumer lost the arm that matches the macro's value

A tree with no such block prints SKIP and exits 0: that is the shape of the pre-17.0 tags, where the
macro never existed and the send does not compile at all, so the patch cannot apply and the workflow
skips it. The consumer is checked on such a tree too, because a pasteboard file that lost its #else
arm cannot build there either.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_NSURL_ENCODING_INVALID_CHARACTERS"

# The macro as a consumer spells it: HAVE(NSURL_ENCODING_INVALID_CHARACTERS), without the HAVE_
# prefix the header uses.
HAVE_CALL = f"HAVE({MACRO.removeprefix('HAVE_')})"

# The selector fragment only the iOS 17 initializer carries. The #if arm must send it and the #else
# arm must not.
IOS17_INITIALIZER = "encodingInvalidCharacters:"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is supplied that the real build would not
# supply. iOS 16.1 is the deployment target this build ships, and 17.0 is the version NSURL gained
# the initializer. The other platforms hold the values the 18.3.1 clause gives them, so a patch that
# widens the clause to one of them fails here rather than on that platform later.
CASES: tuple[tuple[str, dict[str, str], str], ...] = (
    (
        "iOS 16.1",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
        },
        "0",
    ),
    (
        "iOS 16.7",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160700",
        },
        "0",
    ),
    (
        "iOS 17.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "1",
    ),
    (
        "macCatalyst 16.1",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
        },
        "0",
    ),
    (
        "macCatalyst 17.0",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "1",
    ),
    (
        "macOS 13",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "130000"},
        "0",
    ),
    (
        "macOS 14",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "140000"},
        "1",
    ),
    (
        "visionOS",
        {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"},
        "1",
    ),
    (
        "tvOS 16",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "160000",
        },
        "0",
    ),
    (
        "tvOS 17",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "1",
    ),
    (
        "watchOS 9",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "90000",
        },
        "0",
    ),
    (
        "watchOS 10",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "100000",
        },
        "1",
    ),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""


def find_clang() -> str:
    """Resolve clang, preferring Xcode's copy on macOS."""
    if shutil.which("xcrun"):
        found = subprocess.run(
            ["xcrun", "--find", "clang"], capture_output=True, text=True, check=False
        )
        candidate = found.stdout.strip()
        if found.returncode == 0 and candidate:
            return candidate
    resolved = shutil.which("clang")
    if not resolved:
        raise SystemExit("Error: clang not found in PATH")
    return resolved


def extract_block(header: Path) -> str | None:
    """Return the #if/#endif block that defines MACRO, or None when the header has no such macro.

    Anchored on the #define rather than on a fixed condition, so a ref that rewrites the condition,
    or a patch that rewords it, still yields the block the compiler would read. None is a legitimate
    answer: the tags before Safari-17.0 never define this macro, which is why the patch cannot apply
    there and the workflow skips it.
    """
    lines = header.read_text(encoding="utf-8").splitlines()
    defines = [n for n, line in enumerate(lines) if line.strip().startswith(f"#define {MACRO} ")]
    if not defines:
        return None
    define = defines[0]
    start = define
    while start >= 0 and not lines[start].lstrip().startswith("#if"):
        start -= 1
    end = define
    while end < len(lines) and not lines[end].lstrip().startswith("#endif"):
        end += 1
    if start < 0 or end >= len(lines):
        raise SystemExit(f"Error: could not find the #if/#endif block around {MACRO} in {header}")
    return "\n".join(lines[start : end + 1]) + "\n"


def evaluate_block(block: str, defines: dict[str, str], work: Path, clang: str) -> tuple[str, str]:
    """Preprocess the block under `defines` and return the macro's value and clang's diagnostics."""
    source = work / "probe.cpp"
    # The #define line is kept and a marker is emitted after it, so the marker only exists when the
    # block's own condition held. A trailing #ifndef writes 0 for the other arm.
    source.write_text(
        PROLOGUE
        + block.replace(f"#define {MACRO} 1", f"#define {MACRO} 1\nH1_VALUE 1", 1)
        + f"#ifndef {MACRO}\nH1_VALUE 0\n#endif\n",
        encoding="utf-8",
    )
    args = [clang, "-E", "-P", "-x", "c++", str(source)]
    args += [f"-D{name}={value}" for name, value in defines.items()]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return "", result.stderr.strip() or f"clang exited {result.returncode}"
    for line in result.stdout.splitlines():
        if line.startswith("H1_VALUE "):
            return line.split()[1], result.stderr.strip()
    return "", "clang produced no H1_VALUE line"


def consumer_arms(text: str) -> tuple[str, str] | None:
    """Return the #if-arm and #else-arm bodies of the consumer's macro block, or None when absent.

    None means the consumer does not reference the macro, which is a skip rather than a failure: a
    tag that never defines the macro also never selects between the two initializers.
    """
    lines = text.splitlines()
    start = next(
        (
            n
            for n, line in enumerate(lines)
            if re.match(rf"^[ \t]*#[ \t]*if\b.*{re.escape(HAVE_CALL)}", line)
        ),
        None,
    )
    if start is None:
        return None
    endif = next(
        (n for n in range(start + 1, len(lines)) if re.match(r"^[ \t]*#[ \t]*endif\b", lines[n])),
        None,
    )
    if endif is None:
        raise SystemExit(f"Error: the #if around {MACRO} in the consumer has no matching #endif")
    else_at = next(
        (n for n in range(start + 1, endif) if re.match(r"^[ \t]*#[ \t]*else\b", lines[n])),
        None,
    )
    if else_at is None:
        return "\n".join(lines[start + 1 : endif]), ""
    return "\n".join(lines[start + 1 : else_at]), "\n".join(lines[else_at + 1 : endif])


def check_consumer(pasteboard: Path, failures: list[str], notes: list[str]) -> None:
    """Require the consumer to keep both arms, with the iOS 17 initializer in the #if arm alone."""
    arms = consumer_arms(pasteboard.read_text(encoding="utf-8"))
    if arms is None:
        notes.append(f"{pasteboard} never selects on {HAVE_CALL}")
        return
    if_block, else_block = arms
    if IOS17_INITIALIZER not in if_block:
        failures.append(
            f"{pasteboard}: the #if arm does not send an {IOS17_INITIALIZER} initializer"
        )
    if not else_block.strip():
        failures.append(
            f"{pasteboard}: the #else arm is gone, so a 16.1 build has no initializer "
            f"for the macro's off value"
        )
        return
    if IOS17_INITIALIZER in else_block:
        failures.append(f"{pasteboard}: the #else arm repeats the {IOS17_INITIALIZER} initializer")
        return
    notes.append(f"{pasteboard}: both arms present, the #else arm drops {IOS17_INITIALIZER}")


def needs_gate(header: Path, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.
    """
    block = extract_block(header)
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
        return NOT_NEEDED
    with tempfile.TemporaryDirectory(prefix="nsurl-encoding-gate-") as tmp:
        work = Path(tmp)
        for label, defines, expected in CASES:
            value, diagnostics = evaluate_block(block, defines, work, clang)
            if not value:
                print(f"cannot tell: {label} could not be evaluated ({diagnostics})")
                return CANNOT_TELL
            if value != expected:
                print(f"needed: {label} evaluates {MACRO} to {value}, expected {expected}")
                return NEEDED
    print("not needed: every deployment-target case already answers the way iOS 17 asks")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off at an iOS 16 deployment target and on from iOS 17.0."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--pasteboard",
        type=Path,
        required=True,
        help="PlatformPasteboardIOS.mm, the file whose #if/#else arms the macro selects",
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        raise SystemExit(f"Error: {args.platform_have} not found")
    if not args.pasteboard.is_file():
        raise SystemExit(f"Error: {args.pasteboard} not found")

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, clang)

    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        failures: list[str] = []
        notes: list[str] = []
        check_consumer(args.pasteboard, failures, notes)
        for note in notes:
            print(f"ok   {note}")
        for failure in failures:
            print(f"FAIL {failure}")
        if failures:
            print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
            return 1
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures = []
    with tempfile.TemporaryDirectory(prefix="nsurl-encoding-gate-") as tmp:
        work = Path(tmp)
        for label, defines, expected in CASES:
            value, diagnostics = evaluate_block(block, defines, work, clang)
            if not value:
                failures.append(f"{label}: could not evaluate the block ({diagnostics})")
                print(f"FAIL {label}: {diagnostics}")
                continue
            if value != expected:
                failures.append(f"{label}: {MACRO} is {value}, expected {expected}")
                print(f"FAIL {label}: {MACRO} is {value}, expected {expected}")
            else:
                print(f"ok   {label}: {MACRO} is {value}")

    notes = []
    consumer_failures: list[str] = []
    check_consumer(args.pasteboard, consumer_failures, notes)
    for note in notes:
        print(f"ok   {note}")
    for failure in consumer_failures:
        print(f"FAIL {failure}")
    failures += consumer_failures

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
