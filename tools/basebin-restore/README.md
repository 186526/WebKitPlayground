# Rebuild `basebin/gen/dyld` on the device

`rebuild-gen-dyld.py` reproduces Dopamine's `basebin_generate_internal()`
(`BaseBin/libjailbreak/src/basebin_gen.m:99-170`) against the files already on an
iPad, writes the result to `gen/dyld.new`, and verifies it. It never replaces the
in-use `gen/dyld` and never uploads a trustcache.

Why that matters: `gen/dyld` is built per device from the device's own
`/usr/lib/dyld`, so no CI artifact can supply it — `basebin.tar` deliberately ships
none. Replacing `basebin.tar` to get a patched dyldhook therefore leaves the old
`gen/dyld` in place, still carrying the old hooks. This script rebuilds it.

Dry run is the default. `--apply` is the only way it writes anything.

## The five steps, and what each one leaves behind

| Step | Function it mirrors | Result |
| --- | --- | --- |
| 1 | `dyldhook_dylib_for_platform()` | picks `dyldhook_merge.<arch>.<profile>.dylib` from `hw.cpusubtype` and `kern.osproductversion` |
| 2 | `carbonCopy(dyld.orig, dyld.inflight)` | a copy in the work directory, never over the source |
| 3 | `apply_dyld_patch()` | `mov x0, 0xff; ret` (`0xd2801fe0 0xd65f03c0`) over `getAMFI`, and `DOPA<version>\0` over the front of `LC_UUID` |
| 4 | `merge_dyldhook()` | `MachOMerger <inflight> <dylib> <merged>`, then `chmod 0755` |
| 5 | `resign_file(path, "com.apple.dyld", true)` | an ad-hoc signature under that identifier, preserving identifier, requirements, entitlements and resource rules |
| 6 | verification | identifier, seal over every page, the patched bytes, the UUID prefix, every hook symbol |
| 7 | `DOJailbreaker.m:444-453` | prints the trustcache commands; see below |

The version comes from `<basebin>/.version`, never from this repository. On the
reference device it holds `3.0.13` with no trailing newline.

Step 1 needs the running iOS version, and `kern.osproductversion` reports one on a
Mac as well: it answers with the host's macOS version (`14.2`, `27.0`, …), which
reads as a plausible iOS version and picks a dylib from a release the device does
not run. The key therefore counts only when `hw.machine` or `hw.model` names an
iPhone, iPad or iPod; `hw.machine` is the uname identifier on iOS (`iPad14,4`), and
`hw.model` is the same identifier on most builds but a board name (`d79ap`) on
some. On a Mac both keys name something outside those families — `arm64` or
`x86_64`, and `Mac14,2` or a hypervisor's name — so the run refuses instead of
naming a dylib. `ios_version()` and `off_device_refusal()` take the reader as an
argument, which is how the suite presents a Mac's readings on any host.

## Usage

On the device, as a user that can read the basebin tree:

```sh
# Default: dry run. Reads every input, writes nothing, prints every step.
/var/jb/usr/bin/python3 rebuild-gen-dyld.py

# With a signer available (see "Signing" below), rehearse the full chain and
# write gen/dyld.new. Still does not touch gen/dyld.
/var/jb/usr/bin/python3 rebuild-gen-dyld.py --apply \
    --signer /var/mobile/Documents/seccodesign.py
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--apply` | off | perform the steps; without it nothing is written |
| `--basebin` | `/var/jb/basebin` | basebin root |
| `--dyld` | `<basebin>/gen/dyld.orig` | source dyld |
| `--output` | `<basebin>/gen/dyld.new` | where the verified result is written |
| `--work-dir` | `/tmp/basebin-restore` | intermediates: `dyld.inflight`, `dyld.merged`; created 0700, and an existing one is refused unless it is a directory owned by this user with mode exactly 0700; one that does not exist is refused when its parent is not a directory |
| `--signer` | first of four known paths | program standing in for `resign_file()` |
| `--python` | `/var/jb/usr/bin/python3` | interpreter used for a `.py` signer |
| `--force` | off | replace `--output` if it exists |
| `--assume-ios` | off | rehearsal only: use this iOS version instead of the one `kern.osproductversion` reports on a device |
| `--skip-verify` | off | write the result even when verification finds problems, which are still printed; only for exercising a failure path in a test, never for a result you intend to install |

Two sources share the status column. 2, 3 and 4 are the codes
`basebin_generate_internal()` returns for its patch, merge and resign steps. 0 is
this tool's own success code; 1 and 5 are this tool's own failure codes with no
upstream counterpart, because upstream never returns `5` and its own `1` and `-1`
mean something else (no `.version` file, no hook dylib for this platform).

| Status | Meaning |
| --- | --- |
| 0 | the chain is complete; dry run: every prerequisite resolved |
| 1 | usage error, or an input is missing or not the expected shape |
| 2 | the `getAMFI` / `LC_UUID` patch step failed (return 2 upstream) |
| 3 | `MachOMerger` could not run or the merge lost a hook (return 3 upstream) |
| 4 | no resigner, or the resigner failed (return 4 upstream) |
| 5 | a file could not be written safely, or the produced file did not verify |

`--output` may not name `gen/dyld`, `gen/dyld.old`, `gen/dyld.orig` or the file
`--dyld` reads; the first three are refused by path, whatever `--dyld` points at,
and the comparison resolves symlinks, relative paths and hard links.

Every file this run writes, including `dyld.inflight` and `dyld.merged`, is created
the same way: the name is cleared first, then opened with `O_EXCL|O_NOFOLLOW`, so an
entry planted there is dropped rather than followed. The two paths a child process
fills — `dyld.merged` for `MachOMerger` and the signer — are cleared with the same
call before the child runs. Because `--work-dir` defaults to `/tmp/basebin-restore`
under the world-writable `/private/var/tmp`, the directory is created with mode
0700, and an existing one is refused when it is a symlink, is not a directory,
belongs to another user, or has any mode other than 0700. Its mode is compared and
never rewritten, because a caller can legitimately name a directory other things
also use. A path that cannot be created that way exits 5 instead of raising, so a
directory sitting at `dyld.inflight` is an attributable failure and not a
traceback.

`--output`'s directory is checked in both branches: nothing creates it, so a dry
run reports a missing or non-directory parent with exit 5, the same verdict
`--apply` reaches.

`--work-dir` goes through the same read-only check in the dry run: a directory
that exists is refused in both branches on the same four grounds, and one that
does not exist yet is refused in both branches when its parent is not a
directory — nothing creates that parent either.

### Dry run and `--apply` reach the same verdict on every input

Exit 0 in a dry run means `--apply` gets past every check that reads an input.
The table lists each check that can stop a run, so a difference is either a
documented design choice or a known limit, never an oversight.

| 参数 | dry run 判定 | apply 判定 | 二者是否一致 | 依据的检查函数 |
| --- | --- | --- | --- | --- |
| `--assume-ios` 不是 `MAJOR.MINOR` | rc=1 | rc=1 | 是 | `main()` 里的格式解析 |
| `--output` 指向受保护路径 | rc=1 | rc=1 | 是 | `refuse_unprotected_output()` |
| `--output` 本身是目录（有没有 `--force` 都一样） | rc=1 | rc=1 | 是 | `step_install()` 的 `isdir` 检查 |
| `--output` 已存在且没给 `--force` | rc=1 | rc=1 | 是 | `step_install()` 的 `exists` 检查 |
| `--output` 的父目录不是目录 | rc=5 | rc=5 | 是 | `refuse_missing_parent(output)` |
| `--dyld` 不可读，或不是 thin 64 位 Mach-O | rc=1 | rc=1 | 是 | `MachO.load()` |
| `<basebin>/.version` 缺失或为空 | rc=1 | rc=1 | 是 | `step_platform()` |
| 该平台的 dyldhook dylib 不存在 | rc=1 | rc=1 | 是 | `step_platform()` |
| `--work-dir` 是符号链接 | rc=5 | rc=5 | 是 | `check_work_dir()` |
| `--work-dir` 已存在但不是目录 | rc=5 | rc=5 | 是 | `check_work_dir()` |
| `--work-dir` 属主不是本次运行的 uid | rc=5 | rc=5 | 是 | `check_work_dir()` |
| `--work-dir` 模式不是 0700 | rc=5 | rc=5 | 是 | `check_work_dir()` |
| `--work-dir` 不存在，父目录不是目录 | rc=5 | rc=5 | 是 | `check_work_dir()` → `refuse_missing_parent(work, "create")` |
| `--work-dir` 不存在，父目录是目录 | rc=0，不创建 | rc=0，建 0700 | 是（见下） | `check_work_dir()`，`prepare_work_dir()` 的 `mkdir` |
| `<basebin>/MachOMerger` 不存在 | rc=3 | rc=3 | 是 | `step_merge()` |
| 源 dyld 没有 `getAMFI`，或有多个 | rc=2 | rc=2 | 是 | `step_patch()` |
| `DOPA<version>\0` 超出 `LC_UUID` | rc=2 | rc=2 | 是 | `step_patch()` |
| `--signer` 未给，或该路径不存在 | rc=0，记 NOTE | rc=4 | 否，有意 | `step_sign()` 的 `gap` |
| `--signer` 存在但退出非 0；`MachOMerger` 存在但退出非 0 或不可执行 | rc=0 | rc=4 / rc=3 | 否，外部程序失败 | `execute()` |
| 合并后是否丢掉 hook 符号 | 不判定 | rc=3 | 否，无法预判 | `step_merge()` 的 `missing` |
| 产物签名、封印、`LC_UUID` 前缀是否合格 | 不判定 | rc=5（`--skip-verify` 时降为 0） | 否，无法预判 | `verify_output()` |
| 工作目录与输出目录是否可写，`os.replace` 是否成功 | 不判定 | rc=5 | 否，无法预判 | `write_bytes()`、`from_scratch()`、`mkdir`、`macho.write()`、`os.replace()` |

The one row that passes in both branches without creating anything is the reason
it is safe: `--apply` calls `mkdir(work, 0o700)` under a parent the dry run has
already confirmed is a directory, so the only failures left are permission and
exhaustion, which belong to the last row.

The rows that differ do so on purpose or by nature.

- **Missing signer**: a dry run's job is to show what steps 6 and 7 would do and
  where they would write, so the gap is recorded as a note and the run continues.
  `--apply` stops with exit 4, because an unsigned dyld cannot replace the in-use
  one. Making the dry run exit 4 would hide the rest of the plan.
- **A program that exists but fails**: `--signer` present and exiting non-zero, or
  `MachOMerger` present and exiting non-zero or not executable, is only visible
  when it runs, so a dry run reports 0 and `--apply` reports 4 or 3. The direction
  matches the missing-signer row: the dry run cannot see a child process's exit.
- **Hook retention, signature validity, writability**: each one is a property of
  a result that does not exist until `--apply` builds it. A dry run can print the
  postconditions it will be held to — it does, for hooks — but not the answer.

`--output` pointed at an existing directory the user cannot write to is the
writability row: exit 0 in a dry run and exit 5 under `--apply`, since the only
reliable test is the write itself.

`--output` that is itself a directory is not in that row: the shape is visible
before anything is written, so both branches refuse it with exit 1 and the
`pass another --output` message, whatever `--force` says.

## Prerequisites

1. **`gen/dyld.orig` exists.** `basebin_generate_internal()` makes it once, by
   copying `/usr/lib/dyld`, and never overwrites it. If it is missing, restore it
   from `/usr/lib/dyld` before running this; the script will not invent it.
2. **`<basebin>/.version` exists** and holds the installed Dopamine version.
3. **`<basebin>/MachOMerger` exists** and is executable. It ships in
   `basebin.tar`, so a basebin restore has it.
4. **The dyldhook dylib for this platform is present.** On the reference device
   (`iPad14,4`, iOS 16.1, arm64e) that is
   `dyldhook_merge.arm64e.iOS16-17.dylib`. A dry run names the file it wants.
5. **A signer**, which is the one thing the device does not ship. See below.
6. **Root**, only for the trustcache step at the end. The rebuild itself reads and
   writes as the invoking user.

### Check whether the installed dylib is the stock one

`basebin.tar` from CI carries patched dylibs; the ones in a stock Dopamine install
do not. A dry run prints the hook symbols it found:

```
      hook symbols       2  _ZN5dyld44APIs11dlopen_fromEPKciPv __fcntl
      NOTE               the dylib defines neither isOverridablePath ...
```

Two symbols means the stock dylib, and a dyld rebuilt against it will not carry the
framework-override hooks. The patched
`dyldhook_merge.arm64e.iOS16-17.dylib` (75952 bytes) lists four. To use it, extract
it from the tar into the basebin directory before rebuilding:

```sh
/var/jb/usr/bin/python3 -c "
import tarfile
t = tarfile.open('/var/mobile/Documents/basebin.tar')
m = t.getmember('basebin/dyldhook_merge.arm64e.iOS16-17.dylib')
open('/var/jb/basebin/' + m.name.split('/')[-1], 'wb').write(t.extractfile(m).read())
"
```

## Signing

`resign_file()` is not a CLI. It calls Security.framework's SPI directly
(`SecCodeSignerCreate`, `SecStaticCodeCreateWithPathAndAttributes`,
`SecCodeSignerAddSignatureWithErrors`) with the ad-hoc identity `kCFNull`, the
identifier `com.apple.dyld`, and the preserve bits
`kSecCSPreserveIdentifier | kSecCSPreserveRequirements | kSecCSPreserveEntitlements |
kSecCSPreserveResourceRules`. Nothing in the system image exposes it, and `ldid -S`
is **not** a substitute: `ldid` takes the file's own name as the CodeDirectory
identifier, so signing `dyld.new` yields `Identifier=dyld.new`, which the kernel
treats as a different image.

The script therefore runs an external program with the same three arguments and
the same order as the C call: `PROGRAM PATH IDENTIFIER PRESERVE_METADATA`, where
`IDENTIFIER` is `com.apple.dyld` and `PRESERVE_METADATA` is `1`. A `.py` file is run
through `--python`. Paths searched when `--signer` is omitted:

1. `/var/jb/usr/local/bin/seccodesign`
2. `/var/jb/usr/bin/seccodesign`
3. `/var/jb/basebin/seccodesign`
4. `/var/mobile/Documents/seccodesign`

With none present the run stops at step 5 with exit 4 and says so. It does not skip
the step, because an unsigned dyld will not boot.

## The trustcache step is not equivalent, and the script says so

`DOJailbreaker.m:441-453` and `update.m:230-253` take the new dyld's cdhash and call
`trustcache_file_build_from_cdhashes()` then
`trustcache_file_upload_with_uuid(..., DYLD_TRUSTCACHE_UUID)`, where
`DYLD_TRUSTCACHE_UUID` is `DYL\0...` (`tc.h:12`). Both are in-process calls with no
CLI.

The nearest CLI is `jbctl trustcache add <cdhash>`, and it is a different function:
it calls `jb_trustcache_add_cdhashes()` (`BaseBin/libjailbreak/src/tc.c:225`),
which appends to the jailbreak trustcache marked `JB_MAGIC` with `hash_type` 1
(`tc.c:230`), rather than to a UUID-keyed trustcache with the cdhash's own
`hash_type` 2. Whether the kernel admits the image from that list on iOS 16.1 is
**not verified**.

The script prints the three commands to run:

```sh
/var/jb/basebin/jbctl trustcache info                    # note the baseline
/var/jb/basebin/jbctl trustcache add <cdhash from step 6>
/var/jb/basebin/jbctl trustcache info                    # diff
```

**What those listings can and cannot show.** `jbctl trustcache info` reads
`jb_trustcache_info()` (`tc.c:252`), which enumerates through
`_jb_trustcache_enumerate()`, and that filter keeps only caches whose magic is
`JB_MAGIC` (`tc.c:140-159`). `trustcache_file_upload()` never writes that magic
into the UUID-keyed cache it creates (`tc.c:301-370`); only
`_jb_trustcache_grow()` writes it (`tc.c:176`), and a same-UUID hit on a JB cache
is refused outright (`tc.c:320-323`). A `DYLD_TRUSTCACHE_UUID` cache therefore
**cannot** appear in that listing.

So the `info → add → info` diff answers one question only: did the cdhash land in
the `JB_MAGIC` list. It cannot show what Dopamine's own upload does, and the
absence of the cdhash is not evidence that the step is missing — it is evidence
that this command inspects a different list. Confirming `DYLD_TRUSTCACHE_UUID`
needs the in-process upload, or a kernel-side read this repository has no tool for.

## Replacing the live file

The script stops at `gen/dyld.new`. Replacing `gen/dyld` is a separate decision,
and it is the step that can panic the device.

**Why the live file cannot be replaced while it is mapped.** launchd's own exec
goes through `<basebin>/.fakelib/dyld`, a symlink to `gen/dyld`. A process whose
`dyld` vnode is open cannot have that vnode truncated or its contents rewritten:
the kernel faults in dyld pages while launching every process, so a partial write is
read as code and the fault produces a panic rather than a crash. `basebin_gen.m` is
explicit about this — it moves the old file to `gen/dyld.old` and leaves it there
rather than deleting it, "because it is still in use", and says a `removeItem`
would "panic the system" (`basebin_gen.m:156-166`). `rename(2)` is safe where
`write(2)` is not, because it swaps the directory entry and leaves the mapped vnode
intact.

So the replacement is a rename, and the old file stays reachable:

```sh
# as root, after gen/dyld.new verified and the trustcache question is settled
cd /var/jb/basebin/gen
[ -e dyld.old ] && rm -f dyld.old          # the previous old is provably unreferenced
mv dyld dyld.old
mv dyld.new dyld
sync
```

`dyld.old` is the rollback: `mv dyld dyld.replaced && mv dyld.old dyld`. The
in-flight mapping keeps using the vnode it already has, so the rollback only takes
effect after a userspace restart, and a device that is mid-launch should be
restarted rather than raced.

Do not run this while `launchd` is starting processes in a loop, and do not run it
over ssh on a session that itself runs under the jailbreak dyld — replacing dyld
replaces the loader under your own shell once it spawns anything. A userspace
restart (`jbctl reboot_userspace`) is the clean point.

## What was verified, and how

**On the reference device** (`iPad14,4`, iPadOS 16.1, Dopamine 3.0.13), against
copies in `/tmp/rs2/` with `/var/jb/basebin/gen/` untouched:

- The stock path (`gen/dyld.orig` + the installed `arm64e.iOS16-17` dylib)
  produced a 974016-byte file that is **byte-identical** to the in-use
  `gen/dyld`: sha256 `486620f0c5ce26e602f0155412375d9c9d564f10b014fee2c369cd58e55751ba`,
  `LC_CODE_SIGNATURE dataoff=948416 datasize=25600`, cdhash
  `8e06809269f6b577a8132c79f94853329d93a28f`, `Identifier=com.apple.dyld`,
  `LC_UUID = 444f5041332e302e313300a13f9fb6c3` (`DOPA3.0.13\0` + the tail of
  `cb3ff411476234d286a4eca13f9fb6c3`).
- With the patched 75952-byte dylib from `basebin.tar`, the merge keeps all four
  hook symbols and the result is 974608 bytes with `dataoff=949008`, cdhash
  `a185db15af3c658d75a837f9c7901eda75936fd5`.
- Failure paths: no signer exits 4, a failing signer exits 4, an existing output
  without `--force` exits 1, a missing dylib exits 1, and handing the already
  patched `gen/dyld` as the source is caught (MachOMerger then fails on the
  second merge and the run exits 3).
- Each `--work-dir` refusal was run twice, once as a dry run and once with
  `--apply`, on a copy tree whose `gen/dyld` held 31 `A`s (`55ee740f…`): a path
  under a missing parent (`cannot create …/nodir/w: its directory …/nodir is not
  a directory`), a path under a regular file (`…/plainfile2/w`, same message
  naming `…/plainfile2`), a regular file at the path itself (`… exists and is not
  a directory`), and an existing 0755 directory (`… exists with mode 0755, not
  0700`). Both runs gave the same exit status 5 and the same message in all four
  pairs; `nodir` was never created, the plain file was left as a file, and the
  0755 directory kept its mode with no entries. The sentinel stayed
  `55ee740f…` / 31 bytes and no `gen/dyld.new` was produced.
- An `--output` that is itself a directory gives exit 1 with
  `<path> is a directory; pass another --output` in both branches, with and
  without `--force`; the directory is untouched and no `<path>.tmp` appears.
  This used to reach `os.replace`, which failed with `cannot move …: Is a
  directory` after a full-sized `<output>.tmp` had already landed beside the
  output; that file was left behind while the run printed that it wrote nothing
  outside the work directory.
- A signer that exists but exits 7 is exit 0 in a dry run and exit 4
  (`the resigner exited 7`) under `--apply`; a `MachOMerger` that exits 9 is
  exit 0 and exit 3 (`MachOMerger exited 9`). Both directions match the missing
  signer row in the table.
- `--output` pointed at any protected path is refused with exit 1 before any step
  runs, and the file it named is unchanged afterwards:
  `gen/dyld` by its own path, through the `.fakelib/dyld` symlink, through a
  relative path and through a dangling link all give the same refusal with the
  31-byte sentinel (31 `A`s) at sha256 `55ee740f…` unchanged; `gen/dyld.orig` stays at
  `7eb2e72f…` / 926240 bytes, including when `--dyld` names a different file. The
  default `gen/dyld.new` is still written, and reproduces `486620f0…` byte for
  byte.
- `--dyld elsewhere-dyld.orig --output gen/dyld.orig` is refused by that same
  path rule, with `gen/dyld.orig` still at `7eb2e72f…` / 926240 bytes: the guard
  names the location, not only whichever file `--dyld` happens to read.
- A symlink planted at the staging name `<output>.tmp` is unlinked rather than
  followed: with `dyld.new.tmp` pointing at a 31-byte `gen/dyld` sentinel
  (`55ee740f…`), the run wrote `gen/dyld.new` and exited 0, the sentinel still read
  `55ee740f…` / 31 bytes, and the staging name was gone. A directory at the staging
  name instead stops the run with exit 5 and `cannot clear …dyld.new.tmp`, leaving
  no `gen/dyld.new` behind.
- If the rename fails for any other reason, the staging file is removed and
  the failure message says so (`cannot move …: <reason>; removed …tmp`). When even
  the removal fails, the message names the file (`… was left behind: <reason>`)
  instead of promising a clean tree.

**On this host**, `python3 test-rebuild-gen-dyld.py` runs 64 tests over synthetic
Mach-O images: the reader (arm64e detection, `getAMFI` by symbol, fat refusal, and
special slots counted before `hashOffset`), the dyldhook name for all six platform
combinations, the verifier (one image per refusal), the output guard (an `--output`
reaching the loader through its own path, the `.fakelib` symlink, a relative path
or a dangling link, or reaching the source, the one-time source copy or the
rollback copy, is refused and the file is left alone), the write guard (a link
planted at `dyld.inflight`, `dyld.merged` or `<output>.tmp` is dropped rather than
followed, a work directory that is a symlink, another user's, not 0700, a regular
file, or under a parent that is missing or is itself a regular file is refused
with the same exit status and message under `--apply` as in the dry run, and keeps
its mode, the work directory is created 0700, a missing output directory and a
refused work directory fail in the dry run as well as under `--apply`, a work
directory that does not exist yet under an existing directory passes the dry run
and is not created by it, an `--output` that is a directory is refused by both
branches before any byte is written, a rename that fails removes the staging file
it wrote and says so, and a directory at a write's name exits 5 instead of
raising), the platform reading (a Mac's `27.0` from `Mac14,2` comes back as no
version, every macOS release number is refused whatever its size, each iOS device
family is accepted, the identifier counts from either `hw.machine` or `hw.model`,
and a device whose `kern.osproductversion` cannot be read still refuses), and the
CLI contract (dry run writes nothing, a Mac's readings refuse instead of naming a
dylib, a device's readings pick the dylib without `--assume-ios`, a signer that is
not there stops `--apply`).

The platform cases run on any host because `ios_version()` and
`off_device_refusal()` take the sysctl reader as an argument: one case presents the
two keys a Mac reports, another the two an iPad reports, and neither needs the host
the suite runs on. `test_platform_is_not_guessed_off_a_device` runs the script as
installed, so on Linux it exercises the absent-libSystem path and on macOS the
path a real reading takes; both must refuse with a message naming
`kern.osproductversion`, which is what the case pins.

**Not verified:** that the kernel admits a dyld whose cdhash was added through
`jbctl trustcache add` rather than `DYLD_TRUSTCACHE_UUID`; and that the replaced
`gen/dyld` boots. Both need a device restart and are outside what a dry run can
establish. The byte-identical reproduction above is the evidence that the rebuild
is faithful; it does not test the swap.
