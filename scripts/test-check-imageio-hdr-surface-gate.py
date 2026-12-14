#!/usr/bin/env python3
"""Regression tests for scripts/check-imageio-hdr-surface-gate.py.

Every fixture writes its own PlatformHave.h and consumer files, so nothing here reads a WebKit
checkout. The cases pin the ways the scan could certify the failure shape it exists to catch, plus
the positive shapes it must keep accepting.

The negated arms come first, because a branch that opens by negating a guard is the arm where the
guard is 0, which is exactly where the reference still compiles on a 16.1 target. Both a bare
`!HAVE(...)`, the `defined` spelling and the comparison-against-zero spelling must report.

The per-name cases come next. CGImageSourceDisableHardwareDecoding and
CGImageSourceEnableRestrictedDecoding carry their own macros rather than the HDR one, so a scan that
only knew about HAVE_SUPPORT_HDR_DISPLAY_APIS would pass a tree where both call sites are bare --
which is the exact shape the 626 tree shipped in.

The version cases pin the table itself: the same header text evaluated at 16.1 and at 26.0 must
answer differently, or a checker that hardcoded one answer would pass both.

Usage: python3 scripts/test-check-imageio-hdr-surface-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-imageio-hdr-surface-gate.py"

# The patched shape: the HDR display surface sits at a 26.0 deployment target, HAVE_SUPPORT_HDR_DISPLAY
# at the 18.0 one kIOSurfaceContentHeadroom was introduced at, and the two CGImageSource entry points
# at the 17.0 one 18.3.1 uses for them.
PLATFORM_HAVE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) \\
    || PLATFORM(VISION)
#define HAVE_SUPPORT_HDR_DISPLAY 1
#endif

#if !defined(HAVE_SUPPORT_HDR_DISPLAY_APIS) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \\
    || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \\
    || PLATFORM(VISION))
#define HAVE_SUPPORT_HDR_DISPLAY_APIS 1
#endif

#if !defined(HAVE_CGIMAGE_GET_CONTENT_HEADROOM) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) \\
    || PLATFORM(VISION))
#define HAVE_CGIMAGE_GET_CONTENT_HEADROOM 1
#endif

#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MAX_ALLOWED >= 170000) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \\
    || PLATFORM(VISION)
#define HAVE_CGIMAGESOURCE_DISABLE_HARDWARE_DECODING 1
#define HAVE_CGIMAGESOURCE_ENABLE_RESTRICTED_DECODING 1
#endif
"""

# The 626 shape before the patch: the HDR macro for every iOS build, and no per-name macros at all.
OPEN_PLATFORM_HAVE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

#if !defined(HAVE_SUPPORT_HDR_DISPLAY_APIS) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \\
    || PLATFORM(IOS) \\
    || PLATFORM(VISION))
#define HAVE_SUPPORT_HDR_DISPLAY_APIS 1
#endif

#if PLATFORM(MAC) || PLATFORM(IOS) || PLATFORM(MACCATALYST) || PLATFORM(VISION)
#define HAVE_SUPPORT_HDR_DISPLAY 1
#endif
"""

# The 18.3.1 shape: the two CGImageSource entry points carry 17.0 blocks, and neither the HDR
# display surface nor CGImageGetContentHeadroom has one.
SOURCES_ONLY = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MAX_ALLOWED >= 170000) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \\
    || PLATFORM(VISION)
#define HAVE_CGIMAGESOURCE_DISABLE_HARDWARE_DECODING 1
#define HAVE_CGIMAGESOURCE_ENABLE_RESTRICTED_DECODING 1
#endif
"""

HEADER = "- (void)applyGainMap\n{\n"
SITE = "    auto headroom = CGImageGetHDRGainMapHeadroom(metadata, nullptr);\n"

# Every consumer file the checker lists except the one each case writes. The cases must keep all of
# them present, because a listed file that is absent is now a finding rather than an empty scan.
OTHER_CONSUMERS: tuple[str, ...] = (
    "WebCore/PAL/pal/spi/cg/ImageIOSPI.h",
    "WebCore/platform/graphics/cg/ImageDecoderCG.cpp",
    "WebCore/platform/graphics/cg/GraphicsContextCG.cpp",
    "WebCore/platform/graphics/cg/NativeImageCG.cpp",
    "WebCore/platform/graphics/cg/ShareableBitmapCG.mm",
    "WebKit/UIProcess/API/Cocoa/_WKThumbnailView.mm",
    "WebKit/WebProcess/WebPage/WebPage.cpp",
    "WebKit/WebProcess/cocoa/WebProcessCocoa.mm",
)
GAIN_MAP = "WebCore/platform/graphics/cocoa/ShareableGainMap.cpp"
ALL_CONSUMERS: tuple[str, ...] = OTHER_CONSUMERS + (GAIN_MAP,)

failures: list[str] = []


def write_tree(root: Path, platform_have: str, consumers: dict[str, str]) -> tuple[Path, Path]:
    header = root / "Source/WTF/wtf/PlatformHave.h"
    header.parent.mkdir(parents=True)
    header.write_text(platform_have, encoding="utf-8")
    for relative in OTHER_CONSUMERS:
        path = root / "Source" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    for relative, text in consumers.items():
        path = root / "Source" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return header, root / "Source"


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


def case(label: str, body: str, expected_status: int, expected: str | tuple[str, ...],
         absent: str | None = None, platform_have: str = PLATFORM_HAVE, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="imageio-hdr-gate-test-") as directory:
        header, source_root = write_tree(
            Path(directory), platform_have,
            {GAIN_MAP: body},
        )
        check(label, run(header, source_root, *arguments), expected_status, expected, absent)


def absent_case(label: str, removed: str | tuple[str, ...], expected_status: int,
                expected: str | tuple[str, ...], absent_fragment: str | None = None,
                platform_have: str = PLATFORM_HAVE, *arguments: str,
                consumers: dict[str, str] | None = None) -> None:
    """Run with listed consumer files removed from a tree whose header decides their guards."""
    with tempfile.TemporaryDirectory(prefix="imageio-hdr-gate-test-") as directory:
        written = {GAIN_MAP: HEADER + "}\n", **(consumers or {})}
        header, source_root = write_tree(Path(directory), platform_have, written)
        for relative in (removed,) if isinstance(removed, str) else removed:
            (source_root / relative).unlink()
        check(label, run(header, source_root, *arguments), expected_status, expected, absent_fragment)


def main() -> int:
    # The negated spellings. Each opens the arm where the guard is 0.
    case("a reference under #if !HAVE(SUPPORT_HDR_DISPLAY_APIS) is reachable",
         HEADER + "#if !HAVE(SUPPORT_HDR_DISPLAY_APIS)\n" + SITE + "#endif\n}\n", 1,
         ["FAIL reachable ImageIO name at WebCore/platform/graphics/cocoa/ShareableGainMap.cpp:4:",
          "Result: FAIL"])
    case("a reference under #if !HAVE_SUPPORT_HDR_DISPLAY_APIS is reachable",
         HEADER + "#if !HAVE_SUPPORT_HDR_DISPLAY_APIS\n" + SITE + "#endif\n}\n", 1,
         "FAIL reachable ImageIO name at WebCore/platform/graphics/cocoa/ShareableGainMap.cpp:4:")
    case("a reference under #if !defined(HAVE_SUPPORT_HDR_DISPLAY_APIS) is reachable",
         HEADER + "#if !defined(HAVE_SUPPORT_HDR_DISPLAY_APIS)\n" + SITE + "#endif\n}\n", 1,
         "FAIL reachable ImageIO name at WebCore/platform/graphics/cocoa/ShareableGainMap.cpp:4:")
    case("a reference under #ifndef HAVE_SUPPORT_HDR_DISPLAY_APIS is reachable",
         HEADER + "#ifndef HAVE_SUPPORT_HDR_DISPLAY_APIS\n" + SITE + "#endif\n}\n", 1,
         "FAIL reachable ImageIO name at WebCore/platform/graphics/cocoa/ShareableGainMap.cpp:4:")
    case("a reference under #if HAVE(SUPPORT_HDR_DISPLAY_APIS) == 0 is reachable",
         HEADER + "#if HAVE(SUPPORT_HDR_DISPLAY_APIS) == 0\n" + SITE + "#endif\n}\n", 1,
         "FAIL reachable ImageIO name at WebCore/platform/graphics/cocoa/ShareableGainMap.cpp:4:")
    case("a reference under #elif !HAVE(SUPPORT_HDR_DISPLAY_APIS) is reachable",
         HEADER + "#if PLATFORM(MAC)\n#elif !HAVE(SUPPORT_HDR_DISPLAY_APIS)\n" + SITE + "#endif\n}\n", 1,
         "FAIL reachable ImageIO name at WebCore/platform/graphics/cocoa/ShareableGainMap.cpp:5:")

    # The positive shapes must keep passing.
    case("a reference under #if HAVE(SUPPORT_HDR_DISPLAY_APIS) is fenced",
         HEADER + "#if HAVE(SUPPORT_HDR_DISPLAY_APIS)\n" + SITE + "#endif\n}\n", 0,
         ["ok   every absent ImageIO name sits behind a guard that is off", "Result: PASS"])
    case("a reference under #ifdef HAVE_SUPPORT_HDR_DISPLAY_APIS is fenced",
         HEADER + "#ifdef HAVE_SUPPORT_HDR_DISPLAY_APIS\n" + SITE + "#endif\n}\n", 0, "Result: PASS")
    case("a #else inside a positive #if is fenced",
         HEADER + "#if HAVE(SUPPORT_HDR_DISPLAY_APIS)\n#if ENABLE(DUMP_GAIN_MAP_IMAGES)\n#else\n"
         + SITE + "#endif\n#endif\n}\n", 0, "Result: PASS")

    # The per-name macros. A scan that only knew the HDR macro would pass both of these.
    disable_site = "    OSStatus ok = CGImageSourceDisableHardwareDecoding();\n"
    case("a bare CGImageSourceDisableHardwareDecoding is reachable",
         HEADER + disable_site + "}\n", 1,
         ["FAIL reachable ImageIO name at WebCore/platform/graphics/cocoa/ShareableGainMap.cpp:3:",
          "needs HAVE_CGIMAGESOURCE_DISABLE_HARDWARE_DECODING off"])
    case("a CGImageSourceDisableHardwareDecoding under the HDR macro is still reachable",
         HEADER + "#if HAVE(SUPPORT_HDR_DISPLAY_APIS)\n" + disable_site + "#endif\n}\n", 1,
         "needs HAVE_CGIMAGESOURCE_DISABLE_HARDWARE_DECODING off")
    case("a CGImageSourceDisableHardwareDecoding under its own macro is fenced",
         HEADER + "#if HAVE(CGIMAGESOURCE_DISABLE_HARDWARE_DECODING)\n" + disable_site + "#endif\n}\n", 0,
         "Result: PASS")

    # --needs-gate answers 0 for a tree that still references an absent name, so the precheck does
    # not skip the patch.
    case("--needs-gate reports a bare reference as needing the patch",
         HEADER + SITE + "}\n", 0,
         "needed: reachable ImageIO name at WebCore/platform/graphics/cocoa/ShareableGainMap.cpp:3:",
         None, PLATFORM_HAVE, "--needs-gate")

    # The table itself. The same header must answer 0 at 16.1 and 1 at 26.0, or a checker that
    # hardcoded one answer would pass both.
    case("--needs-gate accepts the patched header",
         HEADER + "}\n", 3, "not needed: every deployment-target case already answers the way the device asks",
         None, PLATFORM_HAVE, "--needs-gate")
    case("--needs-gate reports the unpatched header as needing the patch",
         HEADER + "}\n", 0, "needed: iOS 16.1: HAVE_SUPPORT_HDR_DISPLAY_APIS is 1, expected 0",
         None, OPEN_PLATFORM_HAVE, "--needs-gate")
    case("the unpatched header fails the plain run at 16.1",
         HEADER + "}\n", 1, "FAIL iOS 16.1: HAVE_SUPPORT_HDR_DISPLAY_APIS is 1, expected 0",
         None, OPEN_PLATFORM_HAVE)

    # HAVE_SUPPORT_HDR_DISPLAY. The 626 block tests the platform alone, so the unpatched shape must
    # report at 16.1 in the plain run and as needing the patch in --needs-gate. The two macCatalyst
    # cases pin the 18.0 clause there: a rewrite that dropped macCatalyst from the condition would
    # answer 0 at 18.0 and fail the patched-shape case above.
    case("the unpatched header fails the plain run for HAVE_SUPPORT_HDR_DISPLAY at 16.1",
         HEADER + "}\n", 1, "FAIL iOS 16.1 display: HAVE_SUPPORT_HDR_DISPLAY is 1, expected 0",
         None, OPEN_PLATFORM_HAVE)
    case("--needs-gate reports the unpatched display macro as needing the patch",
         HEADER + "}\n", 0, "needed: iOS 16.1 display: HAVE_SUPPORT_HDR_DISPLAY is 1, expected 0",
         None, OPEN_PLATFORM_HAVE, "--needs-gate")
    case("a macCatalyst 18.0 build opens the display macro",
         HEADER + "}\n", 0, "ok   macCatalyst 18.0 display: HAVE_SUPPORT_HDR_DISPLAY is 1", None, PLATFORM_HAVE)
    case("an iOS 17.5 build keeps the display macro off",
         HEADER + "}\n", 0, "ok   iOS 17.5 display: HAVE_SUPPORT_HDR_DISPLAY is 0", None, PLATFORM_HAVE)

    # A tree with no gate macro at all is the 18.3.1 shape: SKIP in plain mode, 3 for --needs-gate.
    no_macro = "#pragma once\n"
    case("a tree with no gate macro skips",
         HEADER + "}\n", 0, "Result: PASS (skipped)", None, no_macro)
    case("a tree with no gate macro answers 3 for --needs-gate",
         HEADER + "}\n", 3, "not needed: every deployment-target case already answers the way the device asks",
         None, no_macro, "--needs-gate")

    # Fail closed. A missing header is a broken path, never a skip, and a header that names a macro
    # without a readable definition is a broken read rather than a tree without the surface.
    with tempfile.TemporaryDirectory(prefix="imageio-hdr-gate-test-") as directory:
        root = Path(directory)
        header, source_root = write_tree(root, PLATFORM_HAVE, {})
        missing = root / "Source/WTF/wtf/Absent.h"
        check("a missing header fails closed",
              run(missing, source_root), 1, "not found")
        check("a missing header fails closed for --needs-gate",
              run(missing, source_root, "--needs-gate"), 1, "not found")
        unreachable = root / "Source/WTF/wtf/Prose.h"
        unreachable.write_text(
            "#pragma once\n/* HAVE_SUPPORT_HDR_DISPLAY_APIS is discussed here only. */\n", encoding="utf-8"
        )
        check("a header that names a macro without a #define fails closed",
              run(unreachable, source_root), 1, "no #define line was found")

    # The excused absence: a header that keeps the two CGImageSource blocks and no HDR block is the
    # 18.3.1 shape, so a gain-map file that is gone cannot leave a name unscanned. The run must say
    # that file was not read instead of claiming every absent name sits behind a guard.
    absent_case("an excused absence is a note, not a coverage claim", GAIN_MAP, 0,
                [f"note: {GAIN_MAP} is not under", "so there is nothing to check there", "Result: PASS"],
                "ok   every absent ImageIO name sits behind a guard that is off", SOURCES_ONLY)
    absent_case("an excused absence still answers 3 for --needs-gate", GAIN_MAP, 3,
                "not needed: only 8 of the 9 listed consumer files were read", None, SOURCES_ONLY, "--needs-gate")
    # A listed consumer file that is gone while a guard its names need still has a block cannot be
    # scanned, so the file being read is the difference between a clean run and an empty one.
    absent_case("a listed consumer file that is gone is a finding", GAIN_MAP, 1,
                [f"FAIL {GAIN_MAP}: not found under",
                 "so its absent ImageIO names are not checked"],
                "ok   every absent ImageIO name sits behind a guard that is off")
    absent_case("a listed consumer file that is gone cannot be told for --needs-gate", GAIN_MAP, 1,
                f"cannot tell: {GAIN_MAP} is not under", None, PLATFORM_HAVE, "--needs-gate")
    absent_case("removing every listed consumer file names the absent scan",
                ALL_CONSUMERS, 1, "FAIL no listed consumer file exists under",
                "ok   every absent ImageIO name sits behind a guard that is off")
    absent_case("a tree whose header defines no HDR block lets the gain map file be absent", GAIN_MAP, 0,
                [f"note: {GAIN_MAP} is not under", "Result: PASS (skipped)"], None, no_macro)
    absent_case("a tree whose header defines no HDR block answers 3 for --needs-gate", GAIN_MAP, 3,
                "not needed: only 8 of the 9 listed consumer files were read", None, no_macro, "--needs-gate")

    # The file-local excuse. This header defines the two CGImageSource blocks and no HDR block, and
    # ImageDecoderCG.cpp carries only HDR-guarded names, so a rule that reads that file's own guards
    # excuses it and its references leave coverage unseen. The tree still spells an HDR name in
    # GraphicsContextCG.cpp, which is what makes the absence a finding: the surface is live, so the
    # file that carries it cannot be gone without the gate losing a scan.
    hdr_site = "#if HAVE(SUPPORT_HDR_DISPLAY_APIS)\n" + SITE + "#endif\n"
    absent_case("a file guarded by a macro without a block is a finding while its names are live",
                "WebCore/platform/graphics/cg/ImageDecoderCG.cpp", 1,
                ["FAIL WebCore/platform/graphics/cg/ImageDecoderCG.cpp: not found under",
                 "so its absent ImageIO names are not checked"],
                "ok   every absent ImageIO name sits behind a guard that is off", SOURCES_ONLY,
                consumers={"WebCore/platform/graphics/cg/GraphicsContextCG.cpp": hdr_site})
    absent_case("that absence cannot be told for --needs-gate",
                "WebCore/platform/graphics/cg/ImageDecoderCG.cpp", 1,
                "cannot tell: WebCore/platform/graphics/cg/ImageDecoderCG.cpp is not under",
                None, SOURCES_ONLY, "--needs-gate",
                consumers={"WebCore/platform/graphics/cg/GraphicsContextCG.cpp": hdr_site})
    # The same absence with no HDR name anywhere in the tree is still excused: that is the 18.3.1
    # shape, and excusing it is what keeps that tree green.
    absent_case("that absence is excused when the tree spells none of its names",
                "WebCore/platform/graphics/cg/ImageDecoderCG.cpp", 0,
                ["note: WebCore/platform/graphics/cg/ImageDecoderCG.cpp is not under",
                 "Result: PASS"], "FAIL", SOURCES_ONLY)

    # The SKIP branch has no guard to compare against, so its note must not claim the tree holds no
    # trace of the missing file's names. This tree spells an HDR name in a listed file that exists,
    # which makes that claim false; the note may only say the header defines no gate macro.
    absent_case("a SKIP note with a live name makes no tree-evidence claim", GAIN_MAP, 0,
                [f"note: {GAIN_MAP} is not under", "so there is no guard to check it against",
                 "Result: PASS (skipped)"],
                "still spells a name it can carry", no_macro,
                consumers={"WebCore/platform/graphics/cg/GraphicsContextCG.cpp": hdr_site})

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
