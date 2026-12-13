#!/var/jb/usr/bin/bash
# Signing-knob matrix: how the signature body size depends on
# preserveMetadata and the identifier.
#
#   matrix.sh <unsigned-macho> <workdir>
#
# Each row copies the unsigned image, signs it with seccodesign.py, and prints
# the LC_CODE_SIGNATURE body and the resulting file size.
#
# The sibling script is located through this file's own directory, not through
# the current one, so the matrix gives the same readings no matter where it is
# invoked from. A row whose signing step fails prints the failure and no fields:
# the numbers come from the file just signed, never from a file left behind by
# an earlier run. Every such row is counted, and the script exits non-zero when
# it counted any, so a table with a failed row in it does not read as a table
# that was measured.
set -u

pkgdir="$(cd "$(dirname "$0")" && pwd)"
base="$1"
work="$2"
mkdir -p "$work" || exit 1
rows_failed=0

run() {
	preserve="$1"
	identifier="$2"
	out="$work/m_p${preserve}_${identifier//[^A-Za-z0-9_.-]/_}"
	log="$out.log"
	rm -f "$out" "$log"
	cp "$base" "$out" || { echo "preserve=$preserve id=$identifier -> copy of $base failed"; return 1; }

	/var/jb/usr/bin/python3 "$pkgdir/seccodesign.py" "$out" "$identifier" "$preserve" > "$log" 2>&1
	status=$?

	/var/jb/usr/bin/python3 - "$out" "$preserve" "$identifier" "$status" "$log" <<'PY'
import struct
import sys

path, preserve, identifier, status, log = sys.argv[1:6]

if status != "0":
    print("preserve=%s id=%-15s status=%s -> signing failed, no fields read"
          % (preserve, identifier, status))
    with open(log) as handle:
        for line in handle:
            if "status=" in line:
                print("    " + line.strip())
    sys.exit(3)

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
    print("preserve=%s id=%-15s status=%s -> no LC_CODE_SIGNATURE"
          % (preserve, identifier, status))
    sys.exit(3)
super_length = struct.unpack_from(">I", data, sig[0] + 4)[0]
print("preserve=%s id=%-15s status=%s dataoff=%d datasize=%d superblob=%d file=%d"
      % (preserve, identifier, status, sig[0], sig[1], super_length, len(data)))
PY
	# The heredoc exits 3 for a row that printed no fields, so the row's status
	# is the reader's here rather than the signer's above.
	row_status=$?
	rm -f "$out" "$log"
	return "$row_status"
}

run 1 com.apple.dyld || rows_failed=$((rows_failed + 1))
run 0 com.apple.dyld || rows_failed=$((rows_failed + 1))
run 1 com.example.other || rows_failed=$((rows_failed + 1))
run 0 - || rows_failed=$((rows_failed + 1))

if [ "$rows_failed" -gt 0 ]; then
	echo "$rows_failed of 4 rows failed; the table above is not a measurement"
	exit 1
fi
