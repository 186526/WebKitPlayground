# 626 树把 iOS 26 才有的动画选项编进 16.1 构建，以及只给它加 26.0 版本门的补丁

`patches/ios16-pdf-page-number-indicator-flush-updates-gate.patch` 给 `Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm` 的淡出调用加一层预处理判定：iOS 与 macCatalyst 在 26.0 以下的部署目标走同一个五参数调用，`options:` 传 `0`；26.0 及以上以及其余平台走 626 原句。本文记录这一行在哪个方法里、为什么 16.1 构建必然编译它、常量在 SDK 里记在哪个版本、为什么用就地守卫而不新增 `HAVE_` 宏，以及 16.1 设备上实际行为有什么差别。

行号取自未打补丁的 626 树 `/home/real186/project/ipad-pro-m2/.tmp626`（HEAD `2c78fb2b07`）与 18.3.1 树 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`。

## 1. 出错的是枚举值，不是消息发送

clang 在 run 50484199137 的 `Build` 步骤上停在这一行：

```
WKPDFPageNumberIndicator.mm:167:84: error: 'UIViewAnimationOptionFlushUpdates' is only available
on iOS 26.0 or newer [-Werror,-Wunguarded-availability-new]
```

`UIViewAnimationOptionFlushUpdates` 是 `UIViewAnimationOptions` 的枚举成员，不是方法。运行时的能力探测（`respondsToSelector:`、`class_getClassMethod`、`dlsym`）读不到它，因为编译期报错来自 SDK 头文件上的 `API_AVAILABLE` 标注，只有预处理能把这条语句排除在外。同一个常量在 626 全树只有一处引用：

```bash
grep -rn 'UIViewAnimationOptionFlushUpdates' Source/
# Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm:167
```

## 2. 这一行在 `-hide:` 里，整个文件体在 `ENABLE` 开关内

`Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm:157-171`：

```c
- (void)hide:(NSTimer *)timer
{
    // FIXME: <rdar://162795344> Remove this workaround and directly setAlpha:0 after rdar://154649008.
    static constexpr auto effectivelyTransparentAlpha = 0.0101;
    auto animations = [view = retainPtr(self)] {
        [view setAlpha:effectivelyTransparentAlpha];
    };
    auto completion = [view = retainPtr(self)](BOOL) {
        [view setAlpha:0];
    };
    [UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 options:UIViewAnimationOptionFlushUpdates animations:animations completion:completion];

    [std::exchange(_timer, nil) invalidate];
}
```

`:26` 的 `#import "config.h"` 之后紧跟 `:29` 的 `#if ENABLE(PDF_PAGE_NUMBER_INDICATOR)`，文件最后一行 `:218` 是它的 `#endif`，所以整个方法体只在宏为真时参与编译。

`ENABLE(PDF_PAGE_NUMBER_INDICATOR)` 在 16.1 的 iOS 构建上为真。`Source/WTF/wtf/PlatformEnableCocoa.h:740-742` 给除 tvOS、watchOS 外的 COCOA 平台打开 `ENABLE_UNIFIED_PDF`，`:744-746` 再在 `ENABLE(UNIFIED_PDF)` 与 `PLATFORM(IOS_FAMILY)` 同时成立时打开 `ENABLE_PDF_PAGE_NUMBER_INDICATOR`，两个 `#define` 都没有版本项。所以 `IPHONEOS_DEPLOYMENT_TARGET=16.1` 时这个翻译单元照样编译，`:167` 照样到达编译器。

## 3. 常量是 iOS 26

626 树自带的 `WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb` 在 `:5715` 与 `:26339` 两处记录同一个名字，两条都是：

```
{"access": "public", "introduced": "26", "name": "UIViewAnimationOptionFlushUpdates"}
```

同一份记录在 `:16664` 把 `setFlushUpdates:` 也记成 `26`，所以这个选项在 26.0 之前整体不存在。26.0 这个门槛因此不是估计值。

## 4. 补丁的形状：就地守卫，不新增 `HAVE_` 宏

同一批的八个 iOS 26 门都写在 `Source/WTF/wtf/PlatformHave.h` 里，那是因为它们各自要让一个声明或整个 SPI 头随宏一起消失。这一处不满足那个前提：全树只有 `:167` 一个读者，新宏会有一个唯一使用者，并给一个每个门都要编辑的表头再加一块。文件本身已经带就地版本判定的先例，`:68` 与 `:79` 的两处 `#if HAVE(UI_GLASS_EFFECT)` 就在这个文件里。另外守卫若写成 `PLATFORM(IOS_FAMILY)`，visionOS 会被一起卷进来，还要额外补一个平台分支。

补丁改后的块：

```c
#if (PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED < 260000
    [UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 options:0 animations:animations completion:completion];
#else
    [UIView animateWithDuration:indicatorFadeOutDuration.seconds() delay:0 options:UIViewAnimationOptionFlushUpdates animations:animations completion:completion];
#endif
```

626 原行逐字节保留在 `#else` 臂里。门禁脚本按整行字符串比较这一句，所以「26.0 及以上与 626 完全一致」是一条被断言的属性，而不是靠阅读确认。

## 5. 16.1 上实际差别：只有交给 CoreAnimation 的时机

`options:0` 是同一个选择子的同一个参数位，取空选项集。它不改变时长（`indicatorFadeOutDuration` 是 `:48` 的 `0.75_s`）、不改变 `delay:0`、不改变 `animations` 块，也不改变 `completion` 块；两个块都写在门的**两侧之外**，`animations` 块仍然把 `effectivelyTransparentAlpha` 设成 `0.0101`，`completion` 块仍然把 alpha 落到 `0`，也就是上面那条 FIXME 要的收尾。

这个差别没有被真机测量过：`options:0` 的行为来自 `+[UIView animateWithDuration:delay:options:animations:completion:]` 的公开语义，不是设备读数。26.0 以下的 iOS 不支持这个选项，因此 16.1 上不可能观察到它的效果。

## 6. 18.3.1 树没有可抄的上游写法

18.3.1 树的 `Source/WebKit/UIProcess/PDF/` 只有 `WKPDFHUDView.h` 与 `WKPDFHUDView.mm`，没有 `WKPDFPageNumberIndicator.mm`：PDF 页码指示器是 626 才有的。它的 `Source/WTF/wtf/PlatformEnableCocoa.h:705-707` 里也没有 `ENABLE_PDF_PAGE_NUMBER_INDICATOR`，所以那份树连这个文件都不编译。版本门是这里唯一的做法，而 26.0 这个数值只能来自第 3 节的 SDK 数据库记录。

## 7. 门禁脚本判定哪些情况

`scripts/check-pdf-page-number-indicator-gate.py` 用真实 clang 对这个文件做一次预处理，每次换一组平台宏与部署目标宏。十组配置：

| 平台与部署目标 | 期望 |
| --- | --- |
| iOS 16.1、18.0、25.0 | 恰好一行淡出调用存活，且是 `options:0` 那行 |
| iOS 26.0 | 恰好一行存活，且整行等于 626 原句 |
| macCatalyst 16.1、25.0 | `options:0` |
| macCatalyst 26.0 | 626 原句 |
| tvOS 16.1、watchOS 9.0、visionOS 2.4 | 626 原句 |

每组还要求 `animations` 与 `completion` 两个块存活：门把其中任何一个改掉都能编译通过，然后让指示器一直停在 alpha `0.0101` 上。

```bash
scripts/check-pdf-page-number-indicator-gate.py \
  --source WebKit/Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm \
  --enable WebKit/Source/WTF/wtf/PlatformEnableCocoa.h
```

| 退出码 | 含义 |
| --- | --- |
| 0 | 十组全部与表中期望一致；或该树根本不定义 `ENABLE_PDF_PAGE_NUMBER_INDICATOR`，文件不参与编译，打印 `SKIP` |
| 1 | 有配置不符、有块缺失、文件读不出来或预处理失败，或必需输入不存在 |

```bash
scripts/check-pdf-page-number-indicator-gate.py --needs-gate \
  --source WebKit/Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm \
  --enable WebKit/Source/WTF/wtf/PlatformEnableCocoa.h
```

`--needs-gate` 是给工作流在打补丁之前用的。它先读 `--enable` 指向的表头是否定义 `ENABLE_PDF_PAGE_NUMBER_INDICATOR`，再看 26.0 以下那五组。三种答案分开，是因为「不需要补丁」与「判断不了」共用一个退出码会让预检把读取失败读成合法跳过：

| 退出码 | 含义 |
| --- | --- |
| 0 | 该树需要这条补丁 |
| 1 | 判断不了，包括表头定义了这个宏而源文件不存在 |
| 3 | 不需要补丁，可以跳过 |

三棵树的实际读数：`.tmp626` 的原始文件在普通模式下退出 1，26.0 以下的五组各报一条「存活调用仍引用该常量」；打好补丁的副本退出 0，十组全对；`.tmp183/wk183` 的普通模式打印 `SKIP` 并以 `Result: PASS (skipped)` 收尾、退出 0，`--needs-gate` 退出 3。

`scripts/test-check-pdf-page-number-indicator-gate.py` 为每种形态各建一棵临时树：守卫整段删除、26.0 臂丢掉选项、16.1 臂删除、两条调用同时存活、两个 fenced 块各删一次、宏已定义而源文件缺失、表头缺失、18.3.1 形态。运行时不读取 WebKit 检出。

## 8. 工作流的注册位置

`.github/workflows/build-webkit.yml` 按已合并的 `ios16-ui-glass-effect-deployment-gate.patch` 的同一形状登记：

1. `ref_needs_pdf_page_number_indicator_gate=0` 初始化，随后在预检步骤里跑 `scripts/check-pdf-page-number-indicator-gate.py --needs-gate`。退出码 0 置位，1 直接 `::error::` 退出，3 静默跳过。
2. `echo "the PDF page number indicator flush-updates gate patch is required in ${WEBKIT_REF}: ${ref_needs_pdf_page_number_indicator_gate}"` 把判定结果打进日志。
3. 跳过分支 `ios16-pdf-page-number-indicator-flush-updates-gate.patch)`：标志为 1 时 `REQUIRED PATCH DOES NOT APPLY` 退出，否则说明该 ref 已经把这一行键在部署目标上。
4. 打完补丁后按文件名再跑一次普通模式，判据是 `basename "$p")" = ios16-pdf-page-number-indicator-flush-updates-gate.patch`，不过就 `PATCH APPLIED BUT HAS NO EFFECT` 退出。
5. 独立的 `Check the PDF page number indicator flush option is behind an iOS 26 deployment target` 步骤，条件是 `if: success()`，`apply_patch` 为 false 时也跑，因为那次运行同时跳过了补丁应用和第 4 步的复查。

`scripts/check-workflow-anchors.py` 把这五处按文本登记，所以任何一处被删、被改名或被复制成两处都会在那里失败，而不是等一次 90 分钟的构建。
