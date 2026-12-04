#!/usr/bin/env python3
"""Exercise the helper-spawn gate through the device deb packaging command.

Each marker is one independently lost capability, so every subset of the three
is a case.  The gate's message has to name the side that went missing, because
an operator reading the failure decides from it which patch to re-apply.
"""

import runpy
import tempfile
from itertools import combinations
from pathlib import Path


UI_MARKER = "posix_spawnattr_set_registered_ports_np"
HELPER_MARKER = "Exiting: no XPC client connection from registered ports"
DEBUG_MARK_MARKER = "Could not mark helper %d debugged"
MARKERS = (UI_MARKER, HELPER_MARKER, DEBUG_MARK_MARKER)
SIDES = {UI_MARKER: "UI", HELPER_MARKER: "helper", DEBUG_MARK_MARKER: "debug-mark"}


def case_name(present: tuple[str, ...]) -> str:
    return "+".join(SIDES[marker] for marker in present) if present else "none"


def main() -> None:
    fixtures = runpy.run_path(str(Path(__file__).with_name("test-package-webkit-device-deb.py")))
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        fixtures["write_shims"](bin_dir)
        product = fixtures["build_product"](root)
        binary = product / "WebKit.framework" / "WebKit"
        original = binary.read_bytes()
        offset = fixtures["TEXT_OFFSET"]
        # The fixture's marker block sits at the start of __text.  Clear the whole
        # block before each splice, otherwise a shorter content leaves the tail of
        # the previous block behind and a marker reads as present when it is not.
        block_end = offset + len(fixtures["WEBKIT_SPAWN_MARKERS"])
        image = bytearray(original)
        image[offset:block_end] = b"\0" * (block_end - offset)
        blank = bytes(image)
        cases = [
            present
            for size in range(len(MARKERS) + 1)
            for present in combinations(MARKERS, size)
        ]
        for present in cases:
            label = case_name(present)
            strings = (*present, "WKWebsiteDataTypeCookies")
            if present:
                strings += ("WK_HELPER_LAUNCH_MODE",)
            content = b"\0".join(text.encode("ascii") for text in strings)
            binary.write_bytes(blank[:offset] + content + blank[offset + len(content):])
            output = root / f"helper-spawn-{label}.deb"
            result = fixtures["run_script"](product, output, "--rootless", bin_dir)
            diagnostics = f"{label}:\n{result.stdout}{result.stderr}"
            missing = [marker for marker in MARKERS if marker not in present]
            if not missing:
                assert result.returncode == 0 and output.is_file(), diagnostics
                print(f"PASS {label}: accepted")
                continue
            assert result.returncode != 0 and not output.exists(), diagnostics
            assert "/Library/Frameworks/WebKit.framework/WebKit" in result.stderr, diagnostics
            for marker in MARKERS:
                assert marker in result.stderr, diagnostics
            for marker in missing:
                named = f"{SIDES[marker]}: {marker}"
                assert named in result.stderr, diagnostics
            for marker in MARKERS:
                if marker not in missing:
                    assert f"{SIDES[marker]}: {marker}" not in result.stderr, diagnostics
            print(f"PASS {label}: rejected naming {', '.join(SIDES[m] for m in missing)}")
    print("helper-spawn packaging cases pass")


if __name__ == "__main__":
    main()
