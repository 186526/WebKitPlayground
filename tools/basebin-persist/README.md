# Put the patched basebin back for the current booted session

On this device the patched basebin is gone after every jailbreak. Dopamine deletes the entire `/var/jb/basebin` tree unconditionally (`DOBootstrapper.m:341`) and re-extracts it from the `basebin.tar` inside its own app bundle (`:381`), then recomposes `gen/dyld` from the `dyldhook_merge.*.dylib` that extraction just put back (`basebin_gen.m:112`, `:153`, called from `DOJailbreaker.m:684`). Nothing on that path compares versions or keeps an existing file.

This tool restores three files from a copy the jailbreak never touches. It runs once per boot from a plain LaunchDaemon, so it also runs after every userspace reboot. **Its reach is one booted session.** The image is factory every time; see "What this does not do" below for why, and for what would change that.

| File | Size | SHA-256 | What it carries |
| --- | --- | --- | --- |
| `dyldhook_merge.arm64e.iOS16-17.dylib` | 75952 | `9fb3b9c0e2ae128b54ae3151b9f97505622140280152d01e3977a143513970c4` | the two framework-override hooks, `1 1 1 1` |
| `systemhook.dylib` | 234336 | `d7045cd4850eb0c7498d0a63a4de797aeffc7577a21379fd774c4bc219fbe13f` | the four `DYLD_FRAMEWORK_PATH` / `DYLD_LIBRARY_PATH` writes |
| `basebin.tc` | 640 | `2ff0e674cf4e4a874006273528dd3659abfe004b17e2af3ab83f71263a46ba96` | the trustcache that names the two dylibs above |

The two dylibs are the only members that differ between the factory tar and the patched tar in a way that touches the dyld layer; the other 16 differing members are unrelated to the override hooks, as `docs/ios16-basebin-persistence-20261202.md` §2 sets out. `gen/dyld` is never restored from a saved copy and never becomes patched through this tool's default path: it is composed at every jailbreak from the hook that `DOBootstrapper.m:381` extracted, which is always the factory one.

## Why the trustcache is restored too

The patched `systemhook.dylib` has two slices and therefore two cdhashes, and neither is in the factory `basebin.tc`; that file names the two factory `systemhook` cdhashes instead. Restoring the two dylibs and leaving the factory trustcache in place leaves the trustcache describing files that are no longer on disk and naming nothing about the file that is. `basebin.tc` is the third file this tool writes so the pair on disk and the cache that describes them stay consistent with each other and with what Dopamine itself would upload.

It is not measured to gate library loading on this device. The composed `gen/dyld` carries Dopamine's `getAMFI -> mov x0, #0xff; ret` stub — bytes `0xd2801fe0d65f03c0` at file offset 118444 in the live image, absent from `dyld.orig` — so AMFI does not refuse a dylib whose cdhash the trustcache lacks. The reviewer ran four variants through `DYLD_INSERT_LIBRARIES` on the device (factory `systemhook`, patched `systemhook`, a one-byte-tampered copy, a freshly compiled never-signed dylib) and all four mapped. The restore is about keeping the file correct, not about unblocking a load that was measured to fail.

The trustcache the CI tar ships cannot be used for that. It describes 16 members, 24 of which are not on the device, and `tools/verify-basebin-trustcache.py` reports `24 uncovered / 24 orphan` against it. The file this tool restores is recomputed instead: take the factory file's 28 entries, drop the two factory `systemhook` cdhashes, add the two patched ones, and sort by cdhash. Every other entry is the factory one, unchanged, and the result is still 640 bytes (24-byte header + 28 entries of 22). The script pins both the recomputed digest and the two cdhash pairs, and refuses rather than writing a file that does not carry the patched pair and drop the factory pair.

At the next jailbreak Dopamine re-extracts its own `basebin.tc` again and deletes this one with the rest of `<JB>/basebin`; this daemon then replays the three files on that boot, again for that session only.

## The judgement, and why it is not a byte count

The only reading that counts is the four `_MACHOMERGER_HOOK_` token counts, in the order `dlopen_from`, `isOverridablePath`, `isAlwaysOverridablePath`, `__fcntl`. The target is `1 1 1 1` for both `gen/dyld` and `dyldhook_merge.arm64e.iOS16-17.dylib`.

**A byte count cannot tell the two states apart.** Both the factory and the patched form of `gen/dyld` are "merged body + 2 bytes of alignment + a 25600-byte signature slot", and the signature slot is the same size either way, so both can be 974016 bytes. That mistake has already been made once on this device; the file's own size is only meaningful when it is being compared byte for byte against a known-good copy.

For the two libraries a size does help, but only beside the digest: `systemhook.dylib` at 234336 bytes with the wrong bytes is a hybrid tar that swapped a member without recomputing `basebin.tc`. Hence the digest, not the length, decides.

## Install

Everything below is run from the device, as root. Nothing here touches `/System`, `Dopamine.app`, or a file the kernel has mapped.

**Step 1: stage the two dylibs where a jailbreak cannot reach them.**

`<JB>/usr/libexec/` sits outside the `basebin/` subtree the jailbreak deletes, so these files survive a re-jailbreak. The source can be either a tar or the copy this tool saves on its first run.

The two dylibs come from the patched tar:

```sh
sudo mkdir -p /var/jb/usr/libexec/custombasebin/saved
cd /var/jb/usr/libexec/custombasebin/saved &&
sudo tar -xf /var/mobile/Documents/basebin.tar \
  basebin/dyldhook_merge.arm64e.iOS16-17.dylib basebin/systemhook.dylib
sudo mv basebin/dyldhook_merge.arm64e.iOS16-17.dylib basebin/systemhook.dylib . &&
sudo rmdir basebin
sudo chmod 0644 dyldhook_merge.arm64e.iOS16-17.dylib systemhook.dylib
```

Check the two dylib digests against the table above before going further:

```sh
sha256sum /var/jb/usr/libexec/custombasebin/saved/*.dylib
```

`basebin.tc` is not staged by hand and is never taken from the patched tar — that tar's own copy is the 16-member file described above. The script recomputes it on every run from a factory tar: it reads the factory `basebin.tc` out of `--factory-tar` or the `basebin.tar` inside the installed `Dopamine.app`, drops the two factory `systemhook` cdhashes, adds the two cdhashes it derives from the patched `systemhook.dylib` it is about to install, sorts, and requires the result to equal the pinned digest `2ff0e674…`. If no factory tar is readable, or the recomputed file does not match, the run refuses with exit 4 and replaces nothing.

**Step 2: stage the script and the job.**

```sh
sudo mkdir -p /var/jb/usr/libexec/custombasebin
sudo install -o root -g wheel -m 0755 restore_basebin.py \
  /var/jb/usr/libexec/custombasebin/restore_basebin.py
sudo install -o root -g wheel -m 0644 com.custombasebin.restore.plist \
  /var/jb/Library/LaunchDaemons/com.custombasebin.restore.plist
```

`ProgramArguments[0]` is `/var/jb/usr/bin/python3` and the script is `[1]`. Naming the script first makes launchd fail with `78: EX_CONFIG` before the script runs, because xpcproxy will not `posix_spawn` a `#!` file. Both this plist and `com.customwebkit.gpu-usr-lib-relink.plist` are shaped that way for that measured reason.

**Step 3: run it once by hand and read the result.**

```sh
sudo /var/jb/usr/bin/python3 /var/jb/usr/libexec/custombasebin/restore_basebin.py \
  --jb /var/jb --log /var/jb/usr/libexec/custombasebin/restore.log
sudo /var/jb/usr/bin/python3 /var/jb/usr/libexec/custombasebin/restore_basebin.py \
  --check --libraries-only --jb /var/jb \
  --log /var/jb/usr/libexec/custombasebin/restore.log
```

The `--check --libraries-only` run must exit 0: the default path restores the two dylibs and the trustcache but leaves `gen/dyld` at the factory bytes, which is where it stays, so a plain `--check` exits 3 on that path by design. `--libraries-only` is the gate the install step needs. If the libraries were not replaced, `--check --libraries-only` exits 3 and names which file still carries the factory bytes; `hooks [1, 0, 0, 1]` on `gen/dyld` is the expected reading on every boot.

**Step 4: load the job.**

```sh
sudo launchctl bootstrap system /var/jb/Library/LaunchDaemons/com.custombasebin.restore.plist
sudo launchctl print system/com.custombasebin.restore
```

Require `runs = 1` and `last exit code = 0`. `78` means `ProgramArguments[0]` is wrong. Any other non-zero code is named in the exit-status table below.

To make the job survive a re-jailbreak it only has to stay in `<JB>/Library/LaunchDaemons`: launchdhook injects every plist in that directory into launchd (`daemon_hook.m:38-49`), and that directory is outside the deleted subtree. Confirm the injection after the next boot rather than assuming it:

```sh
launchctl print system/com.custombasebin.restore
```

## Why a plain LaunchDaemon, not `jbctl internal startup`

`jbctl internal startup` does not touch basebin at all: its whole body is `protection_set_active(true)` and `uicache -a` (`internal.m:172-186`). It also exits 255 on every run, because that branch falls through to the function's closing `return -1` (`internal.m:191`), and `runs = 1` shows it runs once per boot. Nothing that has to repeat can be hung off it.

A `RunAtLoad` daemon under `<JB>/Library/LaunchDaemons` has none of those properties. The jailbreak flow ends with a userspace reboot (`DOJailbreaker.m:724`), so the launchd that starts afterwards is strictly later than the re-extraction and the recomposition: the daemon sees the fresh factory `basebin/` and is the first thing to write over it.

## Exit status

| Code | Meaning | What to read |
| --- | --- | --- |
| 0 | target state in place, or nothing to do | `hooks [1, 1, 1, 1]` on `dyldhook_merge`; `hooks [0, 0, 0, 0]` on `systemhook.dylib` is its designed reading — it carries environment-variable writes, not `_MACHOMERGER_HOOK_` tokens |
| 1 | non-root run against an unwritable `/var/jb/basebin` | launchd runs this as root; a uid 501 run means it was run by hand |
| 3 | a guard refused and nothing was replaced | the line after the refusal names which guard |
| 4 | no source holds the pinned bytes, or the rebuild input is missing | the digest the source had |
| 5 | the rebuild tool failed, or its output did not verify | the `rebuild|` lines above it |
| 6 | a replacement could not be completed | the `OSError` text, the file that failed, and the files this run already replaced |

A non-zero exit on the boot path is not harmless: launchd records it and may throttle the job. The two cases that are expected to be non-zero are deliberately loud, so they show up in the log instead of looking like a match.

A failed log write never changes the exit status. The default log is `<JB>/usr/libexec/custombasebin/restore.log`, not under `/var`, so a `/var` that is not writable at that point in boot cannot turn a successful restore into a failure.

## Rollback, without rebooting

Every write this tool makes is a rename, never an in-place overwrite: the live file is renamed aside and the new one renamed in, which keeps the old inode of a file that may still be mapped reachable. That is what `basebin_gen.m:159-166` does for the same reason.

The first run parks the pre-restore bytes of each of the three files at `<JB>/usr/libexec/custombasebin/previous/`, and leaves that copy alone on later runs, so it always holds the state from before the first restore. `--rollback` puts them back by rename. A parked copy is installed only if its size and SHA-256 match the factory row in the table below, the same check the factory-tar leg makes, so a damaged or foreign file in `previous/` refuses the rollback (exit 4, nothing replaced) instead of being put back:

```sh
sudo launchctl bootout system/com.custombasebin.restore
sudo /var/jb/usr/bin/python3 /var/jb/usr/libexec/custombasebin/restore_basebin.py \
  --rollback --jb /var/jb --log /var/jb/usr/libexec/custombasebin/restore.log
sudo rm /var/jb/Library/LaunchDaemons/com.custombasebin.restore.plist
```

If there is no parked copy — the job was never run, or `previous/` was cleared — `--rollback` falls back to the factory members of the `basebin.tar` behind `--factory-tar` or the one inside the installed `Dopamine.app` bundle, and accepts only bytes that match the factory values in the table below. The fallback is per file, not all-or-nothing: a `previous/` that holds only some of the three (the shape a restore that failed part-way leaves) still rolls the rest back from the tar. If a file is in neither place, the rollback says which one and exits 4 without printing "rollback done"; it does not report success on a partial rollback.

| Factory file | Size | SHA-256 |
| --- | --- | --- |
| `dyldhook_merge.arm64e.iOS16-17.dylib` | 74352 | `1e90c5a3840534de61afb78e07308656bb1d63ddbf05eec4383136c61aa7735f` |
| `systemhook.dylib` | 233520 | `6f16c545abda8b0eabfdf8b03542f90587956b825d9500df67889c98c50df432` |
| `basebin.tc` | 640 | `12bdb75e696230aa89c941a1e045158341582fb904f27831f42acb8a59878739` |

`--rollback` does not touch `gen/dyld` unless `CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1` is set. Without it the dyld leg is refused, the rest of the rollback still completes, and `gen/dyld.old` is kept rather than consumed, so a second rollback still finds it. With the switch set, `gen/dyld.old` is renamed over the live `gen/dyld` and a copy of `dyld.old` is left in place. The same five-panic reason from the section below governs this leg.

Then confirm the device is back to the factory state:

```sh
/var/jb/usr/bin/python3 /var/jb/usr/libexec/custombasebin/restore_basebin.py --check --jb /var/jb
```

On a factory basebin that exits 3 and prints `hooks [1, 0, 0, 1]`. The rollback is complete at that point, and it never needed a reboot. Stopping the job first matters: a loaded job that is still in `<JB>/Library/LaunchDaemons` runs again at the next boot and undoes the rollback.

## What this does not do, and the five kernel panics

**It does not make `gen/dyld` patched, and no default path can.** The three restored files live in `<JB>/basebin`, and Dopamine deletes that whole tree on every jailbreak (`DOBootstrapper.m:341`) and then extracts `Dopamine.app/basebin.tar` back over it (`:381`). Only after that does `basebin_gen.m:112` read `dyldhook_merge.arm64e.iOS16-17.dylib` and `:153` merge it into `gen/dyld`, from `DOJailbreaker.m:684`. The daemon is `RunAtLoad` and so starts strictly after `rebootUserspace` at `:724`. So the hook the merge reads is always the factory one this tool never wrote, `gen/dyld` is factory on every boot, and the WebKit override never activates through this path. What the daemon does achieve is that `systemhook.dylib` and `basebin.tc` are the patched build for the current booted session.

`--rebuild-dyld` runs `tools/basebin-restore/rebuild-gen-dyld.py` and stages a verified rebuild. Moving it over the live `gen/dyld` needs a second switch, `--install-rebuilt-dyld`, and that switch refuses unless `CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1` is in the environment. A swap made that way lasts until the next jailbreak, which deletes the hook and recomposes the image from the factory one again.

The only route that would make the composition itself use the patched hook is replacing the `basebin.tar` inside the `Dopamine.app` bundle, since that is the tar `:381` extracts. That is out of scope for this tool and is written up separately under M265.

That refusal is not caution for its own sake. On 2026-11-25, replacing the file `/usr/lib/dyld` resolves to caused five kernel panics in nine minutes (`build-state.md`, 第十二轮 §3):

| Time | Panic |
| --- | --- |
| 00:51:11 | `initproc exited -- exit reason namespace 2 subcode 0x5` |
| 00:56:21 | `pmap_mark_page_as_ppl_page_internal: page still has mappings, pa=0x8d4d18000 @pmap_data.c:1101` |
| 00:56:58 | same, `pa=0xa80b8c000` |
| 00:58:58 | same, `pa=0xaaf89c000` |
| 01:00:37 | same, `pa=0x9d75c0000` |

The four `pmap` panics have four different addresses, so this is not one fixed page being re-referenced: the kernel is refusing to mark a page as PPL-protected while something still maps it. Every one of them happened while a file was being put at the path the running dyld was loaded from. `pa` differs each time; the trigger does not.

A replacement at that path did succeed on this device once, on 2026-11-26, with a different `jbctl` / `MachOMerger` / `basebin.tc` triple: 564 in-window crash reports carry the re-signed `gen/dyld` (UUID `444f5041`), and `uptime` does not drop across it, so it ran in a live system. This tool has not replaced that path successfully, and none of its code paths does so without the switch.

**It does not touch `launchdhook.dylib`.** The same nine minutes closed that path too: installing a patched `launchdhook.dylib` through `jbctl update basebin` is what put the device into the state where the first panic happened, and the only recovery was a manual re-jailbreak. This tool never opens that file, never writes under `<JB>/basebin/.fakelib`, and never touches launchd's service table. On the default boot path exactly three file names are written under `<JB>/basebin/`: `dyldhook_merge.arm64e.iOS16-17.dylib`, `systemhook.dylib`, and `basebin.tc`. Two more names are reachable only behind `CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1`: `gen/dyld.old`, which is parked before the live swap, and `gen/dyld` itself, which only `--install-rebuilt-dyld` or `--rollback` replaces.

**It writes `basebin.tc` as a file, and never uploads a trustcache to the kernel.** The file on disk is the one `jbctl update basebin` and Dopamine both upload as the basebin trustcache; Dopamine itself extracts its own copy at `:381` and later uploads that. No `jbctl trustcache add` is used for anything: that call appends to the jailbreak trustcache under `BASEBIN_TRUSTCACHE_UUID` with `hash_type = 1`, not to the one Dopamine builds under `DYLD_TRUSTCACHE_UUID` with `hash_type = 2` (`trustcache.c:218-229` against `:375-398`). Nothing this tool does reaches the kernel's trustcache list during the current boot.

**It does not mount anything.** No bindfs, no unionfs, no write to `/System`.

## Verifying it end to end

Reproducing the four-token reading by hand is one command; the script's `--check` runs the same reading:

```sh
/var/jb/usr/bin/python3 -c "
import re,hashlib,struct,time
names=[b'dlopen_from',b'isOverridablePath',b'isAlwaysOverridablePath',b'__fcntl']
for p in ['/var/jb/basebin/gen/dyld','/var/jb/basebin/dyldhook_merge.arm64e.iOS16-17.dylib','/var/jb/basebin/systemhook.dylib']:
    d=open(p,'rb').read()
    t=re.findall(rb'_MACHOMERGER_HOOK_[A-Za-z0-9_\$]+', d)
    print(p.split('/')[-1], len(d), [sum(1 for x in t if n in x) for n in names], hashlib.sha256(d).hexdigest()[:16])
d=open('/var/jb/basebin/basebin.tc','rb').read()
print('basebin.tc', len(d), struct.unpack_from('<I', d, 20)[0], 'entries', hashlib.sha256(d).hexdigest()[:16])
print('read_at', time.strftime('%Y-%m-%d %H:%M:%S %Z'))
"
```

A file reading of `1 1 1 1` proves the bytes on disk are right. It does not prove the kernel adopted them. That second half needs a boot in which a dyld carrying the hooks was loaded, and is read as the source path of the loaded images in a live process:

```sh
lldb -b -o 'process attach --pid <pid>' -o 'image list -o -f' -o detach -o quit 2>/dev/null \
  | grep -E 'WebKit\.framework/WebKit$|WebCore\.framework/WebCore$|JavaScriptCore\.framework/JavaScriptCore$'
```

The three images must resolve to `/var/jb/Library/WebKitOverride` or `/var/jb/Library/Frameworks`, not to `/System/Library`. Read all three: a mixed answer means the UI process changed and the helpers did not, or the reverse. Through this daemon's path the answer is `/System/Library` on every boot, because `gen/dyld` is composed from the factory hook (see "What this does not do"); this reading is how you would tell that a different route had changed it, not something an install of this tool is expected to switch.

## Testing on a build host

```sh
TMPDIR=<a writable dir> ./test_restore_basebin.py
```

Twenty cases, no device, no root, no make. The script under test takes its jailbreak root from `--jb`, so a temporary directory tree stands in for `/var/jb`. The cases are: a factory tree with a good source, an idempotent second run (checked by inode and mtime, not by the tool's own report), no source at all, a source with the right size and wrong bytes, an unwritable log file, a non-root run against an unwritable basebin, the refused live-dyld swap, `--rollback` (which also proves the trustcache goes back to the factory bytes), `--rollback --dry-run` from the parked copies, `--rollback --dry-run` on the factory-tar fallback leg (no parked copy, all three members restored from the tar), a rollback that leaves the live `gen/dyld` alone and keeps `gen/dyld.old`, `--check` on both states, the trustcache recomputed from a factory tar with a tampered factory tar refused, a rollback from a `previous/` that holds only some of the three (the shape a failed restore leaves), a rollback that refuses to report success when neither `previous/` nor a factory tar can supply a file, a rollback that refuses to write at all when one of the three cannot be recovered, a rollback that is a no-op because all three live files already hold the factory bytes, a rollback that refuses a parked `previous/` copy whose size and digest are not the factory ones, a rollback whose second staged write fails with `ENOSPC` (exit 6, exactly one `replaced` line, the two files past it still patched), and `--check` against a `--jb` with no basebin refused non-zero.

By default the test runs synthetic Mach-O files, and it always rewrites the trustcache digests and the four cdhash constants in a copy of the script: the trustcache this fixture builds is the recomputed 28-entry file, never the 16-member one the CI tar carries. Point `CUSTOMBASEBIN_PATCHED_DIR` at a directory holding the real two dylibs (for example `artifacts/basebin/basebin-ci/basebin/`) to run the bytes the script actually pins for those two; the trustcache is still built from their cdhashes:

```sh
CUSTOMBASEBIN_PATCHED_DIR=<repo>/artifacts/basebin/basebin-ci/basebin ./test_restore_basebin.py
```

## What is not verified

`gen/dyld` staying factory on every boot is read from the source order above, not from a re-jailbreak on this device: `DOBootstrapper.m:341` deletes the tree, `:381` re-extracts it, `basebin_gen.m:112`/`:153` compose from that extraction, and `DOJailbreaker.m:724` reboots the userspace before the daemon can run. The consequence — that the WebKit override never activates through this path — follows from that order, and the reading that would confirm it is a post-jailbreak `--check` showing `[1, 0, 0, 1]` on `gen/dyld`, which is also what every `--check` on this device has shown so far.

The two library swaps, the trustcache swap and the `--rollback` swap were exercised on this host against staging trees, and the whole path was then driven on the device against a throwaway jailbreak root under `/var/jb/tmp/` on 2026-12-03 04:00 CST: the factory files were taken from the installed `Dopamine.app/basebin.tar`, the restore recomputed `basebin.tc` from that tar's factory copy and produced `2ff0e674…`, `--check --libraries-only` exited 0, `--rollback` put all three back to `1e90c5a3…` / `6f16c545…` / `12bdb75e…`, and a plain `--check` then exited 3. The read-only `--check` against the real `/var/jb` on the same day still reports the factory state (`gen/dyld` 974016 / `[1, 0, 0, 1]`, `dyldhook_merge` 74352 / `1e90c5a3…`, `systemhook` 233520 / `6f16c545…`, `basebin.tc` 640 / `12bdb75e…`). Nothing was written to `/var/jb/basebin` and the job has not been installed.

## Files

| File | Purpose |
| --- | --- |
| `restore_basebin.py` | the restore, `--check`, `--dry-run`, `--rollback` and the two opt-in rebuild switches |
| `com.custombasebin.restore.plist` | the `RunAtLoad` LaunchDaemon, no `KeepAlive` |
| `test_restore_basebin.py` | the twenty-case host-side suite |
