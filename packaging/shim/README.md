# BrowserEngineCore shim

`BrowserEngineCore` 是本项目唯一的二进制载荷。它提供三个 `be_memory_inline_jit_*`
符号，让 18.3 的 JSC 判定当前进程有内联 JIT 能力：`useFastJITPermissions` 为 1，
JSC 走 comm page 的 per-thread rwx 切换，`initializeSeparatedWXHeaps` 整块被跳过。
106.1 的 JSC 用 `vm_remap` 建可写别名时会清掉 `used_for_jit` 并剥掉执行位，那是
JIT 与 WASM 在这台设备上崩溃的直接原因。

- `BrowserEngineCore`：验收过的二进制，33968 字节，
  sha256 `6534e5d5e75c35176809c152140555a964e8d6a3c5003e1734ec9eb264c2ca29`
- `BEMemoryStub.c`：它的源码，用 `clang -arch arm64e -dynamiclib -undefined dynamic_lookup`
  在 macOS 或设备上编译
- `build-shim-on-device.sh`：在设备上编译的脚本。**arm64e 切片只能在 macOS 或
  设备上编译**：本机的 `ld64.lld` 对 `-arch arm64e` 拒绝 `-fixup_chains`，不给这个
  flag 写出的镜像 dyld 按 arm64 处理，constructor 不执行。

签名用 `ldid -S` 在设备上只对小二进制可行；这个文件 34 KB，属于可行范围。
如果重新编译，把产物放在这里，并更新本次的 sha256 与 `build-override-deb.sh`
里的常量，两者必须一致。
