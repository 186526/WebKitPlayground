#!/usr/bin/env python3
"""Require the CoreGraphics SPI allowlist hunk to apply after the ImageIO allowlist hunk.

Both patches edit Source/WebKit/Configurations/AllowedSPI-legacy.toml, and until this test was
written the two hunks could not both land. The ImageIO patch removes
CGImageSourceDisableHardwareDecoding and CGImageSourceEnableRestrictedDecoding and keeps
CGPDFPageLayoutGetAreaOfInterestAtPoint as a context line; the SPI-audit patch deleted that context
line and kept the two CGImageSource names as its own context. Whichever hunk went first broke the
other, so CI run 49125272640 stopped at step 17 with "REQUIRED PATCH DOES NOT APPLY" before any
compilation started.

The SPI-audit hunk now anchors on symbols neither patch edits: CGPDFDocumentIsTaggedPDF above the
deleted line, and CGSVGDocumentCreateFromData, FBSActivateForEventOptionTypeBackgroundContentFetching,
FBSOpenApplicationOptionKeyActivateForEvent, FBSOpenApplicationOptionKeyPayloadOptions below it. The
coupling is one-directional afterwards:

  the SPI-audit hunk applies after the ImageIO hunk, which is the order the workflow uses;
  the SPI-audit hunk also applies to a pristine tree with no ImageIO hunk at all;
  the ImageIO hunk still lists CGPDFPageLayoutGetAreaOfInterestAtPoint as context, so it still
  requires the SPI-audit hunk to sort after it.

The last point is a property of patches/ios16-imageio-hdr-surface-gate.patch, not of this patch, so
the reverse order stays a recorded failure rather than something this test demands. The case that
pins it asserts the cause as well as the exit code, and the sort-order case turns the assumption the
fix rests on into a checked fact.

Every case builds its own fixture from a small synthetic toml that carries the surrounding symbol
names, so nothing here reads a WebKit checkout. The two hunks are extracted from the patch files
themselves rather than retyped, so an edit to either patch is measured as it stands.

Usage: python3 scripts/test-check-coregraphics-spi-allowlist-order.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PARENT = Path(__file__).resolve().parent.parent
PATCHES = PARENT / "patches"

IMAGEIO = PATCHES / "ios16-imageio-hdr-surface-gate.patch"
SPI_AUDIT = PATCHES / "ios16-spi-audit-legacy-coregraphics-symbols.patch"
SPLIT = PATCHES / "ios16-spi-audit-legacy-allowlist-split.patch"

# The only file the two hunks under test edit.
ALLOWLIST = "Source/WebKit/Configurations/AllowedSPI-legacy.toml"

# The two names the ImageIO hunk removes and the SPI-audit hunk used to list as context. Their
# absence from the SPI-audit hunk is what makes it independent of that patch.
REMOVED_BY_IMAGEIO = ("CGImageSourceDisableHardwareDecoding", "CGImageSourceEnableRestrictedDecoding")

# The synthetic toml the cases start from. The head block carries every symbol the two hunks name,
# in the order the 626 file has them, so the hunks are located by the text they expect. The tail
# block is the last [[legacy]] table in the 626 file, which both patches append their new blocks
# after. Line numbers in the fixture do not matter: git apply locates a hunk by its context, not by
# the range in its header.
PRISTINE = """\
[[legacy]]
symbols = [
    "CFHTTPCookieStorageGetCookieAcceptPolicy",
    "CFHTTPCookieStorageScheduleWithRunLoop",
    "CGEnterLockdownModeForPDF",
    "CGImageSourceDisableHardwareDecoding",
    "CGImageSourceEnableRestrictedDecoding",
    "CGPDFDocumentIsTaggedPDF",
    "CGPDFPageLayoutGetAreaOfInterestAtPoint",
    "CGSVGDocumentCreateFromData",
    "FBSActivateForEventOptionTypeBackgroundContentFetching",
    "FBSOpenApplicationOptionKeyActivateForEvent",
    "FBSOpenApplicationOptionKeyPayloadOptions",
    "FBSOpenApplicationOptionKeyPayloadURL",
]

[[legacy]]
symbols = [
    "CGImageSetCachingFlags",
]
requires = ["ENABLE_GPU_PROCESS_MODEL"]
"""

# The shape the SPI-audit hunk carried before this change. Applying it after the ImageIO hunk must
# fail, because the two context lines it expects are the two lines that hunk removes. This literal
# is the regression: a future edit that restores this context turns the ImageIO-first case red.
OLD_SPI_AUDIT_HUNK = f"""\
--- a/{ALLOWLIST}
+++ b/{ALLOWLIST}
@@ -740,7 +740,6 @@ symbols = [
     "CGImageSourceDisableHardwareDecoding",
     "CGImageSourceEnableRestrictedDecoding",
     "CGPDFDocumentIsTaggedPDF",
-    "CGPDFPageLayoutGetAreaOfInterestAtPoint",
     "CGSVGDocumentCreateFromData",
     "FBSActivateForEventOptionTypeBackgroundContentFetching",
     "FBSOpenApplicationOptionKeyActivateForEvent",
"""

failures: list[str] = []


def file_section(patch: Path, path: str) -> str:
    """Return the diff `patch` carries for `path`, header line included.

    The patch files hold a diff for every file they touch, so the section is what a caller applies
    to a single-fixture tree. A patch without that section is an error rather than a skip: both
    patches must keep editing the WebKit allowlist, or this test is measuring nothing.
    """
    sections = re.split(r"(?m)^(?=diff --git )", patch.read_text(encoding="utf-8"))
    for section in sections:
        if not section.startswith("diff --git "):
            continue
        header = re.match(r"diff --git a/(.+) b/(.+)$", section.splitlines()[0])
        if header and header.group(2) == path:
            return section if section.endswith("\n") else section + "\n"
    raise SystemExit(f"Error: {patch} carries no diff for {path}")


def make_tree(root: Path, text: str) -> Path:
    """Write `text` at the patch's own relative path inside a fresh git repository."""
    tree = root / "tree"
    target = tree / ALLOWLIST
    target.parent.mkdir(parents=True)
    target.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tree, check=True)
    return tree


def apply(tree: Path, diff: str, patch: Path) -> tuple[int, str]:
    """Apply `diff` with the flag the workflow uses, and return its exit code with its output.

    --unidiff-zero is what .github/workflows/build-webkit.yml passes at the apply step. The patch
    path is part of the returned text so a caller can name which patch failed: git reports the file
    it patches, never the patch file.
    """
    patch_file = tree.parent / f"{patch.stem}.patch"
    patch_file.write_text(diff, encoding="utf-8")
    result = subprocess.run(
        ["git", "apply", "--unidiff-zero", "--verbose", str(patch_file)],
        cwd=tree, capture_output=True, text=True, check=False,
        # git translates its diagnostics, so the fragments the cases assert on need a fixed locale.
        env={**os.environ, "LC_ALL": "C", "LANG": "C"},
    )
    return result.returncode, f"{patch.name}: {result.stderr}"


def expect(label: str, result: tuple[int, str], status: int, *fragments: str) -> None:
    code, output = result
    if code != status:
        failures.append(f"{label}: exit {code}, expected {status}\n{output}")
        return
    missing = [fragment for fragment in fragments if fragment not in output]
    if missing:
        failures.append(f"{label}: {missing!r} missing from the output\n{output}")
        return
    print(f"PASS {label}")


def head_block(toml: str) -> str:
    return toml.split("\n\n[[legacy]]", 1)[0]


def case_imageio_then_spi_audit() -> None:
    """The workflow order: the ImageIO hunk lands first, the SPI-audit hunk follows it."""
    with tempfile.TemporaryDirectory(prefix="cg-allowlist-order-") as directory:
        tree = make_tree(Path(directory), PRISTINE)
        expect("the ImageIO allowlist hunk applies to the pristine fixture",
               apply(tree, file_section(IMAGEIO, ALLOWLIST), IMAGEIO), 0)
        after = (tree / ALLOWLIST).read_text(encoding="utf-8")
        if any(name in head_block(after) for name in REMOVED_BY_IMAGEIO):
            failures.append("the ImageIO hunk left a CGImageSource name in the head block")
            return
        expect("the SPI-audit allowlist hunk applies after the ImageIO hunk",
               apply(tree, file_section(SPI_AUDIT, ALLOWLIST), SPI_AUDIT), 0)
        final = (tree / ALLOWLIST).read_text(encoding="utf-8")
        if "CGPDFPageLayoutGetAreaOfInterestAtPoint" not in final.split("requires = ", 1)[-1]:
            failures.append("the SPI-audit hunk did not re-add the name under a gated block")
            return
        if '"CGPDFPageLayoutGetAreaOfInterestAtPoint",' in head_block(final):
            failures.append("the SPI-audit hunk left the name in the ungated head block")
            return
    print("PASS the head block loses the name and the appended block keeps it")


def case_spi_audit_alone() -> None:
    """Without the ImageIO hunk at all: a tree whose allowlist another patch family left alone."""
    with tempfile.TemporaryDirectory(prefix="cg-allowlist-order-") as directory:
        tree = make_tree(Path(directory), PRISTINE)
        expect("the SPI-audit allowlist hunk applies to a pristine tree with no ImageIO hunk",
               apply(tree, file_section(SPI_AUDIT, ALLOWLIST), SPI_AUDIT), 0)


def case_reverse_order_is_recorded() -> None:
    """The reverse order still fails, and the failure is pinned to its cause.

    The blocking line is the CGPDFPageLayoutGetAreaOfInterestAtPoint context in the ImageIO hunk's
    @@ -737,8 +737,6 @@ hunk: the SPI-audit hunk deletes that line, so the ImageIO hunk can no longer match.
    That is a property of patches/ios16-imageio-hdr-surface-gate.patch, which this test does not
    edit; the workflow applies ImageIO at sorted position 18 and this patch at 30, so it never
    reaches this state. Asserting the message as well as the exit code keeps the case green only
    while the failure stays on this line.
    """
    with tempfile.TemporaryDirectory(prefix="cg-allowlist-order-") as directory:
        tree = make_tree(Path(directory), PRISTINE)
        expect("the SPI-audit hunk applies before the ImageIO hunk",
               apply(tree, file_section(SPI_AUDIT, ALLOWLIST), SPI_AUDIT), 0)
        expect("the ImageIO allowlist hunk fails after the SPI-audit hunk",
               apply(tree, file_section(IMAGEIO, ALLOWLIST), IMAGEIO), 1,
               f"{IMAGEIO.name}:", ALLOWLIST, "patch failed")


def case_old_context_regression() -> None:
    """The shape this change removed must fail after the ImageIO hunk.

    This is the exact CI failure: the old SPI-audit context lists the two names the ImageIO hunk
    deletes. It applies to the pristine fixture and fails after the ImageIO hunk, so a future edit
    that restores the old context fails here before it reaches CI.
    """
    with tempfile.TemporaryDirectory(prefix="cg-allowlist-order-") as directory:
        tree = make_tree(Path(directory), PRISTINE)
        expect("the old SPI-audit context still applies to the pristine fixture",
               apply(tree, OLD_SPI_AUDIT_HUNK, SPI_AUDIT), 0)
    with tempfile.TemporaryDirectory(prefix="cg-allowlist-order-") as directory:
        tree = make_tree(Path(directory), PRISTINE)
        expect("the ImageIO allowlist hunk applies before the old SPI-audit context",
               apply(tree, file_section(IMAGEIO, ALLOWLIST), IMAGEIO), 0)
        expect("the old SPI-audit context fails after the ImageIO hunk",
               apply(tree, OLD_SPI_AUDIT_HUNK, SPI_AUDIT), 1, ALLOWLIST, "patch failed")


def case_current_hunk_keeps_the_anchor() -> None:
    """The shipped hunk names the anchors and no longer names what the ImageIO hunk removes."""
    section = file_section(SPI_AUDIT, ALLOWLIST)
    head = section.split("@@ -", 2)[1]
    present = [name for name in REMOVED_BY_IMAGEIO if name in head]
    if present:
        failures.append(
            f"the SPI-audit hunk still lists {present} as context; the ImageIO hunk removes both, "
            f"so the hunk would fail after it")
        return
    for anchor in ("CGPDFDocumentIsTaggedPDF", "CGSVGDocumentCreateFromData",
                   "FBSActivateForEventOptionTypeBackgroundContentFetching",
                   "FBSOpenApplicationOptionKeyActivateForEvent",
                   "FBSOpenApplicationOptionKeyPayloadOptions"):
        if anchor not in head:
            failures.append(f"the SPI-audit hunk no longer carries {anchor} as context")
            return
    print("PASS the SPI-audit hunk anchors on symbols the ImageIO hunk does not edit")


def case_sort_order() -> None:
    """The apply order the fix rests on, derived from the patches the workflow globs.

    .github/workflows/build-webkit.yml runs `for p in patches/*.patch`, which the shell expands in
    sorted order. Both assertions fail loudly if a rename inverts either pair, which otherwise
    surfaces as the CI apply step failing after several minutes of setup.
    """
    order = [patch.name for patch in sorted(PATCHES.glob("*.patch"))]
    for later, earlier_than in ((SPI_AUDIT.name, IMAGEIO.name), (SPI_AUDIT.name, SPLIT.name)):
        if later not in order or earlier_than not in order:
            failures.append(f"{later} or {earlier_than} is missing from {PATCHES}")
            return
        if order.index(earlier_than) > order.index(later):
            failures.append(
                f"{earlier_than} sorts after {later}; the workflow applies the later patch first and "
                f"the hunks were measured in the other order")
            return
    print(f"PASS {IMAGEIO.name} and {SPLIT.name} both sort before {SPI_AUDIT.name}")


def main() -> int:
    for patch in (IMAGEIO, SPI_AUDIT, SPLIT):
        if not patch.is_file():
            print(f"Error: {patch} not found", file=sys.stderr)
            return 1

    case_imageio_then_spi_audit()
    case_spi_audit_alone()
    case_reverse_order_is_recorded()
    case_old_context_regression()
    case_current_hunk_keeps_the_anchor()
    case_sort_order()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
