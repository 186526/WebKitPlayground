# 626 树把三组 18.0 与 26.0 的 CoreGraphics、CoreText、IOSurface 符号编进 16.1 产物，以及给三个宏补部署目标版本门

`patches/ios16-cg-path-continuous-rounded-rect-gate.patch`、`patches/ios16-ctfontmanager-memory-safe-gate.patch` 与 `patches/ios16-iosurface-alpha-channel-mode-gate.patch` 分别把 `Source/WTF/wtf/PlatformHave.h` 里三个「对所有 Cocoa 平台无条件为 1」的宏改成带部署目标测试的条件，并给 `Source/WebCore/Configurations/` 下两份 SPI 审计白名单的对应条目加上 `requires` 子句。本文记录设备上的读数、626 树为什么把这三组符号编进 16.1 产物、三个门槛各自的依据、白名单为什么必须同时改、以及工作流按什么条件跳过这三条补丁。

行号取自两棵未打补丁的检出：`/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）。

## 1. 设备读数：三组符号都不存在，同一轮的阳性对照都存在

设备是 iPad14,4，系统 iOS 16.1，内核 Darwin 22.1.0。探针用 Python `ctypes.CDLL` 打开框架，再用 `getattr` 取符号，全部读数来自同一次运行：

| 风险符号 | 所在框架 | 结果 |
| --- | --- | --- |
| `CGPathAddContinuousRoundedRect` | CoreGraphics | 缺失 |
| `CTFontManagerCreateMemorySafeFontDescriptorFromData` | CoreText | 缺失 |
| `kIOSurfaceAlphaChannelMode` | IOSurface | 缺失 |
| `kIOSurfaceAlphaChannelMode_PremultipliedAlpha` | IOSurface | 缺失 |
| `kIOSurfaceAlphaChannelMode_StraightAlpha` | IOSurface | 缺失 |

同一次运行的阳性对照：

| 对照符号 | 所在框架 | 结果 |
| --- | --- | --- |
| `CGPathAddRoundedRect` | CoreGraphics | 存在 |
| `CTFontManagerCreateFontDescriptorFromData` | CoreText | 存在 |
| `kIOSurfacePixelFormat` | IOSurface | 存在 |

阳性对照与风险符号在同一个进程、同一轮 `CDLL` 调用里读取，所以「缺失」不是框架没加载或进程环境的问题：同一份句柄上取得到相邻的符号。

16.2 SDK 给出同样的答案。`CoreGraphics.tbd` 导出 `_CGPathAddRoundedRect`，不导出 `_CGPathAddContinuousRoundedRect`；`IOSurface.tbd` 导出 `_kIOSurfacePixelFormat`，三个 alpha 常量一个都没有。

## 2. 626 树把三组符号编进 16.1 产物的原因

三处定义都写成裸的 `PLATFORM(COCOA)` 判断：

`Source/WTF/wtf/PlatformHave.h:1695-1697`：

```
#if !defined(HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT) && PLATFORM(COCOA)
#define HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT 1
#endif
```

`Source/WTF/wtf/PlatformHave.h:1372-1374`：

```
#if PLATFORM(COCOA)
#define HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA 1
#endif
```

`Source/WTF/wtf/PlatformHave.h:390-392`：

```
#if PLATFORM(COCOA) && !PLATFORM(WATCHOS)
#define HAVE_IOSURFACE_ALPHA_CHANNEL_MODE 1
#endif
```

`PLATFORM(COCOA)` 在 iOS、macCatalyst、macOS、visionOS、watchOS、tvOS 上都为 1，与部署目标无关。于是一个部署目标 16.1、用 26.x SDK 编译的 iOS 构建，这三个宏照样是 1，引用它们的代码照样进编译单元。

18.3.1 树三个宏一个都没有（`grep -rn 'HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT\|HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA\|HAVE_IOSURFACE_ALPHA_CHANNEL_MODE' Source` 命中 0 行），所以三条补丁在那棵树上必然走跳过分支。

## 3. 三组符号的消费者都在宏内，宏关掉不会打断编译

每条引用都落在 `#if HAVE(...)` 或 `#ifdef HAVE(...)` 里，所以把宏改成带版本测试之后不需要改任何调用点。

| 文件 | 行号 | 引用 |
| --- | --- | --- |
| `Source/WebCore/PAL/pal/spi/cg/CoreGraphicsSPI.h` | 512 | 声明 `CGPathAddContinuousRoundedRect`（`#if HAVE(...)` 在 511） |
| `Source/WebCore/platform/graphics/cg/PathCG.cpp` | 245 | 调用 `CGPathAddContinuousRoundedRect`（`#if HAVE(...)` 在 244），`#else` 分支在 247-250 改画普通圆角矩形 |
| `Source/WebCore/PAL/pal/spi/cf/CoreTextSPI.h` | 270、271（`#if HAVE(...)` 在 269） | 声明 `CTFontManagerCreateMemorySafeFontDescriptorFromData` 与私有配对 `FPFontCreateMemorySafeFontsFromData` |
| `Source/WebCore/platform/graphics/coretext/FontCustomPlatformDataCoreText.cpp` | 112 | 调用私有 `FPFontCreateMemorySafeFontsFromData` |
| 同上 | 141 | 调用公开 `CTFontManagerCreateMemorySafeFontDescriptorFromData` |
| `Source/WTF/wtf/spi/cocoa/IOSurfaceSPI.h` | 136-138 | 声明三个 `kIOSurfaceAlphaChannelMode` 常量 |
| `Source/WebCore/platform/graphics/cocoa/IOSurface.mm` | 246、897、900 | 读三个常量 |
| 同上 | 416-418 | `#if !HAVE(IOSURFACE_ALPHA_CHANNEL_MODE)` 分支，只有 `UNUSED_PARAM(options)` |

`CoreGraphicsSPI.h:512` 只是一条声明，单独编译它不产生未定义符号；把 `PathCG.cpp:245` 的调用编译进去才产生 `U CGPathAddContinuousRoundedRect`。本机 clang 实测：

```
$ clang -c decl.cpp -o decl.o && nm -u decl.o        # decl.cpp 只有声明
（空输出）
$ clang -c call.cpp -o call.o && nm -u call.o        # call.cpp 含调用
                 U CGPathAddContinuousRoundedRect
```

所以宏关掉、调用预处理掉之后，WebCore 不再导入这个符号，这正是 16.1 上不会链接失败的原因；反过来，宏开着时导入是真实存在的。

`IOSurface.mm:416-418` 那个 `!HAVE` 分支值得单独说明，因为它在 16.1 上会从「不编译」变成「编译」：

```
#if !HAVE(IOSURFACE_ALPHA_CHANNEL_MODE)
    UNUSED_PARAM(options);
#endif
```

这个分支只压掉 `options` 参数的未使用警告。`options.alphaPremultiplication` 字段本身声明在 `Source/WebCore/platform/graphics/cocoa/IOSurface.h:99-101` 的 `#if HAVE(IOSURFACE_ALPHA_CHANNEL_MODE)` 里，宏关掉后字段不存在，`IOSurface.mm:444` 的 `setContentsAlphaPremultiplication(options.alphaPremultiplication)` 调用也随之消失（在 `#if HAVE(IOSURFACE_ALPHA_CHANNEL_MODE)` 内）。于是宏在 16.1 上为 0 时，`IOSurface` 构造器只是少做一次 alpha 属性写入，构造出的 surface 与 626 树在 iOS 26 以下系统的实际行为一致（那里本来就没有这个属性可写）。

## 4. 三个门槛的依据

### 4.1 `HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT`：18.0，有上游记录

上游提交 `52716b6f551e`（2025-02-21，bug 288127）在加这个宏时写了平台版本测试，原文是 iOS 与 macCatalyst `>= 180000`、macOS `>= 150000`、visionOS `>= 20000`、watchOS `>= 110000`、tvOS `>= 180000`。补丁按这组数字写，只把重复的右括号改成一个。

### 4.2 `HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA`：26.0，来自 SDK additions 的区间

上游没有任何提交记录这个名字的引入版本，`bf2bd2f72c62` 只是使用方。可用的证据是 `WebKitLibraries/SDKs/` 下的 additions SDK：

- `iphoneos18.0-additions.sdk/System/Library/PrivateFrameworks/FontServices.framework/libFontParser.tbd` 导出 `_FPFontCopyPostScriptName`、`_FPFontCopySFNTData`、`_FPFontCreateFontsFromData` 三个符号。
- `iphoneos26.0-additions.sdk` 的同名 tbd 增加 `_FPFontCreateMemorySafeFontsFromData`。

`FPFontCreateMemorySafeFontsFromData` 是 `CTFontManagerCreateMemorySafeFontDescriptorFromData` 的私有配对，两者一起出现。所以这对符号进入的区间是 (18.0, 26.0]，本树能证明的最早版本是 26.0，补丁取 26.0。

取 26.0 而不是 18.0 的理由是方向安全：26.0 只在已知可用的版本上打开，18.0 会在 18.0 到 25.x 上打开，而这一段没有任何证据支持。

风险 2 只在锁定模式的字体解析策略放行时才可达：`Source/WebKit/WebProcess/WebPage/WebPage.cpp:5376-5383` 在 `HAVE(CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA)` 成立且 `settings.lockdownFontParserEnabled()` 为真时才把 `downloadableBinaryFontTrustedTypes` 置为 `SafeFontParser`，而 `Source/WebKit/GPUProcess/graphics/RemoteRenderingBackend.cpp:752-759` 的 `shouldUseLockdownFontParser()` 是 `:494` 那处 `FontCustomPlatformData::tryMakeFromSerializationData` 唯一调用所传的开关，为真时才走 `createMemorySafe`，两处都只说明放行条件，不涉及该策略默认值的方向。

### 4.3 `HAVE_IOSURFACE_ALPHA_CHANNEL_MODE`：26.0，无上游记录

引入提交是 `3e12766ced21`（2026-09-08，标题 “WebGL: premultipliedAlpha=false is composited incorrectly”），它一次加入三样东西：`#if PLATFORM(COCOA) && !PLATFORM(WATCHOS)` 这个宏、`IOSurfaceSPI.h` 的三条 extern 声明、`AllowedSPI.toml` 的三个名字。提交里没有任何版本测试，所以上游没有记录版本。

16.2 SDK 的 `IOSurface.tbd` 三个常量都没有，26.0 SDK 有。与 4.2 同理，补丁取 26.0。

watchOS 被排除在条件之外而不是给它 26.0 的下限：626 原文就是 `!PLATFORM(WATCHOS)`，26.0-additions 的 watchOS tbd 也没有这三个常量，保留排除能同时满足两条证据。

## 5. SPI 审计白名单必须同时改

`Source/WebCore/Configurations/AllowedSPI-legacy.toml` 与 `Source/WebCore/Configurations/AllowedSPI.toml` 把这三组名字列进白名单，「Audit SPI use」这一步会检查每个白名单名字都被某个编译单元导入过。宏改成版本测试之后，16.1 部署目标下这些引用全部被预处理掉，于是审计会把每个名字报成 `allowed symbol ... is not used` 并停在这一步。

补丁的处理分两种形状：

- `AllowedSPI-legacy.toml` 两条：`CGPathAddContinuousRoundedRect` 原本在一个 8 符号块里（`:88` 起的块，该名字在 `:98`），`CTFontManagerCreateMemorySafeFontDescriptorFromData` 原本在一个从 `:132` 延伸到文件末尾的块里（该名字在 `:589`）。两个名字各自从原块删除，在文件末尾追加一个只含该名字、带 `requires` 的新 `[[legacy]]` 块。
- `AllowedSPI.toml` 两条：`kIOSurfaceAlphaChannelMode` 三个常量本来就在同一个 `[[temporary-usage]]` 块里（`:36` 起，带 `request = "rdar://186571377"`），补丁只在这个**已有**块上加一行 `requires`，不移动任何符号；`FPFontCreateMemorySafeFontsFromData` 在另一个块（`:117` 起，该名字在 `:121`），同样只加一行 `requires`。

`IOSurface` 这一条是一行 `requires` 的插入，不是拆块，因为三个常量共享同一个宏，本来就该待在一个块里。

`requires` 子句能被审计读到，链路是：

1. `Tools/Scripts/libraries/webkitapipy/webkitapipy/sdkdb.py:381` 的 `_add_allowlist` 把 `requires` 写成 `condition_chain` 行。
2. 同文件 `:478` 的 `_materialize_active_conditions` 递归走条件链，全部成立才把条目放进 `active_cond`。
3. 同文件 `_query_allowed_imports` 带 `HAVING allow_found > 0`，inactive 条目进不了「未使用」报告。
4. `HAVE_*` 的取值来自 `Source/WTF/Scripts/generate-platform-args` 生成的 `platform-enabled-swift-args.<arch>.resp`（该脚本的 `PLATFORM_PREFIX_RE` 覆盖 `HAVE_|USE_|ENABLE_`），`Source/WTF/Scripts/audit-spi-if-needed.sh` 把这个响应文件传给 `audit-spi`，`program.py:308-309` 用 `-D` 值注册条件。

所以用 `requires` 而不是 `requires-os`：审计看得到预处理阶段得到的宏值，看不到部署目标字符串。

## 6. 检查脚本的判据

`scripts/check-cgalphagate-deployment-gates.py` 对三个宏各做三件事。

**宏的版本语义。** 锚定 `#define HAVE_X` 向上找 `#if`、向下找 `#endif`，取出整段（`extract_block()`），用 clang `-E -P` 加固定前导逐平台求值（`evaluate_block()`）。前导定义 `HAVE(x)` 与 `PLATFORM(x)` 两个宏。每个门槛的用例表就是第 4 节的三组数字：CG 10 条（iOS 16.1/17.0/18.0/26.0、macCatalyst 18.0、macOS 15.0/26.0、visionOS 2.0、watchOS 11.0、tvOS 18.0），CT 9 条，IOSurface 8 条（含 watchOS 26.0 期望 0）。

**消费者是否都在宏内。** 逐行扫描第 3 节列出的文件，维护 `#if/#elif/#else/#endif` 分支栈。分支以否定形态打开时不算门：`#if !HAVE(X)`、`#if !defined(HAVE_X)`、`#ifndef HAVE_X`、`#if HAVE(X) == 0`、`#if 0 == HAVE(X)`。这些正是宏为 0 的分支，引用在那里照样会链接缺失符号。只读第一个条件项，所以 `#if HAVE(X) && PLATFORM(...)` 仍算门。按 token 子串匹配而不依赖行号，文件移动后仍然有效。列出的消费者文件不存在分两种情况：头文件仍定义该宏时，每缺一个文件记一条发现（`... not found under ...`, 退出 1），整组都缺时另加一条 `no listed consumer file for <宏> exists under ...`；头文件不定义该宏（18.3.1 形态）时每缺一个文件只打一行 `note:`，`SKIP` 与 `Result: PASS (skipped)` 不变。`ok every consumer sits under <宏>` 只在每个列出文件都被读到、且没有未受门保护的引用时打印；部分读取时不打印，未读到的文件逐个点名。

**白名单是否带 require 子句。** 用 `tomllib` 解析两份 toml，要求包含该组符号的块**恰好**是这一组符号，且 `requires` 含对应宏名。IOSurface 三个常量作为一组判定，多一个或少一个都失败，因为它们共享同一个宏。

**失败方向与退出码。** `--needs-gate` 时：0 表示至少一个宏仍需补丁，3 表示三个都已满足（可跳过），1 表示无法判断（头文件定义该宏、但列出的消费者文件缺了），其它值由工作流当错误。普通模式下：0 表示全过、或三宏都不存在（打印 `SKIP` 后返回 0），1 表示有失败、或该读的文件读不到。`PlatformHave.h` 缺失直接 `SystemExit`，不返回 0。

`--needs-gate` 的 1 是这一版新增的答案：改前缺文件只会少扫一个文件，三个门槛照样返回 3，工作流据此跳过补丁；现在缺文件让 3 不再成立，因为读不到的文件不能当作「已满足」的证据。

## 7. 场景读数

第 1 至 7 行在 `.tmp626` 与 `.tmp183/wk183` 两棵检出上实测，第 8 至 11 行用只含头文件与两份 toml 的临时目录，消费者文件一个都不放。

| 场景 | 参数 | 退出码 | 输出 |
| --- | --- | --- | --- |
| 未打补丁 626 | 无 | 1 | 13 条 FAIL（宏用例 7 条、白名单 6 条，消费者 0 条），三条 `ok every consumer sits under` |
| 已打补丁 626（临时副本） | 无 | 0 | 三条 `ok every consumer sits under`，`Result: PASS` |
| 18.3.1 | 无 | 0 | `SKIP ... Result: PASS (skipped)`，无 `note:`（六个消费者文件都存在） |
| `PlatformHave.h` 缺失 | 无 | 1 | `Error: ... not found` |
| 未打补丁 626 | `--needs-gate` | 0 | `needed:` 若干条 |
| 已打补丁 626（临时副本） | `--needs-gate` | 3 | `not needed: every deployment-target case ...` |
| 18.3.1 | `--needs-gate` | 3 | `not needed: ... never defines ...`，无 `note:` |
| 已打补丁头文件 + 空的消费者目录 | 无 | 1 | 9 条 FAIL（六个文件各一条、三个宏各一条 `no listed consumer file ...`），0 条 `sits under` |
| 已打补丁头文件 + 空的消费者目录 | `--needs-gate` | 1 | 9 条 `cannot tell`（六个文件各一条，三个宏各一条 `no listed consumer file ...`） |
| 18.3.1 头文件 + 空的消费者目录 | 无 | 0 | 6 条 `note:`，`SKIP ... Result: PASS (skipped)` |
| 18.3.1 头文件 + 空的消费者目录 | `--needs-gate` | 3 | 6 条 `note:`，无 `cannot tell` |

第 2、6 行在一个临时副本上测：把 `.tmp626/Source` 整份拷走，在副本里按序 `git apply` 三条补丁，`.tmp626` 本身没有改动。三条补丁逐个 `git apply --check` 全通过，应用后两份 toml 用 `tomllib.load` 解析通过。

第 8 至 11 行是本版修掉的缺陷的回归读数：改前同样两棵空消费者树会打印三条 `ok every consumer sits under` 并退出 0，`--needs-gate` 返回 3，工作流据此跳过补丁。

回归用例在 `scripts/test-check-cgalphagate-deployment-gates.py`，32 条，覆盖未打补丁/已打补丁/无宏三棵树、四个门槛改动、watchOS 分支、两个必需文件缺失、消费者四种否定形态、三种正向形态与四组缺失形态（定义宏时缺一个文件、缺整组、部分读取、不定义宏时缺文件），白名单四种错误形态、七种 `--needs-gate` 场景（其中三条针对缺失文件）。缺失形态的用例都给其余列出的消费者文件写了正向 fixture，所以一个正向用例不会因为文件恰好缺失而通过。

## 8. 工作流里的注册

`.github/workflows/build-webkit.yml` 有六处，每处按构件本身命名，不写行号：

1. **flag 初始化**：`ref_needs_cgalphagate_gates=0`，与其它门禁 flag 放在同一段。
2. **计划检测**：以 `if [ -f WebKit/Source/WTF/wtf/PlatformHave.h ]` 开头、内部设 `cgalphagate_status=0` 的块；`PlatformHave.h` 存在时以 `--needs-gate` 跑检查脚本，`AllowedSPI*.toml` 存在才追加对应参数；退出码 0 置 flag 为 1，3 保持 0，其它打印 `::error::` 并 `exit 1`。该块上方的注释以 `# The three patches ios16-cg-path-continuous-rounded-rect-gate.patch,` 开头，写明三条补丁改的是同一段窗口、以及 flag 的三个取值。
3. **回显**：打印 `the CoreGraphics, CoreText and IOSurface alpha gates are required in ${WEBKIT_REF}:` 的那行 echo，把 flag 写进日志，便于对照补丁是否被跳过。
4. **跳过分支**：三条补丁共享的 `case` 臂（模式列出三个 patch 文件名）里的 `if [ "$ref_needs_cgalphagate_gates" != 1 ]` 分支：flag 不为 1 打印「没有可加的部署目标测试」并跳过；flag 为 1 打印 `REQUIRED PATCH DOES NOT APPLY` 并 `exit 1`。同形状的跳过臂不止一个，按 `ref_needs_cgalphagate_gates` 这个名字认这一处。三条补丁共享一个 flag，因为检查脚本一次性判断全部三个门槛。
5. **应用后检查**：`cgalphagate_applied=0` 初始化，遍历 `$applied_patches` 的 `case` 循环置位，循环后 `if [ "$cgalphagate_applied" = 1 ]` 以普通模式重跑检查脚本；失败打印 `PATCH APPLIED BUT HAS NO EFFECT` 并 `exit 1`。上方注释以 `# The three CG/CT/IOSurface patches share one checker` 开头，说明这一步为什么放在循环外：检查脚本一次读三个门槛，单条应用时另外两个还是未打补丁形态，会误报。
6. **独立门禁步骤**：名为 `Check the CoreGraphics, CoreText and IOSurface switches are behind their deployment targets` 的 step，`if: success()`，不依赖 `apply_patch`，因为跳过补丁的那次运行最需要这个答案。

计划检测的四种形态做过真实演练：未打补丁 626 → flag 1；已打补丁 626 → flag 0；18.3.1 → flag 0；无 `PlatformHave.h` → flag 0。

## 9. 没有执行的部分

- 三条补丁没有在真机 iOS 16.1 上跑过构建与启动。第 1 节的设备证据只说明符号在运行时不存在，不覆盖编译产物。
- 26.0 部署目标下的构建没有验证；那条分支只影响宏是否为 1。
- 未打补丁的 626 树在 16.1 部署目标下具体停在哪一步（链接失败还是运行时 `dlsym` 失败）没有实测。符号在三个消费者文件里都是直接引用而不是弱链接，按第 3 节开头的 `nm` 读数，WebCore 会记录未定义符号，但没跑过真实构建确认最终报错文本。
