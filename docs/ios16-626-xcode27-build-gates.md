# Xcode 27.2 构建 626 树时，只有工具链来源的门禁会改变答案

本文回答一个问题：用 `Xcode_27.2` 构建 WebKit 626 树，工作流里哪些门禁可能拦住这次构建。基线是 commit `2c78fb2b073dfc40602c0080f4707063b543b8d0`；部署目标与架构是作业级变量，声明在 `.github/workflows/build-webkit.yml:77-78`（`WK_BUILD_DEPLOYMENT_TARGET: '16.1'` 与 `WK_BUILD_ARCH: arm64e`）。additions 树的目录名由 `.github/workflows/build-webkit.yml:21-24` 的 `additions_sdk_tree` 输入声明，本次运行取 27.0 那一棵。

结论先说：64 个补丁全部锚在树的文件上，与 SDK 版本无关；20 个 `--needs-*` 检查器读的也是树文件，因此换工具链不改变它们的答案。真正随 Xcode 版本变化的只有三类：一是 additions 树钉住的 macOS SDK 名在 27.2 上不存在，二是 `-Werror=unguarded-availability` 这个警告组在 27.2 SDK 上命中的诊断变多，三是从 WebCore 编译并链接完成之后、也就是 `WebKit` target 往后的全部 target 从未在 27.2 上完整编译过。树声明的 Xcode 下界由 `Refuse a dispatch whose Xcode is older than the fetched tree requires` 在 `Build` 之前比较；`Inspect build output` 是诊断步骤，连阳性结果都不拦构建。两者都见第 9 节。

## 1. Xcode 27.2 能产出 minos=16.1 的二进制，这条不再是风险

run `47749672477`（`build-jsc-27-probe.yml`，`Xcode_27.2`，同一 commit）成功，Verify 步骤在 `2026-12-07T04:45:13Z` 打印 `minos=16.1`。这条读数排除了「xcodebuild 会把 minos 抬到 17」这个假设：`IPHONEOS_DEPLOYMENT_TARGET` 在 `:3737` 作为命令行设置传给 xcodebuild，命令行设置压过 xcconfig，产物里的 `LC_BUILD_VERSION` 因此跟随命令行。

626 树自身对工具链下界的要求在 `Tools/Scripts/webkitdirs.pm:2432`：

```perl
print "Xcode 26.2 or later is required to build WebKit.\n";
```

条件在 `:2430` 的 `if (eval "v$xcodeVersion" lt v26.2)`。这是 `print` 横幅而不是 `die`，27.2 满足 `>= 26.2`，这条提示不会打印。

## 2. additions 树钉住的 `MacOSX27.0.sdk` 在 Xcode 27.2 上不存在，这是唯一被工具链直接改写的预构建步骤

`iphoneos27.0-additions.sdk` 的 `SDKSettings.plist` 把 `WK_SDK_DIR_macosx` 钉成 `$(DEVELOPER_DIR)/Platforms/MacOSX.platform/Developer/SDKs/MacOSX27.0.sdk`，同一目录的 `SymlinkedHeaders.xcfilelist` 有十行，全部以 `$(WK_SDK_DIR_macosx)/usr/include/` 开头，其中包括 `objc/objc-runtime.h`、`mach/mach_types.defs`、`readline/readline.h`。Xcode 27.2 只带 `MacOSX27.2.sdk`，所以 `scripts/provide-macos-sdk-for-additions-tree.sh` 的 `[ -d "$pinned" ]`（`:134`）为假，进入 `:146-171` 的候选扫描，逐字段比版本取最高者。

三条收尾分支写在 `:198-207`：若 `xcodebuild -showBuildSettings` 回报了命令行覆盖，直接用真实 SDK 且不建符号链接；若错误地被挡到这里，用 `sudo ln -s` 把钉住的名字指向真实 SDK。之后 `:176-186` 逐个校验 filelist 的源文件在所选 SDK 下存在，缺一个就 `exit 1` 并列出缺失路径：

```bash
src="${entry//\$(${setting_name})/$real_sdk}"
[ -e "$src" ] || missing+=("$src")
```

这条链路在 27.2 上已有两次实测支撑。`build-jsc-27-probe.yml:190` 调用的就是同一个文件（`../scripts/provide-macos-sdk-for-additions-tree.sh`），run `47749672477` 因此走通了这一路径。第二次是 run `49403564801`：它的 `Provide the macOS SDK the additions tree names` 步骤返回 success，说明 `MacOSX27.2.sdk` 下这十个路径齐备，`:176-186` 的逐个校验全部通过。这一处缺口到此关闭，剩下的唯一风险是「Xcode 再往上换一个大版本时这十个路径是否还在」，那属于下一次运行的事。

## 3. additions 树的目录名在 27.2 下恰好与树名一致，且被命令行钉死

`Configurations/WebKitProjectPaths.xcconfig:100-102` 从 `$(SDK_VERSION:base)` 推导目录名，在 27.2 SDK 下推导为 `iphoneos27.0-additions.sdk`，与 `WebKitLibraries/SDKs/` 里实有的树名一致。Build 步骤同时用 `:3739` 的 `WK_VERSIONED_SDK_ADDITIONS_PATH="$WK_ADDITIONS_SDK_PATH"` 把它钉死，所以推导结果不再是唯一依赖。

626 树走 `:607-619` 的「stub-library 形态」分支：断言 `System/Library/PrivateFrameworks` 存在，不创建 `iphoneos16.0` 符号链接。该分支的判据是目录存在，与 SDK 版本无关。

## 4. 补丁的锚点全在树的文件上，64 个补丁在 27.2 下与在 18.5 下表现相同

在干净 626 树上实测。逐个 `git apply --check --unidiff-zero`：57 个通过，7 个不通过。按 `LC_ALL=C sort` 的顺序依次 `git apply --unidiff-zero`：59 个成功，5 个不通过。两种测法差的两个是 `ios16-spi-audit-legacy-coregraphics-symbols.patch`（依赖 allowlist split 先落地）与 `ios18-xpc-registered-port-helper.patch`（依赖同族补丁先落地），顺序应用时它们成功。

按顺序不通过的五个全部是设计上的跳过：

| 补丁 | 626 上的实际形态 | 工作流的处理 |
| --- | --- | --- |
| `ios16-ipc-message-number-translation.patch` | 这是 18.3 形态的文件，626 用 `-626.patch` | `case` 臂按 `patch_family_shape` 判形状，落错文件时报 `TRANSLATION PATCH FOR THE OTHER TREE SHAPE` |
| `ios16-xpc-bootstrap-compat.patch` | 626 的 `XPCServiceMain.mm` 已带 null 保护与三参数入口 | `case` 臂判定该 ref 不需要，打印跳过原因 |
| `ios18-public-sdk-text-extraction-availability.patch` | 626 没有 `WebKitSwift/TextExtraction` 目录 | `ref_has_webkit_swift_text_extraction` 为 0，跳过 |
| `webkit_iOS_16.3.1-worktree-20260412-004539.patch` | tag 专用 dump | `webkit_iOS_16.*)` 臂 |
| `webkit_iOS_16.4.1-worktree-20260411-143740.patch` | tag 专用 dump | 同上 |

顺序应用后没有任何 `REQUIRED PATCH DOES NOT APPLY`。原因是补丁的 hunk 锚在 `Source/` 下的文本行，这个判断与 `xcrun --sdk iphoneos --show-sdk-version` 无关。工作流的 `--check` 失败分支（`:1758-2320`）对未登记的名字走 `UNREGISTERED PATCH DOES NOT APPLY` 并 `exit 1`，所以漏登记的补丁不会悄悄跳过；这条规则也在工具链之外。

复算命令：

```bash
cd /tmp && git init wk626 && cd wk626
git remote add origin https://github.com/WebKit/WebKit.git
git fetch --depth 1 origin 2c78fb2b073dfc40602c0080f4707063b543b8d0
git checkout FETCH_HEAD
for p in $(ls /path/to/worktree/patches/*.patch | LC_ALL=C sort); do
  git apply --check --unidiff-zero "$p" && echo "OK $p" || echo "SKIP $p"
done
git checkout -- . && git clean -fd          # 复原后再测顺序应用
```

## 5. 二十个 `--needs-*` 检查器读的都是树文件，换工具链不改变答案

在干净 626 树上逐个运行，全部返回 0（0 表示确实需要该补丁）。返回值语义由各自的 `--needs-*` 定义：0 需要、3 已满足或树里没有该形态、1 读不到文件。抽样输出：

| 检查器 | 在干净 626 上的输出 |
| --- | --- |
| `check-advanced-privacy-protections-gate.py --needs-gate` | `needed: iOS 16.1 evaluates HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS to 1, expected 0` |
| `check-uikit-scrollbar-color-guard.py --needs-guard` | `line 1083 sends _setHorizontalScrollIndicatorColor: with no respondsToSelector: test` |
| `check-coregraphics-deployment-gates.py --needs-gate` | `HAVE_CGSTYLE_COLORMATRIX_BLUR to 1, expected 0` |
| `check-secure-coding-deployment-gates.py` | `HAVE_WK_SECURE_CODING_NSURLREQUEST to 1, expected 0` |
| `check-allowedspi-legacy-split.py --needs-patch` | `_setUseEnhancedPrivacyMode: sits in the block at li...` |
| `check-liquid-glass-gate.py` | `unguarded HAVE(LIQUID_GLASS) consumer at WebKit/Shared/Cocoa/WebPreferencesDefaultValuesCocoa.mm:200` |
| `check-imageio-hdr-surface-gate.py` | `reachable ImageIO name at WebKit/WebProcess/cocoa/WebProcessCocoa.mm:464` |
| `check-network-session-proxy-configurations.py --needs-guard` | `NEEDS GUARD: applyProxyConfigurationToSessionConfiguration writes proxyConfigurations at lines 2141, 2143 with only 0 be...` |

这些读数全部来自 `Source/WTF/wtf/PlatformHave.h`、`Configurations/AllowedSPI*.toml`、`.mm` 源码文本，没有任何一个读 `xcrun` 的输出或 SDK 里的头文件。因此「换 27.2 会不会让某个 checker 从 0 变成 3」的答案是：只要树的文本不变，答案就不变。

有两个 checker 需要单独说明，因为它们的输入里出现了版本字样：

`scripts/check-pal-swift-include-paths.py` 在 626 上直接 SKIP。依据是 `Source/WebCore/PAL/Configurations/PAL.xcconfig:76` 的 `OTHER_SWIFT_FLAGS` 是无条件赋值（写 `-Xcc -std=c++2b ...`），没有 `$(OTHER_SWIFT_FLAGS_$(WK_PLATFORM_NAME))` 这一层链，脚本的跳过分支在 `:129-135` 判到 `PLATFORM_KEY_CHAIN` 不匹配即退出 0。补丁 `ios18-public-sdk-pal-swift-include-paths.patch` 加的是 `_IOS_BEFORE_17` 键，在 626 上根本不被读取，所以这条门禁对 27.x 完全无感。

`scripts/check-extensionkit-exclusion.py` 的 `--sdk` 由 workflow 传成 `iphoneos$(xcrun --sdk iphoneos --show-sdk-version)`（`:2822`、`:2829`，缺省回退 `18.5`），这是整套工作流里唯一随工具链变化的 `sdk=` 输入。它在 27.2 上仍答 OK：`sdk_matches` 用 `fnmatch.fnmatchcase` 匹配 `iphone*`（`:103-109`），版本相关条件只在 `--excluded-switch` 为空时经 `version_scoped_conditions`（`:159`）参与，而 `BaseExtension.xcconfig` 的键只有 `[sdk=iphone*]`、`[sdk=xr*]`、`[sdk=*simulator]`、`[sdk=macos*]`、`[sdk=appletv*]`、`[sdk=watch*]`，没有 `iphone*17.0*` 这类双星版本区间。实测 `iphoneos27.2`、`iphoneos26.3`、`iphoneos18.5` 三个值，配合开关 `YES` 与空两种状态，六种组合全答 OK。

## 6. `-Werror=unguarded-availability` 的降级只覆盖四个 target 里的三个，而 27.2 SDK 让这个组命中的诊断更多

这条是本报告认定最可能拦住构建的门禁。机制是一条两段事实：

`Configurations/CommonBase.xcconfig:119` 把 `-Werror=unguarded-availability` 放进 `WK_COMMON_WARNING_CFLAGS`，每个 target 的 `Configurations/Base.xcconfig` 用 `#include "../../../Configurations/CommonBase.xcconfig"` 继承它。在 `.tmp626`（`2c78fb2b`）上计数：`Base.xcconfig` 共 23 个，其中 22 个 include 它，21 个再用 `WARNING_CFLAGS = $(inherited) …` 把这一组接下去（`Tools/SwiftBrowser/Configurations/Base.xcconfig` 在 `:24` include 了，但没有接 `WARNING_CFLAGS`；`PerformanceTests/MediaTime/Configurations/Base.xcconfig` 既不 include 也不接）。本节讨论的五处是 `Source/WebKit/Configurations/Base.xcconfig:91`、`Source/WebCore/Configurations/Base.xcconfig:24` 与 `:90`、`Source/WebCore/PAL/Configurations/Base.xcconfig:87`、`Source/WebGPU/Configurations/Base.xcconfig:96`、`Source/ThirdParty/ANGLE/Configurations/Base.xcconfig:61`。

拿到组级降级的只有三处：

- `patches/ios16-webcore-unguarded-availability-downgrade.patch` 只改一个文件，`grep -c "^diff --git"` 得 1，改的是 `Source/WebCore/Configurations/Base.xcconfig`。
- `patches/ios27-angle-unguarded-availability.patch` 往 ANGLE 的 `Base.xcconfig:61` 末尾追加 `-Wno-error=unguarded-availability`。
- `patches/ios27-webgpu-unguarded-availability.patch` 往 `Source/WebGPU/Configurations/Base.xcconfig` 加一行 `OTHER_CFLAGS = $(inherited) -Wno-error=unguarded-availability;`。

两条 `ios27-*` 补丁在 workflow 里没有专属 `case` 臂（`grep -n ios27 .github/workflows/build-webkit.yml` 无命中），只靠循环的通用分支被套上。它们的设计目的正是应对 27.x SDK，这一点在 `docs/ios16-webcore-unguarded-availability-downgrade.md:83` 有实测记录：run `48939417381` 的构建日志里 152 条 `-Wunguarded-availability-new` 警告全部来自 WebGPU（120）与 ANGLE（32）。

`WebKitPlatform` 没有降到。它是 `Source/WebKit/WebKit.xcodeproj` 里的一个 target，与 `WebKit` 共享 `Source/WebKit/Configurations/Base.xcconfig:91`，所以它与 `WebKit`、`TestIPC` 一起处在没有组级降级的区域。`-Wno-error`（不带组名）撤不掉 `-Werror=<group>`，这条规则在 `docs/ios16-webcore-unguarded-availability-downgrade.md:89` 有实测表：`clang -Werror=undef -Wno-error` 仍报错，`clang -Werror=undef -Wno-error=undef` 才降为警告。Build 步骤确实只传了不带组名的 `-Wno-error`（`:3745`、`:3746`），所以它对这三个 target 无效。

工作流自己在两处写明这个缺口。`:3186-3189`：

> The downgrade patch has one diff --git line, for `Source/WebCore/Configurations/Base.xcconfig`, so it covers WebCore alone and leaves WebKitPlatform, WebKit and TestIPC unreached.

`docs/ios16-passkit-deferred-payment-gate.md:95` 记录了同一件事（「那条降级只能覆盖四个目标里的一个」），并指出 run `49144090972` 正是死在 `WebKitPlatform`。

工作流对这条缺口的处理方式是「每个已知命中点各写一条门禁宏补丁」，而不是给三个 target 加降级。已知命中点至少有三个：`ios16-passkit-deferred-payment-gate.patch`（`HAVE_PASSKIT_DEFERRED_PAYMENTS`）、`ios16-avsamplebuffer-video-renderer-gate.patch`（`HAVE_AVSAMPLEBUFFERVIDEORENDERER`）、`ios16-avfoundation-softlink-availability.patch`（两个软链接声明加可用性标注）。这种处理方式的结构性风险是无法穷举：27.x SDK 里只要还有第四个「只在 17.0 之后可用」的类被 `#if PLATFORM(COCOA)` 式的裸宏放进 16.1 编译单元，这三个 target 就会各自再报一次同样的错误。

截止目前，27.2 的实测边界正好落在这条风险区里。同一 626 commit 上，用 `Xcode_27.2.app` 与 `iPhoneOS27.2.sdk` 的三次运行构成一条逐步加深的曲线：

| run | 创建时间 | 调用方提交 | `CompileC` 条数 | 死因 |
| --- | --- | --- | --- | --- |
| `48939417381` | 2026-12-12T06:02:30Z | `a029dc61` | 3743 | WebCore 内的 `WebAVSampleBufferListener.o`，三条 `-Werror,-Wunguarded-availability-new` |
| `49144090972` | 2026-12-13T18:01:07Z | `20fdf299` | 4723 | `WebKitPlatform` 的 `GeneratedWebKitSecureCoding.o`，`PKDeferredPaymentRequest` 两条 error |
| `49226264239` | 2026-12-14T06:20:51Z | `e136b7c4` | 4764 | `WebKit` target 的 Swift 段，三条 `SwiftCompile` 失败 |

三个样本的失败点细节，全部来自各自 `build.log` 的原文行：

- `48939417381` 停在 `WebCore/platform/graphics/avfoundation/WebAVSampleBufferListener.mm:56:17`（`AVSampleBufferVideoRenderer`，iOS 17.0）与同一文件 `:249:37`（`isReadyForDisplay`，iOS 17.4），另加 `WebSampleBufferVideoRendering.h:33:13`（`AVVideoPerformanceMetrics`，iOS 17.4）。失败的 `CompileC` 在 `:134893`，`** BUILD FAILED **` 在 `:134889`。这一处由 `patches/ios16-avsamplebuffer-video-renderer-gate.patch` 与 `patches/ios16-webcore-unguarded-availability-downgrade.patch` 两个补丁共同处理。
- `49144090972` 死在 `WebKitBuild/Release-iphoneos/usr/local/include/pal/cocoa/PassKitSoftLink.h:84:33`，两条 error 在 `:160358` 与 `:160381`，失败命令是 `WebKitPlatform` target 的 `GeneratedWebKitSecureCoding.o`，`** BUILD FAILED **` 在 `:160528`。PAL 的头文件被多个 target 共用，所以它虽然在 PAL 里被报出，实际拦的是 `WebKitPlatform`。这一处由 `patches/ios16-passkit-deferred-payment-gate.patch`（`HAVE_PASSKIT_DEFERRED_PAYMENTS`）处理，落地提交是 `e136b7c..fef84d1`。
- `49226264239` 是深度最远的一次。`build.log:137078` 有一行成功的 `Ld .../WebCore.framework/WebCore normal (in target 'WebCore' from project 'WebCore')`，即 WebCore 已完整编译并链接成二进制。随后 `WebKit` target 的 Swift 段报三条：`Shared/API/APIArray.swift:28:15`（`Array`，iOS 16.4.0，同一文件 `:31:35` 与 `:37:20` 是同族错误）、`Platform/IPC/MessageCheck.swift:71:24`（`IPC.Connection`，iOS 16.4.0）、`UIProcess/API/Swift/WebPage.swift:93:2`（`Observable()`，iOS 17.0）。`:166251-166255` 列出四条失败命令（三条 `SwiftCompile` 加 workspace 行），`** BUILD FAILED **` 在 `:166247`。`:165968` 的 swift-frontend 命令行同时带 `-D ENABLE_SWIFTUI` 与 `-D ENABLE_BACK_FORWARD_LIST_SWIFT`，两个宏在 27.2 SDK 下都解析为 1。

这三条错误与可用性无关，是 Swift 宏开关的覆盖范围问题，由提交 `1ca7bdc`（「Turn off the two Swift feature macros that need iOS 16.4 and 17 at a 16.1 target」）修正：Build 步骤随后改为传 `GCC_PREPROCESSOR_DEFINITIONS='$(inherited) ENABLE_SWIFTUI=0 ENABLE_BACK_FORWARD_LIST_SWIFT=0'`。`1ca7bdc` 不是 `e136b7c4` 的祖先，所以 `49226264239` 仍撞上它。这两个宏只关掉 Swift 表面的一部分。`Source/WebKit` 下共 131 个 `.swift` 文件，按守卫拆分：37 个在 `ENABLE_SWIFTUI` 内，4 个在 `ENABLE_BACK_FORWARD_LIST_SWIFT` 内，2 个文件出现 `ENABLE_IPC_TESTING_SWIFT`（`Shared/IPCTesterReceiver.swift` 独占一处，`Platform/IPC/MessageCheck.swift` 与 `ENABLE_BACK_FORWARD_LIST_SWIFT` 共用一处），剩下 89 个不带这三类守卫、在每种配置下都会编译。重合为 0，37 + 4 + 1 + 89 = 131。

曲线给出的边界是：JSC、WTF、PAL、bmalloc 全部通过，WebCore 编译并链接完成，然后卡在 `WebKit` target 内部。从未出现的是 `Ld .../WebKit.framework/WebKit` 这一行（三个日志里的计数都是 0），因此从未到达的是 `WebKit` framework 的链接、`TestIPC`、`WebGPU`、`ANGLE`、打包与 deb 验证尾部。第 10 节表格里标为「未验证」的那几行，失败原因都在这一段里。

## 7. 打包与验证尾部从未在任何 626 运行上到达过

`:3904-4057` 这段在 626 上没有任何一次运行的读数，其内部只有 `check-ios-deployment-gates.sh` 一处依赖 Xcode 工具链。

`:3907-3909`：

```bash
brew install ldid dpkg || true
command -v ldid
command -v dpkg-deb
```

前一行允许失败，后两行不允许，缺任一即失败。这两个工具与 Xcode 版本无关，属于「装不上就失败」的形态。

`:3926` 调用 `zsh scripts/package-webkit-device-deb.sh --product ... --rootless --output ...`，`:3952` 再用 `--verify-deb "$DEB" --rootless` 复验。`--verify-deb` 分支在 `scripts/package-webkit-device-deb.sh:1132-1171`：先用 `dpkg-deb -x` 解包，再用 `DETECTED_PREFIX`（`:1150`）核对包前缀与 `--rootless` 是否一致，不一致就 `exit 1`；然后跑内嵌的 `macho-load-paths.py verify`，任一镜像仍指向系统路径就失败。拒绝消息的格式在 `:884` 的 `%s still names the system path %s`，`:4020-4030` 的阴性对照正是拿这条字符串做断言。

`:3953` 调用 `zsh scripts/check-ios-deployment-gates.sh --deb "$DEB" --require-webkit-layout --require-xpc-main-run-loop --arch arm64e --max-minos 16.1`。这个脚本对 Xcode 只有一个依赖：`find_objdump`（`:185-199`）用 `xcrun --find llvm-objdump` 找 CLI 自带的 llvm-objdump，回退到 PATH 里的同名工具，两者都没有才报错。它读的是 deb 里的二进制，minos 比较在 `:392`，平台判定在 `:390`，`--require-xpc-main-run-loop` 要求每个架构切片导入 `_CFRunLoopRun` 而不是 `_dispatch_main`（`:286-294`、`:539`）。27.2 的 llvm-objdump 是否仍支持这里用到的 `--macho --non-verbose --arch all --private-headers` 组合未验证，这是这条链上唯一的工具链问题。

`:3999-4007` 跑 `check-ios16-swift-feature-exclusions.py` 与它的测试，读 `GCC_PREPROCESSOR_DEFINITIONS` 那三行赋值（`:3744`），与工具链无关。`:4032` 跑 `write-webkit-build-info.py` 生成 provenance，脚本全文 33 行，只拼 `WEBKIT_REF`、`WEBKIT_COMMIT`、`GITHUB_SHA`、`APPLY_PATCH` 这几个环境变量与两个 digest，`:4034` 用 `cmp -s` 与 `:3931` 生成的那份逐字节比较。

`:4040-4048` 上传 deb，`if-no-files-found: error`。

## 8. `Probe actool` 硬编码了 18.5，且失败不中断

`:3507-3532` 的 actool 探针带 `--minimum-deployment-target 18.5`（`:3529`）。这个字面量不随 `WK_BUILD_DEPLOYMENT_TARGET` 变化，在 27.2 下仍是 18.5。它 `continue-on-error: true`，所以探针失败不拦构建，只是日志里少一段读数。同样的 18.5 硬编码还出现在 Build 步骤的注释里（`:3570` 附近），那些注释描述的是 18.5 SDK 下的行为，与 27.2 的实际情况可能不符，但不参与判定。

## 9. Xcode 版本下界由工作流在 `Build` 之前比较，`Inspect build output` 的读数不参与判定

这两处的答案不同：选中的 Xcode 与树声明的下界由工作流在 `Build` 之前比较，见 9.1；9.2 的 `Inspect build output` 是诊断步骤，`continue-on-error: true` 让它连阳性结果都不拦构建。

### 9.1 选中的 Xcode 与树声明的下界由 `Refuse a dispatch whose Xcode is older than the fetched tree requires` 比较

626 树的 `Tools/Scripts/webkitdirs.pm:2430` 判断 `v$xcodeVersion lt v26.2`，命中时 `:2431-2435` 打印五行提示，`checkRequiredSystemConfig` 在 `:2438` 直接返回，既没有 `die` 也没有非零退出。`Tools/Scripts/build-webkit:53` 调用它之后继续往下走。

工作流 `xcode` 输入的缺省值是 `Xcode_16.4`（`.github/workflows/build-webkit.yml:29-32`），所以一次不带 `xcode` 输入的手动触发会静默选中一个被树判为过旧的工具链。`Select Xcode`（`:102-107`）只装配这一个值，不读树的 `webkitdirs.pm`，也不比较版本。补上这一环的是 `Refuse a dispatch whose Xcode is older than the fetched tree requires`（`:428`）：它排在 `Fetch WebKit source` 之后、`Refuse a build whose Swift driver rejects a flag the tree sets` 之前，用 `scripts/check-xcode-meets-tree-floor.sh` 读出选中工具的 `xcodebuild -version`，再按 `Tools/Scripts/webkitdirs.pm` 里 `v$xcodeVersion` 与树声明的下界逐段比较，低于下界时以退出码 1 拦下这次触发。

后果是失败点被推到 Build 内部。两次实测都在 2026-12-14T20:34 触发，调用方提交 `ab664488`：

| run | `Select Xcode` | Build 失败 | Build 时长 |
| --- | --- | --- | --- |
| `49386402332` | success，20:44:35 | 21:53:04 | 44m32s |
| `49386428831` | success，20:44:43 | 22:12:38 | 65m04s |

两次的 `build.log` 都是以同一条 `error: Driver threw unknown argument: '-strict-memory-safety' without emitting errors. (in target 'JavaScriptCore' from project 'JavaScriptCore')` 结束，`CompileC` 都停在 3450 条；差别只在跑完的时间。

`49386402332` 的 `build.log:24089` 显示这条参数来自 `WK_SWIFT_MEMORY_SAFETY_FLAGS=-strict-memory-safety -enable-experimental-feature Lifetimes ...`，`:23739` 显示它被拼进 `OTHER_SWIFT_FLAGS`。这个参数从 Swift 6.2 起才存在（`swiftlang/swift` 的 `release/6.2` 分支 `include/swift/Option/Options.td:1017` 定义它，`release/6.1` 的同名文件零命中），Xcode 16.4 的 Swift 6.1 driver 在解析自身参数时就退出，不产生任何诊断。同一份日志的 `:119030` 是 `** BUILD FAILED **`，`CompileC` 只到 3450 条。这个失败与可用性警告无关，与 27.2 也无关，是「缺省输入配 626 树」这个组合本身的失败。

补这条缺口的步骤是 `Refuse a build whose Swift driver rejects a flag the tree sets`（`:452`，提交 `e94cfa7`），它已经合入 main，位置就在 `Fetch WebKit source` 之后、`Refuse a dispatch whose Xcode is older than the fetched tree requires`（`:428`）之后。`:468` 调 `scripts/check-swift-driver-accepts-tree-flags.sh`，该脚本读树里 `Configurations/CommonBase.xcconfig` 的 `WK_SWIFT_MEMORY_SAFETY_FLAGS`，逐个参数问选中的 `swiftc` 是否接受，树里没有这个 xcconfig 或没有这条赋值时打印 SKIP。

探针编译时同时带 `-sdk <path>` 与 `-target arm64-apple-ios<version>`，两者缺一不可：`swiftlang/swift` 的 `lib/Frontend/CompilerInvocation.cpp` 在构造函数 `:59` 把 triple 设成 `llvm::sys::getDefaultTargetTriple()`，只有 `-target` 覆盖它（`:1745`，在 `:1864` 应用），而 `-sdk` 只落到 `setSDKPath`（`:2779`），改的是搜索路径。所以只给 `-sdk` 的探针仍按宿主 triple 编译、仍找不到标准库，回答的是一个没人问的问题。SDK 取值来自 `xcrun --sdk iphoneos --show-sdk-path` 或 `--sdk`；triple 的版本从 SDK 目录名读出（`iPhoneOS26.2.sdk` 得 `arm64-apple-ios26.2`），脚本里不写版本字面量，换一个 SDK 就换一个答案。这些取值都在 SKIP 判定之后才解析，所以没有这条赋值的树既不解析 SDK 与 triple，也不问 driver。SDK 解析不出来时脚本以退出码 1 结束，报错里点名试过的命令并提示传 `--sdk`；目录名读不出 iPhoneOS 版本时同样退出 1；两种情况都不指责任何参数。

每个参数之前先跑一次不带任何树参数的基线：`swiftc -target <triple> -sdk <path> -typecheck <probe>`。基线失败时脚本以退出码 1 结束，报错说明探针本身在该 driver、该 triple 与该 SDK 下不能通过类型检查、打出完整基线命令、逐行引用它的输出，既不测试任何参数也不产生逐参数的拒绝。这个分支来自 run `49471934664`：那次探针 `-sdk` 与 `-target` 都没带，`swiftc` 取宿主目标 `arm64-apple-macosx27.0.0`，每跑一个参数都打同一行 `<unknown>:0: error: unable to load standard library for target 'arm64-apple-macosx27.0.0'` 并以非零退出，四个参数于是全被读成拒绝，而没有一行提到参数。只补 `-sdk` 会逐字复现这次运行，所以 triple 由脚本自己算出来。

### 9.2 `Inspect build output` 的两半：读链接命令行的一半证明范围很窄，`otool` 一半读产物

`:3882-3954` 的 `Inspect build output` 是 `if: always()`（`:3883`）加 `continue-on-error: true`（`:3884`），它的任何失败都不拦构建。它有两半：一半读 `diagnostics/build.log` 里的链接命令行，另一半用 `otool -l` 找 `LC_DYLD_ENVIRONMENT`。

读链接命令行的那一半是现在的形态。`:3890` 先打标题 `=== link commands carrying -Xlinker -dyld_env`，`:3891` 把 `$GITHUB_WORKSPACE/diagnostics/build.log` 赋给 `build_log`。`:3903-3919` 是一段 awk：逐行匹配 `-Xlinker -dyld_env`，把 `-o` 后面的 token 当产物、把 `-dyld_env -Xlinker` 后面的 token 当取值，打印成 `DYLD_ENV LINK: <product> <- <value>`（`:3941`）。xcodebuild 把路径里的空格转义成 `\ `，所以 `:3907` 先把转义换成一个 U+0001 哨兵再分词，`:3916-3917` 再换回空格，带空格的产物或取值不会在反斜杠处截断。`:3927-3932` 是这一半的自检：它把一条同时带空格产物和空格取值的固定行喂给同一个函数（`:3922-3924`），对不上就以 `::error::` 退出 1；`scripts/` 下没有任何套件执行 `run:` 块，所以这段自检是这种块唯一的自动化测试。

`:3934-3945` 读 `$build_log`，四种情形各有一句输出：文件不存在打 `no diagnostics/build.log to read; the link command lines were not captured`（`:3935`），存在但为零字节打 `diagnostics/build.log is present but empty; the build wrote nothing to it`（`:3937`），有内容但没有匹配行打 `no Ld command line carries -Xlinker -dyld_env`（`:3943`），有匹配行则每条一行 `DYLD_ENV LINK: …`。

它证明的范围很窄，与 README.md 的 `Inspect build output` 那条（`README.md:796-815`）一致：它证明的是哪些产物的链接命令行上带着这个 flag、带的是什么取值。它不证明这个 flag 到达了任何 `.xpc`：在打出 `.xpc` 链接之前就停下的运行，日志里没有那条命令行。它也不证明运行期效果，那只有 `otool -l` 那一半读回的产物能说明。取值必须随产物一起打印，因为树自己在 `jsc` 和 `mya` 上设了这个 flag（`DYLD_FRAMEWORK_PATH=@executable_path/../../../..`），只看产物分不出它和补丁放进 `OTHER_LDFLAGS` 的那个。

`otool` 那一半没变（`:3946-3953`）。它扫 `Release-iphoneos` 下的 `.xpc` 二进制，命中就打 `DYLD_ENV FOUND` 并跟三行加载命令；这段与换掉 LinkFileList 之前的同一段逐字节相同。run `47389090388`（18.3.1，success）打印 13 次。这 13 条不是缺陷：`docs/dopamine-basebin-webkit-override.md:340` 写明五个 WebKit `.xpc` 的 `LC_DYLD_ENVIRONMENT` 里有一条 library 路径，来自 `patches/ios18-public-sdk-xpc-main.patch` 的 `WK_ROOTLESS_FRAMEWORKS_LDFLAGS_YES`，是链接期常量，按设计存在。

第一半原来的形态是错的，已经删掉。`8e7f387`（`Read the link command lines instead of LinkFileLists in Inspect build output`）把它换成了上面的读日志形态，该提交是 main 的祖先，所以这一步里不再有 `find`，也不再读任何 `.LinkFileList`，`no LinkFileList mentions dyld_env` 这条字符串在整个工作流里已经不存在，`.LinkFileList` 这个词只留在两处注释里（`:3894-3895` 说明它答不了这个问题，`:3975` 说明这些文件住在 `*.build` 下）。删掉的原因有两条，彼此独立：

- 根目录错。旧形态的 `find WebKit/WebKitBuild/Release-iphoneos -name '*.LinkFileList'` 在 `Release-iphoneos` 下找，而 xcodebuild 写出的 `.LinkFileList` 全部在 `*.build/Release-iphoneos/*.build` 下。`49226264239` 的 `build.log` 里有 97 条互不相同的绝对路径，全部落在 `*.build/` 下，直接落在 `Release-iphoneos` 下的为 0 条；`49144090972` 同样是 97 条，`49386428831` 是 93 条，后两份也全部在 `*.build/` 下。计数规则：xcodebuild 把路径里的空格转义成 `\ `（例如 `ANGLE\ (dynamic).build`），必须先还原转义再按完整绝对路径去重；在 `\ ` 处截断的模式会漏掉 17 / 17 / 14 条含空格的路径，得出 80 / 80 / 79。
- 文件类型错。`.LinkFileList` 装的是目标文件路径，不是链接器参数，即便根目录正确也不会出现 `dyld_env` 这个词。

`Prune build intermediates`（`:3956`）的注释在 `:3965-3979` 记下了这次替换。它先说明 `Inspect` 读的日志在 `diagnostics/` 下、不在 `WebKitBuild` 里，所以这一步的 `rm -rf` 删不掉它读的东西；接着写明 `The LinkFileLists it no longer reads` 都住在这里，并按还原转义、按完整绝对路径去重的口径给出三个读数：`49226264239` 的 `build.log` 有 97 条，`49144090972` 有 97 条，`49386428831`（`Xcode_16.4` 那次）有 93 条，全部在 `*.build/Release-iphoneos/*.build` 下，没有一条直接落在 `Release-iphoneos` 下。注释里给出的就是这三个读数。

所以这一步不构成 27.2 的风险，也不构成任何工具链的风险。它读的是 `diagnostics/build.log` 和产物本身，两者都与 Xcode 版本无关；`continue-on-error: true` 意味着它连阳性结果都不拦构建，只留下可读的读数。

## 10. 剩下的门禁按「读什么」分类，只有一类受工具链影响

工作流其余步骤的判定输入可以按三类归纳，工具链只影响其中第三类。

读仓库文本的门禁：`Run every checker test suite`（`:109-189`，跑 `scripts/test-*.py`）、`Refuse a package that names a private address or a credential`（`:437`，`packaging/scan-secrets.py packaging pages scripts docs`）、`Refuse a document that cites a file this repository does not hold`（`:3404-3422`）、`Resolve every workflow line the documents and the patches cite`（`:3425-3453`）、`Refuse a workflow expression that names a context its key does not allow`（`:3456`）、`Check that pages/detectors.js still answers every probe`（`:3496`）。这一类在 27.2 上没有任何变化，run `49403564801` 的步骤 `Run every checker test suite before the build starts` 已在该 runner 上返回 success。

读拉取的树的门禁：`Fetch WebKit source`（`:357-426`）要求 `webkit_commit` 是 40 位小写 sha（`:391-394`）；`Refuse a build that would ship XPC services iOS never selects`（`:439-488`）读三个 `PRODUCT_BUNDLE_IDENTIFIER[sdk=iphone*]` 行；20 个 `--needs-*` 预检与 `Apply worktree patch` 的补丁循环（`:720-2669`）；各独立的 `check-*` 步骤（`:2671-3402`）。这一类与工具链无关。

随工具链变化的门禁，全部列出：

| 步骤或构造 | 位置 | 27.2 下的变化 | 状态 |
| --- | --- | --- | --- |
| `Select Xcode` | `:102-107` | 装配 27.2 并读 SDK 版本 | run `49403564801` 已 success |
| `Free runner disk` | `:281-295` | 删掉六个平台，保留 Simulator | 已 success |
| `WK_CCACHE_KEY` 含 `inputs.xcode`（`Restore ccache` 与 `Save ccache` 使用它） | `:81` | 缓存键随之不同，只影响命中率 | 已 success |
| `Provide the macOS SDK the additions tree names` | `:627-650` | 钉住的 `MacOSX27.0.sdk` 不存在，走扫描加覆盖分支 | run `49403564801` 已 success，见第 2 节 |
| `Check the ExtensionKit exclusion` | `:2809-2831` | `sdk=iphoneos27.2` | 已验证答 OK，见第 5 节 |
| 补丁循环里的 `-Werror=unguarded-availability` | `:3186-3189` | 27.2 SDK 让该组命中的诊断变多，三个 target 无降级 | 三次实测均在 target 内命中，见第 6 节 |
| `Build` | `:3534-3774` | 全量编译 27.2 SDK | 三次实测都失败，边界见第 6 节 |
| `Assert iOS 16.1 deployment gates` | `:3776-3785` | 读构建产物的 minos 与架构 | 未验证 |
| 打包与验证尾部 | `:3904-4057` | llvm-objdump 的选项兼容性 | 未验证，见第 7 节 |

另一个构造不随工具链变化、也不构成风险，因为它不参与判定：`Inspect build output` 的两半都是诊断，`continue-on-error: true` 让它们连阳性结果都不拦构建。它读的 `diagnostics/build.log` 与产物本身和 Xcode 版本无关，见第 9.2 节。选中的 Xcode 与树声明的下界已由 `Refuse a dispatch whose Xcode is older than the fetched tree requires` 在 Build 之前比较，见第 9.1 节。

## 11. 尚未证实的门禁，以及各自的证明方式

两条未验证项，都无法从仓库内任何文件推出，只能由一次在 27.2 上走到对应步骤的运行给出读数。

第一，`WebKit` target 的链接与其后所有 target 在 27.2 上是否还会撞上 `-Wunguarded-availability-new`。第 6 节的三次运行已经证明：`WebCore` 能完整链接（`49226264239` 的 `build.log:137078`），`WebKitPlatform` 会因 PAL 头文件报错（`49144090972`），`WebKit` 的 Swift 段会因宏未关闭而报错（`49226264239`）。未到达的是 `Ld .../WebKit.framework/WebKit` 这一行之后的全部内容：`WebKit` framework 链接、`TestIPC`、`WebGPU`、`ANGLE`。证明方式：一次在 27.2 上让 `CompileC` 条数明显超过 4764、且 `build.log` 里出现 `Ld .../WebKit.framework/WebKit normal` 的运行。替代的局部证明：在 27.2 上单独跑 `xcodebuild -target WebKit`，看 Swift 段之外是否还有可用性诊断。

第二，打包与验证尾部的 `ldid` 与 `dpkg-deb` 是否装得上、`package-webkit-device-deb.sh --verify-deb` 与 `check-ios-deployment-gates.sh --deb` 在 27.2 的 llvm-objdump 上是否工作。证明方式：一次走到 `Install packaging tools` 的运行，且 `Verify the packaged deb and its source` 步骤返回 success。这一整段在任何 626 运行上都没有到达过，与工具链无关，只是尚未被执行。

列为已验证的部分：`Select Xcode` 到 `Provide the macOS SDK the additions tree names` 的步骤在 run `49403564801` 的 27.2 runner 上全部 success，其中 `Run every checker test suite before the build starts` 覆盖了全部 `scripts/test-*.py`；`check-extensionkit-exclusion.py` 的三种 `--sdk` 值实测；64 个补丁的逐条与顺序应用实测；20 个 `--needs-*` 检查器在干净 626 树上的返回值实测。

## 附：本文引用的实测来源

补丁与检查器的读数来自本机在一个深度 1 的 626 检出上实跑，命令写在第四节。工具链的读数取自四组运行：run `47749672477`（`Xcode_27.2` 产出 minos=16.1）；run `48939417381`、`49144090972`、`49226264239`（`Xcode_27.2` 与 `iPhoneOS27.2.sdk` 编译 626 树，失败点依次向后推进）；run `49386402332` 与 `49386428831`（缺省 `Xcode_16.4` 构建 626 树，`Build` 死在 Swift driver 不认识的参数上）；run `47389090388`（18.3.1 上 `Inspect build output` 的 `otool` 输出）。工作流自身的步骤状态取自 run `49403564801`。
