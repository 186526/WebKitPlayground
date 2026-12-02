#!/var/jb/usr/bin/bash
# Signing-knob matrix: how the signature body size depends on
# preserveMetadata and the identifier.
#
#   matrix.sh <unsigned-macho> <workdir>
#
# Each row copies the unsigned image, signs it with seccodesign.py, and prints
# the LC_CODE_SIGNATURE body and the resulting file size.
set -u
base="$1"
work="$2"
mkdir -p "$work"
run() {
	preserve="$1"
	identifier="$2"
	out="$work/m_p${preserve}_${identifier//[^A-Za-z0-9_.-]/_}"
	cp "$base" "$out"
	/var/jb/usr/bin/python3 "$work/../seccodesign.py" "$out" "$identifier" "$preserve" > "$out.log" 2>&1
	status=$?
	/var/jb/usr/bin/python3 - "$out" "$preserve" "$identifier" "$status" <<'PY'
import struct
import sys
path, preserve, identifier, status = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
data = open(path, "rb").read()
count, = struct.unpack_from("<I", data, 16)
offset = 32
sig = None
for _ in range(count):
    cmd, size = struct.unpack_from("<II", data, offset)
    if cmd == 0x1D:
        sig = struct.unpack_from("<II", data, offset + 8)
    offset += size
if sig is None:
    print("preserve=%s id=%s status=%s -> no LC_CODE_SIGNATURE" % (preserve, identifier, status))
    sys.exit(0)
super_length = struct.unpack_from(">I", data, sig[0] + 4)[0]
print("preserve=%s id=%-15s status=%s dataoff=%d datasize=%d superblob=%d file=%d"
      % (preserve, identifier, status, sig[0], sig[1], super_length, len(data)))
PY
	rm -f "$out"
}
run 1 com.apple.dyld
run 0 com.apple.dyld
run 1 com.example.other
run 0 -
