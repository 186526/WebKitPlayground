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

这条结论两端都有设备读数：第 2.1 节是 `dlopen` 收到的文本与 `realpath` 的解析结果，第 2.2 节是 dyld 实际登记的路径。修复后的反向验证见第 5.3 节：同一段代码、同一个进程形态下七步 uuid 全部非空，且与 `image list` 的七项逐条相同。**修复前后各测一次，这是对照实验，不是单次观察。**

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
2. **`preboot_form_of`：纯字符串规则。** `requested` 以 `/var/jb` 开头，`recorded` 以 `/private/preboot/` 开头，两者的尾部（`/var/jb` 之后、`/private/preboot/<uuid>/<name>/procursus` 之后的部分）逐字节相同，且 `procursus` 那个路径分量按名字相等比较。这一层不看文件系统，所以在沙箱拒绝解析符号链接的进程里仍然成立；它也正是第 2.1、2.2 节两条实测字符串的关系。
3. **`realpath` 解析后相比。** 覆盖其它形态的符号链接（例如把某个 framework 目录再链一次）。文件不存在时退回字面量文本——`/System/Library/Frameworks/WebKit.framework/WebKit` 在本设备上不存在（走共享缓存，见第 5.2 节），这一层对它不起作用，但第 1 层已经答了 `true`。

**文件名先行**是性能与误判两方面的需要：七个镜像名字互不相同，一个进程里同名镜像只有一个，所以第 2、3 层只会在「名字对得上」的候选上发生。第 2 层还要比较尾部，`/private/preboot/x/y/procursus-not/...` 这类近似目录因此不会命中，`tests/load_chain_test.c` 有一条用例钉住这一点。

**`realpath` 的声明是就地写的**（`extern char *realpath(const char *path, char *resolved);`），与 `dyld_lookup.h` 声明 `dladdr` 的做法一致：dylib 不带 SDK 编译（arm64 切片用 `-nostdinc`），`<stdlib.h>` 里的声明拿不到。实测设备上 libSystem 导出 `realpath`（`ctypes.CDLL(None).realpath` 可取到），arm64e 切片的 `llvm-nm -u` 里也有 `_realpath` 一条弱导入，`-undefined dynamic_lookup` 允许它。

---

## 四、主机测试

`tools/idevice-webkit/tests/load_chain_test.c` 新增六条用例，全部通过（`tests/run.sh` 退出 0，零 `FAIL`，ASan/UBSan 运行无报告）：

| 用例 | 钉住的结论 |
| --- | --- |
| `all seven load when dyld records the preboot form of each path` | 夹具把每次 `dlopen` 的镜像登记成第 2.1 节的 preboot 路径，七步全部加载成功 |
| `a preboot-recorded WebKit still reports its 18.3 uuid` | 第 7 步读到夹具里 WebKit 头的 uuid，不再是空串 |
| `every preboot-recorded step reports a uuid, not the empty string` | 七步逐一非空 |
| `a preboot lookalike directory does not answer for the /var/jb path` | `.../procursus-not` 不命中，`procursus` 按名字比较 |
| `the device's two names for WebKit are the same file` | 用第 2.1、2.2 节的真实字符串双向调用 `same_image_path`，结果为真 |
| `a preboot name with one more path component…`、`…another component of the shared tail…`、`a /System record is not the /var/jb file of the same name` | 三条反例：多一段目录、尾段名字不同、`/System` 与 `/var/jb` 同名文件，都不相等 |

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

安装位置 `/var/jb/usr/lib/TweakInject/WebSafeWebKitFilter.dylib` 属于 `root:wheel`，目录 `/var/jb/usr/lib/TweakInject` 是 `drwxr-xr-x root wheel`，`mobile` 无写权限，`sudo -n` 返回 `sudo: a password is required`。这次安装由塔执行，命令形状就是下面这条；本 worker 没有提权口令，没有自行安装。

装完的读数（塔在设备上读，本 worker 复核一致）：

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
