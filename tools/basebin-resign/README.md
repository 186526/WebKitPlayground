# basebin-resign

Reproduces the signing step Dopamine runs on `gen/dyld`, the one that gives a
25600-byte signature body where `ldid -S` gives 7744.

`resign_file()` in Dopamine's `codesign.m` signs with the Security.framework
code-signing SPI rather than `ldid`. The two produce different signature bodies
for the same image, and that difference is what this directory measures.
`seccodesign.c` is the same call compiled as a CLI; the Python scripts do the
same thing through `ctypes` so they run without a compiler.

Measured on iPad14,4 / iPadOS 16.1 (20B82) / Dopamine 3.0.13 rootless,
2026-12-03. Device is `mobile@192.168.2.136`, jailbreak root is `/var/jb`.

## What the signature body is made of

`LC_CODE_SIGNATURE` on the installed `/var/jb/basebin/gen/dyld` reads
`dataoff=948416 datasize=25600`, and the 25600 splits as:

| part | bytes |
| --- | --- |
| superblob (12 header + 2 entries) | 28 |
| CodeDirectory (`CSSLOT_CODEDIRECTORY`) | 7559 |
| empty CMS placeholder (`CSMAGIC_BLOBWRAPPER`, 8 bytes) | 8 |
| zero padding | 18005 |

The superblob is 7595 bytes. There is no entitlements slot and no Requirements
slot: the signer is ad-hoc, so the CMS slot is the 8-byte empty wrapper
`fade0b0100000008` and nothing is signed with a certificate. The remaining
18005 bytes are zeros, byte-identical to the file's own trailing zeros.

The size is not a constant. It follows the rule

```
datasize = align16(superblob_length + 18000)
```

`7595 + 18000 = 25595`, rounded up to 16 → 25600. The same rule explains the
factory `dyld.orig` signature (`7274 + 18000 = 25274` → `25280`), which Apple
wrote with the same signer. Checked against 806 signatures on the device —
`/usr/lib`, `/usr/bin`, `/usr/sbin`, `System/Library/Frameworks`,
`System/Library/PrivateFrameworks`, `MobileSafari.app` — the rule holds 806 of
806 times with no exception, via `verify-padding.py`. The 18000 is the signer's
reserved slack; it is not a Mach-O field and no load command records it.

`ldid -S` writes a different shape: signing the same file as `dyld` gives
`datasize=7744`, `superblob=7729`, slack 15, plus a 120-byte Requirements slot
that the Security.framework signature does not have at all. `ldid` also takes
the file's basename as the identifier, so the 7728 figure reported earlier came
from a file named `l1`; the two tools differ in both reserved slack and slots,
not in length alone.

## Reproducing the installed dyld byte for byte

`basebin_generate_internal()` in Dopamine does four things: copy `dyld.orig`,
patch it, merge the dyldhook dylib, resign. All four are reproduced here, and
the result is byte-identical to the installed file:

```
work=/var/jb/tmp/rs1
scripts=/var/jb/tmp/basebin-resign     # where this directory was copied to
mkdir -p $work && cd $work
cp /var/jb/basebin/gen/dyld.orig dyld.inflight
python3 $scripts/patch_dyld.py dyld.inflight DOPA3.0.13
/var/jb/basebin/MachOMerger dyld.inflight /var/jb/basebin/dyldhook_merge.arm64e.iOS16-17.dylib dyld.inflight
python3 $scripts/seccodesign.py dyld.inflight com.apple.dyld 1
```

Every script is named by its own directory rather than by the current one:
`matrix.sh` and `reproduce.sh` locate their siblings with `$(dirname "$0")`, and
the recipe above passes `$scripts` explicitly. Running any of them from another
directory therefore still finds the scripts, and the work files stay wherever
`$work` points.

or `reproduce.sh <workdir> <dyld.orig> <hook.dylib>...`, which runs the same
steps over any number of hook dylibs and prints size and sha256 for each.

Two hook generations, two correct answers:

| hook | merged | signed | sha256 |
| --- | --- | --- | --- |
| `dyldhook_merge.arm64e.iOS16-17.dylib`, 74352 bytes (Dopamine 3.0.13 factory) | 948414 | 974016 | `486620f0c5ce26e602f0155412375d9c9d564f10b014fee2c369cd58e55751ba` |
| the same name, 75952 bytes (patched tree) | 949006 | 974608 | `6920d1ddecc00d6a4318f554843e215916465cc86808e854f8550cc0f21afc85` |

The first row is the installed `/var/jb/basebin/gen/dyld`; its sha256 matches
that file exactly. The second row is the same recipe one hook generation later,
and it is where the mission's `dataoff 949008` coordinates come from —
`949008 + 25600 = 974608`, not 974016. The two sets of numbers describe two
different hook builds, not one file.

Dropping `patch_dyld.py` still produces a signable file of the same length, and
only the content changes:

| hook | patch step | merged | signed | sha256 prefix |
| --- | --- | --- | --- | --- |
| 74352 factory | skipped | 948414 | 974016 | `224ebff73bbc629d` |
| 74352 factory | applied | 948414 | 974016 | `486620f0c5ce26e6` |
| 75952 patched | skipped | 949006 | 974608 | `b4c8519784e1ae89` |
| 75952 patched | applied | 949006 | 974608 | `6920d1ddecc00d6a` |

The patch rewrites bytes in place and changes no file offset, so both the merged
and the signed length are unaffected; only the hashes move. Reproducing
`gen/dyld` needs the patch because the hash requires it, not because the size
does. Length alone cannot tell a patched run from an unpatched one, which is why
every check here compares sha256 as well.

## The C version

`src/seccodesign.c` is the CLI, declaring the SPI itself because the iPhoneOS
SDK in the jailbreak has no `SecCodeSigner.h`. The source lives in `src/`, so
copy it beside the output before building:

```
scripts=/var/jb/tmp/basebin-resign     # where this directory was copied to
work=/var/jb/tmp/rs1
mkdir -p $work && cd $work
cp $scripts/src/seccodesign.c .
/var/jb/usr/bin/clang -arch arm64e -mios-version-min=16.0 \
    -isysroot /var/jb/usr/share/SDKs/iPhoneOS.sdk \
    -O1 -Wall -o seccodesignc seccodesign.c \
    -framework CoreFoundation -framework Security
/var/jb/usr/bin/ldid -S seccodesignc
./seccodesignc <file> com.apple.dyld 1
```

`-arch arm64e` yields `cpusubtype=0x80000002`, a PAC-ABI arm64e binary that
`clang` writes at 51616 bytes and `ldid -S` then re-signs to 51824 — the
signature body changes shape, so the size moves with it. `clang-16` is
Procursus' build; its default target is `arm64-apple-ios16.0`, so the explicit
`-arch` is what selects arm64e.

Two device constraints decide where this runs:

- **`/tmp` is not executable.** The same signed binary run from
  `/var/jb/tmp/rs1/seccodesignc` exits 2 and prints its usage; copied to
  `/tmp/rs1/` it dies with `Killed: 9`, rc=137. Build and run under `/var/jb`.
- **A self-built binary needs its ad-hoc signature.** `ldid -S` is enough;
  `jbctl trustcache add` needs root and is not required for this binary.

Usage is `seccodesignc <filePath> <identifier|-> <preserveMetadata:0|1>`. Exit
status: 0 ok, 1 signing failure, 2 usage, 201/202 creation failures. `-` omits
`kSecCodeSignerIdentifier`.

## The signing knobs do not change the size

`preserve=1` and `preserve=0` produce byte-identical output for this image:
there is nothing to preserve, because the merged file carries no signature when
it arrives (`MachOMerger` drops `LC_CODE_SIGNATURE`). Verified with `cmp`.

The size moves only with the identifier's length, through the same rule:

| identifier | superblob | datasize |
| --- | --- | --- |
| `a` | 7582 | 25584 |
| `com.apple.dyld` | 7595 | 25600 |
| `bbbb` | 7585 | 25600 |
| 48 characters | 7629 | 25632 |

`matrix.sh <unsigned> <workdir>` prints that table on the device.

## Scripts

All run on the device with `/var/jb/usr/bin/python3`; none needs root, and none
writes under `/var/jb/basebin`.

- `seccodesign.py` — the `ctypes` form of `resign_file()`.
- `patch_dyld.py` — step 2 of `basebin_generate_internal()`: write
  `mov x0,#0xff; ret` over `getAMFI` and `DOPA<version>\0` over `LC_UUID`.
- `inspect-signature.py` — dump `LC_CODE_SIGNATURE`, superblob slots and
  CodeDirectory fields; `--compare a b` diffs two files field by field.
- `reproduce.sh` — the four-step recipe for any hook dylib. It prints one row per
  hook and exits 1 when any hook's steps failed, with the count of failed hooks.
- `matrix.sh` — the identifier/preserve table above. A row whose signing failed
  prints no fields, and the script exits 1 with the count of failed rows.
- `verify-padding.py` — check `datasize = align16(superblob + 18000)` against
  arbitrarily many signed files. It exits 1 on any violation, and 2 when it read
  no signature at all: a root that held none, or one that does not exist, would
  otherwise report 0 violations and read as the rule holding on an empty sample.

## Not verified

- `seccodesignc` was not run under `root`. Every reading above is as `mobile`
  on files writable by `mobile`.
- The 806-file padding check covers the paths listed above only. It is a
  measurement on this device, not a claim about every Darwin platform.
- The rule is stated as `+18000`; the code that picks 18000 is not in this
  repository, so the rule is empirical and the constant is unexplained.
- No file under `/var/jb/basebin` was replaced at any point; the two rows of the
  hook table are files produced in a scratch directory and compared by sha256.
