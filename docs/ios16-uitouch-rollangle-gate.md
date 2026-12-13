# 626 树的 `HAVE_UITOUCH_ROLLANGLE` 要按 iOS 17.5 设部署目标条件

本文说明 `patches/ios16-uitouch-rollangle-deployment-gate.patch` 修的问题、`-[UITouch rollAngle]` 的引入版本是怎么定下来的，以及 `scripts/check-uitouch-rollangle-gate.py` 如何证明补丁生效。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出。

## 1. 626 树的宏对所有 iOS 家族平台恒为 1

626 树的定义在 `Source/WTF/wtf/PlatformHave.h:1836-1838`，只有一条平台条件，没有任何部署目标测试：

```c
#if !defined(HAVE_UITOUCH_ROLLANGLE) && (PLATFORM(IOS) || PLATFORM(MACCATALYST) || PLATFORM(VISION))
#define HAVE_UITOUCH_ROLLANGLE 1
#endif
```

18.3.1 树的 `Source/` 里既没有 `UITOUCH_ROLLANGLE` 这个宏，也没有任何 `rollAngle` 引用：`grep -rn UITOUCH_ROLLANGLE Source/` 在 626 树命中 4 行、在 18.3.1 树命中 0 行，`grep -rn rollAngle Source/` 同样是 4 行与 0 行。所以这条版本子句不是从 18.3.1 抄回来的，是本补丁为 626 树单独写的。

宏在 626 树里的 4 行命中中，两行是 `PlatformHave.h` 自己的定义，另外两行才是消费点：

| 位置 | 用途 |
| --- | --- |
| `Source/WebKit/UIProcess/ios/WKTouchEventsGestureRecognizer.mm:239` | 把 `return touch.rollAngle;` 包进 `#if HAVE(UITOUCH_ROLLANGLE)` |
| `Source/WTF/Scripts/Preferences/UnifiedWebPreferences.yaml:2154` | `condition: HAVE(UITOUCH_ROLLANGLE)` 声明 `ExposeRollAngleAsTwistEnabled` 这个偏好 |

工作流全文没有 `-DHAVE_UITOUCH_ROLLANGLE` 形式的命令行覆盖——`.github/workflows/build-webkit.yml` 里出现的 `-D` 只有 `-DUSE_BROWSERENGINEKIT=0`、`-DUSE_EXTENSIONKIT=0` 和 `-DUSE_EXTENSIONKIT_PROCESS_TERMINATION=0`——所以 `PlatformHave.h` 的这段块是唯一的开关。

## 2. 触发条件是 17.5，判据有三条

`WKTouchEventsGestureRecognizer.mm:237-243` 的 `rollAngleOrDefault` 是唯一读该属性的地方：

```objc
static CGFloat rollAngleOrDefault(UITouch *touch, bool shouldReadRollAngle)
{
#if HAVE(UITOUCH_ROLLANGLE)
    if (shouldReadRollAngle)
        return touch.rollAngle;
#endif
    return defaultRollAngle;
}
```

它有两个调用点，都在 `touch.type == UITouchTypeStylus` 分支里，分别是 `:268`（`_touchEventForChildTouch:withParent:`）和 `:356`（`_recordTouches:ofType:forEvent:`）：

```objc
touchPoint.twist = rollAngleOrDefault(touch, [contentView _shouldExposeRollAngleAsTwist]);
```

`[contentView _shouldExposeRollAngleAsTwist]` 的实现在 `Source/WebKit/UIProcess/ios/WKContentView.mm:1172-1175`：

```objc
- (BOOL)_shouldExposeRollAngleAsTwist
{
    return protect(protect(_page)->preferences())->exposeRollAngleAsTwistEnabled();
}
```

它读的偏好就是 `UnifiedWebPreferences.yaml:2148-2155` 声明的那一个，`condition: HAVE(UITOUCH_ROLLANGLE)`、`defaultValue: false`。默认关不等于不会读：`touchPoint.twist` 在 `:262` 和 `:345` 先被赋成 `defaultRollAngle`，随后在触控笔分支里无条件改由 `rollAngleOrDefault` 决定，而这个函数只检查偏好，不检查平台能力。宏为 1 时 `return touch.rollAngle;` 编进 UI 进程，运行到就先发消息再谈偏好取值。

引入版本有三条互相独立的读数：

1. `WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb` 的 `UITouch` 记录里有 16 个属性，最后一个是 `{"access": "public", "attr": [ "readonly" ], "getter": "rollAngle", "introduced": "17.5", "name": "rollAngle"}`。同一记录里 `force` 与 `maximumPossibleForce` 是 `9`，`altitudeAngle` 本身是 `9.1`，紧跟其后的 `estimationUpdateIndex`、`estimatedProperties`、`estimatedPropertiesExpectingUpdates` 三个成员也是 `9.1`，合计四个 `9.1` 成员，`timestamp`、`phase`、`tapCount`、`window`、`view` 五个更早的成员没有 `introduced` 字段（与类本身的 `"introduced": "2"` 相同）。`rollAngle` 是这 16 个属性里唯一一个带 `17.5` 的，说明它是这批属性之后单独增补的一次。
2. `UITouchProperties` 枚举同样带一个 `introduced 17.5` 的成员 `UITouchPropertyRoll`，与属性记录互相印证是同一次 API 增补。
3. 16.1 设备的类方法表：`UITouch` 有 89 个实例方法，`rollAngle` 与 `setRollAngle:` 都不在其中。

## 3. 16.1 设备读数与正对照

tower 于 2026-12-13 在 iPad14,4（Darwin 22.1.0，iOS 16.1）上通过 ctypes 调用 `/usr/lib/libobjc.A.dylib`，先加载 `/System/Library/Frameworks/UIKit.framework/UIKit`，再对 `UITouch` 类逐条读数。以下读数由 tower 提供，不是本人在本机复跑的结果：

| selector | 读数 |
| --- | --- |
| `rollAngle` | 不在 89 个实例方法里 |
| `setRollAngle:` | 不在 89 个实例方法里 |
| `force` | 存在 |
| `maximumPossibleForce` | 存在 |
| `altitudeAngle` | 存在 |
| `timestamp` | 存在 |
| `type` | 存在 |
| `phase` | 存在 |
| `locationInView:` | 存在 |
| `azimuthAngleInView:` | 存在 |

前两行说明 16.1 的 UIKit 既没有 getter 也没有 setter，打补丁前的 16.1 构建一旦执行到第 2 节那两行，UI 进程就会收到 `unrecognized selector sent to instance`。后八条说明这次探测本身有效：同一批调用在同一个类上找到了确实存在的 selector，所以前两条的缺失不是探测方式的产物。

那两处读只是可达性的一半。真正决定它是否被编译进去的是宏：`defaultValue: false` 只让 `rollAngleOrDefault` 走进 `return defaultRollAngle;` 分支，而能否执行到 `if (shouldReadRollAngle)` 这行，取决于宏是否把整个 `#if` 块编进二进制。

## 4. 补丁把宏改成按部署目标判断

补丁只有一个 hunk，改 `PlatformHave.h:1836` 的条件行，保留 `!defined` 外层守卫和原有的三个平台分支：

```c
#if !defined(HAVE_UITOUCH_ROLLANGLE) \
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170500) \
    || PLATFORM(VISION))
#define HAVE_UITOUCH_ROLLANGLE 1
#endif
```

`PLATFORM(VISION)` 保持无条件，与 626 树原样一致。这样做有两个理由：SDKDB 只有 iphoneos 一份记录，没有任何 visionOS 平台记录可据以收紧；visionOS 1.0 与 iOS 17.4 同期发布，没有低于 17.5 的 visionOS 可以得到这个宏，所以无论加不加版本子句，visionOS 分支的取值都不变。

括号是必需的，不是排版：`!defined(...) && A || B` 按 C 的优先级会解析成 `(!defined(...) && A) || B`，visionOS 分支就绕过了 `!defined` 守卫。补全成 `!defined(...) && (A || B)` 之后，三处平台仍共享同一个守卫。

### 4.1 阈值是 170500，不是 175000

Apple 的 `__IPHONE_OS_VERSION_MIN_REQUIRED` 编码是 `major * 10000 + minor * 100`。这个公式不需要从外部文档引入，626 树自己就写着证明：`PlatformHave.h:1240-1246` 把同一个 X.4 版本横跨五个平台并排写出：

```c
#if ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150400) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180400) \
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= 20400)) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 110400) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 180400)
```

visionOS 2.4 写作 `20400`，只有按 `2 * 10000 + 4 * 100` 才解析得出；macOS 15.4、iOS 18.4、watchOS 11.4、tvOS 18.4 同理。所以 iOS 17.5 是 `17 * 10000 + 5 * 100 = 170500`。

写成 `175000` 会被解析成 17.50，任何真实 SDK 都不可能取到，于是条件对所有 iOS 目标恒假，包括 17.5 与 18.3。这一点用 clang 可以直接看到：把阈值替换成 `175000` 再跑第 5 节的 checker，`iOS 17.5` 与 `macCatalyst 17.5` 两项报 `is 0, expected 1`，checker 退出码 1。三个阈值的行为如下：

| 阈值 | 结果 |
| --- | --- |
| `170000` | `iOS 17.0` 与 `iOS 17.4` 报 `is 1, expected 0`，2 项失败 |
| `170500` | 全部 11 项通过 |
| `175000` | `iOS 17.5` 与 `macCatalyst 17.5` 报 `is 0, expected 1`，2 项失败 |

## 5. checker 的两个模式与实测读数

`scripts/check-uitouch-rollangle-gate.py` 用 clang 预处理宏块，对 11 个平台与部署目标组合逐一取值。它按 `#define HAVE_UITOUCH_ROLLANGLE 1` 这一行定位块，而不是按固定条件定位，所以重写过的条件仍能被读到。

`--needs-gate` 是工作流预检用的三态：`0` 表示未打补丁的树需要补丁，`1` 表示读不到块（不能被当成跳过），`3` 表示不需要。只有 iOS 与 macCatalyst 两类参与这个判断，因为只有这两类在未打补丁的树上可能取错值。

| 输入 | plain 模式 | `--needs-gate` |
| --- | --- | --- |
| 未打补丁的 626 树 | `Result: FAIL (4 finding(s))`，退出 1 | `needed: iOS 16.1 ... is 1, expected 0`，退出 0 |
| 打过补丁的 626 树副本 | `Result: PASS`，11 项全 ok，退出 0 | `not needed: ...`，退出 3 |
| 18.3.1 树 | `SKIP: ... never defines HAVE_UITOUCH_ROLLANGLE`，`Result: PASS (skipped)`，退出 0 | `not needed: ...`，退出 3 |
| 不存在的路径 | `Error: ... not found`，退出 1 | 同左 |

未打补丁的 626 树那 4 项失败分别落在 iOS 16.1、iOS 17.0、iOS 17.4 与 macCatalyst 16.1，正好是部署目标低于 17.5 会走到的全部组合；`iOS 17.5`、`iOS 18.3`、`macCatalyst 17.5`、`visionOS 1.0` 四项在原树上就是 1，与打补丁后的期望值一致，所以它们不会因为补丁而改变。

补丁在 626 树上用 `patch -p1 --dry-run` 验证：

```text
checking file Source/WTF/wtf/PlatformHave.h
dryrun_exit=0
```

在 18.3.1 树上同一条命令退出 1（`Hunk #1 FAILED at 1833`），对应第 1 节「该树没有这个宏块」的事实，也是工作流在那里跳过补丁的依据。实际打补丁后的文件与手工改写的参照文件逐字节相同（`md5sum` 一致：`3715fe42d95957d7ae863e2d8ec88be2`）。

## 6. 工作流在四个点注册

`.github/workflows/build-webkit.yml` 沿用 M84 的四处形态：

1. 计划检测：在 `ref_needs_spi_audit_legacy_split=0` 之后加 `ref_needs_uitouch_rollangle_gate=0`，并在其它预检之后加一段 `--needs-gate` 调用，把 `0` 映射为「需要补丁」，把 `3` 映射为跳过，其余退出码直接 `::error::` 并终止。
2. 汇总行：与其余 `ref_needs_*` 一起打印。
3. 跳过分支：在 apply 循环的 `case` 里加 `ios16-uitouch-rollangle-deployment-gate.patch` 一支，当预检说「需要补丁」而文件又不应用时打印 `REQUIRED PATCH DOES NOT APPLY` 并退出 1。
4. 打补丁后的检查：apply 成功后再跑一次 plain 模式，失败则打印 `PATCH APPLIED BUT HAS NO EFFECT` 并退出 1；另有一个独立的 `Check HAVE(UITOUCH_ROLLANGLE) is off below iOS 17.5` 步骤，条件为 `inputs.apply_patch == 'true'`，无论前面是否跳过都给出最终判断。

第 4 点里的独立步骤不是重复：预检看的是未打补丁的树，打补丁后的检查只在补丁真的应用时执行，而这个步骤覆盖「运行了但补丁被跳过」的情形——那种运行里正文这颗宏仍是无条件的。

## 7. 为什么不加 respondsToSelector: 兜底

宏是唯一的接缝，所以补丁只改宏。理由有三条：

1. 同一个宏还守着 `ExposeRollAngleAsTwistEnabled` 偏好。如果在 `rollAngleOrDefault` 里加运行时判断，宏仍为 1，偏好仍会生成并在设置里出现，但它控制的读被兜底挡住了，等于给同一个能力留下两个互相矛盾的答案。反过来把宏关掉，读和偏好在同一次预处理里一起消失，16.1 上不存在「有这个开关但拨了没用」的状态。
2. 宏为 0 时，`#if` 块整段被预处理掉，不产生任何 Objective-C 消息发送，也不依赖运行时的 `respondsToSelector:` 结果。兜底写法仍要在每次触控笔事件上发一次 `respondsToSelector:`，而这条路径在每个触控事件里都走。
3. 626 树里 `HAVE(UITOUCH_ROLLANGLE)` 的另一个消费点是 YAML 的 `condition:`，这是 Preferences 生成器读的宏，运行时判断对它无效；只有宏本身能同时覆盖两处。

## 8. 复跑命令

```bash
scripts/check-uitouch-rollangle-gate.py \
  --platform-have /home/real186/project/ipad-pro-m2/.tmp626/Source/WTF/wtf/PlatformHave.h
scripts/check-uitouch-rollangle-gate.py --needs-gate \
  --platform-have /home/real186/project/ipad-pro-m2/.tmp626/Source/WTF/wtf/PlatformHave.h
scripts/check-uitouch-rollangle-gate.py \
  --platform-have /home/real186/project/ipad-pro-m2/.tmp183/wk183/Source/WTF/wtf/PlatformHave.h
patch -p1 --dry-run < patches/ios16-uitouch-rollangle-deployment-gate.patch
```

前两条在 626 树上的期望退出码是 1 和 0，第三条在 18.3.1 树上是 0（打印 SKIP），第四条要在 626 树根目录执行、退出码 0。
