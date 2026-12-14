#!/usr/bin/env python3
"""Require the three Swift sources that cannot compile at iOS 16.1 to be switched off.

The device deb is built with IPHONEOS_DEPLOYMENT_TARGET=16.1 against the SDK the job selects.
Three Swift files in the WebKit target reference types that the SDK annotates above that target, and
Swift evaluates such an annotation against the deployment target, so each reference is a hard error:

  Source/WebKit/Shared/API/APIArray.swift:28:15, :31:35, :37:20
      'API.Object'/'API.VectorRefPtrAPIObject'/'API.RefPtrAPIObject' is only available in iOS 16.4.0
  Source/WebKit/Platform/IPC/MessageCheck.swift:71, :83, :93
      'IPC.Connection' is only available in iOS 16.4.0
  Source/WebKit/UIProcess/API/Swift/WebPage.swift:93:2
      'Observable()' is only available in iOS 17.0

(build.log of run 49226264239, step "Build", exit 65.)

Each file already carries a feature guard of its own, so the exclusion is a build setting rather than
a patch: the Build step passes

    GCC_PREPROCESSOR_DEFINITIONS='$(inherited) ENABLE_SWIFTUI=0 ENABLE_BACK_FORWARD_LIST_SWIFT=0'

That setting reaches Swift through Source/WTF/Scripts/generate-platform-args, which clang-preprocesses
wtf/Platform.h with the same -D list and writes one -Dname into
platform-enabled-swift-args.<arch>.resp for every HAVE_/USE_/ENABLE_/WTF_PLATFORM/ASSERT_ name that
comes out truthy. A macro that is 0 is simply absent from that file, so `#if ENABLE_SWIFTUI` reads
false in Swift. The C++ side reads the same -D through `ENABLE(F)` in Source/WTF/wtf/PlatformEnable.h,
so both languages see one switch.

This script checks both directions, on the files and on the workflow:

  * the workflow's Tools/Scripts/build-webkit --ios-device invocation still passes both macros as 0,
    still passes $(inherited), and still drops neither one;
  * every tracked file that this tree holds still carries a guard naming its macro, and that guard
    still encloses the whole file — a ref that removes the guard, renames it to another macro, or
    moves code out of it makes the setting stale, which is a failure rather than a silent no-op;
  * with --platform-enable, each macro is still defined only behind `#if !defined(MACRO)`, which is
    what lets a -D on the command line override the header's default at all.

A tree that holds none of the three files (the 16.x tags) needs neither flag, so it prints SKIP and
answers 0. A tree that holds some of them is judged on the ones it holds.

Usage:
  scripts/check-ios16-swift-feature-exclusions.py \\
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
    """One open conditional level: the guard that opened it and the branch this line sits in."""

    guard: str
    branch: str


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

    `#elif` and `#else` replace the branch at their own level rather than opening a new one, so the
    frames record which arm of a guard a line belongs to.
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
                stack.append(Frame(stripped, "if"))
            elif keyword in ("elif", "else"):
                if not stack:
                    raise ValueError(f"#{keyword} with no open #if: {stripped}")
                parent = stack.pop()
                stack.append(Frame(parent.guard, "else" if keyword == "else" else stripped))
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


def names(guard: str, macro: str) -> bool:
    """Whether a guard condition mentions `macro`, as a whole word and outside any comment."""
    return re.search(rf"(?<![\w]){re.escape(macro)}(?![\w])", guard) is not None


def guard_report(path: Path, macro: str) -> tuple[list[str], list[str]]:
    """Return (failures, notes) for one file's guard."""
    raw = path.read_text(encoding="utf-8").splitlines()
    lines = strip_comments(raw)
    frames = conditional_frames(lines)

    opens = [
        number
        for number, text in enumerate(lines, 1)
        if (matched := DIRECTIVE.match(text)) is not None
        and matched.group(1) in ("if", "ifdef", "ifndef")
        and names(text, macro)
    ]
    # Directives are not code: an `#endif` sits outside the arm it closes by construction.
    code = [
        number
        for number, text in enumerate(lines, 1)
        if text.strip() and DIRECTIVE.match(text) is None
    ]
    if not opens:
        return (
            [f"{path} carries no #if naming {macro}, so the exclusion no longer removes anything "
             f"from the 16.1 build; {macro} guards the file that raises {AVAILABILITY[macro]}"],
            [],
        )

    guard = lines[opens[0] - 1].strip()
    failures = []
    # Code that sits under no branch of a guard naming the macro is compiled whatever the setting is,
    # so the file would still raise its availability errors while the build step claims to exclude it.
    outside = [number for number in code if not any(names(frame.guard, macro) for frame in frames[number - 1])]
    if outside:
        failures.append(
            f"{path}: line {outside[0]} sits outside every arm of {guard}, so the file is compiled "
            f"regardless of {macro}; {AVAILABILITY[macro]}"
        )
    note = f"{path} is guarded by {guard} at line {opens[0]}"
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
            "Require the three Swift sources that need API above iOS 16.1 to be switched off by "
            f"{SETTING} on the Tools/Scripts/build-webkit --ios-device invocation."
        )
    )
    parser.add_argument("--workflow", required=True, type=Path,
                        help="the workflow that invokes Tools/Scripts/build-webkit")
    parser.add_argument("--source-root", required=True, type=Path,
                        help="the WebKit tree's Source directory")
    parser.add_argument("--platform-enable", action="append", default=[], type=Path,
                        help="a PlatformEnable header, to check the macro still yields to a -D")
    args = parser.parse_args(argv)

    if not args.workflow.is_file():
        print(f"FAIL: {args.workflow} does not exist", file=sys.stderr)
        return 1
    if not args.source_root.is_dir():
        print(f"FAIL: {args.source_root} does not exist, so no tracked file can be read",
              file=sys.stderr)
        return 1

    present = [(entry, args.source_root.parent / entry.path) for entry in TRACKED]
    present = [(entry, path) for entry, path in present if path.is_file()]
    missing = [entry.path for entry in TRACKED if entry not in [entry for entry, _ in present]]
    if not present:
        print(f"SKIP: {args.source_root} holds none of the {len(TRACKED)} Swift files this setting "
              f"excludes, so this ref needs neither {SWIFTUI}=0 nor {BACK_FORWARD}=0")
        print("\nResult: PASS (skipped)")
        return 0

    failures, notes = invocation(args.workflow)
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
    print(f"OK: the build step zeroes {SWIFTUI} and {BACK_FORWARD}, and every file it has to "
          f"exclude still carries the guard that reads them")
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
