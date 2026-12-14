# 626 树把 23 个 16.1 系统不导出的 ImageIO 与 CoreGraphics 名字编进产物，以及给 HDR 显示面加部署目标门的补丁

`patches/ios16-imageio-hdr-surface-gate.patch` 给 `Source/WTF/wtf/PlatformHave.h` 的两个宏各加一条部署目标条款：`HAVE_SUPPORT_HDR_DISPLAY_APIS` 的 iOS 臂改为部署目标到 26.0 才为 1，`HAVE_SUPPORT_HDR_DISPLAY` 的 iOS 与 macCatalyst 臂改为部署目标到 18.0 才为 1，为两个 `CGImageSource` 入口点各补一个 17.0 的宏，并为 `CGImageGetContentHeadroom` 单独补一个 18.0 的宏。本文记录这 23 个名字为什么在 16.1 上会让进程在 dyld 阶段终止、哪些名字落在同一个宏下、清单位为什么是 23 而不是 15、SPI 审计白名单为什么必须跟着改，以及工作流按什么条件跳过这条补丁。

行号取自两棵未打补丁的检出：`/home/real186/project/ipad-pro-m2/.tmp/wk626`（下称 626 树）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）。

## 1. 两个宏都没有部署目标测试，16.1 上都是 1

`Source/WTF/wtf/PlatformHave.h:1654-1656`：

```
#if PLATFORM(MAC) || PLATFORM(IOS) || PLATFORM(MACCATALYST) || PLATFORM(VISION)
#define HAVE_SUPPORT_HDR_DISPLAY 1
#endif
```

`Source/WTF/wtf/PlatformHave.h:1849-1854`：

```
#if !defined(HAVE_SUPPORT_HDR_DISPLAY_APIS) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \
    || PLATFORM(IOS) \
    || PLATFORM(VISION))
#define HAVE_SUPPORT_HDR_DISPLAY_APIS 1
#endif
```

第一个宏没有任何版本测试，四个平台全部无条件为 1。第二个只有 macOS 分支带 `260000` 测试，iOS 与 visionOS 无条件为 1。一个 16.1 部署目标、用 26.x SDK 编译的 iOS 构建，两个宏都成立，因此整个 HDR 显示面进入编译单元。

整树 `HAVE(SUPPORT_HDR_DISPLAY)` 出现 175 处、`HAVE(SUPPORT_HDR_DISPLAY_APIS)` 出现 31 处。补丁给两个宏各加一条部署目标条款，所以这两处宏关闭后，落在它们内部的读取全部退出编译。`Source/WebCore/platform/graphics/cg/NativeImageCG.cpp:289` 的 `CGImageGetContentHeadroom` 读取原本挂在 `HAVE(SUPPORT_HDR_DISPLAY)` 下，那个宏的门槛改成 18.0 之后它在 16.1 上已经不可达；`_WKThumbnailView.mm:248` 的同一调用在 `HAVE(SUPPORT_HDR_DISPLAY_APIS)` 内，同样由 26.0 条款关掉。补丁仍然把前者改挂到自己的 `HAVE(CGIMAGE_GET_CONTENT_HEADROOM)`，理由是让这处读取带着它真正要求的那个名字，见 4.3。

`HAVE_SUPPORT_HDR_DISPLAY` 之所以也要加门，是因为它守着一个 16.1 缺失的符号：`Source/WTF/wtf/spi/cocoa/IOSurfaceSPI.h:76-78` 在 `#if HAVE(SUPPORT_HDR_DISPLAY)` 下声明 `extern const CFStringRef kIOSurfaceContentHeadroom;`，`Source/WebCore/platform/graphics/cocoa/IOSurface.mm:955`、`:966` 与同目录 `CVPixelBufferUtilities.cpp:59` 读它。`WebKitLibraries/SDKDBs/iphoneos/IOSurface.partial.sdkdb` 把 `kIOSurfaceContentHeadroom` 记为 `introduced 18`，`iPhoneOS16.2.sdk` 的 `IOSurface.tbd` 不导出任何 ContentHeadroom 符号，设备上 `dlsym` 对已加载的 `IOSurface` 句柄探测该名字返回 `MISSING`，同一轮探测里 `kIOSurfaceColorSpace`、`kIOSurfaceWidth`、`IOSurfaceSetValue`、`IOSurfaceCopyValue` 四个对照全部 `PRESENT`。18.3.1 树既不定义 `HAVE_SUPPORT_HDR_DISPLAY`，也不声明这个名字，所以加门是向老树靠拢。

## 2. `IMAGEIO_EXTERN` 展开成强 dyld 导入

`/home/real186/project/ipad-pro-m2/.tmp/sdk/iPhoneOS.sdk/System/Library/Frameworks/ImageIO.framework/Headers/ImageIOBase.h`：

```
:60  #if !defined(IMAGEIO_EXTERN)
:61  #if defined(__WIN32__)
...
:75  #else
:77  #define IMAGEIO_EXTERN extern "C" __attribute__((visibility("default")))
...
:79  #define IMAGEIO_EXTERN extern __attribute__((visibility("default")))
:82  #endif
```

`extern "C"` 只影响名字修饰，`visibility("default")` 只影响导出。两者都不改变绑定强度：`ImageIOSPI.h` 里的每一个 `IMAGEIO_EXTERN` 声明因此都是一条强导入，系统上没有该符号时 dyld 直接停止加载，不降级为 `NULL`。

626 树的 `Source/`、`Configurations/`、`Tools/` 里 `-DIMAGEIO_EXTERN` 命中 0 行，所以走的是 SDK 头文件里的定义，没有别的覆盖。

## 3. 23 个名字从哪里来

`grep -c '^IMAGEIO_EXTERN' Source/WebCore/PAL/pal/spi/cg/ImageIOSPI.h` 得 23，即 15 个常量加 8 个函数。这 23 个里 16 个在 16.1 缺失，7 个存在：

| 缺失（16 名） | 存在（7 名） |
| --- | --- |
| `CGImageSourceDisableHardwareDecoding` | `kCGImageAuxiliaryDataInfoMetadata` |
| `CGImageSourceEnableRestrictedDecoding` | `kCGImageSourceShouldCacheImmediately` |
| `CGImageGetContentAverageLightLevelNits` | `kCGImageSourceShouldPreferRGB32` |
| `CGImageSourceCopyAuxiliaryDataInfoAtIndexWithOptions` | `kCGImageSourceSkipMetadata` |
| `CGImageApplyHDRGainMap` | `kCGImageSourceSubsampleFactor` |
| `CGImageGetHDRGainMapHeadroom` | `kCGImageSourceUseHardwareAcceleration` |
| `CGImageCreatePixelBufferAttributesForHDRTarget` | `CGImageCreateFromIOSurface` |
| `kCGImageAuxiliaryDataInfoColorSpace` | |
| `kCGImageAuxiliaryDataTypeISOGainMap` | |
| `kCGImageAuxiliaryDataInfoPixelBuffer` | |
| `kCGImageAuxiliaryDataRepresentation` | |
| `kCGImageAuxiliaryDataRepresentationPixelBuffer` | |
| `kCGTargetPixelFormat` | |
| `kCGTargetHeadroom` | |
| `kCGTargetColorSpace` | |
| `kCGFlexRangeAlternateColorSpace` | |

`CGImageCreateFromIOSurface` 在 16.2 tbd 里有导出，但这个理由不足以让它留在原处：它唯一的调用点 `ShareableGainMap.cpp:178` 在 `#if HAVE(SUPPORT_HDR_DISPLAY_APIS)` 内，16.1 不编译那个函数体，imports 表里因此没有它，SPI 审计会报未使用。所以它跟着其余 11 名一起进门。

另外 7 个缺失名字不由 `ImageIOSPI.h` 声明，也不出现在本机 16.2 SDK 的任何头文件里，16.2 的 `ImageIO.tbd` 与 `CoreGraphics.tbd` 同样一个都不导出。它们的名字与调用点来自 WebCore 的编译单元：

| 名字 | 调用点 | 引入版本 |
| --- | --- | --- |
| `CGImageGetContentHeadroom` | `NativeImageCG.cpp:289`、`_WKThumbnailView.mm:248` | 18 |
| `CGImageCreateWithContentHeadroom` | `ShareableBitmapCG.mm:249` | 18 |
| `CGContextSetContentToneMappingInfo` | `GraphicsContextCG.cpp:344`、`:449` | 26 |
| `CGContextGetEDRTargetHeadroom` | `GraphicsContextCG.cpp:402` | 18 |
| `CGContextSetEDRTargetHeadroom` | `GraphicsContextCG.cpp:413`、`:450` | 18 |
| `kCGImageSourceDecodeRequest` | `ImageDecoderCG.cpp:131` | 17 |
| `kCGImageSourceDecodeToHDR` | `ImageDecoderCG.cpp:131` | 17 |

16 + 7 = 23。这是本文与补丁注释里 23 的口径，也是工作流注释里的数字。

## 4. 两个已有宏的门槛与三个新宏

### 4.1 `HAVE_SUPPORT_HDR_DISPLAY_APIS` 与 `HAVE_SUPPORT_HDR_DISPLAY`

`HAVE_SUPPORT_HDR_DISPLAY_APIS` 的 iOS 臂加 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 260000`，macOS 的 `260000` 是上游原有写法，不改。`HAVE_SUPPORT_HDR_DISPLAY` 换成 `(PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) || PLATFORM(VISION)`：macOS 用 26.0，iOS 与 macCatalyst 用 18.0。两个块都保留 visionOS 原文的答案，那一块从没有版本测试，visionOS 1.0 起就配 HDR 屏，本机没有数据支持收窄它。

26.0 的依据在 626 树的 SDKDB 里：`QuartzCore.partial.sdkdb` 把 `contentsHeadroom` 与 `preferredDynamicRange` 记在 26，`UIKitCore.partial.sdkdb` 把 `UITraitHDRHeadroomUsageLimit` 与 `hdrHeadroomUsageLimit` 记在 26，与 macOS 臂已有的 `260000` 一致。

18.0 的依据是 `HAVE_SUPPORT_HDR_DISPLAY` 守着的那个符号：`IOSurface.partial.sdkdb` 把 `_kIOSurfaceContentHeadroom` 记为 `introduced 18`，16.2 的 `IOSurface.tbd` 不导出它；同一代 CoreGraphics 的 `CoreGraphics.partial.sdkdb` 把 `CGImageGetContentHeadroom`、`CGImageCreateWithContentHeadroom`、`CGContextGetEDRTargetHeadroom`、`CGContextSetEDRTargetHeadroom` 一并记在 18。门槛定在 18.0 而不是 26.0，正是因为这四个名字和 `kIOSurfaceContentHeadroom` 都在 18 就有，16.2 的 tbd 一个都不导出。

### 4.2 两个 `CGImageSource` 入口点：17.0

`CGImageSourceDisableHardwareDecoding` 与 `CGImageSourceEnableRestrictedDecoding` 在 16.1 缺失、16.2 也缺失，17.0 才有。18.3.1 树对这两个名字用的就是 17.0 条件（`Source/WTF/wtf/PlatformHave.h:1521-1529`），补丁照抄那段，新增 `HAVE_CGIMAGESOURCE_DISABLE_HARDWARE_DECODING` 与 `HAVE_CGIMAGESOURCE_ENABLE_RESTRICTED_DECODING`，并在 `ImageIOSPI.h` 里一人一个 `#if`。

不能把这两个名字塞进 HDR 显示面的宏：它们不在 HDR 面上，17.0 到 25.x 之间可用，挂到 26.0 会平白丢掉四代系统上的 HEIC 与 AVIF 受限解码。

### 4.3 `CGImageGetContentHeadroom`：18.0，单独一个宏

`NativeImageCG.cpp:289` 的读取原先挂 `HAVE(SUPPORT_HDR_DISPLAY)`。补丁给它单独一个 `HAVE_CGIMAGE_GET_CONTENT_HEADROOM`，条件写成显式的平台与版本组合，而不是引用 `HAVE_SUPPORT_HDR_DISPLAY_APIS`：这样这段读起来与相邻块同形，也不依赖两个宏在本文件里的先后顺序。macOS 沿用 26.0，iOS 与 macCatalyst 用 18.0，visionOS 保留自己块的答案。

`CoreGraphics.partial.sdkdb` 记录 `CGImageGetContentHeadroom` 的 `introduced` 为 18，与 `CGImageCreateWithContentHeadroom`、`CGContextGetEDRTargetHeadroom`、`CGContextSetEDRTargetHeadroom` 同代；`iPhoneOS16.2.sdk` 的 `CoreGraphics.tbd` 四个都不导出。本次补丁之后，这个宏的条件与 `HAVE_SUPPORT_HDR_DISPLAY` 逐项相同，所以它不改变任何平台上的答案，16.1 上的可达性由显示面宏的 18.0 条款单独就能保证。保留它的原因是这处读取读的是一个 CoreGraphics 名字，而它所在的宏描述的是整块 HDR 显示面；两个阈值今后若分开调整，读取跟着自己的名字走，不会因为显示面的门槛变化而被顺带打开或关闭。

### 4.4 函数外壳不能整个挂宏

`ImageDecoderCG::hasHDRGainMap()` 的声明在 `ImageDecoderCG.h:54` 无条件，定义在 `ImageDecoderCG.cpp:401`，`endif` 落在函数体内部（`:450`），所以这个函数在任何平台上都存在，宏关闭时退回 `return false`。如果补丁给整个函数体套一层 `#if`，声明有、定义无，链接阶段报未定义符号。补丁只把函数体内的 `#if HAVE(SUPPORT_HDR_DISPLAY)`（`:403`）改成 `#if HAVE(SUPPORT_HDR_DISPLAY_APIS)`。

`ShareableBitmapCG.mm` 的 `createPlatformImage()` 是另一种情形：它本来就无条件编译，补丁把调用 `applyGainMapToBaseImage()` 的那一段放进 `#if HAVE(SUPPORT_HDR_DISPLAY_APIS)`，宏关闭时走 `#else` 返回基图，`shareableGainMap` 用 `UNUSED_PARAM` 消掉未使用告警。`ShareableGainMap.cpp` 的 `applyGainMapToBaseImage()` 定义整个挂进同一个宏，因为它的声明在 `ShareableGainMap.h:41`，这里只剩调用点一处。

## 5. SPI 审计白名单的两处改动

WebCore 与 WebKit 两个 target 各有一份 allowlist，宏关闭后对应名字不再进 imports 表，`audit-spi` 会把它们报成 `UnusedAllowedName`，构建失败。两份都要改。

`Source/WebCore/Configurations/AllowedSPI.toml` 的十二名条目（`:131` 起）加一行 `requires = [ "HAVE_SUPPORT_HDR_DISPLAY_APIS" ]`。`Source/WebKit/Configurations/AllowedSPI-legacy.toml:740-741` 的两个名字从无门块里删掉，改成两个各自带 `requires` 的块：`HAVE_CGIMAGESOURCE_DISABLE_HARDWARE_DECODING` 与 `HAVE_CGIMAGESOURCE_ENABLE_RESTRICTED_DECODING`。

`requires` 在这个仓库里确实生效，不是理论推断。用 `webkitapipy.sdkdb.SDKDB` 与 `APIReport` 对着 16.1 的真实导出表跑过四组：

| allowlist 形态 | 报出的 `UnusedAllowedName` |
| --- | --- |
| 12 名无门 | 12 条 |
| 加 `requires = ["HAVE_SUPPORT_HDR_DISPLAY_APIS"]`，宏不在 conditions | 0 条 |
| 同上，宏在 conditions（26.0） | 0 条 |
| WebKit 侧 2 名无门 | 2 条 |
| WebKit 侧 `requires-os 26` | 0 条 |
| WebKit 侧 `requires-os 17` | 0 条 |

生效路径是 `generate-platform-args` 把每个为真的 `HAVE_` 写进 `platform-enabled-swift-args.<arch>.resp`，`audit-spi-if-needed.sh:46` 用 `@file` 读回，审计看到的值与编译器看到的一致。选 `requires` 而不是 `requires-os`，是因为前者直接引用那个宏，后者要把阈值再写一遍，两处改一处漏就会静默失配。

## 6. 补丁的十个段落

顺序是 `PlatformHave.h`、`AllowedSPI.toml`、`ImageIOSPI.h`、`ImageDecoderCG.cpp`、`NativeImageCG.cpp`、`ShareableBitmapCG.mm`、`ShareableGainMap.cpp`、`AllowedSPI-legacy.toml`、`WebPage.cpp`、`WebProcessCocoa.mm`，共十个 `diff --git` 段、326 行。

`ImageIOSPI.h` 的开头注释同时重写：本补丁的早期版本把这处写成「Nine of the constants and six of the entry points」（即 15），626 树本身没有这句话。15 对应的是「缺失的声明」，不是「缺失的全部名字」。新注释逐个列出 16 个 ImageIO 名与 7 个 CoreGraphics 名，每个带调用点行号，并说明 23 与 15 的关系。

## 7. 检查脚本的判据

`scripts/check-imageio-hdr-surface-gate.py` 做两件事，对应两个独立的失效方向。

**第一件：宏的版本语义。** 锚定 `#define <宏>`，把它上面那一整段 `#if` 连同定义一起取出（`extract_block()`），用 clang `-E -P` 加固定前导逐平台求值（`evaluate_block()`），五个宏共 31 条用例。`HAVE_SUPPORT_HDR_DISPLAY_APIS` 十一条（iOS 16.1/17.0/18.4/25.0 期望 0、26.0 期望 1；macCatalyst 16.1 与 26.0 期望 0；macOS 15 期望 0、26 期望 1；visionOS 1.0 与 26.0 期望 1）、`HAVE_SUPPORT_HDR_DISPLAY` 九条（iOS 16.1、17.5 与 macCatalyst 16.1、macOS 15 期望 0，iOS 18.0、macCatalyst 18.0、macOS 26 期望 1，visionOS 1.0 与 26.0 期望 1）、`HAVE_CGIMAGESOURCE_DISABLE_HARDWARE_DECODING` 四条（iOS 16.1 期望 0、17.0 期望 1；macOS 13 期望 0、14 期望 1）、`HAVE_CGIMAGESOURCE_ENABLE_RESTRICTED_DECODING` 两条（iOS 16.1 期望 0、17.0 期望 1）、`HAVE_CGIMAGE_GET_CONTENT_HEADROOM` 五条（iOS 16.1/17.5 期望 0、18.0 期望 1；macOS 15 期望 0、26 期望 1）。

**第二件：调用点的门。** `reachable_references()` 逐行扫描 `CONSUMERS` 的九个文件，维护 `#if/#elif/#else/#endif` 的分支栈。一个名字算已保护，当且仅当某一层分支把它对应的宏打开；这条分支在 16.1 上是死代码，名字进不了 imports 表。注释先被 `strip_comments()` 抹成空格，行号不变——`ImageDecoderCG.cpp:414` 与 `ImageIOSPI.h` 自己的注释块都用散文写出了这些名字，把注释当引用会让文档本身变成缺陷。

否定形态单独处理：`#if !HAVE(...)`、`#ifndef HAVE_...`、`#if !defined(HAVE_...)`、`#if HAVE(...) == 0` 都是宏为 0 的分支，正是 16.1 上编译进去的那一支，绝不能算门。`CGImageGetContentHeadroom` 接受两个门中的任意一个（`_WKThumbnailView.mm` 走 HDR 宏、`NativeImageCG.cpp` 走自己的宏），其余名字各只有一个。

`CONSUMERS` 的九个文件按路径读取，文件读不到时其中的名字就离开了覆盖范围。一个文件缺失时，只要它的名字在树里还有活着的痕迹，它就算一条 finding：痕迹指某个它需要的门禁宏在表头里有块，或别的仍在的列出文件里还写着它能携带的名字。这时普通模式打印 `FAIL <path>: not found under <root>, so its absent ImageIO names are not checked` 并退出 1；`--needs-gate` 打印 `cannot tell: <path> is not under <root>, so it cannot be checked for an absent ImageIO name` 并退出 1。两个痕迹都没有才算可以缺失：`ShareableGainMap.cpp` 在 18.3.1 树上就属于这种情形，那里没有 `HAVE_SUPPORT_HDR_DISPLAY_APIS` 的块，也没有任何列出文件写它的名字，文件缺失只打印一条点名 note。该树仍带着两个 `CGImageSource` 宏的块，所以普通模式照常走用例比对并以 `Result: PASS` 收尾，`--needs-gate` 保持 3；一个门禁宏的块都没有的树则在 note 之后以 `Result: PASS (skipped)` 收尾，那里的 note 不提树里有没有同名的引用，只说表头没有可对照的门禁宏。九个文件全部缺失时，脚本不打印 `ok   every absent ImageIO name sits behind a guard that is off`，改说 `FAIL no listed consumer file exists under <root>`。有文件被豁免缺失时该句也不打印，脚本逐个打印点名 note 说明这个文件没有被读到；`--needs-gate` 在部分文件缺失时打印 `not needed: only N of the M listed consumer files were read under <root>`。626 树带齐九个文件，普通模式照旧 38 条 FAIL、退出 1，判定模式 38 条 `needed`、退出 0；`.tmp183/wk183` 缺 `ShareableGainMap.cpp`，它的名字没有任何痕迹，属于豁免缺失，普通模式打印一条点名 note 后 `Result: PASS`、退出 0，判定模式打印同一条 note 与 `not needed: only 8 of the 9 listed consumer files were read under ...`、退出 3。

退出码：`0` 需要补丁、`1` 无法判断、`3` 不需要。`--needs-gate` 时 `0` 与 `3` 的含义不变，`1` 仍表示无法读取。

## 8. 四棵树上的读数

| 场景 | 普通模式 | `--needs-gate` |
| --- | --- | --- |
| 未打补丁 626 树 | 1（38 条 FAIL） | 0 |
| 已打补丁树 | 0（`Result: PASS`） | 3 |
| 18.3.1 树 | 0（`Result: PASS`） | 3 |
| `PlatformHave.h` 缺失 | 1 | 1 |

未打补丁那 38 条 = 宏表 8 条（`HAVE_SUPPORT_HDR_DISPLAY_APIS` 在 iOS 16.1/17.0/18.4/25.0 上为 1；`HAVE_SUPPORT_HDR_DISPLAY` 在 iOS 16.1/17.5、macCatalyst 16.1 与 macOS 15 上为 1）加可达引用 30 条。18.3.1 树整棵 `grep -c SUPPORT_HDR_DISPLAY` 得 0，没有 `ShareableGainMap` 文件，`ImageIOSPI.h` 只有 7 个 `IMAGEIO_EXTERN` 声明（5 个常量、2 个函数）加 2 个裸声明，因此没有可达引用。该树的 `PlatformHave.h:1521-1529` 带着两个 `CGImageSource` 宏的 17.0 条件块，所以普通模式走用例比对并以 `Result: PASS` 收尾，而不是打印 `SKIP`；`--needs-gate` 报 3，因为这两个宏在那个部署目标上的答案已经与 26 要求一致。

`scripts/test-check-imageio-hdr-surface-gate.py` 覆盖 36 个用例，最后一行 `all cases pass`、退出码 0。

补丁的可应用性用与工作流相同的命令核过：把 626 树的十个文件放进一个干净 git 仓库，`git apply --check -v` 与 `git apply` 都通过，十个文件与生成补丁的工作树逐字节一致。

## 9. 工作流里的注册

`.github/workflows/build-webkit.yml` 里五处注册点，另有一个独立步骤。每处按它在文件里的文本定位，不按行号：新增任何一条门禁都会把下方所有行号推开，而定位文本不随编辑移动。

| 注册点 | 内容 |
| --- | --- |
| 标志初始化 | `ref_needs_imageio_hdr_gate=0`，在 CoreGraphics、CoreText、IOSurface 三条 alpha 门禁的标志之后 |
| 预检 | 先判 `[ -f WebKit/Source/WTF/wtf/PlatformHave.h ]`，再跑 `check-imageio-hdr-surface-gate.py --needs-gate`；退出码 0 置标志，3 保持 0，其它值打印 `::error::check-imageio-hdr-surface-gate.py cannot decide for ${WEBKIT_REF}: exit ${imageio_hdr_gate_status}` 并 `exit 1` |
| 回显 | `the ImageIO HDR surface gate patch is required in ${WEBKIT_REF}: ${ref_needs_imageio_hdr_gate}`，与其余 `ref_*` 标志的回显放在一起 |
| `case` 臂 | `ios16-imageio-hdr-surface-gate.patch)`；`git apply --check` 失败时进这个臂：标志不为 1 打印 `${WEBKIT_REF} has no open HAVE_SUPPORT_HDR_DISPLAY block to gate: $p` 并跳过，标志为 1 打印 `REQUIRED PATCH DOES NOT APPLY: $p` 并 `exit 1` |
| 应用后复检 | `basename "$p")" = ios16-imageio-hdr-surface-gate.patch` 命中时以普通模式跑同一个脚本（不用 `--needs-gate`），失败打印 `PATCH APPLIED BUT HAS NO EFFECT: $p` 并 `exit 1` |

一个独立步骤：

| 标题 | 条件 |
| --- | --- |
| `Check the ImageIO HDR surface is compiled out below its deployment target` | `if: success()` |

这个步骤以普通模式跑同一个脚本，不看 `apply_patch` 的结果，因为跳过补丁的那次运行最需要这个答案：补丁没打上时，只有这一步会指出十六个 ImageIO 名与七个 CoreGraphics 名仍在编译单元里。

整份工作流的 YAML 用 `yaml.safe_load` 解析通过，每个 `run:` 块逐个 `bash -n` 全部通过。

## 10. 没有执行的部分

- 补丁没有在真机 iOS 16.1 上跑完整构建与启动。各名字缺失的证据来自两处：设备上用 `dlsym` 对已加载的 ImageIO 句柄逐个探测，以及 `iPhoneOS16.2.sdk` 的 `ImageIO.tbd` 与 `CoreGraphics.tbd` 导出表，两者逐名一致。
- `HAVE_SUPPORT_HDR_DISPLAY` 加上 18.0 条款后，175 处读取点只在预处理器层面确认了配对：`IOSurfaceSPI.h:76-78` 的声明、`IOSurface.mm:947-969` 与 `CVPixelBufferUtilities.cpp:57-60` 的读取都在同一个宏内，`PlatformCALayerClient.h:86` 与 `GraphicsContext.h:238` 提供无条件默认实现，`RemoteLayerTree.serialization.in:101-103` 用同一个宏包住该字段。整棵树的编译与链接没有跑，因为本机没有 16.1 真机构建环境。
- `RemoteGraphicsContextProxy.cpp:353-358` 在 `HAVE(SUPPORT_HDR_DISPLAY_APIS)` 内读写 `m_maxEDRHeadroom`，而声明在 `HAVE(SUPPORT_HDR_DISPLAY)` 内。`_APIS` 打开而 `DISPLAY` 关闭需要「iOS 部署目标 ≥ 26.0 且 < 18.0」，这个组合不存在，所以两处方向不一致但实际走不到。
- 本机只有 iPhoneOS 16.2 公有 SDK，`ImageIOSPI.h:34-39` 的 `USE_APPLE_INTERNAL_SDK=1` 分支没有覆盖。该分支直接包含私有头文件，不经过本补丁新增的 `#if`，在内部 SDK 下行为不变。
- 没有 llvm-nm 导出的导入表证据。运行期判据只有设备上的 `dlsym` 读数与 tbd 导出表两处。
- `hasHDRGainMap()` 在 16.1 到 25.x 上恒返回 `false`。这是宏关闭后的直接结果：`frameGainMapAtIndex()` 与 `isHDRGainMap` 那几处读取同样在 `HAVE(SUPPORT_HDR_DISPLAY_APIS)` 内，不带 gain map 的解码路径与 18.3.1 树一致。
- 26.0 部署目标下的构建没有验证。宏为 1 时的代码路径与 626 树当前形态相同。
