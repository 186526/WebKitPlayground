#!/var/jb/usr/bin/bash
# Reproduce Dopamine's gen/dyld signing step end to end, on the device.
#
#   reproduce.sh <workdir> <dyld.orig> <hook.dylib> [<hook.dylib> ...]
#
# For each hook it runs the four steps basebin_generate_internal() runs:
#
#   1. carbonCopy      of the original dyld (a plain copy here)
#   2. apply_dyld_patch  getAMFI -> mov x0,#0xff ; ret, LC_UUID -> DOPA<version>
#   3. merge_dyldhook    /var/jb/basebin/MachOMerger <inflight> <hook> <inflight>
#   4. resign_file       seccodesign.py <inflight> com.apple.dyld 1
#
# and prints size and sha256 for each result. Nothing under /var/jb/basebin is
# modified: every step works on copies inside <workdir>.
#
# The two hooks that matter on iPadOS 16.1:
#   dyldhook_merge.arm64e.iOS16-17.dylib (74352 bytes, Dopamine 3.0.13 factory)
#     reproduces the installed gen/dyld exactly.
#   the same name at 75952 bytes (patched tree)
#     is the same recipe one hook generation later.
set -u

work="$1"
shift
orig="$1"
shift
failed=0

mkdir -p "$work"
cp "$orig" "$work/dyld.orig"

# ProCursus' stat is GNU stat: -f means --file-system there, so sizes come from
# python3 rather than from either stat dialect.
size_of() {
	/var/jb/usr/bin/python3 -c 'import os,sys;print(os.path.getsize(sys.argv[1]))' "$1"
}

run_one() {
	hook="$1"
	label="$(basename "$hook" .dylib)-$(size_of "$hook")"
	inflight="$work/inflight.$label"
	cp "$work/dyld.orig" "$inflight"

	/var/jb/usr/bin/python3 "$(dirname "$0")/patch_dyld.py" "$inflight" DOPA3.0.13 || return 1
	/var/jb/basebin/MachOMerger "$inflight" "$hook" "$inflight" || return 1
	printf 'merged  %-40s %8d\n' "$label" "$(size_of "$inflight")"

	/var/jb/usr/bin/python3 "$(dirname "$0")/seccodesign.py" "$inflight" com.apple.dyld 1 || return 1
	printf 'signed  %-40s %8d  %s\n' "$label" "$(size_of "$inflight")" \
		"$(/var/jb/usr/bin/sha256sum "$inflight" | cut -c1-64)"
}

for hook in "$@"; do
	run_one "$hook" || failed=$((failed + 1))
done
if [ "$failed" -gt 0 ]; then
	echo "$failed of $# hooks failed; the rows above are not a measurement"
	exit 1
fi
