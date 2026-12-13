#!/var/jb/usr/bin/python3
"""Check the signature-body padding rule against Apple's own signatures.

The rule this directory documents is

    datasize = align16(superblob_length + 18000)

i.e. the signer reserves 18000 bytes of slack and rounds the whole body up to a
16-byte boundary. Every signature on the device was written by some build of
that signer, so the rule can be checked against Apple's binaries as well as
against the two dyld variants produced here.

    verify-padding.py /usr/lib /usr/bin /System/Library/Frameworks ...

Prints a count of signatures that match, and every mismatch with its own
numbers. Exits 1 when any signature violates the rule, and 2 when no signature
was read at all, because a root that held none leaves the rule unchecked.
"""
import glob
import os
import struct
import sys

LC_CODE_SIGNATURE = 0x1D
MH_MAGIC_64 = 0xFEEDFACF
RESERVED_SLACK = 18000


def signature_sizes(path):
    try:
        with open(path, "rb") as handle:
            header = handle.read(32)
            if len(header) < 32 or struct.unpack_from("<I", header, 0)[0] != MH_MAGIC_64:
                return None
            count, = struct.unpack_from("<I", header, 16)
            offset = 32
            for _ in range(count):
                handle.seek(offset)
                cmd, size = struct.unpack("<II", handle.read(8))
                if cmd == LC_CODE_SIGNATURE:
                    handle.seek(offset + 8)
                    dataoff, datasize = struct.unpack("<II", handle.read(8))
                    handle.seek(dataoff)
                    _, blob_length, _ = struct.unpack(">III", handle.read(12))
                    return datasize, blob_length
                offset += size
    except (OSError, struct.error):
        return None
    return None


def main(argv):
    roots = argv[1:] or ["/usr/lib", "/usr/bin"]
    total = matched = 0
    mismatches = []
    for root in roots:
        for path in sorted(glob.glob(os.path.join(root, "**", "*"), recursive=True)):
            if not os.path.isfile(path) or os.path.islink(path):
                continue
            sizes = signature_sizes(path)
            if sizes is None:
                continue
            datasize, blob_length = sizes
            total += 1
            predicted = ((blob_length + RESERVED_SLACK + 15) // 16) * 16
            if datasize == predicted:
                matched += 1
            else:
                mismatches.append((path, datasize, blob_length, datasize - blob_length, predicted))
    print("signatures read: %d" % total)
    print("rule holds:      %d" % matched)
    print("violations:      %d" % len(mismatches))
    for path, datasize, blob_length, slack, predicted in mismatches:
        print("  %s datasize=%d superblob=%d slack=%d predicted=%d"
              % (path, datasize, blob_length, slack, predicted))
    # A root that holds no signature, or none the reader can open, leaves the
    # rule unchecked. Reporting 0 violations for it would claim the rule holds
    # on a sample of nothing, which is what the 806-file reading is not.
    if total == 0:
        print("verify-padding: no signature was read from %s, so the rule was not checked"
              % ", ".join(roots), file=sys.stderr)
        return 2
    return 0 if not mismatches else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
