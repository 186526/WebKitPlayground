#!/var/jb/usr/bin/python3
"""Apply Dopamine's dyld patch to a Mach-O, without MachOFile.

Mirrors the two writes of `apply_dyld_patch()` in `.tmp/m254/basebin_gen.m:38`:

  * overwrite `__ZN5dyld413ProcessConfig8Security7getAMFIERKNS0_7ProcessE
    RNS_15SyscallDelegateE` with `mov x0, #0xff ; ret`
  * write `"DOPA<version>\\0"` into LC_UUID's uuid field

Neither write changes the file size, so the patched image still merges to the
same length. Run this before merging, exactly as basebin_generate_internal does.

usage: patch_dyld.py <mach-o> <uuid-prefix>
"""
import struct
import sys

MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2
LC_UUID = 0x1B
N_UNDF = 0x0
N_TYPE = 0x0E
GET_AMFI = "__ZN5dyld413ProcessConfig8Security7getAMFIERKNS0_7ProcessERNS_15SyscallDelegateE"
GET_AMFI_PATCH = struct.pack("<II", 0xD2801FE0, 0xD65F03C0)


def load(data):
    magic, = struct.unpack_from("<I", data, 0)
    if magic != MH_MAGIC_64:
        raise SystemExit("not a 64-bit little-endian Mach-O")
    ncmds, = struct.unpack_from("<I", data, 16)
    offset = 32
    commands = []
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, offset)
        commands.append((cmd, offset))
        offset += size
    return commands


def vmaddr_to_offset(data, commands, vmaddr):
    for cmd, offset in commands:
        if cmd != LC_SEGMENT_64:
            continue
        segname = data[offset + 8:offset + 24].split(b"\0")[0].decode()
        fileoff, = struct.unpack_from("<Q", data, offset + 40)
        filesize, = struct.unpack_from("<Q", data, offset + 48)
        section_count, = struct.unpack_from("<I", data, offset + 64)
        base = offset + 72
        for index in range(section_count):
            sec = base + index * 80
            addr, = struct.unpack_from("<Q", data, sec + 32)
            size, = struct.unpack_from("<Q", data, sec + 40)
            sec_offset, = struct.unpack_from("<I", data, sec + 48)
            if addr <= vmaddr < addr + size:
                return sec_offset + (vmaddr - addr)
        if segname and vmaddr >= fileoff:
            pass
    return None


def symbol_vmaddr(data, commands, name):
    symtab = None
    for cmd, offset in commands:
        if cmd == LC_SYMTAB:
            symtab = offset
    if symtab is None:
        return 0
    symoff, = struct.unpack_from("<I", data, symtab + 8)
    nsyms, = struct.unpack_from("<I", data, symtab + 12)
    stroff, = struct.unpack_from("<I", data, symtab + 16)
    for index in range(nsyms):
        entry = symoff + index * 16
        strx, _, _, _, n_value = struct.unpack_from("<IBBHQ", data, entry)
        if not strx:
            continue
        end = data.index(b"\0", stroff + strx)
        if data[stroff + strx:end].decode() == name:
            return n_value
    return 0


def main(argv):
    if len(argv) != 3:
        sys.stderr.write(__doc__)
        return 2
    path, prefix = argv[1], argv[2]
    data = bytearray(open(path, "rb").read())
    commands = load(data)

    vmaddr = symbol_vmaddr(data, commands, GET_AMFI)
    if not vmaddr:
        raise SystemExit("getAMFI symbol not found")
    where = vmaddr_to_offset(data, commands, vmaddr)
    if where is None:
        raise SystemExit("getAMFI address not backed by a file offset")
    data[where:where + len(GET_AMFI_PATCH)] = GET_AMFI_PATCH
    print("getAMFI patched at file offset %d" % where)

    encoded = prefix.encode() + b"\0"
    for cmd, offset in commands:
        if cmd != LC_UUID:
            continue
        if len(encoded) > 16:
            raise SystemExit("UUID prefix too long: %d bytes" % len(encoded))
        data[offset + 8:offset + 8 + len(encoded)] = encoded
        print("LC_UUID patched: %s" % data[offset + 8:offset + 24].hex())
        break
    else:
        raise SystemExit("LC_UUID not found")

    open(path, "wb").write(bytes(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
