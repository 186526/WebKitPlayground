# HAVE_PASSKIT_DEFERRED_PAYMENTS 的 16.4 部署目标门槛

本文说明 `patches/ios16-passkit-deferred-payment-gate.patch` 为什么需要、改了哪一段，以及
`scripts/check-passkit-deferred-payments-gate.py` 如何判定一个待构建的 ref 是否还需要它。行号取自
两棵未打补丁的检出：`/tmp/wk626chk`（下称 626 树，HEAD `2c78fb2b07`）与
`/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）。这两个路径都在本
仓库之外，文中它们后面的 `:NNN` 是那两棵树里的行号，不是本仓库文件的行号。

## 1. CI 运行 49144090972 停在哪一行

第 50 步 `Build` 在 49 步成功之后退出 xcodebuild 65。失败日志里只有一条编译错误，出现两次：

```
CompileC .../WebKitPlatform.build/Objects-normal/arm64e/GeneratedWebKitSecureCoding.o ...

/Users/runner/.../WebKitBuild/Release-iphoneos/usr/local/include/pal/cocoa/PassKitSoftLink.h:84:33:
  error: 'PKDeferredPaymentRequest' is only available on iOS 16.4 or newer
  [-Werror,-Wunguarded-availability-new]

   84 | SOFT_LINK_CLASS_FOR_HEADER(PAL, PKDeferredPaymentRequest)
```

`PassKitSoftLink.h` 里的这一行是 `SOFT_LINK_CLASS_FOR_HEADER(PAL, PKDeferredPaymentRequest)`，包在
`#if HAVE(PASSKIT_DEFERRED_PAYMENTS)` 里。`PassKitSoftLink.h` 的第 33 行包含
`pal/spi/cocoa/PassKitSPI.h`，后者在同一个宏下 `#import <PassKit/PKDeferredPaymentRequest.h>`，也就是
iOS 27.2 SDK 里那份头文件。包含链是 `GeneratedWebKitSecureCoding.mm:33` →
`PassKitSoftLink.h` → `PassKitSPI.h:64` → SDK 头文件，所以报错的编译单元本身与 PassKit 无关，只是间接
引入了这个声明。

部署目标是 16.1（`WK_BUILD_DEPLOYMENT_TARGET`）。编译命令里的 `-Werror=unguarded-availability` 来自
`Configurations/CommonBase.xcconfig:119` 加入 `WK_COMMON_WARNING_CFLAGS` 的那一组开关，它把
clang 对「目标版本低于 API 引入版本」的警告提升为错误。

`PassKitSoftLink.mm:67` 是同一个类的另一半声明：

```objc
#if HAVE(PASSKIT_DEFERRED_PAYMENTS)
SOFT_LINK_CLASS_FOR_SOURCE_WITH_EXPORT(PAL, PassKitCore, PKDeferredPaymentRequest, PAL_EXPORT)
#endif
```

## 2. 类的引入版本是 16.4

三处独立证据给出版本，都指向 16.4：

- 626 树的 `WebKitLibraries/SDKDBs/iphoneos/PassKit.partial.sdkdb` 为 `PKDeferredPaymentRequest` 记录
  `"introduced": "16.4"`，同一项还带 `"linkage": "exported"` 和
  `initWithPaymentDescription:deferredBilling:managementURL:` 这个初始化方法。
- SDK 的 `PassKit/PKDeferredPaymentRequest.h` 把 `@interface` 标成
  `API_AVAILABLE(ios(16.4), macos(13.0), ...)`，这正是 clang 拼出报错原文「only available on iOS 16.4
  or newer」的来源。
- 报错本身只在部署目标低于 16.4 时出现；16.4 及以上目标的构建不报这一条。

18.3.1 树里同样有这条声明，位置在 `PassKitSoftLink.h:81` 与 `PassKitSoftLink.mm:67`，所以这不是 626 树
新增的引用，两棵树在同一处触发同一个错误。

## 3. 宏对每个 iOS 构建都为 1

626 树的 `Source/WTF/wtf/PlatformHave.h` 在第 650 行打开 `#if HAVE(PASSKIT_FRAMEWORK)`，在第 667 行
关闭，中间是十几个 PassKit 宏，其中第 665 行是：

```c
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
```

块的条件只看框架在不在，没有任何部署目标判断。`HAVE_PASSKIT_FRAMEWORK` 本身来自同一文件里
`PLATFORM(IOS) || PLATFORM(MAC) || PLATFORM(VISION)` 的块，于是每一个 iOS 构建都得到这个宏，16.1
目标也不例外。18.3.1 树的形状相同：第 653 行打开同一个 `#if HAVE(PASSKIT_FRAMEWORK)`，第 670 行关闭，
第 668 行是同一句裸 `#define`。两棵树的这个块都是 18 行（626 树 650–667，18.3.1 树 653–670），
18.3.1 树里每一个锚点都晚 3 行。

同一个文件里已经有这种写法的先例。18.3.1 树在第 676–678 行（`#if`、`#define`、`#endif`）带着版本条件，
626 树对应的是第 673–675 行，只是条件里没有版本项：

```c
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) || PLATFORM(VISION)
#define HAVE_PASSKIT_APPLE_PAY_LATER_AVAILABILITY 1
#endif
```

补丁把 `HAVE_PASSKIT_DEFERRED_PAYMENTS` 改成同样的形状，只是版本取 16.4（`160400`）。

## 4. 四个目标工程都编译这个头文件

`PassKitSoftLink.h` 属于 PAL，被 `Source/WebCore/PAL` 之外的工程间接引入，所以同一个错误会在四个
不同的目标工程里各报一次，而每个工程有自己的一份 `WARNING_CFLAGS`：

- `WebKitPlatform`：CI 运行 49144090972 停在这里，因为构建按依赖顺序先编这个目标。
- `WebCore`：18.3.1 的实测在 WebKit 树之外单独记录到 8 条同址诊断。
- `WebKit`：18.3.1 实测记录到 14 条。
- `TestIPC`：18.3.1 实测记录到 2 条。

已合并的 `patches/ios16-webcore-unguarded-availability-downgrade.patch` 只往
`Source/WebCore/Configurations/Base.xcconfig:90` 追加 `-Wno-error=unguarded-availability`。那是 WebCore
工程自己的开关列表，`WebKitPlatform`、`WebKit`、`TestIPC` 各自的工程各读自己的配置，所以那条
降级只能覆盖四个目标里的一个。`README.md` 里那一行与
`docs/ios16-webcore-unguarded-availability-downgrade.md` 的对应段落都写明了这一点没有被覆盖。补丁
要解决的是剩下三个，`WebCore` 那一份由降级补丁处理。

## 5. 为什么门禁宏，而不是逐个目标降级 WARNING_CFLAGS

给另外三个工程各追加一次 `-Wno-error=unguarded-availability` 技术上可行，但要改三份工程配置，并且从此
把这三个目标下所有 iOS 16.4 之后的可用性错误都变成警告，不只是 `PKDeferredPaymentRequest` 这一条。
那会把后面每一个同类错误都推到设备上去暴露。

门禁宏的选择把范围收在一个声明上：`HAVE_PASSKIT_DEFERRED_PAYMENTS` 是纯预处理开关，工作流不给它传
`-D`，没有别的代码读它的值，宏为 0 时那两个声明整个消失，`PKDeferredPaymentRequest` 这个名字就从所有
目标的编译单元里消失。四个目标读同一个头文件，所以一次修改同时覆盖它们，包括降级补丁覆盖不到的三个。

代价是宏为 0 时 16.1 构建也没有 `PKDeferredPaymentRequest` 软链接可用。这符合事实：那台设备上的
PassKit 没有这个类，软链接本来也取不到它，保留声明只会得到编译错误或运行时的空指针。

## 6. 补丁的 hunk 形状

补丁只有一个 hunk，删掉块内那句裸 `#define`，在块结束的 `#endif` 之后插入 11 行：7 行注释块、
`#if`/`#define`/`#endif` 三行和末尾一空行（`+662,20` 对 `-662,10`，增 11 删 1）：

```c
#endif

/* PKDeferredPaymentRequest is iOS 16.4 API: ... */
#if PLATFORM(MAC) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160400) || PLATFORM(VISION)
#define HAVE_PASSKIT_DEFERRED_PAYMENTS 1
#endif
```

新块放在 `HAVE(PASSKIT_FRAMEWORK)` 块之外，因为条件本身就是完整答案，再套一层框架判断是多余的。写法与
`patches/ios16-avaudioapplication-deployment-gate.patch` 相同：三行上下文，不用 `--unidiff-zero`。

上下文选的是两棵树里逐字节相同的那些行：`HAVE_PASSKIT_AUTOMATIC_RELOAD_PAYMENTS`、
`HAVE_PASSKIT_MULTI_MERCHANT_PAYMENTS` 与 `HAVE_PASSKIT_PAYMENT_ORDER_DETAILS` 在上，
`HAVE_PASSKIT_DEFAULT_SHIPPING_METHOD`、块自己的 `#endif` 和它后面那一行空行在下。两棵树的绝对行号差 3
行（`git apply -v` 在 626 树报偏移 0、在 18.3.1 树报偏移 3），但这段上下文一致，所以普通 `git apply` 在
两边都干净应用，不需要按行号钉死。

## 7. checker 的三个答案

`scripts/check-passkit-deferred-payments-gate.py` 剥掉注释后定位 `#define`，再按预处理嵌套找出包住它的
那对 `#if`/`#endif`，然后对每个用例用 clang 预处理这个块。用例表固定十个平台与目标版本：

| 用例 | 期望值 |
| --- | --- |
| iOS 16.1 | 0 |
| iOS 16.3 | 0 |
| iOS 16.4 | 1 |
| iOS 18.4 | 1 |
| macCatalyst 16.1 | 0 |
| macCatalyst 17.0 | 0 |
| macOS 13.0 | 1 |
| watchOS 10.0 | 0 |
| tvOS 17.0 | 0 |
| visionOS 1.0 | 1 |

macCatalyst、watchOS、tvOS 在补丁前后都是 0：`PLATFORM(IOS)` 从未覆盖它们，补丁也没有放宽。macOS 与
visionOS 的 1 来自原块：626 树的 `HAVE_PASSKIT_FRAMEWORK` 由
`PLATFORM(IOS) || PLATFORM(MAC) || PLATFORM(VISION)` 定义（`PlatformHave.h:646-648`），这两个平台都在其
中，补丁把 `PLATFORM(MAC)` 与 `PLATFORM(VISION)` 留在新条件里，所以两者补丁后仍是 1。

`--needs-gate`（同义写法 `--needs-patch`）把退出码当作答案：需要补丁返回 0，树里从未定义这个宏或已经
全部带版本条件返回 3，头文件读不出返回 1。三个答案互不复用，是因为构建前的判定步骤如果把「读不出来」
当成「不需要」，会在九十分钟后才在 clang 那里停下。

`scripts/test-check-passkit-deferred-payments-gate.py` 用自己写 `PlatformHave.h` 的夹具固定这些答案：626
的补丁前形状、补丁后的形状、把版本条件写在 `#define` 行上的形状、18.3.1 的形状、没有宏的树、
`__IPHONE_OS_VERSION_MAX_ALLOWED` 的写法、七种单边变异（只门禁 macOS 一边、只门禁 iOS 一边、阈值高一个
版本、阈值低一个版本、比较方向反转、放宽成 `IOS_FAMILY`、删掉 visionOS 分支）、任何 `#if` 之外的裸 `#define`、缺失的头文件。

## 8. 工作流的注册位置

`.github/workflows/build-webkit.yml` 在六个位置接入：

1. 判定步骤的 `ref_needs_*` 初始化段里加 `ref_needs_passkit_deferred_payments_gate=0`。
2. `Apply worktree patch` 之前的决策步骤里，紧接 `ios16-avaudioapplication-deployment-gate.patch` 的
   预检之后运行 `check-passkit-deferred-payments-gate.py --needs-gate`，把 0 记为该 ref 需要补丁，把 1
   当作无法判定并打印 `::error::` 退出。
3. 同一段里打印 `ref_needs_passkit_deferred_payments_gate` 到运行日志的那行 `echo`。
4. `Apply worktree patch` 的 `case` 里 `ios16-passkit-deferred-payment-gate.patch)` 分支：标志不是 1 时
   打印跳过原因，是 1 时打印 `REQUIRED PATCH DOES NOT APPLY` 并退出 1。
5. 同一个循环里，`basename "$p")" = ios16-passkit-deferred-payment-gate.patch` 命中后立刻跑一次普通
   模式作为生效证明，失败打印 `PATCH APPLIED BUT HAS NO EFFECT` 并退出 1。
6. 独立的 `Check HAVE(PASSKIT_DEFERRED_PAYMENTS) is off below iOS 16.4` 步骤，条件与
   `Check the AVAudioApplication API is behind a 17.0 iOS deployment target` 相同，不随 `apply_patch`
   跳过，`apply_patch=false` 的运行里也回答这个问题。

`case` 的 `*)` 分支会把任何没有自己分支的补丁判成 `UNREGISTERED PATCH DOES NOT APPLY`，所以补丁文件与
第 4 项必须一起落地。

## 9. 验证

```bash
REPO=$(git rev-parse --show-toplevel)   # 补丁路径一律以它为准，与 shell 当前目录无关

python3 scripts/test-check-passkit-deferred-payments-gate.py                       # 0

# 626 头文件的副本，补丁前后各判定一次
rm -rf /tmp/passkit && mkdir -p /tmp/passkit/Source/WTF/wtf
git -C /tmp/wk626chk show HEAD:Source/WTF/wtf/PlatformHave.h > /tmp/passkit/Source/WTF/wtf/PlatformHave.h
python3 scripts/check-passkit-deferred-payments-gate.py --needs-gate \
  --platform-have /tmp/passkit/Source/WTF/wtf/PlatformHave.h                       # 0

git -C /tmp/wk626chk apply --check "$REPO/patches/ios16-passkit-deferred-payment-gate.patch"      # 0
git -C /home/real186/project/ipad-pro-m2/.tmp183/wk183 apply --check \
  "$REPO/patches/ios16-passkit-deferred-payment-gate.patch"                        # 0

cd /tmp/passkit && git init -q . && git add -A && git commit -qm base
git apply "$REPO/patches/ios16-passkit-deferred-payment-gate.patch"
cd -
python3 scripts/check-passkit-deferred-payments-gate.py --needs-gate \
  --platform-have /tmp/passkit/Source/WTF/wtf/PlatformHave.h                       # 3
python3 scripts/check-passkit-deferred-payments-gate.py \
  --platform-have /tmp/passkit/Source/WTF/wtf/PlatformHave.h                       # PASS, 0

python3 scripts/check-workflow-anchors.py                                          # 0
python3 scripts/check-doc-references.py                                            # 0
```
