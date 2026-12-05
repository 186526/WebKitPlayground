#!/usr/bin/env python3
"""Count direct branch calls from one function to another, by decoding the Mach-O itself.

The CI step this serves asserts that 0003's new branch reached the shipped launchdhook.  A string
dump cannot see it: the path component literal is already in launchdhook from 0002, which compiles
systemhook's common.c into the same dylib.  What 0003 adds is calls, so the count has to come from
the emitted instructions.

The first version of that step shelled out to `llvm-objdump --macho --disassemble`.  The macos-15
runner does not carry that name: step 10 only shims `llvm-nm`, and the disassembler is not part of
Xcode's default PATH.  objdump therefore wrote nothing, the pipeline counted 0, and the step failed
with "0 calls, expected at least 6" on a binary that does carry them.  Measured on the artifact from
run 47549461703 with a real disassembler, both slices have exactly 6.

This reads the Mach-O here instead: LC_SYMTAB for the two symbols, LC_SEGMENT_64 for the mapping
from vmaddr to file offset, then a linear scan of the caller's bytes for `bl` instructions whose
target is the callee.  ARM64 `bl` is `100101 imm26`, i.e. (word & 0xFC000000) == 0x94000000, and the
target is the instruction's own address plus imm26 << 2 sign-extended.

Usage:
  count-branch-calls.py BINARY CALLER_SYMBOL CALLEE_SYMBOL [--arch arm64e|arm64] [--min N]

Exits 0 when the count is at least --min (default 0), 1 otherwise, and prints one line per slice.
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

MH_MAGIC_64 = b"\xcf\xfa\xed\xfe"
MH_CIGAM_64 = b"\xfe\xed\xfa\xcf"
MH_MAGIC = b"\xce\xfa\xed\xfe"
MH_CIGAM = b"\xfe\xed\xfa\xce"
FAT_MAGIC = b"\xca\xfe\xba\xbe"
FAT_MAGIC_64 = b"\xca\xfe\xba\xbf"

LC_SEGMENT = 0x1
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2

N_EXT = 0x01
N_TYPE = 0x0E
N_SECT = 0x0E


def read_slices(data: bytes) -> list[tuple[str, bytes]]:
    """Split a thin or universal file into (arch, slice) pairs."""
    magic = data[:4]
    if magic in (MH_MAGIC, MH_MAGIC_64, MH_CIGAM, MH_CIGAM_64):
        return [("thin", data)]
    if magic in (FAT_MAGIC, FAT_MAGIC_64):
        count = struct.unpack(">I", data[4:8])[0]
        entry_size = 32 if magic == FAT_MAGIC_64 else 20
        out = []
        for index in range(count):
            start = 8 + index * entry_size
            entry = data[start : start + entry_size]
            if len(entry) < entry_size:
                raise ValueError("truncated fat header")
            if entry_size == 32:
                cputype, cpusubtype = struct.unpack(">II", entry[0:8])
                offset, size = struct.unpack(">QQ", entry[8:24])
            else:
                cputype, cpusubtype = struct.unpack(">II", entry[0:8])
                offset, size = struct.unpack(">II", entry[8:16])
            out.append((arch_name(cputype, cpusubtype), data[offset : offset + size]))
        return out
    raise ValueError("not a Mach-O file")


def arch_name(cputype: int, cpusubtype: int) -> str:
    if cputype == 0x0100000C:
        return "arm64e" if (cpusubtype & 0xFF) == 2 else "arm64"
    return f"cputype-{cputype:#x}"


def slice_arch(slice_bytes: bytes) -> str:
    cputype, cpusubtype = struct.unpack("<II", slice_bytes[4:12])
    return arch_name(cputype, cpusubtype)


def parse(slice_bytes: bytes) -> tuple[list[tuple[int, int, int, int]], dict[str, int], str]:
    """Return (segments, symbols, endian) for one slice.

    Each segment is (vmaddr, vmsize, fileoff, filesize).  Symbols map name -> n_value, keeping only
    defined section symbols, which is what a `bl` target can be compared against.
    """
    magic = slice_bytes[:4]
    if magic == MH_MAGIC_64:
        endian, is_64 = "<", True
    elif magic == MH_CIGAM_64:
        endian, is_64 = ">", True
    elif magic == MH_MAGIC:
        endian, is_64 = "<", False
    elif magic == MH_CIGAM:
        endian, is_64 = ">", False
    else:
        raise ValueError("slice is not a Mach-O image")

    ncmds = struct.unpack(endian + "I", slice_bytes[16:20])[0]
    offset = 32 if is_64 else 28
    segments: list[tuple[int, int, int, int]] = []
    symtab_off = nsyms = strtab_off = 0

    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack(endian + "II", slice_bytes[offset : offset + 8])
        if cmd == LC_SEGMENT_64:
            vmaddr, vmsize, fileoff, filesize = struct.unpack(
                endian + "QQQQ", slice_bytes[offset + 24 : offset + 56]
            )
            segments.append((vmaddr, vmsize, fileoff, filesize))
        elif cmd == LC_SEGMENT:
            vmaddr, vmsize, fileoff, filesize = struct.unpack(
                endian + "IIII", slice_bytes[offset + 24 : offset + 40]
            )
            segments.append((vmaddr, vmsize, fileoff, filesize))
        elif cmd == LC_SYMTAB:
            symtab_off, nsyms, strtab_off, _strsize = struct.unpack(
                endian + "IIII", slice_bytes[offset + 8 : offset + 24]
            )
        offset += cmdsize

    symbols: dict[str, int] = {}
    entry_size = 16 if is_64 else 12
    for index in range(nsyms):
        base = symtab_off + index * entry_size
        if is_64:
            n_strx, n_type, _n_sect, _n_desc, n_value = struct.unpack(
                endian + "IBBHQ", slice_bytes[base : base + entry_size]
            )
        else:
            n_strx, n_type, _n_sect, _n_desc, n_value = struct.unpack(
                endian + "IBBhI", slice_bytes[base : base + entry_size]
            )
        # Only defined symbols in a section: an undefined entry has n_value 0 and would make the
        # counter match every branch whose target happens to be 0.
        if (n_type & N_TYPE) != N_SECT:
            continue
        end = slice_bytes.index(b"\0", strtab_off + n_strx)
        name = slice_bytes[strtab_off + n_strx : end].decode("utf-8", "replace")
        # A leading underscore is the Mach-O C decoration; callers pass the plain name.
        symbols.setdefault(name, n_value)
        if name.startswith("_"):
            symbols.setdefault(name[1:], n_value)
    return segments, symbols, endian


def vmaddr_to_offset(segments: list[tuple[int, int, int, int]], address: int) -> int | None:
    for vmaddr, vmsize, fileoff, filesize in segments:
        if vmaddr <= address < vmaddr + min(vmsize, filesize):
            return fileoff + (address - vmaddr)
    return None


def count_calls(slice_bytes: bytes, caller: str, callee: str) -> tuple[int, int, str]:
    """(call count, caller size in bytes, arch) for one slice."""
    segments, symbols, endian = parse(slice_bytes)
    if caller not in symbols:
        raise KeyError(f"no defined symbol named {caller}")
    if callee not in symbols:
        raise KeyError(f"no defined symbol named {callee}")
    caller_addr = symbols[caller]
    callee_addr = symbols[callee]

    start = vmaddr_to_offset(segments, caller_addr)
    if start is None:
        raise ValueError(f"{caller} does not sit in a mapped segment")

    # The function's extent is the distance to the lowest defined symbol above it in the same
    # segment.  A symbol table carries no size, and reading past the function would count calls
    # from whichever function follows.
    following = [value for value in symbols.values() if value > caller_addr]
    end_addr = min(following) if following else caller_addr + 0x4000
    end = vmaddr_to_offset(segments, end_addr - 1)
    if end is None or end <= start:
        end = min(len(slice_bytes), start + 0x4000)
    end += 1

    count = 0
    for pc in range(start, min(end, len(slice_bytes) - 3), 4):
        word = struct.unpack(endian + "I", slice_bytes[pc : pc + 4])[0]
        if (word & 0xFC000000) != 0x94000000:
            continue
        imm = word & 0x03FFFFFF
        if imm & 0x02000000:  # sign-extend imm26
            imm -= 0x04000000
        instruction_addr = caller_addr + (pc - start)
        if instruction_addr + (imm << 2) == callee_addr:
            count += 1
    return count, end - start, slice_arch(slice_bytes)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("binary", type=Path)
    parser.add_argument("caller")
    parser.add_argument("callee")
    parser.add_argument("--arch", help="only this slice")
    parser.add_argument("--min", type=int, default=0, help="fail below this count")
    args = parser.parse_args(argv)

    if not args.binary.is_file():
        print(f"not a file: {args.binary}", file=sys.stderr)
        return 1

    try:
        slices = read_slices(args.binary.read_bytes())
    except ValueError as error:
        print(f"{args.binary}: {error}", file=sys.stderr)
        return 1

    status = 0
    checked = 0
    for arch, slice_bytes in slices:
        if args.arch and arch != args.arch:
            continue
        checked += 1
        try:
            count, size, real_arch = count_calls(slice_bytes, args.caller, args.callee)
        except (KeyError, ValueError) as error:
            print(f"{arch}: {error}", file=sys.stderr)
            status = 1
            continue
        print(f"{real_arch}: {count} {args.callee} calls inside {args.caller} ({size} bytes scanned)")
        if count < args.min:
            print(
                f"{real_arch}: {count} is below the required {args.min}; the branch did not reach "
                f"the shipped bytes",
                file=sys.stderr,
            )
            status = 1

    if checked == 0:
        print(f"no slice matched --arch {args.arch}", file=sys.stderr)
        return 1
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
