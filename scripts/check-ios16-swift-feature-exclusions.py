#!/usr/bin/env python3
"""Require the Swift sources that cannot compile at iOS 16.1 to be switched off.

The device deb is built with IPHONEOS_DEPLOYMENT_TARGET=16.1 against the SDK the job selects.
Swift files in the WebKit target reference types that the SDK annotates above that target, and
Swift evaluates such an annotation against the deployment target, so each reference is a hard error.
Run 49226264239 recorded seven of them in three files that a build setting can switch off:

  Source/WebKit/Shared/API/APIArray.swift:28:15, :31:35, :37:20
      'API.Object'/'API.VectorRefPtrAPIObject'/'API.RefPtrAPIObject' is only available in iOS 16.4.0
  Source/WebKit/Platform/IPC/MessageCheck.swift:71, :83, :93
      'IPC.Connection' is only available in iOS 16.4.0
  Source/WebKit/UIProcess/API/Swift/WebPage.swift:93:2
      'Observable()' is only available in iOS 17.0

(build.log of run 49226264239, step "Build", exit 65.)

Run 49403564801 recorded eleven more in three further files that no build setting reaches:
WKStageModeOrbitSimulator.swift guards on `#if canImport(SwiftUI)`, so zeroing ENABLE_SWIFTUI leaves
it compiling, and WKWebsiteDataStore+SwiftOverlay.swift and WebPageProxy.swift carry no feature macro
at all. Those three are the patch this script reads; the paragraphs below describe the setting.

Each file of the first class already carries a feature guard of its own, so the exclusion is a build
setting rather than a patch: the Build step passes

    GCC_PREPROCESSOR_DEFINITIONS='$(inherited) ENABLE_SWIFTUI=0 ENABLE_BACK_FORWARD_LIST_SWIFT=0'

That setting reaches Swift through Source/WTF/Scripts/generate-platform-args, which clang-preprocesses
wtf/Platform.h with the same -D list and writes one -Dname into
platform-enabled-swift-args.<arch>.resp for every HAVE_/USE_/ENABLE_/WTF_PLATFORM/ASSERT_ name that
comes out truthy. A macro that is 0 is simply absent from that file, so `#if ENABLE_SWIFTUI` reads
false in Swift. The C++ side reads the same -D through `ENABLE(F)` in Source/WTF/wtf/PlatformEnable.h,
so both languages see one switch.

This script checks all four, on the files, on the workflow and on the patch:

  * the workflow's Tools/Scripts/build-webkit --ios-device invocation still passes both macros as 0,
    still passes $(inherited), and still drops neither one;
  * every tracked file that this tree holds still carries a guard naming its macro, that guard is
    the arm which is true only while the macro is 1, and it still encloses the whole file — a ref
    that removes the guard, renames it to another macro, moves code out of it, inverts it to
    `#if !MACRO`/`#ifndef MACRO`, or moves code into an `#else` arm makes the setting stale, which
    is a failure rather than a silent no-op. Polarity matters because the inverted forms are the
    arms that compile once the macro is 0, so a presence-only test would bless exactly the state
    the setting exists to prevent;
  * with --platform-enable, each macro is still defined only behind `#if !defined(MACRO)`, which is
    what lets a -D on the command line override the header's default at all;
  * the patch that carries the second class is still wired: patches/ios16-swift-availability-at-16.1
    .patch appends both excludable files to WK_EXCLUDED_SWIFT_IN_FILE_NAMES_ inside the assignment,
    annotates both WebPageProxy declarations in WebPageProxy.swift, and records why the two macros
    cannot reach WKStageModeOrbitSimulator.swift.

A tree that holds none of the three files the setting switches off (the 16.x tags) needs neither
flag, so it prints SKIP and answers 0. A tree that holds some of them is judged on the ones it
holds. The patch is read as text, so it runs against a checkout of this repository rather than
against the tree it edits, and it is judged even when the tree skips: the run fetches that tree
afterwards, so a skip does not mean the patch is unused.

Usage:
  scripts/check-ios16-swift-feature-exclusions.py \\
    --repository . \\
    --workflow .github/workflows/build-webkit.yml \\
    --source-root WebKit/Source \\
    --platform-enable WebKit/Source/WTF/wtf/PlatformEnableCocoa.h \\
    --platform-enable WebKit/Source/WTF/wtf/PlatformEnable.h

Regression tests write their own fixtures and need no checkout:
  python3 scripts/test-check-ios16-swift-feature-exclusions.py
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# The setting the Build step has to carry, and the two macros it has to zero.
SETTING = "GCC_PREPROCESSOR_DEFINITIONS"
SWIFTUI = "ENABLE_SWIFTUI"
BACK_FORWARD = "ENABLE_BACK_FORWARD_LIST_SWIFT"
EXCLUDED = (SWIFTUI, BACK_FORWARD)

# The one patch that carries the second class of failure. Run 49403564801 recorded eleven errors in
# three further Swift files, and none of the two macros above governs them: WKStageModeOrbitSimulator
# .swift guards on `#if canImport(SwiftUI)` rather than on `ENABLE(SWIFTUI)`, so zeroing the macro
# leaves the file compiling, and the other two files carry no feature macro at all. That patch
# therefore adds the two excludable files to the target's exclusion list on the iPhone SDKs alone and
# annotates the two extensions in the third, which has to keep compiling for the configurations where
# its members are live.
#
# The scope is what keeps the other platforms building: the value feeds EXCLUDED_SOURCE_FILE_NAMES
# on every platform in SUPPORTED_PLATFORMS and two of those platforms have live uses for the files:
# macosx ships the Swift spelling of the `proxyConfigurations` property in
# WKWebsiteDataStore+SwiftOverlay.swift, and on xros canImport(SwiftUI) is true, so the arm under
# `#if` at :27 compiles — `@implementation` at :39, which references UnitCurve at :36, the symbol
# build.log:165764 reports as only available in iOS 17.0 or newer. Both names therefore sit behind
# `[sdk=iphone*]`, which is iphoneos and iphonesimulator alone, in a variable of their own that
# leaves the original list untouched. No xros or visionOS build was measured; xros was left alone as
# a precaution.
PATCH = "ios16-swift-availability-at-16.1.patch"
EXCLUDED_FILES = (
    "Shared/Model/WKStageModeOrbitSimulator.swift",
    "UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift",
)
# The variable the patch adds, the suffix that scopes it to the iPhone SDKs, and the aggregate line
# the patch extends so the two names reach EXCLUDED_SOURCE_FILE_NAMES. The variable is empty on every
# other SDK, which is what leaves the macosx and xros builds alone.
SCOPED = "WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY"
SDK_SCOPE = "[sdk=iphone*]"
AGGREGATE = "WK_EXCLUDED_SWIFT_IN_FILE_NAMES"
ANNOTATED = "UIProcess/WebPageProxy.swift"
ANNOTATION = "@available(iOS 16.4, *)"

# The API each file needs above the shipped deployment target, so a failure names the diagnostic
# rather than only the file.
AVAILABILITY = {
    SWIFTUI: "the Observation module and @Observable are iOS 17.0",
    BACK_FORWARD: "the API.Object, API.RefPtrAPIObject and IPC.Connection types they wrap are iOS 16.4.0",
}


@dataclass(frozen=True)
class Tracked:
    """One Swift file that cannot compile at 16.1, the macro that guards it, and its error sites."""

    path: str
    macro: str
    sites: str


TRACKED = (
    Tracked("Source/WebKit/Shared/API/APIArray.swift", BACK_FORWARD, "APIArray.swift:28:15, :31:35, :37:20"),
    Tracked("Source/WebKit/Platform/IPC/MessageCheck.swift", BACK_FORWARD,
            "MessageCheck.swift:71, :83, :93"),
    Tracked("Source/WebKit/UIProcess/API/Swift/WebPage.swift", SWIFTUI, "WebPage.swift:93:2"),
)

DIRECTIVE = re.compile(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b")
DEFINE = re.compile(r"\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)\b")


@dataclass(frozen=True)
class Frame:
    """One open conditional level: the guard that opened it and the arm this line sits in."""

    guard: str              # the #if/#ifdef/#ifndef directive that opened the level
    branch: str             # the keyword of the arm holding this line
    condition: str | None   # that arm's own condition; None for #else


def strip_comments(lines: list[str]) -> list[str]:
    """Blank out // and /* */ comments while keeping one output line per input line.

    The three files describe their own guards in prose, so the macro names appear in comments as
    well as in directives; matching them there would report an explanation as a guard.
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


def conditional_frames(lines: list[str]) -> list[list[Frame]]:
    """Return the open conditionals at each line, in file order.

    `#elif` and `#else` replace the arm at their own level rather than opening a new one, so each
    frame carries the text of the arm a line sits in, not only the `#if` that opened the level:
    code in an `#else` arm is compiled exactly when the guard is false, so the arm is what decides
    whether the line is excluded.
    """
    frames: list[list[Frame]] = []
    stack: list[Frame] = []
    continuation = False
    for text in lines:
        stripped = text.strip()
        if continuation:
            frames.append(list(stack))
            continuation = stripped.endswith("\\")
            continue
        directive = DIRECTIVE.match(text)
        if directive is not None:
            keyword = directive.group(1)
            if keyword in ("if", "ifdef", "ifndef"):
                condition = stripped[directive.end():].strip()
                stack.append(Frame(stripped, keyword, condition))
            elif keyword in ("elif", "else"):
                if not stack:
                    raise ValueError(f"#{keyword} with no open #if: {stripped}")
                parent = stack.pop()
                condition = None if keyword == "else" else stripped[directive.end():].strip()
                stack.append(Frame(parent.guard, keyword, condition))
            else:
                if not stack:
                    raise ValueError(f"#endif with no open #if: {stripped}")
                stack.pop()
            frames.append(list(stack))
            continuation = stripped.endswith("\\")
            continue
        frames.append(list(stack))
    if stack:
        raise ValueError(f"{len(stack)} unterminated #if block(s), last is: {stack[-1].guard}")
    return frames


def occurrences(condition: str, macro: str) -> list[bool]:
    """Return one flag per mention of `macro`: True when it sits under an odd number of `!`.

    A scan rather than a pattern, because a `!` negates a whole parenthesised group as well as a
    bare name, and `defined(MACRO)` counts as a mention of `MACRO`: `!(ENABLE_X)` and
    `!defined(ENABLE_X)` both compile the arm when the macro is 0, so both have to be seen.
    """
    negations: list[bool] = [False]
    pending = False
    found: list[bool] = []
    index = 0
    while index < len(condition):
        character = condition[index]
        if character == "!":
            pending = not pending
            index += 1
        elif character == "(":
            negations.append(negations[-1] ^ pending)
            pending = False
            index += 1
        elif character == ")":
            if len(negations) > 1:
                negations.pop()
            pending = False
            index += 1
        elif character.isalnum() or character == "_":
            end = index
            while end < len(condition) and (condition[end].isalnum() or condition[end] == "_"):
                end += 1
            word = condition[index:end]
            index = end
            if word == "defined":
                continue  # its argument is the name that mentions the macro
            if word == macro:
                found.append(negations[-1] ^ pending)
            pending = False
        else:
            if character not in " \t":
                pending = False
            index += 1
    return found


def switches_off(frame: Frame, macro: str) -> bool:
    """Whether this arm is the guard that drops the file once `macro` is 0.

    Only a plain `#if` arm that names the macro in positive polarity qualifies: `#if MACRO`,
    `#if defined(MACRO)`, their parenthesised spellings, and a disjunction or conjunction built from
    them, which is how the tree spells MessageCheck.swift's guard. `#ifdef` is true even when the
    macro is 0, so it excludes nothing; `#ifndef` and every `#else`/`#elif` arm are the arms that
    compile once the macro is 0, and a `!` anywhere above a mention (`#if !MACRO`,
    `#if !(MACRO)`, `#if !defined(MACRO)`) inverts it the same way.
    """
    if frame.branch != "if" or frame.condition is None:
        return False
    found = occurrences(frame.condition, macro)
    return bool(found) and not any(found)


def guard_report(path: Path, macro: str) -> tuple[list[str], list[str]]:
    """Return (failures, notes) for one file's guard."""
    raw = path.read_text(encoding="utf-8").splitlines()
    lines = strip_comments(raw)
    frames = conditional_frames(lines)

    # The guard has to be the arm that is true only while the macro is 1. A directive that merely
    # mentions the macro in another polarity (`#if !MACRO`, `#ifndef MACRO`) is reported as the wrong
    # polarity rather than allowed to stand in for the guard.
    mentions = [
        (number, matched.group(1), text[matched.end():].strip())
        for number, text in enumerate(lines, 1)
        if (matched := DIRECTIVE.match(text)) is not None
        and occurrences(text[matched.end():], macro)
    ]
    # Directives are not code: an `#endif` sits outside the arm it closes by construction.
    code = [
        number
        for number, text in enumerate(lines, 1)
        if text.strip() and DIRECTIVE.match(text) is None
    ]
    if not mentions:
        return (
            [f"{path} carries no #if naming {macro}, so the exclusion no longer removes anything "
             f"from the 16.1 build; {macro} guards the file that raises {AVAILABILITY[macro]}"],
            [],
        )

    number, keyword, condition = mentions[0]
    guard = lines[number - 1].strip()
    if not switches_off(Frame(guard, keyword, condition), macro):
        return (
            [f"{path}:{number} opens the {macro} guard as `{guard}`, which is not the arm that "
             f"drops the file while {macro} is 0; the code compiles into the 16.1 build instead, "
             f"and {AVAILABILITY[macro]}"],
            [],
        )

    failures = []
    # Code outside the positive arm is compiled when the macro is 0: above the guard, or inside its
    # #else. Either way the file still raises its availability errors while the build step claims to
    # exclude it.
    outside = [
        line
        for line in code
        if not any(switches_off(level, macro) for level in frames[line - 1])
    ]
    if outside:
        failures.append(
            f"{path}: line {outside[0]} is not in the {guard} arm, so the file is compiled "
            f"regardless of {macro}; {AVAILABILITY[macro]}"
        )
    note = f"{path} is guarded by {guard} at line {number}"
    return failures, [note]


def invocation(workflow: Path) -> tuple[list[str], list[str]]:
    """Return (failures, notes) for the workflow's GCC_PREPROCESSOR_DEFINITIONS setting.

    The Arguments are read from the Tools/Scripts/build-webkit --ios-device invocation only, joined
    along its backslash continuations, so a setting added to some other command cannot satisfy this.
    """
    lines = workflow.read_text(encoding="utf-8").splitlines()
    start = next(
        (
            number
            for number, text in enumerate(lines, 1)
            if re.search(r"Tools/Scripts/build-webkit\b", text) and "--ios-device" in text
        ),
        None,
    )
    if start is None:
        return (
            [f"{workflow} calls no Tools/Scripts/build-webkit --ios-device, so the setting that "
             f"excludes these Swift sources is not where this check looks for it"],
            [],
        )
    block: list[str] = []
    for text in lines[start - 1:]:
        block.append(text)
        if not text.rstrip().endswith("\\"):
            break
    joined = " ".join(text.rstrip().rstrip("\\") for text in block)
    match = re.search(rf"(?<![\w]){SETTING}=(?:'([^']*)'|\"([^\"]*)\"|(\S+))", joined)
    if match is None:
        return (
            [f"the Tools/Scripts/build-webkit --ios-device invocation at {workflow}:{start} passes no "
             f"{SETTING}, so {SWIFTUI} and {BACK_FORWARD} keep the header defaults and the three "
             f"Swift files compile at 16.1"],
            [],
        )
    value = next(group for group in match.groups() if group is not None)
    failures = []
    # $(inherited) carries the defaults from WebKit.xcconfig and BaseTarget.xcconfig; a bare
    # assignment would replace them with these two entries.
    if "$(inherited)" not in value:
        failures.append(
            f"{SETTING} is {value!r}, which drops $(inherited); the defaults from "
            f"WebKit.xcconfig and BaseTarget.xcconfig would be replaced rather than extended"
        )
    for macro in EXCLUDED:
        if not re.search(rf"(?<![\w]){re.escape(macro)}=0(?![\w])", value):
            failures.append(
                f"{SETTING} does not pass {macro}=0 ({value!r}), so the guard that excludes "
                f"{AVAILABILITY[macro]} is still true at IPHONEOS_DEPLOYMENT_TARGET=16.1"
            )
    return failures, [f"{workflow}:{start} passes {SETTING}={value}"]


def patch_report(repository: Path) -> tuple[list[str], list[str]]:
    """Return (failures, notes) for the one patch that carries the second class of failure.

    The patch is read as text rather than applied, because this repository does not hold the tree it
    edits: the 626 checkout is fetched at run time. What the text has to show is that both channels
    are still wired — the two excludable files reaching the target's exclusion list through a
    `[sdk=iphone*]`-scoped variable that the aggregate line names, and the annotation in front of
    each of the two extensions — so a patch edited to drop one of them fails here in a second
    instead of after a 90-minute build.
    """
    path = repository / "patches" / PATCH
    if not path.is_file():
        return (
            [f"patches/{PATCH} is absent, so nothing excludes WKStageModeOrbitSimulator.swift or "
             f"WKWebsiteDataStore+SwiftOverlay.swift from the 16.1 build; the two macros "
             f"{SWIFTUI}=0 and {BACK_FORWARD}=0 do not govern either file, and run 49403564801's "
             f"Build step failed on their eleven references"],
            [],
        )
    text = path.read_text(encoding="utf-8")
    failures: list[str] = []
    # A comment recording WHY the two macros cannot reach these files, so a later reader does not
    # re-derive the answer from the guard styles. `canImport(SwiftUI)` is the fact that makes
    # ENABLE_SWIFTUI=0 the wrong lever, so its absence is the finding rather than a missing word.
    if "canImport(SwiftUI)" not in text:
        failures.append(
            f"patches/{PATCH} carries no comment saying WKStageModeOrbitSimulator.swift guards on "
            f"canImport(SwiftUI) rather than on ENABLE(SWIFTUI), which is the reason {SWIFTUI}=0 "
            f"cannot switch the file off"
        )
    # The exclusion has to be scoped, and the scope has to be the one the tree's own conditional
    # syntax reads. Three separate mistakes are worth separate messages: an unqualified append (the
    # names reach every platform in SUPPORTED_PLATFORMS), a scoped assignment the aggregate line does
    # not reference (the names reach no platform at all), and a name missing from the scoped value.
    lines = text.splitlines()
    scoped_prefix = f"+{SCOPED}{SDK_SCOPE} = "
    scoped = next((line for line in lines if line.startswith(scoped_prefix)), None)
    if scoped is None:
        failures.append(
            f"patches/{PATCH} carries no `{SCOPED}{SDK_SCOPE} = ` line, so the exclusion is either "
            f"absent or unqualified; unqualified it also drops WKWebsiteDataStore+SwiftOverlay.swift "
            f"on macosx, where its proxyConfigurations is the Swift spelling of a shipped macOS 14.0 "
            f"property, and WKStageModeOrbitSimulator.swift on xros, where canImport(SwiftUI) is true "
            f"so the arm at :39 with its UnitCurve reference at :36 compiles"
        )
    else:
        value = scoped[len(scoped_prefix):].split(";")[0]
        for name in EXCLUDED_FILES:
            if name not in value:
                failures.append(
                    f"patches/{PATCH} leaves {name} out of the {SCOPED}{SDK_SCOPE} value, so that "
                    f"file keeps compiling at 16.1 and its availability errors stop the Build step"
                )
    # A scoped variable is only read where the line that feeds EXCLUDED_SOURCE_FILE_NAMES names it.
    aggregate_prefix = f"+{AGGREGATE} = "
    aggregate = next((line for line in lines if line.startswith(aggregate_prefix)), None)
    if aggregate is not None and f"$({SCOPED})" not in aggregate:
        failures.append(
            f"patches/{PATCH} rewrites {AGGREGATE} without naming $({SCOPED}), so the two files stay "
            f"in the build at 16.1 even though the scoped assignment holds them"
        )
    # The unqualified list keeps the files compiling on every platform, so a name left there is a
    # failure however the scoped assignment reads. `+WK_EXCLUDED_SWIFT_IN_FILE_NAMES_ = ` with the
    # trailing underscore and space is the unqualified assignment; the scoped variable's name starts
    # with the same characters and is told apart by the ` = ` that follows.
    unqualified_prefix = "+WK_EXCLUDED_SWIFT_IN_FILE_NAMES_ = "
    unqualified = [line for line in lines if line.startswith(unqualified_prefix)]
    for name in EXCLUDED_FILES:
        if any(name in line[len(unqualified_prefix):].split(";")[0] for line in unqualified):
            failures.append(
                f"patches/{PATCH} also puts {name} on the unqualified "
                f"WK_EXCLUDED_SWIFT_IN_FILE_NAMES_ line, which every platform in "
                f"SUPPORTED_PLATFORMS reads, so the scoping is undone by its own neighbour"
            )
    # Every declaration whose type path starts `WebKit.WebPageProxy` needs its own annotation:
    # Swift evaluates the type's availability at each enclosing declaration, and both sites raised
    # the run's error — the nested `SelectWithGestureCompletionHandler` extension names the parent
    # type in its path, and the diagnostic's column points into that path. The extension lines
    # themselves are context in the diff, so the pairing is what decides: a `+@available` line whose
    # next line is not such an extension annotates something else, and an extension that no
    # `+@available` line precedes keeps raising its error.
    hunk = [line for line in text.splitlines()
            if line[:1] in (" ", "+", "-") and not line.startswith(("+++", "---"))]
    annotations = 0
    for index, line in enumerate(hunk[:-1]):
        if not line.startswith("+") or line[1:].strip() != ANNOTATION:
            continue
        if hunk[index + 1][1:].lstrip().startswith("extension WebKit.WebPageProxy"):
            annotations += 1
    if annotations != 2:
        failures.append(
            f"patches/{PATCH} puts {ANNOTATION!r} in front of {annotations} declaration(s) whose "
            f"type path starts WebKit.WebPageProxy in {ANNOTATED}, so the site this count misses "
            f"still raises 'WebPageProxy is only available in iOS 16.4.0 or newer'"
        )
    return failures, [
        f"patches/{PATCH} excludes {len(EXCLUDED_FILES)} file(s) and annotates both WebPageProxy "
        f"declarations of {ANNOTATED}"
    ]


def default_report(path: Path, macro: str) -> tuple[list[str], list[str]] | None:
    """Return (failures, notes) that `macro` is still defined behind `#if !defined(macro)`.

    The guard is what makes a -D on the command line win: without it the header would assign the
    macro unconditionally and silently override the setting. A header that does not define the macro
    at all returns None, because the two macros live in different headers and a caller passing both
    would otherwise read the other one's absence as a fault.
    """
    lines = strip_comments(path.read_text(encoding="utf-8").splitlines())
    frames = conditional_frames(lines)
    defines = [
        number
        for number, text in enumerate(lines, 1)
        if (match := DEFINE.match(text)) is not None and match.group(1) == macro
    ]
    if not defines:
        return None
    guarded = [
        number
        for number in defines
        if any(re.search(rf"!\s*defined\s*\(?\s*{re.escape(macro)}\s*\)?", frame.guard)
               for frame in frames[number - 1])
    ]
    if not guarded:
        return (
            [f"{path}:{defines[0]} defines {macro} outside every #if !defined({macro}), so the "
             f"header assigns it unconditionally and the {SETTING} entry for it is ignored"],
            [],
        )
    return [], [f"{path}:{guarded[0]} defines {macro} only behind #if !defined({macro})"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require the Swift sources that need API above iOS 16.1 to be switched off by "
            f"{SETTING} or by {PATCH} on the Tools/Scripts/build-webkit --ios-device invocation."
        )
    )
    parser.add_argument("--repository", type=Path, default=Path("."),
                        help="the checkout holding patches/, read as text because the tree the "
                             "patch edits is fetched at run time")
    parser.add_argument("--workflow", required=True, type=Path,
                        help="the workflow that invokes Tools/Scripts/build-webkit")
    parser.add_argument("--source-root", required=True, type=Path,
                        help="the WebKit tree's Source directory")
    parser.add_argument("--platform-enable", action="append", default=[], type=Path,
                        help="a PlatformEnable header, to check the macro still yields to a -D")
    args = parser.parse_args(argv)

    if not args.repository.is_dir():
        print(f"FAIL: {args.repository} does not exist, so patches/{PATCH} cannot be read",
              file=sys.stderr)
        return 1
    if not args.workflow.is_file():
        print(f"FAIL: {args.workflow} does not exist", file=sys.stderr)
        return 1
    if not args.source_root.is_dir():
        print(f"FAIL: {args.source_root} does not exist, so no tracked file can be read",
              file=sys.stderr)
        return 1

    # The patch stands on its own: the files it excludes may be absent from this tree while it is
    # still the only thing that keeps them out of the build.
    patch_failures, patch_notes = patch_report(args.repository)

    present = [(entry, args.source_root.parent / entry.path) for entry in TRACKED]
    present = [(entry, path) for entry, path in present if path.is_file()]
    missing = [entry for entry in TRACKED if entry not in [entry for entry, _ in present]]
    if not present:
        print(f"SKIP: {args.source_root} holds none of the {len(TRACKED)} Swift files this setting "
              f"excludes, so this ref needs neither {SWIFTUI}=0 nor {BACK_FORWARD}=0")
        if patch_failures:
            for failure in patch_failures:
                print(f"FAIL: {failure}", file=sys.stderr)
            print(f"\nResult: FAIL ({len(patch_failures)} finding(s))", file=sys.stderr)
            return 1
        for note in patch_notes:
            print(f"   {note}")
        print("\nResult: PASS (skipped)")
        return 0

    invocation_failures, notes = invocation(args.workflow)
    failures = patch_failures + invocation_failures
    notes.extend(patch_notes)
    for entry, path in present:
        file_failures, file_notes = guard_report(path, entry.macro)
        failures.extend(file_failures)
        notes.extend(file_notes)
    for entry in missing:
        notes.append(f"{entry.path} is absent from this tree, so its {entry.macro} guard is not judged")

    for macro in sorted({entry.macro for entry, _ in present}):
        owners = [entry for entry, _ in present if entry.macro == macro]
        if not args.platform_enable:
            notes.append(f"{macro} backs {', '.join(owner.path for owner in owners)}; "
                         f"--platform-enable was not given, so its header default was not read")
            continue
        # The macro is defined in exactly one of the headers passed, so a header that does not define
        # it is not a finding; the caller passes every PlatformEnable header it has.
        reports = [report for header in args.platform_enable
                   if (report := default_report(header, macro)) is not None]
        if not reports:
            failures.append(
                f"none of the given PlatformEnable headers defines {macro}, so this check cannot "
                f"tell whether its header default still yields to {SETTING}"
            )
            continue
        for header_failures, header_notes in reports:
            failures.extend(header_failures)
            notes.extend(header_notes)
    print(f"== {len(present)} of {len(TRACKED)} tracked Swift file(s) in {args.source_root}")
    for note in notes:
        print(f"   {note}")
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print(f"OK: the build step zeroes {SWIFTUI} and {BACK_FORWARD}, every file it has to "
          f"exclude still carries the guard that reads them, and patches/{PATCH} excludes the two "
          f"files no macro reaches and annotates the third")
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
