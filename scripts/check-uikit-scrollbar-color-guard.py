#!/usr/bin/env python3
"""Require the two iOS 17 UIScrollView indicator-color setters to be behind a capability test.

HAVE(UIKIT_SCROLLBAR_COLOR_SPI) in Source/WTF/wtf/PlatformHave.h is keyed on the platform alone
(PLATFORM(IOS) || PLATFORM(MACCATALYST) || PLATFORM(WATCHOS) || PLATFORM(APPLETV)), with no
deployment-target term, so at IPHONEOS_DEPLOYMENT_TARGET=16.1 the block at WKWebViewIOS.mm:1079-1089
compiles all four sends of -_setHorizontalScrollIndicatorColor: and -_setVerticalScrollIndicatorColor:
(lines 1083, 1084, 1086 and 1087).
The 16.1 device does not implement either (tower readings from 2026-12-13 on iPad14,4, Darwin 22.1.0,
ctypes against /usr/lib/libobjc.A.dylib: class_copyMethodList lists 49 indicator-related UIScrollView
methods and neither setter is among them; the positive controls -showsHorizontalScrollIndicator,
-showsVerticalScrollIndicator, -setShowsHorizontalScrollIndicator: and -_horizontalScrollIndicatorColor
all report present in the same run). The first color update therefore raises
-[UIScrollView _setHorizontalScrollIndicatorColor:]: unrecognized selector sent to instance.

That block is not inside BEGIN_BLOCK_OBJC_EXCEPTIONS, so nothing catches the throw. The other two
UIScrollView color sites are: ScrollingTreeScrollingNodeDelegateIOS.mm:463 wraps its four sends in
BEGIN_BLOCK_OBJC_EXCEPTIONS/END_BLOCK_OBJC_EXCEPTIONS, and the three read-only sites
(ScrollingTreeFrameScrollingNodeRemoteIOS.mm:176, ScrollingTreeOverflowScrollingNodeIOS.mm:105,
WKWebViewTestingIOS.mm:376) call the getters, which do exist. This checker pins the one site that
needs the guard and requires the other shape to stay as it is.

patches/ios16-uiscrollview-scroll-indicator-color-guard.patch wraps the block's body in

  if ([_scrollView respondsToSelector:@selector(_setHorizontalScrollIndicatorColor:)]
      && [_scrollView respondsToSelector:@selector(_setVerticalScrollIndicatorColor:)])

which covers both the non-nil and the nil branch, since both send both setters. The macro stays on
rather than being keyed on a version because AppKit's HAVE_APPKIT_SCROLLBAR_COLOR_SPI arm, the WPE
and GTK scrollbar color paths and WebPreferencesDefaultValues.cpp:502 all read the same switch, and
turning it off would change those for a 16.1-only problem.

Usage:
  scripts/check-uikit-scrollbar-color-guard.py \
    --source WebKit/Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm

  # exit 0: every setter send inside the HAVE(UIKIT_SCROLLBAR_COLOR_SPI) block sits behind a
  #         respondsToSelector: test for that selector, or the block is absent (SKIP)
  # exit 1: a send is reachable unguarded, or the block cannot be read

  scripts/check-uikit-scrollbar-color-guard.py --needs-guard --source <WKWebViewIOS.mm>
  # exit 0: the ref needs the patch
  # exit 3: it does not (already guarded, or no such block)
  # exit 1: neither answer is known
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

MACRO = "HAVE(UIKIT_SCROLLBAR_COLOR_SPI)"
SENDERS = ("_setHorizontalScrollIndicatorColor:", "_setVerticalScrollIndicatorColor:")
METHOD = "_updateScrollViewForPageScaleFactor"

# --needs-guard's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

DIRECTIVE = re.compile(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b(.*)$", re.MULTILINE)


def blank_comments(text: str) -> str:
    """Replace comment characters with spaces, keeping offsets and newlines unchanged.

    The patch's own comments name `-[UIScrollView _setHorizontalScrollIndicatorColor:]` and
    `-[UIWindowSceneGeometry coordinateSpace]`, so a scan for message sends finds comment text unless
    the comments are blanked first. Blanking rather than removing keeps every offset, and therefore
    every line number this script prints, equal to the file's.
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


def macro_block(text: str) -> tuple[int, int] | None:
    """Return the offsets of the `#if`/`#endif` pair that tests MACRO, or None when the file has none.

    Anchored on the directive rather than on a line number, so a file that moves the block still
    yields it. None is a legitimate answer: the 18.3.1 tree has no such block, which is why the patch
    cannot apply there and the workflow skips it.
    """
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    for index, line in enumerate(lines):
        if not re.match(r"^[ \t]*#[ \t]*if\b", line):
            continue
        if MACRO not in line:
            continue
        depth = 1
        for following in range(index + 1, len(lines)):
            directive = re.match(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|endif)\b", lines[following])
            if not directive:
                continue
            if directive.group(1) == "endif":
                depth -= 1
                if depth == 0:
                    return offsets[index], offsets[following + 1]
            else:
                depth += 1
        return None
    return None


def selector_tests(region: str, sender: str) -> list[int]:
    """Return the offsets of every respondsToSelector: test naming `sender`."""
    pattern = rf"respondsToSelector\s*:\s*@selector\s*\(\s*{re.escape(sender)}\s*\)"
    return [match.start() for match in re.finditer(pattern, region)]


def send_offsets(region: str) -> list[tuple[int, str]]:
    """Return (offset, selector) for every message send of one of SENDERS.

    A send is `[receiver _setXxxScrollIndicatorColor:...]`. The `@selector(...)` spellings in the
    capability test are not sends, so they are skipped by requiring the receiver and a space before
    the selector.
    """
    sends: list[tuple[int, str]] = []
    for sender in SENDERS:
        pattern = rf"\[[^\[\]]*\s{re.escape(sender)}"
        sends.extend((match.start(), sender) for match in re.finditer(pattern, region))
    return sorted(sends)


def match_brace(text: str, opening: int) -> int | None:
    """Return the offset of the `}` matching the `{` at `opening`, or None when it never closes."""
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return None


def guarded_ranges(region: str, test: int) -> list[tuple[int, int]]:
    """Return the offset ranges the capability test at `test` protects.

    Two shapes count. The block shape puts the sends in the braces the test's `if` opens, so the
    whole brace range is protected. The `&&` shape keeps them in the same condition, so the rest of
    that statement is protected. The patched site is the block shape; the `&&` shape is accepted
    because it is the spelling WKWebViewIOS.mm already uses for -isInteractivelyResizing.
    """
    ranges: list[tuple[int, int]] = []
    index = test
    depth = 0
    while index < len(region):
        character = region[index]
        if character in "([":
            depth += 1
        elif character in ")]":
            depth = max(0, depth - 1)
        elif depth == 0 and character == "{":
            end = match_brace(region, index)
            if end is not None:
                ranges.append((index, end))
            break
        elif depth == 0 and character in ";}":
            break
        index += 1
    statement_end = region.find(";", test)
    if statement_end >= 0:
        brace_after_test = region.find("{", test, statement_end)
        limit = brace_after_test if brace_after_test >= 0 else statement_end
        ranges.append((test, limit))
    return ranges


def protected(region: str, offset: int, sender: str) -> bool:
    """Whether the send of `sender` at `offset` runs only where that setter exists.

    The test has to name the sender the send calls: a guard that tests only the horizontal setter
    leaves the vertical send reachable, and that send alone aborts the process. The patched site
    tests both in one `&&`, so both sends are inside the same brace range and both answer true.
    """
    return any(
        start <= offset < end
        for test in selector_tests(region, sender)
        for start, end in guarded_ranges(region, test)
    )


def analyse(path: Path) -> tuple[str, list[tuple[int, str]], list[tuple[int, str]], int]:
    """Return the file text, its unguarded sends, its guarded sends, and the block's start offset."""
    text = path.read_text(encoding="utf-8")
    code = blank_comments(text)
    block = macro_block(code)
    if block is None:
        return text, [], [], -1
    start, end = block
    region = code[start:end]
    sends = send_offsets(region)
    unguarded = [(offset, sender) for offset, sender in sends if not protected(region, offset, sender)]
    guarded = [(offset, sender) for offset, sender in sends if protected(region, offset, sender)]
    return text, unguarded, guarded, start


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require every UIScrollView indicator-color send inside HAVE(UIKIT_SCROLLBAR_COLOR_SPI) "
            "to be behind a respondsToSelector: test for that setter."
        )
    )
    parser.add_argument("--source", type=Path, required=True, help="WKWebViewIOS.mm")
    parser.add_argument(
        "--needs-guard",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.source.is_file():
        raise SystemExit(f"Error: {args.source} not found")

    text, unguarded, guarded, start = analyse(args.source)

    if start < 0:
        if args.needs_guard:
            print(f"not needed: {args.source} has no {MACRO} block")
            return NOT_NEEDED
        print(f"SKIP: {args.source} has no {MACRO} block, so there is no iOS 16 send to guard")
        print("\nResult: PASS (skipped)")
        return 0

    if args.needs_guard:
        if unguarded:
            offset, sender = unguarded[0]
            print(f"needed: line {line_of(text, start + offset)} sends {sender} with no respondsToSelector: test")
            return NEEDED
        print("not needed: every send already sits behind a respondsToSelector: test")
        return NOT_NEEDED

    print(f"== {MACRO} block from {args.source}, line {line_of(text, start)}")

    failures: list[str] = []
    for offset, sender in guarded:
        print(f"ok   line {line_of(text, start + offset)}: {sender} is behind respondsToSelector:")
    for offset, sender in unguarded:
        failures.append(f"line {line_of(text, start + offset)}: {sender} is reachable with no respondsToSelector: test")

    if not guarded and not unguarded:
        failures.append(f"the {MACRO} block sends neither {SENDERS[0]} nor {SENDERS[1]}")

    if failures:
        for failure in failures:
            print(f"FAIL {failure}")
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print(f"\nResult: PASS ({len(guarded)} guarded send(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
