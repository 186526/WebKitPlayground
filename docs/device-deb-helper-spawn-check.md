# Device deb helper-spawn check

`com.82flex.custom-webkit` version `620.2.4-20261126231806` shipped a WebKit binary built from `66879e8`, before `ae0a207` added the registered-port helper-spawn patches. A text scan of the installed binary found none of the helper-spawn markers below, while the `WKWebsiteDataTypeCookies` control matched twice. That package could not exercise the new helper-spawn path.

Before creating a `.deb` from either a build product or `--payload`, `scripts/package-webkit-device-deb.sh` scans the staged `WebKit.framework/WebKit` using a fixed-string `grep -aFq` search. It needs no Apple SDK or symbol-table utilities. All three independently attributable markers must be present. If any is missing, packaging stops and reports the file, each missing side, and all three searched markers:

- UI spawn: `posix_spawnattr_set_registered_ports_np`, the symbol name passed to `dlsym` by the UI patch.
- Helper client: `Exiting: no XPC client connection from registered ports`, a helper-only `RELEASE_LOG_FAULT` format. The target iOS release build uses `os_log_fault` for this macro.
- Interpreter switch: `JavaScriptCoreUseJIT=0`, the environment entry the UI patch appends to the spawned helper. Its presence proves the spawn path carries the variable, not that a helper started with it survives. The variable is measured only on the payload `jsc` binary at iOS 16.1, where it returns rc=0 and `=1` or unset terminate rc=137; a `WebContent` helper has never run it. The comment in `patches/ios18-xpc-registered-port-ui.patch` records that gap, and the `canUseAssembler` byte-patch experiment in `build-state.md` crashed inside JSC initialization in a different configuration, so it neither confirms nor refutes the helper outcome.

`WK_HELPER_LAUNCH_MODE` appears in both patches, so it cannot distinguish them. Matching all three required strings passes this presence check only. It does not verify the default launch mode, every architecture slice, or successful launches on iOS 16. If the check fails, confirm the build consumed the registered-port patches and the interpreter switch, and rebuild the product before packaging it again.

Run `python3 scripts/test-package-webkit-helper-spawn.py` from the inner repository to exercise the check with synthetic binaries.
