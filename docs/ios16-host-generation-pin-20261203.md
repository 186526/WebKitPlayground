# 宿主进程已经两代并存，缺口在 helper：三条依赖路径各自的失败点（2026-12-03）

设备：iPad Pro 11 英寸 M2（`iPad14,4`），iPadOS 16.1（20B82），Dopamine 3.0.13 rootless，`/var/jb` 指向 preboot 下 `dopamine-ML13U0/procursus/`。本节全部操作只读，未安装、未重启、未改签名、未碰 `/var/jb/basebin` 与 `Dopamine.app`。设备侧写入只发生在 `/tmp`，脚本已删。

本文回答一个问题：**宿主（UI）进程与 helper 进程各自加载的是哪一代 WebKit，以及两者差在哪里。** 答案是宿主已经同时持有两代、且链上读的是 `/var/jb` 那一份；helper 只持有 `/System` 那一份，卡在三条依赖路径上。

证据分三档，与仓内其他文档一致：**设备实测**（附读数原文）、**已读源码**（给出文件与行号）、**未验证**（既无读数也无源码）。一条论断的强度取它最弱的一环。

---

## 一、结论先行

**结论 1（设备实测）。宿主进程两代并存，且 `/var/jb` 那一份确实被映射成独立镜像。** Chrome 与微信的 `image list` 同时出现 `/System` 与 `/var/jb`（preboot/procursus）两套 `WebKit`/`WebCore`/`JavaScriptCore`，基地址互不相同。这直接否定了「`images=1` 是 dedup、新镜像没有进场」这个读法：按 `tools/idevice-webkit/src/load_chain.h` 的定义，`images` 是这一步前后 `_dyld_image_count()` 的差，`1` 表示「新增了一个独立镜像」，`0` 才是 dedup（dyld 用已驻留镜像答了请求）。见 2.2 节的读数与 2.3 节的语义核对。

**结论 2（设备实测）。helper 只加载 `/System` 那一份。** `ps` 里所有 `com.apple.WebKit.*` 的 `comm` 都是 `/System/Library/Frameworks/WebKit.framework/XPCServices/...`；对 WebContent（pid 2187）做 `image list`，三个镜像全部是 `/System`，没有任何 `/var/jb` 前缀的条目。3.2 节附完整读数。

**结论 3（设备实测）。helper 走 `/var/jb` 的三条候选路径，各自失败在已记录的崩溃报告里。** GPU 的 `Library not loaded: @rpath/WebKit.framework/WebKit` 把三条候选逐条写了：相对路径 `errno=2`，另两条被文件系统沙盒拦在 `mmap()`。第一条与第二、三条的失败原因不同：前者是路径算错，后两者是同一堵沙盒墙的两个入口。三条之外还有第四条独立路线，即 `/usr/lib` 通道，它是当前唯一在场、可立即重建的路线。`/var/jb` 树里的 `.xpc` stub 是另一条独立路线，它在 2026-11-30 曾经跑通过，今天没有从它启动过；它今天是否仍有可执行文件未验证（§八 第 4 条）。3.3 节给出那天的读数与今天回到 `/System` 的已知事实及未测部分。本节标题里的「设备实测」指三条候选路径的失败形态；stub 今天的存在性不在实测范围内。

**结论 4（设备实测）。在宿主进程内部无法靠加载顺序把身份抢过来。** Chrome 与微信的主二进制带 `LC_LOAD_DYLIB /System/Library/Frameworks/WebKit.framework/WebKit`，且它们的 `allowEnvVarsPath` 为假，于是 dyld 在 `main` 之前只按这条写死的路径命中缓存那份 16.1；隔离实验显示先加载 `/System` 那一份之后，`CFBundleGetBundleWithIdentifier("com.apple.WebKit")` 与 ObjC 类归属都锁在 `/System`，后加载的 `/var/jb` 那份拿不走。反向顺序（先 `/var/jb`）则两者都落在 `/var/jb`。所以宿主侧能达成「两代并存 + 链上 18.3」，但拿不到「`/System` 请求被 18.3 应答」。静态绑定只是必要条件：Feedback Assistant 同样写死 `/System` 路径却一份 `/System` 都不剩，差别在 `allowEnvVarsPath`。第五节给出两组对照读数。

**结论 5（设备实测）。当前 `.fakelib` 是出厂形态，13 条通道不在场。** `/var/jb/basebin/.fakelib` 18 个成员、零 `.framework`，与第四节 `/usr/lib` 通道那段列出的十三个通道条目不相交。helper 侧要推进只能重建这条通道；那是 M264 的范围，本文不实现。

---

## 二、宿主侧：两代并存，链上 18.3

### 2.1 tweak 报告的读数（2026-12-03 05:15，`com.google.chrome.ios`）

`/var/jb/var/mobile/Library/Preferences/com.websafe.idevice.plist`，`stage=7`、`chainLoaded=7`、`chainStopped=0`：

| # | 镜像 | images | uuid |
| --- | --- | --- | --- |
| 1 | JavaScriptCore | 1 | `39762ECD-9C3A-33CD-971F-62C61DFEBDD7` |
| 2 | libwebrtc | 1 | `B22027E7-83B0-395C-9CDC-2FD3059FAB14` |
| 3 | libANGLE-shared | 1 | `277DB473-669B-3F0D-857A-DF23FEFA73D3` |
| 4 | WebCore | 3 | `06CB6C38-5FA3-3847-909C-7857DABDF5DA` |
| 5 | WebKitLegacy | 1 | `0F34B28D-8E19-37F4-8303-8735478A0AFC` |
| 6 | WebGPU | 0 | `0326BC20-52D9-32C2-9C5B-22E5F38D7F93` |
| 7 | WebKit | 2 | `3C7CFBA2-BA3D-3EA1-8C0A-C98AACBAA9D0` |

同一份记录里 `systemWebKitUuid=743EAFB4-D052-3C44-9307-9246B559B7C0`、`systemWebCoreUuid=D243ECF0-FBC2-3695-9B5A-6F661CAAE5C0`、`systemJavaScriptCoreUuid=D309AA36-B494-3228-BE7D-44E5674ED663`，与第 7、4、1 步的 uuid 完全不同。**探针读的 uuid 来自已映射的头部，不是盘上的文件**（`tools/idevice-webkit/src/load_chain.c` 的 `image_header_at` 按 dyld 记录的名字找头，再从头部读 `LC_UUID`），所以这组数字是「哪一代真的在场」的答案。

### 2.2 独立的 `image list` 复核（本文实测）

Chrome pid 10842，`lldb -b -o 'process attach --pid 10842' -o 'image list' -o detach -o quit`：

| 索引 | uuid | `__TEXT` 基地址 | 路径 |
| --- | --- | --- | --- |
| 20 | `743EAFB4` | `0x1a0429000` | `/System/Library/Frameworks/WebKit.framework/WebKit` |
| 166 | `D309AA36` | `0x1a110c000` | `/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore` |
| 167 | `D243ECF0` | `0x19dd8e000` | `/System/Library/PrivateFrameworks/WebCore.framework/WebCore` |
| 901 | `39762ECD` | `0x115304000` | `…/procursus/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore` |
| 904 | `06CB6C38` | `0x11d08c000` | `…/procursus/Library/Frameworks/WebCore.framework/WebCore` |
| 908 | `3C7CFBA2` | `0x1229f0000` | `…/procursus/Library/Frameworks/WebKit.framework/WebKit` |

六个基地址互不重叠，两代各自独立映射。索引本身也是证据：`/System` 那一套在 20/166/167，`/var/jb` 那一套在 901/904/908，**前者先于后者进场**，与第五节的身份归属一致。`TweakInject` 计数为 6。

**判据是「六条基地址互不重叠」，不是那六个绝对值。** 共享缓存里的 `/System` 三条基地址每次开机固定，`/var/jb` 那三条带 ASLR slide，**每次重新加载都会变**。2026-12-03 复核时同一个 Chrome 换成 pid 14918，`/System` 三条仍是 `0x1a0429000`/`0x1a110c000`/`0x19dd8e000`，`/var/jb` 三条变成 `0x118c38000`/`0x1209c0000`/`0x126324000`，索引 20/166/167/901/904/908 与六个 uuid 则完全不变。**索引与 uuid 是可复跑的判据，基地址绝对值不是。**

微信 pid 2069 同形：`/System` 在 36（JSC）、42（WebKit）、299（WebCore），`/var/jb` 在 939、942、945；`TweakInject` 计数 8。

Safari pid 2902 是第三种形态：`TweakInject` 计数 0，三个镜像只有 `/System` 那一套。它与本任务无关，下文不再涉及。

### 2.3 为什么 `images=1` 曾被读反

`tools/idevice-webkit/src/load_chain.h` 对 `load_step.images` 的定义原文是：

```
     images    how many images the process gained across this step. 1 means the
               18.3 copy was mapped as an image of its own; 0 means dyld answered
               the request from an image already in the process, which is the
               dedupe case, and the uuid below then names the resident copy and
               not the one asked for.
```

`tools/idevice-webkit/src/load_chain.c` 的实现同样如此：

```c
  step->images = after > before ? after - before : 0;
```

所以第 1 步 JavaScriptCore 的 `images=1` 配 `uuid=39762ECD`（`/var/jb` 那一份）正是「新增了 18.3 镜像」。把它读成 dedup，会与 2.2 的直接读数矛盾。**判据：`images` 是增量，不是「同代数量」；`0` 才是 dedup。**

**这组非空 uuid 的出处必须一起读。** 2.1 那七个 `uuid` 是 M262 修的 `same_image_path` 比较写出来的，那份修复在内层提交 `9b03a8a`，已随 M262 合并进本分支。读本节必须分清修复前后：`9b03a8a` 之前 `tools/idevice-webkit/src/load_chain.c` 的 `image_header_at` 用 `text_equal` 比较路径（旧版 `:69`），而 `dladdr` 返回的是 preboot 解析后的真实路径，与 `/var/jb` 字面量不相等，所以那份代码读同一份 plist 只会得到七个空 `uuid`；`9b03a8a` 之后同一文件在 `:220` 定义 `same_image_path`、`:249` 由 `image_header_at` 调用它，先比文件名再比 `preboot_form_of`，最后退到 `realpath`，于是三个 `uuid` 才非空。**`images` 与 `uuid` 是两个独立读数：`images` 在修复前后都能复现，`uuid` 只有在 `same_image_path` 那一版才复现。** 评审侧独立复现了这条依赖：05:30 装的 170464 字节旧 dylib 写出七个空 `uuid`，05:53 换 170544 字节（`sha256 2fca4e5f…`）后同一份 plist 出现那三个 `uuid`。2.2 的 `image list` 不依赖这条修复，它直接读进程的镜像表。

---

## 三、helper 侧：只加载 `/System` 那一份

### 3.1 进程表

```
$ ps -Ao pid,lstart,comm | grep com.apple.WebKit
 2187 Wed Dec  2 23:14:51 2026  /System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent
 2189 Wed Dec  2 23:14:51 2026  /System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.Networking.xpc/com.apple.WebKit.Networking
 2190 Wed Dec  2 23:14:51 2026  /System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU
 3174 Thu Dec  3 00:25:01 2026  /System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent
 3175 Thu Dec  3 00:25:01 2026  /System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent
 3178 Thu Dec  3 00:28:16 2026  /System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.Networking.xpc/com.apple.WebKit.Networking
```

六条 `comm` 全部是 `/System`。UI 进程自己的 `image list` 里还有 `/var/jb` 那一套，两者并存，说明「UI 持有 18.3」不传递到 helper。

### 3.2 helper 的镜像读数（WebContent pid 2187）

`lldb -b -o 'process attach --pid 2187' -o 'image list' -o detach -o quit`，共 575 个镜像。三个 WebKit 相关镜像：

```
[ 86] 743EAFB4-D052-3C44-9307-9246B559B7C0 0x00000001a0429000 /System/Library/Frameworks/WebKit.framework/WebKit
[113] D309AA36-B494-3228-BE7D-44E5674ED663 0x00000001a110c000 /System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore
[115] D243ECF0-FBC2-3695-9B5A-6F661CAAE5C0 0x000000019dd8e000 /System/Library/PrivateFrameworks/WebCore.framework/WebCore
```

三条的 uuid 与 2.1 的 `system*Uuid` 逐位相同，没有任何 `/var/jb` 前缀的 WebKit/WebCore/JSC。同一进程里 `[0]` 是可执行文件的 `Cryptexes` 路径，`[1]` 是 `…/procursus/basebin/gen/dyld`，`[2]` 是 `…/procursus/basebin/systemhook.dylib`——**注入层在，但它注入的镜像没有让 helper 用上 18.3**。

`comm` 是 `/System/...`、实际可执行路径是 `/private/preboot/Cryptexes/OS/System/...`，这是 16.1 上同一份系统文件的两种写法（Cryptexes 是系统内容的挂载点），不构成矛盾。

### 3.3 为什么 helper 不跟着 UI 走

`../../docs/ios16-all-18.3-xpc-endpoint-audit.md` 第四节的解析规则给出了今天这条路径的起点：launchd 选中哪个 stub 由 `/System/Library/xpc/launchd.plist` 的 `SystemLibraryTreeState` 决定，那张表 1902 条，键全部落在 `/System/Library/{,Private}Frameworks`（1692 + 209）加 1 条 `MTLReplayer`，`/var/jb`、`preboot`、`dopamine` 命中 0。本文按第七节那条 `plistlib` 复读该表，仍是 1902 条，其中只有一条键匹配 `WebKit.framework/WebKit`。helper 的可执行路径因此与 UI 进程加载了哪一代无关。

**这条推导只解释「镜像从覆盖目录拿」这一种形态，不解释「helper 自身就在 `/var/jb` 树里」这一种。** 2026-11-30 18:36:57 起的一组读数与今天的形态相反（`../../build-state.md`「三方 helper 全部换成 18.3」§一）：

- `ps -Ao pid,ppid,comm` 里所有 `com.apple.WebKit.*` 的 `ppid` 都是 1，可执行文件路径已经是 `<PREBOOT>/…/procursus/Library/Frameworks/WebKit.framework/XPCServices/…`，不是 `/System`；`launchd.log` 同一时段逐字有 `xpcproxy spawned with pid 71823`、`Successfully spawned Networking[71823] because ipc (mach)`。
- 同一节 §七·一的读数是 WebContent ×3、GPU ×1、Networking ×1 全部落在 `/var/jb/Library/Frameworks/WebKit.framework/XPCServices/…`，18.3；`../../build-state.md:2017` 写「三方 helper 全部不再是 `/System` 的 16.1」。
- 该节据此把「launchd 命名通道走不通」这个判断推翻，原标题就是「launchd 命名通道本来就是通的」。

所以 `SystemLibraryTreeState` 的键不是无法匹配 `/var/jb` 路径，而是**键必须等于进程实际加载镜像的绝对路径**，这是 `AGENTS.md` 判据索引里「helper 报 `error = 3`」那一行的写法。11-30 那天 helper 自身就在 procursus 树里，`launchd.plist` 的服务表直接指向 procursus 路径，键能对上；今天 helper 的可执行文件是 `/System/.../XPCServices/…`，于是键落回那唯一一条系统路径。

**今天 helper 为什么落在 `/System`：已测的事实与未测的假设要分开写。** 已测事实有两条。其一，`/var/jb` 下那五个 `.xpc` 目录来自 deb 载荷，路径是 `/var/jb/Library/Frameworks/WebKit.framework/XPCServices/`，该目录下只有这五个 `.xpc`、没有 `WebKit.framework`（载荷侧见 `docs/ios16-xpc-listener-artifact-verification.md:3` 的 16 个 Mach-O 映像含五个 `.xpc` helper 与 `:20` 的 payload 88 个文件；目录侧见 `docs/ios16-patched-dyld-install-and-verify.md` 4.3 第一项，`:404-410` 的 `ls -1` 列出这五项目录，结论同样在这一段）——剪掉的是覆盖目录里那一份而非 `/var/jb` 下这一份。其二，2026-12-02 12:59 那次 userspace reboot 把 `/var/jb/basebin` 整包还原成出厂形态，`gen/dyld` 回到 974016 字节、判定 (b) 回到 `1 0 0 1`、sha256 回到 `486620f0…`；这一点与 `docs/ios16-patched-dyld-install-and-verify.md` 第五节开头记的「重新越狱恢复后 basebin 回到出厂形态」是同一条读数，机制是 Dopamine 每次越狱都删掉整棵 `/var/jb/basebin` 再从自己的 `basebin.tar` 解包（`tools/basebin-persist/README.md` 首段）。本文 3.1 的 `ps` 读数取自 2026-12-02 23:14 之后，六个 helper 全是 `/System` 路径。这三条落在同一时段，**因果关系没有测**。

**那次还原不能解释 stub 为什么不在。** 重新越狱重写的路径全部在 `/var/jb/basebin/` 之下（`basebin`、`gen`、`gen/dyld`、`systemhook.dylib`、`.version` 等），没有一条在 `Library/` 下；而那五个 `.xpc` 在 `/var/jb/Library/Frameworks/` 下。重写的范围由 Dopamine 自己的那两行源码固定：`DOBootstrapper.m:341` 删掉整棵 `basebin`，`:381` 再从 App bundle 里的 `basebin.tar` 解包（机制见 `docs/ios16-patched-dyld-install-and-verify.md` 第一节与 `tools/basebin-persist/README.md` 首段），所以 `Library/Frameworks` 不在它的作用范围内。两处目录树不同，重写 `basebin` 不覆盖 `Library/Frameworks`。反向证据同向：§2.2 的读数里 `/var/jb`（preboot procursus）下的 `WebKit.framework/WebKit` 今天仍被映射进 Chrome（索引 908，`0x1229f0000`），说明该 framework 目录今天存在，它下面的 `XPCServices/` 子目录很可能也在。

**所以这一段只保留一个待验证的假设，而不是结论。** 假设是「stub 今天不在了，于是 launchd 回落到系统 stub」。它与上面两条反向证据相冲突，本轮不碰设备（塔台指令），无法判定。本文 3.1 能直接观测到的只有 helper 的可执行路径是 `/System`，即**今天没有从 stub 启动**；这不能反推 stub 不存在。

**由此得到 helper 侧两条已识别路线。** 一条是 11-30 跑通过的 `/var/jb` stub 本身，它要求 `/var/jb` 树下有可执行 stub 且 `SystemLibraryTreeState` 能按该路径命中；这条今天还没核实起点是否存在。另一条是第四节的 `/usr/lib` 通道，它不依赖 stub 路径，只要求在 `.fakelib` 里放十三个条目，是当前唯一在场、可立即重建的一条。

---

## 四、helper 走 `/var/jb` 的三条候选路径，逐条失败原因

`/var/mobile/Library/Logs/CrashReporter/com.apple.WebKit.GPU-2026-12-03-041614.ips`，`termination.namespace=DYLD`、`code=1`、`indicator=Library missing`，`reasons` 原文（省略号内为 `1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB`，下同记为 `<PREBOOT>`）：

```
Library not loaded: @rpath/WebKit.framework/WebKit
Referenced from: <607F63E1-81FD-3B80-94A0-8A08BAAC1E81> /Volumes/VOLUME/*/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU
Reason: tried: '<PREBOOT>/dopamine-ML13U0/procursus/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/../WebKit.framework/WebKit' (errno=2),
  '/var/jb/Library/WebKitOverride/WebKit.framework/WebKit' (file system sandbox blocked mmap() of '<PREBOOT>/dopamine-ML13U0/procursus/Library/Frameworks/WebKit.framework/WebKit'),
  '/var/jb/Library/Frameworks/WebKit.framework/WebKit' (file system sandbox blocked mmap() of '<PREBOOT>/dopamine-ML13U0/procursus/Library/Frameworks/WebKit.framework/WebKit')
```

**先限定这条读数的适用范围。** 该报告 `parentProc=zsh`、`parentPid=7390`、`coalitionName=com.openssh.sshd.…`，是一次从 ssh 会话手工 exec 的 GPU 薄壳，不是浏览器派生的 helper。所以它证明的是「`/var/jb` 的 GPU 薄壳在它自己的沙盒下解析不到 18.3 WebKit」，不证明浏览器派生的 helper 走同样的三条路径。第八节把这一条列为未验证项。

三条候选的失败原因互不相同：

| # | 候选路径 | 失败形态 | 原因 |
| --- | --- | --- | --- |
| 1 | `<PREBOOT>/…/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/../WebKit.framework/WebKit` | `errno=2`（`ENOENT`） | 这条路径本身是错的。从 `com.apple.WebKit.GPU.xpc/` 向上一级到 `XPCServices/`，再进 `WebKit.framework/` 得到的是 `XPCServices/WebKit.framework/`，该目录不存在。`@rpath` 里排第一的目录若按 `.xpc` 所在目录展开就会得到这个形状。 |
| 2 | `/var/jb/Library/WebKitOverride/WebKit.framework/WebKit` | 沙盒拦 `mmap()` | 路径解析成功（该目录是五条指向 `../Frameworks/` 的符号链接），但目标解析到 `<PREBOOT>/…/procursus/Library/Frameworks/WebKit.framework/WebKit`，而 GPU 的 profile 只放行 `/System/Library` 与 `/usr/lib` 两处 `file-map-executable`。 |
| 3 | `/var/jb/Library/Frameworks/WebKit.framework/WebKit` | 沙盒拦 `mmap()` | 同上，被拦的是同一个真实文件。第 2、3 条是同一堵墙的两个入口，不是两个独立缺陷。 |

`/var/jb/Library/WebKitOverride` 的现有内容（2026-11-30 18:33）：

```
JavaScriptCore.framework -> ../Frameworks/JavaScriptCore.framework
WebCore.framework        -> ../Frameworks/WebCore.framework
WebGPU.framework         -> ../Frameworks/WebGPU.framework
WebKit.framework         -> ../Frameworks/WebKit.framework
WebKitLegacy.framework   -> ../Frameworks/WebKitLegacy.framework
usr/
```

这解释了为什么报告里第 2 条被拦的是 procursus 下的真实路径而不是 `WebKitOverride` 路径：沙盒报的是解析后的目标。

**当前唯一在场、可立即重建的路线是 `/usr/lib` 通道。** `/usr/lib` 在本机是 `…/procursus/basebin/.fakelib` 的 bindfs 只读挂载（`mount` 原文：`…/basebin/.fakelib on /usr/lib (bindfs, local, nosuid, read-only, nobrowse)`），落在 GPU profile 放行的 `/usr/lib` 里，所以同一份 18.3 二进制放在那里就不再被拦。这条通道的内容是十三个条目：五个 framework 二进制、`libWebKitSwift.dylib`、`libwebrtc.dylib`、`libANGLE-shared.dylib`，加五个 `Info.plist`。列出这批条目的步骤在 2026-11-30 那次会话里直接执行，脚本没有随仓库提交。

`Info.plist` 必须在通道里，因为 GPU 的崩溃栈里 `CFBundleGetBundleWithIdentifier(CFSTR("com.apple.WebKit"))` 对只含二进制的目录返回 `NULL`，随后 `CFBundleGetFunctionPointerForName(NULL, …)` 在 `_CFGetNonObjCTypeID` 里读 `0x8`（`../../build-state.md`「三方 helper 全部换成 18.3」§二）。这一条是 2026-11-30 的实测，不是推断。

### 4.1 当前 `.fakelib` 是出厂形态

```
$ ls -A /var/jb/basebin/.fakelib | wc -l
18
$ ls -A /var/jb/basebin/.fakelib
bbmasks dyld libBacktraceRecording.dylib libCoreKE.dylib libFaultOrdering.dylib
libMTLCapture.dylib libMTLToolsDiagnostics.dylib libMainThreadChecker.dylib libRPAC.dylib
libSystem.B_asan.dylib libSystem_asan.dylib log swift system systemhook.dylib
updaters usd xpc
$ ls -d /var/jb/basebin/.fakelib/*.framework | wc -l
0
```

零个 `.framework`，十三个通道条目一个都不在。这与「`/var/jb/basebin` 不跨重新越狱存活」一致，也是 helper 今天没有第二条路可走的原因。重建这条通道属于 M264 的范围，本文不重复实现。

---

## 五、宿主进程内部抢身份：两组对照读数

这一节回答一个具体问题：既然 `/var/jb` 那份已经在场，能不能让它成为 `com.apple.WebKit` 被解析到的那一份？做法是隔离实验，一个进程里只做两次 `dlopen`，分别以两种顺序，每次读 `CFBundleGetBundleWithIdentifier` 与 ObjC 类归属。

探针是一个 `python3` 脚本，用 `ctypes` 调 `CoreFoundation` 与 `libobjc`，先 `jbctl proc_set_debugged` 授权自己（返回 0，uid 501 无需 root），输出原文如下。

**先 `/var/jb`：**

```
pid=10353 order=jb-first
baseline                 images=95
identity=NULL
after dlopen /var/jb -> identity=jb
after first              images=465 WebKit@jb JavaScriptCore@jb WebCore@jb JavaScriptCore@sys WebCore@sys
after dlopen /System -> identity=jb
after second             images=465 WebKit@jb JavaScriptCore@jb WebCore@jb JavaScriptCore@sys WebCore@sys
```

`WebKit` 只映射了 `/var/jb` 一份，`JavaScriptCore` 与 `WebCore` 各两份：因为 18.3 的 WebKit 按 `@rpath` 绑 `@rpath/WebCore.framework/WebCore`，而它的 `LC_RPATH` 是 `/var/jb/Library/Frameworks` 与 `/var/jb/usr/lib`，解析到 18.3 的兄弟；系统那两个是 `CoreFoundation` 等系统库早先拉进来的。身份落在 `/var/jb`，之后再请 `/System` 也不改变。

**先 `/System`：**

```
pid=10364 order=system-first
baseline                 images=95
identity=NULL
after dlopen /System -> identity=sys
after first              images=457 WebKit@sys JavaScriptCore@sys WebCore@sys
after dlopen /var/jb -> identity=sys
after second             images=466 WebKit@sys JavaScriptCore@sys WebCore@sys WebKit@jb JavaScriptCore@jb WebCore@jb
```

同样两次加载，身份锁在 `/System`。**顺序决定归属，且不可逆。**

ObjC 类归属在同一顺序下给出同样的答案（`objc_getClass` + `class_getImageName`）：

```
pid=10712 first=/System
  after  WKWebView              sys:WebKit
  after  WKWebViewConfiguration sys:WebKit
  after  WKProcessPool          sys:WebKit
pid=10717 first=/var/jb
  after  WKWebView              jb:WebKit
  after  WKWebViewConfiguration jb:WebKit
  after  WKProcessPool          jb:WebKit
```

两次运行前 `WKWebView` 都是 `NULL`，说明类表由第一个加载的 WebKit 建立。

**为什么这不足以改变宿主。** Chrome 的主二进制带静态绑定，`LC_LOAD_DYLIB` 里有：

```
$ rabin2 -l /var/containers/Bundle/Application/…/stable.app/Chrome | grep -E "WebKit|WebCore|JavaScriptCore"
/System/Library/Frameworks/WebKit.framework/WebKit
```

dyld 在 `main` 之前解析这条边，注入的 constructor 只能在那之后运行，所以 `/System` 那份在 `main` 之前就命中缓存镜像（2.2 的索引 20 早于 901 正是这个形态）。

**静态绑定是必要条件，不是充分条件。** 对 Chrome 与微信，`allowEnvVarsPath` 为假，`Loader::getLoader` 的候选列表只剩主二进制写死的 `/System` 路径，`forEachPathVariant` 连 `DYLD_FRAMEWORK_PATH` 的候选都不产生，于是缓存那份先进场。这条门在本机的机制见 `docs/dopamine-basebin-webkit-override.md` 的「缺的另一半：搜索路径」一节：`AMFI_DYLD_OUTPUT_ALLOW_PATH_VARS` 由 `Security` 的构造函数读进 `allowEnvVarsPath`，`PathOverrides` 只在该值为真时遍历 `envp`，同一条变量与 `DYLD_INSERT_LIBRARIES` 同处一个 `if ( security.allowEnvVarsPath )` 之下（dyld-1042.1 `dyld/DyldProcessConfig.cpp:1406`、`:1671`）。两个进程的判据是 `systemhook.dylib` 在 `image list` 里的序号：Chrome 与微信为 890 与 920，Safari 与 Feedback Assistant 为 2，序号 2 说明启动期 dyld 采纳了环境变量，890 说明没有采纳。这四个序号取自在 2026-11-26 那次会话里对设备执行的 `image list`，该读数没有随仓库提交。

**Feedback Assistant 是同形反例。** 它同样在主二进制里写死 `/System/.../WebKit.framework/WebKit`，同样有那 5 条 DYLD 变量，`image list` 里却一份 `/System` 都不剩，全部来自 `<JB>/Library/Frameworks`。同一次会话据此得出「写死绝对路径不是原因」的结论，并把成因归到 `allowEnvVarsPath` 的输入差异上，进一步推论是 `LC_ENCRYPTION_INFO_64 cryptid` 标志：Chrome 与微信 `cryptid=1`，Safari 与 Feedback Assistant `cryptid=0`。这组 `cryptid` 读数与那条推论取自同一次会话，没有随仓库提交，本条只把它当推论引用，不当结论。同一次会话还用源码与设备读数双重推翻过「绝对路径不会被覆盖」这个说法：`dyld/Loader.cpp:713` 的 `forEachPath` 会把写死的 `/System` 路径按 `.framework/` 拆成 framework 名，再用 `DYLD_FRAMEWORK_PATH` 的每个目录重拼。

**`rewrite-payload.py` 文件头的原话带同一个限定。** 它写的是「so **in an application that arrives first** and the dedup answers with the 16.1 image」，并且紧接着声明「This script establishes the first property only」，即「install name 保留 `/System` 名」这一条性质。它没有主张静态绑定单独足以决定结果。**注入层能让 18.3 进场，不能让 18.3 接替身份**这句结论对 Chrome 与微信成立，依据是 §2.2 的索引顺序加 §4.2 的 `allowEnvVarsPath`，不是静态绑定本身。

**由此得到的判据。** 想验证「身份是否已被 `/var/jb` 接管」不能只看两份都在场，要看 `CFBundleGetBundleWithIdentifier("com.apple.WebKit")` 的 `bundlePath`。在一个干净进程里先 `dlopen` `/var/jb` 的 WebKit，读数是：

```
bundle=/private/preboot/<PREBOOT>/dopamine-ML13U0/procursus/Library/Frameworks/WebKit.framework
```

即 18.3 的 `Info.plist`（`CFBundleIdentifier=com.apple.WebKit`）确实能被 CF 登记；宿主里拿不到，是顺序问题，不是身份缺失。

---

## 六、宿主已达成与未达成的分界

| 判据 | 结论 | 证据 |
| --- | --- | --- |
| `/var/jb` 的 WebKit/WebCore/JSC 被映射进宿主 | 达成 | 2.2 六条基地址；2.1 三个 uuid |
| 链上七个镜像都读 `/var/jb` 那一代 | 达成 | 2.1，`chainLoaded=7`、`chainStopped=0` |
| `com.apple.WebKit` 身份归 `/var/jb` | 未达成；对 Chrome 与微信，`allowEnvVarsPath` 为假使 `/System` 先命中缓存 | §2.2 索引顺序 + `docs/dopamine-basebin-webkit-override.md` 第五节的 `allowEnvVarsPath` 机制（Feedback Assistant 为同形反例） |
| helper 从 `/var/jb` 的 XPC stub 启动 | 今天未达成；2026-11-30 曾达成 | 3.1 `ps`（今天全 `/System`）；`../../build-state.md`「三方 helper 全部换成 18.3」§一、§七·一（11-30 全 `/var/jb`） |
| helper 从 `/usr/lib` 通道启动 | 当前不可用 | 4.1 `.fakelib` 零 `.framework` |

宿主侧的前三条已经不需要再实现，本文也不重复实现。helper 侧有两条已识别路线：`/usr/lib` 通道是当前唯一在场、可立即重建的一条，属 M264；`/var/jb` 的 `.xpc` stub 是 11-30 跑通过、今天没有从它启动过的一条。两条都没有在今天的形态下验证过；stub 那条连「今天是否仍有可执行文件」都未验证（§八 第 4 条）。

---

## 七、复跑命令

全部只读，无需 root：

```sh
# 两代并存的基地址
PID=$(ps -Ao pid,comm | grep 'stable.app/Chrome$' | awk '{print $1}' | head -1)
/var/jb/usr/bin/lldb -b -o "process attach --pid $PID" -o "image list" -o detach -o quit \
  | grep -E "/(WebKit|WebCore|JavaScriptCore) *$"

# helper 的镜像
HPID=$(ps -Ao pid,comm | grep 'com.apple.WebKit.WebContent$' | awk '{print $1}' | head -1)
/var/jb/usr/bin/lldb -b -o "process attach --pid $HPID" -o "image list" -o detach -o quit \
  | grep -E "/(WebKit|WebCore|JavaScriptCore) *$"

# tweak 报告
python3 -c "
import plistlib
d=plistlib.load(open('/var/jb/var/mobile/Library/Preferences/com.websafe.idevice.plist','rb'))
print(d['bundleId'], d['stage'], d.get('chainLoaded'))
for s in d.get('chain', []): print(s['index'], s['path'].rsplit('/',1)[-1], s['images'], s['uuid'])
"

# launchd 服务表只有系统键
python3 -c "
import plistlib
t=plistlib.load(open('/System/Library/xpc/launchd.plist','rb'))['SystemLibraryTreeState']
print(len(t), [k for k in t if 'WebKit.framework/WebKit' in k])
"

# .fakelib 形态
ls -A /var/jb/basebin/.fakelib | wc -l
```

`cfbundle` 与 `classImage` 两个探针是本文的隔离实验，脚本在 `/tmp` 下运行后已删；它们的判据在第五节正文里，用 `ctypes` 复写约三十行。

---

## 八、未验证项

1. **浏览器派生的 helper 是否走第四节那三条路径。** 那条崩溃报告的 `parentProc=zsh`，是手工 exec。要证明，需要在 Chrome 打开页面的瞬间对派生的 helper 取 `comm` 与 `image list`；本文没有做到，因为当时用的 `uiopen "googlechrome://open?url=…"` 并非 Chrome 的 scheme 格式（正确写法是 `googlechrome://<host>/<path>`，去掉 `http://`），页面根本没有发起请求。这一条不影响第 3.1、3.2 的读数（helper 只加载 `/System` 是直接观测），只影响「失败点是哪三条路径」的归因。
2. **`.fakelib` 重建后 GPU 是否只需十三条目。** 2026-11-30 的实测是八条二进制加五个 `Info.plist` 后 GPU 存活，第四节 `/usr/lib` 通道那段列出的条目现在是十三条。这个拆法有据：`09749a2`（11-27）的八条里已含 `libWebKitSwift.dylib`，`05e94c8`（11-30）再加五个 `Info.plist` 得到十三，即 13 = 8 + 5。没有独立验证十三条目足以让今天这个形态的 GPU 存活。
3. **非 GPU helper 的沙盒是否同样只放行 `/System` 与 `/usr/lib`。** WebContent 与 Networking 的 profile 没有在本轮复读；`../../build-state.md` 只记了 GPU 的。
4. **`/var/jb` 树下今天是否仍有可执行的 `.xpc` stub。** 本文没有这条读数，而且现有证据与「stub 已不在」相反：12-02 12:59 的还原只重写 `/var/jb/basebin/` 下的路径（`DOBootstrapper.m:341` 删整棵 `basebin`、`:381` 从 App bundle 的 `basebin.tar` 解包，见 `docs/ios16-patched-dyld-install-and-verify.md` 第一节），那五个 `.xpc` 在 `/var/jb/Library/Frameworks/` 下，两处目录树不同；§2.2 读数里 `/var/jb/.../WebKit.framework/WebKit` 今天仍被映射进 Chrome（索引 908）。3.3 节据此只保留「stub 不在」这个假设，未当结论。核实命令：`ls -l /var/jb/Library/Frameworks/WebKit.framework/XPCServices/*/*`，看五个 `.xpc` 里的可执行文件是否存在、是否可执行、签名是否还在；再对该路径跑一次 `SystemLibraryTreeState` 的键匹配。
