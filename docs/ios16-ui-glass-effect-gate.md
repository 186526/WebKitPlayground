# 626 树把 iOS 26 才有的按钮玻璃配置编进 16.1 构建，以及只给它加 26.0 版本门的补丁

`patches/ios16-ui-glass-effect-deployment-gate.patch` 给 `Source/WTF/wtf/PlatformHave.h` 的 `HAVE_UI_GLASS_EFFECT` 加上 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 260000` 条件，其余部分保持 626 树原样：`!defined` 守卫和三个平台分支都不动，tvOS 仍然无条件成立。本文记录这个宏在 16.1 部署目标下让哪一行编译进来、那一行为什么必然执行、SDK 数据库把该选择子记在哪个版本、设备读数是什么、以及为什么不存在需要同步处理的 AllowedSPI 条目。

行号取自未打补丁的 626 树 `/home/real186/project/ipad-pro-m2/.tmp626`（HEAD `2c78fb2b07`）与 18.3.1 树 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`。

## 1. 宏只测平台，不测部署目标

`Source/WTF/wtf/PlatformHave.h:1740-1744`：

```c
#if !defined(HAVE_UI_GLASS_EFFECT) \
    && (PLATFORM(IOS) || PLATFORM(MACCATALYST) \
    || PLATFORM(APPLETV))
#define HAVE_UI_GLASS_EFFECT 1
#endif
```

条件是 `PLATFORM(IOS)`、`PLATFORM(MACCATALYST)`、`PLATFORM(APPLETV)` 三选一，没有任何版本项。所以 `IPHONEOS_DEPLOYMENT_TARGET=16.1` 时宏照样是 1，宏体内的代码照样参与编译。

## 2. 全树只有两个使用点，都在同一个文件里

`grep -rn 'UI_GLASS_EFFECT' Source/` 只返回四行，全部是预处理行：`Source/WTF/wtf/PlatformHave.h` 的 `:1740` 与 `:1743`（块的 `#if` 与 `#define`），加 `Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm` 的 `:68` 与 `:79`（两处 `#if`）。注意路径是 `UIProcess/PDF/`，不是 `UIProcess/API/Cocoa/`。两处都在 `-[WKPDFPageNumberIndicator initWithFrame:view:pageCount:]` 里：

```c
68: #if HAVE(UI_GLASS_EFFECT)
69:     bool shouldUseBlurEffectForBackdrop = PAL::currentUserInterfaceIdiomIsVision();
70: #else
71:     bool shouldUseBlurEffectForBackdrop = true;
72: #endif
73:
74:     RetainPtr<UIButtonConfiguration> buttonConfiguration;
75:     if (shouldUseBlurEffectForBackdrop) {
76:         buttonConfiguration = [UIButtonConfiguration plainButtonConfiguration];
77:         [[buttonConfiguration background] setVisualEffect:[UIBlurEffect effectWithStyle:UIBlurEffectStyleLight]];
78:     } else {
79: #if HAVE(UI_GLASS_EFFECT)
80:         buttonConfiguration = [UIButtonConfiguration glassButtonConfiguration];
81: #endif
82:     }
```

两处都已经自带宏关闭时的退路，所以补丁只需要改宏，不需要碰这两个使用点：

- `:68` 的 `#else` 把 `shouldUseBlurEffectForBackdrop` 设成 `true`，于是 `:75` 的 `if` 走 `:76` 的 `plainButtonConfiguration` 分支。
- `:79` 的 `#endif` 让 `buttonConfiguration` 停在 `:76` 已经赋过的值上。`:75` 的 `if` 两个分支都写了 `buttonConfiguration`，宏关闭时没有任何一条路径留下空指针。

`:80` 在 16.1 上必然执行，这是这个崩溃与别的「可达但少见」路径的区别。`PAL::currentUserInterfaceIdiomIsVision()` 在 `Source/WebCore/PAL/pal/system/ios/UserInterfaceIdiom.mm:69-75` 里比较 `UserInterfaceIdiom::Vision`，而这个值只会在 `:102-103` 的 `deviceClassIsVision()` 或 `:111-112` 的 `UIUserInterfaceIdiomVision` 上取到。iOS 设备两者都不成立，所以 `:69` 返回 `false`，`:75` 的 `if` 走 `else`，`:80` 是按钮配置唯一会被赋值的语句。

## 3. 调用链与 `ENABLE` 开关

`ENABLE(PDF_PAGE_NUMBER_INDICATOR)` 在 iOS 上是开的。`Source/WTF/wtf/PlatformEnableCocoa.h:740-742` 给除 tvOS、watchOS 外的 COCOA 平台打开 `ENABLE_UNIFIED_PDF`，`:744-746` 再在 `ENABLE(UNIFIED_PDF)` 与 `PLATFORM(IOS_FAMILY)` 同时成立时打开 `ENABLE_PDF_PAGE_NUMBER_INDICATOR`。

调用链如下，每一跳都已核对：

| 位置 | 作用 |
| --- | --- |
| `Source/WebKit/WebProcess/Plugins/PDF/UnifiedPDF/UnifiedPDFPlugin.mm:4125` | `updatePageNumberIndicatorVisibility()` 在 `shouldShowPageNumberIndicator()` 为真时调用 `createPDFPageNumberIndicator` |
| `Source/WebKit/UIProcess/ios/PageClientImplIOS.mm:1440` | `PageClientImpl::createPDFPageNumberIndicator` 转发到 `-[WKWebView _createPDFPageNumberIndicator:withFrame:pageCount:]` |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebView.mm:3424` | 该私有方法 `alloc` 并初始化 `WKPDFPageNumberIndicator`（`:3425` 是紧随其后的 `addSubview:`） |

这条路径上没有任何 `BEGIN_BLOCK_OBJC_EXCEPTIONS`，所以抛出的异常不会被吞掉，直接终止进程。

## 4. 该选择子是 iOS 26：SDK 数据库记录与设备读数

626 树自带的 `WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb` 在 `:8054` 与 `:28678` 两处记录同一个选择子，两条都是：

```
{"access": "public", "introduced": "26", "name": "glassButtonConfiguration"}
```

`introduced` 是 26，所以门槛取 26.0，不取 17.0。同一棵树的 `HAVE_LIQUID_GLASS` 块在 `PlatformHave.h:1769-1775` 已经把 macOS 分支写成 `__MAC_OS_X_VERSION_MIN_REQUIRED >= 260000`，两者是同一个 UIKit 版本。补丁里 iOS 家族那一支的写法直接照抄同文件 `:1992-1996` 的 `HAVE_WEBTRANSPORT`：

```c
&& ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000)
```

设备读数在 2026-12-13 于 iPad14,4（`mobile@<device-ip>`，Darwin 22.1.0 即 iOS 16.1）上取得，用 `/var/jb/usr/bin/python3` 经 ctypes 调用 `/usr/lib/libobjc.A.dylib`：

| 查询 | 结果 |
| --- | --- |
| `class_getClassMethod(UIButtonConfiguration, glassButtonConfiguration)` | `null` |
| `class_getClassMethod(UIButtonConfiguration, plainButtonConfiguration)` | 非空（阳性对照） |

阳性对照与测试项走的是同一个类、同一个查询方式，所以空结果不是探针失效，而是该类确实没有这个类方法。16.1 设备上执行 `:80` 即抛出 `+[UIButtonConfiguration glassButtonConfiguration]: unrecognized selector sent to class`。

## 5. 不需要动 AllowedSPI

`glassButtonConfiguration` 在 626 树的任何 `Configurations/` 目录里都没有登记：`grep -rn glassButtonConfiguration Source/` 除了 `WKPDFPageNumberIndicator.mm:80` 本身不再返回任何结果，`Source/*/Configurations/` 与顶层 `Configurations/` 下的 AllowedSPI 文件都不含这个名字。所以把宏关掉不会留下一条审计会报成未使用的 allowlist 条目。

这一点与同批的 `HAVE_UIKIT_SCROLLBAR_COLOR_SPI` 不同：那个宏在 `Source/WebKit/Configurations/AllowedSPI.toml:252-259` 有 `requires = ["HAVE_UIKIT_SCROLLBAR_COLOR_SPI"]` 的登记，关宏就整块失效。

## 6. 18.3.1 树没有可抄的上游写法

18.3.1 树的 `Source/WTF/wtf/PlatformHave.h` 里没有 `HAVE_UI_GLASS_EFFECT`，也没有 `Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm` 这个文件：PDF 页码指示器是 626 才有的。所以这里不存在一个 18.3.1 已经写好的版本条件可以照搬，版本门是唯一正确的做法，而 26.0 这个数值只能从第 4 节的 SDK 数据库记录来。

## 7. 补丁改后的块

```c
/* +[UIButtonConfiguration glassButtonConfiguration] is iOS 26. The 626 tree keys
   HAVE_UI_GLASS_EFFECT on the platform alone, so a 16.1 build compiles
   WKPDFPageNumberIndicator.mm:80 and sends it to a UIKit whose UIButtonConfiguration implements
   plainButtonConfiguration but not glassButtonConfiguration; the throw is
   +[UIButtonConfiguration glassButtonConfiguration]: unrecognized selector. The 18.3.1 tree has
   neither the macro nor the file. The version test is the iOS 26 clause this tree already uses at
   HAVE_WEBTRANSPORT below. */
#if !defined(HAVE_UI_GLASS_EFFECT) \
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \
    || PLATFORM(APPLETV))
#define HAVE_UI_GLASS_EFFECT 1
#endif
```

tvOS 保持无条件成立，因为补丁的任务只是把 iOS 家族挡在 26.0 以下；`PLATFORM(APPLETV)` 的取值在这个仓库里没有设备读数支撑，不改。

## 8. 门禁脚本判定哪些情况

`scripts/check-ui-glass-effect-gate.py` 用真实 clang 预处理这个 `#if` 块，每次换一组平台宏与部署目标宏，逐条比对宏的值。判定表里的关键三档是 iOS 16.1、25.0、26.0，另有 macCatalyst 16.1、25.0、26.0 与 tvOS 25、26，以及 macOS、watchOS、visionOS 三个不该受影响的平台。

```bash
scripts/check-ui-glass-effect-gate.py \
  --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
  --source-root WebKit/Source
```

`--source-root` 扫描 `WKPDFPageNumberIndicator.mm`，要求每一行含 `glassButtonConfiguration` 的语句都落在宏为真的分支里。它按分支而非按外层 `#if` 判断：写在 `#elif HAVE(UI_GLASS_EFFECT)` 里算已被宏保护，写在 `#else` 里不算。宏关闭的写法不止 `!HAVE(UI_GLASS_EFFECT)` 一种：裸宏名 `!HAVE_UI_GLASS_EFFECT`、在否定外面多套一层括号的 `(!HAVE(UI_GLASS_EFFECT))` 与 `!(HAVE(UI_GLASS_EFFECT))`、`!defined(HAVE_UI_GLASS_EFFECT)` 与 `!defined HAVE_UI_GLASS_EFFECT`，以及把比较写在两边的 `HAVE(UI_GLASS_EFFECT) == 0` 与 `0 == HAVE(UI_GLASS_EFFECT)`，都打开宏为 0 的臂，同样不算保护，`#ifndef HAVE_UI_GLASS_EFFECT` 也不例外；`#if` 与 `#elif` 两个位置都按这套写法识别。补丁不动这个文件，两处使用点本来就带好宏关闭时的退路，这项扫描防的是将来有人把其中一处挪出宏门的那次编辑。

扫描按路径读取 `WKPDFPageNumberIndicator.mm`，读不到文件时它的使用点就会悄悄离开覆盖范围。表头定义 `HAVE_UI_GLASS_EFFECT` 而文件缺失时，脚本打印 `FAIL WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm: not found under <root>, so its consumer lines are not checked` 并退出 1；`--needs-gate` 回答 `cannot tell` 并退出 1。表头不定义这个宏时（18.3.1 形态），文件缺失只是打印一条点名 note，退出码保持 `SKIP` 与 `Result: PASS (skipped)`。一个消费文件都没读到时，脚本不打印 `ok   every consumer sits behind HAVE_UI_GLASS_EFFECT`，改说 `FAIL no listed consumer file exists under <root>`。`--needs-gate` 在部分文件缺失时打印 `not needed: only N of the M listed consumer files were read under <root>`，说明这次判定读过哪些文件。`.tmp626` 带这个文件，普通模式照旧报 5 条 FAIL 并退出 1；`.tmp183/wk183` 既没有这个宏也没有这个文件，普通模式打印一条点名 note 后以 `SKIP` 与 `Result: PASS (skipped)` 收尾、退出 0，`--needs-gate` 打印同一条 note 与 `not needed: no listed consumer file exists under ...`、退出 3。

`scripts/test-check-ui-glass-effect-gate.py` 为上面每种写法各建一棵临时树，断言宏关闭的臂被判为未保护、宏为真的臂被判为已保护，运行时不读取 WebKit 检出；缺文件的四条答案也各有一棵临时树。

| 退出码 | 含义 |
| --- | --- |
| 0 | 每个用例都与表中期望一致，且每个使用点都在宏门内；或该树根本没有这个宏，打印 `SKIP` |
| 1 | 有用例不符、有使用点不在宏门内、块读不出来、`PlatformHave.h` 不存在，或表头定义了这个宏而列出的消费文件不存在 |

```bash
scripts/check-ui-glass-effect-gate.py --needs-gate \
  --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
  --source-root WebKit/Source
```

`--needs-gate` 是给工作流在打补丁之前用的，三种答案分开是因为「不需要补丁」和「判断不了」共用一个退出码会让预检把解析失败读成合法跳过：

| 退出码 | 含义 |
| --- | --- |
| 0 | 该树需要这条补丁 |
| 1 | 判断不了，包括表头定义了这个宏而列出的消费文件不存在 |
| 3 | 不需要补丁，可以跳过 |

判定只看三个被版本化的平台中 26.0 以下的用例。tvOS 每个版本都期望 1，不参与「是否需要补丁」的判断，因为它本来就是无条件成立的。带 `--source-root` 时，宏为真的分支外出现使用点同样判为需要补丁，两组结论都先打印再返回退出码，因为同时命中两组的 ref 正是会走进构建的那种。

## 9. 工作流中的四个注册点

`.github/workflows/build-webkit.yml` 按已合并的 `ios16-spi-audit-legacy-allowlist-split.patch` 的同一形状登记：

1. `ref_needs_ui_glass_effect_gate=0` 初始化，随后在预检步骤里跑 `--needs-gate`。退出码 0 置位，1 直接 `::error::` 退出，3 静默跳过。
2. `echo "the UI glass effect gate patch is required in ${WEBKIT_REF}: ..."` 把判定结果打进日志。
3. 跳过分支 `ios16-ui-glass-effect-deployment-gate.patch)`：标志为 1 时 `REQUIRED PATCH DOES NOT APPLY` 退出，否则说明该 ref 已经把宏键在部署目标上。
4. 打完补丁后按文件名再跑一次普通模式，不过就 `PATCH APPLIED BUT HAS NO EFFECT` 退出。
5. 独立的 `Check the UI glass effect macro is off below an iOS 26 deployment target` 步骤，条件是 `if: success()`，前序步骤没失败就跑，`apply_patch` 为 false 时也跑，因为那次运行同时跳过了第 3 步的补丁应用和第 4 步的复查。
