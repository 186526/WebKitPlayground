#!/var/jb/usr/bin/python3
"""Dump the code signature of a Mach-O the way this directory needs to see it.

Prints LC_CODE_SIGNATURE (dataoff, datasize), the superblob length and slot
table, and the CodeDirectory fields that decide the signature body size.

    inspect-signature.py <mach-o> [<mach-o> ...]
    inspect-signature.py --compare <a> <b>     # field-by-field diff

Exits 0 when every named file carries a signature, 1 when one does not.
"""
import struct
import sys

LC_CODE_SIGNATURE = 0x1D
CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_CODEDIRECTORY = 0xFADE0C02
CSSLOT_CODEDIRECTORY = 0x0
CSSLOT_REQUIREMENTS = 0x2
CSSLOT_ENTITLEMENTS = 0x5
CSSLOT_DER_ENTITLEMENTS = 0x7
CSSLOT_SIGNATURESLOT = 0x10000

SLOT_NAMES = {
    CSSLOT_CODEDIRECTORY: "CodeDirectory",
    CSSLOT_REQUIREMENTS: "Requirements",
    CSSLOT_ENTITLEMENTS: "Entitlements",
    CSSLOT_DER_ENTITLEMENTS: "DEREntitlements",
    CSSLOT_SIGNATURESLOT: "CMS",
}


def read_signature(data):
    count, = struct.unpack_from("<I", data, 16)
    offset = 32
    for _ in range(count):
        cmd, size = struct.unpack_from("<II", data, offset)
        if cmd == LC_CODE_SIGNATURE:
            dataoff, datasize = struct.unpack_from("<II", data, offset + 8)
            return dataoff, datasize
        offset += size
    return None


def describe(path):
    data = open(path, "rb").read()
    out = {"path": path, "file": len(data)}
    location = read_signature(data)
    if location is None:
        out["error"] = "no LC_CODE_SIGNATURE"
        return out
    base, size = location
    out["dataoff"], out["datasize"] = base, size

    magic, blob_length, slot_count = struct.unpack_from(">III", data, base)
    if magic != CSMAGIC_EMBEDDED_SIGNATURE:
        out["error"] = "superblob magic %08x" % magic
        return out
    out["superblob"] = blob_length
    out["slack"] = size - blob_length

    slots = {}
    offset = base + 12
    for _ in range(slot_count):
        slot_type, slot_offset = struct.unpack_from(">II", data, offset)
        offset += 8
        slot_magic, slot_length = struct.unpack_from(">II", data, base + slot_offset)
        slots[slot_type] = (base + slot_offset, slot_length, slot_magic)
    out["slots"] = slots

    if CSSLOT_CODEDIRECTORY not in slots:
        out["error"] = "no CodeDirectory slot"
        return out
    cd, cd_length, cd_magic = slots[CSSLOT_CODEDIRECTORY]
    if cd_magic != CSMAGIC_CODEDIRECTORY:
        out["error"] = "CodeDirectory magic %08x" % cd_magic
        return out
    (_, _, version, flags, hash_offset, ident_offset, n_special, n_code,
     code_limit) = struct.unpack_from(">IIIIIIIII", data, cd)
    hash_size, hash_type, _platform, page_size = struct.unpack_from(">BBBB", data, cd + 36)
    spare2, = struct.unpack_from(">I", data, cd + 40)
    name = data[cd + ident_offset:data.index(b"\0", cd + ident_offset)].decode("utf-8", "replace")
    out.update(cd_length=cd_length, version=version, flags=flags, hash_size=hash_size,
               hash_type=hash_type, page_size=page_size, n_special=n_special,
               n_code=n_code, code_limit=code_limit, identifier=name, spare2=spare2)
    return out


def print_one(info):
    print(info["path"])
    if "error" in info:
        print("   %s (file=%d)" % (info["error"], info["file"]))
        return
    print("   file=%d dataoff=%d datasize=%d" % (info["file"], info["dataoff"], info["datasize"]))
    slots = " ".join("%s(%d)" % (SLOT_NAMES.get(t, hex(t)), s[1]) for t, s in sorted(info["slots"].items()))
    print("   superblob=%d slack=%d slots: %s" % (info["superblob"], info["slack"], slots))
    print("   CD v=0x%x flags=0x%x id=%r nSpecial=%d nCode=%d limit=%d hash=%dx%d page=2^%d"
          % (info["version"], info["flags"], info["identifier"], info["n_special"], info["n_code"],
             info["code_limit"], info["hash_size"], info["hash_type"], info["page_size"]))


def compare(first, second):
    keys = ["file", "dataoff", "datasize", "superblob", "slack", "cd_length", "version", "flags",
            "identifier", "n_special", "n_code", "code_limit", "hash_size", "hash_type", "page_size"]
    differing = 0
    for key in keys:
        left, right = first.get(key), second.get(key)
        marker = "" if left == right else "   <-- differs"
        if left != right:
            differing += 1
            print("%-12s %-24s %-24s%s" % (key, left, right, marker))
        else:
            print("%-12s %-24s %-24s" % (key, left, right))
    left_slots = {t: s[1] for t, s in first.get("slots", {}).items()}
    right_slots = {t: s[1] for t, s in second.get("slots", {}).items()}
    if left_slots != right_slots:
        differing += 1
        print("%-12s %-24s %-24s   <-- differs" % ("slots", left_slots, right_slots))
    else:
        print("%-12s %-24s" % ("slots", left_slots))
    return differing


def main(argv):
    if len(argv) < 2:
        sys.stderr.write(__doc__)
        return 2
    if argv[1] == "--compare":
        if len(argv) != 4:
            sys.stderr.write(__doc__)
            return 2
        first, second = describe(argv[2]), describe(argv[3])
        if "error" in first or "error" in second:
            print_one(first)
            print_one(second)
            return 1
        print("field        %-24s %-24s" % (argv[2], argv[3]))
        return 0 if compare(first, second) == 0 else 1

    status = 0
    for path in argv[1:]:
        info = describe(path)
        print_one(info)
        if "error" in info:
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv))
