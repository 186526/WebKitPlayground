# 626 树把两个 CoreGraphics 宏退回给所有 COCOA 平台，以及恢复 18.3.1 版本条件并同步 SPI 白名单的三个补丁

626 树的 `Source/WTF/wtf/PlatformHave.h` 用一句 `#if PLATFORM(COCOA)` 定义 `HAVE_CGSTYLE_COLORMATRIX_BLUR`，又用 `#if !defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT) && PLATFORM(COCOA)` 定义 `HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT`，两处都没有部署目标判断。18.3.1 在这两个宏上都保留了五个平台的版本子句。本项目按 `IPHONEOS_DEPLOYMENT_TARGET=16.1` 构建，于是这两处把三处在 16.1 设备上并不存在的 CoreGraphics 函数编进了二进制。

三份补丁按职责分工：

- `patches/ios16-cgstyle-colormatrix-blur-gate.patch` 恢复 `HAVE_CGSTYLE_COLORMATRIX_BLUR` 的版本子句；
- `patches/ios16-coregraphics-pdf-area-of-interest-gate.patch` 恢复 `HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT` 的版本子句，并保留原有的 `!defined` 守卫；
- `patches/ios16-spi-audit-legacy-coregraphics-symbols.patch` 把被这两道门关掉调用的三个 SPI 名称移进 `requires-os = ["iOS >= 17.00"]` 的块，否则 WebCore 与 WebKit 的 SPI 审计会把它们报成未使用，在 `PhaseScriptExecution "Audit SPI use"` 处停下构建。

行号取自两棵未打补丁的检出：`/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）。设备读数取自 2026-12-13 对 iPad14,4（Darwin 22.1.0，iOS 16.1）的一次探针。

## 1. 两个宏在 626 树与 18.3.1 树的原文

626 树 `PlatformHave.h:1401-1403`：

```
#if PLATFORM(COCOA)
#define HAVE_CGSTYLE_COLORMATRIX_BLUR 1
#endif
```

626 树 `PlatformHave.h:1561-1563`：

```
#if !defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT) && PLATFORM(COCOA)
#define HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT 1
#endif
```

18.3.1 树 `PlatformHave.h:1589-1595`（注意没有 `!defined` 守卫）：

```
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \
    || PLATFORM(VISION) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_CGSTYLE_COLORMATRIX_BLUR 1
#endif
```

18.3.1 树 `PlatformHave.h:1762-1769`（保留 `!defined` 守卫，并且 `APPLETV` 子句排在 `WATCHOS` 之前）：

```
#if !defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \
    || PLATFORM(VISION))
#define HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT 1
#endif
```

两个宏在 626 树 `Source/` 里各自只有上面这一处定义，没有任何其它文件定义或重定义它们；其余出现都是 `HAVE(...)` 形式的使用点。工作流也不通过命令行传 `-DHAVE_CGSTYLE_COLORMATRIX_BLUR` 或 `-DHAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT`，所以这段预处理块是唯一的开关。

核对命令：

```bash
cd /home/real186/project/ipad-pro-m2/.tmp626
grep -rn "CGSTYLE_COLORMATRIX_BLUR" Source/
grep -rn "COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT" Source/
```

`CGSTYLE_COLORMATRIX_BLUR` 共 10 处：`PlatformHave.h:1402` 是唯一的 `#define`，其余九处是 `HAVE()` 使用，分布在 `CoreGraphicsSPI.h:283`、`:302`、`:506`，`GraphicsContextCG.cpp:1153`、`:1194`、`:1202`，`GraphicsContextCG.h:164`，`FEColorMatrix.cpp:155`，`FEGaussianBlur.cpp:178`（`WebCore` 的 `FEGaussianBlur` 那一处还要求 `HAVE(CGSTYLE_FIXES_DROP_SHADOW_BLUR)` 同时成立）。其中 `GraphicsContextCG.cpp:1202` 是 `setCGStyle` 里 `WTF::switchOn(*style, ...)` 的 `GraphicsColorMatrix` 分支。`COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT` 只有 `PlatformHave.h:1561` 的 `!defined` 判断与 `:1562` 的定义，加上三个使用点：`CoreGraphicsSPI.h:55`、`PDFKitSPI.h:94`、`UnifiedPDFPlugin.mm:2084`。

## 2. 两个宏关掉的调用链

`HAVE_CGSTYLE_COLORMATRIX_BLUR` 覆盖的调用：

| 位置 | 内容 |
| --- | --- |
| `Source/WebCore/PAL/pal/spi/cg/CoreGraphicsSPI.h:283-295` | `CGGaussianBlurStyle` 与 `CGColorMatrixStyle` 两个结构体的定义 |
| `CoreGraphicsSPI.h:302-305` | `kCGStyleGaussianBlur` 与 `kCGStyleColorMatrix` 两个枚举值 |
| `CoreGraphicsSPI.h:506-509` | `CGStyleCreateGaussianBlur` 与 `CGStyleCreateColorMatrix` 的声明；`:505` 的 `CGStyleCreateShadow2` 在宏外 |
| `Source/WebCore/platform/graphics/cg/GraphicsContextCG.h:164-167` | `setCGGaussianBlur` 与 `setCGColorMatrix` 两个成员函数的声明 |
| `Source/WebCore/platform/graphics/cg/GraphicsContextCG.cpp:1153` | `setCGGaussianBlur` 与 `setCGColorMatrix` 定义的 `#if HAVE(CGSTYLE_COLORMATRIX_BLUR)` 从这一行开，`:1178` 关 |
| `GraphicsContextCG.cpp:1164` | `CGStyleCreateGaussianBlur` 的调用 |
| `GraphicsContextCG.cpp:1168-1177` | `setCGColorMatrix` 的函数体；`:1175` 是 `CGStyleCreateColorMatrix` 的调用 |
| `GraphicsContextCG.cpp:1194-1199` | `setCGStyle` 的 `GraphicsGaussianBlur` 分支，宏为 0 时走 `ASSERT_NOT_REACHED()` |
| `GraphicsContextCG.cpp:1202-1207` | 同上的 `GraphicsColorMatrix` 分支 |
| `GraphicsContextCG.cpp:1251-1253` | `didUpdateState` 把 `Change::Style` 交给 `setCGStyle` |
| `Source/WebCore/platform/graphics/filters/FEColorMatrix.cpp:155-160` | 只有宏为 1 时，`FECOLORMATRIX_TYPE_MATRIX`、`FECOLORMATRIX_TYPE_SATURATE`、`FECOLORMATRIX_TYPE_HUEROTATE` 三种模式才加入 `FilterRenderingMode::GraphicsContext` |
| `FEColorMatrix.cpp:184-199` | `createGraphicsStyle` 为这三种模式返回 `GraphicsColorMatrix`，最终由 `:1175` 变成 `CGStyleCreateColorMatrix` 的实参 |
| `Source/WebCore/platform/graphics/GraphicsContextSwitcher.cpp:41-42` | 渲染模式里含 `GraphicsContext` 时选 `TransparencyLayerContextSwitcher` |
| `Source/WebCore/platform/graphics/filters/FilterEffect.cpp:207-215` | `createFilterStyle` 调用 `createGraphicsStyle` |
| `Source/WebCore/platform/graphics/filters/FEGaussianBlur.cpp:178-181` | 宏与 `HAVE(CGSTYLE_FIXES_DROP_SHADOW_BLUR)` 同时成立、且 `stdX == stdY` 时，才加入 `GraphicsContext` 渲染模式 |

`HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT` 覆盖的调用：

| 位置 | 内容 |
| --- | --- |
| `Source/WebCore/PAL/pal/spi/cg/CoreGraphicsSPI.h:55-57` | `#include <CoreGraphics/CGPDFPageLayout.h>` 的条件，同时要求 `ENABLE(UNIFIED_PDF)` |
| `CoreGraphicsSPI.h:338-346` | `CGPDFAreaOfInterest`、`CGPDFPageLayoutRef`、`CGPDFPageLayoutGetAreaOfInterestAtPoint` 的声明，整段在 `#if ENABLE(UNIFIED_PDF)` 之内 |
| `Source/WebKit/Platform/spi/Cocoa/PDFKitSPI.h:94-98` | `PDFPage (IPI)` 分类里 `- (CGPDFPageLayoutRef) pageLayout` 的声明 |
| `Source/WebKit/WebProcess/Plugins/PDF/UnifiedPDF/UnifiedPDFPlugin.mm:2084-2092` | `pdfElementTypesForPagePoint` 在 `isTaggedPDF()` 成立后取 `[page pageLayout]`，`:2086` 调用 `CGPDFPageLayoutGetAreaOfInterestAtPoint` |
| `Source/WTF/wtf/PlatformEnableCocoa.h:731-734` | `ENABLE_UNIFIED_PDF_BY_DEFAULT` 在 iOS 上为 1，所以上面那个文件参与编译 |

触达条件因此很普通：任何使用 `filter: saturate()` 或 `filter: hue-rotate()` 的页面会走到 `CGStyleCreateColorMatrix`，任何在统一 PDF 插件里打开的带标签 PDF 会走到 `CGPDFPageLayoutGetAreaOfInterestAtPoint`。两者都不需要特殊输入。

## 3. 16.1 设备的读数

2026-12-13 在 iPad14,4（iOS 16.1，Darwin 22.1.0）上用 python3 与 ctypes 对 `/usr/lib/libCoreGraphics` 逐个 `dlsym`，结果如下。

| 函数 | 结果 |
| --- | --- |
| `CGStyleCreateColorMatrix` | MISSING |
| `CGStyleCreateGaussianBlur` | MISSING |
| `CGPDFPageLayoutGetAreaOfInterestAtPoint` | MISSING |
| `CGStyleCreateShadow2` | PRESENT |
| `CGStyleCreateFocusRingWithColor` | PRESENT |
| `CGContextSetStyle` | PRESENT |
| `CGColorMatrixMake` | PRESENT |
| `CGPDFPageGetBoxRect` | PRESENT |

后五行是对照组：16.1 的设备带这套样式 SPI，也带 PDF 页布局那个类型，缺的恰好是这两个宏所保护的三个函数。这排除了「整个 CGStyle 或整个 PDF 布局接口在 16.1 上都不存在」这种更粗的解释，也说明把宏关到 16.x 不会连带关掉 16.1 上还能工作的调用。

## 4. 两个宏补丁的 hunk

`patches/ios16-cgstyle-colormatrix-blur-gate.patch` 只有一个 hunk `@@ -1398,7 +1398,16 @@`：把 `#if PLATFORM(COCOA)` 换成 18.3.1 的五平台子句，并在上方加五行注释。注释写明三个函数在 16.1 上缺失、四个对照函数存在、18.3.1 带这个子句、626 把它退成了 `PLATFORM(COCOA)`，以及 `GraphicsContextCG.cpp:1164` 与 `:1175` 两个调用点。

`patches/ios16-coregraphics-pdf-area-of-interest-gate.patch` 只有一个 hunk `@@ -1558,7 +1558,16 @@`：把 `#if !defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT) && PLATFORM(COCOA)` 换成同样的五平台子句，保留 `!defined` 守卫，注释指明 `UnifiedPDFPlugin.mm:2086`。

两处的平台子句逐字照抄 18.3.1，包括 PDF 块里 `APPLETV` 排在 `WATCHOS` 之前的顺序。这样 18.3.1 树与 626 树打补丁后的块在文本上一致，后续 diff 里不会再出现这两处差异。

两个补丁作用在 `Source/WTF/wtf/PlatformHave.h` 的相邻区域但不重叠：`1398-1404` 与 `1558-1564` 相距 160 行，可以任意顺序应用。

## 5. 三个 SPI 名称为什么需要第三个补丁

两道门把调用编掉之后，`CGStyleCreateColorMatrix`、`CGStyleCreateGaussianBlur`、`CGPDFPageLayoutGetAreaOfInterestAtPoint` 在 16.1 的二进制里不再出现，可是两份 `AllowedSPI-legacy.toml` 仍然允许它们。webkitapipy 对「在允许表里、但没有任何编译单元导入」的名称报错：

```
error: allowed symbol "CGStyleCreateColorMatrix" is not used
```

这条错误的产生路径：`Tools/Scripts/libraries/webkitapipy/webkitapipy/sdkdb.py:577-583` 为这类名称产出 `UnusedAllowedName`，`reporter.py:71` 把它格式化成 `{file}: {severity}: allowed symbol "{name}" is not used`，`program.py` 的 `--errors` 默认为真，所以这个诊断是错误而不是警告，`PhaseScriptExecution "Audit SPI use"` 随之失败。CI run `49002233461` 记录了同形失败，四条错误针对另外四个名称。

三个名称在未打补丁的 626 树里的位置：

| 名称 | 文件 | 行号 | 所属块 | 所在列表 |
| --- | --- | --- | --- | --- |
| `CGStyleCreateColorMatrix` | `Source/WebCore/Configurations/AllowedSPI-legacy.toml` | 563 | 块头在 132 行 | `symbols`（432-896 行，463 项） |
| `CGStyleCreateGaussianBlur` | 同上 | 565 | 同上 | 同上 |
| `CGPDFPageLayoutGetAreaOfInterestAtPoint` | `Source/WebKit/Configurations/AllowedSPI-legacy.toml` | 743 | 块头在 88 行 | `symbols`（727-914 行，186 项） |

两个 WebCore 名称所在的块从 132 行一直延伸到文件末行 896，共 765 行，没有 `requires`、没有 `requires-os`、没有 `requires-sdk`。WebKit 名称所在的块从 88 行到 935 行，同样不带任何条件。

`patches/ios16-spi-audit-legacy-coregraphics-symbols.patch` 在两个文件里各做两件事：从原块删掉名称，在文件末尾追加一个新块，块内只有这两个或一个名称，带 `requires-os = ["iOS >= 17.00"]`。

## 6. 为什么门是 `requires-os` 而不是 `requires`

`sdkdb.py:478-495` 的 `_materialize_active_conditions` 沿 `condition_chain` 递归，只把链上每个条件都成立的条目放进 `active_cond`；`:537` 的未使用查询带 `HAVING allow_found > 0`。一条 `requires-os` 不成立的记录不会进入 `active_cond`，因此既不报「未使用」也不报「未识别」。

`requires` 读的是 `ENABLE_*`、`HAVE_*` 一类开关，由 `audit-spi` 从 `platform-enabled-swift-args.${arch}.resp` 参数文件读入，而该文件由 `Source/WTF/Scripts/generate-platform-args:82-84` 从 `GCC_PREPROCESSOR_DEFINITIONS` 生成，不含 `OTHER_CFLAGS`。本项目的构建命令行在 `OTHER_CFLAGS` 里传 `-DUSE_EXTENSIONKIT=0`，两套开关在既有读数里确实分叉过（见 `docs/ios16-spi-audit-legacy-allowlist-split.md` 第 5 节）。`requires-os` 不经过这条推导：`sdkdb.py:452` 把 `__OS_VERSION_iOS` 写成被审计二进制自己的 dyld platform minos，等于 `IPHONEOS_DEPLOYMENT_TARGET`；`semver_to_int("17.00")` 得 170000（`sdkdb.py:86-96`），与 `PlatformHave.h` 里的 `>= 170000` 是同一个阈值。

于是三处门与三处 C++ 开关取同一个数值，判断依据也是同一个量。

## 7. 两个 hunk 各自的前置条件：WebCore 侧依赖 split，WebKit 侧不依赖 imageio

本补丁在 `Source/WebCore/Configurations/AllowedSPI-legacy.toml` 与 `Source/WebKit/Configurations/AllowedSPI-legacy.toml` 各留一组 hunk，两组 hunk 的前置条件不同。

WebCore 侧的前置条件是真的。`patches/ios16-spi-audit-legacy-allowlist-split.patch` 从 WebCore 的 132 行块里删掉六个名称、在文件末尾追加四个新块，把文件从 896 行改成 949 行。本补丁的 WebCore hunk 头是 `@@ -556,9 +556,7 @@` 与 `@@ -947,3 +945,22 @@`，锚定的是 split 之后的 949 行文件：`556` 附近是 `symbols` 列表里 `CGStyleCreateShadow2` 一带，`945` 是 split 追加之后的文件末尾。对**未打** split 补丁的 626 文件单独跑本补丁：

```
$ git apply --unidiff-zero --check .../ios16-spi-audit-legacy-coregraphics-symbols.patch
error: patch failed: Source/WebCore/Configurations/AllowedSPI-legacy.toml:947
rc=1
```

先打 split、再打本补丁：

```
$ git apply --unidiff-zero .../ios16-spi-audit-legacy-allowlist-split.patch
rc=0
$ git apply --unidiff-zero --check .../ios16-spi-audit-legacy-coregraphics-symbols.patch
rc=0
$ git apply --unidiff-zero .../ios16-spi-audit-legacy-coregraphics-symbols.patch
rc=0
$ git status --porcelain
 M Source/WebCore/Configurations/AllowedSPI-legacy.toml
 M Source/WebKit/Configurations/AllowedSPI-legacy.toml
```

WebKit 侧的前置条件已经去掉。`patches/ios16-imageio-hdr-surface-gate.patch` 在同一个文件里做两件事：从 `symbols` 列表删掉 `CGImageSourceDisableHardwareDecoding` 与 `CGImageSourceEnableRestrictedDecoding`，并在文件末尾追加两个各带 `requires = ["HAVE_CGIMAGESOURCE_..."]` 的块。它删的那两行曾经是本补丁 WebKit hunk 的上下文，而本补丁要删的 `CGPDFPageLayoutGetAreaOfInterestAtPoint` 又是 imageio hunk 的上下文行，两边各把对方的上下文当作自己的上下文，所以谁先落地都会让另一个失败。

现在的 WebKit hunk 只锚定两份补丁都不改的名称：被删行上方是 `CGPDFDocumentIsTaggedPDF`，下方是 `CGSVGDocumentCreateFromData`、`FBSActivateForEventOptionTypeBackgroundContentFetching`、`FBSOpenApplicationOptionKeyActivateForEvent`、`FBSOpenApplicationOptionKeyPayloadOptions`。hunk 头是 `@@ -742,6 +742,5 @@`，6 行旧侧、5 行新侧，与被删的一行相符；742 是 626 未打补丁文件里的行号，也就是 `---` 行声明的那个文件。

在 626 检出（HEAD `2c78fb2b07`）上按工作流的顺序打三个补丁：

```
$ git apply --unidiff-zero .../ios16-imageio-hdr-surface-gate.patch
rc=0
$ git apply --unidiff-zero .../ios16-spi-audit-legacy-allowlist-split.patch
rc=0
$ git apply --unidiff-zero --check .../ios16-spi-audit-legacy-coregraphics-symbols.patch
rc=0
$ git apply --unidiff-zero .../ios16-spi-audit-legacy-coregraphics-symbols.patch
rc=0
```

不打 imageio、只打 split 再打本补丁，同样 `rc=0`。两种状态下应用后的 WebKit 文件：打了 imageio 的 1142 行、29 个块；没打 imageio 的 1126 行、27 个块；两种状态都只有一个块带 `requires-os = ["iOS >= 17.00"]`。

反过来的顺序仍然失败，原因是 imageio 那一侧，不是本补丁：

```
$ git apply --unidiff-zero .../ios16-spi-audit-legacy-allowlist-split.patch
$ git apply --unidiff-zero .../ios16-spi-audit-legacy-coregraphics-symbols.patch
rc=0
$ git apply --unidiff-zero .../ios16-imageio-hdr-surface-gate.patch
error: patch failed: Source/WebKit/Configurations/AllowedSPI-legacy.toml:737
rc=1
```

imageio hunk `@@ -737,8 +737,6 @@` 把 `CGPDFPageLayoutGetAreaOfInterestAtPoint` 当作上下文行，本补丁删掉的就是这一行，所以 imageio 必须排在本补丁之前。工作流的 `for p in patches/*.patch` 按文件名排序，`ios16-imageio-hdr-surface-gate.patch` 排在第 18 位；split 补丁与本补丁排在它之后（当时是第 29 与第 30 位，见第 10 节），所以耦合只剩这一个方向：本补丁在 imageio 之前与之后都能落，imageio 在它之后不能落。

### `--unidiff-zero` 仍然按上下文定位

`--unidiff-zero` 关闭的是零上下文 hunk 的拒绝，不是上下文定位。实测在一个 80 行的合成文件上，真正位置是第 40 行的一个五上下文行 hunk，把头部行号整体改成 −20、−10、−5、−3、−2、−1、0、+1、+2、+3、+5、+10、+20，13 组全部 `--check rc=0`；把其中一行上下文改成文件里不存在的文本，`rc=1`；写一个零上下文 hunk，加 `--unidiff-zero` 得 `rc=0`，不加得 `rc=1`。

```
header offset -20 .. +20 (13 cases): rc=0
one context line absent:             rc=1
zero-context hunk, --unidiff-zero:   rc=0
zero-context hunk, plain:            rc=1
```

所以行号位移不需要由应用顺序消化：git apply 会用上下文把 hunk 找回来，hunk 头里的行号只在同一段上下文出现多次时才起决定作用。上面前后两个状态都 `rc=0`，一部分原因也在这里——本补丁 hunk 头写的是 626 未打补丁文件的第 742 行，imageio 落地后同一行变成第 740 行，位置仍然找得到。

锚点名称的稳定性：`patches/` 下除本补丁外没有任何补丁提到 `CGPDFDocumentIsTaggedPDF` 或 `CGSVGDocumentCreateFromData`，这两个名称不会被另一个 hunk 改动。`CGPDFPageLayoutGetAreaOfInterestAtPoint` 出现在 imageio 的上下文里，这正是本补丁必须排在它之后的原因。

`scripts/test-check-coregraphics-spi-allowlist-order.py` 固化了这一节的形状：它从两份补丁里各取出 WebKit 的 hunk，套在一个只含这些符号的合成 toml 上，要求 imageio→本补丁与只打本补丁两种顺序都成功，要求反过来时 imageio 以 rc=1 失败，要求旧上下文（两个 `CGImageSource` 名称）在 imageio 之后失败，并按 `patches/*.patch` 的排序断言 imageio 与 split 都排在本补丁之前。

## 8. 检查脚本

`scripts/check-coregraphics-deployment-gates.py` 有两个互斥的读取对象，各自带一个「应用前判定」模式。整份脚本只用标准库，不 import `webkitapipy`：18.3.1 树没有 `Tools/Scripts/libraries/webkitapipy`，脚本要在两棵树上跑。白名单那一侧也不用 `tomllib`——CI runner 的 python3 是 3.9，而 `tomllib` 从 3.11 才有。

### 8.1 宏模式

`--platform-have` 指向 `PlatformHave.h`。脚本以 `#define MACRO 1` 为锚点向上找最近的 `#if`、向下找最近的 `#endif`，取出整块，然后用 `clang -E -P` 在 12 组平台与部署目标组合下各展开一次，读出一个 `H1_VALUE` 标记行。

12 组组合是两个宏共用的同一张真值表，因为 18.3.1 的两段子句给出同一张表：macOS 从 14.0、iOS 与 macCatalyst 从 17.0、visionOS 无条件、watchOS 从 10.0、tvOS 从 17.0。每组只定义 `PlatformLegacy.h` 在该平台确实会定义的 `WTF_PLATFORM_*`，iOS 16.1、16.7 两组是本次构建的部署目标。

PDF 块额外要求保留 `!defined(HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT)` 守卫；颜色矩阵块不要求，因为 18.3.1 本来就没有那个守卫，在 626 上强求会让补丁抄来的 18.3.1 块通不过。

`--macro` 把普通模式收窄到 `MACROS` 里被点名的那一个块。工作流按补丁名分别复检就是因为这个参数：两个宏补丁在排序里位于第 9、15 位，第 9 位应用时 PDF 块还是 626 的 `PLATFORM(COCOA)`，一次评估两块会在还没写的那一块上失败。收窄之后仍然把该块的 12 组用例全部走一遍。点名一个头文件里不存在的宏是错误而不是跳过，因为这条命令只在对应补丁应用之后才跑。

### 8.2 白名单模式

`--webcore-toml` 与 `--webkit-toml` 必须同时给。脚本按 `[[legacy]]` 切块，只认「键 = 方括号列表」与 `allow-unused = true` 这两种形状，其它形状直接报错而不是跳过。对三个名称各断言四件事：

1. 恰好出现一次（`allow.py:232` 的重复检查会拒绝同一名称的第二次出现）；
2. 落在 `symbols` 列表里；
3. 所属块带 `requires-os`，值恰好是 `["iOS >= 17.00"]`；
4. 所属块不带 `requires`。

### 8.3 退出码

| 模式 | 0 | 1 | 3 |
| --- | --- | --- | --- |
| `--platform-have`（普通） | 每个存在的块在两张表上都答对；或两个宏都不存在（`SKIP`） | 某个块在某个部署目标上答错，或块读不出来 | — |
| `--platform-have --macro` | 被点名的那一个块在该表的 12 组上都答对 | 它答错、读不出来，或头文件不定义它 | — |
| `--needs-gate` | 该 ref 需要补丁 | 读不出来，无法判定 | 不需要（两个块已带版本子句，或两个宏都不存在） |
| `--webcore-toml --webkit-toml`（普通） | 三个名称各在一处、带门；或两个文件都不存在（`SKIP`） | 有要求不成立 | — |
| `--needs-allowlist` | 该 ref 需要补丁 | — | 不需要（三个名称已带门，或两个文件都不存在） |

把「不需要」与「读不出来」分成 3 和 1 是有意的：工作流的预检循环把 0 读成「需要补丁」、把 3 读成「可以跳过」，1 必须中断运行。两者合并会让一次解析失败变成一次合法的跳过，然后在几小时后以设备上的崩溃收场。

18.3.1 树在两个宏上都带版本子句，所以普通模式在那里逐组评估并全部通过，不打印 `SKIP`——它不属于「两个宏都不存在」那种情况。

## 9. 两种模式在两棵树上的读数

宏模式，未打补丁的 626 树：

```
$ python3 scripts/check-coregraphics-deployment-gates.py \
    --platform-have /home/real186/project/ipad-pro-m2/.tmp626/Source/WTF/wtf/PlatformHave.h
FAIL HAVE_CGSTYLE_COLORMATRIX_BLUR iOS 16.1: HAVE_CGSTYLE_COLORMATRIX_BLUR is 1, expected 0
...（两组宏各 6 条，共 12 条）
Result: FAIL (12 finding(s))
rc=1
$ python3 scripts/check-coregraphics-deployment-gates.py --needs-gate \
    --platform-have /home/real186/project/ipad-pro-m2/.tmp626/Source/WTF/wtf/PlatformHave.h
needed: iOS 16.1 evaluates HAVE_CGSTYLE_COLORMATRIX_BLUR to 1, expected 0
rc=0
```

打上两个宏补丁之后：

```
$ python3 scripts/check-coregraphics-deployment-gates.py --platform-have .../patched626/Source/WTF/wtf/PlatformHave.h
...（24 条 ok）
Result: PASS
rc=0
$ python3 scripts/check-coregraphics-deployment-gates.py --needs-gate --platform-have .../patched626/Source/WTF/wtf/PlatformHave.h
not needed: both blocks already answer the way the 17.0 clauses ask
rc=3
```

18.3.1 树：

```
$ python3 scripts/check-coregraphics-deployment-gates.py --platform-have .../.tmp183/wk183/Source/WTF/wtf/PlatformHave.h
== HAVE_CGSTYLE_COLORMATRIX_BLUR block from .../PlatformHave.h
== HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT block from .../PlatformHave.h
...（24 条 ok）
Result: PASS
rc=0
$ python3 scripts/check-coregraphics-deployment-gates.py --needs-gate --platform-have .../PlatformHave.h
not needed: both blocks already answer the way the 17.0 clauses ask
rc=3
```

一段两个宏都不定义、只有 `#define HAVE_SOMETHING_ELSE 1` 的合成头：

```
$ python3 scripts/check-coregraphics-deployment-gates.py --platform-have .../none/PlatformHave.h
SKIP: .../none/PlatformHave.h defines neither macro, so there is no arm to select

Result: PASS (skipped)
rc=0
$ python3 scripts/check-coregraphics-deployment-gates.py --needs-gate --platform-have .../none/PlatformHave.h
not needed: the header defines neither macro
rc=3
```

头文件路径不存在时两种模式都 `rc=1`，打印 `Error: ... not found`。

守卫负测：把 PDF 块的 `!defined(...)` 删掉、子句不变，普通模式 `rc=1` 并报 `no longer carries the !defined(...) guard`；给颜色矩阵块加上 `!defined`、子句不变，普通模式仍 `rc=0`，确认那一处不要求守卫。

只打 `patches/ios16-cgstyle-colormatrix-blur-gate.patch`、没打 PDF 补丁的 626 头文件，正是应用循环处理第 7 位补丁时的状态：

```
$ python3 scripts/check-coregraphics-deployment-gates.py --platform-have .../PlatformHave.h
...（颜色矩阵块 12 条 ok）
FAIL HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT iOS 16.1: HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT is 1, expected 0
...（PDF 块 6 条 FAIL）
Result: FAIL (6 finding(s))
rc=1
$ python3 scripts/check-coregraphics-deployment-gates.py --platform-have .../PlatformHave.h \
    --macro HAVE_CGSTYLE_COLORMATRIX_BLUR
...（颜色矩阵块 12 条 ok）
Result: PASS
rc=0
```

不带 `--macro` 的那次就是改动前的复检形态：它在第 7 位补丁之后报 6 条 FAIL，工作流打印 `PATCH APPLIED BUT HAS NO EFFECT` 并停下，构建不会开始。收窄之后该臂只评估补丁刚写好的那一块。PDF 补丁应用之后再跑 `--macro HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT`，同样 12 条 ok、`rc=0`。

白名单模式，未打补丁的 626 树：

```
$ python3 scripts/check-coregraphics-deployment-gates.py \
    --webcore-toml .../.tmp626/Source/WebCore/Configurations/AllowedSPI-legacy.toml \
    --webkit-toml .../.tmp626/Source/WebKit/Configurations/AllowedSPI-legacy.toml
FAIL: .../WebCore/.../AllowedSPI-legacy.toml: CGStyleCreateColorMatrix sits in block 15 with requires-os = None, not ['iOS >= 17.00']; an ungated entry is compiled in at 16.1 and reported as not used
FAIL: ...: CGStyleCreateGaussianBlur sits in block 15 with requires-os = None, ...
FAIL: .../WebKit/.../AllowedSPI-legacy.toml: CGPDFPageLayoutGetAreaOfInterestAtPoint sits in block 8 with requires-os = None, ...

Result: FAIL (3 finding(s))
rc=1
$ python3 scripts/check-coregraphics-deployment-gates.py --needs-allowlist \
    --webcore-toml ... --webkit-toml ...
needed: the three CoreGraphics names are not all gated (3 finding(s))
rc=0
```

只打 split 补丁、没打本补丁时，三个名称仍报同样的三条失败，`rc=1`。

打上全部三个补丁之后（下面这组读数取自 `.tmp626` 检出上一次实际应用补丁的运行，随后已 `git checkout` 恢复）：

```
$ python3 scripts/check-coregraphics-deployment-gates.py --webcore-toml ... --webkit-toml ...
OK: the three CoreGraphics names sit once each in symbols blocks gated at iOS >= 17.00

Result: PASS
rc=0
$ python3 scripts/check-coregraphics-deployment-gates.py --needs-allowlist --webcore-toml ... --webkit-toml ...
not needed: all three CoreGraphics names already sit in blocks gated at iOS >= 17.00
rc=3
```

18.3.1 树（两份文件都不存在）：

```
$ python3 scripts/check-coregraphics-deployment-gates.py --webcore-toml ... --webkit-toml ...
SKIP: neither ... nor ... exists at this ref, so this tag runs no CoreGraphics SPI audit
rc=0
$ python3 scripts/check-coregraphics-deployment-gates.py --needs-allowlist --webcore-toml ... --webkit-toml ...
rc=3
```

两条负测：向已打补丁的 WebCore 文件追加第二个带门的同名块，脚本报 `appears 2 times`；在保留 `requires-os` 的新块里再加一行 `requires = ["ENABLE_FOO"]`，脚本报 `the audit reads ENABLE_* from GCC_PREPROCESSOR_DEFINITIONS only`。

## 10. 应用顺序与三个补丁在补丁目录里的位置

`ls patches/*.patch` 排序后，两个宏补丁在第 9、15 位，imageio 补丁在第 18 位，split 补丁与白名单补丁在它们之后（当时是第 29 与第 30 位）。

当时的 `patches/` 里共 62 个补丁（commit `4774fff`），按排序全部套在一棵 626 导出树上（HEAD `2c78fb2b07` 的 `Source/`，只取这些补丁触及的 99 个文件，`git apply --unidiff-zero`），57 个应用成功，5 个失败。其中两个是 worktree dump：`webkit_iOS_16.3.1-worktree-20260412-004539.patch` 停在 `Source/JavaScriptCore/Sources.txt:63`，`webkit_iOS_16.4.1-worktree-20260411-143740.patch` 停在 `:64`；这两个按设计就该跳过，工作流的 `webkit_iOS_16.*)` 臂不把它们视为失败。剩下三个里，`ios16-ipc-message-number-translation.patch` 是 18.3.1 树的版本，在 626 树上单独应用就停在 `Source/WebKit/Platform/IPC/Connection.cpp:30`，`ios16-xpc-bootstrap-compat.patch` 停在 `Source/WebKit/Shared/AuxiliaryProcess.h:213`；这两个补丁要改的既有文件在 626 里全都在（translation 的头文件由补丁自己新建），失败来自上下文不匹配。`ios18-public-sdk-text-extraction-availability.patch` 是唯一缺文件的，`Source/WebKit/WebKitSwift/TextExtraction/WKTextExtractionItem.swift` 在 626 里不存在。这三个也都由工作流按各自的前置条件跳过，它们的前置条件在 626 上不成立。

去掉本轮三个补丁重跑同一棵合成树，应用成功 54 个，失败的仍是同样五个，所以这五个与本轮改动无关。本轮改动直接改变的是那批补丁里的白名单补丁：改写前它在 imageio 落地之后停在 `Source/WebKit/Configurations/AllowedSPI-legacy.toml:740`，改写后 `rc=0`。

## 11. 工作流里的注册

`.github/workflows/build-webkit.yml` 里五处：

| 注册点 | 内容 |
| --- | --- |
| 标志初始化 | 两个标志 `ref_needs_coregraphics_gate=0`、`ref_needs_coregraphics_spi_allowlist=0` |
| 预检 | 两段。宏那一段先判 `[ -f WebKit/Source/WTF/wtf/PlatformHave.h ]`，再跑 `check-coregraphics-deployment-gates.py --needs-gate`，0 置标志、1 打印 `::error::` 并 `exit 1`；白名单那一段先判 `[ -f WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml ]`，再跑 `check-coregraphics-deployment-gates.py --needs-allowlist`，判定同上 |
| 回显 | 两行，`the CoreGraphics colour-matrix and PDF area-of-interest gate patches are required` 与 `the CoreGraphics SPI allowlist patch is required`，与其余 `ref_*` 标志放在一起 |
| `case` 臂 | `ios16-cgstyle-colormatrix-blur-gate.patch|ios16-coregraphics-pdf-area-of-interest-gate.patch)` 是一个臂，`ref_needs_coregraphics_gate=1` 时打印 `REQUIRED PATCH DOES NOT APPLY: $p` 并 `exit 1`；`ios16-spi-audit-legacy-coregraphics-symbols.patch)` 是单独的臂，读 `ref_needs_coregraphics_spi_allowlist` |
| 应用后复检 | 两个宏补丁各占一个 `if`，`basename "$p")" = ios16-cgstyle-colormatrix-blur-gate.patch` 与 `basename "$p")" = ios16-coregraphics-pdf-area-of-interest-gate.patch` 分别跑普通模式的 `--platform-have` 并用 `--macro HAVE_CGSTYLE_COLORMATRIX_BLUR` 与 `--macro HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT` 只评估自己那一块；`basename "$p")" = ios16-spi-audit-legacy-coregraphics-symbols.patch` 命中时跑普通模式的两个 `--*-toml`（`--webcore-toml` 与 `--webkit-toml`）。失败打印 `PATCH APPLIED BUT HAS NO EFFECT: $p` 并 `exit 1` |

两个独立步骤：

| 标题 | 条件 |
| --- | --- |
| `Check the CoreGraphics macros are off at an iOS 16 deployment target` | `if: inputs.apply_patch == 'true'` |
| `Check the CoreGraphics SPI names are gated in the legacy allowlists` | `if: inputs.apply_patch == 'true'` |

两个步骤的条件都是 `if: inputs.apply_patch == 'true'`，因为对应补丁只在应用补丁的运行里生效；两个都不带解释「这一步按 apply_patch 说的做」的注释；本文档的两个步骤各带一个 `run:` 块。

## 12. 没有执行的部分

没有任何真机构建跑过这三份补丁。设备读数证明三个函数在 16.1 上缺失，检查脚本证明补丁后的块在 12 组组合上都答对、三个名称各在一处并带门，但「打上补丁后 16.1 构建能跑起来、`Audit SPI use` 通过、页面里 `filter: saturate()` 与带标签 PDF 不再触发缺失符号」要等一条真正跑完的构建才能回答。

工作流本身也没有在真实 Actions 上跑过。已经做的是 YAML 解析与每个 `run:` 块的 `bash -n` 语法检查，不是执行。`--needs-gate` 与 `--needs-allowlist` 在 18.3.1 与 626 两棵树上的退出码由上表给出，但工作流里那几段 `if`/`case` 的组合没有在 CI 里观察过。

检查脚本的白名单读取器只认两份文件现有的形状。若上游改写 `AllowedSPI-legacy.toml` 的结构（例如给列表加内联表之外的形状），脚本会返回 1 而不是猜着读，届时需要扩展读取器。
