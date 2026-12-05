#!/usr/bin/env python3
"""Regression tests for dopamine-basebin/count-branch-calls.py.

The script exists because the CI step that asserts 0003 reached the shipped launchdhook used to
shell out to `llvm-objdump`, which a macos-15 runner does not carry: the pipeline counted 0 and the
step failed on a binary that does carry the calls.  A counter that silently returns 0 is the exact
failure this replaces, so the tests build synthetic images where the answer is known and check the
number, not just that the script ran.

What is pinned:

  - six `bl` instructions to the callee are counted as six, and a `bl` to a different target, a
    `b` to the callee, and a `blr` are not counted;
  - a forward and a backward call both resolve, so sign extension of imm26 is exercised;
  - the scan stops at the next function, so a call in the following function is not counted;
  - a defined-symbol requirement: an undefined entry with value 0 does not turn every branch whose
    target is 0 into a hit;
  - --min fails below the threshold and succeeds at it;
  - the fat wrapper is read, and --arch selects one slice.

The image is built here rather than checked in, so nothing here needs clang, LLVM, or a device.

Usage: python3 dopamine-basebin/test-count-branch-calls.py
"""
from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "count-branch-calls.py"

ARM64_CPUTYPE = 0x0100000C
ARM64_SUBTYPE = 0
ARM64E_SUBTYPE = 2

LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2

BL = 0x94000000
B = 0x14000000

TEXT_VMADDR = 0x1000
TEXT_FILESIZE = 0x4000


def bl_to(instruction_addr: int, target_addr: int) -> int:
    delta = (target_addr - instruction_addr) >> 2
    assert -(1 << 25) <= delta < (1 << 25), "call out of range for the fixture"
    return BL | (delta & 0x03FFFFFF)


def build_image(
    text: bytes,
    symbols: list[tuple[str, int]],
    cputype: int = ARM64_CPUTYPE,
    cpusubtype: int = ARM64_SUBTYPE,
    undefined: tuple[str, ...] = (),
) -> bytes:
    """One thin arm64 Mach-O with a single __TEXT segment and a symbol table."""
    seg_cmdsize = 72
    symtab_cmdsize = 24
    ncmds = 2
    header_size = 32

    text_off = header_size + seg_cmdsize + symtab_cmdsize
    symtab_off = text_off + len(text)
    strtab = b"\0"
    entries = []
    for name, value in symbols:
        strtab += name.encode() + b"\0"
        n_strx = strtab.index(name.encode(), 1)
        entries.append((n_strx, 0x0F, 1, 0, value))  # N_SECT | N_EXT
    for name in undefined:
        strtab += name.encode() + b"\0"
        n_strx = strtab.index(name.encode(), 1)
        entries.append((n_strx, 0x01, 0, 0, 0))  # N_UNDF | N_EXT

    symtab = b"".join(struct.pack("<IBBHQ", *entry) for entry in entries)
    strtab_off = symtab_off + len(symtab)

    out = bytearray()
    out += struct.pack("<IiiIIIII", 0xFEEDFACF, cputype, cpusubtype, 0, ncmds, seg_cmdsize + symtab_cmdsize, 0, 0)
    # LC_SEGMENT_64 __TEXT
    out += struct.pack("<II", LC_SEGMENT_64, seg_cmdsize)
    out += b"__TEXT\0".ljust(16, b"\0")
    # `__TEXT` claims file offset 0 in a real Mach-O, but this fixture writes the header first; the
    # segment has to describe where the bytes actually are, or the address mapping lands in the
    # header and every scan counts 0.
    out += struct.pack("<QQQQiiII", TEXT_VMADDR, TEXT_FILESIZE, text_off, len(text), 5, 5, 0, 0)
    # LC_SYMTAB
    out += struct.pack("<IIIIII", LC_SYMTAB, symtab_cmdsize, symtab_off, len(entries), strtab_off, len(strtab))
    assert len(out) == header_size + seg_cmdsize + symtab_cmdsize
    out += text
    out += symtab
    out += strtab
    return bytes(out).ljust(TEXT_FILESIZE, b"\0")


def wrap_fat(slices: list[tuple[int, int, bytes]]) -> bytes:
    out = bytearray(struct.pack(">II", 0xCAFEBABE, len(slices)))
    offset = 8 + 20 * len(slices)
    body = bytearray()
    for cputype, cpusubtype, data in slices:
        out += struct.pack(">IIIII", cputype, cpusubtype, offset + len(body), len(data), 12)
        body += data
    return bytes(out + body)


def run(binary: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(binary), "caller", "callee", *extra],
        capture_output=True,
        text=True,
    )


def main() -> int:
    failures = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        if ok:
            print(f"PASS: {name}")
        else:
            failures += 1
            print(f"FAIL: {name}" + (f" ({detail})" if detail else ""))

    caller_vmaddr = TEXT_VMADDR
    # The callee has to sit outside the caller's extent, because the extent is measured to the next
    # defined symbol.  A callee defined in the middle of the caller would end the scan there and
    # every call after it would go uncounted -- which is how the first fixture produced 0.
    callee_vmaddr = TEXT_VMADDR + 0x800
    after_vmaddr = TEXT_VMADDR + 0x500

    text = bytearray(0xA00)
    # Six calls to callee: three forward from the top, three backward from after the callee.
    for index in range(3):
        addr = caller_vmaddr + index * 4
        struct.pack_into("<I", text, addr - TEXT_VMADDR, bl_to(addr, callee_vmaddr))
    for index in range(3):
        addr = caller_vmaddr + 0x300 + index * 4
        struct.pack_into("<I", text, addr - TEXT_VMADDR, bl_to(addr, callee_vmaddr))
    # Not counted: a branch to a third function, a plain b, a register branch.
    other_vmaddr = TEXT_VMADDR + 0x600
    struct.pack_into("<I", text, 0x100, bl_to(caller_vmaddr + 0x100, other_vmaddr))
    struct.pack_into("<I", text, 0x104, (B | (((callee_vmaddr - (caller_vmaddr + 0x104)) >> 2) & 0x03FFFFFF)))
    struct.pack_into("<I", text, 0x108, 0xD63F0100)  # blr x8
    # A call inside the following function, which must not be attributed to the caller.
    struct.pack_into("<I", text, after_vmaddr - TEXT_VMADDR, bl_to(after_vmaddr, callee_vmaddr))

    image = build_image(
        bytes(text),
        symbols=[
            ("_caller", caller_vmaddr),
            ("_callee", callee_vmaddr),
            ("_after", after_vmaddr),
            ("_other", other_vmaddr),
        ],
    )

    with tempfile.TemporaryDirectory(prefix="branch-calls-") as tmp:
        path = Path(tmp) / "fixture.dylib"
        path.write_bytes(image)

        result = run(path)
        check("six calls are counted", " 6 callee calls " in result.stdout, result.stdout.strip())
        check("exit 0 without --min", result.returncode == 0, result.stderr.strip())

        result = run(path, "--min", "6")
        check("--min 6 passes at 6", result.returncode == 0, result.stderr.strip())

        result = run(path, "--min", "7")
        check("--min 7 fails at 6", result.returncode == 1, result.stdout.strip())
        check("the failure names the count", "below the required 7" in result.stderr, result.stderr.strip())

        # An undefined entry named like the callee must not be used as a target: it would point at
        # address 0 and turn unrelated branches into hits.
        undefined_image = build_image(
            bytes(text),
            symbols=[("_caller", caller_vmaddr), ("_callee", callee_vmaddr), ("_after", after_vmaddr)],
            undefined=("_callee_undefined",),
        )
        path.write_bytes(undefined_image)
        result = run(path)
        check("an undefined symbol does not add hits", " 6 callee calls " in result.stdout, result.stdout)

        # Missing callee is an error, not a zero.
        path.write_bytes(build_image(bytes(text), symbols=[("_caller", caller_vmaddr)]))
        result = run(path)
        check("a missing callee is an error", result.returncode == 1 and "no defined symbol" in result.stderr, result.stdout)

        # The fat wrapper, and --arch selecting one slice.  The arm64e slice carries one call only.
        sparse = bytearray(0xA00)
        struct.pack_into("<I", sparse, 0, bl_to(caller_vmaddr, callee_vmaddr))
        sparse_image = build_image(
            bytes(sparse),
            symbols=[("_caller", caller_vmaddr), ("_callee", callee_vmaddr)],
            cpusubtype=ARM64E_SUBTYPE,
        )
        fat = wrap_fat([(ARM64_CPUTYPE, ARM64_SUBTYPE, image), (ARM64_CPUTYPE, ARM64E_SUBTYPE, sparse_image)])
        path.write_bytes(fat)

        result = run(path)
        check("both slices are read", "arm64:  6 callee calls" in result.stdout or "arm64: 6 callee calls" in result.stdout, result.stdout)
        check("the arm64e slice is read", "arm64e: 1 callee calls" in result.stdout, result.stdout)

        result = run(path, "--arch", "arm64e")
        check("--arch picks one slice", "arm64e: 1 callee calls" in result.stdout and "arm64: " not in result.stdout, result.stdout)

        result = run(path, "--arch", "arm64")
        check("--arch arm64 excludes arm64e", "arm64e" not in result.stdout, result.stdout)

        result = run(path, "--arch", "x86_64")
        check("an unmatched --arch is an error", result.returncode == 1, result.stdout)

    print(f"\n{failures} failure(s)" if failures else "\nALL PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
