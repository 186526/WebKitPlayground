# AVAudioApplication 的 17.0 部署目标门槛

本文说明 `patches/ios16-avaudioapplication-deployment-gate.patch` 为什么需要、改了哪一行，以及
`scripts/check-avaudioapplication-gate.py` 如何证明补丁生效。行号取自
`/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与
`/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出。

## 宏在 626 树里对每个 iOS 构建都为 1

`Source/WTF/wtf/PlatformHave.h:1298-1300` 只判断平台，没有任何版本条件：

```c
#if PLATFORM(MAC) || PLATFORM(IOS)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
```

`PLATFORM(IOS)` 只覆盖 iPhone 与 iPad。`Source/WTF/wtf/PlatformLegacy.h:61` 的注释写明它不包含
macCatalyst、watchOS、tvOS 与 visionOS，这些平台各自走 `WTF_PLATFORM_IOS_FAMILY` 分支。
18.3.1 树里没有这个宏，也没有 `Source/WebCore/PAL/pal/cocoa/AVFAudioSoftLink.h` 与
`AVFAudioSoftLink.mm`，`CoreAudioCaptureUnit.mm` 这个文件本身也不存在，所以这一整套机制晚于 18.3.1。

## 三个引用与它们的链接方式

`Source/WebCore/PAL/pal/cocoa/AVFAudioSoftLink.mm:35-37` 声明了三个符号：

```objc
SOFT_LINK_CLASS_FOR_SOURCE_OPTIONAL_WITH_EXPORT(PAL, AVFAudio, AVAudioApplication, PAL_EXPORT)
SOFT_LINK_CONSTANT_FOR_SOURCE_WITH_EXPORT(PAL, AVFAudio, AVAudioApplicationInputMuteStateChangeNotification, NSString *, PAL_EXPORT)
SOFT_LINK_CONSTANT_FOR_SOURCE_WITH_EXPORT(PAL, AVFAudio, AVAudioApplicationMuteStateKey, NSString *, PAL_EXPORT)
```

类是**可选**变体，两个常量是**非可选**变体，这个区别决定了两种不同的失败方式。头文件
`AVFAudioSoftLink.h:40-44` 把两个常量名直接宏定义到 getter：

```objc
#define AVAudioApplicationInputMuteStateChangeNotification PAL::get_AVFAudio_AVAudioApplicationInputMuteStateChangeNotificationSingleton()
#define AVAudioApplicationMuteStateKey PAL::get_AVFAudio_AVAudioApplicationMuteStateKeySingleton()
```

`CoreAudioCaptureUnit.mm` 里三处引用分别在 `:85`、`:117`、`:73`。`:247` 也调用 `getSharedAVAudioApplication()`，
但不直接碰常量。

## 两个软链接宏的实现与失败方式

类走 `SOFT_LINK_CLASS_FOR_SOURCE_INTERNAL`。`Source/WTF/wtf/cocoa/SoftLinking.h:497-509` 是它的函数体：

```c
static ::Class init##className()
{
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        framework##Library(isOptional);
        _STORE_IN_GETCLASS_SECTION static char const auditedClassName[] = #className;
        class##className = objc_getClass(auditedClassName);
        if (!isOptional)
            RELEASE_ASSERT(class##className);
        get##className##ClassSingleton = className##Function;
    });
    return class##className;
}
```

`isOptional` 由 `SOFT_LINK_IS_OPTIONAL`（`true`，`SoftLinking.h:513`）传入。`objc_getClass` 返回 NULL 时
`RELEASE_ASSERT` 被跳过，`classAVAudioApplication` 保持 NULL，`[nil sharedInstance]` 返回 nil。

常量走 `SOFT_LINK_CONSTANT_FOR_SOURCE_WITH_EXPORT`，`SoftLinking.h:546-561` 是它的定义：

```c
void get_##framework##_##variableName##Singleton()
{
    static variableType constant##framework##variableName;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        _STORE_IN_DLSYM_SECTION static char const auditedName[] = #variableName;
        void* constant = dlsym(framework##Library(false), auditedName);
        RELEASE_ASSERT_WITH_MESSAGE(constant, "%s", dlerror());
        constant##framework##variableName = *static_cast<variableType const *>(constant);
    });
    return constant##framework##variableName;
}
```

这条路径没有可选分支：`dlsym` 返回 NULL 时 `RELEASE_ASSERT_WITH_MESSAGE` 立即终止进程，`dlerror()`
在消息里给出缺失的符号名。所以常量缺失的后果是进程终止，不是返回 nil。

## 版本下限是 17.0

本地有三类证据，都指向 17.0。

`WebKitLibraries/SDKDBs/iphoneos/AVFAudio.partial.sdkdb` 里，`AVAudioApplication` 接口、
`_AVAudioApplicationInputMuteStateChangeNotification` 与 `_AVAudioApplicationMuteStateKey` 两个
global 都写着 `"introduced": "17"`，三者 `"linkage": "exported"`。文件里有两份内容（`arm64e-apple-ios27`
与 `arm64e.x1-apple-ios27`），取值一致。同一接口的 `inputMuted` 属性也是 `17`，
`microphoneInjectionPermission` 才是 `18.2`，所以 17 不是这个文件里所有条目的默认值。

`.tmp626` 与 `.tmp183` 里的 SDK 头文件都不含这个类（本地 SDK 低于 17），所以头文件证据只能引 Apple
公开文档：`AVAudioApplication` 与两个常量都声明为 `API_AVAILABLE(ios(17.0), macos(14.0))`。

第三类是 16.1 设备读数，见下文，它证明这些符号在 16.1 上确实不存在。

18.3.1 树里没有任何形态可以抄，因为整个机制在那之后才出现。阈值直接取 SDK 记录的引入版本：iOS 17.0，
macOS 14.0。

## 16.1 上的实际行为

### 监听器根本不会被注册

`CoreAudioCaptureUnit::setMuteStatusChangedCallback`（`:224-242`）只有在
`#if HAVE(AVAUDIOAPPLICATION)` 成立时才创建 `WebCoreAudioInputMuteChangeListener` 并发送 `-start`。
`-start`（`:61-64`）在 `:63` 调用 `registerAudioInputMuteChangeListener`，后者在 `:109-111` 先取
`getSharedAVAudioApplication()`：

```objc
auto *audioApplication = getSharedAVAudioApplication();
if (!audioApplication)
    return;
```

`getSharedAVAudioApplication`（`:83-86`）判断的是框架而不是类：

```objc
return PAL::isAVFAudioFrameworkAvailable() ? (AVAudioApplication *)[PAL::getAVAudioApplicationClassSingleton() sharedInstance] : nil;
```

`isAVFAudioFrameworkAvailable()` 在 16.1 上为真，因为 `AVFAudio.framework` 存在且 `dlopen` 成功
（设备读数里的框架句柄打开成功）。三元表达式因此走第二支，`getAVAudioApplicationClassSingleton()`
返回 NULL，`[nil sharedInstance]` 返回 nil，判断为真并提前 return。

常量在 `:117` 的 `-addObserver:name:` 参数位置上求值，这一行位于上面的 return 之后，
所以 16.1 上执行不到。`:73` 的 `AVAudioApplicationMuteStateKey` 位于通知回调里，
回调只在 `:117` 注册成功后才可能触发，同样执行不到。`:247` 的 `setMutedState` 复用同一个
`getSharedAVAudioApplication()`，也在 `:249` 提前 return。

结论：在 626 树的当前代码里，16.1 设备上这两个常量 getter 一次都不会被调用，
故 `RELEASE_ASSERT` 不会触发。这与 16.1 设备上 WebKit 能正常运行相符。也就是说，
`isAVFAudioFrameworkAvailable()` 这个判断挡不住的是"框架在、类不在"这一形态，
但 `getSharedAVAudioApplication()` 返回 nil 之后的三处提前 return 把它接住了。

### 真正的确定性故障在编译期

`Configurations/CommonBase.xcconfig:119` 把 `-Werror=unguarded-availability` 放进
`WK_COMMON_WARNING_CFLAGS`，`:120` 汇总进 `WARNING_CFLAGS`。`Source/WebCore/Configurations/Base.xcconfig:24`
include 了这个文件，`:90` 以 `$(inherited)` 开头重写 `WARNING_CFLAGS`，所以这组标志进入 WebCore 工程。

Apple 头文件把类标为 `API_AVAILABLE(ios(17.0), macos(14.0))`，于是以 16.1 为部署目标编译这个翻译单元时，
每一处使用类名的地方都报 `-Wunguarded-availability-new`，而上面那组标志把它升级成错误。
用 clang 23.1.7 对一个只带同样 availability 注解的最小头文件实测，`-target arm64-apple-ios16.1`：

```
$ clang -x objective-c++ -fsyntax-only -target arm64-apple-ios16.1 \
    -Werror=unguarded-availability two.mm
two.mm:4:8: error: 'AVAudioApplication' is only available on iOS 17.0 or newer [-Werror,-Wunguarded-availability-new]
two.mm:6:33: error: 'AVAudioApplication' is only available on iOS 17.0 or newer [-Werror,-Wunguarded-availability-new]
```

把 `-Wno-error=unguarded-availability` 加在同一命令行上，同一份输入的错误条数从 2 变为 0；
把 target 换成 `arm64-apple-ios17.0` 也是 0 条。`CoreAudioCaptureUnit.mm` 的 `:83`（返回类型）
与 `:85`（强制转换）正是这种用法。

这条编译期失败是确定的，它不依赖运行时的任何判断，也不必等到用户开始录音。
CI 日志里有独立佐证：run `48939417381` 的 WebCore target `CompileC` 命令行（日志第 134713 / 134715 行）
第 135 个词就是 `-Werror=unguarded-availability`，且整条命令行没有 `-Wno-error=unguarded-availability`，
那次编译以 3 条 `-Wunguarded-availability-new` error 终止；同一份日志里另外两个带降级标志的 target
只产生 warning（详见 `docs/ios16-avsamplebuffer-video-renderer-gate.md` 第 4 节）。

门禁用部署目标把这三处引用整体移出翻译单元，比依赖上面那条运行时链条更可靠：
只要将来有人把类链接改成非可选变体，或者在 `:110` 之前插入一处常量读取，
运行时链条就会断，而部署目标条件不会。

## 两条构建路径都编译这个文件

Xcode 路径在 `Source/WebCore/WebCore.xcodeproj/project.pbxproj` 里登记了它：
`:11404` 是 `PBXFileReference`，`:51284` 是 Sources 阶段的 `PBXBuildFile`（定义在 `:1556`）。

CMake 路径把它列在 `Source/WebCore/PlatformCocoa.cmake:519`（`WebCore_SOURCES`）与
`Source/WebCore/SourcesCMakeCocoa.txt:117`（带 `@nonARC`）。`SourcesCMakeCocoa.txt` 的文件头注释说明
它是 CMake 专用的统一源清单，Xcode 构建按 pbxproj 单独编译同一批文件。

`Source/WebCore/SourcesCocoa.txt:677` 里只有同名的 `.cpp`，没有 `.mm`。`.cpp` 与 `.mm` 是两个不同的
翻译单元，`CoreAudioCaptureUnit.cpp` 里没有任何 `HAVE(AVAUDIOAPPLICATION)` 引用，三个符号全在 `.mm` 里。

## 设备读数

2026-12-13 在 iPad14,4（iOS 16.1，`20B82`，Darwin 22.1.0）上，用 `/var/jb/usr/bin/python3` 与
`ctypes` 对 `/usr/lib/libobjc.A.dylib` 和 `/System/Library/Frameworks/AVFAudio.framework/AVFAudio`
取值。探针先 `dlopen` 框架，再对类用 `objc_getClass`、对符号用 `dlsym`。

| 符号 | 结果 |
| --- | --- |
| `AVAudioApplication` 类 | `objc_getClass` 返回 NULL |
| `_AVAudioApplicationInputMuteStateChangeNotification` | `dlsym` 返回 NULL |
| `_AVAudioApplicationMuteStateKey` | `dlsym` 返回 NULL |
| `AVAudioSessionRouteChangeNotification` | `dlsym` 返回非 NULL，正对照 |
| `AVAudioSessionInterruptionNotification` | `dlsym` 返回非 NULL，正对照 |
| `AVAudioSessionCategoryPlayAndRecord` | `dlsym` 返回非 NULL，正对照 |
| `AVEncoderBitRateKey` | `dlsym` 返回非 NULL，正对照 |

框架句柄打开成功，说明 NULL 是符号缺失而不是加载失败。四个正对照都是同一框架在 iOS 4 或 iOS 6 就已导出的
符号，它们能解析，说明探针确实读到了 `AVFAudio` 的符号表。

## 补丁

`patches/ios16-avaudioapplication-deployment-gate.patch` 把 626 树 `PlatformHave.h:1298-1300` 改成：

```c
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \
    || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_AVAUDIOAPPLICATION 1
#endif
```

两个分支保持分开。iOS 分支加上 17.0 条件，16.1 构建取到 0，三处引用整体离开翻译单元。
macOS 分支加上同一个 SDK 声明的 14.0 下限，这个条件不改变现有 macOS 构建的答案：
`Configurations/SDKVariant.xcconfig:106-107` 用 `Configurations/DeploymentTargets.xcconfig` 里
`_MACOSX_DEPLOYMENT_TARGET_FOR_MINOR_VERSION_*` 的最低值构造部署目标，最低键是
`_MACOSX_DEPLOYMENT_TARGET_FOR_MINOR_VERSION_150000` = 15.0，高于 14.0。低于 14.0 的 macOS 目标
会得到 0，而不是去编译一个在该系统上不存在的 API。

上游这个块从来没有 `!defined(...)` 守护，补丁也不添加，checker 不要求它，但接受这种写法。

## checker

`scripts/check-avaudioapplication-gate.py --platform-have WebKit/Source/WTF/wtf/PlatformHave.h`
先剥掉注释，再定位包住 `#define` 的那对 `#if`/`#endif`，然后对每个用例用 clang 预处理一次这个块，
只传入 `PlatformLegacy.h` 为该平台定义的那些 `WTF_PLATFORM_*` 宏。固定 11 个用例：

| 用例 | 期望值 |
| --- | --- |
| iOS 16.1 | 0 |
| iOS 16.6 | 0 |
| iOS 17.0 | 1 |
| iOS 18.4 | 1 |
| macCatalyst 17.0 | 0 |
| macOS 13.0 | 0 |
| macOS 14.0 | 1 |
| macOS 15.0 | 1 |
| watchOS 10.0 | 0 |
| tvOS 17.0 | 0 |
| visionOS 1.0 | 0 |

macCatalyst、watchOS、tvOS、visionOS 这四行在补丁前后都是 0：`PLATFORM(IOS)` 从未覆盖它们，
补丁也没有放宽。macOS 13.0 是补丁前唯一在 iOS 之外失败的用例，因为补丁前的块对每个 macOS 目标都给出 1。

退出码：全部一致或树里根本没有这个宏时为 0；有用例不一致、块读不出来、`PlatformHave.h` 缺失时为 1。
`--needs-gate` 在需要补丁时为 0，读不出答案时为 1，树里从未定义该宏时为 3（即 18.3.1 的形态，工作流跳过）。

`scripts/test-check-avaudioapplication-gate.py` 用自己写 `PlatformHave.h` 的夹具固定 checker 的答案：
补丁前的块、补丁后的块、七种单边变异（只门禁一边、阈值高一个版本、两个平台各低一个版本、比较方向反转、
删掉 macOS 分支、把分支放宽成 `IOS_FAMILY`）、`!defined` 写法、没有宏的树、缺失的头文件。

## 验证

```bash
scripts/test-check-avaudioapplication-gate.py

# 626 头文件的临时副本，补丁前后各跑一次
rm -rf /tmp/gate && mkdir -p /tmp/gate/Source/WTF/wtf
cp /home/real186/project/ipad-pro-m2/.tmp626/Source/WTF/wtf/PlatformHave.h /tmp/gate/Source/WTF/wtf/
scripts/check-avaudioapplication-gate.py --platform-have /tmp/gate/Source/WTF/wtf/PlatformHave.h             # exit 1
scripts/check-avaudioapplication-gate.py --needs-gate --platform-have /tmp/gate/Source/WTF/wtf/PlatformHave.h # exit 0

patch -d /tmp/gate -p1 < patches/ios16-avaudioapplication-deployment-gate.patch
scripts/check-avaudioapplication-gate.py --platform-have /tmp/gate/Source/WTF/wtf/PlatformHave.h             # PASS, exit 0
scripts/check-avaudioapplication-gate.py --needs-gate --platform-have /tmp/gate/Source/WTF/wtf/PlatformHave.h # exit 3

# 18.3.1 树
scripts/check-avaudioapplication-gate.py --platform-have /home/real186/project/ipad-pro-m2/.tmp183/wk183/Source/WTF/wtf/PlatformHave.h # SKIP, exit 0
```
