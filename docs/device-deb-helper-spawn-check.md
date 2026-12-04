# Device deb helper-spawn check

`com.82flex.custom-webkit` version `620.2.4-20261126231806` shipped a WebKit binary built from `66879e8`, before `ae0a207` added the registered-port helper-spawn patches. A text scan of the installed binary found none of the helper-spawn markers below, while the `WKWebsiteDataTypeCookies` control matched twice. That package could not exercise the new helper-spawn path.

Before creating a `.deb` from either a build product or `--payload`, `scripts/package-webkit-device-deb.sh` scans the staged `WebKit.framework/WebKit` using a fixed-string `grep -aFq` search. It needs no Apple SDK or symbol-table utilities. All three independently attributable markers must be present. If any is missing, packaging stops and reports the file, each missing side, and all three searched markers:

- UI spawn: `posix_spawnattr_set_registered_ports_np`, the symbol name passed to `dlsym` by the UI patch.
- Helper client: `Exiting: no XPC client connection from registered ports`, a helper-only `RELEASE_LOG_FAULT` format. The target iOS release build uses `os_log_fault` for this macro.
- Helper debug marking: `Could not mark helper %d debugged`, the format string three `RELEASE_LOG_ERROR` calls in `markHelperDebuggable()` share. Commit `0a3c38a` replaced the `JavaScriptCoreUseJIT=0` environment entry with this call: the spawned helper dies inside `JSC::initialize()` when it writes its first JIT code page unless the process is already marked debugged, and `markHelperDebuggable()` spawns `/var/jb/basebin/jbctl proc_set_debugged <pid>` to mark it. Finding this format string proves the call is compiled into the shipped `WebKit`, not that a `jbctl` invocation succeeded at runtime.

`WK_HELPER_LAUNCH_MODE` appears in both patches, so it cannot distinguish them. Matching all three required strings passes this presence check only. It does not verify the default launch mode, every architecture slice, or successful launches on iOS 16. If the check fails, confirm the build consumed the registered-port patches and the helper debug-marking call, and rebuild the product before packaging it again.

Run `python3 scripts/test-package-webkit-helper-spawn.py` from the inner repository to exercise the check with synthetic binaries.
