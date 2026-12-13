# 在 Dopamine 3.0.13 上让 WebKit.framework 覆盖共享缓存

这份文档说明四件事：官方 Dopamine 3.0.13 为什么不能让 `/var/jb/Library/Frameworks/WebKit.framework/WebKit` 取代共享缓存里的系统 WebKit；把 `BaseBin/dyldhook` 打上两个 hook 之后改变了哪一步判定；用 `BaseBin/systemhook` 把 framework 与 library 搜索路径交给被拉起的进程（第十一节）；以及这条补丁的产物、安装命令、回滚与风险。补丁本体、构建步骤与验证脚本在 `WebKitPlayground/dopamine-basebin/`。安装路线已关闭，理由见紧接着的这一段。

本文的结论分三类，逐条标注：**源码可证**（给出仓库、文件与行号）、**本机实测**（给出命令与输出）、**未验证**（写明还缺哪次实验）。

> **安装前必读：这条路线在 2026-11-26 已经两次让设备宕机，起因就是本文要替换的那个 `launchdhook.dylib`。**
>
> 2026-11-26 **00:50** 执行过一次 `jbctl update basebin`，之后 **00:51 到 01:00** 连续五次内核 panic；**05:58** 又执行了同一条命令，设备在约 60 秒内停止响应，至 06:16 仍未恢复。两次都只能靠**人工重新越狱**恢复，而重新越狱会把 basebin 还原成出厂形态，也就是装上去的东西随恢复一起消失。
>
> 五份 panic 报告是 `panic-full-2026-11-26-{005111,005621,005658,005858,010037}.ips`，全部落在 `00:51:11`–`01:00:37`，也就是 00:50 那次运行的窗口内，逐条原文在 `docs/ios16-patched-dyld-install-and-verify.md:612-616`：`00:51:11` 那份是 `initproc exited -- exit reason namespace 2 subcode 0x5`，其后四份是 `pmap_mark_page_as_ppl_page_internal: page still has mappings, pa=… @pmap_data.c:1101`，四个 `pa` 各不相同。起因是 `launchdhook.dylib` 在被 `launchd` 映射期间被替换：`pmap` 在 PPL 页上遇到残留映射，内核直接 panic。05:58 那次没有 panic 计数，只有 `incident-20261126-basebin.md:5` 的「约 60 秒内停止响应，至 06:16 仍未恢复」。
>
> 记录在 `build-state.md:1069`、`build-state.md:1099`、`incident-20261126-basebin.md:5`、`.tower/comms/inbox/20261126-survey-z6b-tower-survey-summary.md:138`（「Installing a patched one triggered five kernel panics … and required a manual re-jailbreak … **Nothing in this report proposes re-opening it.**」）与 `AGENTS.md` 的「一之二」节。
>
> **这条路线已被记录为关闭，重新开启需要用户明确授权。** 本文记录的是产物是什么、装上去会发生什么、这条路为什么现在是关的。文中的安装命令是记录，不是推荐执行的动作；任何一节里的命令块都不构成执行建议，也不能由读者自行判断「这次的产物是对的所以这次不同」——`05:58` 那一次的产物就是对的，设备仍然宕机。产物正确与安装安全是两个独立命题，前者成立不推出后者。

## 一、结论

**两个 hook 能解除 dyld 对共享缓存路径的短路，但单独装上它们不会让 Safari 用上自建 WebKit。** 缺的另一半是搜索路径：官方 Dopamine 3.0.13 的 `systemhook` 只设置 `DYLD_INSERT_LIBRARIES`，不设置任何 framework 或 library 搜索路径。没有这些变量，dyld 即使愿意去磁盘找，也没有目录可找。第五、六、九节讲 dyldhook 那一半，第十一节交付 systemhook 那一半：四个变量，两个专用目录。

即使这一半补上，Safari 换成自建 WebKit 也只覆盖 UI 进程。网页由系统的 `com.apple.WebKit.WebContent` 进程解析。那个进程带自己的 `LC_DYLD_ENVIRONMENT`，第十一节按设备实测说明它与 app 进程的覆盖手段不同。

**而且「补上这一半」本身在平台签名进程上还没有被验证过。** 有一组设备实测（塔台 2026-11-26 02:27–02:34 CST）显示：把 `DYLD_FRAMEWORK_PATH` 直接交给平台签名的 `MobileSafari`，dyld 打印里出现过 `/var/jb` 的 `WebKit`（UUID `7E97B496-DB02-3E46-9799-C4BDEC869E8E`），但活进程的镜像表里该 UUID 命中 0 次，`WebKit` 与 `WebCore` 仍来自共享缓存的 16.1 副本（`WebKit` 的 UUID `743EAFB4-D052-3C44-9307-9246B559B7C0`）。这组读数取自 `gen/dyld` 判定 (b) 为 `1 0 0 1`、两个 override hook 都不在的窗口（`01:03:43` 之后），而十一·三已经写明该状态下 `Loader.cpp:565` 会把磁盘候选直接短路，所以它不能把「平台签名进程不接受这个变量」与「hook 不在」分开。越狱签名二进制上那组读数（`/var/jb/usr/bin/ls` 的候选行、`CoreFoundation` 的缓存命中）证明 dyld 的判定被改对了，它同样不能替代平台签名进程上的读数。

**「app 进程最终会加载哪一份 WebKit」这一层至今没有定论。** `gen/dyld` 判定 (b) 为 `1 1 1 1` 的窗口内（`23:53:11`–`01:03:43`）有一条平台签名进程上的记录：`2026-11-25T16:28:27Z`（`00:28:27` CST）那份通报里，`MobileSafari` 的 `WebKit` 是镜像 #47、路径在 `/var/jb`。`1 0 0 1` 窗口内 `02:27` 那次没有采纳磁盘副本。两次不在同一个 hook 状态下，也没有任何一次被同状态下的重复测量复现，所以这一层既不能写成「已验证」，也不能写成「从未出现」（十一·六、十一·七）。

## 二、官方 3.0.13 为什么不能覆盖共享缓存

### dyld 只对少数路径去磁盘比对

dyld 4 在 customer（生产）缓存上有一处短路。以下行号来自 `apple-oss-distributions/dyld` tag `dyld-1042.1`；本机实际 dyld 是 `dyld-1041.5`（实测见第三节），函数与语义一致，行号可能偏移。

`dyld/Loader.cpp:558` 先算出「原始路径在缓存里，且允许被覆盖」：

```cpp
const bool originalPathIsOverridableInDyldCache = originalPathIsInDyldCache && state.config.dyldCache.isOverridablePath(loadPath);
```

紧接着 `dyld/Loader.cpp:565` 在遍历候选路径时短路掉全部磁盘候选：

```cpp
if ( customerCache && originalPathIsInDyldCache && !originalPathIsOverridableInDyldCache && (possiblePath != loadPath) )
    return;
```

`dyld/Loader.cpp:623` 还有第二处同样依赖这个判定：路径在缓存里时，只有 `isOverridablePath` 为真才会 `stat()` 磁盘副本。

`isOverridablePath` 与 `isAlwaysOverridablePath` 的定义在 `dyld/DyldProcessConfig.cpp:1342-1353`：

```cpp
bool ProcessConfig::DyldCache::isAlwaysOverridablePath(const char* dylibPath)
{
    return strcmp(dylibPath, "/usr/lib/system/libdispatch.dylib") == 0;
}

bool ProcessConfig::DyldCache::isOverridablePath(const char* dylibPath) const
{
    if ( this->development )
        return true;
    return DyldCache::isAlwaysOverridablePath(dylibPath);
}
```

也就是说，生产缓存上唯一允许磁盘副本覆盖自己的路径是 `/usr/lib/system/libdispatch.dylib`。`/System/Library/Frameworks/WebKit.framework/WebKit` 不在其中。

主分支（tag `dyld-1378`）对应位置是 `DyldProcessConfig.cpp:1793-1829`、`Loader.cpp:843/850/980`、`PrebuiltLoader.cpp:774/1313`，结论相同。

### 从缓存里直接取出的 PrebuiltLoader 走另一条判定

缓存里的镜像有预编译的 loader 记录，加载依赖时不经过 `Loader::getLoader()`，而是走加载校验：`PrebuiltLoader::isValid`（`dyld/PrebuiltLoader.cpp:533`）在 `:581` 调 `PrebuiltLoader::invalidateInIsolation`（`:630`）。root 检查就在后者里，`:644-655`：

```cpp
bool checkForRoots = false;
if ( this->isOverridable ) {
    checkForRoots = true;
    if ( !state.config.dyldCache.development && !ProcessConfig::DyldCache::isAlwaysOverridablePath(this->path()) )
        checkForRoots = false;
}
```

`this->isOverridable` 在序列化时写入，`dyld/PrebuiltLoader.cpp:1091`：

```cpp
p->isOverridable = jitLoader.dylibInDyldCache && state.config.dyldCache.isOverridablePath(path);
```

所以只改 `isOverridablePath` 不够：缓存里已经序列化好的那份 `isOverridable` 仍是旧值，`isAlwaysOverridablePath` 是这条路径上唯一还会被重新调用的判定。

### 本机的实测

`/var/jb/basebin/dyldhook_merge.arm64e.iOS16-17.dylib`（设备上 74352 字节，`sha256 1e90c5a3…`）的全局符号里，名字带 `MACHOMERGER_HOOK` 的共 3 个：

```
_MACHOMERGER_HOOKTRAMPOLINE__ZN5dyld44APIs11dlopen_fromEPKciPv
_MACHOMERGER_HOOK__ZN5dyld44APIs11dlopen_fromEPKciPv
_MACHOMERGER_HOOK___fcntl
```

实际 hook 只有两个：`dlopen_from` 与 `__fcntl`。没有 `isOverridablePath`，也没有 `isAlwaysOverridablePath`。所以官方 3.0.13 装在本机上，dyld 不会去磁盘比对 WebKit.framework。

`/var/jb/basebin/gen/dyld`（974016 字节，`sha256 486620f0…`，2026-11-26 01:08 设备实测）是这份 dylib 用 `MachOMerger` 合进原始 dyld 的结果，符号集合相同。`gen/dyld.orig`（926240 字节，`sha256 7eb2e72f…`）里 `MACHOMERGER` 符号为 0，说明它是未改动的系统 dyld。**这两个读数要带时刻引用**：2026-11-25 23:53 到 2026-11-26 01:00 之间同一路径是 974608 / `6920d1dd…`，因为那段时间 basebin 装过补丁；01:03 重新越狱后回到现在这个值。

### 目标函数确实存在，且被直接调用

`gen/dyld.orig` 的 `strings` 里有 `PROGRAM:dyld  PROJECT:dyld-1041.5`。它包含两个目标函数，都是本地符号：

```
0000000000019e68 t __ZN5dyld413ProcessConfig9DyldCache23isAlwaysOverridablePathEPKc
0000000000019e90 t __ZNK5dyld413ProcessConfig9DyldCache17isOverridablePathEPKc
```

反汇编显示它们被四处直接调用，全部走 `bl`，没有经 PLT：

| 调用点 | 所属函数 |
| --- | --- |
| `0xcfec` | `dyld4::Loader::getLoader(...)_block_invoke` |
| `0xd854` | `dyld4::Loader::getLoader(...)` |
| `0x2ef18` | `dyld4::PrebuiltLoader::serialize(...)` |
| `0x2e694` | `dyld4::PrebuiltLoader::invalidateInIsolation(...)` |

这四个调用点与第二节引用的源码位置对应。改写函数入口即可同时影响缓存加载与序列化两条路径。

## 三、两个 hook 各解决哪一步

补丁在 `BaseBin/dyldhook/src/framework_override.c` 里让两个判定无条件返回 `true`，并在 `BaseBin/dyldhook/src/main.S` 里给出 MachOMerger 需要的 `_MACHOMERGER_ORIG_*` 与 `_MACHOMERGER_HOOKTRAMPOLINE_*` 符号对。

**`isOverridablePath` 解决 `Loader::getLoader()` 的候选筛选。** 它把 `dyld/Loader.cpp:558` 的 `originalPathIsOverridableInDyldCache` 变成真，于是 `:565` 不再短路磁盘候选，`:623` 会去 `stat()` 磁盘副本；磁盘上存在且 inode 不同时，候选被标记为覆盖缓存，加载磁盘上的那一份。

**`isAlwaysOverridablePath` 解决缓存内 PrebuiltLoader 的 root 检查。** PrebuiltLoader 不走 `getLoader()`，只改前一个不够。它把 `dyld/PrebuiltLoader.cpp:652` 的 `checkForRoots` 变成真，使缓存里的 loader 记录去 `forEachPathVariant` 里查磁盘覆盖，发现后把自己标为失效，依赖它的 loader 随之连锁失效并改走普通加载路径。

**依赖链不需要逐个注入。** 我们包里的 `WebKit.framework/WebKit` 的 `LC_LOAD_DYLIB` 是绝对路径 `/System/Library/PrivateFrameworks/WebCore.framework/WebCore`。dyld 的 `ProcessConfig::PathOverrides::getFrameworkPartialPath`（`dyld/DyldProcessConfig.cpp:2017`）会把绝对路径归约成 `WebCore.framework/WebCore`，再拼到 `DYLD_FRAMEWORK_PATH` 的每个目录下（`DyldProcessConfig.cpp:1872-1881`）。这一段函数体在本机用 C 复刻后实测：

```
/System/Library/Frameworks/WebKit.framework/WebKit                        -> WebKit.framework/WebKit
/System/Library/PrivateFrameworks/WebCore.framework/WebCore               -> WebCore.framework/WebCore
/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore        -> JavaScriptCore.framework/JavaScriptCore
/System/Library/PrivateFrameworks/WebKitLegacy.framework/WebKitLegacy      -> WebKitLegacy.framework/WebKitLegacy
/usr/lib/system/libsystem_kernel.dylib                                    -> (nullptr)
```

所以只要两个 hook 对缓存里每个镜像都返回真，WebKit、WebCore、JavaScriptCore、WebKitLegacy 这四个会一起从同一个目录被替换，不需要为每个镜像单独写规则。

**iOS 15 不编这两个 hook。** iOS 15 的判定挂在 `dyld4::DyldSharedCache` 上（`dyld-957` 的 `common/DyldSharedCache.h:207` 声明 `bool isOverridablePath(const char* dylibPath) const;`），`ProcessConfig::DyldCache` 这个形态从 `dyld-1042.x` 才有。补丁把两处都包在 `#if IOS >= 16` 内，`main.S` 的符号块同理；验证脚本要求 `dyldhook_merge.arm64e.iOS15.dylib` 里不得出现这两个符号。

## 四、Lessica 注册了 5 个 hook，为什么只移植 2 个

`Lessica/Dopamine` 分支 `feat/dyld-framework-overrides` 的 `BaseBin/dyldhook/src/roothider.c` 注册 5 个 hook。逐个说明：

**`Loader::expandAtLoaderPath`：不需要。** 它服务的是 roothide 自己的 `@loader_path/.jbroot` 前缀（`roothider.c:15` 的 `ROOTHIUDE_LOADER_PREFIX`），用来让应用 bundle 内的二进制相对定位到 jbroot。我们的路径来自 `DYLD_FRAMEWORK_PATH`，是绝对路径，不带这个前缀。读 `roothider.c:332-351` 可见它对不以该前缀开头的路径直接透传原返回值，不改变我们的路径。

**`Loader::applyCachePatches`：不需要。** 它往共享缓存镜像的 `__TEXT` 写 trampoline，目的是就地改写缓存本体，处理缓存 stub 优化把调用直接指向缓存副本的情况。我们走的是「磁盘副本覆盖缓存项」，由 `Loader.cpp:623` 的 `possiblePathOverridesCache` 承担，不改缓存本体。

**`JustInTimeLoader::matchesPath`：非必需，但有代价。** 它只影响已加载镜像的路径去重（`dlopen` 去重与 `RTLD_NOLOAD` 查找），返回假的后果是多加载一份镜像，不是加载失败。本机 `/var/jb` 是软链（指向 `/private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0/procursus`），同一个文件因此可能以 `/var/...` 与 `/private/var/...` 两个字符串各建一份 loader，重复占一份映射内存。这是内存代价，不是功能失败；不移植它会付出这个代价。

## 五、缺的另一半：搜索路径

两个 hook 解除的是「dyld 愿不愿意去磁盘找」。要找到，还得有目录被放进搜索路径。

本机 Dopamine 3.0.13 的 `BaseBin/systemhook/src/common/common.c` 里，`envbuf_setenv` 只有两处，都在 `spawn_exec_hook_common` 内，且都是 `DYLD_INSERT_LIBRARIES`：`:333` 在 `shouldInsertJBEnv` 真分支内，`:358` 在其 else 分支内。全文没有 `DYLD_FRAMEWORK_PATH`、`DYLD_LIBRARY_PATH`，也没有 `DYLD_ROOT_PATH`。本段与下一段的行号都指官方原文件，不是打完补丁的版本。

**读这类二进制里的变量名要比 NUL 切出来的整条 entry，不能用 `grep -a` 数子串。** `__XPC_DYLD_FRAMEWORK_PATH` 含子串 `DYLD_FRAMEWORK_PATH`，所以 `grep -a -l DYLD_FRAMEWORK_PATH` 在只有前缀版本的文件上也会命中；那个命中不证明裸名在场，而 dyld 只读裸名。方向也要注意：子串法对「命中」是假阳性，对「无命中」才是有效的否定。2026-11-26T01:20:01+0800 在本设备上按整条 entry 比较，`/var/jb/basebin/systemhook.dylib`（233520 字节，sha256 前 16 位 `6f16c545abda8b0e`）与 `launchdhook.dylib`（312848 字节，sha256 前 16 位 `449a96068dbc22f7`）的 `DYLD_FRAMEWORK_PATH` 与 `__XPC_DYLD_FRAMEWORK_PATH` 计数都是 `0`；`gen/dyld`（974016 字节，`486620f0c5ce26e6`）的裸名为 `1`、前缀名为 `0`。这两份 dylib 都还没有搜索路径这一半，与本节其余部分一致。

所以需要单独改的一处是：`spawn_exec_hook_common` 里 `shouldInsertJBEnv` 为真的分支（`common.c:325` 起的 `if (shouldInsertJBEnv) { ... }`，官方原行号；打完补丁后在 `:427`），在那里追加 `DYLD_FRAMEWORK_PATH` 与 `DYLD_LIBRARY_PATH`（各带一个 `__XPC_` 版本），分别指向两个专用目录。

这一处曾不在本 mission 范围内：第五、六、九节讲 dyldhook 那一半，第十一节交付实际补丁（四个变量，framework 两个指向 `/var/jb/Library/WebKitOverride`，library 两个指向 `/var/jb/Library/WebKitOverride/usr/lib`）。本节保留作为背景：它说明 dyld 为什么读这些变量，以及为什么单靠环境变量到不了 WebContent。

本节末的「方案上限」里有一个未验证点（`__XPC_` 前缀的转交位置），第十一节给出了不依赖它的覆盖手段：

- launchd 通过 XPC 服务名拉起 `com.apple.WebKit.WebContent.xpc` 时，`posix_spawn` 的 envp 是否经过 `systemhook` 的这个 hook。
- `xpcproxy` 是否按 `__XPC_` 前缀转发环境变量。

### dyld 是否采纳这两个路径变量：已证实采纳

本机 `gen/dyld` 的 `getAMFI` 已被 Dopamine 改写，读环境变量的开关全部打开，这一条不再是未知。

`basebin_gen.m:45-62` 在打任何 dyldhook 之前先改 `getAMFI`：它按符号 `__ZN5dyld413ProcessConfig8Security7getAMFIERKNS0_7ProcessERNS_15SyscallDelegateE` 找到地址，覆写两条指令 `0xd2801fe0`（`mov x0, #0xff`）与 `0xd65f03c0`（`ret`），于是 AMFI 输出标志恒为 `0xff`。

本机实测（`llvm-nm` 加 `llvm-objdump -d`）：

| 文件 | `getAMFI` 地址 | 前两条指令 |
| --- | --- | --- |
| `gen/dyld` | `0x1ceac` | `d2801fe0` `mov x0, #0xff`；`d65f03c0` `ret` |
| `gen/dyld.orig` | `0x18eac` | 正常函数序言 |

`0xff` 置起的位中，与本方案相关的是 `AMFI_DYLD_OUTPUT_ALLOW_PATH_VARS`（`DyldProcessConfig.cpp:61`，bit 1）。`Security` 的构造函数把它读进 `allowEnvVarsPath`（`:675`），`PathOverrides` 的构造函数据此遍历 envp（`:1410-1416`），`DYLD_LIBRARY_PATH` 与 `DYLD_FRAMEWORK_PATH` 分别在 `:1576` 与 `:1577` 被 `handleEnvVar` 接受，写进 `_dylibPathOverridesEnv` 与 `_frameworkPathOverridesEnv`。`forEachPathVariant` 在 `:1876-1885` 与 `:1890-1898` 用它们枚举候选路径。

所以 dyld 愿意读这两类路径变量，也会把目录拼成候选路径。它缺的是「允许磁盘副本替换缓存项」这一判定，而那是 `isOverridablePath` 与 `isAlwaysOverridablePath` 的职责，也就是本补丁加的两个 hook。两者分工：路径变量决定「去哪里找」，两个 hook 决定「找到之后用不用」。这也说明两半必须同时上线：只补路径变量，候选路径会在 `Loader.cpp:565` 被短路；只补两个 hook，没有目录可找。

上游在更新的 dyld 里另加了一道更严的门（`dyld-1378` 的 `AMFI_DYLD_OUTPUT_ALLOW_DEVELOPMENT_VARS`，bit 8，配合 `allowAnyOverrides`，见 `dyld-1378` 的 `DyldProcessConfig.cpp:1825`）。本机的 `dyld-1041.5` 没有这道门：反汇编 `gen/dyld.orig` 的 `isOverridablePath`（`:19e90`）只有「development 标志为真则返回 1，否则 `strcmp` 比对 `/usr/lib/system/libdispatch.dylib`」两条分支，全程一次 `bl`（`strcmp`）。所以在本机，`0xff` 加上两个 hook 就能让磁盘副本生效，不需要 bit 8。

### 方案上限：网页由系统 WebContent 进程解析

入口镜像换成自建 WebKit 之后，Safari 自身用上了自建 WebKit，但页面解析仍然在另一个进程里完成。

设备实测（`ps -Ao pid,ppid,comm`）：取样时有 13 个 `com.apple.WebKit.WebContent` 进程，可执行文件全部是 `/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent`，父进程都是 1（由 `launchd` 直接拉起，不继承 Safari 的父进程关系）。这个数字随页面与标签数浮动，reviewer-k1c 同一台设备另一次取样得到 11，进程归属与可执行文件路径两次相同。

这条事实决定了上限。WebKit 的多进程架构里，Safari 进程只负责 UI 与网络，DOM、布局、脚本执行都在 WebContent 进程里，那个进程加载的是它自己的 WebKit。要换渲染内核，必须让 `com.apple.WebKit.WebContent` 这个 XPC 服务启动时就用自建 WebKit。

XPC 服务的启动链是 `launchd` 经 `xpcproxy` 转交。本机 Dopamine 3.0.13 的 `systemhook` 只 hook 了 `posix_spawn` 与 `execve` 路径（`main.c:241/252/405-417`，实现在 `spawn_exec_hook_common`），`xpcproxy` 拉起服务进程不走这条路径。要让变量穿过 `xpcproxy`，按 Apple 的惯例要写成 `__XPC_DYLD_FRAMEWORK_PATH`：`xpcproxy` 只转发带 `__XPC_` 前缀的变量，去掉前缀后交给服务进程。

本机对这条链路的验证程度如下：`ps` 取样时的进程数与可执行文件路径是实测；`xpcproxy` 只认 `__XPC_` 前缀这一条未在本机验证，`/usr/libexec/xpcproxy` 的只读抓取里没有 `__XPC_DYLD_` 字面量（`grep -a` 无命中，该二进制只链接 `libSystem.B.dylib` 与 `libobjc.A.dylib`），因此前缀的转发规则在 `libxpc` 内部，无法从手头这个二进制反推。这一段按待验证处理。

**这条链路不是唯一的一条。** 设备上五个 WebKit `.xpc` 各自带 4 条 `LC_DYLD_ENVIRONMENT`，其中两条是绝对路径（当时的读数是 `/var/jb/Library/Frameworks` 与 `/var/jb/usr/lib`；这两条现指向 `/var/jb/Library/WebKitOverride`，见 `docs/ios16-override-path-alignment.md`），它们由 `.xpc` 自己的加载命令提供，不需要任何人转发。所以 `.xpc` 的覆盖不依赖 `__XPC_` 前缀的转交行为；app 进程（Safari 等）没有这类加载命令，只能靠环境变量。两种进程的分工与实测见十一·七。

所以完整的方案要这几部分同时生效：本 mission 的两个 hook 让 dyld 愿意用磁盘副本；`DYLD_FRAMEWORK_PATH` 指向自建 framework 目录，`DYLD_LIBRARY_PATH` 指向 `usr/lib/` 那一层，让 dyld 有第二个候选；两个变量各带一份 `__XPC_` 前缀版本，让它们进入 WebContent 进程；`.xpc` 自身的加载命令是这套变量之外的独立一层。

### 与 M40 的接口：专用目录与布局

自建 framework 不放在 `/var/jb/Library/Frameworks`。那个目录是 Procursus 的框架安装位置，里面已有 `AltList`、`CydiaSubstrate`、`webpushd` 等与 WebKit 无关的东西，覆盖时容易连带影响别的包。M40 已定下专用目录 `/var/jb/Library/WebKitOverride`。

目录分两层，各由一个环境变量指向：

```
/var/jb/Library/WebKitOverride/            ← DYLD_FRAMEWORK_PATH
    WebKit.framework/WebKit
    WebCore.framework/WebCore
    JavaScriptCore.framework/JavaScriptCore
    WebGPU.framework/WebGPU
    WebKitLegacy.framework/WebKitLegacy
/var/jb/Library/WebKitOverride/usr/lib/    ← DYLD_LIBRARY_PATH
    libwebrtc.dylib                        ← 裸文件名
    libANGLE-shared.dylib                  ← 裸文件名
```

上层 5 项是 framework 二进制，归约方式相同：`getFrameworkPartialPath` 把 `/System/Library/.../X.framework/X` 归约成 `X.framework/X`，拼上 `DYLD_FRAMEWORK_PATH` 的目录即得候选路径。

下层两条 dylib 的 install name 是绝对路径 `/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libwebrtc.dylib` 与 `…/libANGLE-shared.dylib`，但 `getFrameworkPartialPath` 对它们返回空：该函数要求 `.framework/` 前那段目录名等于最后一段 leaf 名，而这里 leaf 是 `libwebrtc.dylib`、前一段是 `Frameworks`，对不上（`dyld-1042.1` 的 `DyldProcessConfig.cpp:2007-2016`，`dyld-1378` 的 `:2588-2598`；注释明确写了 `…/foo.framework/Libraries/bar.dylib` 与 `…/foo.framework/bar` 都返回空）。归约为空时走 `DYLD_LIBRARY_PATH` 分支，只取 leaf 名拼目录（`dyld-1042.1` 的 `:1888-1897`，`dyld-1378` 的 `:2395-2409`）。

所以磁盘上的摆放不需要照抄 install name 的目录形状。归约发生在 dyld 内部：它先从 install name 抽出叶子名，再拼环境变量里给的目录，`WebCore.framework/Frameworks/` 这一段不参与拼接。把加载命令里那整条绝对路径搬到磁盘上，并不能让候选命中：若把文件摆在顶层目录下的 `WebCore.framework/Frameworks/` 里、只把顶层目录 `/var/jb/Library/WebKitOverride` 给 `DYLD_LIBRARY_PATH`，拼出的候选是 `/var/jb/Library/WebKitOverride/libwebrtc.dylib`，找不到。要命中，给 `DYLD_LIBRARY_PATH` 的目录必须直接包含裸文件名。本文取 `WebKitOverride/usr/lib/`，把两个裸文件放在那一层。

`DYLD_LIBRARY_PATH` 也不能直接指 `/var/jb/usr/lib`。那个目录下有 137 个 `.dylib`，其中 `liblzma.5.dylib` 与 `libmrc.dylib` 与共享缓存里的镜像同名。指过去之后，所有经 `systemhook` 注入的进程在解析这两个名字时都会多出 `/var/jb/usr/lib/` 下的候选，两个 hook 又会解除短路，于是这些进程可能改用 Procursus 那份。M40 worker 实测的重叠记为 137 ∩ 197；本机只读核对到这两个文件名在 `/var/jb/usr/lib` 下确实存在，且 `/usr/lib` 下没有同名文件，重叠集合未复核。

两条 dylib 走 library 分支还有一个前提容易漏：`Loader.cpp:719`（`dyld-1378`）的 `skipFallbacks` 会屏蔽 `DYLD_FALLBACK_LIBRARY_PATH` 那一路候选，但它不屏蔽 `_dylibPathOverridesEnv` 的循环。所以即使 load 路径是绝对路径，`DYLD_LIBRARY_PATH` 的候选仍然会被枚举。而 `Loader.cpp:850` 的短路要求 `!originalPathIsOverridableInDyldCache`，正是本 mission 的两个 hook 改掉的那一项。

这两条在 load command 数组里是弱链接（`LC_LOAD_WEAK_DYLIB`），缺失被 dyld 容忍，因此少了它们不会让 WebCore 加载失败。代价是覆盖不完整：新的 WebCore 可能绑定到共享缓存副本缺少的符号，问题要到实际调用时才暴露，位置也更难定位。

dyld 的容忍路径可查：`JustInTimeLoader.cpp:460`（`dyld-1042.1`）把弱依赖设成 `depOptions.canBeMissing = isWeak`，`Loader.cpp:793-795` 在找不到时 `diag.clearError()` 并返回空，加载继续。

这两条 dylib 的 install name 与归约结论都未在真机上验证：设备 `/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/` 目录存在但为空（两个 dylib 只在共享缓存里，取不到二进制直接读 `LC_LOAD_DYLIB`）。归约结论来自 `dyld-1042.1` 与 `dyld-1378` 源码与按源码复写的 Python 复现；install name 来自 M40 的接口约定。二者的弱链接身份已在本机从自建 WebCore 头部直接解析得到：37 条 `LC_LOAD_DYLIB` 之外另有 12 条 `LC_LOAD_WEAK_DYLIB`，`libwebrtc.dylib` 与 `libANGLE-shared.dylib` 都在其中。

## 六、gen/dyld 是怎么来的，补丁为什么足够

`BaseBin/libjailbreak/src/basebin_gen.m` 的 `basebin_generate_internal`（`:99-170`）写清了生成流程：

- `:117` `dyldOrigPath = genPath/dyld.orig`
- `:149` `carbonCopy(dyldOrigPath, dyldInflightPath)`，从原始 dyld 复制
- `:152` `apply_dyld_patch(dyldInflightPath, "DOPA"+version)`，把 `LC_UUID` 前缀改成 `DOPA` 加版本；本机 `gen/dyld` 的 UUID 实测为 `444F5041-332E-302E-3133-00A13F9FB6C3`，即 `DOPA3.0.13`
- `:153` `merge_dyldhook(dyldInflightPath, dyldhookMergeDylibPath, dyldInflightPath)`，调 `MachOMerger` 把对应版本的 `dyldhook_merge.*.dylib` 合进去
- `:154` `resign_file(dyldInflightPath, "com.apple.dyld", YES)`

`:101` 的 `dyldhook_dylib_for_platform()` 按 CPU 子类型与 iOS 版本返回文件名；本机是 arm64e 加 iOS 16.1，取 `dyldhook_merge.arm64e.iOS16-17.dylib`。

结论：`gen/dyld` = 原始 dyld + `dyldhook_merge.*.dylib`。补丁改的是 `dyldhook`，重建后合并进 `gen/dyld` 的就是带两个新 hook 的版本，不需要额外的部署逻辑。

`MachOMerger` 的规则在 `BaseBin/MachOMerger/Sources/MachOMerger/main.swift:327-410`：遇到 `_MACHOMERGER_HOOKTRAMPOLINE_<mangled>` 就把 `b .` 改成跳向 `<mangled>`，遇到 `_MACHOMERGER_HOOK_<mangled>` 就把缓存里原函数的第一条指令抄进 `_MACHOMERGER_ORIG_<mangled>` 的 `nop`，并在原函数入口写一条跳向 hook 的分支。所以要 hook 一个函数，`main.S` 里必须同时给出这两个符号。

## 七、安装：流程记录，不是执行建议

**本节与第八节记录的是这条路线怎么走一遍，不是可以被照着做的事。** 走一遍会让设备进入连续五次内核 panic 与一次不可达，都需要人工重新越狱，理由、时间与 panic 原文见文首的警告段。要重新开启这条路线，先取得用户明确授权。

流程本身如下。动手前先确认三件设备事实（本机已实测）：

- `/usr/lib/dyld` 是软链，指向 `/private/preboot/…/dopamine-ML13U0/procursus/basebin/gen/dyld`。改 `gen/dyld` 等于改系统 dyld。
- `/usr/lib` 是 `basebin/.fakelib` 的 bind 挂载，`.fakelib/dyld` 同样软链到 `gen/dyld`。
- `/var/jb/basebin/.safe_mode` 当前不存在，即不在安全模式。

安装走官方 `Makefile` 的 `update-basebin` 目标，它做三件事：把 `BaseBin/basebin.tar` 拷到设备 `~/Documents`，再用 root 执行 `jbctl update basebin`。

```sh
# 在 macOS 的 Dopamine 3.0.13 源码树里，已打补丁并 gmake -C BaseBin 完成
export DEVICE=mobile@192.168.2.136
gmake update-basebin DEVICE="$DEVICE"
```

或手工两步：

```sh
scp -C BaseBin/basebin.tar mobile@192.168.2.136:/var/mobile/Documents/basebin.tar
ssh -t mobile@192.168.2.136 'sudo /var/jb/basebin/jbctl update basebin /var/mobile/Documents/basebin.tar'
```

**上面这两条命令就是 00:50 与 05:58 各跑一次的那两条。** 00:50 那次之后 00:51 到 01:00 连续五次内核 panic，05:58 那次设备在约 60 秒内停止响应、至 06:16 未恢复，见文首的警告段。

第二条需要 root。本机 `mobile` 没有免密 sudo，`jbctl update` 也必须在 root 下执行（它在 `BaseBin/jbctl/src/main.m:209` 调 `jbclient_platform_stage_jailbreak_update`）。执行由用户在自己的终端完成。

`jbctl update basebin` 不会立即替换 `gen/dyld`。它把 tar 暂存，然后按 `main.m:211-216` 触发 **用户空间重启**（`reboot3(RB2_USERREBOOT)`）；重启过程中 `launchdhook` 的 `update.m:223` 调 `basebin_generate(YES)` 重建 `gen/dyld`。这一步会重启用户空间，属于用户要单独确认的动作；它同时也是 `launchdhook.dylib` 被 `launchd` 映射期间替换的那个时刻，panic 就发生在这一段，见文首的警告段。

重建时 `comingFromJBUpdate` 为真，所以 `basebin_gen.m:130-147` 那段「重建 `.fakelib`、重新备份 `dyld.orig`」被跳过：`dyld.orig` 保持不变，`.fakelib` 不动，只有 `gen/dyld` 被替换，旧的 `gen/dyld` 先被改名成 `gen/dyld.old`（`:165`）以保住 vnode。

## 八、回滚

回滚的锚点是两个原样保留的副本：

- `gen/dyld.orig`：原始系统 dyld，更新流程不覆盖它（`basebin_gen.m:149` 只从它复制，写它的代码 `carbonCopy(dyldPath, dyldOrigPath)` 在 `:146`，位于 `!comingFromJBUpdate` 分支 `:130-147` 内）。
- 一份未打补丁的 `basebin.tar`：设备上现成的一份在 Dopamine.app 包内，`/var/containers/Bundle/Application/5A377821-2DBD-46F2-92E7-34D59B163B84/Dopamine.app/basebin.tar`（6082560 字节，2026-11-03，对应 3.0.13）。更新前先把它拷出来备份。

回滚就是拿旧 tar 再走一次同一个命令：

```sh
scp -C /path/to/stock-3.0.13-basebin.tar mobile@192.168.2.136:/var/mobile/Documents/basebin.tar
ssh -t mobile@192.168.2.136 'sudo /var/jb/basebin/jbctl update basebin /var/mobile/Documents/basebin.tar'
```

这条命令与安装那条是同一条，因此它同样替换 `launchdhook.dylib`，同样有文首警告段记录的宕机风险；旧 tar 只改变装进去的字节，不改变安装动作本身。

同样会触发用户空间重启，重启后 `gen/dyld` 由 `dyld.orig` 加上旧版 `dyldhook_merge.arm64e.iOS16-17.dylib` 重建，两个新 hook 消失。

如果更新后设备进不了正常状态，Dopamine.app 的「启用 Tweak」开关关闭会写 `/var/jb/basebin/.safe_mode`（`Application/Dopamine/Jailbreak/DOJailbreaker.m:646`），`systemhook` 见到 `_SafeMode` 与 `.safe_mode` 后不再注入（`systemhook/src/common/common.c:309-332`，打完补丁后的行号；官方原文件里是 `:208-231`）。这只能挡住注入，挡不住已经替换的 `gen/dyld`；要让 `gen/dyld` 复原，仍需用旧 `basebin.tar` 再更新一次，或从 TrollStore 重装 Dopamine.app（它会带自己的 `basebin.tar`）。

## 九、风险

**设备上真实发生的失败：入口镜像换成了自建 WebKit，依赖仍解析到系统 JavaScriptCore。** 注入记录在 `/var/jb/var/mobile/Library/Preferences/com.websafe.idevice.plist`，`bundleId` 为 `com.apple.mobilesafari`，`stage` 为 `7`，`matchVia` 为 `classes`，`handleOk` 为 `false`，`path` 为 `/var/jb/Library/Frameworks/WebKit.framework/WebKit`，`error` 原文如下（路径按原样抄录，只是把中间那段 preboot 目录缩写为 `…`）：

```
dlopen(/var/jb/Library/Frameworks/WebKit.framework/WebKit, 0x0001): Symbol not found: _WTFSignpostIndirectLoggingEnabled
  Referenced from: <486B6135-91E7-3F7B-BC9B-2EBCF07EA1B4> …/procursus/Library/Frameworks/WebKit.framework/WebKit
  Expected in:     <D309AA36-B494-3228-BE7D-44E5674ED663> /System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore
```

这份记录要分三层读。

第一层，入口镜像确实换成了自建那份。`<486B6135-91E7-3F7B-BC9B-2EBCF07EA1B4>` 是 `/var/jb/Library/Frameworks/WebKit.framework/WebKit` 的 `LC_UUID`，两者相同，说明 tweak 的 `dlopen` 打开的是自建镜像。`Referenced from` 里出现 `procursus` 的真实路径，是因为 `/var/jb` 本身就是指向该 preboot 目录的符号链接。

第二层，这一层的加载不需要 hook 参与。报错里 `Referenced from` 记的是磁盘路径，UUID 就是本镜像自己的，说明 dyld 是按磁盘镜像把它装进来的。共享缓存按 `/System/...` 这类系统路径建索引，`/var/jb/Library/Frameworks/WebKit.framework/WebKit` 不是其中之一，所以这一步没有缓存项可命中。两个 hook 解除的是「缓存命中之后要不要用磁盘副本」，对这一步不起作用。

第三层，失败发生在依赖解析。自建 WebKit 有 53 条依赖（51 条 `LC_LOAD_DYLIB`、1 条 `LC_LOAD_WEAK_DYLIB`、1 条 `LC_REEXPORT_DYLIB`，不含 `LC_ID_DYLIB`），路径全部为绝对路径，例如 `/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore`。`forEachPathVariant` 先用 `getFrameworkPartialPath` 把它归约成 `JavaScriptCore.framework/JavaScriptCore`，再拼 `DYLD_FRAMEWORK_PATH` 的每个目录。该变量为空时，候选路径只剩原路径本身，于是命中共享缓存里的系统 JavaScriptCore。`Expected in` 指向的 `<D309AA36-…>` 就是这个缓存副本，报错正文写明该符号在那里找不到；自建 JavaScriptCore 的符号表里有 `_WTFSignpostIndirectLoggingEnabled`（`grep -a -c` 命中 1）。系统 JavaScriptCore 在磁盘上只有 framework 目录与 `Info.plist`，二进制本身在共享缓存里，因此无法另取一份二进制比对。符号校验因此失败。

结论是 tweak 的 `dlopen` 只决定了入口镜像的来源，决定不了子镜像的来源。子镜像的路径写在入口镜像自己的加载命令里，dyld 拿到该路径后重新查一次；可供替换的目录列表来自环境变量，tweak 改的是进程内存里的 `dlopen` 参数，触及不到这一层。要让依赖也换成自建版本，目标进程必须带上第五节末的搜索路径。

**改的是越狱引导层。** `gen/dyld` 是每个进程的 dyld。合并或签名出错时 `basebin_generate` 返回 2、3 或 4，`launchdhook` 在 `update.m:225-229` 随即调 `abort_with_reason(7, 1, ...)` 中止这次越狱更新。表现是这次用户空间重启没能建起新的 `gen/dyld`，与某个 app 崩溃不同。

**比上面那条更严重的一层是安装动作本身：两次实测都以设备宕机、必须人工重新越狱结束。** 00:50 那次之后 00:51 到 01:00 连续五次内核 panic，四份是 `pmap_mark_page_as_ppl_page_internal: page still has mappings, pa=… @pmap_data.c:1101`，第一份是 `initproc exited`；05:58 那次设备在约 60 秒内停止响应、至 06:16 未恢复，没有 panic 计数。起因是 `launchdhook.dylib` 在被 `launchd` 映射期间被替换，恢复只能靠人工重新越狱。时间、出处与命令见文首的警告段与第七节。这一层的风险不随补丁内容、tar 内容或构建产物质量变化，只随「是否执行这条命令」变化。

**两个 hook 无条件返回真，改变了所有镜像的路径判定。** dyld 从此对缓存里每个镜像都去 `stat()` 磁盘副本并比对 inode。本机实测了这条通道的落点：`/System/Library/Frameworks/{Foundation,UIKit,CoreFoundation,Security}.framework`、`/System/Library/PrivateFrameworks/WebCore.framework/WebCore`、`/usr/lib/{libSystem.B,libobjc.A,libc++.1,libsqlite3}.dylib` 在磁盘上都不存在。`.fakelib` 里落在 `/usr/lib` 下的真实文件只有 `libRPAC`、`libMTLCapture`、`libMTLToolsDiagnostics`、`libCoreKE`、`libFaultOrdering`、`libBacktraceRecording`、`libMainThreadChecker`、`libSystem.B_asan`、`libSystem_asan` 与 `swift/libswiftRemoteMirror.dylib`，都不在共享缓存里；`/var/jb/basebin/.fakelib/system/` 下只有 `introspection/libdispatch.dylib`，不是 dyld 用来比对的 `/usr/lib/system/libdispatch.dylib`。

所以在本机的文件布局下，无条件返回真没有把任何磁盘文件变成缓存的覆盖项，代价是每次查找多几次失败的 `stat()`。这个结论依赖实测的磁盘清单，不是源码可证的普遍结论：若将来某个 `.fakelib` 文件与缓存镜像同路径，它会被当作覆盖项加载（`Loader.cpp:712-725` 的 `possiblePathOverridesCache` 分支，走 `makeDiskLoader(..., true, dylibInCacheIndex, ...)`）。

**安全模式挡不住 dyld 本身。** 见第八节，`.safe_mode` 只停注入。

**内嵌的 library 路径无条件生效，不受任何开关控制。** 五个 WebKit `.xpc` 的 `LC_DYLD_ENVIRONMENT` 里有一条 library 路径（来自本仓 `patches/ios18-public-sdk-xpc-main.patch` 的 `WK_ROOTLESS_FRAMEWORKS_LDFLAGS_YES`），它是链接期常量，只能重新链接才能去掉。该条目现在指向 `/var/jb/Library/WebKitOverride/usr/lib:/var/jb/usr/lib`：覆盖目录在前，取得唯一副本；`/var/jb/usr/lib` 留在后面解析覆盖目录故意不含的 `systemhook.dylib` 一类文件。所以该目录 157 个条目、137 个 `.dylib` 仍然是这类进程的 library 搜索候选，只是排在覆盖目录之后。M39 生效后与共享缓存重名的 `liblzma.5.dylib`（190560 字节）与 `libmrc.dylib`（150928 字节）会在这些进程里被 jbroot 的磁盘副本替换。第十一节的 M40 把 app 进程的 library 路径指向专用目录正是为避免这件事，`.xpc` 这一条躲不开。不删它：删掉会让 `.xpc` 完全押在 `__XPC_DYLD_FRAMEWORK_PATH` 的转交行为上，而那个行为尚未验证（十一·七）；改由 `docs/ios16-override-path-alignment.md` 决定它的取值。

**未验证项：**

- 完整 `gmake -C BaseBin` 与 `jbctl update basebin` 尚未在本机执行（后者会替换 `launchdhook.dylib` 并让设备宕机，见文首警告段）。本 mission 只做到：补丁对 tag `3.0.13` `git apply --check` 通过；两个 hook 在 `-DIOS=16` 下编译后 `llvm-nm -u` 为空；`main.S` 在 `IOS=15/16/18` 下分别汇编通过且 15 上不带符号。
- hook 生效后，app 进程（Safari 等）与 `.xpc` 服务进程是否真的用上自建 WebKit，取决于第五节的搜索路径缺口是否补上。AMFI 已证实采纳这两类路径变量；第十一节交付四个变量，其中 app 进程只能靠它，`.xpc` 由自身的 `LC_DYLD_ENVIRONMENT` 覆盖、M40 是双保险（十一·七）。补丁本身未在**打过补丁**的真机构建产物上跑过。
- `xpcproxy` 是否按 `__XPC_` 前缀转发环境变量，未在本机验证。设备 `/usr/libexec/xpcproxy` 的只读抓取里没有 `__XPC_DYLD_` 字面量，无法从该二进制反推转发规则。
- `libwebrtc.dylib` 与 `libANGLE-shared.dylib` 的 install name，以及它们经 `getFrameworkPartialPath` 归约到 `DYLD_LIBRARY_PATH` 分支的结论，未在真机上验证。设备上这两个文件只存在于共享缓存，取不到二进制读 `LC_LOAD_DYLIB`。
- 重复加载的代价（第四节第三点）在真机上的实际内存增量未测。

### 上线后怎么确认 hook 真的在起作用

`allowEnvVarsPrint`（bit 4，`DyldProcessConfig.cpp:674`）在 `0xff` 下同样被置起，`DYLD_PRINT_SEARCHING` 可用（`:771`）。它让 dyld 打印每个查找尝试过的候选路径。给目标进程加上

```
DYLD_PRINT_SEARCHING=1 DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride
```

若输出里出现 `possible path(DYLD_FRAMEWORK/LIBRARY_PATH): "/var/jb/Library/WebKitOverride/WebKit.framework/WebKit"`，说明候选路径进入了搜索；若随后出现 `found: dylib-from-disk-to-override-cache: "/var/jb/Library/WebKitOverride/WebKit.framework/WebKit"`，说明磁盘副本确实顶替了缓存项。没有本补丁的第二个 hook 时，候选路径会在 `Loader.cpp:565` 处被直接 `return` 掉，输出里根本不会出现这个候选。

对 `libwebrtc.dylib` 与 `libANGLE-shared.dylib`，观察点是 `DYLD_LIBRARY_PATH=/var/jb/Library/WebKitOverride/usr/lib`，输出里出现的是 `possible path(DYLD_FRAMEWORK/LIBRARY_PATH): "/var/jb/Library/WebKitOverride/usr/lib/libwebrtc.dylib"`。要观察 WebContent 进程，这两个变量都要带 `__XPC_` 前缀。

这两个字符串的来源是 `dyld/Loader.cpp:568` 与 `:715`，`typeName` 的返回值在 `dyld/DyldProcessConfig.cpp` 的 `PathOverrides::typeName` 里定义（`pathDirOverride` 对应 `DYLD_FRAMEWORK/LIBRARY_PATH`）。

`DYLD_PRINT_SEARCHING` 默认写到 stderr；`DYLD_PRINT_TO_FILE=/path` 需要 `allowEnvVarsSharedCache`（bit 2，`0xff` 同样置起，见 `DyldProcessConfig.cpp:776-783`），因此也可用。Safari 这类 GUI 进程的 stderr 不进终端，用 `DYLD_PRINT_TO_FILE` 或 Console.app 取。

**在 `.xpc` 上看候选行时要先分清来源。** 这类进程自身带 4 条 `LC_DYLD_ENVIRONMENT`（十一·七），所以即使 M40 关闭也有候选行。**改动前**两侧目录不同：内嵌那对给出 `/var/jb/Library/Frameworks/...` 与 `/var/jb/usr/lib/...`，M40 给出 `/var/jb/Library/WebKitOverride/...`，要确认 M40 生效看候选路径落在哪个目录。改动后 `patches/ios18-public-sdk-xpc-main.patch:22` 把覆盖目录放进内嵌那一对，两个来源都指向覆盖目录，判别依据变为候选行出现的次数，且只在覆盖目录不承载的镜像上有效（被承载的镜像在第一次命中即停，那个列表空不空都只打印一次），见十一·九。设备上直接跑 `com.apple.WebKit.WebContent` 置 `DYLD_PRINT_SEARCHING=1`，总计 36 条 `possible path(DYLD_FRAMEWORK/LIBRARY_PATH)` 候选行，其中包含 `.../WebContent.xpc/../systemhook.dylib`（不存在）与 `/var/jb/usr/lib/systemhook.dylib`（`found:` 落在这里），这是改动前二进制的读数。

app 进程本身没有 `LC_DYLD_ENVIRONMENT`，所以对它们「候选行出现与否」才是 M40 是否生效的判据。

### 安装后确认 `gen/dyld` 真的重建过

`gen/dyld` 不在 `basebin.tar` 里。设备实测 `Dopamine.app/basebin.tar`（6082560 字节，2026-11-03）只有 31 个条目，**没有 `gen/` 目录**。`gen/dyld` 是 `jbctl update basebin` 触发用户空间重启时，由 `basebin_gen.m` 用 `gen/dyld.orig` 加对应的 `dyldhook_merge.*.dylib` 现场合成的（第六节）。触发它的那条命令会让设备宕机，见文首的警告段。

所以「tar 装上了」不等于「hook 生效了」：如果重启没走完，`gen/dyld` 还是旧的那一份，表面看一切正常。三条只读命令可以判定（不需要 root）：

```sh
python3 -c "import os;print(int(os.stat('/var/jb/basebin/gen/dyld').st_mtime))"
python3 -c "import os;print(int(os.stat('/var/jb/basebin/dyldhook_merge.arm64e.iOS16-17.dylib').st_mtime))"
python3 - <<'EOF'
import re
d = open('/var/jb/basebin/gen/dyld', 'rb').read()
want = ['isOverridablePathEPKc', 'isAlwaysOverridablePathEPKc', '_fcntl']
found = set(re.findall(rb'_MACHOMERGER_HOOK_[A-Za-z0-9_]+', d))
for w in want:
    hits = [s for s in found if w in s.decode()]
    print(len(hits), w, hits or 'MISSING')
EOF
```

三条都用 `python3`，不混用 `stat`。设备上的 `stat` 是 GNU coreutils（`/var/jb/usr/bin/stat`）：`stat -f %m` 是 BSD 写法，在这台设备上会把 `%m` 当成文件名并失败；`stat -c %Y` 可用，但那又要操作者记住哪台设备是哪种 `stat`。`python3` 在设备上已存在，这三条实测都能复现下面表格里的值。

第三条必须数**带 `_MACHOMERGER_HOOK_` 前缀的完整符号**，不能数裸字符串 `isOverridablePath`。设备上裸字符串 `isOverridablePath` 的计数本来就是 `1`，它来自 dyld 自身的导出符号 `__ZNK5dyld413ProcessConfig9DyldCache17isOverridablePathEPKc`（在 `gen/dyld` 里偏移 764170，没有前缀），与 MachOMerger 无关。数裸字符串会在未安装的设备上直接报 `1`，把「没装」误判成「装好了」。

判定：

1. `gen/dyld` 的 mtime 必须**晚于** `dyldhook_merge.*.dylib`。反了说明 `gen/dyld` 是合并旧 dylib 得到的。
2. 第三条命令输出必须以 `1 1 1` 开头，按行对应 `isOverridablePath`、`isAlwaysOverridablePath`、`__fcntl` 三个 hook。前两条是 M39 新加的，第三条是 Dopamine 原有的、不得丢失。未安装的基线是 `0 0 1`，前两位由 `0` 变 `1` 才是 M39 生效。`isAlwaysOverridablePath` 是非 const 成员函数，符号前缀是 `_ZN5`；写成 `_ZNK5` 会数出 `0`，把装好的 basebin 误判成没装。
3. `gen/dyld.orig` 的 mtime 应停在装机时间（本机为 2022-10-19 13:29），它由 `basebin_gen.m:149` 从原件复制，更新流程不覆盖它。

本机当前实测（可作为「未安装 M39」的对照）：

| 文件/计数 | 本机当前值 |
| --- | --- |
| `gen/dyld` mtime | 2026-11-18 10:08（1794967717） |
| `dyldhook_merge.arm64e.iOS16-17.dylib` mtime | 2026-11-03 01:04（1793639078） |
| `gen/dyld.orig` mtime | 2022-10-19 13:29（1666157389） |
| `_MACHOMERGER_HOOK_...isOverridablePath...` 完整符号 | **0** |
| `_MACHOMERGER_HOOK_...isAlwaysOverridablePath...` 完整符号 | **0** |
| `_MACHOMERGER_HOOK___fcntl` | **1** |
| 裸字符串 `isOverridablePath`（**不是判据**） | 1，来自 dyld 自身导出符号 |
| `gen/dyld` 里 `_MACHOMERGER_HOOK_` 符号 | 2 个：`dlopen_from` 与 `__fcntl` |

mtime 判定通过（11-18 晚于 11-03），但两个新 hook 的计数都是 `0`：这台设备装的是**未打 M39 补丁的原始 basebin**，`gen/dyld` 里只有 Dopamine 原带的两个 hook（`dlopen_from` 与 `__fcntl`）。M39 从未在这台设备上部署过。所以「mtime 新」只说明 `gen/dyld` 在最近一次更新里被重建过，不说明它是哪个 `dyldhook_merge` 合出来的；带前缀的符号计数才是 hook 是否在场的直接证据。三者一起看才完整。

`gen/dyld.orig` 是回滚锚点，不要拿 `gen/dyld` 自身当备份：更新时 `gen/dyld` 被改名成 `gen/dyld.old`（`basebin_gen.m:165`），只保留一代，再更新一次它就没了。

## 十、证据来源

| 事实 | 来源 |
| --- | --- |
| dyld 短路与两个判定 | `apple-oss-distributions/dyld` tag `dyld-1042.1`，`dyld/Loader.cpp:558/565/623`、`dyld/DyldProcessConfig.cpp:1342-1353/1872-1881/2017`、`dyld/PrebuiltLoader.cpp:644-655/1091`；主分支 tag `dyld-1378` 对应 `1793-1829/843/850/980/774/1313` |
| iOS 15 判定归属 | `dyld-957`，`common/DyldSharedCache.h:207` |
| 目标函数与调用点 | 设备 `gen/dyld.orig`，`llvm-nm` 与 `llvm-objdump -d` |
| gen/dyld 构成与更新流程 | Dopamine `3.0.13`，`BaseBin/libjailbreak/src/basebin_gen.m:99-170`、`BaseBin/launchdhook/src/update.m:223`、`BaseBin/jbctl/src/main.m:157-216` |
| MachOMerger 符号规则 | Dopamine `3.0.13`，`BaseBin/MachOMerger/Sources/MachOMerger/main.swift:327-410` |
| 现有 hook 清单 | 设备 `dyldhook_merge.arm64e.iOS16-17.dylib`，`llvm-nm -g` |
| AMFI 标志被改写为 `0xff` | Dopamine `3.0.13`，`BaseBin/libjailbreak/src/basebin_gen.m:45-62`；设备 `gen/dyld` 与 `gen/dyld.orig` 的 `getAMFI` 反汇编 |
| `DYLD_FRAMEWORK_PATH` 的读取与使用 | `dyld-1042.1`，`DyldProcessConfig.cpp:61/675/1410-1416/1577/1876-1881` |
| 打印调试开关 | `dyld-1042.1`，`DyldProcessConfig.cpp:674/771/776-783`；`Loader.cpp:568/715`；`PathOverrides::typeName` |
| 本机磁盘上不存在缓存镜像 | 设备 `ls` 逐个检查 `Foundation`/`UIKit`/`CoreFoundation`/`Security`/`WebCore`/`libSystem.B`/`libobjc.A`/`libc++.1`/`libsqlite3` 与 `.fakelib` 清单 |
| 五个 hook 的参考实现 | `Lessica/Dopamine` 分支 `feat/dyld-framework-overrides`，`BaseBin/dyldhook/src/roothider.c:332-413`、`roothider.S:19-60` |
| 路径软链与挂载 | 设备 `ls -l /usr/lib/dyld`、`mount`、`readlink /var/jb/basebin/.fakelib/dyld` |
| `gen/dyld` 不由 `basebin.tar` 提供 | 设备 `tar -tf /var/containers/Bundle/Application/5A377821-2DBD-46F2-92E7-34D59B163B84/Dopamine.app/basebin.tar`，31 个条目，无 `gen/`；`gen/dyld` 由 `basebin_gen.m:149-154` 合成（149 复制、151 拼 UUID 前缀、152 `apply_dyld_patch`、153 `merge_dyldhook`、154 `resign_file`） |
| 本机 `gen/dyld` 里没有 M39 的两个 hook | 设备 python3 读 `gen/dyld`，`_MACHOMERGER_HOOK__ZNK5dyld413ProcessConfig9DyldCache17isOverridablePathEPKc` 计数 0、`_MACHOMERGER_HOOK__ZN5dyld413ProcessConfig9DyldCache23isAlwaysOverridablePathEPKc` 计数 0（非 const 成员，前缀 `_ZN5`）、`_MACHOMERGER_HOOK_` 共 2 个（`dlopen_from`、`__fcntl`）；mtime 2026-11-18 10:08 vs dylib 2026-11-03 01:04 |
| 五个 WebKit `.xpc` 的 `LC_DYLD_ENVIRONMENT` 各 4 条 | 设备上 python3 解析 `/var/jb/Library/Frameworks/WebKit.framework/XPCServices/*.xpc/*` 的 load command；`BaseXPCService.xcconfig:70-71` 提供前两条（路径级数由 `:79`→`:81`→`:85` 给出，Xcode 低于 15.3 时改由 `:68` 提供，见 `docs/ios16-override-path-alignment.md` 第二节），本仓 `patches/ios18-public-sdk-xpc-main.patch` 的 `WK_ROOTLESS_FRAMEWORKS_LDFLAGS_YES`（第 22 行，取值引用第 16 行的 `WK_ROOTLESS_FRAMEWORKS_ROOT`）提供后两条；表中读数是该变量改值之前的 |
| `MobileSafari` 的 `LC_DYLD_ENVIRONMENT` 为 0 条 | 设备上 python3 解析 `/Applications/MobileSafari.app/MobileSafari` 的 load command |
| `.xpc` 的 `@executable_path/..` 两条是死的 | `dyld-1042.1` `DyldProcessConfig.cpp:2135-2141`；设备上以 `DYLD_PRINT_SEARCHING=1` 直接跑 `com.apple.WebKit.WebContent`，候选行落在 `.../WebContent.xpc/../systemhook.dylib`，`found:` 落在 `/var/jb/usr/lib/systemhook.dylib` |
| 官方 `systemhook.dylib` 不带这四个变量 | 设备 `/usr/lib/systemhook.dylib` 拷回本机（233520 字节，arm64 + arm64e），用 `verify-systemhook-search-paths.py` 判定，每个切片 6 条失败、共 12 条，退出 1 |
| 设备上的注入失败原文 | 设备 `/var/jb/var/mobile/Library/Preferences/com.websafe.idevice.plist`，字段 `stage`/`matchVia`/`error` |
| 自建 WebKit 的 UUID 与依赖清单 | 设备 `/var/jb/Library/Frameworks/WebKit.framework/WebKit` 头部 6 MiB，`LC_UUID` 与 53 条依赖（51 条 `LC_LOAD_DYLIB`、1 条 `LC_LOAD_WEAK_DYLIB`、1 条 `LC_REEXPORT_DYLIB`）逐条解析 |
| `_WTFSignpostIndirectLoggingEnabled` 存在于自建 JavaScriptCore | 设备 `LC_ALL=C grep -a -c _WTFSignpostIndirectLoggingEnabled /var/jb/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore`，命中 1 |
| WebContent 进程数与可执行文件 | 设备 `ps -Ao pid,ppid,comm` 取样，筛 `com.apple.WebKit.WebContent` 得 13 条（reviewer-k1c 另一次取样 11 条），`comm` 全为 `/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent`，`ppid` 全为 1 |
| `getFrameworkPartialPath` 的归约规则与例外 | `dyld-1042.1`，`DyldProcessConfig.cpp:2007-2016` 注释、`:2017` 实现、`:1872-1897` 两条分支 |
| 自建 WebCore 的依赖与运行时 dylib | 设备 `/var/jb/Library/Frameworks/WebCore.framework/WebCore` 头部 8 MiB，37 条 `LC_LOAD_DYLIB` 中无 `libwebrtc`/`libANGLE`，字符串表含两者绝对路径 |
| `/var/jb/Library/WebKitOverride` 两层布局 | M40 的接口约定；设备已按十一·三建好（7 个文件，2026-11-23 22:25），并见十一·三的 `DYLD_PRINT_SEARCHING` 实测 |
| `libwebrtc`/`libANGLE` 走 library 分支的两个前提 | `dyld-1378`，`Loader.cpp:719` 的 `skipFallbacks` 只屏蔽 fallback 分支、`:850` 的短路要求 `!originalPathIsOverridableInDyldCache` |
| `/var/jb/usr/lib` 与共享缓存同名 | M40 worker 实测 137 ∩ 197；本机只读核对 `liblzma.5.dylib`、`libmrc.dylib` 存在且 `/usr/lib` 下无同名文件 |
## 十一、另一半：让 systemhook 设置搜索路径

第九节之前回答「dyld 肯不肯用磁盘副本」，那是 `dyldhook` 的补丁。这一节补上接着的一半：**要让 dyld 有目录可找，得由 `systemhook` 把搜索路径交给被拉起的进程**。第五节把它记为缺口，本节把它补上。交付物在同目录：`0001-systemhook-set-search-paths.patch`、`verify-systemhook-search-paths.py`、`test-verify-systemhook-search-paths.py`，以及 `logic-harness/run.py`。

结论先写：**两个补丁都装上才有效，任一半单独上线时行为与现在一致。** 依据在十一·五。

### 十一·一 改了哪几行

补丁只动 `BaseBin/systemhook/src/common/common.c`（Dopamine tag `3.0.13`），`+111 −1`。行号按打完补丁后的文件给出，括号里是官方原行号。

| 行 | 内容 |
| --- | --- |
| `:153-157`（新增） | 静态函数 `envbuf_variable_matches(envp, name, wanted)`：取到值且与 `wanted` 完全相等才算就位 |
| `:160-172`（新增） | 常量 `JB_SEARCH_PATH_COUNT` 与两个结构体 `jbSearchPathVariable`、`jbSearchPathState` |
| `:177-191`（新增） | `jbSearchPathStateFor`：开关关闭时直接返回初始状态，否则逐个比对得出 `present[]` 与两个汇总量 |
| `:194-200`（新增） | `jbSearchPathSet`：开关关闭时直接返回，否则写入尚未就位的变量 |
| `:204-210`（新增） | `jbSearchPathUnset`：开关关闭时直接返回，否则撤掉已就位的变量 |
| `:216-217` | 函数头注释新增第 5 条 |
| `:262-280` | 两条 `JBROOT_PATH`、表 `searchPathVariables`（四个变量各配一个目录） |
| `:282-295` | 读 `DisableJBFrameworkPath`，得到 `enableSearchPath`，再求 `searchPathState`（`JBROOT_PATH` 为 `NULL` 时 `enableSearchPath` 为假） |
| `:417-418`（官方 `:316`） | 「环境已经正确，直接透传」的快路径条件 |
| `:440`（官方 `DYLD_INSERT_LIBRARIES` 写在 `:333`） | 调用 `jbSearchPathSet` |
| `:472`（官方 unset `_SafeMode` 在 `:363`） | 调用 `jbSearchPathUnset` |

四个变量与各自的值：

| 变量 | 值 | 成员放法 |
| --- | --- | --- |
| `DYLD_FRAMEWORK_PATH` | `JBROOT_PATH("/Library/WebKitOverride")` | `<名字>.framework/<同名叶子>` |
| `__XPC_DYLD_FRAMEWORK_PATH` | 同上 | 同上 |
| `DYLD_LIBRARY_PATH` | `JBROOT_PATH("/Library/WebKitOverride/usr/lib")` | 裸文件名 |
| `__XPC_DYLD_LIBRARY_PATH` | 同上 | 同上 |

`JBROOT_PATH` 在 `libjailbreak/src/jbroot.h:38` 展开成 `__jbroot_convert_path`，读 `get_jbroot()`；`systemhook/src/main.c:27` 把它实现成返回 `JB_RootPath`，该值由 `initializer()`（`main.c:355` 起）在任何 spawn hook 装上之前填好，所以调用时是有效指针。

任一条 `JBROOT_PATH` 为 `NULL` 时 `enableSearchPath` 为假（`:286`），`jbSearchPathStateFor` 在 `:180` 直接返回初始状态，两个循环在 `:196` 与 `:206` 各自直接返回，快路径退回官方条件。`NULL` 判定发生在任何 `envbuf_getenv`、`strcmp`、`envbuf_setenv` 之前，所以 `NULL` 不会到达任何一个读取它内容的位置。


### 十一·二 为什么四个变量都要设，且两个目录都必须是专用的

两个 dylib 的 install name 不在 `/usr/lib/` 下，而在 WebCore 的嵌套目录里。设备上从文件本身取到的字符串（`grep -a -o` 直接读文件内容，`strings` 在这台机器上没有装）：

```
/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libwebrtc.dylib
/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libANGLE-shared.dylib
```

**dyld 拿哪个变量拼候选，由 install name 的形状决定。** `forEachPathVariant`（`dyld-1042.1` 的 `dyld/DyldProcessConfig.cpp:1868`，`dyld-1378` 的 `:2376`）先调 `getFrameworkPartialPath`：

- 返回非空时，把返回值拼到 `DYLD_FRAMEWORK_PATH` 的每个目录后（`dyld-1042.1` 的 `:1872-1885`）；
- 返回 `nullptr` 时走 else 分支，用 `getLibraryLeafName` 取 install name 的最后一个路径分量，只把这一分量拼到 `DYLD_LIBRARY_PATH` 的每个目录后（`:1886-1899`）。

`getFrameworkPartialPath`（`dyld-1042.1` 的 `:2017`，`dyld-1378` 的 `:2599`，两个 tag 的函数体逐字相同）要求 `.framework/` 前那一段的名字与 install name 的最后一个分量相等（`:2033` 的 `strcmp(framework, &leaf[1]) == 0`）。`WebCore` 与 `libwebrtc.dylib` 不相等，函数一路走到 `:2047` 的 `return nullptr`。这里 `.framework/` 前那一段是 `WebCore`，`Frameworks` 是叶子名的父目录，不参与这个比较。

我把这个函数按 `dyld-1042.1` 的源码逐字移植成 C，编译后跑了五位输入：

```
/System/Library/Frameworks/WebKit.framework/WebKit                              -> WebKit.framework/WebKit
/System/Library/PrivateFrameworks/WebCore.framework/WebCore                     -> WebCore.framework/WebCore
/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libwebrtc.dylib  -> (nullptr)
/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libANGLE-shared.dylib -> (nullptr)
/usr/lib/libobjc.A.dylib                                                        -> (nullptr)
```

前两行说明 `<名字>.framework/<同名叶子>` 这种形状由 framework 路径服务；第三、四行的结果是 `nullptr`，这两个 dylib 因此归 library 路径服务，而 library 路径只拼裸叶子名，所以 `libwebrtc.dylib` 与 `libANGLE-shared.dylib` 要找到就得直接放在 library 目录的最上层，不能放进 `WebCore.framework/Frameworks/` 子目录：放在子目录里，framework 分支不认，library 分支又只看最上层，两条路都找不到。

**两个目录都必须专用，因为搜索路径上的每个名字都会成为每个被 spawn 进程的候选。** 设备实测：

- `/var/jb/usr/lib` 下有 137 个 `.dylib`，共享缓存文件里能读出 197 个 `/usr/lib/*.dylib`；两边叶子名求交集命中两个：`liblzma.5.dylib`（190560 字节，2024-06-11）与 `libmrc.dylib`（150928 字节，2024-11-08，第三方 2024 年 11 月装入）。
- 共享的 `/var/jb/Library/Frameworks` 里已有 AltList、CydiaSubstrate 两个 framework，还有我们自己的 `JavaScriptCore.framework`、`WebCore.framework`、`WebGPU.framework`、`WebKit.framework`、`WebKitLegacy.framework` 与两个可执行文件 `adattributiond`、`webpushd`。

M39 的 `isOverridablePath` 生效后，任何进程加载 `liblzma.5.dylib` 或 `libmrc.dylib` 都会命中 jbroot 那份磁盘副本，替换掉缓存里的系统版本。把 library 路径指向 `/var/jb/Library/WebKitOverride/usr/lib`，候选集合就收窄到我们放进去的那两个文件；framework 路径指向 `/var/jb/Library/WebKitOverride` 同理，只暴露需要覆盖的五个 framework。

`/var/jb/Library/WebKitOverride` 在当前设备上不存在（`ls` 报 `No such file or directory`），需要使用者按十一·三建立。

### 十一·三 专用目录的布局

两个目录，都建在 `/var/jb/Library/WebKitOverride` 下面：

```
/var/jb/Library/WebKitOverride/                 <- DYLD_FRAMEWORK_PATH
    WebKit.framework/WebKit
    WebCore.framework/WebCore
    JavaScriptCore.framework/JavaScriptCore
    WebKitLegacy.framework/WebKitLegacy
    WebGPU.framework/WebGPU
    usr/lib/                                    <- DYLD_LIBRARY_PATH
        libwebrtc.dylib
        libANGLE-shared.dylib
```

**`usr/lib/` 下面放裸文件名，不能再套 `WebCore.framework/Frameworks/`。** framework 目录里那五个保持 `<名字>.framework/<同名叶子>` 这一层，因为 `getFrameworkPartialPath`（`dyld-1042.1` 的 `dyld/DyldProcessConfig.cpp:2017`，`dyld-1378` 的 `:2599`）先找 `.framework/`，再要求 framework 名与叶子名相等：

```cpp
if ( strcmp(framework, &leaf[1]) == 0 ) {
    return frameworkStart;
}
```

只有相等时才返回可拼到搜索目录后的相对路径。把 `WebKit.framework/WebKit` 平铺成 `/var/jb/Library/WebKitOverride/WebKit` 不会命中。

`usr/lib/` 下面反过来：那两个 dylib 的 install name 是 `.../WebCore.framework/Frameworks/<leaf>`，`getFrameworkPartialPath` 对它返回 `nullptr`（依据与实测见十一·二），dyld 改走 library 分支，用 `getLibraryLeafName`（`dyld-1042.1` 的 `:2051`）取出 install name 最后一个 `/` 之后的部分，只把这部分拼到 `DYLD_LIBRARY_PATH` 的目录后。所以 `libwebrtc.dylib` 要落在 `/var/jb/Library/WebKitOverride/usr/lib/libwebrtc.dylib`，`libANGLE-shared.dylib` 同理。放进 `WebKitOverride/WebCore.framework/Frameworks/` 则两条分支都不认：framework 分支要求 shape 匹配，library 分支只看 library 目录的最上层。

**这两个文件是弱链接依赖，缺失不会让加载中止。** 它们是 `WebCore` 与 `WebKit` 各自 load command 数组里的普通依赖项，只是标记为 weak，不是运行时 `dlopen` 打开的。设备上用 python3 解析 load command 得到：

| 镜像 | `LC_LOAD_DYLIB` | `LC_LOAD_WEAK_DYLIB` | `LC_REEXPORT_DYLIB` | `LC_LAZY_LOAD_DYLIB` |
| --- | --- | --- | --- | --- |
| `WebCore.framework/WebCore` | 37 | 12（含 `libwebrtc.dylib`、`libANGLE-shared.dylib`） | 0 | 0 |
| `WebKit.framework/WebKit` | 51 | 1（`libwebrtc.dylib`） | 1（`WebKitLegacy`） | 0 |

dyld 侧的两处源码对应：`JustInTimeLoader.cpp:460` 设 `depOptions.canBeMissing = isWeak`，`Loader.cpp:793-795` 在镜像找不到且 `options.canBeMissing` 为真时执行 `diag.clearError()`。所以缺这两个文件时，`WebCore` 仍然加载成功。

缺了它们不会崩溃，但会留下覆盖不完整的问题：新的 `WebCore` 是按自建那两份的符号表编译的，缓存里那两份如果缺符号，绑定结果就不一致。放进 `usr/lib/` 是为了让覆盖完整，不是为了「不放就加载失败」。

当前设备上这两个文件在 `/var/jb/usr/lib/`（`libwebrtc.dylib` 16182352 字节，`libANGLE-shared.dylib` 6801440 字节）。要让覆盖生效，得把这两个文件放进新目录，原位置不必保留。

**布局一共 7 个文件，不是 8 个。** 5 个 framework 二进制加 2 条 dylib。`WebKit.framework/Frameworks/` 在设备上是空目录，`WebCore.framework/Frameworks/` 不存在，没有第 8 个文件需要摆。

**本仓提供的脚本。** 三个脚本在 `scripts/`，都不含构建逻辑，只做目录与文件的增删查：

| 脚本 | 一句用法 |
| --- | --- |
| `scripts/install-webkit-override.sh` | `sudo sh install-webkit-override.sh`，建目录、从 `/var/jb/Library/Frameworks` 与 `/var/jb/usr/lib` 复制 7 个文件，逐个校验 arm64e |
| `scripts/check-webkit-override.sh` | `sh check-webkit-override.sh`，只读，打印目录是否存在与 7 个文件各自的字节数、mtime、Mach-O 架构 |
| `scripts/uninstall-webkit-override.sh` | `sudo sh uninstall-webkit-override.sh`，只删 `/var/jb/Library/WebKitOverride` 这一个目录 |

安装脚本幂等，判定依据是文件内容而不是字节数：内容与源逐字节相同的目标打印 `unchanged` 并跳过，文件不存在、尺寸不同、内容不同三种情况一律重新复制。所以重复执行不改写任何文件，也不会产生 `WebKitOverride/WebKitOverride` 这种嵌套（发现这种嵌套时脚本直接报错退出，不替你删）。它只复制，不移动、不删除源文件，也不触发用户空间重启。校验失败时打印是哪几个文件、为什么不合格，并以 1 退出。

复制那一段只有两种行，各以 `copied` 与 `unchanged` 开头。下面这两行的格式取自本机夹具的实际输出，路径缩短成设备上的形式：

```
  copied     /var/jb/Library/WebKitOverride/WebKit.framework/WebKit (50758752 bytes)
  unchanged  /var/jb/Library/WebKitOverride/WebCore.framework/WebCore (kept, same content as source; source mtime 2026-11-24 03:51:47, copy mtime 2026-11-24 03:51:47, 93319152 bytes)
```

`copied` 行给出刚复制的字节数。`unchanged` 行写明 `kept`，并列出源与副本两个 mtime，看到这行就知道这份副本是沿用的、这次没有被重写：脚本没有写目标文件，目标的 inode 与 mtime 在重跑前后都一样。两个 mtime 相同时，副本就是这次之前从同一个文件复制来的，`cp -p` 保留了源的时间戳。副本 mtime 与源不同时，说明源文件在复制之后被重新写过（内容恰好一致），副本没有跟着刷新，这也是 `unchanged` 而不是 `copied` 的原因。

**不能只比字节数。** 只比字节数时，源文件被同尺寸的新构建覆盖后，脚本仍打印 `unchanged`，`WebKitOverride` 里留着上一版的字节。这几种构建都容易落在相同字节数上：重新签名过的二进制、arm64 换成 arm64e 的 thin Mach-O、只改了加载命令的重新链接。后果是 dyld 继续搜索旧副本，而 `verify_layout` 只校验 arm64e，这种状态会被判成功。设备上现装的 7 个文件是 50758752、93319152、38192080、4652576、3188528、16182352、6801440 字节，新构建撞上同一个字节数并不罕见。

**M49 runbook 第四阶段那句「重跑一次安装脚本再看」的依据就是这里。** `webkit-install-runbook.md` 要求 `dpkg -i` 之后重跑安装脚本，并在哈希核对出现 `DIFF` 时写「重跑一次安装脚本再看」。这句成立的前提是内容比对：`dpkg -i` 换上新的源文件后，即使新文件与旧副本字节数相同，脚本也会判定内容不同并重新复制，所以重跑一定让副本跟上源，不会再次打印 `unchanged`。内容本来就相同的时候脚本才打印 `unchanged`，那时哈希核对本来就是 `SAME`，不需要重跑。

本机夹具实测（`JBROOT` 指向 scratch 目录，7 个源都是 4096 字节的 thin arm64e 桩）：首次安装 7 行 `copied`；内容不变重跑 7 行 `unchanged`，目标 inode 与 mtime 前后不变；把 `WebKit` 源换成同尺寸不同内容后重跑，只有它一行 `copied`、其余 6 行 `unchanged`，复核目标内容与源一致。把 `WebKit` 源换成设备上的 50758752 字节、只改中间一个字节，同样判为刷新。

`cmp` 的路径和 `python3` 一样按顺序找：先 `/var/jb/usr/bin/cmp`，再 `/usr/bin/cmp`，最后 PATH。两处都不存在时脚本在写任何文件之前退出并报 `cmp not found`，不会退回「每次都复制」或「只比字节数」。启动摘要里会打印实际用到的 `cmp` 路径。

脚本共 322 行，`dash -n scripts/install-webkit-override.sh` 通过（无输出，退出 0），没有 `[[`、`local`、`declare` 或数组赋值。

回滚就是删那一个目录：`uninstall-webkit-override.sh` 只 `rm -rf /var/jb/Library/WebKitOverride`，`/var/jb/Library/Frameworks` 与 `/var/jb/usr/lib` 下的原文件一个不碰。目录不存在时它报 `already absent` 并以 0 退出。

安装脚本需要 root（`/var/jb/Library` 是 `root:wheel 775`），检查脚本不需要：安装脚本把两层目录设成 755、7 个文件设成 644，所以 `mobile` 能读到。

`/var/mobile` 下的三个脚本是修前版本，**执行前必须按本仓 `scripts/` 重新拷一遍**。设备上 2026-11-24 02:25 那份的字节数是 `check-webkit-override.sh` 5594、`install-webkit-override.sh` 7734、`uninstall-webkit-override.sh` 1790；本仓当前版本是 7656、16648、2668。旧 `install` 的 `create_layout` 没有符号链接护栏，遇上符号链接目录会写穿到 override 之外；它逐个 `mkdir -p` 且目标都加了引号，所以路径含空格时不会拆分。识别旧版还可以看校验提示文字：旧版写 `eight target files`，当前版本写 `seven`；只比字节数的那版 `unchanged` 行只有路径与字节数，当前版本的 `unchanged` 行带 `kept` 与两个 mtime。已按旧脚本建好的目录内容与当前版本相容（都是纯复制），不需要回滚重装，只换脚本即可。**只比字节数的旧版必须换掉**：新构建与旧副本同尺寸时它会打印 `unchanged`，把旧字节留在 `WebKitOverride` 里。

`install-webkit-override.sh` 的历史里有一处与上面无关的独立缺陷：`82f0fc7` 把目录列表改成未加引号的 `${directories}` 循环，`JBROOT` 含空格时会按词拆开并在 override 之外建树；`55b0c51` 已修（IFS 收窄到单换行）。设备旧副本早于 `82f0fc7`，没有这个问题。

**装完怎么确认目录真的进了搜索路径。** `/var/jb/Library/WebKitOverride` 建成后，用一个必然加载别的库的进程直接看候选行：

```sh
DYLD_PRINT_SEARCHING=1 \
DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride \
DYLD_LIBRARY_PATH=/var/jb/Library/WebKitOverride/usr/lib \
  /var/jb/usr/bin/ls /nonexistent-wko
```

设备实测输出里出现：

```
possible path(DYLD_FRAMEWORK/LIBRARY_PATH): "/var/jb/Library/WebKitOverride/usr/lib/systemhook.dylib"
possible path(DYLD_FRAMEWORK/LIBRARY_PATH): "/var/jb/Library/WebKitOverride/usr/lib/libiosexec.1.dylib"
```

有候选行，说明目录确实被 dyld 拿去拼路径了。

同一次输出里还有一条反证：`CoreFoundation.framework` 只有两行候选，没有 `WebKitOverride` 那一路：

```
possible path(original path on disk): "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
possible path(original path): "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
found: dylib-from-cache: (0x0008) "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
```

这是 M39 未安装时的表现：`isOverridablePath` 返回假，`Loader.cpp:565` 把磁盘候选直接短路掉，所以 `DYLD_LIBRARY_PATH` 里有目录也不产生候选行。装上 M39 之后，同一位置应多出 `DYLD_FRAMEWORK/LIBRARY_PATH` 那两行。这条是「两半缺一不可」在真机上的直接证据，不是只靠源码推导。

### 十一·四 已存在的同名变量怎么处理

这是任务点名要求写清的一处判断。`envbuf_setenv` 本身是「存在就替换、不存在就追加」，不会让一条变量在 envp 里出现两份。真正要避免的是**每一代子进程都重新走一遍重建**：父进程把变量交给子进程，子进程若无条件再调 `envbuf_setenv`，每次都重建整个缓冲，快路径永远走不到。

补丁仿照官方 `existingLibraryInserts`（官方 `:186`）的取值方式，先用 `envbuf_getenv` 读出现值，由 `jbSearchPathStateFor`（`:177-191`）的循环得出 `present[]` 与两个汇总量。`envbuf_variable_matches`（`:153-157`）实质只有两行——先要求 `envbuf_getenv` 取到值，再要求它与目标值完全相等；**值不同也算未就位**，所以别处设过别的 `DYLD_LIBRARY_PATH`（包括指向 `/var/jb/usr/lib` 的旧值）会被改成我们的值，不会误判成「已经有了」。

三处用到它：

1. **快路径（`:417-418`）**：四个都就位才允许 `shouldInsertJBEnv` 一侧原样透传 envp；`shouldInsertJBEnv` 为假时要求一个都不在。第一代进程通常不满足，走重建分支；它拉起的子进程继承这四个变量，第二代起命中快路径。
2. **设置（`jbSearchPathSet`，`:194-200`，调用点 `:440`）**：只设未就位的那几个，已就位的不重写。
3. **清除（`jbSearchPathUnset`，`:204-210`，调用点 `:472`）**：`shouldInsertJBEnv` 为假时撤掉它们，但只撤「值等于我们写的那个」的项，别人设的别的值不动（官方 unset `_SafeMode` 是无条件删，这里没有照抄）。

这套判断在 Linux 上验证过：`dopamine-basebin/logic-harness/run.py` 把补丁里**实际的代码块**从打过补丁的 `common.c` 中抽出来编译，链接官方 `envbuf.c` 原样编译出的目标文件，44 项断言全过（32 项行为断言，12 项源码配对断言）：

```
python3 dopamine-basebin/logic-harness/run.py /tmp/k2-final/Dopamine-3.0.13
```

行为断言覆盖这些组：

- **状态判定**：空环境、只有 `DYLD_INSERT_LIBRARIES`、四个全在、只有 framework 那两个、library 指向 `/var/jb/usr/lib` 的旧值、第三方设的别的值。
- **设置**：空环境写入四个；已有 framework 两个时补写 library 两个；四个都在时不动；第三方值被替换成我们的值；旧共享目录值被替换成专用目录。
- **清除**：四个都是我们的值时全删；`DYLD_INSERT_LIBRARIES` 保留；第三方值不删；只撤已就位的那些。
- **开关关闭**（`enabled=false`）：设置循环在空环境上不写任何变量且环境仍为空；清除循环保留继承来的四个值；`jbSearchPathStateFor` 不做任何比对，`present[]` 全假。
- **`JBROOT_PATH` 为 `NULL`**：两个循环都不动环境，前后一致。

关键的四条：只有 framework 那两个就位时，library 那两个仍会被写入（不会因为「已有一半」就整体跳过）；`/var/jb/usr/lib` 这种旧值被视为不匹配，因而会被改成专用目录的值；开关关闭时两个循环各自在入口返回，是「原样不碰」而不是把变量 unset 掉；`JBROOT_PATH` 返回 `NULL` 时同样两个循环都不执行，快路径与未打补丁时一致。

`NULL` 判定在循环之前：`enableSearchPath` 在 `:286` 由两条 `JBROOT_PATH` 的结果决定，`:180` 与两个循环入口的 `:196`、`:206` 都以它为门槛。所以 `envbuf_getenv`、`strcmp`、`envbuf_setenv` 都不会收到空指针——`envbuf_setenv` 对值做 `strlen`，收到 `NULL` 会直接段错误。这一条由行为断言 `null root, both loops: environment unchanged` 固定。

12 项源码配对断言读 `common.c` 的两条 `JBROOT_PATH` 与 `searchPathVariables` 数组，检查四个变量名各自绑定到哪个指针，以及脚本自己那张表是否与之相同。它是补 P2 指出的一个缺口：行为断言跑的是 harness 里的表，补丁若把某个变量的值换成另一个目录，行为断言仍然全绿。实测把 `DYLD_LIBRARY_PATH` 的值改成 `jbFrameworkPath` 后，这一项报 `FAIL: common.c binds DYLD_LIBRARY_PATH to jbLibraryPath`、退出 1。

### 十一·五 与 dyldhook 那一半缺一不可

分工：**systemhook（本节）**决定「dyld 有没有目录可找」；**dyldhook（第九节之前）**决定「dyld 找到之后肯不肯用」。

dyld 会不会读这些变量，取决于 AMFI 给出的标志位。Dopamine 生成 `gen/dyld` 时已把 `getAMFI` 改成常量 `0xff`（`BaseBin/libjailbreak/src/basebin_gen.m:45-62`），bit 1 `AMFI_DYLD_OUTPUT_ALLOW_PATH_VARS` 为真，`PathOverrides` 的构造会遍历 envp（`dyld-1042.1` 的 `dyld/DyldProcessConfig.cpp:1410-1416`），`DYLD_LIBRARY_PATH` 与 `DYLD_FRAMEWORK_PATH` 分别在 `:1576` 与 `:1577` 被接受，`forEachPathVariant` 在 `:1876-1885` 与 `:1890-1898` 用它们拼候选。

**本机实测（只读）**：设备 `/usr/lib/dyld` 的 `LC_UUID` 为 `444F5041-332E-302E-3133-00A13F9FB6C3`，即 `DOPA3.0.13`；`llvm-nm` 在 `0x1ceac` 找到 `__ZN5dyld413ProcessConfig8Security7getAMFIERKNS0_7ProcessERNS_15SyscallDelegateE`，反汇编是 `d2801fe0 mov x0, #0xff` 加 `d65f03c0 ret`。随后直接在设备上确认变量被解析：

```
DYLD_PRINT_SEARCHING=1 DYLD_FRAMEWORK_PATH=/tmp/k2probe/fw DYLD_LIBRARY_PATH=/tmp/k2probe/lib \
  /var/jb/usr/bin/ls /nonexistent-k2
```

输出出现

```
dyld[45414]:   possible path(DYLD_FRAMEWORK/LIBRARY_PATH): "/tmp/k2probe/lib/libiosexec.1.dylib"
```

说明 bit 1 置起、路径变量被展开成候选，且没有出现 `Note: DYLD_*_PATH env vars disabled by AMFI`。

**bit 8 未置位，这正是 M39 不可省的原因。** `0xff` 覆盖 bit 0 到 bit 7；bit 8 `AMFI_DYLD_OUTPUT_ALLOW_DEVELOPMENT_VARS` 不在其中。本机 `dyld-1041.5` 的 `isOverridablePath` 只看 `this->development` 与 `strcmp /usr/lib/system/libdispatch.dylib`（第九节用反汇编核过），较新的 dyld 还多一道 `allowAnyOverrides`，两者在 bit 8 为假时结论一致：**没有 dyldhook 的 hook，设了变量也不会让磁盘副本顶替缓存。**

### 十一·六 单独上线任何一半会怎样

**只上线 systemhook 这一半。** dyld 读到四个变量并拼出候选（十一·五已实测这条解析链），但 `Loader.cpp:558` 的 `originalPathIsOverridableInDyldCache` 为假，`:565` 与 `:623` 短路，磁盘副本不被采用。加载的仍是缓存里的系统 WebKit 与那两个 dylib。行为与现在**完全一致**，只多几次失败的 `stat()`。

**只上线 dyldhook 那一半。** `isOverridablePath` 返回真，但没有进程的环境里带这四个变量，`forEachPathVariant` 里两个 override 字段都是空，没有目录可拼。行为同样不变。

**两半同时上线。** 目录存在且 `/var/jb/Library/WebKitOverride/WebKit.framework/WebKit` 与 `/var/jb/Library/WebKitOverride/usr/lib/libwebrtc.dylib` 都存在时，`Loader.cpp:712-725` 的 `possiblePathOverridesCache` 分支生效，加载磁盘那一份。

真机对照（设备上目录已按十一·三建好、M39 尚未安装）：带 `DYLD_FRAMEWORK_PATH` 与 `DYLD_LIBRARY_PATH` 跑 `/var/jb/usr/bin/ls`，`libiosexec.1.dylib` 与 `systemhook.dylib` 出现 `possible path(DYLD_FRAMEWORK/LIBRARY_PATH)` 候选行，说明路径变量这一半在工作；同一进程的 `CoreFoundation.framework` 只有 `possible path(original path on disk)` 与 `possible path(original path)` 两条，`found: dylib-from-cache`，没有 `DYLD_FRAMEWORK/LIBRARY_PATH` 候选行，说明缓存项未被磁盘副本顶替——正是 `Loader.cpp:565` 短路的表现。两相对照，缺 M39 那一半时候选不产生、加载仍走缓存，与本节第一段的推导一致。

**这段推导的适用范围只到「dyld 的判定被改对了」，不能推广到「平台签名进程会把自建 WebKit 换进来」。** 上面那个对照用的 `/var/jb/usr/bin/ls` 是越狱签名二进制。平台签名进程上有一组实测（塔台 2026-11-26 02:27–02:34 CST，设备 `mobile@192.168.2.136`），结论与本节推导的方向相反：把 `DYLD_FRAMEWORK_PATH` 与 `DYLD_PRINT_LIBRARIES=1` 直接交给 `/Applications/MobileSafari.app/MobileSafari`，dyld 打印里 `/var/jb` 那份 `WebKit` 确实出现过（UUID `7E97B496-DB02-3E46-9799-C4BDEC869E8E`），但活进程的 `lldb -o "image list"` 里该 UUID 命中 **0** 次，`WebKit.framework/WebKit` 仍解析到 `/System`（镜像 #51，UUID `743EAFB4-D052-3C44-9307-9246B559B7C0`），`WebCore` 同样在 `/System`（#416）。也就是那份磁盘镜像被映射过又被卸掉，活进程镜像表里只剩 16.1 的系统副本。

**这组读数取自 `gen/dyld` 判定 (b) 为 `1 0 0 1`、两个 override hook 都不在的窗口。** `02:27` 在 `01:03:43` 之后，那时 `gen/dyld` 是 974016 字节、两个 override hook 都不在。十一·三已经写明该状态下 `Loader.cpp:565` 会把磁盘候选直接短路，所以这组读数不能把「平台签名进程不接受这个变量」与「hook 不在」分开：两个原因在这个状态下给出同一个结果。

**所以「两半同时上线就加载磁盘那一份」在平台签名进程上还没有定论，既不能说成立，也不能说从未出现。** `gen/dyld` 判定 (b) 为 `1 1 1 1` 的窗口（`23:53:11`–`01:03:43`）内有一条记录：`2026-11-25T16:28:27Z`（`00:28:27` CST）那份通报里，`MobileSafari` 的 `WebKit` 是镜像 #47、路径在 `/var/jb`。`1 0 0 1` 窗口内 `02:27` 那次没有采纳磁盘副本。两次不在同一个 hook 状态下，也没有任何一次被同状态下的重复测量复现，旧读数未被取到第二次。`/var/jb/usr/bin/ls` 那一组读数证明的是 dyld 的候选枚举与缓存短路判定按预期工作，它不能替代平台签名进程上的读数。

这条差别对第十二节的判据直接相关：十二·八那条路径读数必须取在平台签名进程上（`MobileSafari` 或 Chrome），取在越狱签名二进制上会得到一个与交付目标无关的「成功」。本节把这条边界记录在案，成因没有定位，M126 的范围不含它。

两半的回滚手段不同：这一半可以运行时停用（十一·八），那一半要换回旧 `basebin.tar` 并触发一次用户空间重启（第八节）；后者走的是同一条会让设备宕机的安装命令，见文首的警告段。

### 十一·七 四个变量各服务哪条路径，以及为什么还要保留构建期那一对

进程分两类，覆盖手段不同。

**app 进程只认环境变量。** `/Applications/MobileSafari.app/MobileSafari` 的 `LC_DYLD_ENVIRONMENT` 是 0 条，只导入 `MobileSafariUI`、`Foundation`、`libobjc.A.dylib`、`libSystem.B.dylib`。这类进程没有自己的搜索路径声明，dyld 只能从环境里拿到目录，所以四个变量是它们唯一的来源。

**「送进去就能生效」在两个 hook 状态下各有一条方向相反的读数，两条都没复现。** 平台签名的 app 进程上有一组实测（塔台 2026-11-26 02:27–02:34 CST）：直接把 `DYLD_FRAMEWORK_PATH` 交给 `MobileSafari`，dyld 的打印里确实出现过 `/var/jb` 那份 `WebKit`（UUID `7E97B496-DB02-3E46-9799-C4BDEC869E8E`），但活进程的 `lldb -o "image list"` 里该 UUID 命中 0 次，`WebKit.framework/WebKit` 与 `WebCore.framework/WebCore` 仍分别落在 `/System` 的 #51（UUID `743EAFB4-D052-3C44-9307-9246B559B7C0`）与 #416。这组读数取自 `gen/dyld` 判定 (b) `1 0 0 1`、两个 override hook 都不在的窗口，而该状态下 `Loader.cpp:565` 会把磁盘候选直接短路（十一·三），因此它不能单独说明平台签名进程拒收这个变量。

另一条记录方向相反，在 `1 1 1 1` 窗口内：`2026-11-25T16:28:27Z`（`00:28:27` CST）那份通报里，exec 时裸设 `DYLD_FRAMEWORK_PATH` 与 `DYLD_LIBRARY_PATH` 之后，`MobileSafari` 的 `JavaScriptCore` #34、`WebKit` #47、`WebKitLegacy` #48、`libwebrtc` #412、`WebCore` #419、`libANGLE-shared` #420、`WebGPU` #421 全部在 `/var/jb`。那次两条变量是同时设的，所以它分不开 framework 与 library 两侧各自的贡献，也没有被取到第二次。两次读数不在同一个 hook 状态下，都没有被同状态下的重复测量复现，所以四个变量只能算「唯一的候选来源」，能不能变成「已经可用的手段」至今没有定论。本节把这条记录在案，成因没有定位，M126 的范围不含它。

**`.xpc` 服务进程由自身的 load command 覆盖。** 设备上五个 `.xpc`（`com.apple.WebKit.GPU`、`Networking`、`WebContent`、`WebContent.CaptivePortal`、`WebContent.Development`）各带 4 条 `LC_DYLD_ENVIRONMENT`。下面这段是当时设备二进制的读数，后两条已被本仓改动过取值：

```
DYLD_FRAMEWORK_PATH=@executable_path/..
DYLD_LIBRARY_PATH=@executable_path/..
DYLD_FRAMEWORK_PATH=/var/jb/Library/Frameworks
DYLD_LIBRARY_PATH=/var/jb/usr/lib
```

这 4 条是链接期写进二进制的，不是事后注入：全仓没有 `install_name_tool -add_rpath`，也没有 `insert_dylib`。前两条来自上游 `BaseXPCService.xcconfig:70-71`（Xcode 低于 15.3 时改由 `:68` 提供；相对级数由 `:79`→`:81`→`:85` 给出，见 `docs/ios16-override-path-alignment.md` 第二节），后两条来自本仓 `patches/ios18-public-sdk-xpc-main.patch` 的 `WK_ROOTLESS_FRAMEWORKS_LDFLAGS_YES`（展开成两条 `-Wl,-dyld_env`）。**该变量现在的取值**是同文件第 22 行的 `DYLD_FRAMEWORK_PATH=$(WK_ROOTLESS_FRAMEWORKS_ROOT):/var/jb/Library/Frameworks` 与 `DYLD_LIBRARY_PATH=$(WK_ROOTLESS_FRAMEWORKS_ROOT)/usr/lib:/var/jb/usr/lib`，`WK_ROOTLESS_FRAMEWORKS_ROOT` 在同文件第 16 行等于 `/var/jb/Library/WebKitOverride`。改动的理由与新取值下的候选顺序写在 `docs/ios16-override-path-alignment.md`。

**前两条是死的。** `DyldProcessConfig.cpp:2135-2141` 把 `@executable_path` 相对 `mainExecutablePath` 展开。WebContent 的 `mainExecutablePath` 是

```
.../WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent
```

于是 `@executable_path/..` 指向 `.../XPCServices/com.apple.WebKit.WebContent.xpc/..`，也就是 `.../XPCServices/`。按搜索结果拼出来的候选是

```
.../com.apple.WebKit.WebContent.xpc/../systemhook.dylib
.../com.apple.WebKit.WebContent.xpc/../WebKit.framework/WebKit
```

两者都不存在：`XPCServices/` 下只有 `.xpc` 包，没有 `systemhook.dylib`，也没有 `WebKit.framework`。设备上直接跑该 `.xpc` 并置 `DYLD_PRINT_SEARCHING=1` 能看到这两条候选确实被打印出来，而加载最终走的是别的路径：`find path "/usr/lib/systemhook.dylib"` 的候选里有 `.../WebContent.xpc/../systemhook.dylib` 与 `/var/jb/usr/lib/systemhook.dylib` 两条，`found:` 落在后者。所以 `.xpc` 真正依靠的是后两条绝对路径。前两条不改写：它们来自上游 xcconfig，删掉会让上游行为偏离。

**M40 与内嵌那对叠加时是什么关系。** 不是「内嵌那对不够用」，而是「内嵌那对不可关闭，M40 可关闭」：内嵌变量要重新链接才能去掉，M40 有 `DisableJBFrameworkPath` 运行期开关（十一·八）。两者现在指向同一组目录：内嵌那条也是 `/var/jb/Library/WebKitOverride` 在首位（见 `docs/ios16-override-path-alignment.md`），所以 M40 开着还是关着，`.xpc` 解析到的都是覆盖目录里那一份。M40 对 `.xpc` 因此不再是「双保险」式的第二来源，而是逐字重复了内嵌那条；保留它的理由是 app 进程只能靠它，而 app 进程没有 `LC_DYLD_ENVIRONMENT`。`WebKitOverride` 目录不存在时两条来源的候选都 `stat` 失败，dyld 落回内嵌那对的第二个目录也就是 `/var/jb/Library/Frameworks`，行为与只装 deb 时相同。

**新增风险：内嵌 library 列表里的 `/var/jb/usr/lib` 那一项不受 M40 开关控制。** 改动后内嵌的 `DYLD_LIBRARY_PATH` 是 `$(WK_ROOTLESS_FRAMEWORKS_ROOT)/usr/lib:/var/jb/usr/lib`，覆盖目录在前、`/var/jb/usr/lib` 在后，两者都进每个 `.xpc` 进程的 library 搜索路径。`/var/jb/usr/lib` 下有 157 个条目（其中 137 个 `.dylib`）。M39 的 `isOverridablePath` 生效后，与共享缓存重名的 `liblzma.5.dylib`（190560 字节）与 `libmrc.dylib`（150928 字节）会在这类进程里被 jbroot 的磁盘副本替换，替换对象是与 WebKit 无关的系统库：覆盖目录里没有这两个文件，所以候选会落到后备的 `/var/jb/usr/lib` 上。十一·二 把 M40 的 library 路径挪到 `/var/jb/Library/WebKitOverride/usr/lib` 正是为了避开这件事，而内嵌那条躲不开，因为它只能靠重新链接去掉。本 mission 不改它：删掉 `WK_ROOTLESS_FRAMEWORKS_LDFLAGS_YES` 会让 `.xpc` 完全押在 `__XPC_DYLD_FRAMEWORK_PATH` 的转交行为上（见下），而那个行为尚未验证。

裸名与 `__XPC_` 版本两两成对，因为 dyld 对两者的归约逻辑完全相同，区别只在 dyld 从哪个变量读到目录。

**`__XPC_` 前缀在设备上的具体转交位置没有定位到。** 查过的三处都没有这个字符串：`/usr/libexec/xpcproxy` 的字符串表、`/sbin/launchd`、以及共享缓存（能搜到 3 处 `__XPC_` 字面量，但没有 `__XPC_DYLD_FRAMEWORK_PATH` 这个完整字符串）。`xpcproxy` 与 `libxpc` 的源码不在 `apple-oss-distributions` 的公开仓库里（`libxpc` 仓库 404，`launchd` 仓库只有 `support/launchproxy.c`）。

所以「`xpcproxy` 只透传 `__XPC_` 版本」这句话是按 Lessica 分支的既有实现推断的，不是本机验证过的结论。保留内嵌那一对正是为了不依赖它：`.xpc` 读自己的 load command，不需要任何人转发。四个变量仍然都设，任何一条单独失效都不影响覆盖。

另外一条与 M39 交叉的事实：`systemhook/src/main.c:218-222` 的 `tweaksDisabledPathSuffixes` 把 `/usr/libexec/xpcproxy` 排除在 **tweak 注入**之外（即不给它塞 `TweakLoader`），这不影响 `spawn_exec_hook_common` 设置别的环境变量。所以不能指望 `DYLD_INSERT_LIBRARIES` 顺带把路径带给 WebContent。

**2026-12-04 实测：`launchd` 主动丢弃裸名 `DYLD_*`，这条链在 system 域上根本不通。**

三次读数，都在 `sudo` 下对 system 域执行，`launchctl setenv` 全部返回 0：

```
$ launchctl setenv WSTEST_PROBE_A hello123   ; launchctl getenv WSTEST_PROBE_A      -> hello123
$ launchctl setenv __XPC_DYLD_FRAMEWORK_PATH /var/jb/Library/Frameworks \
  ; launchctl getenv __XPC_DYLD_FRAMEWORK_PATH                                     -> /var/jb/Library/Frameworks
$ launchctl setenv DYLD_FRAMEWORK_PATH /var/jb/Library/Frameworks \
  ; launchctl getenv DYLD_FRAMEWORK_PATH                                           -> (空)
```

第三行不是权限问题：同一命令里 `WSTEST_PROBE_A` 能读回。`DYLD_XTEST` 也读回空，`WSTEST_DYLD` 能读回，所以过滤条件是**名字以 `DYLD_` 开头**，不是「名字里含 DYLD」。这条规则同时解释了进程 environ 的形状：Safari 的 `envp` 里只有 `__XPC_DYLD_FRAMEWORK_PATH`，没有 `DYLD_FRAMEWORK_PATH`，而 dyld 只读后者。

`/usr/libexec/xpcproxy`（96032 字节）里 `__XPC_`、`DYLD_FRAMEWORK_PATH`、`DYLD_LIBRARY_PATH`、`__XPC_DYLD` 四个字符串的 `count` 全是 **0**。这个二进制不可能把 `__XPC_DYLD_FRAMEWORK_PATH` 去掉前缀转交成 `DYLD_FRAMEWORK_PATH`，所以那个字段在本设备上是一个无人读取的死值。

**因此 `.xpc` 的内嵌 `LC_DYLD_ENVIRONMENT` 仍然是 helper 唯一的到达路径**（十一·七 上一段说的「保留内嵌那一对正是为了不依赖它」得到实测支持，理由从「未验证」变成「已否证」）。app 进程没有 `LC_DYLD_ENVIRONMENT`，它只剩 `systemhook` 的 `posix_spawn` hook 这一条；而 `launchd` 自己拉起 app 时的 `posix_spawn` 在 `launchdhook.dylib` 里，不在 `systemhook` 里。

`launchdhook.dylib`（312848 字节，pid 1 的 `DYLD_INSERT_LIBRARIES` 指向它）里 `DYLD_FRAMEWORK_PATH`、`DYLD_LIBRARY_PATH`、`__XPC_DYLD_FRAMEWORK_PATH`、`WebKitOverride`、`/var/jb/Library/Frameworks` 五个字符串的 `count` 全是 0，`setenv` 16 处、`posix_spawn` 46 处。它当前不写任何搜索路径，是「app 进程拿不到 `DYLD_FRAMEWORK_PATH`」的最后一环。

**一条被排除的替代路径。** 用 `DYLD_INSERT_LIBRARIES=/var/jb/Library/Frameworks/WebKit.framework/WebKit` 直接启动 Safari，18.3 的 WebKit 确实在 index 3 加载（UUID `476D03CD`），但主可执行文件的绝对路径依赖仍在 index 52 加载系统 16.1（UUID `743EAFB4`），两份共存并打印 `Class ... is implemented in both` 警告。插入一个同 install name 的镜像不会替代绝对路径依赖，这条路只增加一份镜像，不换引擎。

### 十一·八 开关与回退

任务给了二选一：编译期开关，或只在文档里写 `git revert`。**选了运行期开关**：这一半的故障模式是「某类进程加载到不该加载的 framework」，运行时开关是改一个文件即停，`git revert` 加重建与用户空间重启是以分钟计的动作。

开关是 `config.plist` 里的一个布尔键，`systemhook` 每次 spawn 读一次（`jbuserconfig_get_value`，官方 `:99-119`，按 mtime 缓存解析结果）：

```sh
# 停用（文件不存在时先建）
/var/jb/usr/bin/python3 -c "
import plistlib, os
p = '/var/jb/basebin/config.plist'
d = plistlib.load(open(p, 'rb')) if os.path.exists(p) else {}
d['DisableJBFrameworkPath'] = True
plistlib.dump(d, open(p, 'wb'))
"
# 恢复
/var/jb/usr/bin/python3 -c "
import plistlib, os
p = '/var/jb/basebin/config.plist'
d = plistlib.load(open(p, 'rb')) if os.path.exists(p) else {}
d.pop('DisableJBFrameworkPath', None)
plistlib.dump(d, open(p, 'wb'))
"
```

设备上没有 `plutil`，所以这里用 `python3` 的 `plistlib`。两个方向都已在本机核对过写出的 XML 能被读回。

键不存在、文件不可读、或值不是布尔真时一律视为启用。写入 `true` 后 `enableSearchPath` 为假，`jbSearchPathStateFor`（`:177-191`）在入口 `:180` 直接返回初始状态（`present[]` 全假、`allPresent = true`、`anyPresent = false`），两个循环在各自入口 `:196` 与 `:206` 直接返回。效果是：

- 设置循环与清除循环都不执行，四个变量一个不写、一个不删，环境原样透传；
- 快路径的两项条件取到 `allPresent = true`、`anyPresent = false`，于是 `:417-418` 化简成官方 `:316` 的原式：`(shouldInsertJBEnv && JBEnvAlreadyInsertedCount == 1) || (!shouldInsertJBEnv && JBEnvAlreadyInsertedCount == 0 && !hasSafeModeVariable)`。
- 四个变量也不参与任何比对，所以一个「本来就在环境里、值也对」的项不会被误认成我们的。

也就是关掉之后 `common.c` 的行为与未打补丁时逐条相同，不是「大概一样」。这一条由 harness 的四项固定：`set, switch off, empty env: no variable written`、`set, switch off, empty env: environment still empty`、`unset, switch off: all four inherited values kept`、`switch off, nothing set: fast path exactly as stock`。

「原样不碰」而不是「unset 掉」是要点：开关关闭时若还把四个变量 unset，等于替用户改环境；补丁的目标是回到未打补丁的行为，那时这四个变量根本不被提起。

没有用 `#ifdef`，因为那需要重新构建才能在设备上验证开关本身，而运行期开关可以在装好的机器上直接试。

### 十一·九 上线后怎么确认

`DYLD_PRINT_SEARCHING` 可用（bit 4 已置位，设备实测有效）：

```
DYLD_PRINT_SEARCHING=1 /var/jb/usr/bin/ls /nonexistent-k2
```

出现哪一条取决于该进程要加载哪些镜像。`/var/jb/usr/bin/ls` 依赖 `libiosexec.1.dylib`，它的 install name 是 `/usr/lib/libiosexec.1.dylib`，归约同样失败，所以 `ls` 打印的是 library 那条候选（设备实测输出为 `possible path(DYLD_FRAMEWORK/LIBRARY_PATH): "/tmp/k2probe/lib/libiosexec.1.dylib"`，目录换成本节的专用目录即可）。要看 framework 那条候选，用真的加载 `WebKit.framework` 的 app 进程，例如 Safari；要看 `libwebrtc.dylib` 那条，用 `WebContent` 或 `com.apple.WebKit.Networking`。有候选行说明 systemhook 把目录交给了 dyld 且 dyld 采纳；若后面还跟着 `found: dylib-from-disk-to-override-cache: "..."`，说明 M39 那一半也在起作用。缺 systemhook 这一半时候选行不出现；缺 dyldhook 那一半时候选行出现但不被采用——两种情况可以直接区分。

**在 `.xpc` 上看候选行时要先分清来源。** 这类进程自身带 4 条 `LC_DYLD_ENVIRONMENT`（十一·七），所以即使 M40 关闭也有候选行。**改动前**两侧目录不同：内嵌那对给出 `/var/jb/Library/Frameworks/...` 与 `/var/jb/usr/lib/...`，M40 给出 `/var/jb/Library/WebKitOverride/...`，靠候选路径落在哪个目录就能区分 M40 是否生效。改动后 `patches/ios18-public-sdk-xpc-main.patch:22` 把覆盖目录放进内嵌那一对：framework 列表变成覆盖目录在前、`/var/jb/Library/Frameworks` 在后，library 列表变成覆盖目录 `/usr/lib` 在前、`/var/jb/usr/lib` 在后。两个来源因此都指向覆盖目录，「候选路径落在哪个目录」不再能区分 M40，开着还是关着 `.xpc` 都解析到覆盖目录里那一份。

剩下的判别只能靠计数，而计数只在**覆盖目录里没有的镜像**上有效。以 `/usr/lib/systemhook.dylib` 为例（覆盖目录只放 `libwebrtc.dylib` 与 `libANGLE-shared.dylib` 两个 dylib，见 `install-webkit-override.sh:80` 的 `LIBRARY_NAMES`）：进程环境列表带着覆盖目录时，候选依次是 `<override>/usr/lib/systemhook.dylib`（来自环境，落空）、`<override>/usr/lib/systemhook.dylib`（来自加载命令，落空）、`/var/jb/usr/lib/systemhook.dylib`（命中），覆盖目录出现两次；列表为空时只有加载命令那一次，覆盖目录出现一次。

**这个计数必须在由 launchd 拉起、真的走 `xpcproxy` 的 helper 上取。** 不需要注入变量的读法是 `launchctl print pid/<helper_pid>` 的 `environment` 段落，但它只回答两个问题里的一个：**它回答「helper 的进程环境列表里有没有覆盖目录」**，出现 `DYLD_FRAMEWORK_PATH => <overlay>` 说明这个列表带着覆盖目录，dyld 会先枚举它；**这个段落不存在时它一个字都没答**，不能读成「列表为空」——2026-11-26T01:20:01+0800 在本设备上 `launchctl print pid/684`（Chrome）全文没有 `environment` 这个键，而 pid 1103（MobileSafari）有该键、四行、只有 `PATH`、`CFFIXED_USER_HOME`、`HOME`、`TMPDIR`，同一 pid 的 `envp` 却有 10 条，所以这个段落是域级列表而不是进程的 `envp`，两者都不等于「进程带不带这四个名字」。要判后者用 `scripts/inspect-process-env.py --check <pid>` 读 `sysctl(KERN_PROCARGS2)`，写法与三种误读见 `../../webkit-install-runbook.md` 的「设备排查：读进程环境变量」一节。那个正向读数正是上面的顺序论证要的输入，也是这个计数要问的前提。**它不回答「`__XPC_` 转交是否存在」**：同一个观测值有两个来源，一是 `xpcproxy` 去掉前缀后交给服务进程（`docs/ios16-override-path-alignment.md:95` 列的未验证项），二是 `systemhook` 在 `posix_spawn`／`execve` 上直接写裸名（下一句引的那张表），而后者本身也是未验证项——`launchd → xpcproxy → service` 这条链上的 spawn 是否经过那个 hook（`:153`）。`docs/ios16-all-18.3-xpc-endpoint-audit.md` 附录 A 那个 pid `69370` 的读数是后一种情形：Safari 是 app 进程，按 `:187` 没有 `LC_DYLD_ENVIRONMENT`，这些路径只可能来自 `systemhook`。所以不能拿这个观测值宣布 `__XPC_` 转交已验证。要把 `__XPC_` 单独隔离出来，需要一个独立于 `systemhook` 的写入源，本仓没有：`DisableJBFrameworkPath` 置真时 `systemhook` 四个变量一个都不写（`0001-systemhook-set-search-paths.patch:55-70`），它同时撤掉了 `__XPC_` 的唯一写入者，不是「关掉裸名、留下前缀」的对照。候选行计数是同一问题的第二种问法，而本仓没有记录「不重启就给 launchd 拉起的 helper 注入 `DYLD_PRINT_SEARCHING`」的可用方法：设备上有 `launchctl setenv`，但它对 XPC 服务是否生效未验证，所以那一路只在能注入时才用。不能直接执行 `.xpc`：直接执行绕过 `xpcproxy`，读数改由另一条与被测机制无关的性质决定——启动它的 shell 若经 systemhook 的 `spawn_exec_hook_common` 派生，systemhook 直接给这个 `.xpc` 塞进 `DYLD_LIBRARY_PATH`（`0001-systemhook-set-search-paths.patch:100-104` 的表），进程环境列表非空，计数恒为 2，是「列表非空」的假阳性；若 shell 不经 systemhook，计数恒为 1，是「列表为空」的假阴性。这两种取值都以改动后的内嵌列表为前提（列表首位是覆盖目录）；改动前的内嵌列表只有 deb 目录与 `/var/jb/usr/lib`，所以直接执行时若 shell 不经 systemhook，覆盖目录的候选一个都没有，计数是 0；若经 systemhook，计数是 1，且那一次全部来自环境。`:704` 记录的那次读数正属改动前的前一种情形：它写明是「直接跑该 `.xpc`」，`systemhook.dylib` 的候选只有 `.../WebContent.xpc/../systemhook.dylib` 与 `/var/jb/usr/lib/systemhook.dylib` 两条，没有任何覆盖目录下的候选。所以它只能证明这个探针形状可用（候选行确实被打印、`found:` 落在 `/var/jb/usr/lib/systemhook.dylib`），不能替代那个列表空不空的判定。那个判定的取法见 `docs/ios16-override-path-alignment.md` 第六节第 3 项。

对覆盖目录**确实承载**的镜像不能这样数，也就是本 mission 的五个 framework 与那两个 dylib。dyld 在第一条命中处就置 `stop = true` 终止搜索（`Loader.cpp:737-740`），而进程环境那条列表先枚举（`DyldProcessConfig.cpp:1876-1877` 的 `forEachInColonList(_frameworkPathOverridesEnv, _frameworkPathOverridesExeLC, …)`、`:1696` 的 `{ list1, list2 }` 顺序）。所以进程环境列表带着覆盖目录时第一条候选就命中并停下，加载命令那条永远不会被枚举；列表为空时只有加载命令那条，命中并停下。两种情形都只打印一次，无法区分。所以对被承载镜像，那个列表空不空不能靠候选行计数判断，只能拿一个覆盖目录不承载的镜像做对照。设备上直接跑 `com.apple.WebKit.WebContent` 置 `DYLD_PRINT_SEARCHING=1` 得到 36 条 `possible path(DYLD_FRAMEWORK/LIBRARY_PATH)` 候选行，这是改动前二进制的读数，改动后的二进制约需重新构建才能产生新的读数。

app 进程本身没有 `LC_DYLD_ENVIRONMENT`，所以对它们「候选行出现与否」才是 M40 是否生效的判据。

`typeName` 对 framework 与 library 两类变量返回同一个字符串 `DYLD_FRAMEWORK/LIBRARY_PATH`，所以打印行本身看不出是哪一个变量供的目录。**改动前**两侧目录不同，可以从候选路径落在哪个目录反推；改动后两个来源都指向覆盖目录，反推失效，只剩候选行出现的次数可用，且只对覆盖目录不承载的镜像有效（见上一段）。

GUI 进程的 stderr 不在终端里，用 `DYLD_PRINT_TO_FILE=/var/mobile/searching.log` 收；`WebContent` 的日志落在系统日志里，用 `Console.app` 取。

### 十一·十 交付物与验证

| 文件 | 作用 |
| --- | --- |
| `dopamine-basebin/0001-systemhook-set-search-paths.patch` | 唯一源码改动，只动 `common.c`，`+111 −1` |
| `dopamine-basebin/verify-systemhook-search-paths.py` | 对构建出的 `systemhook.dylib` 做静态断言 |
| `dopamine-basebin/test-verify-systemhook-search-paths.py` | 上面脚本自身的回归测试，32 个用例（其中 6 个是 `--kind launchdhook`） |
| `dopamine-basebin/macho_fixture.py` | 两个测试套件共用的 Mach-O fixture 编码器，避免两份实现漂移 |
| `dopamine-basebin/logic-harness/run.py` | 把补丁里的静态函数抽出来编译运行，44 项断言（32 行为 + 12 源码配对） |

验证脚本自己解析 Mach-O 的 `__cstring`，只用 `python3`，不需要 LLVM、Xcode 或越狱设备。字符串按 NUL 切分后做精确匹配，不是子串匹配——`DYLD_FRAMEWORK_PATH` 是 `__XPC_DYLD_FRAMEWORK_PATH` 的子串，子串匹配会在「裸名变量的那条 hunk 丢了」时仍然通过，这个洞是测试自己抓出来的。

对每个架构切片断言五件事：四个变量名都在；两个目录字符串都在（`/Library/WebKitOverride` 与 `/Library/WebKitOverride/usr/lib`）；`/Library/Frameworks`、`/usr/lib` 及它们的 `/var/jb` 形式都没有作为整条目出现（负向断言，见下）；`DYLD_INSERT_LIBRARIES` 仍在（丢了它等于弄坏 Dopamine 的注入）；文件本身是 Mach-O。

这一节说的是本节交付的 `systemhook.dylib`，即 `--kind systemhook`，它的禁止集是四个根。`--kind launchdhook` 的禁止集少一个 `/usr/lib`，共三个根，原因见十二·二那段。

**这一层不检查「哪个变量配哪个目录」。** 真实产物里四个变量名排在 `__cstring` 的一段、两个目录串排在另一段，中间没有配对关系：补丁把目录存成 `{name, value}` 数组，而 value 字段是运行期的 `jbFrameworkPath`、`jbLibraryPath` 两个指针，目录字面量本身是别处的 `JBROOT_PATH` 实参。所以静态脚本能证明「四个名字在、两个专用目录在、四个共享根不在」，不能证明名字与目录的对应关系，配对要回到写配对的地方查。`logic-harness/run.py` 的 12 项配对断言读 `common.c` 里的两条 `JBROOT_PATH` 与 `searchPathVariables` 数组，检查每个变量名绑定到哪个指针，并核对脚本自己那张表是否相同。实测把 `DYLD_LIBRARY_PATH` 的值改成 `jbFrameworkPath` 后，这一项报 `FAIL: common.c binds DYLD_LIBRARY_PATH to jbLibraryPath`、退出 1。

`llvm-nm` 存在时才额外查未定义符号：`systemhook/Makefile` 没有 `CHECK_SELF_CONTAINED`（该规则只在 `dyldhook/Makefile:12`），所以未定义符号属正常，默认只报数量，给 `--baseline <原版 dylib>` 时才比对有没有新增。

本 mission 实际跑过：

```
git apply --check 0001-systemhook-set-search-paths.patch             # 对 tag 3.0.13 pristine 源码树，通过
python3 test-verify-systemhook-search-paths.py                        # 32/32 通过
python3 verify-systemhook-search-paths.py <真实编译的四变量 Mach-O>    # 通过（/tmp/k2-macho/new4.dylib，arm64）
python3 verify-systemhook-search-paths.py <官方 systemhook.dylib>     # 每个切片 6 条失败，共 12 条，退出 1
python3 logic-harness/run.py <Dopamine tree>                          # 44/44 通过
cc t.c -o t && ./t                                                    # getFrameworkPartialPath 移植，五位输入结果见十一·二
```

官方 `systemhook.dylib` 那条用的是设备上 `/usr/lib/systemhook.dylib`（233520 字节，arm64 与 arm64e 两个切片）原样拷回来的文件，不是合成的 fixture：每个切片 6 条断言失败（四个变量名 + 两个目录），两切片共 12 条，退出 1。

`logic-harness/run.py` 用的不是仿写：它按标记从打过补丁的 `common.c` 里截出 `envbuf_variable_matches` 到三个静态函数这一整段原样编译（`helpers.inc`），链接官方 `envbuf.c` 原样编译出的目标文件，编译选项 `-std=gnu11 -Wall -Wextra -Werror`。所以跑的是补丁里的实际代码，不是重新实现。

harness 确实能抓到缺陷，用四个变异版本验证过（临时副本，未落盘）：

| 变异 | 结果 |
| --- | --- |
| `jbSearchPathSet` 去掉 `enabled` 门槛 | 2 项失败 |
| 恢复旧形状（关闭开关仍做比对） | 3 项失败 |
| 两者叠加 | 5 项失败 |
| 旧 unset 缺陷（门槛去掉且比对常跑） | 5 项失败，含 `unset, switch off: all four inherited values kept` |

**未执行**：完整的 `gmake -C BaseBin`（需要 macOS 与 iPhoneOS SDK）与 `jbctl update basebin`（后者会替换 `launchdhook.dylib` 并让设备宕机，见文首警告段）。所以「**打过本补丁**构建出的 `systemhook.dylib` 带着这四个字符串」没有在真实产物上跑过。本 mission 用四件事替代：脚本对真实编译出的 Mach-O 判定正确，脚本对设备上取回的真实官方 dylib 判失败，补丁行为由 25 个静态用例固定，以及由 44 项逻辑与配对断言固定。


**负向断言补的是 reviewer-k2c 指出的一个洞。** 先前只有正向检查（`EXPECTED_DIRS` 里的两个目录在不在），一个把两个专用目录与 `/Library/Frameworks`、`/usr/lib` 一起塞进去的 Mach-O 会照样通过、退出 0。现在每个切片另查一条 `names no shared search root`：四个共享根作为**整条目**出现即失败。这里是 `--kind systemhook` 的禁止集，也就是本节交付的那个 dylib；`--kind launchdhook` 的禁止集只有三条，`/usr/lib` 被豁免，原因见十二·二那段。用整条目匹配而不是子串，是因为真实 `__cstring` 里有 `/usr/lib/systemhook.dylib` 这类合法文件路径（官方 dylib 的 29 条绝对路径里就有），子串匹配会误报。回归用例里两条都固定了：塞共享根必须退出 1，塞 `/usr/lib/systemhook.dylib` 必须退出 0。

## 十二、把三个补丁成员装进 basebin tar：核对、安装、回滚、成功判据

第十一节交付了让 `systemhook` 与 `launchdhook` 写四个搜索路径变量的源码改动。要让它上设备，还差一次 `jbctl update basebin`，而那次更新用的 tar 必须是**设备的 tar 加上补丁成员**，不是 CI 的整包 tar。本节给出一份这样的 tar 的逐字节核对、安装步骤、回滚步骤与成功判据。

**本 mission 没有执行任何安装动作，但这份 tar 已经被装过一次，并且失败了。** 两个陈述都要写清楚，因为它们不是同一件事：

- **本 mission 只读**：全部读数在本机对三份 tar 做，没有向设备写入任何文件，没有跑 `jbctl`，没有触发重启。
- **这份 tar 在别的 mission 里被执行过**：M127 于 2026-11-26 00:50:43 对同一个文件 `/var/mobile/Documents/bb/basebin-lh.tar` 跑过 `jbctl update basebin`，其后 00:51:11 起连续五次内核 panic（`00:51:11` 一次 `initproc exited -- exit reason namespace 2 subcode 0x5`，随后 `00:56:21`、`00:56:58`、`00:58:58`、`01:00:37` 四次 `pmap_mark_page_as_ppl_page_internal: page still has mappings`），用户手动重新越狱才恢复。经过写在 M127 的 `docs/ios16-launchdhook-basebin-install-panic.md`，**该文件只存在于内层分支 `feat/y2-inner-record-the-launchdhook-panic-outcome`，尚未合入 `main`**；本节不复述它的全部内容、也不把它的读数当成自己的测量，只把与本 mission 判据直接相关的五个时间点抄在上句里，使这一段不依赖那个分支。 <!-- doc-reference: historical -->

**所以「设备上此刻是出厂 basebin」这个读数不是「没人试过」的证据。** 它是「试过、panic 了、重新越狱把 basebin 整包还原了」的结果。设备当前状态分两半记，出处不同：`gen/dyld` 判定 (b) 为 `1 0 0 1`（只带 Dopamine 原有的两个 hook）照 `AGENTS.md` 五之二「确认 basebin 的两个注入点是否生效」里那两张表——第一张「文件 | 补丁版（`basebin.tar`） | 设备上 | 结论」的 `gen/dyld` 行给 974016 与判定 (b) `1 0 0 1`，第二张「文件 | 字节 | hook token 数 | 判定 (b)」的「设备上的 `gen/dyld` | 974016 | 2 | `1 0 0 1`」行给 token 数。这两处按表头与行文定位，不写行号：行号会随文档增删漂移。`launchdhook` 312848 / `449a9606` 是 M127 那次安装失败后重新越狱复读的读数，`AGENTS.md` 全文不含 `312848` 与 `449a9606`，这条不挂在它上面，本节的十二·七也把这两个值用作回滚基线。

**M127 对这条路线给出的结论是「不安全，不要在这台设备上安装」。** 本节下面记的安装步骤因此**不是待执行的计划**，而是一份历史记录加一份回滚依据：它说明当时装了什么、怎么装、失败后怎么恢复。要再尝试，先解决 M127 那份文档里未解释的 panic 成因，本节不提供再次安装的依据。

**本章的合并裁决，写给合入时解冲突的人。** 本章另有一份较早的快照在内层分支 `feat/m139-inner-union` 上（2026-11-26 05:35，本章 443 行）。它是 M138 联合分支在 `acaa076 Merge M126 round 6` 时把本章整章带进去的第 6 轮版本，此后本分支又改了两轮：第 7 轮在十二·二写明「不引那一行的完整字面量」并把三代断言改写成四代叙述，第 9 轮把 `mislabelled` 补成第三类并给出本 tar 上它为 0 的理由。`git merge-tree --write-tree feat/m139-inner-union HEAD` 退出 1，本章也在冲突文件之列，位置用段名定位——行号按合并输出会变，冲突条数与两侧败露的文件也会变，所以这一段只写判据，不写计数。那条命令今天（内层 tip `3a45f51`）输出 12 行 blob，落在四个文件上，本章是其中之一；解本章时把命令收窄到本章文件，见下面的命令块。

**为什么不写计数：这些数字随两侧任何一个前进就变，而这一段是要被将来那次合并的执行者照着跑的。** 同一组输入用 `git merge-tree` 与用 `git merge-file` 量到的本章冲突条数并不相同，所以「冲突有几条」不是这对提交的稳定属性。稳定的只有三类判据：哪几个文件在冲突、每个文件的三个 stage 各是什么、以及下面那几条按段名定位的取舍决定。

**stage 编号仍要按文件分别看，不能假定三行齐全。** 这一对提交的 merge base 不止一个。`git merge-base feat/m139-inner-union HEAD` 不带 `--all` 只返回其中一个（这里是 `34e6eac`），而那个没有 `docs/ios16-patched-dyld-install-and-verify.md`，看着像「空祖先」；要复现得用 `git merge-base --all` 再看哪几个 `git cat-file -e <base>:<path>` 成功。按这条量到：九个 merge base 里两个含该文件，所以运行手册那一对给出三行 stage 而不是两行。

**运行手册那一侧的归属，判据是对象而不是行数。** 内层 `main` 里没有这个文件，但那一侧（stage 3，`989` 行）不是本分支自写的版本：它是本分支在合并外层 `main` 的 gitlink 那一次带进来的，那个指针就是 `WebKitPlayground` 目录的上一级执行 `git ls-tree main WebKitPlayground` 的输出（在内层仓库里跑这条会静默返回空、退出码仍是 0，所以位置必须对）。union 的合成祖先是 stage 1（`992` 行），union 自己那一侧是 stage 2（`972` 行），本侧是 stage 3（`989` 行）。两侧的增量一律以 stage 2 为基线：本侧相对 stage 2 是 44 增 27 删，外层 `main` 记录的 `991` 行相对 stage 2 是 40 增 21 删。以 stage 1 为基线只是换参照点，同一对端点读作 51 增 54 删与 51 增 52 删，四个数描述的仍是同样三个对象。`991` 到 `989` 之间是 6 增 8 删，牵扯的段不止一处（空行、三处日期措辞、一处两行并一行、以及本章 :989 那段），所以不要用行数差反推是哪一条改动带来的。两个以 stage 2 为基线的读数可以互相核：`972 + 44 - 27 = 989`，`972 + 40 - 21 = 991`，而 `989` 与 `991` 之间正是那 6 增 8 删。解成 union 的 972 行会丢掉这一版相对它的内容。那不属本章裁决范围，按它自己的文档处理。

- **十二·二 的两段都取本分支，但两行理由不同，不能合成一句。**
  - **第一行「乙组 1 条是……」**：union 侧是第 6 轮旧文本，它把明细整行字面量引了。第 7 轮加的「不引那一行的完整字面量」那句、第 9 轮加的把 `mislabelled` 说成第三类的那条，在 union 那份上都没有（两者在 union 版上各命中 0 次，读数与命令见下）。解成它会同时回退第 7 轮与第 9 轮。
  - **第二行「这条读数的取法要固定在……」**：union 侧写的是四代叙述，并在括号里给出四个版次各自的提交号。本分支从第 7 轮起这一行一个提交号都不写，所以仍取本分支。这一行只关系到追溯用的提交号要不要写进正文，不涉及第 9 轮，解成它回退的只是写法。
  - **「把第 3 代断言说成是最终的那一代」是共同祖先的句子，不是 union 侧的。** 全文件范围内，字符串 `最终那代` 在共同祖先那份出现 1 次、在 union 那份出现 0 次；`换过四代` 在 union 那份出现 1 次、在祖先那份出现 0 次。这两组计数在两个文件里都只由「这条读数」那一行贡献，所以按整份文件数与按那一行数读数相同。union 那一行用的是四代叙述，并逐个列出四个版次的提交号，说明它已经把祖先那句三代断言换掉了，不能用祖先那句当「union 侧是第 6 轮旧文本」的证据。
- **十二·六「两处行号的出处」那行**取本分支。union 侧那一行把第七节指到第 268 行，而 union 那份文件第 268 行是一条空的代码围栏，`main.m:211-216` 在它那里首次出现在第 272 行；本分支这一行已改成按行首原文定位，两侧的失效原因相同。
- **十二·九 的两行都要留**。union 侧多出的「运行期 `jbctl trustcache info`」一行是本分支没有的新信息，保留；`verify-basebin-tar.sh` 那一行取本分支的 `(cdhash, hash_type)` 对集合相等写法，union 侧的「双向集合相等」是被第 9 轮取代的旧措辞。

**十二·五 与十二·十 都不需要裁决，但两节的现状不同，不能合成一句。** 十二·五 在三方合并里保留本侧：本侧这一节是 M135 的最终版（`100` 行，标题「把 sha1 换成 cdhash 之后，原来的结论不成立」），union 侧是 `46` 行的旧副本，那一份逐字等于九个共同祖先里 `621a832` 的版本。`git merge-tree` 的合成结果里这一节取本侧，`100` 行与本侧逐字相同，节内没有冲突标记。取 union 会把这一节从 `100` 行退回 `46` 行，丢掉 M135 之后的所有修订；那一退的距离是 56 增 2 删。十二·十 两侧逐字相同（各 `41` 行，`sha256sum` 一致，合成结果也是这一份），不存在「取哪一侧」的问题。

核对这一段的命令与期望读数（用分支名，不写提交号：提交号会随依赖分支前进而过期）：

```sh
cd WebKitPlayground
BASE=$(git merge-base feat/m139-inner-union HEAD)
git merge-tree --write-tree feat/m139-inner-union HEAD | grep -c '^100644.*dopamine-basebin-webkit-override\.md'   # 3，同一个文件的三份 blob
git show "feat/m139-inner-union:docs/dopamine-basebin-webkit-override.md" | grep -c '^### 十二·五 信任缓存：把 sha1'   # 1
git show "$BASE:docs/dopamine-basebin-webkit-override.md" | grep -c '^### 十二·五 信任缓存：`launchdhook`'             # 1
git show "feat/m139-inner-union:docs/dopamine-basebin-webkit-override.md" | sed -n '268p'                # 三个反引号，即那一侧的 :268 落在空围栏上
git show "feat/m139-inner-union:docs/dopamine-basebin-webkit-override.md" | grep -n 'main.m:211-216' | head -1   # 272:…
```

十二·二 那三分条里引到的两组计数，读数如下（同样用分支名定位）：

```sh
U=feat/m139-inner-union
BASE=$(git merge-base "$U" HEAD)
git show "$U:docs/dopamine-basebin-webkit-override.md" | grep -c '不引那一行'          # 0
git show "$U:docs/dopamine-basebin-webkit-override.md" | grep -c '第三类'              # 0
git show "$U:docs/dopamine-basebin-webkit-override.md" | grep -c '最终那代'            # 0
git show "$BASE:docs/dopamine-basebin-webkit-override.md" | grep -c '最终那代'         # 1
git show "$U:docs/dopamine-basebin-webkit-override.md" | grep -c '换过四代'            # 1
git show "$BASE:docs/dopamine-basebin-webkit-override.md" | grep -c '换过四代'         # 0
git show "$U:docs/dopamine-basebin-webkit-override.md" | grep '^\*\*这条读数的取法要固定' | grep -o '`[0-9a-f]\{7\}`' | wc -l   # 4
```

最后一条是本分支与 union 在这一行上的实质差别：同一行用同样的命令在 `HEAD` 上读到 0，因为本分支这一行不写提交号。命令锚了段首的 `**`，所以两侧各只命中一处『这条读数』段落。不锚定的话，本分支这份文件会出现多处命中，全部来自自指——本节那条子项、上面命令块里把它抄进正文的那行命令，以及讲这一段时再提到的同一串字——这类命中数随文档增删而变，所以只用锚定读数；union 与祖先两份正文里没抄 pattern，锚与不锚都只命中 1 处。这一行的两个判别词在共同祖先与 union 上是互斥的——`最终那代` 祖先 1、union 0，`换过四代` 祖先 0、union 1——所以「union 侧把第 3 代说成最终那代」这句话可以直接被那两组读数否掉。

两条标题 pattern 都锚了行首，各命中标题本身一处，说明十二·五 在每一侧各只有一节。**本分支与 union 两侧的标题都是 M135 那版「把 sha1 换成 cdhash 之后，原来的结论不成立」**，旧标题「`launchdhook` 不在 `basebin.tc` 里是预期状态」只留在共同祖先那一份上，所以拿「本分支没有 M135 标题」当「union 的标题是新的」的证据不成立。不锚定的额外命中全部来自本文件里的自指——命令块把它抄进正文、正文又提到同一条 pattern——这类命中数随文档增删而变，所以只用锚定读数判两侧各有几节。十二·十 对这两个标题的命中数是 0，这一点不随自指改变。

十二·五 在本分支与共同祖先之间是改写关系：共同祖先 `34e6eac` 那一节 `15` 行，标题还是旧的；本分支这一节 `100` 行；两者做 `diff` 输出 `115` 行。行数差与标题差都来自本分支的改动。

```sh
BASE=$(git merge-base feat/m139-inner-union HEAD)
git show "$BASE:docs/dopamine-basebin-webkit-override.md" | awk '/^### 十二·五/{f=1} /^### 十二·六/{f=0} f' | wc -l   # 15
git show "HEAD:docs/dopamine-basebin-webkit-override.md"   | awk '/^### 十二·五/{f=1} /^### 十二·六/{f=0} f' | wc -l   # 100
diff <(git show "$BASE:docs/dopamine-basebin-webkit-override.md" | awk '/^### 十二·五/{f=1} /^### 十二·六/{f=0} f') \
     <(git show "HEAD:docs/dopamine-basebin-webkit-override.md"   | awk '/^### 十二·五/{f=1} /^### 十二·六/{f=0} f') | wc -l   # 115；`diff` 单独跑时退出 1，接上 `wc` 后退出码是 `wc` 的
```

本侧带着这一节的改写，合成结果取的是本侧。下面这条确认合成结果里这一节与本侧逐字相同（无输出、退出 0）。上一条 `diff` 的输出只说明两侧存在差异，供解冲突时判断改动来自哪一侧。

```sh
T=$(git merge-tree --write-tree feat/m139-inner-union HEAD | head -1)
diff <(git show "$T:docs/dopamine-basebin-webkit-override.md" | awk '/^### 十二·五/{f=1} /^### 十二·六/{f=0} f') \
     <(git show "HEAD:docs/dopamine-basebin-webkit-override.md" | awk '/^### 十二·五/{f=1} /^### 十二·六/{f=0} f')   # 无输出
```

合并结果里这一节没有冲突标记。九个共同祖先对这一节的分布如下：`621a832` 的十二·五 与 union 侧那 `46` 行逐字相同，`34e6eac` 是 `15` 行的旧标题版，`4da8260` 的第十二章是 launchdhook 那一章，它的十二·五 是「对已经正常的 helper 进程没有影响」，其余六份没有这一节。

**合成祖先（stage 1）里有两个 `## 十二` 章，把两份十二·五 一起数会得到 52 行，这个数不能拿来判断它像哪一侧。** 那个文件带着两套章节编号：`:834` 是 basebin 那一章，`:1234` 是 launchdhook 那一章，两章各有一个 `### 十二·五`。这一对提交的四份文件里只有合成祖先带两个 `## 十二` 章，共同祖先 `34e6eac`、union 与 `HEAD` 各自都只有一章，所以别的读数不会翻倍。本章上一节那条 awk 只看 `^### 十二·五` 与 `^### 十二·六`，遇到第二个同名小节会重新进入区间，于是把两节加起来：basebin 的 `:1014-1059` 是 `46` 行，launchdhook 的 `:1290-1295` 是 `6` 行，合计 `52`。按章限定的读数如下，命令把当前 `## ` 标题记在变量里，只输出标题含「装进 basebin tar」的那一章的小节：

```sh
S1=$(git merge-tree --write-tree feat/m139-inner-union HEAD \
     | awk -F'\t' '$2=="docs/dopamine-basebin-webkit-override.md"{split($1,a," "); if (a[3]==1) print a[2]}')
git cat-file -p "$S1" | awk '/^### 十二·五/{f=1} /^### 十二·六/{f=0} f' | wc -l                                   # 52，两个十二·五 之和
git cat-file -p "$S1" | awk '/^## /{ch=$0} ch ~ /装进 basebin tar/ && /^### 十二·五/{f=1} /^### 十二·六/{f=0} f' | wc -l   # 46，basebin 那一章
git cat-file -p "$S1" | awk '/^## /{ch=$0} ch ~ /送进 app 进程/ && /^### 十二·五/{f=1} /^### 十二·六/{f=0} f' | wc -l      # 6，launchdhook 那一章
```

**限定的那 46 行与 union 侧那 46 行逐字相同**（`sha256sum` 两边都是 `484b9057e05d93a381130e700379fd312d4cb053a6966c2aba1b08ff1bf8368a`），所以对这一节而言，合成祖先的那一份就是 union 的那一份。把这三份按「本侧 / 合成祖先 / union」的顺序单独做一次三方合并，基线那一份与 union 同一份，union 一侧因此没有改动，本侧的改写整段落地、不产生冲突，结果就是本侧那 `100` 行。下面的命令复核这一点（无输出、退出 0）：

```sh
W=$(mktemp -d)
S1=$(git merge-tree --write-tree feat/m139-inner-union HEAD \
     | awk -F'\t' '$2=="docs/dopamine-basebin-webkit-override.md"{split($1,a," "); if (a[3]==1) print a[2]}')
sec() { awk '/^## /{ch=$0} ch ~ /装进 basebin tar/ && /^### 十二·五/{f=1} /^### 十二·六/{f=0} f'; }
git cat-file -p "$S1" | sec > "$W/base.md"
git show "feat/m139-inner-union:docs/dopamine-basebin-webkit-override.md" | sec > "$W/union.md"
git show "HEAD:docs/dopamine-basebin-webkit-override.md" | sec > "$W/mine.md"
git merge-file -p "$W/mine.md" "$W/base.md" "$W/union.md" | diff - "$W/mine.md"   # 无输出
rm -rf "$W"
```

`46` 行那份离开本侧 `100` 行版本的距离是 56 增 2 删，所以解冲突时保住本侧这一节就是保住 M135 之后的全部修订。

### 十二·一 这份 tar 是怎么来的，逐字节核对了什么

三个可能被动到的成员，连同两个基准的读数：

| 成员 | 本 tar | 出厂原版 | 设备 `basebin-hybrid.tar` | 与出厂不同 | 与设备 tar 不同 |
| --- | --- | --- | --- | --- | --- |
| `dyldhook_merge.arm64e.iOS16-17.dylib` | 75952 / `9fb3b9c0e2ae` | 74352 / `1e90c5a38405` | **75952 / `9fb3b9c0e2ae`** | 是 | 否 |
| `launchdhook.dylib` | 330144 / `150270a5f2e6` | 312848 / `449a96068dbc` | 312848 / `449a96068dbc` | 是 | **是** |
| `systemhook.dylib` | 234336 / `d7045cd4850e` | 233520 / `6f16c545abda` | **234336 / `d7045cd4850e`** | 是 | 否 |

**两个基准给出的「换了几个」不同，两个数都要留着，用途也不同：**

- **相对设备的 `basebin-hybrid.tar`，只换了 1 个成员**（`launchdhook.dylib`），其余 26 个逐字节相同。这份设备 tar 里已经是补丁版 `systemhook` 与 `dyldhook`，两个都与 CI 产物逐位相同。
- **相对出厂原版，换了 3 个成员**，其余 24 个逐字节相同。这是「装到一台原版设备上会改动什么」的完整答案。

注意设备 tar 的这两项与「设备上当前状态」是两回事：设备 `/var/jb/basebin` 下 22 个文件与 `Dopamine.app/basebin.tar` 逐位相同，即文件系统上是出厂状态。`basebin-hybrid.tar` 是留在 `/var/mobile/Documents/bb/` 的**一份 tar**，它的内容不等于已装的字节。

所以「本 tar 只补了 `launchdhook` 这一处」只对**当前这台设备**成立。对别的设备、或对本设备回滚之后再装，要用 3 个成员那一列。

三个替换件全部来自 CI 产物，与 CI 产物逐位相同（`launchdhook.dylib` 的 sha256 与 CI 那份相同，都是 `150270a5f2e6…`）。替换后与两个基准的成员列表都完全相同：27 个文件名逐一比对，无增无减。

三份 tar 的身份，在本机实测：

| tar | 字节 | sha256 |
| --- | --- | --- |
| 本 tar | 6103040 | `d5bd3ef3e0b281e12016dd76a0ddc01b353f0d9b591db0c2f14f3b5a5d08bd60` |
| 设备 tar（`basebin-hybrid.tar`） | 6092800 | `e06c9aa2c2d1c06ce2ce9517ca429f5024f142d58e782bc9cb49f2eeb3618f25` |
| 出厂 tar（本机副本 `artifacts/basebin/hybrid/orig.tar`） | 6082560 | `52607d787d01efa34a28815cd522b20b05e7e3d648fe94432171abcac3c9e828` |

第三行是本机的一份副本。设备上那份 `/var/mobile/Documents/bb/device-basebin-orig.tar` 的**字节内容本轮没有测过**，只按现有记录标为 6082560 字节。它与 `Dopamine.app/basebin.tar` 是否逐位相同也只在尺寸一级确认（两者都是 6082560），没有逐位比对。回滚前应先按十二·六那段 `python3` 核对设备上那份的实际 sha256，再决定用哪一份。

**核对方法**：解包后对每个成员算 sha256 再逐一比对，不按文件名或尺寸判断。三份 tar 的 27 个成员文件名列表互相同构，所以「有几个不同」是确定值，不是估计。

### 十二·二 这份 tar 通不过仓库自己的六个名字的 gate，原因与可接受范围

**事实先写**：本 tar 在 `dopamine-basebin/verify-basebin-tar.sh` 上退出 1。输出里 `^FAIL` 开头的行共 **8** 行，由 **7 条具体断言**加 **1 条汇总行**（`shipped dyldhook dylibs violate verify-dyldhook-merge.sh`）组成。7 条具体断言分成两组：6 条落在 `verify-dyldhook-merge.sh` 那一组（六个 dyldhook dylib 的两个 hook），1 条落在 `basebin.tc` 与所带切片的 **`(cdhash, hash_type)` 对集合相等**检查上。

甲组 6 条逐条是：

| 失败的断言 | 涉及成员 |
| --- | --- |
| 缺少 `isOverridablePath` hook | `dyldhook_merge.arm64.iOS16-17.dylib` |
| 缺少 `isAlwaysOverridablePath` hook | `dyldhook_merge.arm64.iOS16-17.dylib` |
| 缺少 `isOverridablePath` hook | `dyldhook_merge.arm64e.iOS18+.dylib` |
| 缺少 `isAlwaysOverridablePath` hook | `dyldhook_merge.arm64e.iOS18+.dylib` |
| 缺少 `isOverridablePath` hook | `dyldhook_merge.arm64.iOS18+.dylib` |
| 缺少 `isAlwaysOverridablePath` hook | `dyldhook_merge.arm64.iOS18+.dylib` |

乙组 1 条是 `basebin.tc and the members this tar ships disagree; jbctl would upload the wrong trustcache`。它的明细按三类偏离分别计数：本 tar 上是**4 个未覆盖切片、4 条孤儿记录**，另有 `mislabelled` 一项为 **0**，共检查 16 个成员、文件里 28 条记录。

这一节的正文不引那一行的完整字面量。`mislabelled` 是 M125 的 `4da8260` 给这条断言追加的第三类检查，此后每加一项都会让那一行变长；引字面量等于把文档钉在一个会移动的快照上，M126 前两轮已经因为钉快照错过两次。所以这里给的是各项的**计数与含义**，不是原文整行。

这条断言比甲组强，也比「覆盖性检查」强：`verify-basebin-trustcache.py` 的 docstring 写明比较是 **`(cdhash, hash_type)` 对的集合相等**，三类偏离各自单独报一行——本 tar 有切片但表里没记录、表里有记录但没有切片产生它、以及 cdhash 对而标签错。前两类都不是无害的，「一条任何切片都不产生的记录是内核永远不会算出的 cdhash」。第三类（`mislabelled`）由 M125 的 `4da8260` 加入，理由是 `trustcache_file_build_from_path` 把那个标签字节直接拷进上传的文件，所以标签也要对上。本 tar 命中前两类，第三类为 0：

- **4 个未覆盖切片。** `launchdhook` 的 `f68f9da3…`、`6f362b32…` 与 `systemhook` 的 `14d05a3f…`、`d468b1fb…`，都是这两个文件各自两个切片的 `0x1000`（SHA-256）备用 CodeDirectory。脚本对每个切片只取一个 cdhash，有 `0x1000` 时优先取它，因为上游 `basebin.tc` 对双 CodeDirectory 的切片正是只留 `0x1000` 那一对。这四个值不在 stock 那 28 条里。
- **4 条孤儿记录。** `0e59e398…`、`a7438ed3…`、`d3c4e949…`、`dd3f99c4…` 在 `basebin.tc` 里，却不对应本 tar 任何切片——它们是**原版** `launchdhook` 与 `systemhook` 的 `0x0` cdhash。这正是「成员被替换、`basebin.tc` 仍是 stock 版」的直接特征，也是单向覆盖检查抓不到的那一半。
- **`mislabelled` 为 0。** 这一项查的是「cdhash 对、标签错」，本 tar 没有这种记录：4 条孤儿记录在 `basebin.tc` 里的标签都是 `2`（SHA-256），而这 4 个 cdhash 各自来自一个声明 SHA-256 的 CodeDirectory，标签与来源一致，所以它们只归入「孤儿」一类。`0x0` 在这里指槽位号（主 CodeDirectory 槽），不是指 SHA-1；原版那两个成员的两个切片都只带 SHA-256 的 CodeDirectory。这一项为 0 不表示检查没跑，表示三类里本 tar 只落在前两类。

这两个文件的 `0x0`（SHA-1）cdhash 是 `fe83a746…`、`6e8952fb…`、`8d580b85…`、`bd93fa08…`，它们同样不在那 28 条里，但**不进入上面任何一组的计数**：一个双 CodeDirectory 切片在信任缓存里只占一个槽位，脚本对每个切片只产出一个 cdhash，所以未覆盖数是 4 而不是 8。这四个 `0x0` 值只在「如果按 SHA-1 槽位算」的意义上存在，见十二·十那张按 `hashType` 逐槽位列的表。

乙组与甲组问的不是同一件事。甲组说六个 dyldhook dylib 里只有一个打过补丁；乙组说本 tar 换上去的两个该进信任缓存的成员没有被覆盖，而 `basebin.tc` 还留着它们原版的记录。`dyldhook_merge.*` 六个成员不在这条断言的范围内：`BaseBin/Makefile:100` 说明它们不走 basebin 信任缓存，`verify-basebin-trustcache.py` 的 `is_trustcached_member` 对 `dyldhook_merge.` 前缀直接豁免。所以这里不能说「换上去的三个成员一个都没被 `basebin.tc` 覆盖」——该进表的是 `launchdhook` 与 `systemhook` 两个，`dyldhook_merge.arm64e.iOS16-17.dylib` 不在其列。事实是这三个成员里，两个该进表的都没被覆盖。

`jbctl update basebin` 先上传 `basebin.tc` 再拷成员（`BaseBin/launchdhook/src/update.m:32-39`），所以这条断言的措辞就是「上传的信任缓存与本 tar 实际带的二进制不匹配」。孤儿记录那一半让这个错配更具体：传上去的表里还留着两个成员原版的 cdhash。

这条失败与十二·五那段「把 sha1 换成 cdhash 之后，原来的结论不成立」可以同时成立，两处不矛盾：十二·五论证的是「不在表里不足以让二进制加载失败」，据此说明它不构成 panic 的充分原因；乙组断言的是「上传的信任缓存必须与本 tar 带的二进制一致」，是一条完整性要求。前者回答「为什么还能跑」，后者回答「这份 tar 是否自洽」。`basebin.tc` 的结构与逐切片 cdhash 见十二·五与十二·十，本节不重复。

**这条读数的取法要固定在一个会随合入而稳定的对象上，不挂在某个提交号上。** 本节的读数取自 **M125 合入后的 `dopamine-basebin/verify-basebin-tar.sh`**（连同它调用的 `verify-basebin-trustcache.py`），不引用 M125 分支上任何中间提交的编号。这条 `basebin.tc` 断言在 M125 分支上改过四版：最早那版没有它，同一份 tar 只报 7 行；第二版只做单向覆盖、对每个 CodeDirectory 一律按 SHA-256 算 cdhash，本 tar 上明细写作 `8 slice(s) of 16 members`，而其中四个值内核根本不会算出；第三版改成双向集合相等、按 `hashType` 取 cdhash；第四版把比较从 cdhash 集合扩成 `(cdhash, hash_type)` 对的集合，并加了 `mislabelled` 那一类。本节按第四版描述——按提交号会立刻过期，M126 前两轮已经在这上面错过两次，所以这里只用「合入后」定位。

要复核本节读数，用合入后 `main` 上的那份脚本跑 `/tmp/basebin-lh.tar`，期望 8 行 `^FAIL`：6 条甲组 + 1 条乙组 + 1 条汇总。同一份脚本跑 CI 产物 tar（`artifacts/basebin/basebin-ci/basebin.tar`，6144000 字节）应得退出 0 与 `Result: PASS`——这一条同时是「拿到的是哪一代脚本」的判别：中间那代在这个 CI tar 上报退出 1。

**六个名字之外还有一项，已经由 M125 加进同一个 gate。** 上面那张表说的是 `verify-dyldhook-merge.sh` 那一组，它只管六个 dyldhook dylib。本 tar 里真正会被这台设备选中的第二个成员 `basebin/launchdhook.dylib` 现在也在断言范围内：M125 的 `dopamine-basebin/verify-basebin-tar.sh` 里有一段专门检查它（从 `# launchdhook is the other binary built from systemhook/src/common/common.c` 那句注释起，到对应的 `fi` 止），实现是复用 `verify-systemhook-search-paths.py --kind launchdhook`，断言它在每个切片的 `__cstring` 里带四个搜索路径名与两个覆盖目录。这一段不写行号：它在 M125 分支上随每次改动前移，写死会像提交号一样过期，用那段注释原文定位更稳。

**这道断言对 launchdhook 只禁三个共享根，不是四个。** `KINDS["launchdhook"]` 用的是 `FORBIDDEN_STRINGS_LAUNCHDHOOK`，即 `FORBIDDEN_STRINGS` 滤掉 `/usr/lib` 的结果：`/Library/Frameworks`、`/var/jb/Library/Frameworks`、`/var/jb/usr/lib` 三条仍然禁止，`/usr/lib` 豁免。理由是 `launchdhook/src/spawn_hook.c:36` 的 `ensure_fakelib_mounted()` 要 `statfs("/usr/lib")` 判断 fakelib 是否挂上，所以这个二进制合法地带着该整条目。**本 tar 的 `launchdhook` 正带着它**，两个切片的 `__cstring` 里都有，仍 19 条全 PASS——豁免是它通过的原因之一，不是漏检。拿 `--kind systemhook` 跑同一个文件会失败 2 条（两个切片各一条 `names no shared search root (/usr/lib)`），所以复核时用错 kind 会得到相反的结论。

**本 tar 在这一项上通过。** 用 M125 的脚本跑本 tar，输出里 `PASS: tar ships basebin/launchdhook.dylib` 与 `PASS: launchdhook.dylib carries the four search-path names` 两行。这条通过的断言与乙组那条失败说的是两件事，两者同时成立：`launchdhook` 确实带了四个搜索路径名（这一项通过），而它的 `0x1000` 槽位不在 `basebin.tc` 里（乙组那 4 个未覆盖切片中的两个）。所以本 tar 的 `launchdhook` 既是「按内容该装」的，也是「没被信任缓存覆盖」的。

两个方向都实测过，用的是 M125 分支上的这同一份脚本。下表两行是本 mission 在本机的读数，输入分别是本 tar 里的补丁版与出厂 `orig.tar` 里的原版；M125 自己的 `test-verify-basebin-artifacts.py` 用合成的 Mach-O fixture 固定了同样两个方向（M125 合入后那一版里，一条检查健康 tar 报出 `launchdhook.dylib carries the four search-path names`，另一条检查原版被拒并提示 `does not set the search paths dyld reads`），那组 fixture 与下表是两回事，不要混为一谈：

| 输入 | `verify-systemhook-search-paths.py --kind launchdhook` 的结果 |
| --- | --- |
| 本 tar 里的补丁版 330144 / `150270a5…` | 19 条断言全 PASS，`all assertions hold`，退出 **0** |
| 出厂原版 312848 / `449a9606…` | **12 条断言失败**（两个切片各 6 条），退出 **1** |

所以这道断言不是空转：换成原版就会被拒。它对本 tar 的意义是一次确认，不是一次免责——本 tar 仍然因为甲组那六个成员与乙组那条错配而退出 1。

甲组那六条失败的原因是**六个 dyldhook dylib 里只有一个打过补丁**。按 `_MACHOMERGER_HOOK_` 前缀 token 计数（四位依次是 `dlopen_from`、`isOverridablePath`、`isAlwaysOverridablePath`、`__fcntl`）：

| 成员 | 本 tar | 原版 | 打补丁后应为 |
| --- | --- | --- | --- |
| `dyldhook_merge.arm64e.iOS15.dylib` | 1001（原版） | 1001 | 1001 |
| `dyldhook_merge.arm64.iOS15.dylib` | 1001（原版） | 1001 | 1001 |
| `dyldhook_merge.arm64e.iOS16-17.dylib` | **1111（已打补丁）** | 1001 | 1111 |
| `dyldhook_merge.arm64.iOS16-17.dylib` | 1001（原版） | 1001 | 1111 |
| `dyldhook_merge.arm64e.iOS18+.dylib` | 0001（原版） | 0001 | 0111 |
| `dyldhook_merge.arm64.iOS18+.dylib` | 0001（原版） | 0001 | 0111 |

iOS15 两个成员本来就该是 `1001`（补丁的 hook 用 `#if IOS >= 16` 包住），所以它们「通过」不是因为被打过补丁。

**为什么它对这台设备仍然够用**：`dyldhook_dylib_for_platform()` 按 `hw.cpusubtype` 与运行中的 iOS 版本只选一个名字。这台设备是 `iPad14,4`（arm64e）、iPadOS 16.1，选中的就是 `dyldhook_merge.arm64e.iOS16-17.dylib`——恰好是唯一打过补丁的那个，且与 CI 产物逐位相同、四个 hook 齐全。其余五个成员在这台设备上永远不会被合并，所以它们的 hook 计数不影响结果。

**由此产生三条使用约束，必须照办**：

1. 本 tar **不得**被描述成「通过 gate 的产物」。它过一次真实 gate 会退出 1，这是它的确定属性。
2. 本 tar **只能**用在 arm64e、iOS 16 到 17 的设备上。换一台 arm64 设备或 iOS 18+ 设备，被选中的成员就是原版，两个 override hook 不在，覆盖完全不生效。
3. 换设备或换 iOS 版本时**必须重新生成**，不能复制这个文件。生成方法就是把目标设备的 `basebin-hybrid.tar` 取出，按十二·一的三行替换对应成员；若目标设备是 arm64 或 iOS 18+，还要替换会被选中的那个名字。

整包使用 CI 产物同样不行：CI 的 tar 与本 tar 相比，除这三处以外还有 **19 个成员不同**（`MachOMerger`、`dopamine`、`jbctl`、`libjailbreak.dylib`、`hookd`、`boomerang`、`basebin.tc` 等）。整包替换等于换掉整个越狱运行时，与本 mission 的「只补两处缺口」不是一回事。

### 十二·三 为什么换这三个文件不引入 ABI 不匹配

三个成员的依赖加载命令（`LC_LOAD_DYLIB` / `LC_LOAD_WEAK_DYLIB` / `LC_REEXPORT_DYLIB`）在两个版本里逐条相同，`systemhook.dylib` 与 `dyldhook_merge.arm64e.iOS16-17.dylib` 的每个切片都比对过。所以三个文件都不带进新的库依赖。

未定义符号的比对结果是**三个成员分两种情形，而且必须按架构分别读**：

| 成员 | 每个切片的未定义符号（补丁版 / 原版） | 新增 | 移除 |
| --- | --- | --- | --- |
| `launchdhook.dylib` | arm64 273 / 273，arm64e 273 / 273 | 0 | 0 |
| `dyldhook_merge.arm64e.iOS16-17.dylib` | 0 / 0（`dyldhook/Makefile` 要求自包含） | 0 | 0 |
| `systemhook.dylib` | arm64 **131 / 130**，arm64e **126 / 125** | 各 1 | 0 |

**计数口径要先说清，否则同一条命令会报出四个不同的数。** `llvm-nm -u` 对每个架构切片先打印一个空行、再打印一行 `file (for architecture arm64):` 这样的表头，然后列该切片的符号。三种数法在本机的读数，按「补丁版 / 原版」写：

| 数法 | `launchdhook` | `systemhook` arm64 | `systemhook` arm64e | `systemhook` 两切片并集 |
| --- | --- | --- | --- | --- |
| 每切片、去表头（本节采用） | 273 / 273 | **131 / 130** | **126 / 125** | 133 / 132 |
| 每切片、连表头一起数 | 274 / 274 | 132 / 131 | 127 / 126 | — |
| 并成一个集合、连表头 | — | — | — | 135 / 134 |

`launchdhook` 两版符号完全相同，差 0；`systemhook` 每切片各多 1（补丁版多一个 `__xpc_type_bool`），那个 `+1` 在三种口径下都看得见。十二·三那张表用的是**每切片、去表头**的口径，与十二·四对变量名采用的口径一致。三种数字不可跨口径比较。本节早先写的 `275/275` 与 `134→135` 是**两切片并成一个集合、连表头**的读数，把两个架构的符号合并去重了，已按上表更正。

`systemhook.dylib` 每个切片新增的那一个是 `__xpc_type_bool`。它不是新依赖：`0001-systemhook-set-search-paths.patch:114` 写的是 `xpc_get_type(disableSearchPath) == XPC_TYPE_BOOL`，而 `XPC_TYPE_BOOL` 在 `<xpc/xpc.h>` 里就展开成 `&_xpc_type_bool`——`_xpc_type_bool` 是 C 源码里的标识符，链接期在符号表里带前导下划线，所以 `llvm-nm -u` 读到的是 `__xpc_type_bool`。同一条语句里的 `xpc_get_type` 在原版 `systemhook` 里已经是未定义符号（它本来就用 `xpc_get_type` 判断 `DisableTweakInjection` 一类配置），所以多出来的只是取这个对象地址的那一处引用。

这台设备的 `libxpc` 里确实有这个导出数据符号——`AGENTS.md` 第六节记录过用 `dlsym` 核对 16.1 `libxpc` 的 52 个 `xpc` / `CFBundle` 符号全部可解析，且 `xpc_main`、`sandbox_extension_*_to_process` 在场。**但 `_xpc_type_bool` 这个具体名字没有单独核对过**，所以准确的表述是：它由 `libxpc` 提供，未在本设备上单独用 `dlsym` 验证过；若缺失，表现会是加载 `systemhook.dylib` 时 dyld 报 `Symbol not found: __xpc_type_bool`（报错按符号表里的拼写给出），而不是静默失败。装机后第一次启动 `launchd` 就会暴露，回滚按十二·七。

`launchdhook.dylib` 两个版本都链 **10** 个库，逐条相同：

```
/System/Library/Frameworks/Foundation.framework/Foundation
/System/Library/Frameworks/CoreServices.framework/CoreServices
/System/Library/Frameworks/Security.framework/Security
/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation
@loader_path/libjailbreak.dylib
@loader_path/libchoma.dylib
/usr/lib/libbsm.0.dylib
/usr/lib/libMobileGestalt.dylib
/usr/lib/libobjc.A.dylib
/usr/lib/libSystem.B.dylib
```

其中两条是 `@loader_path`，解析到 `/var/jb/basebin/` 下的 `libjailbreak.dylib` 与 `libchoma.dylib`；这两个成员在本 tar 里与两个基准都逐字节相同。所以换 `launchdhook` 不带进任何新的库依赖。**这一条纠正了本轮任务上下文里「只链 5 个库」的说法**：那 5 个只覆盖 `libSystem.B.dylib` 一路的系统库，漏了 4 个 system framework 与 2 个 `@loader_path` 成员。

### 十二·四 六个变量名的计数，以及三种计数口径的差别

同一份 dylib 换三种数法会得到三组不同的数，混用会得出互相矛盾的结论。以下全部是本机实测，`launchdhook.dylib` 两个版本，arm64 与 arm64e 两个切片：

| 计数口径 | 版本 | `DYLD_FRAMEWORK_PATH` | `__XPC_DYLD_FRAMEWORK_PATH` | `DYLD_LIBRARY_PATH` | `__XPC_DYLD_LIBRARY_PATH` | `DisableJBFrameworkPath` |
| --- | --- | --- | --- | --- | --- | --- |
| 整文件子串 | 原版 312848 | 0 | 0 | 0 | 0 | 0 |
| 整文件子串 | 补丁版 330144 | 4 | 2 | 4 | 2 | 2 |
| 整文件整条目 | 原版 | 0 | 0 | 0 | 0 | 0 |
| 整文件整条目 | 补丁版 | 1 | 1 | 1 | 1 | 1 |
| 每切片整条目 | 原版 | 0 | 0 | 0 | 0 | 0 |
| 每切片整条目 | 补丁版 | 2 | 2 | 2 | 2 | 2 |

差别的来源：`DYLD_FRAMEWORK_PATH` 是 `__XPC_DYLD_FRAMEWORK_PATH` 的子串，所以整文件子串计数里前者的 4 是「2 个裸名 + 2 个前缀里嵌着的」，后者的 2 只数自己。整条目只数一次。每切片整条目因为有两个切片，是整条目的两倍。

**判据用哪种口径取决于要回答的问题。** 「这个版本设了没有」用整条目（`0` 与 `1` 的差别最干净，且不会被子串嵌套蒙蔽）；「仓库 gate 断言的是什么」是每切片整条目，因为 `verify-systemhook-search-paths.py` 逐切片断言、每个切片各算一次。两种口径下原版都是 `0`、补丁版都是非零，所以无论用哪种都能区分两个版本，但数字本身不可跨口径比较。

`DYLD_FALLBACK_FRAMEWORK_PATH`、`DYLD_FALLBACK_LIBRARY_PATH` 两个版本都是 0，补丁没有引入回退目录。

### 十二·五 信任缓存：把 sha1 换成 cdhash 之后，原来的结论不成立

`basebin.tc` 640 字节，结构是 4 字节版本（实测 `1`）、16 字节 uuid、4 字节条目数（实测 `28`），随后 28 条 22 字节记录（20 字节 cdhash + 2 字节 flags）。`24 + 28 × 22 = 640`，长度自洽。设备上这份的 uuid 是 `a3e4647f…`。

**这张表存的是 CodeDirectory 的 cdhash，不是文件 sha1。** 两者不是同一个量，差别在于被哈希的输入是哪段字节：文件 sha1 的输入是整个文件（本节四份是 312848、330144、233520、234336 字节），cdhash 的输入是签名里那个 CodeDirectory blob（本节八个 `0x0` 槽位是 645 到 1354 字节）。两者被哈希的输入长度差两个多数量级，但两个摘要本身都是 20 字节、十六进制都是 40 个字符，所以**长度不能用来区分这两种量**，只能看这个 40 字符是从哪段字节算出来的。用文件 sha1 去查这张表，无论文件在不在表里都会读成「不在」——本节实测的四个文件 sha1 一个都不在那 28 条里。本节原先就是这么比的，下面按正确的量重算。

2026-11-25T17:23Z 设备实测，用 `/var/jb/usr/bin/python3` 从每个架构切片里取出 `LC_CODE_SIGNATURE` 的 `0x0` 槽位 CodeDirectory，按它自己的 `hashType` 求哈希，再查 `basebin.tc` 的 28 条：

| 文件 | 版本 | 文件 sha1 | 切片 cdhash（`hashType`） | 在 `basebin.tc` 里 |
| --- | --- | --- | --- | --- |
| `launchdhook.dylib` | 原版 312848 | `a4e3d0a0b607…` | `0e59e39881d8ed71…`、`a7438ed3dc79bcda…`（2） | **是，两条都命中** |
| `launchdhook.dylib` | 补丁版 330144 | `005a70a6a291…` | `fe83a746623ac9cc…`、`6e8952fb386181b0…`（1） | 否 |
| `systemhook.dylib` | 原版 233520 | `11b7ef6d4142…` | `dd3f99c4a4ba13da…`、`d3c4e949ddb14907…`（2） | **是，两条都命中** |
| `systemhook.dylib` | 补丁版 234336 | `f4367ca8ad93…` | `8d580b8510297956…`、`bd93fa08208960d6…`（1） | 否 |

cdhash 按 CodeDirectory 自己的 `hashType` 算：`hashType` 为 2 时取 `SHA256(CodeDirectory)` 的前 20 字节，为 1 时取 `SHA1(CodeDirectory)` 的前 20 字节，两者都截到 20 字节，所以表里的 cdhash 都是 40 个十六进制字符。原版两份是 `hashType` 2，补丁版两份是 `hashType` 1，这是替换签名时换了算法，不是同一个量算了两遍。补丁版两个切片还各多一个 `0x1000` 槽位，那也是 `hashType` 2，它的 cdhash 同样不在表里。

上面这套取法可用下面这段脚本复跑，参数依次是 `basebin.tc` 与要比对的文件；它按同一个 `LC_CODE_SIGNATURE` 槽位取 CodeDirectory、按其 `hashType` 求哈希、截前 20 字节，同时打印「被哈希的输入有多少字节」和「摘要的十六进制有多少字符」两项，用来看清长度指的是哪一层。`in_table` 是拿那 20 字节的十六进制去 `basebin.tc` 里逐条比。

```python
import hashlib, struct, sys

def slices(data):
    if struct.unpack('>I', data[0:4])[0] in (0xcafebabe, 0xcafebabf):
        count, = struct.unpack('>I', data[4:8])
        return [struct.unpack('>II', data[16 + i * 20:24 + i * 20]) for i in range(count)]
    return [(0, len(data))]

def code_directories(image):
    magic, = struct.unpack('<I', image[0:4])
    if magic not in (0xfeedface, 0xfeedfacf):
        return []
    ncmds, = struct.unpack('<I', image[16:20])
    p = 32 if magic == 0xfeedfacf else 28
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack('<II', image[p:p + 8])
        if cmd == 0x1d:
            dataoff, datasize = struct.unpack('<II', image[p + 8:p + 16])
            blob = image[dataoff:dataoff + datasize]
            count, = struct.unpack('>I', blob[8:12])
            out = []
            for k in range(count):
                slot, offset = struct.unpack('>II', blob[12 + k * 8:20 + k * 8])
                cd = blob[offset:]
                cd = cd[:struct.unpack('>I', cd[4:8])[0]]
                digest = hashlib.sha1 if cd[37] == 1 else hashlib.sha256
                out.append((slot, cd[37], len(cd), digest(cd).hexdigest()[:40]))
            return out
        p += cmdsize
    return []

data = open(sys.argv[1], 'rb').read()
count, = struct.unpack('<I', data[20:24])
table = [data[24 + i * 22:44 + i * 22].hex() for i in range(count)]
print('table bytes=%d count=%d record_hexlen=%s' % (len(data), count, sorted({len(h) for h in table})))

for path in sys.argv[2:]:
    data = open(path, 'rb').read()
    sha1 = hashlib.sha1(data).hexdigest()
    print('%s bytes=%d sha1=%s sha1_hexlen=%d in_table=%s'
          % (path, len(data), sha1, len(sha1), sha1 in table))
    for index, (offset, size) in enumerate(slices(data)):
        for slot, hash_type, cd_length, cdhash in code_directories(data[offset:offset + size]):
            if slot not in (0x0, 0x1000):
                continue
            print('    slice=%d slot=0x%x hashType=%d CodeDirectory_bytes=%d cdhash=%s hexlen=%d in_table=%s'
                  % (index, slot, hash_type, cd_length, cdhash, len(cdhash), cdhash in table))
```

2026-11-25T22:10Z 在本机用同一段脚本重跑，输入是两组能与本节读数逐字节对应的副本。补丁版两份取自 tar `d5bd3ef3…`（与下方「先看磁盘这一层」引用的 tar 是同一个 sha256）：`launchdhook` 为 `150270a5…`/330144、`systemhook` 为 `d7045cd4…`/234336。原版两份取自工厂 tar `52607d78…`/6082560（与 §十二·一 那张 tar 表第三行记的出厂包同一个 sha256）：`launchdhook` 为 `449a9606…`/312848、`systemhook` 为 `6f16c545…`/233520。两份 tar 里的 `basebin.tc` 都是 `12bdb75e…`/640，与设备上那份相同，所以四份二进制是拿同一张表比对的。脚本输出的三个长度字段给出本节开头那句「被哈希的输入长度差两个多数量级，摘要都是 40 个字符」的读数：`CodeDirectory_bytes` 落在 645 到 1354，`sha1_hexlen` 全为 40，`record_hexlen=[40]`。同一轮重跑里，表复现为 640 字节 / `count=28`，八个 `0x0` 槽位的 cdhash 与上表逐位相同（原版两条都命中，补丁版都不在），四个文件 sha1 的 `in_table` 全为 `False`。

同一套取法作用在设备上另外两个 basebin 文件上，`libjailbreak.dylib` 与 `jbctl` 的各两个切片也都命中 `basebin.tc`，所以这套取法本身是对的，不是只会读到「不在」。

**补丁版不在表里这一差别，不足以单独解释 panic。** 有一条独立的实测反例：`systemhook.dylib` 的 234336 字节版本（`d7045cd4…`）同样不在 `basebin.tc` 里，而它在 2026-11-24 已经以那份字节在这台设备上被加载并生效过。`webkit-install-runbook.md` 第五阶段那条「basebin 层已更新的设备上，(c) 与 (d-2) 仍可能失败」记录 2026-11-24 05:58Z 设备上 `systemhook.dylib` 是 234336 字节且 (d-1) 通过；该二进制自带的六项计数按整条 entry 计是 `2 2 2 2 4 2`，按裸子串计是 `4 2 4 2 4 2`（前四项多出来的那一份来自 `__XPC_DYLD_*` 里嵌的裸名）；这两个读数都是本节在本机 tar `d5bd3ef3…` 的副本上测的。同一天的 (d-1) 判定输出见该文件「第一步 (d-1)」里那段 `2026-11-24 05:58Z 实测输出`，一个由 `python3` 拉起的探针进程拿到了 `possible path(DYLD_FRAMEWORK/LIBRARY_PATH): ".../procursus/Library/WebKitOverride/NoSuchX.framework/NoSuchX"` 这一行，而这行只可能由已注入该进程的 `systemhook` 产生——它正是那个「不在表里」的二进制。

2026-11-25T17:2xZ 查设备上现存的内核 panic 报告，只有八份：`Retired/` 下三份 `2026-11-25-1018…`、`1019…`、`1020…`，当前目录五份 `2026-11-26-0051…` 到 `0100…`；2026-11-24 一份都没有。（旧报告的保留期不由本文控制，11-24 缺少记录不等于绝对没发生过；这里只能说现存记录不支持「它 panicked」。）

所以「补丁版 `systemhook` 不在 `basebin.tc` 里」这一状态在 2026-11-24 已经以「被加载、生效、无 panic 记录」的形式存在过，它不是这次安装专有的异常。补丁版 `launchdhook` 与它同为 `hashType` 1、同样不在表里，但前者是否也因为「不在表里」而被拦，这个反例并不回答。它证到的是：「不在表里」这一条不是**充分**原因——有的二进制不在表里却照常工作。它没有证明「不在表里」与 panic 无关，因为「工作正常」本身也可能是另一条准入路径放行的结果（见本节末 M133 的读数）。

**先看磁盘这一层：它根本不是这次实验里的变量。** 实验用的那份 tar（`/var/mobile/Documents/bb/basebin-lh.tar`，`d5bd3ef3…`）里的 `basebin.tc` 是 `12bdb75e6962…`/640，与设备上 `/var/jb/basebin/basebin.tc` 逐字节相同，`version` 与 28 条记录也相同。也就是说不论装前装后，这个磁盘文件都是同一份内容，它没有随补丁一起变化，因此不可能是新旧两态之间的差异来源。2026-11-26 00:50Z 那次安装之后设备被重新越狱、`basebin` 整包回到出厂版本，本节读数是恢复之后在设备上重新取的。

**磁盘 uuid 与 `jbctl trustcache info` 的 uuid 不同，但这不是两张表。** 两个读数的来源不同，先分清：磁盘 `/var/jb/basebin/basebin.tc` 的 uuid `a3e4647f…` 与 28 条是本节在设备上直接读到的；`jbctl trustcache info` 报的 `A65DF2BA30F543B1B9A2FC3032D5ED8E` 与 178 条**不是本节取的**——该命令需 root，`mobile` 下退出码 3，本轮没有读到，这里按 M127 的设备记录引用，那个数也无法独立复算。下面的机制解释只依赖 Dopamine 3.0.13 的源码，不依赖 178 这个值。

`BaseBin/libjailbreak/src/trustcache.h:11` 把 `BASEBIN_TRUSTCACHE_UUID` 定义成字面量 `{'B','A','S','E','B','I','N','\0',…}`；`trustcache.c:370-373` 的 `trustcache_file_upload_with_uuid` 用 `memcpy` 把这段 UUID 盖在文件自带的 uuid 上。所以上传之后链里那份的 uuid 是 `BASEBIN…` 而不是磁盘上的 `a3e4647f…`，后者不出现是上传的规定结果。

`trustcache.c:139-150` 的 `_is_jb_trustcache` 要求 `fileptr == tcKaddr + offsetof(jb_trustcache, file)`，即 `+0x48`；而 `trustcache.c:355` 的上传路径写的是 `tcKaddr + ksizeof(trustcache)`，iOS 16 上 `ksizeof` 取 `info.c:354-361` 设的 `0x28`。两者不等，所以 `jbctl trustcache info` 只列出 `JB_MAGIC` 池那 178 条，它不覆盖上传进去的那一段。

信任判定走的是另一条：`trustcache.c:449-460` 的 `is_cdhash_trustcached` 经 `_trustcache_list_enumerate`（`trustcache.c:50-60`，无过滤）到 `trustcache_contains_cdhash`。`basebin.tc` 的 28 条记录在这条无过滤链上，会被查到。所以上面那张表的命中与否就是判定用的读数，不是只能核对 tar 内容的旁证。

`jbctl trustcache info` 本轮没有读（需 root，`mobile` 下退出码 3、`ERROR: trustcache subcommand requires root.`）。它对本节也没有判别力：那 178 条是 `JB_MAGIC` 池，结构上不会包含 `basebin.tc` 的任何条目，所以「其中没有某个 cdhash」是同义反复，不能当证据。上一轮曾把它当作「原版也在表外却工作正常」的方向性证据引用，那条用法取消。

**「一直加载正常」不能当作「通过了信任判定」的证据。** 上面那个 `systemhook` 反例的力度取决于一个没被验证的前提：这台设备的准入来自信任缓存。M133 的设备实测（转引，非本节测量）说的正相反：在一个 `CS_DEBUGGED=False` 的进程里不做任何授权，按依赖顺序 `dlopen` 七个 `/var/jb` 镜像，`7/7` 全部加载成功；Dopamine 3.0.13 的准入走 `pmap_cs_allow_invalid`（`BaseBin/libjailbreak/src/kernel.c:339`，对 arm64e 无条件执行），`proc_set_debugged` 不是开关。所以「加载成功」说明不了该 cdhash 通过了 `is_cdhash_trustcached`。

**本节原先的结论「原版的两个也不在，所以 trust 状态无所谓」予以撤回。** 那句话是从一次错量的比对里得出来的，前提本身不成立。按正确量算，情况是：原版的每个切片都在 `basebin.tc` 的 28 条里，补丁版两份都不在。但这组命中关系与 panic 的关系**没有被判定**：

- 「补丁版不在表里所以出事」不成立——缺席没有被证明会导致加载失败，那次判定本身没有被做过。
- 「在不在表里与 panic 无关」同样不成立——补丁版确实不在那 28 条里，而这条链确实参与信任判定，两边不能互推。

两个方向都缺少同一样东西：一次在 panic 之前读到的 `is_cdhash_trustcached` 对补丁版那个 cdhash 的返回值。本轮没有这个读数。所以本节只能说 `systemhook` 那条已经证到的一步——「不在 `basebin.tc` 里」不是**加载失败**的充分原因，因为确实有不在表里的二进制照常工作；至于这是不是通过信任缓存放行的，M133 的读数说明未必。再往前一步，说它是不是这次 panic 的可解释原因，两边都没有依据。**panic 的病因在这条轴线上未知。**

### 十二·六 安装步骤（**本 mission 未执行；M127 已执行且失败**）

**本 mission 没有执行这一节，但这一节描述的动作已经在 M127 里被执行过一次，结果见其文档第一节与第二节。** 本节记录的是当时的安装方法，供理解失败现场与执行回滚，**不是待执行的计划**。

设备现在是出厂 basebin，`launchdhook` 312848 / `449a9606`——这是 panic 之后重新越狱把 basebin 整包还原的结果，不是「没装过」的状态。

先备份。回滚要靠下面四份，缺任何一份都会让回滚变复杂：

| 备份对象 | 建议路径 | 说明 |
| --- | --- | --- |
| 设备的原 tar | `/var/mobile/Documents/bb/basebin-hybrid.tar` | 本机副本 6092800 字节、sha256 `e06c9aa2…`；设备上那份未在本轮核对字节 |
| 出厂 tar | `/var/mobile/Documents/bb/device-basebin-orig.tar` | 6082560 字节（按记录，未在本轮核对字节）；回滚前先核 sha256，见十二·一末段 |
| `gen/dyld` 当前副本 | `/var/mobile/Documents/bb/gen-dyld-before` | 更新前的合并产物，用于事后比对 |
| `dyld.orig` 当前副本 | `/var/mobile/Documents/bb/dyld.orig-before` | 回滚锚点，更新流程不覆盖它 |

四份在本轮之前已经存在于 `/var/mobile/Documents/bb/`。**建议在动手前重新确认四份都在且非空**，因为设备可能被其他实验改动过。确认命令（设备上没有 `sha256sum`，用 `python3`）：

```sh
/var/jb/usr/bin/python3 - <<'EOF'
import hashlib, os
for p in ['basebin-hybrid.tar','device-basebin-orig.tar','gen-dyld-before','dyld.orig-before']:
    f = '/var/mobile/Documents/bb/' + p
    d = open(f, 'rb').read()
    print(len(d), hashlib.sha256(d).hexdigest()[:16], p)
EOF
```

把新 tar 送上去，再更新。`jbctl update basebin` 必须在 root 下运行：

```sh
scp -C /tmp/basebin-lh.tar mobile@192.168.2.136:/var/mobile/Documents/bb/basebin-lh.tar
ssh -t mobile@192.168.2.136 'echo "<密码>" | sudo -S -p "" /var/jb/basebin/jbctl update basebin /var/mobile/Documents/bb/basebin-lh.tar'
```

`bb/` 这一层不是本节写作时任取的目录：M127 当时就是把 tar 放在 `/var/mobile/Documents/bb/` 下、并对该路径跑的 `jbctl`（本节开头的记录与十二·九的表都按那次实际执行写），备份四份与回滚用的 `device-basebin-orig.tar` 也在同一目录。历史记录必须与已发生的路径一致，所以命令里的路径照抄现场，不换成别的目录。

**上机后第一件事是核对落地字节，不是看退出码。** `jbctl` 返回 0 只表示它接受了这个 tar。真正要确认的是三个文件已经被替换：

```sh
/var/jb/usr/bin/python3 - <<'EOF'
import hashlib
want = {
 'launchdhook.dylib': ('330144','150270a5f2e6d631abaf7b67a472e22515a34215a8b5bc506a76b2af93770eeb'),
 'systemhook.dylib': ('234336','d7045cd4850eb0c7498d0a63a4de797aeffc7577a21379fd774c4bc219fbe13f'),
 'dyldhook_merge.arm64e.iOS16-17.dylib': ('75952','9fb3b9c0e2ae128b54ae3151b9f97505622140280152d01e3977a143513970c4'),
}
for name,(size,digest) in want.items():
    f = '/var/jb/basebin/' + name
    d = open(f,'rb').read()
    print('OK ' if (str(len(d)), hashlib.sha256(d).hexdigest()) == (size,digest) else 'MISMATCH ', name, len(d), hashlib.sha256(d).hexdigest()[:16])
EOF
```

**用户空间重启是什么意思，怎么触发。** `jbctl update basebin` 不直接替换 `gen/dyld`。它把 tar 暂存，然后按 `BaseBin/jbctl/src/main.m:211-216` 触发一次 `reboot3(RB2_USERREBOOT)`——用户空间重启，不是整机重启。屏幕上所有应用退出，SpringBoard 重建，但内核不重启、Dopamine 不重启。重启过程中 `BaseBin/launchdhook/src/update.m:223` 调 `basebin_generate(YES)` 用 `dyld.orig` 加上 tar 里的 `dyldhook_merge.arm64e.iOS16-17.dylib` 现场合成新的 `gen/dyld`。

两处行号的出处不同，要分清：`update.m:223` 与根目录 `AGENTS.md` 五之三「Dopamine 的开机流程决定了补丁能活多久」里那张「位置 / 行为」表的一行一致——该行以 `BaseBin/launchdhook/src/update.m:223` 开头，行为列写 `jbctl update basebin` 走 `basebin_generate(YES)`；`main.m:211-216` **在本仓库里只出现在本文（第七节里以「`jbctl update basebin` 不会立即替换 `gen/dyld`」开头的那段，与本处），`AGENTS.md` 没有这一条**——该文件全文不含 `main.m`，同一张表里以 `BaseBin/libjailbreak/src/basebin_gen.m:172` 开头的那行写的是 `basebin_generate(comingFromJBUpdate)`，参数为 `false` 时走另一条分支。两处都按表格行首的源码路径定位，不写行号：行号会随文档增删漂移。所以这条行号目前只有源码侧的引用，没有仓库内第二处印证。本节复述的是原有的记录，没有重新核对 `main.m` 的那几行。

第七节那段用行首原文定位，不用行号：以「`jbctl update basebin` 不会立即替换」开头的行全文只有一处，行号则随上方增删漂移。M126 在第十二章开头插入几句引言之后，本节原先写的 `:266` 落在一条空的代码围栏上，`main.m:211-216` 已经被推到它后面。

所以**触发就是那条 `jbctl` 命令本身**，不需要另跑一条重启命令。若想核对 `gen/dyld` 是否真的重建过，重启后用第九节「安装后确认 `gen/dyld` 真的重建过」那三条只读命令：新 `gen/dyld` 里 `_MACHOMERGER_HOOK_` 前缀的 `isOverridablePath` 与 `isAlwaysOverridablePath` 应各为 1（此前自身为 0）。

这条命令会中断用户界面，是用户要单独确认的动作，不是 agent 可以自行执行的。

### 十二·七 回滚三步（**未执行**）

回滚锚点是出厂 tar 与 `dyld.orig`，不是 `gen/dyld` 本身：更新时 `gen/dyld` 被改名成 `gen/dyld.old`，只保留一代，再更新一次就没了。

1. **把三个 dylib 改回原版**：恢复 `launchdhook.dylib`（312848 / `449a96068dbc`）、`systemhook.dylib`（233520 / `6f16c545abda`）、`dyldhook_merge.arm64e.iOS16-17.dylib`（74352 / `1e90c5a38405`）。第 2 步的 tar 里带的就是这三个原版字节，所以单独做这一步只在两种情况下需要：不想再触发一次用户空间重启，或第 2 步的 tar 不可用。单改文件不会重建 `gen/dyld`，所以只做这一步时 `gen/dyld` 里两个 override hook 仍在，覆盖仍然生效——**这一步不是完整回滚**。
2. **用设备的原 tar 再更新一次**：出厂 tar 在 `/var/mobile/Documents/bb/device-basebin-orig.tar`（记录为 6082560 字节；本机副本的 sha256 是 `52607d787d01efa3…`，设备上那份在动手前先核对）。包内另一份原件是 Dopamine.app 的 `/var/containers/Bundle/Application/5A377821-2DBD-46F2-92E7-34D59B163B84/Dopamine.app/basebin.tar`。
   ```sh
   ssh -t mobile@192.168.2.136 'echo "<密码>" | sudo -S -p "" /var/jb/basebin/jbctl update basebin /var/mobile/Documents/bb/device-basebin-orig.tar'
   ```
   同样触发一次用户空间重启。重启后 `gen/dyld` 由 `dyld.orig` 加原版 hook 合成，两个 override hook 消失，`launchdhook` 与 `systemhook` 回到原版。**这一步才是完整回滚**，因为它同时复原了 `gen/dyld`。
3. **确认回到基线**：三个文件尺寸应回到 312848 / 233520 / 74352，`gen/dyld` 里两个 override hook 计数回到 0，`gen/dyld.orig` 的 mtime 仍停在装机时间（本机记录为 2022-10-19）。

`.safe_mode` 不是回滚手段：它只让 `systemhook` 停止注入，挡不住已经替换的 `gen/dyld` 与 `launchdhook`。真出问题时它是止血带，不是复原。

### 十二·八 失败时的读数分诊，其中 `__XPC_` 只有一种的判别

**判据只有一条，且必须是路径读数，不是端点计数。** 端点计数不能证明覆盖生效：系统 WebKit 正常工作同样会注册 4 个端点。

**判据的适用对象必须写死在平台签名进程上。** 越狱签名二进制上取到的「路径改成 `/var/jb`」不构成本节的判据读数：`/var/jb/usr/bin/ls` 这类进程在 dyld 判定被改对之后就会走磁盘，与交付目标（`MobileSafari` 等平台签名 app 用上自建 WebKit）无关。反过来的实测也支持这条：把 `DYLD_FRAMEWORK_PATH` 交给平台签名的 `MobileSafari`，dyld 打印里出现过 `/var/jb` 的 `WebKit`（UUID `7E97B496-DB02-3E46-9799-C4BDEC869E8E`），但活进程镜像表里该 UUID 命中 0 次、`WebKit` 仍是 `/System` 的 #51（UUID `743EAFB4-D052-3C44-9307-9246B559B7C0`）。这组读数取自 `gen/dyld` 判定 (b) `1 0 0 1`、两个 override hook 都不在的窗口，该状态下 `Loader.cpp:565` 会把磁盘候选直接短路（十一·三），所以它支持的是「越狱二进制的成功不能替代平台签名进程」，不支持「平台签名进程不接受这个变量」。本节的读数必须在 `MobileSafari`（或 Chrome）这类进程上取；取在越狱二进制上的成功是假阳性。

先启动被测应用，再拿到它的 pid，最后让 `lldb` 列出镜像的完整路径。**启动方法因应用而异，这一步搞错会让后面全部白测**：本设备的默认浏览器是 Chrome，`uiopen <url>` 打开的是 Chrome 而不是 Safari，测 Safari 必须用 `uiopen --path /Applications/MobileSafari.app`；直接 `exec` 浏览器只得到没有页面的 UI 进程，不请求 WebContent。

```sh
# Chrome
uiopen https://example.com
APP=$(ps ax | grep -F 'stable.app/Chrome' | grep -v grep | awk '{print $1}' | head -1)

# MobileSafari（默认浏览器不是它，必须走 --path）
uiopen --path /Applications/MobileSafari.app
APP=$(ps ax | grep -F 'MobileSafari.app/MobileSafari' | grep -v grep | awk '{print $1}' | head -1)

lldb -b -o "process attach --pid $APP" -o "image list -o -f" -o detach -o quit 2>/dev/null \
  | grep -E "WebKit\.framework/WebKit$|WebCore\.framework/WebCore$"
```

**不要用端点计数当判据，也不要把「进程活着」当判据。** 两者都在本仓库的历史里出过错：端点数为 0 曾被误判成「`libxpc` 拒绝注册」，真实原因是 dyld 缺符号直接终止；「进程稳定 3 分钟」也曾与用户报告的白屏同时成立。

**成功的样子**：`WebKit.framework/WebKit` 那一行的路径前缀不再是 `/System/Library`，而是越狱根下的 `/Library/WebKitOverride/`。因为 `/var/jb` 是指向 preboot 目录的符号链接，这一行的完整形式可能是 `/var/jb/Library/WebKitOverride/WebKit.framework/WebKit`，也可能是解析后的 `/private/preboot/<uuid>/dopamine-XXXX/procursus/Library/WebKitOverride/WebKit.framework/WebKit`。两种都算成功，判据写成两条同时成立：路径**不以** `/System/Library` 开头，且包含 `/Library/WebKitOverride/`。

**失败的样子**：那行仍是 `/System/Library/Frameworks/WebKit.framework/WebKit`。这时先读 app 进程的环境段落，再按下面这张表分诊。前三行按环境里有哪些变量分；后两行都是环境全对但结果仍不对，用 `gen/dyld` 的两个 override hook 计数齐不齐分开：

```sh
launchctl print pid/$APP | sed -n '/environment = {/,/}/p'
```

这个 `sed` 范围取法与 `AGENTS.md` 第五节里读 `services` 段落的那条同形。段落结尾的缩进在不同 iOS 版本上可能不同，`/}/` 比写死制表符稳。

| 读数 | 含义 | 下一步查哪里 |
| --- | --- | --- |
| 四个变量都没有 | `launchdhook` 没写任何东西 | 十二·六的落地字节核对；`launchdhook` 是否真的被换掉 |
| 只有 `__XPC_` 两个，且值指向覆盖目录 | **补丁运行了，裸名被丢掉了** | 见本节末尾「第二行的判别」那几段 |
| 只有 `__XPC_` 两个，值不是覆盖目录 | 补丁没运行，`__XPC_` 是别处留下的 | `launchdhook` 是否被替换、`config.plist` 的 `DisableJBFrameworkPath` 是否为真 |
| 四个都在且值正确，路径仍来自 `/System`，且 `gen/dyld` 的 hook 计数不齐 | 搜索路径到位，但 dyld 这一半没上线，磁盘候选在 `Loader.cpp:565` 被短路 | 按第九节装 `gen/dyld`（两个 override hook 都要在 `1 1 1 1`），再复测 |
| 四个都在且值正确，路径仍来自 `/System`，且 `gen/dyld` 的 hook 计数齐（`1 1 1 1`） | 两半都到位，磁盘副本仍未在活进程里被采纳 | 见下一段：这一行没有已知解释 |

**在已经记录下来的读数里，第五行还没有一条落在它上面。** `1 0 0 1` 窗口内那次（`02:27`–`02:34` CST）按本表归到第四行：四个变量都送到、值也对，`MobileSafari` 仍加载 `/System` 那份（UUID `743EAFB4-D052-3C44-9307-9246B559B7C0`），而 `/var/jb` 那份（UUID `7E97B496-DB02-3E46-9799-C4BDEC869E8E`）在 dyld 打印里出现过、在活进程镜像表里不存在；但那次 `gen/dyld` 的两个 override hook 不在，正是第四行写的原因，所以它不需要第五行来解释。`1 1 1 1` 窗口内那一条（`00:28:27` CST，`MobileSafari` 的 `WebKit` #47 在 `/var/jb`，见十一·六）方向相反，落在「成功」一侧。

这两条都不是按第五行的条件取到的：一条 hook 不齐，一条没记完整路径且没复测。所以本节的判据现在只能报「未达成」，不能报「某个已知原因」，也不能反过来断言 `1 1 1 1` 状态下不会出现第五行。留这一行是为了让分诊时知道：hook 计数齐而路径仍是 `/System` 时，本表没有已知解释，不要把它硬塞进前四行。

**第二行的判别为什么成立。** 判别靠的是值，不是名字，但这里要先把「`launchd` 会丢 `DYLD_` 名字」这句话收窄到实测覆盖的范围。

实测的形态是：**通过 `launchctl setenv` 一类途径放进 `launchd` 自身环境的变量，名字以精确前缀 `DYLD_` 开头时被丢掉**（`DYLD_FOO` 读回空），而 `dyld_FOO`、`XDYLD_FOO`、`__XPC_DYLD_FOO`、`DYLDX`、`DYLD` 都读回 `yes`；`/sbin/launchd` 里 13 个 `DYLD_` 字符串全是 `DYLD_PRINT_*`。这一条来自本轮任务上下文记录的实测，仓库内没有对应文档，本节也未重测。

**这句话不能推广成「所有 `DYLD_` 名字都进不了子进程」。** 同一个 `environment` 段落里就有反例：`DYLD_INSERT_LIBRARIES` 在场，而它同样以 `DYLD_` 开头。它的来源不同——它由 `launchdhook` 在 `spawn_exec_hook_common()` 里直接写进子进程 `envp`，不经过 `launchd` 自身环境那一步。所以两件事要分开：一条是「`launchctl setenv` 那条路丢 `DYLD_` 名字」，另一条是「spawn 钩子在 exec 时写进去的变量会不会也被后一层丢掉」，后者本节没有读数。

**这决定了第二行能证到多少。** 补丁写四个变量用同一段代码、同一个时机（`jbSearchPathSet` 一次写四条），所以「裸名被丢、`__XPC_` 保留」这种选择性丢弃，要么发生在写入之后的某一层，要么根本没发生、只是补丁没写到。能把两者分开的对照就在同一段落里：`DYLD_INSERT_LIBRARIES` 一直是在的，所以若四个变量由同一次 spawn 写入、而只有两个裸搜索路径名不在，说明写入确实发生了，丢弃发生在写入之后；若 `__XPC_` 两条的值不是覆盖目录，说明这份补丁根本没写到这一层。

判别仍然只看值：`__XPC_DYLD_FRAMEWORK_PATH` 的值等于覆盖目录，说明是这份补丁写的；指向别处或没有，说明不是它写的。**覆盖目录这个字符串只由这份补丁写进环境**，这是这条判别成立的全部依据，不依赖「`launchd` 丢所有 `DYLD_` 名字」这个更强的说法。

顺带一个容易误判的点：`.xpc` 类型的 helper 自带 4 条 `LC_DYLD_ENVIRONMENT`，所以它们的候选路径即使补丁完全没生效也会出现。app 进程没有这类加载命令，所以**对 app 进程「路径来自哪里」才是这份补丁是否生效的判据**。

**第二行具体长什么样。** 假设补丁写入了变量，但裸名在写入之后被某一层丢掉、只把 `__XPC_` 那对传下来，则 `launchctl print pid/$APP` 的 `environment` 段落会是这样（其余条目照旧；注意 `DYLD_INSERT_LIBRARIES` 在场）：

```
	environment = {
		PATH => /usr/bin:/bin:/usr/sbin:/sbin
		__XPC_DYLD_FRAMEWORK_PATH => /var/jb/Library/WebKitOverride
		__XPC_DYLD_LIBRARY_PATH => /var/jb/Library/WebKitOverride/usr/lib
		DYLD_INSERT_LIBRARIES => /usr/lib/systemhook.dylib
		...
	}
```

三处可以读出结论：

1. `DYLD_FRAMEWORK_PATH` 与 `DYLD_LIBRARY_PATH` 两条**不在**，而同段里 `DYLD_INSERT_LIBRARIES` 在；
2. `__XPC_` 两条的值**正好是** `/var/jb/Library/WebKitOverride` 与它下面的 `usr/lib`，与 `0001-systemhook-set-search-paths.patch` 里那两条 `JBROOT_PATH(...)` 拼接结果一致；
3. `launchctl print` 里 `path = /System/Library/...` 仍然成立，即路径读数失败。

这三条同时出现，结论是「补丁运行了，写入的裸名在补丁之后被丢掉」，不是「补丁没运行」。判别只看第 2 条：值是不是覆盖目录。补丁没运行时 `__XPC_` 这两个名字即使在场，值也不会是覆盖目录——覆盖目录这个字符串只由这份补丁写进环境。

对照的「补丁没运行」形态是 `__XPC_` 两条的值指向别处（例如上一轮实验留下的 `/var/jb/Library/Frameworks`），或者四条一个都没有。

### 十二·九 本节各步的执行状态

「本 mission」一列只说我自己的动作。M127 执行过的步骤单独标在最后一列，因为把它们算成「未执行」会掩盖一次真实的设备事故。

| 步骤 | 本 mission | M127 |
| --- | --- | --- |
| 三份 tar 的 sha256、尺寸、成员数与逐成员比对 | **已执行**（本机） | 未做 |
| 六个 dyldhook 成员的 hook token 计数 | **已执行**（本机） | 未做 |
| 两个 `launchdhook` 版本的变量计数（三种口径） | **已执行**（本机） | 未做 |
| 三个成员的依赖加载命令逐切片比对 | **已执行**（本机），逐条相同 | 未做 |
| 三个成员的未定义符号比对 | **已执行**（本机，每切片去表头）：`launchdhook` 273 / 273、hook dylib 0 / 0、`systemhook` arm64 131 / 130 与 arm64e 126 / 125，见十二·三 | 未做 |
| 四个成员（两版各两个）的 cdhash 与 `basebin.tc` 的比对 | **已执行**（本机），含 11 个槽位的反面对照，见十二·十 | 未做 |
| `basebin.tc` 的 28 条 cdhash 核对 | **已执行**（设备，2026-11-25T17:23Z）：原版两份每切片命中，补丁版两份不命中，见十二·五 | 未做 |
| 运行期 `jbctl trustcache info` | **未执行**：需 root，本节在 `mobile` 账户下取数 | 未执行 |
| 用 `verify-basebin-tar.sh` 判定本 tar | **已执行**（本机），退出 1：7 条具体断言失败（6 条 dyldhook + 1 条 `basebin.tc` 的 `(cdhash, hash_type)` 对集合相等）+ 1 条汇总行，见十二·二 | 未做 |
| 把 tar 送到设备 | **未执行** | **已执行**，`/var/mobile/Documents/bb/basebin-lh.tar` |
| `jbctl update basebin` | **未执行** | **已执行**，2026-11-26 00:50:43 |
| 用户空间重启 | **未执行** | **已执行**，由 `jbctl` 触发，随后五次内核 panic |
| 落地字节核对 | **未执行** | 未取到（设备进入 panic 循环） |
| `lldb` 路径读数（十二·八的成功判据） | **未执行** | **未取到，判据记为失败**，见其文档第三节 |

**此刻设备上是出厂 basebin**，`launchdhook` 312848 / `449a9606`，`gen/dyld` 只带 Dopamine 原有的两个 hook。这个状态来自 panic 之后的手动重新越狱，不来自「从未安装」。十二·八的成功判据要求两项同时成立：路径不以 `/System/Library` 开头，且包含 `/Library/WebKitOverride/`。至今没有一次读数把这两项都记下来：`1 1 1 1` 窗口内 `00:28:27` CST 那条通报只写到 `WebKit` #47 与其余六个镜像「all under `/var/jb`」，没有记 `/var/jb` 下面哪一级目录，也没有复测。所以本节的判据不能用于宣布任何结论。

### 十二·十 信任缓存这一节，本 mission 的独立复算

十二·五由 M135 负责改写，本节不重复它的结论，也不修改它。**十二·五的正文以 M135 那版为准**，本节只记录本 mission 自己按 cdhash 复算的读数，用途是交叉核对：两份文档若在同一个文件上得出不同的 cdhash，其中至少一份算错了。

**十二·五已按 M135 那版落地，本节与它不再有矛盾。** 本文件此前有一段并存窗口：十二·五还是更早的按文件 sha1 查表那一版，本节是 cdhash 口径，两者在「原版在不在表里」上给出相反的答案。这次合并把十二·五整段换成了 M135 的 cdhash 口径版本，sha1 口径那一版已删除，所以现在两节说的是同一个量、同一个结论。

M135 那版十二·五发布的 cdhash 与本节下表逐条相同（`launchdhook` 的 `0e59e398…`、`a7438ed3…`、`fe83a746…`、`6e8952fb…`，`systemhook` 的 `dd3f99c4…`、`d3c4e949…`、`8d580b85…`、`bd93fa08…`），两处同时在场也不矛盾。

**取法**：按每个架构切片读出 `LC_CODE_SIGNATURE`（load command `0x1d`），进入它指向的 SuperBlob，走索引取槽位 `0x0`，读 CodeDirectory 偏移 **37** 处的 `hashType`，`1` 取 `SHA1`、`2` 取 `SHA256`，都截到 20 字节。表文件 `basebin.tc` 是 640 字节、版本 `1`、uuid `a3e4647f…`、28 条记录，它自己的 sha256 是 `12bdb75e6962…`。

| 文件 | 切片 | `hashType` | cdhash（前 40 位） | 在 28 条里 |
| --- | --- | --- | --- | --- |
| 原版 `launchdhook` 312848 | arm64 | 2 | `0e59e39881d8ed7152b5102c87fe3fd2d660818b` | 是 |
| 原版 `launchdhook` 312848 | arm64e | 2 | `a7438ed3dc79bcda49ec9434b901bf5a73fbaab9` | 是 |
| 补丁版 `launchdhook` 330144 | arm64 | 1 | `fe83a746623ac9ccb21c32305c750ecbb22833c2` | 否 |
| 补丁版 `launchdhook` 330144 | arm64e | 1 | `6e8952fb386181b0c5edcd0f619db2aa76f290c0` | 否 |
| 补丁版 `launchdhook` 330144 | arm64，槽位 `0x1000` | 2 | `f68f9da38e2e761e91a1a56032c411ac12288902` | 否 |
| 补丁版 `launchdhook` 330144 | arm64e，槽位 `0x1000` | 2 | `6f362b32d2aa3550ebf42bd320d12e08e6a39243` | 否 |
| 原版 `systemhook` 233520 | arm64 | 2 | `dd3f99c4a4ba13daf631e1f2fd1acd0a84883c35` | 是 |
| 原版 `systemhook` 233520 | arm64e | 2 | `d3c4e949ddb149072bfef1d225eabbd4caab28e7` | 是 |
| 补丁版 `systemhook` 234336 | arm64 | 1 | `8d580b8510297956b4071972a11cc1dc05215c09` | 否 |
| 补丁版 `systemhook` 234336 | arm64e | 1 | `bd93fa08208960d6d1f205853e3e385712aa05a8` | 否 |
| 补丁版 `systemhook` 234336 | arm64，槽位 `0x1000` | 2 | `14d05a3f395a5f28d69a2f61e02a9042fe7d5750` | 否 |
| 补丁版 `systemhook` 234336 | arm64e，槽位 `0x1000` | 2 | `d468b1fb963f87126eaa4251e3149ebbf274b601` | 否 |

本节与 M127 那份文档的对应关系要写明出处，因为那份文档此刻不在 `main` 上。M127 的 `docs/ios16-launchdhook-basebin-install-panic.md`（内层分支 `feat/y2-inner-record-the-launchdhook-panic-outcome`，尚未合入 `main`）关于 `launchdhook` 的原文是： <!-- doc-reference: historical -->

> 装进 tar 的补丁版 `launchdhook`（`150270a5…`，330144 字节）两个切片的 cdhash 是 `fe83a746…` 与 `6e8952fb…`，**不在** `basebin.tc` 里。原版那两个切片是 `0e59e398…` 与 `a7438ed3…`，在表里的记录 3 与 19。

上表 `launchdhook` 那六行与这句逐条一致：补丁版的 `fe83a746…`、`6e8952fb…` 与它的两个 `0x1000` 槽位 `f68f9da3…`、`6f362b32…`，原版的 `0e59e398…`、`a7438ed3…`。按 `basebin.tc` 里的记录顺序（从 0 开始数），`0e59e398…` 是第 3 条、`a7438ed3…` 是第 19 条，与上引那句的「记录 3 与 19」相符。

那段引用是 M127 分支上的原文，不是本 mission 的测量。**上文抄进来的目的就是让这一条交叉核对不依赖那个分支是否存在**：值本身由本节自己从设备三份文件按 `hashType` 算出，抄原文只用来指出两处结论相同。M127 合入 `main` 之前，读者在本分支上找不到那个路径，这是预期的。

原版 `systemhook` 的两条也在表里，0 起算分别是第 24 条 `d3c4e949…` 与第 25 条 `dd3f99c4…`。这两个值 M127 没有发布；M135 那版十二·五也列了它们。

**反面对照**：同一套取法作用在设备 `basebin.tc` 里有记录的其他 basebin 文件上，11 个槽位 `0x0` 期望全部命中——`libjailbreak.dylib` 两切片 `4afef8bc…`/`6334958e…`，`jbctl` 两切片 `f5a7287e…`/`68ae65f9…`，`dopamine` 单切片 `4d2be50b…`，`hookd` 两切片 `00b60595…`/`ab5b18f1…`，`boomerang` 两切片 `61124285…`/`03eed9f8…`，`libchoma.dylib` 两切片 `f6ab2aea…`/`4f31e186…`。11 个期望、11 个命中，说明这套取法会读到「在」，不会一律读成「不在」。

**一处与 M127 和 M135 发布范围的差别，记为本节的读数**：补丁版 `systemhook` 与补丁版 `launchdhook` 同形，每个切片也各多一个槽位 `0x1000`，它的 cdhash `14d05a3f…`/`d468b1fb…` 同样不在 28 条里。M127 第 126 行只发布了 `launchdhook` 的 `0x1000` 槽位，M135 那版十二·五也只提 `launchdhook` 的「各多一个 `0x1000` 槽位」。本节不改那两份文档；**本节与十二·五的论证都不依赖 `0x1000` 槽位的个数**，槽位 `0x0` 的命中与否就足以作出本节的全部陈述。

**这个结果不足以解释 panic。** 「补丁版不在 `basebin.tc` 里」证到的只是它不是**加载失败**的充分原因：有不在表里的二进制在这台设备上照常工作过，而 Dopamine 3.0.13 的设备准入走 `pmap_cs_allow_invalid`（`BaseBin/libjailbreak/src/kernel.c:339`，对 arm64e 无条件执行），与这张表的 cdhash 匹配无关。反过来说「与 panic 无关」同样没有依据：补丁版确实不在那 28 条里，而这条链确实参与信任判定，两边不能互推。**panic 的病因在这条轴线上仍记为未知。**

## 十三、把搜索路径送进 app 进程：launchdhook 这一半

`systemhook` 的四个变量只在进程被 `posix_spawn` 时写入。走 XPC 起的服务进程（`WebContent`、`Networking`）能拿到，走 `runningboardd` 启动的 app 进程拿不到，所以这一节先确认谁真正在启动 app，再看现有补丁是否已经覆盖到那个进程。

本章引用 `BaseBin/systemhook/src/common/common.c` 时，行号按打完补丁后的文件给出（510 行 → 620 行），单独标注为官方原行号者除外。

### 十三·一 启动 app 的是 launchd，posix_spawn 拦截器在 launchd 里

三条读数把它钉住，都不依赖 `lldb` 是否能 attach pid 1：

1. `launchd.log` 里 app 的启动记录带 `launch job demand`：

   ```
   (user/501/UIKitApplication:com.google.chrome.ios[7fd1][rb-legacy] [38495]) <Notice>: Successfully spawned Chrome[38495] because launch job demand
   ```

2. app 的 `envp` 里是 `DYLD_INSERT_LIBRARIES=/usr/lib/systemhook.dylib`。整个越狱里只有一处写这个值：`BaseBin/systemhook/src/common/common.h:7` 的 `HOOK_DYLIB_PATH`，写入点是 `common.c:429-435`（打完补丁后的行号，官方原文件里是 `:327-333`）。所以写入方是一个 spawn hook。
3. app 不可能只是继承了 launchd 的环境：`BaseBin/launchdhook/src/main.m:187` 给 launchd 自己的 `environ` 设的是 `JBROOT_PATH("/basebin/launchdhook.dylib")`，不是 systemhook。app 显示的是 systemhook，说明这个值被 hook 换掉了。

`runningboardd` 从不调用 `posix_spawn`，它里面的 `systemhook` 一个变量也写不出去。所以写值的只能是 `BaseBin/launchdhook/src/spawn_hook.c:197` 装的 `__posix_spawn_hook`，也就是运行在 launchd 里的那份 `launchdhook`。上游在同处写明了这一点：`BaseBin/libjailbreak/src/util.c:856`「it has DYLD_INSERT_LIBRARIES set to launchdhook」。

**`lldb attach pid 1` 报 `invalid address` 不能当作「launchdhook 不在 launchd 里」的证据。** 那只说明调试器被 SIP 拒绝，不说明被注入的 dylib 不在。用「仪器看不见」推断「对象不存在」是本项目已经踩过的同一类错误（`env -i` 不能当对照那次）。

### 十三·二 现有补丁已经覆盖 launchdhook，不需要第三个补丁

`BaseBin/launchdhook/Makefile:10` 的依赖行里有 `../systemhook/src/common/*.[cSm]`：

```
$(TARGET): $(wildcard src/*.m src/*.c src/jbserver/*.c ../systemhook/src/common/*.[cSm] ../systemhook/src/envbuf.c ../_external/modules/litehook/src/*.c)
```

所以 `launchdhook` 与 `systemhook` 编译的是同一份 `common.c`，`0001-systemhook-set-search-paths.patch` 的改动同时进入两个 dylib。设备上的 `launchdhook` 与 `systemhook` 都还是原版，补丁在这两个二进制里都还没生效；换成打过补丁的那份即可，不需要新补丁。

### 十三·三 为什么 app 进程里没有任何 dyld 认识的搜索路径

`launchd` 的 `envp` 里没有任何 DYLD 搜索路径变量：2026-11-26 以 `mobile` 身份对 `DYLD_FRAMEWORK_PATH`、`__XPC_DYLD_FRAMEWORK_PATH`、`DYLD_LIBRARY_PATH`、`__XPC_DYLD_LIBRARY_PATH` 逐个 `launchctl getenv`，四个都读回空值；`launchd` pid 1 的 `launchctl print` 也不含 `environment` 段落。设备上当前的 app 只带 `DYLD_INSERT_LIBRARIES`：同一时刻 `Chrome`（pid 16085）与 `MobileSafari`（pid 15609）的 `ps -E` 输出分别是 10 个与 11 个变量，`DYLD` 类只有 `DYLD_INSERT_LIBRARIES=/usr/lib/systemhook.dylib` 这一条，连 `__XPC_` 拼写都没有。这两个进程属主是 `mobile`，`ps -E` 对它们完整打印，不是十三·七「安装后确认」那段说的那种 root 进程读不到的情况；同一输出里 `XPC_SERVICE_NAME` 保留了前缀，说明这个读数没有剥掉 `__XPC_`。

早先读数里 app 带 `__XPC_DYLD_FRAMEWORK_PATH` / `__XPC_DYLD_LIBRARY_PATH`，那是 root 域里一次 `launchctl setenv` 的残留，2026-11-26 01:00:29 CST 重启后已消失。它属于实验污染，不是 launchd 的固有环境，不能据此推出「app 继承这两个名字」。

dyld 只读裸名：`dyld-1042` 的 `ProcessConfig::PathOverrides::addEnvVar`（`P.cpp:1614`，由 `P.cpp:1414` 逐条调用）用 `strncmp` 比对九个规范名，`forEachEnvVar`（`P.cpp:1574-1585`）里没有 `__XPC_` 形式，`gen/dyld` 的字符串表里 `__XPC_DYLD_FRAMEWORK_PATH` 出现 0 次。原版 `launchdhook` 一个裸名都不写，所以 `WebKit` 从共享缓存取，UUID 保持 16.1 的 `743EAFB4`。

XPC 服务进程相反：它们拿到裸名，加载 `/var/jb` 下覆盖目录里的那一代。这一代不绑定某个 UUID：判据是这份 `WebKit` 能在 16.1 上加载，三条性质见十三·七（`LC_BUILD_VERSION` 的 `minos` 不高于 16.1；不链接 `BrowserEngineKit`；强引用的符号由同代 sibling 提供，本设备具体是导出 `_WTFSignpostIndirectLoggingEnabled` 的 `JavaScriptCore`）。`787DFAB1` 是 2026-11-25 那次读数里出现的一代，不是常量。

### 十三·四 补丁写进 app 的 envp 到底是哪些条目

判断依据是 `common.c:153-157` 的 `envbuf_variable_matches`：它用 `strcmp` 比**值**，不只是名字。`get_jbroot()` 返回 `/var/jb`（该路径是指向 preboot 的符号链接），所以补丁要写的值是 `/var/jb/Library/WebKitOverride` 与 `/var/jb/Library/WebKitOverride/usr/lib`。

app 的 `envp` 里四个名字一个都没有（十三·三 的实测），因此 `present` 四项全为 `false`，`allPresent` 为 `false`，补丁四个都写：

| 变量 | app 的 `envp` 里有 | `present` | 补丁动作 |
| --- | --- | --- | --- |
| `DYLD_FRAMEWORK_PATH` | 无 | false | 写入 `/var/jb/Library/WebKitOverride` |
| `__XPC_DYLD_FRAMEWORK_PATH` | 无 | false | 写入同一目录 |
| `DYLD_LIBRARY_PATH` | 无 | false | 写入 `/var/jb/Library/WebKitOverride/usr/lib` |
| `__XPC_DYLD_LIBRARY_PATH` | 无 | false | 写入同一目录 |

结论：app 换完之后四个变量都在，值是同一对目录的两套拼写。dyld 读裸名，所以覆盖生效；`__XPC_` 两个是 `xpcproxy` 那条链的备用入口，在本设备上不起作用（`gen/dyld` 里该拼写出现 0 次），保留不影响任何东西。

`DYLD_INSERT_LIBRARIES` 也会被改写：`envp` 里此时是 launchdhook 的路径，`systemHookAlreadyInserted` 为 0，于是按 `common.c:429-435` 换成 `/usr/lib/systemhook.dylib`。这正是 app 今天已经在用的值。

`jbuserconfig_get_value` 在这个进程里可用：它读 `JBROOT_PATH("/basebin/config.plist")`（`common.c:99`），只查 `DisableJBFrameworkPath` 一个键，文件不存在或读不到时返回 NULL，搜索路径保持开启。

**作用域是每个被 spawn 的进程，不是只有 app 与 helper。** 判定入口是 `spawn_config_for_executable`（`common.c:121-146`），它返回的是一个**黑名单**结果，不是一份点名过的白名单：

- `:125-134`：四条硬编码路径（`GSSCred`、`dataaccessd`、`IDSBlastDoorService`、`MessagesBlastDoorService`）命中时返回 `0`，既不注入也不上信任缓存。
- `:137-143`：用户配置 `ProcessBlacklist` 里的路径命中时返回 `kSpawnConfigTrust`，只上信任缓存、不注入。
- `:145`：其余一律返回 `kSpawnConfigInject | kSpawnConfigTrust`，**默认注入**。

`spawn_exec_hook_common` 在 `:245` 取这个结果，`:304` 只在 `!(spawnConfig & kSpawnConfigInject)` 为真时停止注入。括号不能省：C 里 `!` 比 `&` 结合得紧，写成 `!spawnConfig & kSpawnConfigInject` 就变成另一件事。这个判断只看 `kSpawnConfigInject` 那一位，`spawn_config_for_executable` 又只有三处 `return`（`:134` 返回 `0`、`:141` 返回 `kSpawnConfigTrust`、`:145` 返回 `kSpawnConfigInject | kSpawnConfigTrust`），所以 `spawnConfig` 只取 0、2、3 三种值（`common.h:11-12`：`kSpawnConfigInject = 1 << 0`、`kSpawnConfigTrust = 1 << 1`）：

| `spawnConfig` 取值 | 来源 | `!(spawnConfig & kSpawnConfigInject)` | 注入 |
| --- | --- | --- | --- |
| `0` | `:125-134` 四条硬编码黑名单命中 | 真 | 停 |
| `2`（`kSpawnConfigTrust`） | `:137-143` 用户 `ProcessBlacklist` 命中 | 真 | 停 |
| `3`（`kSpawnConfigInject \| kSpawnConfigTrust`） | `:145` 默认 | 假 | 走 |

`:304` 之后还有三条会关掉注入的条件，同样与「这个进程是不是 WebKit 相关」无关：`_SafeMode` / `_MSSafeMode` 为 `1`（`:309-326`）、`POSIX_SPAWN_PROC_TYPE_DRIVER`（`:328-335`）、`HOOK_DYLIB_PATH` 在设备上不存在（`:337-341`）。`DYLD_INSERT_LIBRARIES` 那一处（`:252-260`）不是停止条件，它只决定 `systemHookAlreadyInserted`，进而影响 `:417-418` 的快路径判断。

所以这次改动**不是**把变量写给「ellekit 过滤器点名的那几个 app」：那个过滤器是黑名单，除四条硬编码路径与用户 `ProcessBlacklist` 之外的每个被 spawn 进程都会拿到四个变量。任务 2 原文里「scoped to the apps the existing ellekit filter already names」如果按字面理解成一份白名单，就要新增一个用不到的配置项；本文按黑名单语义交付，不新增机制。

这条作用域决定了覆盖目录前置条件的严重程度。`十一·二` 的 `:508` 已经写明「搜索路径上的每个名字都会成为每个被 spawn 进程的候选」，两个目录因此必须专用；同样的道理向上提一级：**覆盖目录里放的那一代 `WebKit` 若不能在 16.1 上加载，受影响的是每个被 spawn 的进程，不是只有 app 与 helper**。也就是说下面 `十三·七` 的三条性质是全系统级的前置条件，不是 WebKit 级的。设备当前那一代不满足第 1、2 条，这一句的分量按全系统范围读。

### 十三·五 helper 进程今天走哪条分支：未核，两侧后果都写明

**helper 今天的 `envp` 有没有那四个变量，本仓没有读数。** 这一条是任务 4 的核心，所以先把已知与未知分开。

已知的三件事：

- 今天设备上唯一的两个写入者都是原版：`launchdhook` 449a9606（312848 字节）与 `systemhook` 6f16c545（233520 字节），四个变量名在两个文件里各 0 次 `grep` 命中。所以今天没有任何东西在写这四个名字。
- 全仓唯一的 helper 环境读数是 `docs/ios16-all-18.3-xpc-endpoint-audit.md:209`，它只列两个名字（`DYLD_LIBRARY_PATH`、`DYLD_FRAMEWORK_PATH`），而且同文件 `:205` 说明 pid 69370 是 **Safari 域**，不是 helper。
- `docs/ios16-override-path-alignment.md:217` 明写这条读数在 helper 的 pid 上「还没取过，它本身的首个读数也是待补项」。

未知的那一件：`WebContent`、`Networking` 那两个 pid 的 `launchctl print … environment` 段落。没有这个读数，「四项全为 true、走快速路径」这句话没有依据，所以本文不写它。

**有一条间接证据指向 `allPresent` 为 false。** `allPresent` 要求四项的值都用 `strcmp` 命中 `JBROOT_PATH("/Library/WebKitOverride")` 与 `.../WebKitOverride/usr/lib`（`common.c:153-157` 的 `envbuf_variable_matches`，值在 `:268-269`）。而本 mission 的 helper 读数是 `WebContent`（36478）与 `Networking`（36485）从 `/procursus/Library/Frameworks` 加载 `787DFAB1`——解析目录是 `/var/jb/Library/Frameworks`，不是覆盖目录。解析目录不等于环境变量的值，但一个从 `/var/jb/Library/Frameworks` 解析到 `WebKit` 的进程，不太可能同时持有 `DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride`。这只是推断，不是读数。

**两条分支各自对 helper 做什么**（机制读自打完补丁的 `common.c`，510 → 620 行）：

| 分支 | 触发条件 | 对 helper 的 `envp` 做什么 |
| --- | --- | --- |
| 快速路径（`:417-420`） | `shouldInsertJBEnv && JBEnvAlreadyInsertedCount == 1 && allPresent` | 直接 `orig(&childPid, envp)`，`envp` 原样传给 `posix_spawn` |
| 重建（`:422` 起） | 其余情况 | `envbuf_mutcopy` 复制一份，`shouldInsertJBEnv` 时调用 `jbSearchPathSet`（`:440`） |

重建分支里 `jbSearchPathSet`（`:194-200`）**不是**把覆盖目录前置插入，而是逐项判断：`if (!state->present[i])` 才写。`envbuf_setenv`（`envbuf.c:75-103`）对已存在的键替换值、对不存在的键**追加到 `envp` 末尾**。所以重建分支的实际效果是：

- 已经在且值正确的项不动；
- 已经在但值不同的项被改写成覆盖目录的值；
- 缺席的项追加到末尾，值是覆盖目录的值。

它不重排已有条目，也不改变可执行文件的解析顺序。所以「helper 的可执行文件仍是 `/System` 的 16.1、`Library/Frameworks` 来自 `/var/jb`」这个混合形态无论走哪条分支都保持。

**走重建分支的代价落到加载哪一代上。** helper 的 `DYLD_FRAMEWORK_PATH` 变成 `/var/jb/Library/WebKitOverride` 之后，它解析 `WebKit.framework/WebKit` 时先看这个目录。所以它会加载覆盖目录那一代，而不是它今天加载的 `/var/jb/Library/Frameworks` 那一代（`787DFAB1`）。这就要求覆盖目录那一代满足十三·七开头的三条性质（`minos ≤ 16.1`、不链接 `BrowserEngineKit`、有导出 `_WTFSignpostIndirectLoggingEnabled` 的同代 `JavaScriptCore`）。**如果覆盖目录不满足，helper 会从「能跑」变成「跑不起来」，这是这次改动对已经正常工作的 helper 的真实风险，也是十三·七把前置条件排在最前的原因。**

装后要补的第一个读数就是这个：`launchctl print pid/<WebContent pid>` 与同一个命令对 `<Networking pid>`，看 `environment` 段落有没有那四个名字、值是不是 `.../WebKitOverride`。有读数之后再回头把这一节从「未核」改成实测结论。

`launchdhook` 与 `systemhook` 编译同一份源码，改的是同一段代码，`systemhook` 侧的行为不因为这份二进制同时存在于 launchdhook 而改变。

### 十三·六 校验脚本补的洞

`verify-basebin-tar.sh` 原先只查六个 `dyldhook_merge.*.dylib` 与 `systemhook.dylib`，因此一个 `launchdhook.dylib` 是原版的 tar 会打印 `Result: PASS`。实测用设备自带的 tar 跑旧脚本就是这个结果，而那个 tar 正是设备当前状态。

现在脚本对 `basebin/launchdhook.dylib` 调 `verify-systemhook-search-paths.py --kind launchdhook`，与 `systemhook` 同一套名字和目录断言。`--kind launchdhook` 只放宽一条：`spawn_hook.c:36-37` 对裸 `/usr/lib` 调 `statfs` 判断 fakelib 是否挂载，所以裸根是合法条目，其余三个共享根仍然禁止。

回归用例两个方向都固定了：原版 `launchdhook`（312848 字节，`sha256 449a9606…`，四个名字出现 0 次）必须让脚本退出 1；打过补丁的（330144 字节，`sha256 150270a5…`）必须退出 0。缺成员、`arm64` 侧回退、`/Library/Frameworks` 混入也都各有用例。

同一轮里补上的第二个洞是信任缓存。脚本原先只断言 `basebin.tc` 存在，一个换过成员却留着原版 `basebin.tc` 的 tar 照样打印 `Result: PASS`。现在它调 `verify-basebin-trustcache.py`，要求 `basebin.tc` 与 tar 里各成员切片完全相等，比对的是 `(cdhash, hash_type)` 二元组：少一条就点名该切片，多一条就点名该 entry，摘要对而标签错则单独点名。回归用例七条（对应闸门侧 13 条断言：`test-verify-basebin-artifacts.py` 的 `test_tar_script` 里 `:377` 到 `:452` 之间共 15 条 `check(`，除去 `:378` 的 `gen/dyld` 说明与 `:380` 的 launchdhook 说明，剩下的 13 条都以 `basebin.tc` 为期望）：双 CodeDirectory 成员取 `0x1000` alternate 的 tar 必须通过；同一镜像改取 `0x0` 槽必须失败；把 `0x0` 那个 SHA-1 blob 按 SHA-256 再哈希一次必须失败并点名 `matches no slice the tar ships`；单个 `0x0` 槽、`hashType=1`、没有 alternate 的切片写 SHA-1 摘要必须通过；同一个切片写 SHA-256 摘要必须失败并点名孤儿；同一个切片摘要正确但标签写成 2 必须失败并点名「labelled hash_type 2 … CodeDirectory declares 1」；`basebin.tc` 为空、成员是补丁版的 tar 必须失败并点名 `launchdhook.dylib slice cdhash … is not in basebin.tc`。生成器自身另有用例十条，见下。为什么这个不匹配必须修而不是解释成无害，见十三·八。

那七条里只有「单个 `0x0` 槽、`hashType=1`」这一形状能固定摘要算法。真实数据里所有 `0x1000` alternate 的 `hashType` 都是 2，所以先取 alternate 就把算法选择藏起来了：把 `code_directory_cdhash` 改回硬编码 SHA-256，双 CodeDirectory 的三条用例照样通过，失败的是这个形状的三条断言，加上经生成器传来的第四条，共 4 条 FAIL（见十三·八 的读数）。第四条由生成器经 `member_cdhashes` 复用同一份 cdhash 产生：改校验器的摘要也就改了生成器写出的内容，所以生成器选摘要这一支同样被这个变异钉住。标签那一支由「摘要正确、标签写成 2」这条单独固定：只把校验器的比对改成忽略标签，失败的恰好是这条与它配对的命名断言，共 2 条。

生成器写标签的那一行另有十条断言固定，因为上面七条都只经校验器，不经过生成器。这十条分两组。第一组是 `test_generator` 的六条：它用 `build_code_directory(hash_type=HASH_TYPE_SHA1)` 造一棵只有 `launchdhook.dylib` 的暂存树，跑 `make-basebin-trustcache.py` 后断言它写出 1 条 entry、标签是 `1`、摘要是该 CodeDirectory 的 SHA-1 值、`flags` 为 `0`，且 `verify-basebin-trustcache.py` 接受这个文件。第二组是 `test_generator_without_load_module` 的四条：它在一个把 `SourceFileLoader.load_module` 删掉的子进程里跑同一个生成器，断言删确实生效、生成器退出 0、stderr 不含该方法的 AttributeError、`basebin.tc` 确实写出；这四条固定的是加载方式，与标签字节无关。把 `make-basebin-trustcache.py:97` 的 `bytes([hash_type, ENTRY_FLAGS])` 改回 `bytes([2, ENTRY_FLAGS])`，第一组六条里恰好 2 条 FAIL，第二组四条不受影响：`generator: labels the entry from the CodeDirectory's hashType, not 2 (label 2, expected 1)` 与 `generator: the verifier accepts the file the generator wrote (verifier rc=1)`。

第一组六条里的第一条同时充当读取的守卫：它断言生成器退出 0 且 `basebin.tc` 确实写出，两者只要有一条不成立就 `return`，后面的读取不再执行。没有这个守卫时，生成器退出非零会让 `trustcache_entries` 对不存在的文件抛 `FileNotFoundError`，`main()` 没有捕获它，套件以 traceback 结束，`test_merge_script` 的 15 条断言一条不跑。加守卫后让生成器在 `collect_entries` 之前 `return 1`，读数是 1 条具名 FAIL（`generator: runs on a staging tree and writes basebin.tc`）、0 条 traceback、15 条 `merge:` 断言照常执行。

### 十三·七 交付物：basebin tar 的内容、安装命令与回滚命令

**本节记录产物与命令，不是推荐执行的动作。** 装这份 tar 的那条命令在 2026-11-26 已经两次让设备宕机并需要人工重新越狱：00:50 那次之后 00:51 到 01:00 连续五次内核 panic，05:58 那次设备约 60 秒内停止响应、至 06:16 未恢复。起因是它替换的 `launchdhook.dylib` 正被 `launchd` 映射，时间、panic 原文与出处见文首的警告段。这条路线已被记录为关闭，重新开启需要用户明确授权。下面给出的 sha256、条目数、成员表与重建命令都是可以离线复核的产物读数；紧随其后的安装与回滚命令是记录。

**用外层 gitlink 作合并基准，不要用内层 `main`。** 外层仓库把子模块固定在一个提交上，那个提交可能只活在一条特性分支里，而内层 `main` 未必包含它。基准一律现取：`git ls-tree main WebKitPlayground` 记录的那个 SHA。2026-11-26 这一天的读数是外层 `main` 的 gitlink 为 `75e8695`、内层 `main` 为 `61577b6`，且 `bb12c3f` 至今不在内层 `main` 上（`git merge-base --is-ancestor bb12c3f main` 返回 1，`git rev-list --count 61577b6..bb12c3f` 为 10）。这三个提交号都是会变的读数，`61577b6` 只是「内层 `main` 落后」那次采样的值，不要把它们写进脚本。`bb12c3f` 的 10 个提交带来 `docs/ios16-dyld-identity-and-load-conditions.md`（570 行），而 `build-state.md:997` 仍在引它。

「合并内层 `main` 会删掉这个文件」在 `55260ad` 之前成立，之后是空操作：`55260ad` 合并了 `bb12c3f`，而 `bb12c3f` 已经包含 `61577b6`，所以内层 `main` 现在是本分支内层 tip 的祖先，`merge-tree` 出来的树与 tip 自己的树逐字节相同。取基准当天的读数是 `git merge-base --is-ancestor 61577b6 <基准>` 为 0、`git rev-list --count <基准>..main` 为 0、`git merge-tree --write-tree main <基准>` 与 `git rev-parse <基准>^{tree}` 打出同一个树哈希。下面这段用变量取基准，所以不必每次抄 SHA：

```sh
cd ..                                      # 外层
base=$(git ls-tree main WebKitPlayground | awk '{print $3}')
cd WebKitPlayground
git merge-base --is-ancestor "$base" HEAD; echo "ancestor rc=$?"   # 必须是 0
git diff --name-status "$base"..HEAD | grep '^D'                   # 必须为空
git rev-list --count HEAD..main                                    # 0 即内层 main 没有本分支缺的提交
test "$(git merge-tree --write-tree main HEAD)" = "$(git rev-parse HEAD^{tree})" \
  && echo "inner merge is a no-op" || echo "inner merge changes the tree"
```

两个判据都是读数而不是预测：`ancestor rc` 非 0、或 `diff` 出现 `^D`，才是真告警；`merge-tree` 的树与 `HEAD` 的树不同，说明内层合并不再空操作、需要按合并结果重新核对。基准与内层 `HEAD` 是否相同不构成告警：主检出可以挂在任意提交上，同一份命令在不同检出位置本来就该给出不同基准。

判断合并是否完整仍然要拿外层 gitlink 当基准，因为 `bb12c3f` 不在内层 `main` 上这个读数不会变：用内层 `main` 当基准会把外层已落地的提交算成新增。

下面这些读数可以离线复核，不需要设备：sha256、字节数、条目数、成员哈希与重建命令。

tar 以设备自带的 `Dopamine.app/basebin.tar` 为底，只替换需要换的成员，条目数保持 31：

| 字段 | 值 |
| --- | --- |
| 交付 tar | `/tmp/m125/basebin-m125-full.tar` |
| 交付 tar sha256 | `8d3d4810eb01f6763c58c8cef4cc2546367ea17389fb0efbc660682e7b07f27b` |
| 交付 tar 大小 | 6113280 字节 |
| 回滚 tar | 设备自带 `Dopamine.app/basebin.tar` 的原样拷贝 `/tmp/m125/rollback-device-basebin.tar` |
| 回滚 tar sha256 | `52607d787d01efa34a28815cd522b20b05e7e3d648fe94432171abcac3c9e828` |
| 回滚 tar 大小 | 6082560 字节 |
| 设备来源 | `/var/containers/Bundle/Application/5A377821-2DBD-46F2-92E7-34D59B163B84/Dopamine.app/basebin.tar` |

重建方法（两次运行、以及在一个空目录里从头重跑，都得到同一 sha256）：

```sh
cd /tmp/m125
rm -rf stage && mkdir stage && tar -xf rollback-device-basebin.tar -C stage
for f in launchdhook.dylib systemhook.dylib dyldhook_merge.arm64e.iOS16-17.dylib \
         dyldhook_merge.arm64.iOS15.dylib dyldhook_merge.arm64.iOS16-17.dylib \
         dyldhook_merge.arm64.iOS18+.dylib dyldhook_merge.arm64e.iOS15.dylib \
         dyldhook_merge.arm64e.iOS18+.dylib; do
  cp -p "cix/basebin/$f" "stage/basebin/$f"; chmod 755 "stage/basebin/$f"
done
# regenerate the trustcache from the members just written (十三·八)
python3 WebKitPlayground/dopamine-basebin/make-basebin-trustcache.py stage
# pin the tc timestamp to the stock one, so the tar is byte-reproducible
python3 - <<'PY'
import os, tarfile
stock = tarfile.open('rollback-device-basebin.tar').getmember('basebin/basebin.tc')
os.chmod('stage/basebin/basebin.tc', 0o644)
os.utime('stage/basebin/basebin.tc', (stock.mtime, stock.mtime))
PY
cd stage && tar --sort=name --owner=0 --group=0 --numeric-owner -cf ../basebin-m125-full.tar basebin
```

替换后的成员与三份读数（设备自带 tar、本 tar、设备当前实际文件）：

| 成员 | 设备自带 tar | 本 tar | 设备当前 |
| --- | --- | --- | --- |
| `launchdhook.dylib` | `449a96068dbc` | `150270a5f2e6` | `449a96068dbc` |
| `systemhook.dylib` | `6f16c545abda` | `d7045cd4850e` | `6f16c545abda` |
| `dyldhook_merge.arm64e.iOS16-17.dylib` | `1e90c5a38405` | `9fb3b9c0e2ae` | `1e90c5a38405` |
| `dyldhook_merge.arm64e.iOS15.dylib` | 原版 | CI 构建 | 原版 |
| `dyldhook_merge.arm64.iOS15.dylib` | 原版 | CI 构建 | 原版 |
| `dyldhook_merge.arm64.iOS16-17.dylib` | 原版 | CI 构建 | 原版 |
| `dyldhook_merge.arm64e.iOS18+.dylib` | 原版 | CI 构建 | 原版 |
| `dyldhook_merge.arm64.iOS18+.dylib` | 原版 | CI 构建 | 原版 |
| `basebin.tc` | `12bdb75e6962` | 重建，见十三·八 | `12bdb75e6962` |

`systemhook.dylib` 与 `dyldhook_merge.arm64e.iOS16-17.dylib` 取 CI 构建里的补丁版，因为设备当前是出厂字节：`/var/jb/basebin` 下 22 个文件与 `Dopamine.app/basebin.tar` 逐位相同，`systemhook.dylib` 是 233520 字节的 `6f16c545`，`dyldhook_merge.arm64e.iOS16-17.dylib` 是 74352 字节的 `1e90c5a3`。以自带 tar 为底会把这三处都留在原版。

其余**五个** `dyldhook_merge` 成员取 CI 构建：`arm64e.iOS15`、`arm64.iOS15`、`arm64.iOS16-17`、`arm64e.iOS18+`、`arm64.iOS18+`。`verify-dyldhook-merge.sh` 要求每个切片都带两个 override hook，设备自带 tar 里这五个是原版、不带。这台设备只用 `arm64e.iOS16-17`，其余五个不会被加载，替换它们只影响校验结果，不影响运行。

**安装前的前置条件是覆盖目录里放着一代能在 16.1 上加载的 `WebKit`，并放一代能提供它所需符号的 `JavaScriptCore`。** `docs/ios16-override-path-alignment.md:127` 记录：app 进程除 basebin 给的目录外没有别的 `/var/jb` 候选；`build-state.md:232` 记录覆盖目录不存在时 dyld 打印的 `found:` 是 `dylib-from-cache`，即回落到共享缓存里的 16.1。所以只装这个 tar 而不建覆盖目录，app 只会拿到一个不存在的搜索目录并回落到 16.1，这一改动不产生任何可见变化。

「能在 16.1 上加载」由三条性质决定，不是由 UUID 决定，也不是由前两条就能定：

1. **`LC_BUILD_VERSION` 的 `minos` 不高于 16.1。** `dyld` 拒绝 `minos` 高于当前系统的镜像，报错原话是 `built for iOS 18.5 which is newer than running OS`；这条原话取自 2026-11-26 那次会话里对同一 UUID 的 `dlopen` 记录，没有随仓库提交。
2. **不链接 `BrowserEngineKit`。** 该 framework 在 `/System/Library/Frameworks` 下不存在，链接它的镜像在依赖解析阶段找不到。
3. **它强引用的每个符号都能由同代 sibling framework 提供。** 本设备具体到 `JavaScriptCore`：`WebKit` 对 `_WTFSignpostIndirectLoggingEnabled` 是**强**未定义引用，16.1 的系统 `JavaScriptCore` 不导出它，`dyld` 在 `dyld4::prepare` 阶段直接 `halt`。崩溃原文在 `build-state.md:558-562`（`Symbol not found: _WTFSignpostIndirectLoggingEnabled` / `Referenced from: <787DFAB1-…> /Volumes/VOLUME/*/WebKit.framework/WebKit` / `Expected in: <D309AA36-…> /System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore` / `dyld4::prepare → dyld4::halt → abort_with_payload`），判定在 `build-state.md:631`。

三条里前两条可以从 `WebKit` 这一个文件读出来，第三条读不出来：它取决于同目录里放了哪个 `JavaScriptCore`，所以它是**目录**的性质，不是文件的性质。

「同代」在这里不是形容词，它由可读的数字定义：sibling 自己也必须满足第 1、2 条，即它自己的 `LC_BUILD_VERSION` 的 `minos` 不高于 16.1、且它自己 `BrowserEngineKit` 引用为 0，同时它导出 `WebKit` 需要的那个符号。只验「导出符号」不够：dyld 解析 `WebKit` 的导入时会先按 sibling 自己的 `minos` 判它能不能进这个进程，`minos` 高于 16.1 就拒绝，`dyld4::prepare` 一样死。也就是说，「sibling 导出符号」与「sibling 自己能在 16.1 上加载」是两件事，验收必须两件都量。本机只找到一份 `JavaScriptCore`（`minos 16.1.0`），没有 `minos` 更高的样本可测，这一段是机制陈述而不是实读。

本机实读（自写 Mach-O 解析器，2026-11-26）落在 `webkit-rootless-rpath-lcid_18.3_arm64.deb` 上的这一对是合格样本：

| 文件 | 字节 | `minos` | `sdk` | `BrowserEngineKit` 引用 | 该符号 |
| --- | --- | --- | --- | --- | --- |
| `JavaScriptCore.framework/JavaScriptCore` | 38007776 | 16.1.0 | 18.5.0 | 0 | 1 处（定义） |
| `WebKit.framework/WebKit` | 50552048 | 16.1.0 | 18.5.0 | 0 | 2 处 `grep` 命中，都在 `__LINKEDIT`，是同一个导入：chained-fixups 的导入名池（`0x10ccc2f`）+ 字符串表（`0x1b0084e`）各一次；符号表条目另在 `0x1ac1bf8` |

注意 `sdk 18.5.0` 不构成问题：判定看的是 `minos`，这份 `JavaScriptCore` 的 `minos` 是 16.1.0。反过来说，只读 `sdk` 会把它误判成 18 代。

`WebKit` 对 `_WTFSignpostIndirectLoggingEnabled` 的强引用，与它为什么必须靠 sibling 提供，见 `build-state.md:558-562` 的崩溃原文（`Symbol not found: _WTFSignpostIndirectLoggingEnabled` / `Referenced from: <787DFAB1-…> /Volumes/VOLUME/*/WebKit.framework/WebKit` / `Expected in: <D309AA36-…> /System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore` / `dyld4::prepare → dyld4::halt → abort_with_payload`）与 `build-state.md:631` 的判定。

**设备当前这一代不满足第 1、2 条，第 3 条未核；按 `十三·四` 的作用域，这是全系统级的缺陷，不是 WebKit 级。** 2026-11-26 只读实测：`/var/jb/Library/WebKitOverride/WebKit.framework/WebKit` 是 51654688 字节、`sha256 a5eadac56c8155ce…`、`LC_UUID 7e97b496-db02-3e46-9799-c4bdec869e8e`、`LC_BUILD_VERSION minos 18.5.0 sdk 18.5.0`，`BrowserEngineKit` 引用 5 处（其中绝对路径 2 处）；`/var/jb/Library/Frameworks/WebKit.framework/WebKit` 与它是同一个 inode（60588），即同一份字节。`minos 18.5.0` 已高于 16.1，5 处 `BrowserEngineKit` 引用也在，所以第 1 条与第 2 条都不满足。第 3 条的状态是「未核」而不是「已知不满足」：`build-state.md:574-583` 记录 2026-11-25 那次往覆盖目录里放过同代 `JavaScriptCore` 并加载成功（镜像 #892），而 2026-11-26 那次只读实测只读了 `WebKit` 与 `Frameworks` 下的副本，没有读覆盖目录里的 `JavaScriptCore`，所以今天它还在不在没有读数。装前必须按下面第 1 条的第四条重新核一遍，不能假定它还在。这是装前必须换到 `minos ≤ 16.1` 那一代、并确认同代 `JavaScriptCore` 同在的两件事，与本次 tar 无关。

**严重程度要按作用域算。** `十三·四` 记的作用域是每个被 spawn 的进程（`common.c:121-146` 的黑名单默认注入），所以覆盖目录里一代加载不了的 `WebKit` 影响的不是只有 app 与 helper：任何被 spawn、且搜索路径里先命中这个目录的进程都会拿到它。这也是 `十一·二`「搜索路径上的每个名字都会成为每个被 spawn 进程的候选」那条理由向上一级：候选集合收窄到只放需要覆盖的五个 framework 与两个 dylib，出问题的面才是这五个 framework 而不是整个 `/var/jb/Library/Frameworks`。

`install-webkit-override.sh` 的 `preflight_sources` 只检查各 framework 的二进制与 `Info.plist` 是否存在，不读 `minos`，不查 `BrowserEngineKit`，也不解析符号，所以这三条都要手工核，脚本不会拦。

**对照：两个不同的 UUID 都满足前两条必要条件。** 本机 `/tmp/p30deb/g3/WebKit` 是 `787dfab1-4de3-3568-9923-c9409791b728`、`minos 16.1.0`、50758784 字节；`/tmp/p30deb/g4/WebKit` 是 `84054cd9-a324-3759-b82c-6eaa5f157ce3`、`minos 16.1.0`、50797584 字节。两者 `BrowserEngineKit` 引用都是 0，所以 UUID 不是判据。但它们**只满足第 1、2 条**，不满足第 3 条：`g3` 与 `build-state.md:559` 那份崩溃报告是同一 UUID、同一字节数（`build-state.md:904`、`:953` 记该代 50758784 字节），两者对 `_WTFSignpostIndirectLoggingEnabled` 都是 `type=0x01`、`desc=0x2d00` 的强未定义引用（`N_WEAK_REF` 0x40 与 `N_WEAK_DEF` 0x80 都清零），都在库序号 45 上指向 `JavaScriptCore`。它们要进 16.1 的 app 进程，仍必须带同代 `JavaScriptCore`。

三条的符号读数（2026-11-26 本机自写 Mach-O 解析器读出，不采信二手结论）：

| 二进制 | UUID | `minos` | 该符号 `n_type` | `n_sect` | `n_desc` | 序号 45 指向 |
| --- | --- | --- | --- | --- | --- | --- |
| `/tmp/p30deb/g3/WebKit` | `787dfab1…` | 16.1.0 | `0x01` 未定义 | 0 | `0x2d00` | `LOAD /System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore` |
| `/tmp/p30deb/g4/WebKit` | `84054cd9…` | 16.1.0 | `0x01` 未定义 | 0 | `0x2d00` | 同上 |
| `webkit-rootless-rpath-lcid_18.3_arm64.deb` 里的 `WebKit` | `ddc9e813…` | 16.1.0 | `0x01` 未定义 | 0 | `0x2d00` | `LOAD @rpath/JavaScriptCore.framework/JavaScriptCore` |
| 同 deb 的 `JavaScriptCore` | — | 16.1.0 | `0x0f` 定义 | 35 | `0x0000` | 定义在 `__DATA,__common`，地址 `0x162c004` |

本地 deb 的 `WebKit` 用 `@rpath` 而不是绝对路径，它的 `LC_RPATH` 是 `/var/jb/Library/Frameworks` 与 `/var/jb/usr/lib`，所以 `JavaScriptCore` 从这两个目录取。`g3`、`g4` 写的是 `/System/...` 绝对路径，靠 `getFrameworkPartialPath` 把它归约成 `JavaScriptCore.framework/JavaScriptCore` 再拼到 `DYLD_FRAMEWORK_PATH` 下（本文第三节复刻过这段归约）。两条路都要求同代 `JavaScriptCore` 与 `WebKit` 落在同一个被搜索的目录里。

安装命令（**未执行，也不构成执行建议**。`jbctl update basebin` 会替换 `launchdhook.dylib` 并触发 `reboot3(RB2_USERREBOOT)`，屏幕上所有应用退出；2026-11-26 00:50 那次之后 00:51 到 01:00 连续五次内核 panic，05:58 那次设备约 60 秒内停止响应、至 06:16 未恢复，两次都只能人工重新越狱，见文首的警告段）：

```sh
scp /tmp/m125/basebin-m125-full.tar mobile@192.168.2.136:/var/mobile/Documents/basebin.tar
ssh -t mobile@192.168.2.136 'echo "<password>" | sudo -S -p "" /var/jb/basebin/jbctl update basebin /var/mobile/Documents/basebin.tar'
```

回滚命令（同样会替换 `launchdhook.dylib`，同样有文首警告段记录的宕机风险；旧 tar 只改变装进去的字节，不改变安装动作）：

```sh
scp /tmp/m125/rollback-device-basebin.tar mobile@192.168.2.136:/var/mobile/Documents/basebin.tar
ssh -t mobile@192.168.2.136 'echo "<password>" | sudo -S -p "" /var/jb/basebin/jbctl update basebin /var/mobile/Documents/basebin.tar'
```

安装后确认三件事，前两件用两个读数互验：

**不要用 `uiopen` 启动 `MobileSafari` 来验收。** 塔台 2026-11-26 02:27–02:34 CST 实测：`uiopen` 启动 `MobileSafari` 一律失败（进程不出现、无崩溃日志），把过滤器四个 plist 全部改名禁用后仍失败，把 deb 回滚到 `620.2.4-20261120204509` 后仍失败。这是 SpringBoard 侧状态，与 WebKit 无关。也不要拿 `ps -E` 当主读数：它读的是初始栈 `envp`，对 root 拥有的 pid 一律打印 0 条变量，曾经的「`runningboardd` 零 DYLD 变量」就是这条权限假象。

1. **覆盖目录与内容先查。** 前两条性质对 `WebKit` 与 `JavaScriptCore` 两个文件都要成立，逐条量：`/var/jb/Library/WebKitOverride/WebKit.framework/WebKit` 存在；它自己的 `LC_BUILD_VERSION` 的 `minos` 不高于 16.1（高于 16.1 时 dyld 直接拒绝，与被覆盖的对象无关）；它自己的 `BrowserEngineKit` 引用为 0；它的 `sha256` 与 `/var/jb/Library/Frameworks/WebKit.framework/WebKit` 相同，说明覆盖目录放的就是这一代而不是别的拷贝。然后同一个 sibling 也照这三条量一遍：`JavaScriptCore.framework/JavaScriptCore` 在覆盖目录与 `/var/jb/Library/Frameworks` 下都存在、两份 `sha256` 相同、它自己的 `minos` 不高于 16.1、它自己的 `BrowserEngineKit` 引用为 0、且 `grep -a -c _WTFSignpostIndirectLoggingEnabled` 命中非 0。最后这一条是第 3 条性质的落地检查，缺它时前面全过而 app 仍会死在 `dyld4::prepare`；只验符号不验 sibling 自己的 `minos` 时，一份 `minos 18.5.0` 但导出该符号的 `JavaScriptCore` 也会让这一步判成通过，而 dyld 导入时照样拒绝。UUID 只作记录，写进下表说明本次装的是哪一代，不写成常量断言。这一条排在最前，因为覆盖目录不在时后面两条必然失败，原因与本次改动无关。
2. **app 进程里 WebKit 的实际来源。** 两个读数互验：一个用带 `DYLD_PRINT_LIBRARIES=1` 的直接 exec 看 dyld 打印的解析路径，一个用 `lldb -p <pid> -o "image list"` 看活进程的镜像表。只取前者会得到假阳性：塔台实测打印里出现了 `/var/jb` 那份 `WebKit`（UUID `7E97B496-DB02-3E46-9799-C4BDEC869E8E`），而同一进程的 `image list` 里查该 UUID 命中 0 次。判据是活进程镜像表里 `WebKit.framework/WebKit` 的路径在 `/var/jb` 下，且该镜像的 `minos` 不高于 16.1；UUID 记下实际值是哪一代，不与某个常量比对。同一个 `image list` 里也要能看到 `/var/jb` 下的 `JavaScriptCore.framework/JavaScriptCore`，且它自己的 `minos` 同样不高于 16.1，否则第 3 条性质没有兑现。打印里多出一份不算数。
3. **helper 不回退。** `WebContent`、`Networking` 的 `image list` 里 `WebKit.framework/WebKit` 仍在 `/var/jb` 下、`minos` 不高于 16.1，与第 1 条读到的是同一代。这项读数源自 2026-11-25 那次记录（当时该代是 `787DFAB1`），不是常量；若装后读到别的 UUID，先按第 1 条的三条性质判定它能不能加载，再判断是否回退。

验收用的命令：

```sh
# 1. 覆盖目录内容：两个文件各自的 minos、BrowserEngineKit 引用、sha256、符号
ssh mobile@192.168.2.136 'ls -l /var/jb/Library/WebKitOverride/WebKit.framework/WebKit /var/jb/Library/WebKitOverride/JavaScriptCore.framework/JavaScriptCore'
ssh mobile@192.168.2.136 'python3 - /var/jb/Library/WebKitOverride/WebKit.framework/WebKit /var/jb/Library/WebKitOverride/JavaScriptCore.framework/JavaScriptCore <<"PY"
import struct, sys
for path in sys.argv[1:]:
    d = open(path, "rb").read()
    if struct.unpack_from("<I", d, 0)[0] != 0xfeedfacf:
        print(path, "not a thin 64-bit Mach-O"); continue
    n = struct.unpack_from("<I", d, 16)[0]; p = 32; minos = "?"
    for _ in range(n):
        c, s = struct.unpack_from("<II", d, p)
        if c == 0x32:
            m = struct.unpack_from("<I", d, p + 12)[0]
            minos = "%d.%d.%d" % ((m >> 16) & 0xffff, (m >> 8) & 0xff, m & 0xff)
        p += s
    print("%s minos=%s BrowserEngineKit=%d symbol=%d" % (
        path.rsplit("/", 1)[-1], minos,
        d.count(b"BrowserEngineKit"),
        d.count(b"_WTFSignpostIndirectLoggingEnabled")))
PY'
ssh mobile@192.168.2.136 'sha256sum /var/jb/Library/WebKitOverride/WebKit.framework/WebKit /var/jb/Library/Frameworks/WebKit.framework/WebKit /var/jb/Library/WebKitOverride/JavaScriptCore.framework/JavaScriptCore /var/jb/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore'

# 2. 直接 exec，不带 uiopen；先记 dyld 打印，再对同一进程读镜像表
ssh mobile@192.168.2.136 'cd /Applications/MobileSafari.app && DYLD_PRINT_LIBRARIES=1 ./MobileSafari 2>&1 | grep -i "webkit.framework/WebKit" | head'
ssh mobile@192.168.2.136 'lldb -b -o "process attach --pid $(ps ax | grep -F MobileSafari.app/MobileSafari | grep -v grep | awk "{print \$1}" | head -1)" -o "image list -o -f" -o detach -o quit 2>/dev/null | grep -E "WebKit.framework/WebKit$|JavaScriptCore.framework/JavaScriptCore$"'
```

第一条命令要在两个文件上都打印出 `minos=16.1.0 BrowserEngineKit=0`；`JavaScriptCore` 那一行还要 `symbol` 非 0。任何一行 `minos` 高于 16.1 或 `BrowserEngineKit` 非 0，这一步就不通过，与 `WebKit` 那一行是否合格无关。注意别用 `sdk` 代替 `minos`：本机合格样本的 `sdk` 是 `18.5.0`，`minos` 才是 `16.1.0`。

第三条同样对 `com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent` 的 pid 跑一遍 `image list`。

`grep -a -c` 对 38007776 字节的 `JavaScriptCore` 命中 1 是本机在 `webkit-rootless-rpath-lcid_18.3_arm64.deb` 那份上读到的值；命中 0 说明放进去的不是这一代。整数命中数只能说明字符串在，符号表里的定义还要另看：本机用 `rabin2 -s` 读同一份时该符号是 `GLOBAL NOTYPE 0x0162c004`，`n_type=0x0f`、`n_sect=35`，落在 `__DATA,__common` 段内（地址 `0x162c000`、长度 72328）。字符串命中数不区分「定义」与「引用」：同一 deb 的 `WebKit` 也命中 2 处，但那两处都在 `__LINKEDIT`，指向同一个未定义导入，不是定义。

### 十三·八 信任缓存：为什么必须按交付的成员重新生成 `basebin.tc`

`basebin.tc` 不是描述性文件，它是内核信任缓存的输入。`update.m:32-39` 在替换成员**之前**把它上传为 `BASEBIN_TRUSTCACHE_UUID`；`DOJailbreaker.m:348` 每次越狱也上传同一份。之后没有任何一步会按 `/var/jb/basebin` 里的实际文件重算它（`jb_trustcache_add_directory` 在 `BaseBin/` 与 `Application/` 里没有任何调用点）。所以 tar 里的 `basebin.tc` 与实际成员不一致时，内核信任的是另一批二进制。

stock `basebin.tc` 的覆盖范围是实测出来的，不是从注释读来的。解析它的 28 条 entry，在每个成员上按切片的 CodeDirectory 自己的 `hashType` 字节（偏移 37：`1` 是 SHA-1、`2` 是 SHA-256）算 cdhash，逐条对应：

| 项 | 读数 |
| --- | --- |
| entry 数 | 28 |
| 覆盖的成员数 | 16 |
| 覆盖的成员 | `MachOMerger`、`boomerang`、`dopamine`、`fallback/CydiaSubstrate.framework/CydiaSubstrate`、`forkfix.dylib`、`hookd`、`idownloadd`、`jbctl`、`launchdhook.dylib`、`libchoma.dylib`、`libjailbreak.dylib`、`libxpf.dylib`、`opainject`、`rootlesshooks.dylib`、`systemhook.dylib`、`watchdoghook.dylib` |
| 不在其中的成员 | 六个 `dyldhook_merge.*.dylib`，与 `BaseBin/Makefile:100` 的注释一致（「dyldhook dylibs do not need to be added」） |

stock `launchdhook.dylib` 的两个切片 cdhash 是 `0e59e39881d8ed7152b5102c87fe3fd2d660818b` 与 `a7438ed3dc79bcda49ec9434b901bf5a73fbaab9`，都在 28 条里。替换后的 `launchdhook.dylib`（`150270a5…`）两个切片 cdhash 是 `f68f9da38e2e761e91a1a56032c411ac12288902` 与 `6f362b32d2aa3550ebf42bd320d12e08e6a39243`，都不在。`systemhook.dylib` 同样：stock 的 `dd3f99c4a4ba13daf631e1f2fd1acd0a84883c35`、`d3c4e949ddb149072bfef1d225eabbd4caab28e7` 在，替换后的 `14d05a3f395a5f28d69a2f61e02a9042fe7d5750`、`d468b1fb963f87126eaa4251e3149ebbf274b601` 不在。这两个补丁版成员每个切片带两个 CodeDirectory：槽 `0x0` 是 `ht=1` 的 SHA-1 blob，槽 `0x1000` 是 `ht=2` 的 SHA-256 blob，信任缓存只收 `0x1000` 那一个，所以上列值都是 SHA-256 的。把 `0x0` 那个 SHA-1 blob 按 SHA-256 再哈希一次会得到 `20dcc827a93dafaf540c151e8962fff565e582f1`、`737d23564396d11f3be020d48327bd78bc7781f3`、`8629ee9838e164e74a3600f50d9faddddc615571`、`b0d2a727d3739e24322fe281f22d383159ba87a8` 这四个值，内核不会算出它们，早先一版生成器正是这么写的（见下）。

保留 stock `basebin.tc` 的后果是 `jbctl update basebin` 上传一个描述 4 个已不在 tar 里的切片的信任缓存，而被替换的 4 个切片一个都没被覆盖（这一步只有在执行安装命令时才发生，而那条命令会让设备宕机，见文首警告段）。所以本 tar 的 `basebin.tc` 按交付目录重新生成，规则与 `BaseBin/Makefile:96-98` 的 `trustcache create .build/basebin.tc .build` 相同：遍历成员，每个切片出一条 entry，摘要与 `hash_type` 标签都取该 CodeDirectory 的同一个 `hashType` 字节（偏移 37，`1` 用 SHA-1、`2` 用 SHA-256），双 CodeDirectory 的切片取 `0x1000` alternate 那一条，按 cdhash 升序排列。

| 项 | stock | 本 tar |
| --- | --- | --- |
| entry 数 | 28 | 28 |
| 移除的 entry | — | 4 条（stock `launchdhook` 2 + stock `systemhook` 2） |
| 新增的 entry | — | 4 条（补丁版 `launchdhook` 2 + 补丁版 `systemhook` 2） |
| UUID | `a3e4647ff47e46d5a67e53744cb782da` | `084830318de3c6019c723669feadc129` |
| 文件 sha256 | `12bdb75e696230aa89c941a1e045158341582fb904f27831f42acb8a59878739` | `cabc19f40e5e3be3ca1bade23c6bda3102fbde0f4801630e0bd65723726f00e0` |
| 生成命令 | 上游 `trustcache create`（不在仓库内） | `dopamine-basebin/make-basebin-trustcache.py` |

条目数不增不减的原因：两个文件各 28 条，交集 24 条，被换掉的 4 个 stock 切片换成 4 个补丁版切片。28 条 entry 的 `hash_type` 字节都是 2、`flags` 都是 0，因为被选中的 28 个 CodeDirectory 全部声明 `hashType=2`。早先一版生成器把每个 CodeDirectory 一律按 SHA-256 算，给两个补丁版成员各多出两个 entry（`0x0` 槽的 SHA-1 blob 按 SHA-256 算出来的值），于是那一版交付 tar 的 `basebin.tc` 是 32 条：28 条能对上真实切片，4 条是内核不会计算的孤儿值。`verify-basebin-trustcache.py` 现在按集合相等判定，就是为拦住这种「超集」形态——只查覆盖的检查会被它骗过。

每条 entry 的 `hash_type` 标签取自被选中 CodeDirectory 的同一个 `hashType` 字节，不是常量。`update.m:32-39` 调 `trustcache_file_build_from_path`（`trustcache.c:396-420`）把这个文件整份读进内核再上传，条目的标签字节原样进内核，不会按摘要重算。所以「SHA-1 摘要 + 标签 2」是一种独立缺陷，校验器把它单列为 `mislabelled`，与「未覆盖切片」「孤儿 entry」并列计数。

UUID 由 cdhash 集合的 sha256 前 16 字节派生，不是随机值，目的是让两次构建得到同一份文件。上游每次建都随机（`_trustcache_file_init` 调 `uuid_generate`），内核只把它当标识，不参与查找。

这条规则可复核，用上游 CI 树当参照。生成器是 `dopamine-basebin/make-basebin-trustcache.py`，校验器是 `dopamine-basebin/verify-basebin-trustcache.py`，两者共用同一份 cdhash 计算：生成器加载校验器的 `member_cdhashes`。上游 CI 树需要信任的 16 个成员共 53 个 CodeDirectory，这棵树能区分「每个切片只出一条」与「每条 CodeDirectory 都出一条」：

```sh
mkdir -p cix && tar -xf basebin-ci.tar -C cix
python3 dopamine-basebin/make-basebin-trustcache.py cix /tmp/tc_check.bin
python3 -c "
import struct
stock = open('cix/basebin/basebin.tc','rb').read()
regen = open('/tmp/tc_check.bin','rb').read()
n = struct.unpack_from('<I', stock, 20)[0]
m = struct.unpack_from('<I', regen, 20)[0]
print(n, m, [stock[24+i*22:24+i*22+20] for i in range(n)]
          == [regen[24+i*22:24+i*22+20] for i in range(m)])
"
```

实测输出 `28 28 True`：条数、顺序、每个 cdhash 都相同，只有 UUID 不同。这次比对固定的是「每个切片只出一条」与「双 CodeDirectory 取 `0x1000` alternate」这两条规则。上游 CI 树需要信任的 16 个成员共 53 个 CodeDirectory，分布是 `(0x0,1)` 25 个、`(0x0,2)` 3 个、`(0x1000,2)` 25 个；如果改成每个 CodeDirectory 都出一条，同一棵树得到 53 条，与上游 28 条对不上。

摘要算法这一条**不由这次比对固定**。把算法固定成 SHA-256、保留每切片一条与 `0x1000` 优先，同一棵树同样得到 28 条且与上游同序相同，因为所有 `0x1000` 槽的 `hashType` 都是 2。固定算法选择的是 `test-verify-basebin-artifacts.py` 里那条「单个 `0x0` 槽、`hashType=1`、没有 `0x1000` alternate」的用例：把 `code_directory_cdhash` 改回硬编码 SHA-256，那条用例立即失败，并点名 SHA-256 摘要 `matches no slice the tar ships`。

设备自带 tar 只能做更弱的比对：它需要信任缓存的 16 个成员共 28 个 CodeDirectory，`hashType` 全是 2，两种算法在它上面读数相同。跑 `make-basebin-trustcache.py cmpa /tmp/tc_check.bin` 也得到 `28 28 True`，那次一致不能区分算法。

`verify-basebin-tar.sh` 原先只断言 `basebin.tc` 存在，不断言它与 tar 里的成员一致，所以一个「换了成员、留着 stock tc」的 tar 会打印 `Result: PASS`。现在脚本调 `verify-basebin-trustcache.py`，要求 `basebin.tc` 与 tar 里各成员切片的 `(cdhash, hash_type)` 完全相等。三种偏离各自点名并都退出 1：未覆盖的切片、匹配不到任何切片的 entry、摘要正确但标签错误的 entry。

摘要算法与标签这两支各自被一条用例固定，读数如下。把 `code_directory_cdhash` 改回硬编码 SHA-256（保留 `(digest, hashType)` 的返回形状与槽位选择），`test-verify-basebin-artifacts.py` 立即 4 条 FAIL：`a lone SHA-1 CodeDirectory with its SHA-1 cdhash passes`、`that SHA-256 digest is named as an orphan`、`the mislabelled entry is named as such`、`generator: writes the SHA-1 digest the label claims (85e07834… vs baa262f1…)`。第四条经生成器传来：`make-basebin-trustcache.py:85` 从 `_verifier.member_cdhashes` 取 cdhash，改校验器的摘要也改了生成器写出的内容，于是生成器选摘要这一支同样被这个变异钉住。把校验器的比对改成忽略标签（覆盖与孤儿都只按摘要判），恰好 2 条 FAIL：`a SHA-1 cdhash labelled hash_type 2 is rejected` 与它的命名断言。两次改回原状后都是 `all cases passed`。

### 十三·九 为什么改写必须在 dyld 路径解析阶段从进程内部发生

一句话判据：**平台签名进程对 `DYLD_FRAMEWORK_PATH` 不生效，构造函数里的 `dlopen` 只会映射出第二份，两者都不能把 app 的 `WebKit` 换成 `/var/jb` 那一代。** 能让 app 换库的只有一条路：在 dyld 完成路径解析之前，由 `posix_spawn` 那一刻交给子进程的 `envp` 把搜索目录送进去。这就是本分支改 `launchdhook` 而不是改过滤器的原因。

第一条实测：直接 exec，环境变量给到 `/var/jb/Library/Frameworks`。

| 读数 | 结果 |
| --- | --- |
| 启动方式 | `DYLD_FRAMEWORK_PATH=/var/jb/Library/Frameworks DYLD_PRINT_LIBRARIES=1 /Applications/MobileSafari.app/MobileSafari` |
| `WebKit.framework/WebKit` 解析位置 | `/System/Library/Frameworks/WebKit.framework/WebKit`，镜像 **#51**，UUID `743EAFB4-D052-3C44-9307-9246B559B7C0` |
| `WebCore` 解析位置 | `/System/Library/Frameworks/WebCore.framework/WebCore`，镜像 **#416** |
| `/var/jb` 份 `WebKit` 的 UUID（2026-11-26 只读实测，该目录当时是 18.5-minos 那一代） | `7E97B496-DB02-3E46-9799-C4BDEC869E8E`，`minos 18.5.0`，出现在 `DYLD_PRINT_LIBRARIES` 打印里 |
| 对活进程 `lldb -p <pid> -o "image list"` 查该 UUID | 命中 **0 次** |

打印里有、活进程镜像表里没有，这一对读数说明打印不能单独作为判据。该镜像进不了进程的原因是 `minos 18.5.0` 高于 16.1，同一 UUID 的 `dlopen` 记录报的是 `built for iOS 18.5 which is newer than running OS`（原话出处同上节第 1 条），随后又因 `BrowserEngineKit` 缺失而失败。打印里那一行为什么出现，本文没有单独测过，所以它不能当作映射成功的证据。同一时刻活进程的 `WebKit.framework/WebKit` 只有 #51 那份 16.1。

第二条实测：过滤器 dlopen 路线。

| 读数 | 结果 |
| --- | --- |
| 装 m136 deb 后启动 `MobileSafari` 的 stderr | 614 行 |
| 重复类警告 | **613** 条 |
| 按族计数 | `WebKit` 267、`WebKitLegacy` 216、`WebCore` 120、`JavaScriptCore` 10 |
| `WebSafeWebKitFilter.dylib` 大小 | 135552 字节 |
| 它的导入符号 | 只有 `dlopen` 与 `dlsym` |
| 它内部的路径 | 只有 `/var/jb/Library/Frameworks/WebKit.framework/WebKit`（出现 2 次），`WebKit18` 出现 0 次 |

过滤器按设计意图执行了，结果是两份 `WebKit` 同时在进程里，613 条重复类警告。

这两条合起来给出机制：dyld 在映射镜像时按 `LC_LOAD_DYLIB` 的 install name 完成绑定，这一步发生在任何构造函数运行之前。构造函数里的 `dlopen("/var/jb/...")` 请求的路径不等于已加载镜像的 install name，于是 dyld 把它当成另一个库再映射一份；此前已绑定的引用仍指向 `/System` 那份。这就是「两份共存、类重复、旧引用不动」。同一台设备上 `worker-w1` 的另一组读数从反方向印证了这一点：宿主用 `/System` 路径 `dlopen` 时 dyld 返回已映射的 `/var/jb` 那份（镜像索引 266，`VARJB`），说明判重看的是 install name 而不是调用方写的路径。环境变量那条同理不成立：平台签名进程的 dyld 不读它，所以解析阶段根本没有 `/var/jb` 候选。

因此判据落在 `posix_spawn` 的 `envp`：`launchdhook` 在 launchd 里拦住这次 exec，把四个变量写进子进程的 `envp`，dyld 在子进程里做的第一次解析就能看到 `/var/jb/Library/WebKitOverride`，不需要任何运行期替换。

### 十三·十 这一节没有做的事

- 没有安装，也没有对设备发命令改动任何文件。tar、`basebin.tc` 与所有校验都在本机完成；设备侧只有只读的 `scp` 取回自带 tar 与三个成员用于比对。
- 没有构建 `launchdhook.dylib`：交付的二进制取自 CI 构建产物 `basebin-tar`（artifact 14849117614，run 45237030318），本机没有 macOS 与 iPhoneOS SDK，无法重建。
- 没有验证「装完之后 app 真的从 `/var/jb` 取 WebKit」。这需要一次用户空间重启，属于用户确认的动作。
- 没有验证新 `basebin.tc` 在设备上被内核接受。本机无法上传信任缓存，也无法运行需要内核调用的路径。

## 十四、给 WebKit helper 清掉 JIT 相关的代码签名位

### 十四·一 这一节补的是哪一段

第十三节让 helper 加载 18.3 的 `WebKit`，这一节解决随之而来的第二件事：那份 `WebKit` 起不来。

`WebKitPlayground` 的 18.3 产物在 `JSC::initialize` 里写第一页 JIT 代码。调用链是 `JSC::initialize` → `JSC::LLInt::initialize` → `JSC::LLInt::createJSGateThunk` → `JSC::LinkBuffer::linkCode` → `JSC::LinkBuffer::copyCompactAndLinkCode` → `_platform_memmove`。这次的写入落在 `JS JIT generated code` 区，崩溃报告里那一行是：

```
0x84ab00000 is in 0x84aafc000-0x86aafc000
--->  JS JIT generated code    84aafc000-86aafc000 [512.0M] rwx/rwx SM=ZER
```

内核拒绝这次写入，进程被终止。设备读数有两条，指向同一件事：

| 来源 | 读数 |
| --- | --- |
| 崩溃报告 `com.apple.WebKit.WebContent-2026-12-06-011209.000.ips` | `termination.namespace = PAC_EXCEPTION`，`EXC_BAD_ACCESS`，`KERN_PROTECTION_FAILURE at 0x000000084ab00000` |
| `/var/log/com.apple.xpc.launchd/launchd.log` | `exited with exit reason (namespace: 28 code: 0x2)`，紧接 `process exited in a dirty state` |

`namespace: 28` 是 `OS_REASON_CODESIGNING`，`code: 0x2` 是 `CODESIGNING_EXIT_REASON_INVALID_PAGE`。内核的判据在 `bsd/kern/kern_cs.c` 的 `cs_invalid_page`：`flags & CS_KILL` 为真时置 `CS_KILLED` 并发 `SIGKILL`。要让它活下来，需要清掉 `CS_KILL` 与 `CS_HARD`，这正是 `cs_allow_invalid(proc, true)` 做的事。

### 十四·二 为什么 helper 从来没拿到这个许可

Dopamine 在 `BaseBin/launchdhook/src/jbserver/jbdomain_systemwide.c` 的 `systemwide_process_checkin()` 里决定每个进程拿不拿：

```c
bool fullyDebugged = false;
if (string_has_prefix(procPath, "/private/var/containers/Bundle/Application") || string_has_prefix(procPath, JBROOT_PATH("/Applications"))) {
    // This is an app, enable CS_DEBUGGED based on user preference
    if (jbsetting(markAppsAsDebugged)) {
        fullyDebugged = true;
    }
}
*fullyDebuggedOut = fullyDebugged;
cs_allow_invalid(proc, fullyDebugged);
```

WebKit helper 的路径是 `/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent`，或者它的 cryptex 形态 `/private/preboot/Cryptexes/OS/System/Library/...`，两个 app 前缀都不匹配，所以 `fullyDebugged` 恒为 `false`。走到 `cs_allow_invalid(proc, false)` 时只做 `pmap_cs_allow_invalid`，不动 `CS_KILL`；`libjailbreak` 的 `kernel.c` 里清位的整段逻辑还被 `if (emulateFully || !host_is_arm64e())` 挡住，本设备是 arm64e，不进入。

设备上实测确认过这个差别。用 `posix_spawn` 带 `POSIX_SPAWN_START_SUSPENDED` 起一个系统路径的 WebContent stub，再 `jbctl proc_set_debugged`：

```
suspended  before: 0x26803b09 [VALID|HARD|KILL]
jbctl: 0 Successfully marked proc of pid 9674 as debugged
suspended  after : 0x36803809 [VALID|DEBUGGED]
```

`HARD` 与 `KILL` 都被清掉了。`SIGCONT` 之后该进程活了 200ms 并以退出码 1 正常退出，没有 PAC 崩溃。

用户态抢跑行不通：helper 从 `Successfully spawned` 到 `exited with exit reason` 只有约 190ms（`launchd.log` 里 9312 是 01:22:44.245586 到 .434268），而 `ps` 轮询一次要 fork 一个进程，一轮上百毫秒，赶不上。所以必须在 check-in 路径里做，那里在 `dyld_start` 之前，早于 JSC 初始化。

### 十四·二之一 helper 确实会走到这个 check-in

`systemwide_process_checkin()` 只在被调用时才有机会改判，所以这个分支成立的前提是 helper 会 check in。这条链每一环都在源码里，没有一环靠推断：

1. `launchd` 用 `posix_spawn` 拉起 helper。`systemhook` 的 `spawn_exec_hook_common`（`BaseBin/systemhook/src/common/common.c:238`）在 spawn 之前拿到可执行文件路径，`0002` 就在这里决定谁拿搜索路径。同一函数给进程注入 `DYLD_INSERT_LIBRARIES=/usr/lib/systemhook.dylib`（`:454-460`）。
2. helper 的 `dyld` 是 `gen/dyld`，也就是合并了 `dyldhook` 的那一份。`dyldhook_init` 在 `dyld_start` 之前读 `DYLD_INSERT_LIBRARIES`，只要其中含 `"/systemhook.dylib"` 就调 `dyldhook_perform_checkin()`（`BaseBin/dyldhook/src/main.c:199-216`）。
3. `dyldhook_perform_checkin` 走 mach 消息而不是 XPC：`jbclient_mach_send_msg` 用 `msgh_id = 0x40000000 | 206` 发给 launchd 的 bootstrap port（`BaseBin/libjailbreak/src/jbclient_mach.c:44-47`）。源码在那一行给的注释是「206: magic value to make WebContent work (seriously, this is the only ID that the WebContent sandbox allows)」。XPC 那条路在这类进程上不可用，`BaseBin/systemhook/src/main.c:359-360` 写明「This code path is taken inside xpcproxy on iOS 16, because launchd apparently no longer passes it a bootstrap port」。
4. `launchdhook` 在 launchd 内收到这条消息，`jbserver_received_mach_message` 先过 `systemwide_domain_allowed`，再调 `systemwide_process_checkin`（`BaseBin/launchdhook/src/jbserver/jbserver_mach.c:45-69`）。`0003` 的 `else if` 分支就落在这第四步，`cs_allow_invalid(proc, fullyDebugged)` 紧接其后执行。

崩溃报告里 helper 的 `procPath` 是 `/private/preboot/Cryptexes/OS/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent`，命中的是 `/private/preboot/` 这个可信根。设备上 `/var/jb` 是指向 `/private/preboot/…/procursus/` 的符号链接，所以 `JBROOT_PATH("/Library/")` 展开出来是符号链接路径，与 `proc_pidpath` 返回的解析后路径不一定逐字相同；这条读数说明这个差异不影响判定，因为 cryptex 根已经覆盖。

### 十四·三 补丁做什么

`0003-launchdhook-mark-webkit-helpers-debugged.patch`，只动 `jbdomain_systemwide.c`，`+52 −0`。两处改动：

1. 新增 `path_selects_webkit_helper()`，先要求路径位于三个可信根之下，再匹配组件串。
2. 在原有 app 判断之后加一个 `else if`，命中时 `fullyDebugged = true`。

可信根是 `/System/Library/`、`/private/preboot/`（cryptex）与 `JBROOT_PATH("/Library/")`（越狱自身目录）。**这一步不能省**：`systemwide_process_checkin` 对每个 check-in 的进程都跑，而 `systemwide_domain_allowed` 默认放行所有调用方，所以只做组件子串匹配的话，任何 app 都能把自己的可执行文件放到含该子串的路径下拿到这个许可，绕开 `platform_set_process_debugged` 那道 `CS_PLATFORM_BINARY` 校验。三个前缀都带尾斜杠，`/var/jbx` 这类同名前缀因此不匹配。

组件串 `"/WebKit.framework/XPCServices/com.apple.WebKit."` 与 `0002-systemhook-limit-search-paths-to-webkit-helpers.patch:15` 同名同值。两处落在不同编译单元，不会重复定义，但**必须同时改**：只有搜索路径没有许可，helper 加载 18.3 后照样死在 JIT 首写；只有许可没有搜索路径，helper 跑的还是固件的 WebKit，许可白给。

### 十四·四 验证

`logic-harness/run-launchdhook.py` 把补丁里的宏与函数从源码抽出来编译，跑四组用例：

| 组 | 内容 | 期望 |
| --- | --- | --- |
| helper 路径 | WebContent、Networking、GPU、CaptivePortal、Development 五个 `.xpc` | 全部拿到许可 |
| 容器 app | 微信、Chrome 的 `/private/var/containers/Bundle/Application/...` | 由用户偏好决定，开关两态都测 |
| 非 helper | Safari、两代 `WebKit`、`WebKitLegacy`、`xpcproxy`、`bash` 等 9 条 | 全部不拿到 |
| 不可信根 | 沙箱内自建路径、`/var/mobile/Documents`、`/var/jbx`、`/tmp` 各一条 | 全部不拿到 |

变异测试做了两轮，确认这个 harness 抓得住回归：把组件串放宽到 `"/WebKit.framework/"`，4 条非 helper 路径立刻报 FAIL；收窄到只匹配 GPU，4 个其它 helper 报 FAIL；删掉可信根限制，4 条不可信根用例全部报 FAIL。恢复补丁后全绿。

`git apply --check` 在 tag `3.0.13` 的干净源码树上通过。

### 十四·五 代价

`fullyDebugged = true` 在 arm64e 上比默认分支多三件事：清 `CS_KILL | CS_HARD` 并置 `CS_DEBUGGED`；`task_set_memory_ownership_transfer(task, true)`；`vm_map` 的 `switch_protect = false`、`cs_debugged = true`。最后一条意味着进程可以改写已有的可执行页，不只是 JIT 区。

清位之所以能救活进程，读的是 `bsd/kern/kern_cs.c:248-317` 的 `cs_invalid_page`：`flags & CS_KILL` 时才置 `CS_KILLED`、`send_kill = 1` 并发 `SIGKILL`（`:274-279`、`:306-311`）；`flags & CS_HARD` 时才置 `retval = 1` 拒绝这次映射（`:282-284`）。两位都不在时它只清 `CS_VALID`，`retval` 保持 0，页故障按成功返回，进程带着「已失效」标记继续运行。`vm_fault.c:2773` 用这个返回值决定是否把这次访问当成拒绝并生成 `OS_REASON_CODESIGNING` 退出原因，所以清位后连退出原因都不会产生。

WebContent 本就带 `dynamic-codesigning`，所以「能执行自生成代码」不是新增能力；新增的是「写代码页不被内核终止」。代价是：一个已经被攻破的 WebContent 可以改写自己的代码页而不触发 `cs_invalid_page`，代码签名在 helper 内部这一层纵深防御被关掉。这是把许可放在 check-in 路径上的固有代价。

沙盒不受影响：`cs_allow_invalid` 只改 `csflags`、`task_can_transfer_memory_ownership`、`vm_map->flags` 的两位与 pmap 的许可位，不碰 `proc_ro->label`，而沙盒判定按 label 与扩展逐个操作进行。`markAppsAsDebugged` 打开时 Dopamine 已经给每个第三方 app 同样的许可，那些 app 仍受沙盒约束，是现成的经验证据。

### 十四·六 这一节没有做的事

- 没有在设备上验证过。`launchdhook.dylib` 已由 CI 重建并装进 `Dopamine.app/basebin.tar`，但新成员要生效需要一次重新越狱，也就是在 Dopamine App 里点一次越狱；在此之前设备上跑的还是旧 `launchdhook`（`77c6e373…`），helper 仍然没有许可。
- 补丁生效后要看的判据有两条，缺一不可：没有新的 `com.apple.WebKit.*.ips`，且 helper 的存活时间超过 `JSC::initialize` 那一段。只满足第一条不够——helper 起不来时也可能不写崩溃报告。
- `DisableJBFrameworkPath` 置真时 helper 退回固件 WebKit、不再需要这个许可，但本补丁仍然会给。这是刻意保留的简单性：那个开关是排障用的临时手段，让许可跟着它走会给「关掉覆盖」增加一条容易忘的路径。要改的话，读 `jbuserconfig_get_value("DisableJBFrameworkPath")` 加一个前置判断即可。

## 十五、让点名的 UI 进程也拿到覆盖路径

这一节回答一个问题：helper 已经能吃到覆盖目录的 18.3，UI 进程能不能也吃。`0002` 当时把整条搜索路径限定在四个 WebKit XPC 服务上，理由是 UI 进程换代会崩。这次把那条理由拆开来测，结论是它描述的是另一种形态的崩溃，与 exec 期整树替换无关。

### 十五·一 `0002` 拦住 UI 的那条理由是第二种形态

`0002` 的提交信息写的是：只上 `0001` 时，16.1 的 Safari UI 与 18.3 helper 并存，会在 1 秒内于 `com.apple.SafariCore.RemotePlistController.internalQueue` 上 double-free。`build-state.md` 七·九给出了那条崩溃的完整因果：

- 进程里同时有两份 `JavaScriptCore`：共享缓存那份 16.1 的，与 tweak 用 `dlopen` 追加进来的 18.3 那份。
- 18.3 那份以 `RTLD_NOW|RTLD_GLOBAL` 加载，于是全局符号查找把 `WTF::initializeMainThread` 答成 18.3 那份。
- `WebKit2Initialize` 因此只写活了 18.3 的 `s_mainRunLoop`，16.1 那份留在 0。
- 16.1 的 `SafariCore` 仍然调共享缓存里的 `WTF::RunLoop::dispatch`，它从 16.1 的 `s_mainRunLoop` 取 `this`，在 `this+0x30` 做 CAS，落在未映射页，`SIGSEGV`、`KERN_INVALID_ADDRESS at 0x30`。

这条链的前提是「16.1 那份已经在进程里」。所以它只在一种形态下成立：进程先按主二进制写死的 `/System` 路径绑定了共享缓存的 16.1，之后又被追加了第二份。`dlopen` 型宿主、tweak 注入、以及任何「已经跑起来再补一份」的做法都落在这个形态里。

### 十五·二 exec 期整树替换是第二种形态，实测不崩

UI 进程如果在 `exec` 那一刻就带着 `DYLD_FRAMEWORK_PATH`，它在装载期只会解析到一份：覆盖目录里的 18.3。进程里根本不存在 16.1 的 `JavaScriptCore`，也就没有第二个 `s_mainRunLoop` 槽位可以留给 0。

2026-12-06 03:17 在设备上直接验证了这一点。以 root 起一个 `MobileSafari`，环境里带 `DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride` 与 `DYLD_LIBRARY_PATH=/var/jb/Library/WebKitOverride/usr/lib`，然后读它的镜像表：

```
[ 15] /private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0/procursus/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore
[ 18] …/procursus/Library/Frameworks/WebKit.framework/WebKit
[399] …/procursus/Library/Frameworks/WebCore.framework/WebCore
```

三份全部来自覆盖目录，`/System` 一份都没有。进程活过 27 秒，`CrashReporter` 没有新增条目，`launchd.log` 里只有一条 `sent an invalid request`（该进程是手工拉起的，没有经过 runningboardd，这条是预期内）。

这个形状与 2026-11-27 那次整树读数是同一个：那次以七份镜像、全部来自覆盖目录、无崩溃收场。

### 十五·三 `0004` 做什么

补丁只加一个配置键，不改默认行为。`config.plist` 是上游 Dopamine 已有的机制（同一文件里还有 `ProcessBlacklist`），**默认不存在**。设备上没有 `plutil`（`/var/jb/usr/bin/plutil` 不存在），用 `python3` 的 `plistlib` 创建；下面这条已在设备上跑过并读回：

```sh
/var/jb/usr/bin/python3 -c "
import plistlib
plistlib.dump({'UISearchPathProcesses': ['/Applications/MobileSafari.app/MobileSafari']},
              open('/var/jb/basebin/config.plist', 'wb'))
"
```

结果形如：

```
/var/jb/basebin/config.plist
    <key>UISearchPathProcesses</key>
    <array>
        <string>/Applications/MobileSafari.app/MobileSafari</string>
    </array>
```

`spawn_path_selects_named_ui()` 逐条读这个数组，与传给 `posix_spawn` 的路径做整串比较。数组不存在、不是数组、或为空时，判定与 `0002` 完全一致。helper 由另一个键 `WebKitHelperProcesses` 决定，两个键各自独立：某个 UI 进程不在 `UISearchPathProcesses` 里时，它的 helper 也不在 helper 名单里，两端都跑固件自带的 WebKit，跨代 IPC 不会发生。

调用点是 `0002` 那一条判断的第三个条件：

```
if (enableSearchPath && !spawn_path_selects_webkit_helper(path) && !spawn_path_selects_named_ui(path)) {
    enableSearchPath = false;
}
```

两个名单都放在 `config.plist` 而不是编译进二进制，是为了回退不需要重新构建也不需要重新越狱：删掉这两个键、重启一次用户空间即可。helper 名单的条目写成从 `/WebKit.framework` 起的固定尾部，因为同一个 helper 在这台设备上有三种根（`/System/Library`、`/private/preboot/Cryptexes/OS` 下的 cryptex 副本、`/var/jb` 指向的 procursus 目录），launchd 用哪一份取决于它拿到的框架搜索路径，尾部三者完全一致。

### 十五·四 验证

- 逻辑 harness 的 `logic-harness/run.py` 新增 11 个 case，覆盖「没有这个键」「空数组」「精确命中」「另一个 app」「只写 bundle 目录」「多一层后缀」与三种判定组合，全套 63 项通过。harness 不链接 libxpc，用一个只回答「是不是数组」「元素个数」「第 i 个字符串」的桩驱动 `spawn_path_selects_named_ui`。CI 里这棵树已经打过全部补丁，harness 现在靠「把 `common.c` 的补丁整栈反向应用」判断这一点，不再按文件名前缀，见提交 `8231677`。
- `verify-systemhook-search-paths.py` 新增一条断言：`UISearchPathProcesses` 这个字符串必须出现在产物里，两个方向的 fixture 都覆盖（有这个键要通过，去掉这个键要失败并指名它）。
- CI 的 `basebin-build.yml` 在 `Verify the shipped dylibs and the tar` 这一步调用上面两个脚本，任何一个返回非零都会让作业失败。

2026-12-06 04:18 的 CI run `47564044683` 是第一次全绿，产物 `basebin.tar` 为 6144000 字节 / `254e967d…`，其中 `launchdhook.dylib` 是 `31274ec7…`、`systemhook.dylib` 是 `f80f1268…`。

### 十五·五 生效条件与回退

`systemhook.dylib` 是 basebin 的成员，换它只能替换 `Dopamine.app/basebin.tar` 后重新越狱，和 `0003` 一样。那份 tar 已于 2026-12-06 04:22 装进设备，回滚副本在 `/var/mobile/Documents/dopamine-app-basebin-pre-20261206042215.tar`。重新越狱之后要读两个哈希：

```
ssh mobile@192.168.2.136 'export PATH=/var/jb/usr/bin:$PATH; sha256sum /var/jb/basebin/systemhook.dylib /var/jb/basebin/launchdhook.dylib'
```

期望 `systemhook.dylib` = `f80f1268…`、`launchdhook.dylib` = `31274ec7…`。两者都对上才说明越狱确实从新 tar 解包了；只对上其中一个说明解包不完整，不要去配 `config.plist`。

然后按十五·三建 `config.plist` 里的 `UISearchPathProcesses`，再冷启动一次 Safari 并读它的镜像表：判据是三份 framework 全部以 `/private/preboot/.../procursus/Library/` 开头。

回退是删掉 `config.plist` 里那个键并重启用户空间，不需要重新越狱；要连 0003/0004 一起退，把上面那份回滚 tar 拷回 App bundle 再越狱一次。

### 十五·六 这一节没有做的事

- `0004` 的二进制没有在设备上跑过。CI 产出之后要等一次重新越狱。
- 哪几个 UI 进程可以安全换，目前只有 `MobileSafari` 有实测。Chrome 与微信是 `dlopen` 型宿主，它们的 helper 派生路径与 Safari 不同，要各自验证，这一节不把它们列为已验证。
- `UISearchPathProcesses` 的匹配用的是 `posix_spawn` 收到的那个 `path` 字符串，它是否总等于进程的 `procPath` 只在 Safari 上核过；其它 app 的路径形态（尤其是容器 UUID 会变的那种）要先读一次 `procPath` 再写进名单。
