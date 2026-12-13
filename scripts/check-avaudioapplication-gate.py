#!/usr/bin/env python3
"""Require HAVE_AVAUDIOAPPLICATION to stay off below iOS 17.0, where AVFAudio exports no AVAudioApplication.

Source/WTF/wtf/PlatformHave.h:1298-1300 in the 626 tree defines the macro for every iOS build with no
deployment-target test:

    #if PLATFORM(MAC) || PLATFORM(IOS)
    #define HAVE_AVAUDIOAPPLICATION 1
    #endif

Three things sit behind it, all in Source/WebCore/platform/mediastream/cocoa/CoreAudioCaptureUnit.mm:

  * :85 reads PAL::getAVAudioApplicationClassSingleton() and sends +sharedInstance to the result.
  * :117 passes AVAudioApplicationInputMuteStateChangeNotification to
    -[NSNotificationCenter addObserver:selector:name:object:].
  * :73 reads AVAudioApplicationMuteStateKey from a notification's userInfo.
  * :247 calls getSharedAVAudioApplication() and sends -setInputMuted:error: to the result.

The three references are iOS 17.0 and macOS 14.0 API. WebKitLibraries/SDKDBs/iphoneos/AVFAudio.partial.sdkdb
records "introduced": "17" for the class and for both constants, and the AVAudioApplication header
Apple ships declares every one of them API_AVAILABLE(ios(17.0), macos(14.0)). The 18.3.1 tree at
.tmp183/wk183 has no HAVE_AVAUDIOAPPLICATION, no AVFAudioSoftLink.mm, no AVFAudioSoftLink.h and no
CoreAudioCaptureUnit.mm at all, so the whole mechanism is newer than 18.3.1 and there is no upstream
shape to copy.

Measured 2026-12-13 on iPad14,4 at mobile@192.168.2.135 (Darwin 22.1.0, iOS 16.1) with
/var/jb/usr/bin/python3 and ctypes against /System/Library/Frameworks/AVFAudio.framework/AVFAudio:

  AVAudioApplication class                                        objc_getClass NULL
  _AVAudioApplicationInputMuteStateChangeNotification             dlsym NULL
  _AVAudioApplicationMuteStateKey                                 dlsym NULL
  AVAudioSessionRouteChangeNotification                           dlsym non-NULL  positive control
  AVAudioSessionInterruptionNotification                          dlsym non-NULL  positive control

The version is 17.0, not 16.x. Three independent local sources agree: the SDKDB records
"introduced": "17"; the shipped AVAudioApplication header spells ios(17.0); and the device has none
of the three symbols while it does have the AVAudioSession siblings that share the framework. The
18.3.1 tree's silence bounds the other side. macOS is 14.0 on the same evidence, and the macOS arm
is versioned to match even though every macOS build in this tree targets 15.0 or later, so its
answer does not change.

patches/ios16-avaudioapplication-deployment-gate.patch rewrites the block as

  #if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
      || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)

which leaves macCatalyst, watchOS, tvOS and visionOS out exactly as the original did. The block
never carried a !defined(...) guard upstream, so this checker does not require one; it accepts
either spelling when a ref supplies it.

Usage:
  scripts/check-avaudioapplication-gate.py --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: every deployment-target case answers the way iOS 17.0 asks, or the tree never defines
  #         the macro (SKIP)
  # exit 1: a case disagrees, the block cannot be read, or PlatformHave.h is missing

  scripts/check-avaudioapplication-gate.py --needs-gate --platform-have ...
  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read
  # exit 3: nothing to do, so the workflow may skip the patch
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_AVAUDIOAPPLICATION"
THRESHOLD_IOS = "170000"
THRESHOLD_MACOS = "140000"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is supplied that the real build would not
# supply. PLATFORM(IOS) excludes macCatalyst, watchOS, tvOS and visionOS, which is why those arms
# answer 0 before and after the patch: the cases pin that the patch does not widen the macro.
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
        "iOS 16.6",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160600",
        },
        "0",
    ),
    (
        "iOS 17.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": THRESHOLD_IOS,
        },
        "1",
    ),
    (
        "iOS 18.4",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "180400",
        },
        "1",
    ),
    (
        "macCatalyst 17.0",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": THRESHOLD_IOS,
        },
        "0",
    ),
    (
        "macOS 13.0",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "130000"},
        "0",
    ),
    (
        "macOS 14.0",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": THRESHOLD_MACOS},
        "1",
    ),
    (
        "macOS 15.0",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000"},
        "1",
    ),
    (
        "watchOS 10.0",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "100000",
        },
        "0",
    ),
    (
        "tvOS 17.0",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "0",
    ),
    (
        "visionOS 1.0",
        {
            "WTF_PLATFORM_VISION": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__VISION_OS_VERSION_MIN_REQUIRED": "10000",
        },
        "0",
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


def blank_comments(text: str) -> str:
    """Replace comment characters with spaces, keeping offsets and newlines unchanged.

    The patch's comment block sits directly above the #if and names the macro, and a ref may also
    carry a // note inside the block. Blanking rather than removing keeps every line number this
    script prints equal to the file's.
    """
    characters = list(text)
    index = 0
    while index < len(text):
        character = text[index]
        if character in "\"'":
            index += 1
            while index < len(text):
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == character:
                    index += 1
                    break
                if text[index] == "\n":
                    break
                index += 1
            continue
        if character == "/" and index + 1 < len(text) and text[index + 1] == "/":
            while index < len(text) and text[index] != "\n":
                characters[index] = " "
                index += 1
            continue
        if character == "/" and index + 1 < len(text) and text[index + 1] == "*":
            characters[index] = " "
            characters[index + 1] = " "
            index += 2
            while index < len(text):
                if text[index] == "*" and index + 1 < len(text) and text[index + 1] == "/":
                    characters[index] = " "
                    characters[index + 1] = " "
                    index += 2
                    break
                if text[index] != "\n":
                    characters[index] = " "
                index += 1
            continue
        index += 1
    return "".join(characters)


def if_condition(lines: list[str], start: int) -> str:
    """Fold the #if at `start` and its backslash continuations into one line."""
    parts: list[str] = []
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.endswith("\\"):
            parts.append(stripped[:-1])
            continue
        parts.append(stripped)
        break
    return " ".join(parts)


def extract_block(header: Path) -> str | None:
    """Return the #if/#endif block that defines MACRO, or None when the header has no such macro.

    Anchored on the #define rather than on a fixed condition, so a ref that rewrites the condition,
    or a patch that rewords it, still yields the block the compiler would read. None is a legitimate
    answer: the 18.3.1 tree never defines this macro, which is why the patch cannot apply there and
    the workflow skips it.

    `#ifdef MACRO` and `#if !defined(MACRO) && ...` are both accepted. The 626 block is a bare
    `#if PLATFORM(...)`, so no guard is required; a ref that supplies one keeps it because the block
    text is what gets preprocessed.
    """
    text = blank_comments(header.read_text(encoding="utf-8"))
    lines = text.splitlines()
    defines = [
        n
        for n, line in enumerate(lines)
        if re.match(rf"^[ \t]*#[ \t]*define[ \t]+{MACRO}\b", line)
    ]
    if not defines:
        return None
    define = defines[0]
    start = define
    while start >= 0 and not re.match(r"^[ \t]*#[ \t]*(if|ifdef|ifndef)\b", lines[start]):
        start -= 1
    end = start
    depth = 0
    while end < len(lines):
        if re.match(r"^[ \t]*#[ \t]*(if|ifdef|ifndef)\b", lines[end]):
            depth += 1
        elif re.match(r"^[ \t]*#[ \t]*endif\b", lines[end]):
            depth -= 1
            if depth == 0:
                break
        end += 1
    if start < 0 or end >= len(lines):
        raise SystemExit(f"Error: could not find the #if/#endif block around {MACRO} in {header}")
    return "\n".join(lines[start : end + 1]) + "\n"


def evaluate_block(block: str, defines: dict[str, str], work: Path, clang: str) -> tuple[str, str]:
    """Preprocess the block under `defines` and return the macro's value and clang's diagnostics."""
    source = work / "probe.cpp"
    # The #define line is kept and a marker is emitted after it, so the marker only exists when the
    # block's own condition held. A trailing #ifndef writes 0 for the other arm.
    marker = re.sub(
        rf"(^[ \t]*#[ \t]*define[ \t]+{MACRO}[ \t]+1[^\n]*\n)",
        rf"\1H1_VALUE 1\n",
        block,
        count=1,
        flags=re.MULTILINE,
    )
    source.write_text(
        PROLOGUE + marker + f"#ifndef {MACRO}\nH1_VALUE 0\n#endif\n",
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


def compare_cases(block: str, clang: str, work: Path) -> tuple[list[str], list[str]]:
    """Return (failures, passes) for every case, comparing the block's value with the table."""
    failures: list[str] = []
    passes: list[str] = []
    for label, defines, expected in CASES:
        value, diagnostics = evaluate_block(block, defines, work, clang)
        if not value:
            failures.append(f"{label}: could not evaluate the block ({diagnostics})")
        elif value != expected:
            failures.append(f"{label}: {MACRO} is {value}, expected {expected}")
        else:
            passes.append(f"{label}: {MACRO} is {value}")
    return failures, passes


def case_defines(label: str) -> dict[str, str]:
    for case_label, defines, _ in CASES:
        if case_label == label:
            return defines
    raise SystemExit(f"Error: no {label} case in the table")


def needs_gate(header: Path, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device rejects the wrong macro.
    """
    block = extract_block(header)
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
        return NOT_NEEDED
    with tempfile.TemporaryDirectory(prefix="avaudioapplication-gate-") as tmp:
        failures, _ = compare_cases(block, clang, Path(tmp))
    if failures:
        for failure in failures:
            print(f"needed: {failure}")
        return NEEDED
    print("not needed: every deployment-target case already answers the way iOS 17.0 asks")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off below iOS 17.0, where AVFAudio exports neither the class "
            "nor either of the two mute constants."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        print(f"Error: {args.platform_have} not found", file=sys.stderr)
        return CANNOT_TELL

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, clang)

    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="avaudioapplication-gate-") as tmp:
        case_failures, passes = compare_cases(block, clang, Path(tmp))
        failures.extend(case_failures)
        for failure in case_failures:
            print(f"FAIL {failure}")
        for passed in passes:
            print(f"ok   {passed}")

    if failures:
        sys.stdout.flush()
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
