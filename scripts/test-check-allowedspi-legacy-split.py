#!/usr/bin/env python3
"""Regression tests for scripts/check-allowedspi-legacy-split.py.

The fixtures are minimal AllowedSPI-legacy.toml files, so every case runs without Xcode, a WebKit
tree or network access. The four cases the precheck loop depends on come first:

  a toml that does not exist answers 3 under --needs-patch, because the 18.3.1 tree has none;
  a toml that exists and cannot be opened answers 1 with a one-line diagnostic, not a traceback;
  a toml still holding an ungated name answers 0 under --needs-patch, so the patch is applied;
  a toml already carrying the four gated blocks answers 3, so the patch is skipped.

The unreadable case chmods its fixture to 000 and checks that this uid really cannot read it before
asserting; on a uid that reads through the permission bits the case prints a skip instead of failing
for the environment.

Usage: python3 scripts/test-check-allowedspi-legacy-split.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SCRIPT = SCRIPTS / "check-allowedspi-legacy-split.py"

# The 626 shape before the patch: one block with no requires-os clause holding every name. The audit
# reports each one as "not used" at a 16.1 deployment target, which is run 49002233461's failure.
UNGATED = """\
[[legacy]]
classes = [
    "PKDisbursementPaymentRequest",
]
selectors = [
    { name = "initWithMediaEnvironment:", class = "AVVideoCaptureSource" },
    { name = "_useEnhancedPrivacyMode", class = "NSMutableURLRequest" },
    { name = "_setUseEnhancedPrivacyMode:", class = "NSMutableURLRequest" },
]
symbols = [
    "UIAccessibilityAcceptedInlineTextCompletion",
    "UIAccessibilityInlineTextCompletion",
]
"""

# The patched shape: four blocks, the class and the media selector alone, the two symbols together
# and the two privacy selectors together, each gated on iOS 17.0.
GATED = """\
[[legacy]]
classes = [
    "PKDisbursementPaymentRequest",
]
requires-os = ["iOS >= 17.00"]

[[legacy]]
selectors = [
    { name = "initWithMediaEnvironment:", class = "AVVideoCaptureSource" },
]
requires-os = ["iOS >= 17.00"]

[[legacy]]
symbols = [
    "UIAccessibilityAcceptedInlineTextCompletion",
    "UIAccessibilityInlineTextCompletion",
]
requires-os = ["iOS >= 17.00"]

[[legacy]]
selectors = [
    { name = "_useEnhancedPrivacyMode", class = "NSMutableURLRequest" },
    { name = "_setUseEnhancedPrivacyMode:", class = "NSMutableURLRequest" },
]
requires-os = ["iOS >= 17.00"]
"""

failures: list[str] = []


def run(path: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--toml", str(path), *arguments],
        capture_output=True, text=True,
    )


def case(label: str, text: str, expected_status: int,
         expected: str | tuple[str, ...], *arguments: str) -> None:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "AllowedSPI-legacy.toml"
        path.write_text(text, encoding="utf-8")
        result = run(path, *arguments)
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    print(f"PASS {label}")


def case_missing_file() -> None:
    """The 18.3.1 tree has no such file, so both modes have to answer "not needed" there."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "AllowedSPI-legacy.toml"
        precheck = run(path, "--needs-patch")
        plain = run(path)
    if precheck.returncode != 3 or "does not exist" not in precheck.stdout:
        failures.append(f"a missing toml must answer 3 under --needs-patch, exit "
                        f"{precheck.returncode}\n{precheck.stdout}{precheck.stderr}")
        return
    if plain.returncode != 0 or "SKIP:" not in plain.stdout:
        failures.append(f"a missing toml must skip in the plain mode, exit {plain.returncode}"
                        f"\n{plain.stdout}{plain.stderr}")
        return
    print("PASS a missing toml answers 3 under --needs-patch and skips in the plain mode")


def case_unreadable_file() -> None:
    """An existing toml that cannot be opened must answer 1, not "needs patch" (0) or a traceback.

    --needs-patch reads 0 as "the patch is required", so an unreadable file folded into the failure
    list would send the run on with a gate nobody decided. The exit has to be 1 in both modes.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "AllowedSPI-legacy.toml"
        path.write_text(GATED, encoding="utf-8")
        path.chmod(0o000)
        try:
            try:
                path.open("rb").close()
            except OSError:
                pass
            else:
                # A uid that bypasses the permission bits (root on a container runner) cannot
                # produce the case, and asserting on it would fail for the environment rather than
                # for the checker.
                print("SKIP an unreadable toml: this uid reads through mode 000")
                return
            results = {mode: run(path, *mode) for mode in (("--needs-patch",), ())}
        finally:
            path.chmod(0o644)
    for mode, result in results.items():
        label = mode[0] if mode else "plain mode"
        combined = result.stdout + result.stderr
        problems = []
        if result.returncode != 1:
            problems.append(f"exit {result.returncode}, expected 1")
        if "Traceback" in combined:
            problems.append("a traceback replaced the diagnostic")
        if "cannot read" not in combined or "permission denied" not in combined.lower():
            problems.append("the one-line read diagnostic is missing")
        if mode and "neither answer is known" not in combined:
            problems.append("the precheck note that this must not read as a skip is missing")
        if problems:
            failures.append(f"an unreadable toml ({label}) must fail with a diagnostic: "
                            f"{', '.join(problems)}\n{combined}")
            return
    print("PASS an unreadable toml answers 1 with a diagnostic in both modes")


def main() -> int:
    case("--needs-patch says an ungated toml needs the patch",
         UNGATED, 0, "NEEDS PATCH:", "--needs-patch")
    case("the plain mode fails an ungated toml and names a name",
         UNGATED, 1, ("FAIL:", "PKDisbursementPaymentRequest", "requires-os"))
    case("--needs-patch says the gated toml needs no patch",
         GATED, 3, "no patch needed", "--needs-patch")
    case("the plain mode passes the gated toml",
         GATED, 0, ("OK:", "4 [[legacy]] block(s), 4 with requires-os"))
    # A name moved into a gated block of its own satisfies the per-name rule but not the grouping
    # the patch writes, so the split is asserted as a shape rather than one entry at a time.
    case("--needs-patch asks for the patch when the two symbols are split apart",
         GATED.replace(
             'symbols = [\n    "UIAccessibilityAcceptedInlineTextCompletion",\n'
             '    "UIAccessibilityInlineTextCompletion",\n]\nrequires-os = ["iOS >= 17.00"]',
             'symbols = [\n    "UIAccessibilityAcceptedInlineTextCompletion",\n]\n'
             'requires-os = ["iOS >= 17.00"]\n\n[[legacy]]\nsymbols = [\n'
             '    "UIAccessibilityInlineTextCompletion",\n]\nrequires-os = ["iOS >= 17.00"]'),
         0, "different blocks", "--needs-patch")
    # A key the checker cannot classify fails closed: passing the block unread would let a gate this
    # script never saw decide the audit.
    case("--needs-patch asks for the patch when a block carries an unknown key",
         GATED + '\n[[legacy]]\nclasses = ["SomethingElse"]\nrequires-os-and-more = ["iOS >= 17.00"]\n',
         0, "cannot classify", "--needs-patch")

    case_missing_file()
    case_unreadable_file()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
