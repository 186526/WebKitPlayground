#!/usr/bin/env python3
"""Require the two UITextItem delegate methods to be compiled out below iOS 17.0, with a link path left.

Source/WebKit/UIProcess/Cocoa/_WKWarningView.mm:526-540 in the 626 tree declares two UITextViewDelegate
methods whose parameter and return types are iOS 17.0:

    :526  - (UIAction *)textView:primaryActionForTextItem:defaultAction:            UITextItem
    :528      textItem.contentType == UITextItemContentTypeLink                     UITextItemContentType
    :534  - (UITextItemMenuConfiguration *)textView:menuConfigurationForTextItem:   UITextItemMenu...

The declarations carry no API_AVAILABLE, and upstream has none either, so the file only compiles
upstream because upstream's deployment target is not 16.1. CI run 49726369746 stopped `Build` on
exactly these four sites, clang from Xcode 27.2 targeting arm64e-apple-ios16.1:

    :526:73  error: 'UITextItem' is only available on iOS 17.0 or newer [-Werror,-Wunguarded-availability-new]
    :528:33  error: 'UITextItemContentTypeLink' is only available on iOS 17.0 or newer
    :534:4   error: 'UITextItemMenuConfiguration' is only available on iOS 17.0 or newer
    :534:96  error: 'UITextItem' is only available on iOS 17.0 or newer

A respondsToSelector: test cannot fix this, which is what separates it from
ios16-uikit-scrollbar-color-spi-deployment-gate.patch: the errors are on the type reference in a
declaration, not on a message send, so the fix has to be a preprocessor test.

The reason the test is a gate with an #else arm rather than a plain gate is that the mobile arm has
no other link delegate. `grep` for shouldInteractWith in the 626 file returns only the macOS
clickedOnLink:atIndex: at :508; the mobile delegate methods are these two plus didMoveToWindow. Both
methods are optional in UITextViewDelegate, so removing them compiles, but then nothing calls
-clickedOnLink: (:569), and that method is the only resolver for the two sentinels the safe-browsing
warning attaches to its links -- visitUnsafeWebsiteSentinel() at :574 and confirmMalwareSentinel() at
:577 -- which BrowsingWarningCocoa.mm:176 and :188 are the only two places to attach, and which
return ContinueUnsafeLoad::Yes. HAVE_SAFE_BROWSING is on for every iOS build with no
deployment-target term (PlatformHave.h:480-482), so a 16.1 build shows those links. UITextView would
then try to open the sentinel URL itself and the user could not get past the warning. The 18.3.1 tree
solves the same problem with -textView:shouldInteractWithURL:inRange:interaction: at :529-535; this
patch restores that method under an inverse test, so each target keeps a link path.

So this checker requires three things, and the second is what a gate-only patch would fail:

  * the two UITextItem methods are compiled out at iOS 16.1 and compiled in at iOS 17.0;
  * -textView:shouldInteractWithURL:inRange:interaction: is compiled in at 16.1 and out at 17.0, so
    the two arms never compile together and the old method never comes back at 17.0;
  * -clickedOnLink: is outside every deployment-target test, since both arms call it and it is plain
    iOS 9-era API.

The gate is spelled with a term per platform rather than one bare version test, because
UITextItem exists on watchOS, tvOS and visionOS at their own versions and those SDKs are not what this
build lowers to 16.1. Naming them keeps the methods compiled wherever they compile today.

Usage:
  scripts/check-uitextitem-warning-view-gate.py --source WebKit/Source/WebKit/UIProcess/Cocoa/_WKWarningView.mm

  # exit 0: the three assertions hold at every configuration, or the file has no UITextItem method at
  #         all (SKIP -- the 18.3.1 tree, which carries the fallback and needs nothing)
  # exit 1: an assertion fails, or the file cannot be read or preprocessed

  scripts/check-uitextitem-warning-view-gate.py --needs-gate --source ...

  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read; the workflow stops the run on this code rather than reading it
  #         as a skip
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

# The three names the 16.1 SDK does not declare at all. The guard has to keep all three out of a 16.1
# build, so each is asserted separately rather than through one representative.
IOS_17_NAMES = ("UITextItem", "UITextItemContentTypeLink", "UITextItemMenuConfiguration")

# The two method signatures, and the fallback the 18.3.1 tree carries. Matched as plain text because
# they are what the compiler reads: a signature compiled in names its parameter types.
PRIMARY_ACTION = "primaryActionForTextItem:"
MENU_CONFIGURATION = "menuConfigurationForTextItem:"
FALLBACK = "shouldInteractWithURL:"
CLICKED_ON_LINK = "- (void)clickedOnLink:"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

DIRECTIVE = re.compile(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b")
MARKER = "H1_REACHES_"

# A platform is reached the way PlatformLegacy.h defines it: on when its WTF_PLATFORM_ macro is
# defined and non-zero. AvailabilityInternal.h defines __IPHONE_OS_VERSION_MIN_REQUIRED as 90000 on
# watchOS and tvOS, so those configurations supply it too rather than leaving the identifier undefined
# inside the guard: the point is to test the guard as the real build would preprocess it.
PROLOGUE = """\
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
"""

IOS_16_1 = {
    "WTF_PLATFORM_IOS": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
}
IOS_17_0 = {
    "WTF_PLATFORM_IOS": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
}
MACCATALYST_16_1 = {
    "WTF_PLATFORM_MACCATALYST": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
}
MACCATALYST_17_0 = {
    "WTF_PLATFORM_MACCATALYST": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
}
WATCHOS_9_0 = {
    "WTF_PLATFORM_WATCHOS": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "__IPHONE_OS_VERSION_MIN_REQUIRED": "90000",
}
TVOS_16_1 = {
    "WTF_PLATFORM_APPLETV": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "__IPHONE_OS_VERSION_MIN_REQUIRED": "90000",
}
VISION = {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1"}

CONFIGURATIONS = (
    ("iOS 16.1", IOS_16_1),
    ("iOS 17.0", IOS_17_0),
    ("macCatalyst 16.1", MACCATALYST_16_1),
    ("macCatalyst 17.0", MACCATALYST_17_0),
    ("watchOS 9.0", WATCHOS_9_0),
    ("tvOS 16.1", TVOS_16_1),
    ("visionOS", VISION),
)


def find_clang() -> str:
    """Resolve clang, preferring Xcode's copy on macOS."""
    if shutil.which("xcrun"):
        found = subprocess.run(
            ["xcrun", "--find", "clang"], capture_output=True, text=True, check=False
        )
        if found.returncode == 0 and found.stdout.strip():
            return found.stdout.strip()
    resolved = shutil.which("clang")
    if not resolved:
        raise SystemExit("Error: clang not found in PATH and xcrun could not locate it")
    return resolved


def strip_comments(lines: list[str]) -> list[str]:
    """Blank out // and /* */ comments while keeping one output line per input line.

    The patch explains the four errors in a comment above the guard, so every one of the three names
    appears there as well as in code. Matching the comments would report the explanation as a use, and
    line numbers have to stay equal to the file's for the report to name anything.
    """
    output: list[str] = []
    in_block = False
    for line in lines:
        kept: list[str] = []
        index = 0
        while index < len(line):
            if in_block:
                end = line.find("*/", index)
                if end < 0:
                    index = len(line)
                    break
                in_block = False
                index = end + 2
                continue
            if line.startswith("/*", index):
                in_block = True
                index += 2
                continue
            if line.startswith("//", index):
                break
            kept.append(line[index])
            index += 1
        output.append("".join(kept))
    return output


def read_lines(path: Path) -> list[str]:
    """Return the file's comment-free lines, exiting 1 with its name when it cannot be read."""
    try:
        return strip_comments(path.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError as error:
        print(f"FAIL: cannot read {path}: {error.strerror or error}", file=sys.stderr)
        raise SystemExit(1) from error


def preprocess(clang: str, text: str, defines: dict[str, str], work: Path) -> str:
    """Preprocess `text` under `defines` and return the output."""
    path = work / "probe.c"
    try:
        path.write_text(PROLOGUE + text, encoding="utf-8")
    except OSError as error:
        raise SystemExit(f"Error: cannot write {path}: {error.strerror or error}") from error
    arguments = [clang, "-E", "-P", "-x", "c", str(path)]
    arguments += [f"-D{name}={value}" for name, value in defines.items()]
    result = subprocess.run(arguments, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"Error: clang could not preprocess a probe ({result.stderr.strip()})")
    return result.stdout


def reaches(clang: str, lines: list[str], defines: dict[str, str], work: Path) -> set[int]:
    """Return the 1-based line numbers clang's preprocessor keeps under `defines`.

    Every code line becomes a numbered marker and every directive passes through verbatim, so the
    probe keeps the file's real nesting and only the conditions are decided by `defines`. A directive
    wrapped onto the next line with a backslash passes that line through too, or clang would read half
    a condition. Preprocessing does not parse C, so markers that would be syntax errors are fine.
    """
    probe: list[str] = []
    continuing = False
    for number, text in enumerate(lines, 1):
        if continuing or DIRECTIVE.match(text):
            probe.append(text)
            continuing = text.rstrip().endswith("\\")
            continue
        probe.append(f"{MARKER}{number}")
    kept: set[int] = set()
    for token in preprocess(clang, "\n".join(probe) + "\n", defines, work).split():
        if token.startswith(MARKER):
            kept.add(int(token[len(MARKER):]))
    return kept


def uses(lines: list[str], needle: str) -> list[int]:
    """Return the line numbers whose code contains `needle`."""
    return [number for number, text in enumerate(lines, 1) if needle in text]


def identifier_uses(lines: list[str], name: str) -> list[int]:
    """Return the line numbers whose code names `name` as a whole identifier.

    A plain substring test would also match UITextItemInteraction, which is iOS 10 and appears in the
    deprecated delegate's signature -- the very method the 16.1 arm compiles -- so the match has to
    stop at an identifier boundary.
    """
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])")
    return [number for number, text in enumerate(lines, 1) if pattern.search(text)]


def describe(lines: list[str], number: int) -> str:
    """Name the line, so a failure points at a place a reader can open."""
    return f"line {number}: {lines[number - 1].strip()}"


def frames(lines: list[str]) -> list[list[str]]:
    """Return the open `#if` conditions at each line, in file order."""
    stack: list[str] = []
    open_frames: list[list[str]] = []
    continuing = False
    for text in lines:
        if continuing:
            open_frames.append(list(stack))
            continuing = text.rstrip().endswith("\\")
            continue
        directive = DIRECTIVE.match(text)
        if directive is None:
            open_frames.append(list(stack))
            continue
        keyword = directive.group(1)
        if keyword in ("if", "ifdef", "ifndef"):
            stack.append(text.strip())
        elif keyword in ("elif",):
            if stack:
                stack[-1] = text.strip()
        elif keyword in ("else",):
            if stack:
                stack[-1] = f"#{keyword} of {stack[-1]}"
        elif keyword == "endif":
            if stack:
                stack.pop()
        open_frames.append(list(stack))
        continuing = text.rstrip().endswith("\\")
    return open_frames


def check(lines: list[str], clang: str, work: Path) -> tuple[list[str], list[str]]:
    """Return (failures, notes) for the patched file."""
    failures: list[str] = []
    reachable = {label: reaches(clang, lines, defines, work) for label, defines in CONFIGURATIONS}

    def kept(configuration: str, needle: str) -> list[int]:
        return [number for number in uses(lines, needle) if number in reachable[configuration]]

    ios_17_sites = sorted({number for name in IOS_17_NAMES for number in identifier_uses(lines, name)})
    primary = uses(lines, PRIMARY_ACTION)
    menu = uses(lines, MENU_CONFIGURATION)
    fallback = uses(lines, FALLBACK)
    clicked = uses(lines, CLICKED_ON_LINK)

    # The 16.1 preprocessing must keep none of the three names, whichever method names it.
    for configuration in ("iOS 16.1", "macCatalyst 16.1"):
        for number in ios_17_sites:
            if number in reachable[configuration]:
                failures.append(
                    f"an iOS 17 UITextItem name is compiled into the {configuration} build: "
                    f"{describe(lines, number)}; the 16.1 SDK does not declare it, so the "
                    f"declaration is a -Wunguarded-availability-new error"
                )

    # The 17.0 preprocessing must keep both methods, or the patch dropped code upstream still uses.
    for configuration in ("iOS 17.0", "macCatalyst 17.0"):
        for needle, numbers in ((PRIMARY_ACTION, primary), (MENU_CONFIGURATION, menu)):
            if numbers and not any(number in reachable[configuration] for number in numbers):
                failures.append(
                    f"{needle} is compiled out at {configuration}: "
                    f"{describe(lines, numbers[0])}; the gate is meant to select between the two "
                    f"arms, not to remove the method"
                )
    for number in primary:
        if number not in reachable["iOS 17.0"]:
            failures.append(
                f"primaryActionForTextItem: is compiled out at iOS 17.0: {describe(lines, number)}"
            )

    # The three non-iOS UIKit platforms keep the answer upstream gives them: their SDKs are not what
    # this build lowers to 16.1, so a bare version test would silently compile out methods they have
    # today. watchOS carries __IPHONE_OS_VERSION_MIN_REQUIRED as 90000, so a bare test fails there
    # rather than being skipped, and that is the configuration this assertion turns on. The menu
    # method is checked on tvOS and visionOS only: watchOS compiles it out upstream through its own
    # inner #if, so its absence there is not a regression.
    for configuration in ("watchOS 9.0", "tvOS 16.1", "visionOS"):
        if primary and not any(number in reachable[configuration] for number in primary):
            failures.append(
                f"{PRIMARY_ACTION} is compiled out at {configuration}: "
                f"{describe(lines, primary[0])}; the gate tests the iOS deployment target, so it has "
                f"to name the platforms that are not iOS or the method disappears from them"
            )
    for configuration in ("tvOS 16.1", "visionOS"):
        if menu and not any(number in reachable[configuration] for number in menu):
            failures.append(
                f"{MENU_CONFIGURATION} is compiled out at {configuration}: "
                f"{describe(lines, menu[0])}; the gate tests the iOS deployment target, so it has to "
                f"name the platforms that are not iOS or the method disappears from them"
            )

    # The fallback has to be the arm the 16.1 build gets, and it must not also compile at 17.0.
    if not fallback:
        failures.append(
            "no -textView:shouldInteractWithURL:inRange:interaction: method exists, so the 16.1 arm "
            "would have no delegate that calls -clickedOnLink: and the safe-browsing links would "
            "reach UITextView's default handling instead of ContinueUnsafeLoad"
        )
    else:
        for configuration in ("iOS 16.1", "macCatalyst 16.1"):
            if not any(number in reachable[configuration] for number in fallback):
                failures.append(
                    f"shouldInteractWithURL: is compiled out at {configuration}: "
                    f"{describe(lines, fallback[0])}; the 16.1 arm would then have no link delegate "
                    f"at all"
                )
        for number in fallback:
            if number in reachable["iOS 17.0"]:
                failures.append(
                    f"shouldInteractWithURL: is also compiled at iOS 17.0: "
                    f"{describe(lines, number)}; the two arms have to be exclusive"
                )

    # The method both arms call must be outside every deployment-target test.
    if not clicked:
        failures.append("no -clickedOnLink: method exists, so neither arm can resolve a link")
    else:
        open_frames = frames(lines)
        for number in clicked:
            if open_frames[number - 1]:
                failures.append(
                    f"-clickedOnLink: sits under a conditional: {describe(lines, number)}; both arms "
                    f"call it, so it has to be compiled for every target"
                )

    notes = []
    for label, _ in CONFIGURATIONS:
        kept_primary = any(number in reachable[label] for number in primary)
        kept_fallback = any(number in reachable[label] for number in fallback)
        arm = "primaryActionForTextItem:" if kept_primary else (
            "shouldInteractWithURL:" if kept_fallback else "no link delegate"
        )
        notes.append(f"{label} compiles {arm}")
    return failures, notes


def verdict(lines: list[str]) -> str:
    """Return the tree's shape: 'patched', 'unpatched' or 'absent'.

    The selector names alone would not decide this. clang reports these four errors on the parameter
    and return types in the declaration, not on the selector, so a ref that kept the iOS 17 names
    under a reworded selector would read as 'absent' and the plain run would skip the file it is
    meant to judge. Any of the three names with neither selector is 'unpatched' for that reason.

    The names are matched on identifier boundaries: UITextItemInteraction is iOS 10 and appears in
    the 18.3.1 fallback's own signature, so a substring test would mark every 18.3.1 tree unpatched
    and break the skip that tree is meant to get.
    """
    names = [number for name in IOS_17_NAMES for number in identifier_uses(lines, name)]
    if names and not (uses(lines, PRIMARY_ACTION) or uses(lines, MENU_CONFIGURATION)):
        return "unpatched"
    if uses(lines, PRIMARY_ACTION) or uses(lines, MENU_CONFIGURATION):
        return "patched" if uses(lines, FALLBACK) else "unpatched"
    return "absent"


def needs_gate(source: Path, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the compile stops.
    """
    lines = read_lines(source)
    shape = verdict(lines)
    if shape == "absent":
        print(f"not needed: {source} declares no {PRIMARY_ACTION} method")
        return NOT_NEEDED
    if shape == "patched":
        with tempfile.TemporaryDirectory(prefix="uitextitem-gate-") as tmp:
            failures, _ = check(lines, clang, Path(tmp))
        if failures:
            for failure in failures:
                print(f"needed: {failure}")
            return NEEDED
        print("not needed: the 16.1 arm keeps the deprecated link delegate and the 17.0 arm keeps "
              "both UITextItem methods")
        return NOT_NEEDED
    if uses(lines, PRIMARY_ACTION) or uses(lines, MENU_CONFIGURATION):
        print(f"needed: {source} declares {PRIMARY_ACTION} with no deployment-target test and no "
              f"{FALLBACK} arm")
    else:
        sites = sorted({number for name in IOS_17_NAMES for number in identifier_uses(lines, name)})
        named = ", ".join(describe(lines, number) for number in sites[:3])
        print(f"needed: {source} names the iOS 17 types with no deployment-target test: {named}")
    return NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require the two UITextItem delegate methods to be compiled out below iOS 17.0 and the "
            "deprecated link delegate to take their place there."
        )
    )
    parser.add_argument(
        "--source",
        type=Path,
        required=True,
        help="_WKWarningView.mm, the file the gate edits",
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.source.is_file():
        print(f"FAIL: {args.source} does not exist, so the gate cannot be checked", file=sys.stderr)
        return 1

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.source, clang)

    lines = read_lines(args.source)
    shape = verdict(lines)
    if shape == "absent":
        # The 18.3.1 tree: no UITextItem method to gate, and the deprecated delegate already there.
        # The patch cannot apply and the workflow skips it, so a skip is the whole answer.
        print(f"SKIP: {args.source} declares no {PRIMARY_ACTION} method, so it needs no gate")
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {args.source}")
    with tempfile.TemporaryDirectory(prefix="uitextitem-gate-") as tmp:
        failures, notes = check(lines, clang, Path(tmp))
    for note in notes:
        print(f"   {note}")
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("ok   the 16.1 arm compiles shouldInteractWithURL: and no UITextItem name, the 17.0 arm "
          "compiles both UITextItem methods and not the deprecated delegate")
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
