#!/usr/bin/env python3
"""Regression tests for scripts/check-uitextitem-warning-view-gate.py.

Every fixture writes its own _WKWarningView.mm, so nothing here reads a WebKit checkout. The cases
pin the answers the gate turns on:

  * the block the patch writes passes every configuration, and --needs-gate answers 3;
  * the 626 shape -- both UITextItem methods and no fallback -- fails, which is the four
    -Wunguarded-availability-new errors CI run 49726369746 stopped on;
  * a gate with no #else arm fails, because the mobile arm then has no delegate that reaches
    -clickedOnLink: and the safe-browsing sentinels stop resolving;
  * a fallback that also compiles at 17.0 fails, because the two arms have to be exclusive;
  * a bare __IPHONE_OS_VERSION_MIN_REQUIRED test fails at watchOS, tvOS and visionOS, where the
    methods exist today and the iOS deployment target is not what selects them;
  * -clickedOnLink: moved under an #if fails, since both arms call it;
  * the 18.3.1 shape skips, and a missing --source fails closed rather than skipping.

Usage: python3 scripts/test-check-uitextitem-warning-view-gate.py
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-uitextitem-warning-view-gate.py"

GUARD = """\
#if PLATFORM(WATCHOS) || PLATFORM(APPLETV) || PLATFORM(VISION) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)"""

PRIMARY = """\
- (UIAction *)textView:(UITextView *)textView primaryActionForTextItem:(UITextItem *)textItem defaultAction:(UIAction *)defaultAction
{
    if (textItem.contentType == UITextItemContentTypeLink)
        [self clickedOnLink:textItem.link];
    return nil;
}
"""

MENU = """\
#if !PLATFORM(WATCHOS)
- (UITextItemMenuConfiguration *)textView:(UITextView *)textView menuConfigurationForTextItem:(UITextItem *)textItem defaultMenu:(UIMenu *)defaultMenu
{
    return nil;
}
#endif
"""

FALLBACK = """\
ALLOW_DEPRECATED_DECLARATIONS_BEGIN
ALLOW_DEPRECATED_IMPLEMENTATIONS_BEGIN
- (BOOL)textView:(UITextView *)textView shouldInteractWithURL:(NSURL *)URL inRange:(NSRange)characterRange interaction:(UITextItemInteraction)interaction
ALLOW_DEPRECATED_IMPLEMENTATIONS_END
ALLOW_DEPRECATED_DECLARATIONS_END
{
    [self clickedOnLink:URL];
    return NO;
}
"""

CLICKED = """\
- (void)clickedOnLink:(NSURL *)link
{
    if ([link isEqual:WebKit::BrowsingWarning::visitUnsafeWebsiteSentinel().get()])
        return _completionHandler(WebKit::ContinueUnsafeLoad::Yes);
}
"""

# The patched file: the guard selects between the UITextItem methods and the 18.3.1 fallback, and
# -clickedOnLink: sits outside every conditional because both arms call it.
PATCHED = f"""\
#import "config.h"
#import "_WKWarningView.h"

@implementation _WKWarningView

#if PLATFORM(MAC)
- (BOOL)textView:(NSTextView *)textView clickedOnLink:(id)link atIndex:(NSUInteger)charIndex
{{
    [self clickedOnLink:link];
    return NO;
}}
#else
{GUARD}
{PRIMARY}
{MENU}#else
{FALLBACK}#endif
#endif

{CLICKED}
@end
"""

# The 626 shape: no guard and no fallback, which is the four errors.
UNPATCHED = """\
#import "config.h"
#import "_WKWarningView.h"

@implementation _WKWarningView

#if PLATFORM(MAC)
- (BOOL)textView:(NSTextView *)textView clickedOnLink:(id)link atIndex:(NSUInteger)charIndex
{
    [self clickedOnLink:link];
    return NO;
}
#else
""" + PRIMARY + MENU + """\
#endif

""" + CLICKED + """\
@end
"""

# The 18.3.1 shape: no UITextItem method to gate, and the deprecated delegate already in place.
ABSENT = """\
#import "config.h"
#import "_WKWarningView.h"

@implementation _WKWarningView

#if PLATFORM(MAC)
- (BOOL)textView:(NSTextView *)textView clickedOnLink:(id)link atIndex:(NSUInteger)charIndex
{
    [self clickedOnLink:link];
    return NO;
}
#else
""" + FALLBACK + """\
#endif

""" + CLICKED + """\
@end
"""

failures: list[str] = []


def replace_once(label: str, source: str, old: str, new: str) -> str:
    """Replace `old` once, failing loudly when the fixture no longer contains it."""
    if source.count(old) != 1:
        raise SystemExit(f"fixture {label!r}: {old!r} appears {source.count(old)} times, expected 1")
    return source.replace(old, new, 1)


def run(source: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="uitextitem-gate-test-") as directory:
        path = Path(directory) / "_WKWarningView.mm"
        path.write_text(source, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--source", str(path), *arguments],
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


def case(label: str, source: str, expected_status: int, expected: str | tuple[str, ...],
         absent: str | None = None, *arguments: str) -> None:
    check(label, run(source, *arguments), expected_status, expected, absent)


def main() -> int:
    # The patched shape: each configuration takes the arm the gate intends, and the precheck is quiet.
    case("the patched file passes", PATCHED, 0,
         ("ok   the 16.1 arm compiles shouldInteractWithURL: and no UITextItem name", "Result: PASS"))
    case("the patched file gives 16.1 the fallback", PATCHED, 0,
         ("iOS 16.1 compiles shouldInteractWithURL:", "macCatalyst 16.1 compiles shouldInteractWithURL:"))
    case("the patched file gives 17.0 both methods", PATCHED, 0,
         ("iOS 17.0 compiles primaryActionForTextItem:",
          "macCatalyst 17.0 compiles primaryActionForTextItem:"))
    case("the patched file leaves the non-iOS platforms alone", PATCHED, 0,
         ("watchOS 9.0 compiles primaryActionForTextItem:",
          "tvOS 16.1 compiles primaryActionForTextItem:",
          "visionOS compiles primaryActionForTextItem:"))
    case("the patched file needs no patch", PATCHED, 3,
         "not needed: the 16.1 arm keeps the deprecated link delegate", None, "--needs-gate")

    # The 626 shape is the one CI run 49726369746 stopped on, at the four reported sites.
    case("the unpatched file fails on the four sites", UNPATCHED, 1,
         ("an iOS 17 UITextItem name is compiled into the iOS 16.1 build",
          "UITextItemContentTypeLink",
          "UITextItemMenuConfiguration"))
    case("the unpatched file fails for the missing fallback", UNPATCHED, 1,
         "no -textView:shouldInteractWithURL:inRange:interaction: method exists")
    case("the unpatched file needs the patch", UNPATCHED, 0,
         "needed: ", None, "--needs-gate")

    # clang reports these four errors on the parameter and return types in the declaration, not on
    # the selector, so a tree that reworded the two selectors while keeping the three names carries
    # every error the patch removes. Both readings are pinned here in one case: plain must fail
    # naming the sites, and --needs-gate must answer 0, because either one reading "nothing to do"
    # sends the reworded tree to Build with the same four errors.
    # The reworded fixture names the iOS 17 types on these three lines. They are the fixture's own
    # numbers, not the real file's; what is pinned is that every site is reported once per 16.1
    # configuration, which a name-only assertion could not express.
    # Each of the three lines has to name exactly one iOS 17.0 type, or the line anchor stops being
    # name-bearing: the menu signature carries both its return type and its parameter type, so
    # line 20 would be reported for whichever of the two the checker still matched, and dropping
    # the other from IOS_17_NAMES would leave this case green. The parameter is retyped to id for
    # that reason alone; the selector list stays the reworded one. The loop below asserts that
    # property against the fixture, so the retype cannot be dropped silently: with it gone, line 20
    # names two types and the case fails on the fixture instead of passing on a stale anchor.
    REWORDED_SITES = (13, 15, 20)
    reworded = replace_once(
        "reworded", UNPATCHED, "primaryActionForTextItem:", "primaryActionForItem:")
    reworded = replace_once(
        "reworded", reworded, "menuConfigurationForTextItem:", "menuConfigurationForItem:")
    reworded = replace_once(
        "reworded", reworded, "menuConfigurationForItem:(UITextItem *)textItem",
        "menuConfigurationForItem:(id)textItem")
    plain = run(reworded)
    precheck = run(reworded, "--needs-gate")
    lines_of = reworded.splitlines()
    for site in REWORDED_SITES:
        named = [name for name in
                 ("UITextItem", "UITextItemContentTypeLink", "UITextItemMenuConfiguration")
                 if re.search(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])", lines_of[site - 1])]
        if len(named) != 1:
            failures.append(
                f"fixture: line {site} names {named}, expected exactly one iOS 17.0 type")
    combined = plain.stdout + plain.stderr + precheck.stdout + precheck.stderr
    if (plain.returncode, precheck.returncode) != (1, 0):
        failures.append(
            f"a reworded selector: exits {plain.returncode}/{precheck.returncode}, expected 1/0\n"
            f"{combined}"
        )
    elif not all(
        plain.stdout.count(f"compiled into the {configuration} build: line {line}:") == 1
        for configuration in ("iOS 16.1", "macCatalyst 16.1")
        for line in REWORDED_SITES
    ):
        # Each 16.1 configuration must report every site exactly once, anchored to its line number.
        # Names alone were not enough twice over: the two configurations share the same three names,
        # so a run that fully reported one of them carried every name; and the checker's own failure
        # prose contains "UITextItem name", so a bare-name fragment matched any single finding. The
        # fixture is synthetic, so the anchor is the fixture's own line rather than the real file's.
        failures.append(f"a reworded selector: plain does not report every site once\n{plain.stdout}")
    elif "needed: " not in precheck.stdout:
        failures.append(f"a reworded selector: --needs-gate does not ask for the patch\n{precheck.stdout}")
    elif "SKIP" in plain.stdout:
        failures.append(f"a reworded selector: the plain run skipped the file\n{plain.stdout}")
    else:
        print("PASS a reworded selector fails plain and needs the patch")

    # A gate with no #else arm compiles, but leaves the 16.1 arm with no link delegate.
    gate_only = replace_once(
        "gate only", PATCHED, f"#else\n{FALLBACK}#endif", "#endif")
    case("a gate with no #else arm fails", gate_only, 1,
         ("no -textView:shouldInteractWithURL:inRange:interaction: method exists",
          "iOS 16.1 compiles no link delegate"),
         "Result: PASS")
    case("a gate with no #else arm needs the patch", gate_only, 0, "needed: ", None,
         "--needs-gate")

    # The fallback outside the guard: both arms compile at 17.0, so they are not exclusive.
    both_arms = replace_once(
        "both arms", PATCHED, f"{MENU}#else\n{FALLBACK}#endif", f"{MENU}#endif\n\n{FALLBACK}")
    case("a fallback outside the guard fails", both_arms, 1,
         "shouldInteractWithURL: is also compiled at iOS 17.0")
    case("a fallback outside the guard needs the patch", both_arms, 0, "needed: ", None,
         "--needs-gate")

    # A bare version test. iOS and macCatalyst select correctly, so only the three named platforms
    # catch it -- which is why they are configurations rather than an afterthought.
    bare = replace_once("bare version", PATCHED, GUARD,
                        "#if __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000")
    case("a bare version test fails at watchOS", bare, 1,
         ("primaryActionForTextItem: is compiled out at watchOS 9.0",
          "iOS 16.1 compiles shouldInteractWithURL:"),
         "FAIL an iOS 17 UITextItem name is compiled into the iOS 16.1 build")
    case("a bare version test fails at tvOS", bare, 1,
         "primaryActionForTextItem: is compiled out at tvOS 16.1")
    case("a bare version test fails at visionOS", bare, 1,
         "primaryActionForTextItem: is compiled out at visionOS")
    case("a bare version test needs the patch", bare, 0, "needed: ", None, "--needs-gate")

    # -clickedOnLink: is what turns the safe-browsing sentinels into ContinueUnsafeLoad, and both
    # arms call it, so a copy under any conditional is the bug this case pins.
    guarded_clicked = replace_once(
        "guarded clicked", PATCHED, CLICKED, "#if PLATFORM(MAC)\n" + CLICKED + "#endif\n")
    case("-clickedOnLink: under an #if fails", guarded_clicked, 1,
         "-clickedOnLink: sits under a conditional")
    case("-clickedOnLink: under an #if needs the patch", guarded_clicked, 0, "needed: ", None,
         "--needs-gate")

    # The 18.3.1 tree: no UITextItem method to gate, and the fallback already there.
    case("the 18.3.1 shape skips", ABSENT, 0,
         ("SKIP: ", "Result: PASS (skipped)"), "Result: FAIL")
    case("the 18.3.1 shape needs no patch", ABSENT, 3, "not needed: ", None, "--needs-gate")

    # A file the workflow points at but the ref does not have cannot be answered.
    with tempfile.TemporaryDirectory(prefix="uitextitem-gate-test-") as directory:
        missing = Path(directory) / "missing" / "_WKWarningView.mm"
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--source", str(missing)],
            capture_output=True, text=True, check=False)
        check("a missing source fails closed", result, 1,
              "does not exist, so the gate cannot be checked", "Result: PASS")
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--needs-gate", "--source", str(missing)],
            capture_output=True, text=True, check=False)
        check("a missing source cannot be told for --needs-gate", result, 1,
              "does not exist, so the gate cannot be checked", "not needed:")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
