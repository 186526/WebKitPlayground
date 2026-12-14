#!/usr/bin/env python3
"""Regression tests for scripts/check-ui-glass-effect-gate.py.

The negated arms come first. A branch that opens by turning the macro off is the arm where the
glass-button send still compiles on a 16.1 target, so the scan must report it. Eight spellings are
pinned: the plain `!HAVE(UI_GLASS_EFFECT)` one, the two parenthesised forms, the bare macro name,
and the three comparison shapes that spell the same arm without a leading `!`. The first version of
NEGATED_GUARD matched only a leading `!` immediately followed by HAVE(...) or defined(...), so six of
these eight arms read as guarded; each case here fails if that regresses.

The positive shapes follow, then the two branch-walk cases: a send in an `#else` arm is unguarded and
a send outside any guard is unguarded, while a positive `#elif` arm and a send under a strapped guard
stay guarded. Every fixture writes its own PlatformHave.h, so nothing here reads a WebKit checkout.

Usage: python3 scripts/test-check-ui-glass-effect-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-ui-glass-effect-gate.py"
MACRO = "HAVE_UI_GLASS_EFFECT"

# The patched shape: every deployment target below 26.0 answers 0, so the macro table passes and a
# failure can only come from the send scan.
PLATFORM_HAVE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

#if !defined(HAVE_UI_GLASS_EFFECT) \\
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \\
    || PLATFORM(APPLETV))
#define HAVE_UI_GLASS_EFFECT 1
#endif
"""

HEADER = """\
#import "config.h"

- (void)build
{
    RetainPtr<UIButtonConfiguration> buttonConfiguration;
    if (shouldUseBlurEffectForBackdrop) {
        buttonConfiguration = [UIButtonConfiguration plainButtonConfiguration];
    } else {
__ARM__
    }
}
"""

SEND = "        buttonConfiguration = [UIButtonConfiguration glassButtonConfiguration];"
CONSUMER = "WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm"

failures: list[str] = []


def send_lines(arm: str) -> list[int]:
    """Return the fixture line numbers of the glass-button send for this arm."""
    source = HEADER.replace("__ARM__", arm).splitlines()
    return [number for number, line in enumerate(source, 1) if line == SEND]


def reported(arm: str, index: int = 0) -> list[str]:
    """Return the output fragments for a send at `index` in this arm being reported."""
    return [f"FAIL unguarded {MACRO} consumer at {CONSUMER}:{send_lines(arm)[index]}:", "Result: FAIL"]


def write_tree(root: Path, arm: str) -> tuple[Path, Path]:
    platform_have = root / "Source/WTF/wtf/PlatformHave.h"
    platform_have.parent.mkdir(parents=True)
    platform_have.write_text(PLATFORM_HAVE, encoding="utf-8")
    source = root / "Source" / CONSUMER
    source.parent.mkdir(parents=True)
    source.write_text(HEADER.replace("__ARM__", arm), encoding="utf-8")
    return platform_have, root / "Source"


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


def case(label: str, arm: str, expected_status: int, expected: str | tuple[str, ...],
         absent: str | None = None, *arguments: str) -> None:
    with tempfile.TemporaryDirectory(prefix="ui-glass-effect-gate-test-") as directory:
        platform_have, source_root = write_tree(Path(directory), arm)
        check(label, run(platform_have, source_root, *arguments), expected_status, expected, absent)


NO_MACRO_HEADER = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

#if PLATFORM(IOS)
#define HAVE_SOME_OTHER_MACRO 1
#endif
"""


def absent_case(label: str, platform_have: str, expected_status: int,
                expected: str | tuple[str, ...], absent_fragment: str | None = None,
                *arguments: str) -> None:
    """Run against a source root that holds no consumer file at all."""
    with tempfile.TemporaryDirectory(prefix="ui-glass-effect-gate-test-") as directory:
        header, source_root = write_tree(Path(directory), "")
        header.write_text(platform_have, encoding="utf-8")
        (source_root / CONSUMER).unlink()
        check(label, run(header, source_root, *arguments), expected_status, expected, absent_fragment)


def main() -> int:
    # The eight spellings that open the arm where the macro is 0. The bare macro name is the one a
    # NEGATED_GUARD built only out of HAVE(...) and defined(...) misses, because GUARD matches it and
    # the leading `!` is not immediately followed by either of those two shapes.
    arm = "#if !HAVE(UI_GLASS_EFFECT)\n" + SEND + "\n#endif"
    case("a send under #if !HAVE(UI_GLASS_EFFECT) is unguarded", arm, 1, reported(arm))
    arm = "#if (!HAVE(UI_GLASS_EFFECT))\n" + SEND + "\n#endif"
    case("a send under #if (!HAVE(UI_GLASS_EFFECT)) is unguarded", arm, 1, reported(arm))
    arm = "#if !(HAVE(UI_GLASS_EFFECT))\n" + SEND + "\n#endif"
    case("a send under #if !(HAVE(UI_GLASS_EFFECT)) is unguarded", arm, 1, reported(arm))
    arm = "#if !HAVE_UI_GLASS_EFFECT\n" + SEND + "\n#endif"
    case("a send under #if !HAVE_UI_GLASS_EFFECT is unguarded", arm, 1, reported(arm))
    arm = "#if HAVE(UI_GLASS_EFFECT) == 0\n" + SEND + "\n#endif"
    case("a send under #if HAVE(UI_GLASS_EFFECT) == 0 is unguarded", arm, 1, reported(arm))
    arm = "#if HAVE_UI_GLASS_EFFECT == 0\n" + SEND + "\n#endif"
    case("a send under #if HAVE_UI_GLASS_EFFECT == 0 is unguarded", arm, 1, reported(arm))
    arm = "#if 0 == HAVE_UI_GLASS_EFFECT\n" + SEND + "\n#endif"
    case("a send under #if 0 == HAVE_UI_GLASS_EFFECT is unguarded", arm, 1, reported(arm))
    arm = "#if !defined(HAVE_UI_GLASS_EFFECT)\n" + SEND + "\n#endif"
    case("a send under #if !defined(HAVE_UI_GLASS_EFFECT) is unguarded", arm, 1, reported(arm))

    # The two remaining off-arm spellings, one of them under #elif.
    arm = "#ifndef HAVE_UI_GLASS_EFFECT\n" + SEND + "\n#endif"
    case("a send under #ifndef HAVE_UI_GLASS_EFFECT is unguarded", arm, 1, reported(arm))
    arm = "#if PLATFORM(IOS)\n#elif !HAVE_UI_GLASS_EFFECT\n" + SEND + "\n#endif"
    case("a send under #elif !HAVE_UI_GLASS_EFFECT is unguarded", arm, 1, reported(arm))

    # The positive shapes must keep passing.
    arm = "#if HAVE(UI_GLASS_EFFECT)\n" + SEND + "\n#endif"
    case("a send under #if HAVE(UI_GLASS_EFFECT) is guarded", arm, 0,
         ["ok   every consumer sits behind " + MACRO, "Result: PASS"])
    arm = "#if PLATFORM(IOS)\n#elif HAVE(UI_GLASS_EFFECT)\n" + SEND + "\n#endif"
    case("a send under #elif HAVE(UI_GLASS_EFFECT) is guarded", arm, 0, "Result: PASS")
    arm = "#if HAVE_UI_GLASS_EFFECT\n" + SEND + "\n#endif"
    case("a send under #if HAVE_UI_GLASS_EFFECT is guarded", arm, 0, "Result: PASS")
    arm = ("#if HAVE(UI_GLASS_EFFECT)\n#if ENABLE(CONTENT_INSET_BACKGROUND_FILL)\n" + SEND
           + "\n#endif\n#endif")
    case("a send under a strapped guard is guarded", arm, 0, "Result: PASS")
    arm = "#if HAVE(UI_GLASS_EFFECT) && ENABLE(CONTENT_INSET_BACKGROUND_FILL)\n" + SEND + "\n#endif"
    case("a conjunction starting with HAVE(UI_GLASS_EFFECT) is guarded", arm, 0, "Result: PASS")

    # The branch walk, which the regex alone does not decide: an #else arm and a bare send report,
    # a positive #elif arm does not.
    arm = "#if HAVE(UI_GLASS_EFFECT)\n#else\n" + SEND + "\n#endif"
    case("a send in the #else arm is unguarded", arm, 1, reported(arm))
    arm = SEND
    case("a send outside any guard is unguarded", arm, 1, reported(arm))
    arm = "#if HAVE(UI_GLASS_EFFECT)\n" + SEND + "\n#endif\n" + SEND
    case("a guarded send does not cover an unguarded one", arm, 1, reported(arm, 1),
         CONSUMER + f":{send_lines(arm)[0]}:")

    # --needs-gate answers 0 for the same tree, so the workflow's precheck does not skip the patch.
    arm = "#if !HAVE(UI_GLASS_EFFECT)\n" + SEND + "\n#endif"
    case("--needs-gate reports the negated arm as needing the patch", arm, 0,
         f"needed: unguarded glass-button send at {CONSUMER}:{send_lines(arm)[0]}:", None,
         "--needs-gate")

    # A tree that defines the macro but lost the consumer file cannot be checked. The plain run names
    # the file and exits 1, and --needs-gate answers 1 instead of the "not needed" 3 the workflow
    # would read as permission to skip the patch.
    absent_case("an absent consumer file is a finding", PLATFORM_HAVE, 1,
                (f"FAIL {CONSUMER}: not found under", "so its consumer lines are not checked",
                 "FAIL no listed consumer file exists under"),
                "ok   every consumer sits behind")
    absent_case("an absent consumer file cannot be told for --needs-gate", PLATFORM_HAVE, 1,
                f"cannot tell: {CONSUMER} is not under", "not needed: every glass-button send",
                "--needs-gate")

    # Without the macro the absent file is the 18.3.1 shape: a note, then the documented skip.
    absent_case("an absent consumer file in a tree with no macro is noted and skipped", NO_MACRO_HEADER, 0,
                (f"note: {CONSUMER} is not under", "Result: PASS (skipped)"))
    absent_case("an absent consumer file in a tree with no macro needs no patch", NO_MACRO_HEADER, 3,
                f"not needed: no listed consumer file exists under", None, "--needs-gate")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
