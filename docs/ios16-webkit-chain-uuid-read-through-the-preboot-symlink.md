# 七步链的 uuid 为什么读成空串：`/var/jb` 是符号链接

本文回答一个问题：`com.websafe.idevice.plist` 里七步全部 `loaded=true`，为什么每步 `uuid` 都是空字符串。答案是 `src/load_chain.c` 的 `image_header_at` 用字符串相等比较了两条指向同一个文件、字面量却不同的路径。修复方式、为什么字面量比较必然失败、设备实测读数，以及主机测试覆盖的用例都在本文里。

读数来自 2026-12-03 的 iPad Pro 11 英寸 M2（`iPad14,4`）、iPadOS 16.1（20B82）、Dopamine 3.0.13 rootless，设备地址 `192.168.2.136`，越狱根 `/var/jb`。本轮只读、只构建、只装一个 dylib；没有重启，没有改 `/var/jb/basebin`，没有改越狱状态。

证据强度按本仓库既有三档标注：**已确证**指有设备读数原文；**有源码支撑**指能指出代码位置但没有该行为在设备上的直接读数；**假设**指只有间接推断。一条论断的强度取它最弱的一环。

---

## 一、现象：七步 `loaded=true`，七个 `uuid` 为空

2026-12-02 23:25 的 `/var/jb/var/mobile/Library/Preferences/com.websafe.idevice.plist` 原文（节选，`chain` 数组的七项）：

| index | path | loaded | images | uuid |
| --- | --- | --- | --- | --- |
| 1 | `/var/jb/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore` | `true` | 1 | 空 |
| 2 | `/var/jb/usr/lib/libwebrtc.dylib` | `true` | 1 | 空 |
| 3 | `/var/jb/usr/lib/libANGLE-shared.dylib` | `true` | 1 | 空 |
| 4 | `/var/jb/Library/Frameworks/WebCore.framework/WebCore` | `true` | 3 | 空 |
| 5 | `/var/jb/Library/Frameworks/WebKitLegacy.framework/WebKitLegacy` | `true` | 1 | 空 |
| 6 | `/var/jb/Library/Frameworks/WebGPU.framework/WebGPU` | `true` | 0 | 空 |
| 7 | `/var/jb/Library/Frameworks/WebKit.framework/WebKit` | `true` | 2 | 空 |

同一份记录里三个系统镜像的读数是完整的：`systemWebKitUuid` = `743EAFB4-D052-3C44-9307-9246B559B7C0`（16.1），`systemWebCoreUuid` = `D243ECF0-FBC2-3695-9B5A-6F661CAAE5C0`，`systemJavaScriptCoreUuid` = `D309AA36-B494-3228-BE7D-44E5674ED663`。所以读到 uuid 这条路径本身是通的，断的只是「七步」这一组。

`images` 一列同时说明七次 `dlopen` 都真的映射了镜像：第 1、2、3、5 步各加 1，第 4 步加 3，第 7 步加 2。第 6 步加 0 是 dyld 用已在场的镜像回答了请求，属另一类读数，与本次缺陷无关。**镜像在进程里、`dlopen` 返回了非空 handle，uuid 却读不到**，这就是本缺陷的形状。

---

## 二、根因：`/var/jb` 是符号链接，`dladdr` 返回的是解析后的路径

### 2.1 两条路径的字面量不同

设备上 `/var/jb` 是一个符号链接，`readlink` 原文：

```
/var/jb -> /private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0/procursus/
```

`realpath` 七个镜像，抽三个作代表：

```
/var/jb/Library/Frameworks/WebKit.framework/WebKit
  -> /private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0/procursus/Library/Frameworks/WebKit.framework/WebKit
/var/jb/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore
  -> /private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0/procursus/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore
/var/jb/Library/Frameworks/WebCore.framework/WebCore
  -> /private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0/procursus/Library/Frameworks/WebCore.framework/WebCore
```

### 2.2 dyld 登记的是解析后的那条

在同一时刻（2026-12-03 04:47）对正在运行的 Chrome（pid 2797）跑 `lldb -b -o "process attach --pid 2797" -o "image list -f -u" -o detach -o quit`，七个镜像的登记项原文（`-u` 给出各自的 `LC_UUID`，这里保留路径全文，只把共同的 preboot 前缀缩写为 `<PREBOOT>`）：

| 镜像 | 登记路径 | LC_UUID |
| --- | --- | --- |
| JavaScriptCore | `<PREBOOT>/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore` | `39762ECD-9C3A-33CD-971F-62C61DFEBDD7` |
| libwebrtc | `<PREBOOT>/usr/lib/libwebrtc.dylib` | `B22027E7-83B0-395C-9CDC-2FD3059FAB14` |
| libANGLE-shared | `<PREBOOT>/usr/lib/libANGLE-shared.dylib` | `277DB473-669B-3F0D-857A-DF23FEFA73D3` |
| WebCore | `<PREBOOT>/Library/Frameworks/WebCore.framework/WebCore` | `06CB6C38-5FA3-3847-909C-7857DABDF5DA` |
| WebKitLegacy | `<PREBOOT>/Library/Frameworks/WebKitLegacy.framework/WebKitLegacy` | `0F34B28D-8E19-37F4-8303-8735478A0AFC` |
| WebGPU | `<PREBOOT>/Library/Frameworks/WebGPU.framework/WebGPU` | `0326BC20-52D9-32C2-9C5B-22E5F38D7F93` |
| WebKit | `<PREBOOT>/Library/Frameworks/WebKit.framework/WebKit` | `3C7CFBA2-BA3D-3EA1-8C0A-C98AACBAA9D0` |

`<PREBOOT>` 就是第 2.1 节 `readlink` 读到的那条 `.../dopamine-ML13U0/procursus`。七条登记路径里没有一条以 `/var/jb` 开头。**这是本缺陷的判据：`dlopen` 收的是 `/var/jb/...`，dyld 记的是 preboot 路径，两者字面量永不相等。**

### 2.3 代码里那一次比较

修复前的 `src/load_chain.c`：

```c
static const void *image_header_at(const char *path) {
  u32 count = image_count();
  for (u32 index = 0; index < count; index++) {
    const char *name = image_path(index);
    if (name != NULL && text_equal(name, path)) {
      return _dyld_get_image_header(index);
    }
  }
  return NULL;
}
```

`text_equal` 是逐字节的 `strcmp` 语义（`src/textkit.c`）。`name` 来自 `dladdr` 的 `dli_fname`，也就是第 2.2 节那张表里的登记路径；`path` 来自 `load_chain_paths[]`，也就是第 2.1 节的 `/var/jb/...`。**两串从 `/var/jb` 与 `/private` 开始就不同，七次循环七次不等，`image_header_at` 对每一步都返回 `NULL`，`run_step` 于是不写 uuid——留下空字符串。**

这条结论两端都有设备读数：第 2.1 节是 `dlopen` 收到的文本与 `realpath` 的解析结果，第 2.2 节是 dyld 实际登记的路径。修复后的反向验证见第 5.3 节：同一段代码、同一个进程形态下七步 uuid 全部非空，且与 `image list` 的七项逐条相同。**修复前后各测一次，这是对照实验，不是单次观察。** 第 5.3 节那份读数对应 `f36bf4f` 那一版；本轮之后收紧的 preboot 根形状校验与 `realpath(path, NULL)` 只有主机证据，见第 5.2 节开头。

### 2.4 为什么当初没发现

修复前的注释写的是「comparing the path dyld recorded for each image」，前提是「dyld records the path a caller asked for」。第 2.2 节的读数否定了这个前提：dyld 记录的是它解析出来的路径。同一个仓库里 `src/idevice_webkit.c` 的 `installed_directory_path` 早就遇到了同一件事，它按 `/private/preboot/` 前缀加 `/usr/lib/TweakInject` 后缀判目录，从不做整串比较；`load_chain.c` 用了 `text_equal`，没有沿用那个结论。

### 2.5 有一处副作用值得写下来：本次设备上的 WebKit 是 620.2.4.10.8+

第 2.2 节表里七个 `LC_UUID` 与仓库文档里反复引用的那组不同（`787DFAB1-...` 对 WebKit、`39762ECD-...` 对 JavaScriptCore）。读文件本身复核，`/var/jb/Library/Frameworks/WebKit.framework/Info.plist` 的 `CFBundleVersion` 是 `620.2.4.10.8+`、`CFBundleShortVersionString` 是 `620+`，JavaScriptCore 也是 `620.2.4.10.8+`。`build-state.md:1104` 记过同一个 UUID `3C7CFBA2-...` 与同一个版本串，说明设备上这批文件在 2026-11-29 已经换过一次。

因此本文的验收判据不写成「必须等于 `787DFAB1-...`」，而写成任务给的第二条：**非空，且不等于 16.1 的 `743EAFB4-D052-3C44-9307-9246B559B7C0`**。第 5.3 节两条都成立：七步全非空，第 7 步是 `3C7CFBA2-...`。同一份记录里的 `systemWebKitUuid` 仍是 16.1 的 `743EAFB4-...`，两者不同，所以这一条同时证明了两件事：读到了镜像，且读到的是 `/var/jb` 那一代，不是应用自己链的系统那份。

---

## 三、修法：比较「是不是同一个文件」，而不是比较字节

`src/load_chain.c` 新增 `same_image_path`，按代价从低到高分三层：

```c
static bool same_image_path(const char *recorded, const char *requested) {
  if (text_equal(recorded, requested)) {
    return true;                                   /* 1. 同一串文本 */
  }
  if (!text_equal(file_name_of(recorded), file_name_of(requested))) {
    return false;                                  /* 文件名不同，必不是同一个文件 */
  }
  if (preboot_form_of(recorded, requested) || preboot_form_of(requested, recorded)) {
    return true;                                   /* 2. /var/jb 与它的 preboot 形态 */
  }
  char left[image_path_capacity];
  char right[image_path_capacity];
  resolved_path(recorded, left, sizeof(left));
  resolved_path(requested, right, sizeof(right));
  return text_equal(left, right);                  /* 3. realpath 解析后相比 */
}
```

三层各自的理由：

1. **文本相等。** `/System` 的登记项是 `/System/...`，请求也是 `/System/...`；jailbreak 根是真目录的宿主（rootful 的 `/Library/Frameworks/...`）也走这一层。这一层不做任何系统调用。
2. **`preboot_form_of`：纯字符串的根形状规则。** `requested` 以 `/var/jb` 开头，`recorded` 以 `/private/preboot/` 开头；`procursus` 之前的路径分量必须恰好四段（`private`、`preboot`、`<uuid>`、`<name>`），其中 `<uuid>` 必须是 96 位大写十六进制，与设备 preboot 卷目录名同形；`procursus` 按名字相等比较，尾段逐字节相同。这一层不看文件系统，所以在沙箱拒绝解析符号链接的进程里仍然成立。
   - 组件数量本身区分不出 preboot 根：`/private/preboot/DEADBEEF/dopamine-X/procursus` 与设备的真实路径都是 `private/preboot/<x>/<y>/procursus` 五段，设备上 `/private/preboot` 里除 96 位 UUID 目录外只有 `Cryptexes`、`active`、`cryptex1`。因此判据落在 `<uuid>` 段的形式上。
   - `<name>` 段无法用这两条字符串互相校验：`/var/jb` 里没有它的副本，`dopamine-OTHER` 配同一个 UUID 在形状规则下仍会命中。这一层只承诺形状，身份由第 3 层负责；符号链接无法解析时剩下的差别就只有形状。
3. **`realpath` 解析后相比。** 覆盖其它形态的符号链接（例如把某个 framework 目录再链一次），也是唯一能把「同一 UUID 下另一个树名」区分开的一层。文件不存在时退回字面量文本——`/System/Library/Frameworks/WebKit.framework/WebKit` 在本设备上不存在（走共享缓存，见第 5.2 节），这一层对它不起作用，但第 1 层已经答了 `true`。

**文件名先行**是性能与误判两方面的需要：七个镜像名字互不相同，一个进程里同名镜像只有一个，所以第 2、3 层只会在「名字对得上」的候选上发生。第 2 层还要比较尾部，`/private/preboot/x/y/procursus-not/...` 这类近似目录因此不会命中，`tests/load_chain_test.c` 有对应用例钉住这一点。

**`realpath` 的第二参数传 `NULL`，由 libc 分配、用完 `free`。** 固定栈缓冲不是跨平台安全的：Darwin 的 `PATH_MAX` 是 1024，glibc 是 4096，按设备尺寸开的 1024 字节缓冲在主机上会被写出界（ASan 报 `stack-buffer-overflow`）。传 `NULL` 后缓冲区与平台一致，`resolved_path` 里只需要 `extern char *realpath(const char *path, char *resolved);` 与 `extern void free(void *memory);` 两行声明，与该文件声明 `dladdr` 的 `-nostdinc` 写法一致。

---

## 四、主机测试

`tools/idevice-webkit/tests/load_chain_test.c` 相对 `e981736` 新增 15 条用例（21→36），相对 `45b035c` 新增 7 条（29→36）。全部通过：`load_chain_test` 单独 36 条 `pass`、rc=0，ASan 构建同样 36 条、零报告；`tests/run.sh` 在 clang 19.1.7 下退出 0、零 `FAIL`、409 条 `pass`，`sanitizer build: no report, exit 0`。`run.sh` 的读数在 `TMPDIR` 未设置与 `TMPDIR` 指向一个无符号链接的真实目录这两种环境下各测一次，完全相同。

| 用例 | 钉住的结论 |
| --- | --- |
| `all seven load when dyld records the preboot form of each path` | 夹具把每次 `dlopen` 的镜像登记成第 2.1 节的 preboot 路径，七步全部加载成功 |
| `a preboot-recorded WebKit still reports its 18.3 uuid` | 第 7 步读到夹具里 WebKit 头的 uuid，不再是空串 |
| `every preboot-recorded step reports a uuid, not the empty string` | 七步逐一非空 |
| `a preboot lookalike directory does not answer for the /var/jb path` | `.../procursus-not` 不命中，`procursus` 按名字比较 |
| `the device's two names for WebKit are the same file` | 用第 2.1、2.2 节的真实字符串双向调用 `same_image_path`，结果为真 |
| `the device's preboot root is matched by its 96-digit uuid segment` | 真实路径的 uuid 段是 96 位十六进制，形状校验通过 |
| `a preboot root spelled with a short uuid is a different file` | `/private/preboot/DEADBEEF/dopamine-X/procursus` 不命中；它与真实根的组件数相同，区分它的是 uuid 段形式 |
| `a preboot root with the device uuid but another tree name passes the shape rule` | 显式钉住这一层的上限：`<name>` 段无法从两条字符串互校，身份由 `realpath` 层负责 |
| `a preboot root with a non-hex uuid segment is a different file` | uuid 段出现 `G` 等非十六进制字符即不命中 |
| `a preboot root one directory short does not answer for the /var/jb path` | 缺 `<name>` 一段时组件数不足四，不命中 |
| `the long-path fixture resolves past the old stack buffer` | 在 `TMPDIR`（未设置时用 `/tmp`）下逐层 `mkdir`，直到 `realpath` 结果超过 1024 字节；三种情况让夹具建不出来，各自打印跳过原因：Darwin 的 `PATH_MAX` 是 1024、`TMPDIR` 不可写、符号链接的解析结果超过主机 `PATH_MAX` 时 `realpath` 返回 `NULL` |
| `a resolved path longer than the old stack buffer comes back as its prefix` | 对上述真实路径调 `resolved_path`：不溢出，结果等于 `realpath` 实际返回值在 1023 字节内的前缀，而不是拼出来的那条文本 |
| `a preboot name with one more path component…`、`…another component of the shared tail…`、`a /System record is not the /var/jb file of the same name` | 三条反例：多一段目录、尾段名字不同、`/System` 与 `/var/jb` 同名文件，都不相等 |

`resolved_path` 那条用例做过变异验证：把 `resolved_path` 换回 1024 字节栈缓冲实现，用同一份测试文件编译，ASan 下报 `ERROR: AddressSanitizer: stack-buffer-overflow`，栈帧是 `realpath` ← `resolved_path` ← `load_chain_test.c` 的调用点；换回修复版后 36 条全 `pass`、零报告。用例确实能失败于它命名的缺陷。

报出的写入长度是 `realpath` 解析结果长度加一，不是夹具拼出来的文本长度。夹具按文本长度停手（每层加 251 字节，超过 1536 即停），而 `TMPDIR` 经符号链接时解析结果可以比字面更短或更长，写入量随解析长度移动，而不是随文本长度移动。本机实测（clang 23.1.6 与 19.1.7 读数一致）：`TMPDIR` 指向真实目录时，把宽度从 1 扫到 255，写入量 1538 至 1788；`TMPDIR` 未设置（回落到 `/tmp`，宽 4）是 1785，`TMPDIR=/var/tmp`（宽 8）是 1538，指向一条宽 50 的真实目录是 1580。`TMPDIR` 经符号链接、目标为 `/tmp` 时解析结果比字面短，字面 510 字节起低到 1260；符号链接指向一条更长的真实目录时解析结果变长，目标宽 1500 是 3029、2555 是 4084、2560 是 4089。目录名里带 pid，pid 位数不同会让同一 `TMPDIR` 的读数差几个字节。结论不变：所有实测形态都超过原 1024 字节缓冲，最小值 1260。

同一条用例在两个环境各跑一次，结果相同：`TMPDIR` 未设置（回落到 `/tmp`）与 `TMPDIR` 指向一个无符号链接的真实目录都是 36 条 `pass`、0 `FAIL`。`TMPDIR` 经一层符号链接、以及以 `/` 结尾再经符号链接，也各测一次，均 36 条 `pass`；期望值取自 `realpath` 的实际返回值而不是拼出来的文本，所以在这些形态下都成立。

三种情况让夹具建不出来，各自打印自己的跳过原因，前缀比较那条一律整段不执行、既不打印也不计入。Darwin 的 `PATH_MAX` 是 1024，建不出超过它的链，打印 `skip: PATH_MAX is 1024 on this platform`。`TMPDIR` 不可写（例如本机的 `/var/run`，`drwxr-xr-x root root`）时打印 `skip: TMPDIR is not writable`，实测 34 条 `pass` + 1 条 skip + 0 `FAIL`、rc=0。符号链接的解析结果超过主机 `PATH_MAX`（4096）时 `realpath` 返回 `NULL` 并把 `errno` 置为 `ENAMETOOLONG`，打印 `skip: realpath could not resolve the fixture (ENAMETOOLONG)`；本机实测目标是宽 2566 的真实目录时 36 条 `pass`，宽 2570 时 34 条 `pass` + 1 条 skip + 0 `FAIL`、rc=0，整套 `tests/run.sh` 在该形态下 rc=0、407 条 `pass`、0 `FAIL`、`sanitizer build: no report, exit 0`。

夹具的登记路径是拼出来的（`device_preboot_prefix` + `/var/jb` 之后的部分），前缀是一个变量，反例用例把它换成近似值；uuid 用 `tests/load_chain_test.c` 里既有的 18.3 WebKit 头（`787DFAB1-...`），因为这条用例只关心「读到了哪个头」，不关心设备这一代是哪个版本。

原有的四条性质（顺序、`RTLD_NOW|RTLD_GLOBAL`、绝对 `/var/jb` 路径、JavaScriptCore 失败即停）不受影响，仍全部通过。

**本机 clang 版本的口径：** `tests/run.sh` 在 clang 23.1.6 下会在 `tests/file_writer_test.c:20` 以 `-Wunused-but-set-global` 失败，这是与本次改动无关的既有问题；在 clang 19.1.7 下整套通过。本文与报告里的「全部通过」指 clang 19.1.7。

---

## 五、设备侧：构建、安装与读数

### 5.1 构建

arm64 切片在主机上构建（`ld64.lld` + `-fixup_chains`，`cpusubtype 0x0`）：

```
cd tools/idevice-webkit && ARCH=arm64 ./build.sh
```

arm64e 切片在设备上构建（Apple `ld64` + iPhoneOS SDK，`cpusubtype 0x80000002`）：

```
cd /var/mobile/Documents/m262
ARCH=arm64e CLANG=/var/jb/usr/bin/clang-16 \
  LD64=/var/jb/usr/bin/ld64 SDKROOT=/var/jb/usr/share/SDKs/iPhoneOS.sdk \
  PYTHON=/var/jb/usr/bin/python3 ./build.sh
```

两个切片各自通过 `check-slice.py`（`LC_DYLD_CHAINED_FIXUPS`、无 `LC_DYLD_INFO_ONLY`、`__init_offsets` 非空、无单下划线 `_dyld_` 引用），也各自通过 `check-signature.py`（identifier 是 `WebSafeWebKitFilter.dylib`、flags 0x0）。`llvm-lipo-16 -create` 合成后 `-info` 输出：

```
Architectures in the fat file: sign/WebSafeWebKitFilter.fat.dylib are: arm64 arm64e
```

产物 170544 字节。

### 5.2 安装

**本节到第 5.3 节的设备读数对应的是 `f36bf4f` 那一版源码，不是当前分支 tip。** 两条 P2 修复（`realpath(path, NULL)` 与 `preboot_has_uuid_root`）在 `f36bf4f` 与 `45b035c` 里都不存在，它们是后来单独提交到 `feat/r15-inner-chain-uuid-realpath2` 上的。因此：

- 七步 uuid 全部非空、以及第 7 步 `3C7CFBA2-...`，证明的是**上一版 `same_image_path`**（文本相等、`preboot_form_of` 旧形状、`realpath` 1024 缓冲三层）在设备上有效。
- 收紧后的 `preboot_form_of`（uuid 段必须是 96 位大写十六进制）**没有设备读数**，只有主机用例，其中包含设备实测的两条真实字符串（`the device's preboot root is matched by its 96-digit uuid segment`、`the device's two names for WebKit are the same file`）。
- `realpath(path, NULL)` 同样只有主机证据：设备上旧实现（1024 字节栈缓冲）本来就符合 Darwin `PATH_MAX`，这次改动不改变设备行为。
- 本轮（round-5 文档修订）没有重装，也没有再动设备：安装与回滚都需要提权，设备锁屏时做不了。要在设备上取得对应当前源码的读数，需按第 5.1 节重建后再走一遍本节流程，装完的 sha256 会与下面任何一个都不同。

**设备当前状态：05:30 已回滚，live 文件是备份那一份。** 05:09 装上的 `170544 / 2fca4e5f…` 那份构建在 Chrome 里触发了崩溃回归（细节见 `build-state.md`，本任务不重复调查），塔在 05:30 把它换回安装前的备份。因此：

| 状态 | 路径 | 字节 | sha256 | 时间 |
| --- | --- | --- | --- | --- |
| **当前 live** | `/var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib` | 170464 | `f4340c9c…` | Dec 3 07:29 |
| 历史（05:09–05:30） | 同上，已被覆盖 | 170544 | `2fca4e5f…` | Dec 3 05:09 |

live 的 sha256 与本节末尾「原文件备份」那一行逐位相同，也就是设备现在跑的是安装前的原件。第 5.3 节 05:15 的七步 uuid 读数取自历史那份（05:09–05:30 期间 live），不是当前 live 文件的读数。塔在 08:36 复读设备确认了上表 live 一行。

安装位置 `/var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib` 属于 `root:wheel`，目录 `/var/jb/usr/lib/TweakInject` 是 `drwxr-xr-x root wheel`，`mobile` 无写权限，`sudo -n` 返回 `sudo: a password is required`。05:09 那次安装与 05:30 的回滚都由塔执行；本 worker 没有提权口令，没有自行安装。

**历史读数：05:09 装上的那份，05:30 已回滚，不在设备上。** 下面是塔在设备上读、本 worker 复核一致的读数，对应上表的「历史」一行：

```
-rwxr-xr-x 1 root wheel 170544 Dec  3 05:09 /var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib
2fca4e5f48e508994d571c340a9b4516f18f03a9399e73356fd2bc436448eb93
```

这个 sha256 与第 5.1 节产出的 `/var/mobile/Documents/m262/sign/WebSafeWebKitFilter.fat.dylib` 逐位相同。

安装命令（`<密码>` 由执行人输入、不落盘）：

```sh
ssh mobile@192.168.2.136 'echo "<密码>" | sudo -S -p "" cp /var/mobile/Documents/m262/sign/WebSafeWebKitFilter.fat.dylib /var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib && echo "<密码>" | sudo -S -p "" chown root:wheel /var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib && echo "<密码>" | sudo -S -p "" chmod 755 /var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib'
```

原文件备份（已执行、已核对 sha256 逐位相同）：

```
/var/mobile/Documents/webSafe-1796245529.dylib   170464 字节
f4340c9ccb6358cbcd6b92ddbb35f91d5ca99c81cae47bd76905f7d3138ccd5a
```

回滚就是把备份拷回去，再重复 `chown root:wheel` 与 `chmod 755`：

```sh
ssh mobile@192.168.2.136 'echo "<密码>" | sudo -S -p "" cp /var/mobile/Documents/webSafe-1796245529.dylib /var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib && echo "<密码>" | sudo -S -p "" chown root:wheel /var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib && echo "<密码>" | sudo -S -p "" chmod 755 /var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib'
```

### 5.3 读数：修复后七步的 uuid

**本节读数取自 05:09–05:30 的 live 文件（`170544 / 2fca4e5f…`，对应 `f36bf4f` 那版源码），05:30 已回滚，不是设备当前 live 文件的读数。** 当前的 live 文件是安装前的备份，见第 5.2 节的状态表。

装好之后重启一次 Chrome（`killall -9 Chrome`，再 `uiopen "googlechrome://open?url=http://127.0.0.1/"`），因为已在运行的进程里那份 dylib 是旧的、构造函数不会再跑一遍；随后读 plist。2026-12-03 05:15 的 `com.websafe.idevice.plist` 原文（`bundleId = com.google.chrome.ios`，`timestamp = 1796246133`，`chainLoaded = 7`，`chainStopped = 0`）：

| index | path | loaded | images | uuid |
| --- | --- | --- | --- | --- |
| 1 | `/var/jb/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore` | `true` | 1 | `39762ECD-9C3A-33CD-971F-62C61DFEBDD7` |
| 2 | `/var/jb/usr/lib/libwebrtc.dylib` | `true` | 1 | `B22027E7-83B0-395C-9CDC-2FD3059FAB14` |
| 3 | `/var/jb/usr/lib/libANGLE-shared.dylib` | `true` | 1 | `277DB473-669B-3F0D-857A-DF23FEFA73D3` |
| 4 | `/var/jb/Library/Frameworks/WebCore.framework/WebCore` | `true` | 3 | `06CB6C38-5FA3-3847-909C-7857DABDF5DA` |
| 5 | `/var/jb/Library/Frameworks/WebKitLegacy.framework/WebKitLegacy` | `true` | 1 | `0F34B28D-8E19-37F4-8303-8735478A0AFC` |
| 6 | `/var/jb/Library/Frameworks/WebGPU.framework/WebGPU` | `true` | 0 | `0326BC20-52D9-32C2-9C5B-22E5F38D7F93` |
| 7 | `/var/jb/Library/Frameworks/WebKit.framework/WebKit` | `true` | 2 | `3C7CFBA2-BA3D-3EA1-8C0A-C98AACBAA9D0` |

**七步全部非空，且第 7 步与 16.1 的 `743EAFB4-D052-3C44-9307-9246B559B7C0` 不同**，两条验收判据都成立。

同一时刻对重启后的 Chrome（pid 10842）跑 `lldb -b -o "process attach --pid 10842" -o "image list -f -u" -o detach -o quit`，七条登记项：

```
[901] <PREBOOT>/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore 39762ECD-9C3A-33CD-971F-62C61DFEBDD7
[902] <PREBOOT>/usr/lib/libwebrtc.dylib                                     B22027E7-83B0-395C-9CDC-2FD3059FAB14
[903] <PREBOOT>/usr/lib/libANGLE-shared.dylib                               277DB473-669B-3F0D-857A-DF23FEFA73D3
[904] <PREBOOT>/Library/Frameworks/WebCore.framework/WebCore                06CB6C38-5FA3-3847-909C-7857DABDF5DA
[905] <PREBOOT>/Library/Frameworks/WebGPU.framework/WebGPU                  0326BC20-52D9-32C2-9C5B-22E5F38D7F93
[907] <PREBOOT>/Library/Frameworks/WebKitLegacy.framework/WebKitLegacy      0F34B28D-8E19-37F4-8303-8735478A0AFC
[908] <PREBOOT>/Library/Frameworks/WebKit.framework/WebKit                  3C7CFBA2-BA3D-3EA1-8C0A-C98AACBAA9D0
```

七行的 uuid 与 plist 七项逐条相同，说明报告读到的是进程里真实在跑的镜像，而不是磁盘上的字节。**这是本修复的验收证据：修复前同一份 plist 的七项全为空串，修复后七项与进程登记项一一对应。**

同一份记录里另外两项读数：`systemWebKitUuid = 743EAFB4-D052-3C44-9307-9246B559B7C0`（16.1，系统的），`matchVia = classes`，`stage = 7`，`sharedJscStatus = performed`，`selfError` 为空。七步的 uuid 集合与系统那一组的 WebKit 项不同，这正是「七步链读到的是 `/var/jb` 那一代」的判据。

---

## 六、与本缺陷无关但本轮实测到的事实

- **`/System/Library/Frameworks/WebKit.framework/WebKit` 在磁盘上不存在**（`ls` 返回 `No such file or directory`），`JavaScriptCore` 同样。这两个框架走共享缓存，所以任何「对 `/System` 路径做 `realpath` 再比较」的方案在本机读不到文件，必须保留第 1 层文本比较。
- **设备上自建二进制一律被 SIGKILL**（`rc=137`），`ldid -S` 之后同样如此，与 `AGENTS.md` 记的一致。因此本轮无法用「在设备上编译一个小程序跑比较逻辑」的办法代替读 plist；`lldb expr` 也跑不通（`couldn't install checkers`）。
- **`mobile` 可以 `lldb` attach 已在运行的 Chrome**，`image list -f -u` 能读出第 2.2 节那张表。
