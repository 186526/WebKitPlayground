#!/usr/bin/env python3
"""Regression tests for scripts/check-material-hosting-gate.py.

Every fixture writes its own PlatformHave.h and its own copy of each site file the checker lists, so
nothing here reads a WebKit checkout. The cases pin the answers the gate turns on:

  * the block patches/ios16-material-hosting-deployment-gate.patch writes passes the case table and
    the site scan, and --needs-gate answers 3;
  * the 626 platform-only block answers 1 at iOS 16.1, which is the arm that compiles the Swift file;
  * a gate written at 180000 is rejected by the iOS 18.4 case, because CAHostingLayer is 18.0 and
    the five _glass arms and materialEffect(_:in:) are 26.0 -- this is the case that would pass a
    weaker fix;
  * a block with no deployment-target term at all fails the 16.1 case;
  * a site outside any macro block, under a negated block, or in an #else arm is reported by line;
  * the Swift file that lost its opening #if is reported even when every token in it is above no
    other guard;
  * a header that never defines the macro skips, but a site in that tree still fails;
  * a missing --source-root fails closed.

Usage: python3 scripts/test-check-material-hosting-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-material-hosting-gate.py"
MACRO = "HAVE_MATERIAL_HOSTING"
SWIFT = "WebKit/Platform/cocoa/WKMaterialHostingSupport.swift"
HEADER = "WebKit/Platform/cocoa/WKMaterialHostingSupport.h"
APPLIER = "WebKit/Shared/RemoteLayerTree/RemoteLayerTreePropertyApplier.mm"
HOST = "WebKit/UIProcess/RemoteLayerTree/RemoteLayerTreeHost.mm"
HOST_IOS = "WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeHostIOS.mm"
VIEWS_H = "WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeViews.h"
VIEWS = "WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeViews.mm"

PRELUDE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# The block the patch writes, comment aside.
PATCHED = PRELUDE + """\
#if !defined(HAVE_MATERIAL_HOSTING) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 160000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000))
#define HAVE_MATERIAL_HOSTING 1
#endif
"""

# The 626 shape: keyed on the platform alone, so iOS 16.1 compiles the Swift file.
PLATFORM_ONLY = PRELUDE + """\
#if !defined(HAVE_MATERIAL_HOSTING) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 160000) \\
    || PLATFORM(IOS) || PLATFORM(MACCATALYST))
#define HAVE_MATERIAL_HOSTING 1
#endif
"""

# The gate a reader might write from the CAHostingLayer reading alone. It passes 16.1 and fails only
# at 18.4, which is why the case table carries that version.
WEAKER = PRELUDE + """\
#if !defined(HAVE_MATERIAL_HOSTING) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 160000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000))
#define HAVE_MATERIAL_HOSTING 1
#endif
"""

# No deployment-target term on the iOS arm, which is the same shape as PLATFORM_ONLY with the macOS
# arm removed: the point is that the failure is on the iOS case, not on any macOS one.
NO_VERSION_TEST = PRELUDE + """\
#if !defined(HAVE_MATERIAL_HOSTING) && (PLATFORM(IOS) || PLATFORM(MACCATALYST))
#define HAVE_MATERIAL_HOSTING 1
#endif
"""

# The 18.3.1 shape: the macro, the Swift file and the header do not exist.
NO_MACRO = PRELUDE + """\
#if PLATFORM(IOS)
#define HAVE_SOME_OTHER_MACRO 1
#endif
"""

# The three API families the Swift file names, each inside the file's one macro.
SWIFT_GUARDED = """\
#if HAVE_MATERIAL_HOSTING

import WebKit_Internal

extension MaterialHostingView {
    static func resolvedMaterialEffect() -> Material? {
        switch type {
        case .glass:
            return ._glass(.regular)
        case .clearGlass:
            return ._glass(.clear)
        @unknown default:
            return nil
        }
    }

    var body: some View {
        AnyView(view.materialEffect(effect, in: .rect(cornerRadius: cornerRadius)))
    }

    class func hostingLayer() -> CALayer {
        let hostingLayer = CAHostingLayer(rootView: content)
        return hostingLayer
    }
}

#endif
"""

HEADER_GUARDED = """\
#import <Foundation/Foundation.h>
#import <wtf/Platform.h>

#if HAVE(MATERIAL_HOSTING)

@class CALayer;

@interface WKMaterialHostingSupport : NSObject
+ (BOOL)isMaterialHostingAvailable;
@end

#endif // HAVE(MATERIAL_HOSTING)
"""

CALLER_GUARDED = """\
#import "config.h"
#import "RemoteLayerTreeViews.h"

#if HAVE(MATERIAL_HOSTING)
#import "WKMaterialHostingSupport.h"
#endif

void applyProperties()
{
#if HAVE(MATERIAL_HOSTING)
    [WKMaterialHostingSupport updateHostingLayer:layer materialEffectType:type colorScheme:scheme cornerRadius:radius];
#endif
}
"""

VIEWS_GUARDED = """\
#import "config.h"

#if PLATFORM(IOS_FAMILY)

#if HAVE(MATERIAL_HOSTING)
#import "WKMaterialHostingSupport.h"
#endif

void installHostingView()
{
#if HAVE(MATERIAL_HOSTING)
    _hostingView = [WKMaterialHostingSupport hostingView:_contentView.get()];
#endif
}

#endif // PLATFORM(IOS_FAMILY)
"""

failures: list[str] = []


def site_lines(source: str, token: str) -> list[int]:
    """Return the fixture line numbers holding `token`."""
    return [
        number
        for number, line in enumerate(source.splitlines(), 1)
        if token in line
    ]


def reported(relative: str, source: str, token: str, index: int = 0) -> list[str]:
    """Return the output fragments for the site at `index` being reported."""
    return [
        f"FAIL unguarded material hosting site at {relative}:{site_lines(source, token)[index]}:",
        "Result: FAIL",
    ]


# Every listed file, all guarded. The checker requires all seven, so a fixture that drops one gets a
# finding about the file rather than about the token under test.
SITES: dict[str, str] = {
    SWIFT: SWIFT_GUARDED,
    HEADER: HEADER_GUARDED,
    APPLIER: CALLER_GUARDED,
    HOST: CALLER_GUARDED,
    HOST_IOS: CALLER_GUARDED,
    VIEWS_H: VIEWS_GUARDED,
    VIEWS: VIEWS_GUARDED,
}


def write_tree(root: Path, header: str, overrides: dict[str, str] | None = None) -> tuple[Path, Path]:
    platform_have = root / "Source/WTF/wtf/PlatformHave.h"
    platform_have.parent.mkdir(parents=True)
    platform_have.write_text(header, encoding="utf-8")
    source_root = root / "Source"
    for relative, text in SITES.items():
        path = source_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for relative, text in (overrides or {}).items():
        path = source_root / relative
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return platform_have, source_root


def run(platform_have: Path, source_root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--platform-have",
            str(platform_have),
            "--source-root",
            str(source_root),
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


def case(label: str, header: str, expected_status: int, expected: str | tuple[str, ...],
         absent: str | None = None, overrides: dict[str, str] | None = None,
         *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="material-hosting-gate-test-") as directory:
        platform_have, source_root = write_tree(Path(directory), header, overrides)
        check(label, run(platform_have, source_root, *arguments), expected_status, expected, absent)


def main() -> int:
    # The patched shape: the cases the gate turns on, the pass line, and the precheck answer.
    case("the patched block answers 0 at iOS 16.1", PATCHED, 0,
         "ok   iOS 16.1: HAVE_MATERIAL_HOSTING is 0")
    case("the patched block answers 0 at iOS 18.4", PATCHED, 0,
         "ok   iOS 18.4: HAVE_MATERIAL_HOSTING is 0")
    case("the patched block answers 1 at iOS 26.0", PATCHED, 0,
         "ok   iOS 26.0: HAVE_MATERIAL_HOSTING is 1")
    case("the patched block keeps the macOS arm", PATCHED, 0,
         ("ok   macOS 15: HAVE_MATERIAL_HOSTING is 0", "ok   macOS 16: HAVE_MATERIAL_HOSTING is 1"))
    case("the patched block passes", PATCHED, 0,
         ("ok   every site sits behind HAVE_MATERIAL_HOSTING", "Result: PASS"))
    case("the patched block needs no patch", PATCHED, 3, "not needed:", None, None, "--needs-gate")

    # The 626 shape is the one that compiles the Swift file at 16.1.
    case("the platform-only block fails the iOS 16.1 case", PLATFORM_ONLY, 1,
         "FAIL iOS 16.1: HAVE_MATERIAL_HOSTING is 1, expected 0")
    case("the platform-only block needs the patch", PLATFORM_ONLY, 0,
         "needed: iOS 16.1: HAVE_MATERIAL_HOSTING is 1, expected 0", None, None, "--needs-gate")

    # The gate a reader would write from CAHostingLayer alone. 16.1 passes; 18.4 is the case that
    # catches it, so this pair is what pins the floor at 26.0 rather than 18.0.
    case("a 180000 gate passes iOS 16.1", WEAKER, 1,
         "FAIL iOS 18.4: HAVE_MATERIAL_HOSTING is 1, expected 0",
         "FAIL iOS 16.1: HAVE_MATERIAL_HOSTING is 1, expected 0")
    case("a 180000 gate needs the patch", WEAKER, 0,
         "needed: iOS 18.4: HAVE_MATERIAL_HOSTING is 1, expected 0", None, None, "--needs-gate")

    # A block with no deployment-target term on the iOS arm fails the same case.
    case("a block with no version test fails iOS 16.1", NO_VERSION_TEST, 1,
         "FAIL iOS 16.1: HAVE_MATERIAL_HOSTING is 1, expected 0")

    # The site scan, on the patched header so only the site decision differs.
    unguarded_swift = SWIFT_GUARDED.replace("#if HAVE_MATERIAL_HOSTING\n", "", 1)
    unguarded_swift = unguarded_swift.replace("\n#endif\n", "\n", 1)
    case("a Swift site outside the guard is reported", PATCHED, 1,
         reported(SWIFT, unguarded_swift, "._glass"), None, {SWIFT: unguarded_swift})
    case("a Swift site outside the guard needs the patch", PATCHED, 0,
         f"needed: unguarded material hosting site at {SWIFT}:{site_lines(unguarded_swift, '._glass')[0]}:",
         None, {SWIFT: unguarded_swift}, "--needs-gate")

    # A call site that dropped its guard while its import stayed fenced, which is the shape that
    # would leave a dangling reference to a class the Swift file no longer provides. The second
    # `#if HAVE(MATERIAL_HOSTING)` in the fixture is the one around the send.
    bare_caller = CALLER_GUARDED.replace(
        "#if HAVE(MATERIAL_HOSTING)\n    [WKMaterialHostingSupport",
        "    [WKMaterialHostingSupport",
        1,
    )
    case("a call site that dropped its guard is reported", PATCHED, 1,
         reported(APPLIER, bare_caller, "updateHostingLayer"), None, {APPLIER: bare_caller})

    # The header's import block is guarded but its @interface is not.
    bare_header = HEADER_GUARDED.replace("#if HAVE(MATERIAL_HOSTING)\n\n", "\n", 1)
    bare_header = bare_header.replace("\n#endif // HAVE(MATERIAL_HOSTING)\n", "\n", 1)
    case("a header that dropped its guard is reported", PATCHED, 1,
         reported(HEADER, bare_header, "@interface WKMaterialHostingSupport"), None,
         {HEADER: bare_header})

    negated = SWIFT_GUARDED.replace("#if HAVE_MATERIAL_HOSTING", "#if !HAVE_MATERIAL_HOSTING", 1)
    case("a site under a negated block is reported", PATCHED, 1,
         reported(SWIFT, negated, "._glass"), None, {SWIFT: negated})

    else_arm = SWIFT_GUARDED.replace("#if HAVE_MATERIAL_HOSTING\n", "#if HAVE_MATERIAL_HOSTING\n#else\n", 1)
    case("a site in an #else arm is reported", PATCHED, 1,
         reported(SWIFT, else_arm, "._glass"), None, {SWIFT: else_arm})

    # The enclosing #if removed while the tokens stay put: the file has sites and no opening line.
    anchor_lost = SWIFT_GUARDED.replace("#if HAVE_MATERIAL_HOSTING\n", "// no macro here\n", 1)
    case("a Swift file whose opening #if moved away is reported", PATCHED, 1,
         f"FAIL {SWIFT}: no #if HAVE_MATERIAL_HOSTING opening the file", None, {SWIFT: anchor_lost})

    # A tree that never defines the macro skips, but a site there would compile at every target.
    no_macro_sites = {SWIFT: None, HEADER: None}
    case("a tree with no macro skips", NO_MACRO, 0,
         ("SKIP: ", "never defines HAVE_MATERIAL_HOSTING", "Result: PASS (skipped)"), None,
         no_macro_sites)
    case("a tree with no macro needs no patch", NO_MACRO, 3, "not needed:", None, no_macro_sites,
         "--needs-gate")
    case("a site in a tree with no macro fails", NO_MACRO, 1,
         ("FAIL: a material hosting site exists in a tree that never defines the macro:",
          f"  {APPLIER}:{site_lines(bare_caller, 'updateHostingLayer')[0]}:"),
         None, {APPLIER: bare_caller})

    # A missing source root cannot be answered, so it must fail closed.
    with tempfile.TemporaryDirectory(prefix="material-hosting-gate-test-") as directory:
        platform_have, _ = write_tree(Path(directory), PATCHED)
        missing = Path(directory) / "missing"
        check("a missing source root fails closed", run(platform_have, missing), 1,
              "Error: " + str(missing) + " not found")

    # A tree that defines the macro but lost a site file cannot be checked. The plain run names the
    # file and exits 1, and --needs-gate answers 1 instead of the "not needed" 3 that the workflow
    # reads as permission to skip the patch.
    case("an absent site file is a finding", PATCHED, 1,
         (f"FAIL {SWIFT}: not found under", "so its material hosting site is not checked",
          "Result: FAIL"), None, {SWIFT: None})
    case("an absent site file cannot be told for --needs-gate", PATCHED, 1,
         f"cannot tell: {SWIFT} is not under", "not needed: every material hosting site",
         {SWIFT: None}, "--needs-gate")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
