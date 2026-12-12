# 626 树把 WebCore 的 unguarded-availability 升级成错误，以及只给它一个工程降级的补丁

`patches/ios16-webcore-unguarded-availability-downgrade.patch` 在 `Source/WebCore/Configurations/Base.xcconfig:90` 的 `WARNING_CFLAGS` 末尾追加 `-Wno-error=unguarded-availability`，把 626 树从仓库根配置继承到 WebCore 工程的那个警告组降回警告。本文记录这条补丁要解决的行为差异、判据、以及工作流按什么条件跳过它。

行号取自两棵未打补丁的检出：`/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）。构建读数取自 run `47167532813`（18.3.1 树，`BUILD SUCCEEDED`）与 run `48939417381`（626 树，`BUILD FAILED`）的 `build-diagnostics` 工件，两者都在 `WebKitPlayground` 仓库的 Actions 页面上。

## 1. 补丁只改一行，落点是 WebCore 工程自己的 flag 列表

补丁全文 6 行：一个 `diff --git`、一对 `---`/`+++`、一个零上下文 hunk 头 `@@ -90,1 +90,1 @@`，以及被替换与被写入的两行。原文只改一个文件一个 hunk。

626 树 `Source/WebCore/Configurations/Base.xcconfig:90` 的结尾是：

```
... -Wno-unknown-warning-option -Wliteral-conversion -Wno-profile-instr-out-of-date -Wno-profile-instr-unprofiled -Wno-backend-plugin -Wunsafe-buffer-usage;
```

补丁在分号前插入 ` -Wno-error=unguarded-availability`，写成 `-Wunsafe-buffer-usage -Wno-error=unguarded-availability;` 后接一段中文行内注释（`//` 之后到行尾）。这一行位于 `$(inherited)` 展开之后，所以它在 xcconfig 层就排在被继承的组级 `-Werror=unguarded-availability` 之后；第 4 节给出 clang 对这两种顺序的实测。

## 2. 626 把该组作为错误交给每个 target，18.3.1 不设这个组

差别在仓库根的 `Configurations/CommonBase.xcconfig`：

| 树 | `WK_COMMON_WARNING_CFLAGS` 所在行 | 含 `-Werror=unguarded-availability` | 汇总进 `WARNING_CFLAGS` 的行 |
| --- | --- | --- | --- |
| 626 树 | `:119` | 是 | `:120` |
| 18.3.1 树 | `:62` | 否（`grep -c 'unguarded-availability'` 得 0） | `:63` |

626 树 `:119` 与 `:120` 原文：

```
WK_COMMON_WARNING_CFLAGS = -Wall -Wc99-designator ... -Wunused-but-set-variable -Wvla -Werror=unguarded-availability -Wthread-safety;
WARNING_CFLAGS = $(inherited) $(WK_COMMON_WARNING_CFLAGS) $(WK_SANITIZER_WARNING_CFLAGS);
```

18.3.1 树 `:62` 比 626 少四个选项：`-Wpointer-to-int-cast`、`-Wunused-but-set-variable`、`-Werror=unguarded-availability`、`-Wthread-safety`。其中只有 `-Werror=unguarded-availability` 会把这批诊断升级成错误，另外三项与本文无关。两棵树各工程都在 `Configurations/Base.xcconfig` 里 `#include` 这个文件，所以这一组错误对每个继承它的 target 都成立。

## 3. 18.3.1 收到同一批诊断却构建成功

run `47167532813` 用 18.3.1 树、`Xcode_16.4.app` 配 `iPhoneOS18.5.sdk`、`IPHONEOS_DEPLOYMENT_TARGET=16.1`、`ARCHS=arm64e`，日志 302837 行，`BUILD SUCCEEDED` 出现 2 次，末段是 `WebKit is now built (4h:12m:35s)`。同一份日志里带 `-Wunguarded-availability-new` 的 `warning:` 行有 2839 条，`error:` 0 条。

按诊断文本里的可用版本拆开：

| 可用版本 | 条数 |
| --- | --- |
| iOS 17.4 | 2406 |
| iOS 17.0 | 305 |
| iOS 16.4 | 70 |
| iOS 18.0 | 58 |

按告警位置去重，把日志里 `../../WebKitBuild/Release-iphoneos/` 与 `../../../WebKitBuild/Release-iphoneos/` 两种前缀归一后是 114 个 `文件:行` 站点（不归一时 118 对，多出的 4 对是同一行经两条相对路径各报一次）。按 target 归属，target `WebCore` 收 1293 条、`WebCoreTestSupport`（同属 WebCore 工程）收 100 条、PAL 工程的 target `PAL` 收 14 条，其余分布在 JavaScriptCore、WebKit、WebKitLegacy、ANGLE、WebGPU 与各测试 target。

复算：

```bash
L=/path/to/run47167532813/build.log
grep -c 'Wunguarded-availability-new' "$L"                        # 2839
grep -c ' warning: .*Wunguarded-availability-new' "$L"            # 2839
grep -c ' error: .*Wunguarded-availability-new' "$L"              # 0
grep -c 'BUILD SUCCEEDED' "$L"                                    # 2
```

`-Wunguarded-availability-new` 只是警告名的一部分：clang 在把该组升级成错误时写 `[-Werror,-Wunguarded-availability-new]`，所以 `grep -c 'Wunguarded-availability-new'` 会把 `error:` 行一并计入。上面第二条用 ` warning: ` 限定成警告，第四条同理对 626 日志用 ` error: `。

## 4. 626 的 WebCore 编译行只有组级错误和裸 `-Wno-error`

run `48939417381` 的 `build.log` 共 134895 行，`WebAVSampleBufferListener.o` 的 `CompileC` 在 `:134713`，命令行的实际内容在 `:134715`，共 184 个词。按下标数（第 0 个是 `/Users/runner/.../Tools/ccache/ccache-clang`，第 1 个是 `-x`），相关参数位置是：

| 参数 | 位置（1-based） |
| --- | --- |
| `-Werror=unguarded-availability` | 131 |
| 不带组名的 `-Wno-error` | 162 |
| 不带组名的 `-Wno-error` | 169 |

同一份日志里另外两个 target 的编译行对照（取各自的 `CompileC` 行之后第二行）：

| target | `CompileC` 行 | 组级 `-Werror` | 组级 `-Wno-error` | 裸 `-Wno-error` |
| --- | --- | --- | --- | --- |
| WebCore | 134713 | 131 | 无 | 162、169 |
| PAL | 127160 | 112 | 无 | 143、150 |
| WebGPU | 111300 | 116 | 146 | 147、152 |
| ANGLE | 86434 | 120 | 131 | 137、142 |

WebGPU 与 ANGLE 的组级 `-Wno-error` 来自 `patches/ios27-webgpu-unguarded-availability.patch` 与 `patches/ios27-angle-unguarded-availability.patch`，作业日志里两条都记了 `APPLIED`；WebCore 与 PAL 没有对应的降级。该 run 里 `-Wunguarded-availability-new` 共 155 次，其中 `warning:` 152 条、`error:` 3 条，152 条全部来自 WebGPU（120）与 ANGLE（32），WebCore 与 PAL 两条编译行因为组级错误在第一个诊断处就终止，只剩 `error:` 那三条。

三条错误都在 target WebCore 的同一个编译单元里，位置分别是 `WebSampleBufferVideoRendering.h:33:13`（`AVVideoPerformanceMetrics`，17.4）、`WebAVSampleBufferListener.mm:56:17`（`AVSampleBufferVideoRenderer`，17.0）与 `:249:37`（`isReadyForDisplay`，17.4），随后 `BUILD FAILED` 出现在 `:134889`。这三处由 `patches/ios16-avsamplebuffer-video-renderer-gate.patch` 处理；本补丁处理的是同一个 target 里其后才会编到的那批单元。

## 5. 降级必须写组名，写裸 `-Wno-error` 无效

工作流的构建步骤给 `OTHER_CFLAGS` 与 `OTHER_CPLUSPLUSFLAGS` 传了裸 `-Wno-error`（`.github/workflows/build-webkit.yml:1847`、`:1848`），626 的 WebCore 编译行也带着两个裸 `-Wno-error`（162、169），诊断照样是错误。原因是 clang 的两条规则：`-Werror=<group>` 只被同组的 `-Wno-error=<group>` 撤销；裸 `-Wno-error` 清除的是全局 `-Werror` 状态，撤不掉按组设定的错误。

本机用 clang 23.1.7（`/usr/lib/llvm-23/bin/clang`）在 `.tmp/m74-clang/t.m` 上实测，源文件只有两行：

```objc
__attribute__((availability(ios,introduced=17.4))) @interface Gated @end
void f(void) { (void)[Gated class]; }
```

| 命令 | 结果 |
| --- | --- |
| `clang -target arm64e-apple-ios16.1 -fsyntax-only -Werror=unguarded-availability-new t.m` | rc=1，`error: 'Gated' is only available on iOS 17.4 or newer` |
| 上一条再加 `-Wno-error` | rc=1，仍是 error |
| 上一条再加 `-Wno-error=unguarded-availability-new` | rc=0，诊断降为 warning |
| `-Wno-error=unguarded-availability` `-Werror=unguarded-availability`（组名不带 `-new`，降级在前） | rc=1，error |
| `-Werror=unguarded-availability` `-Wno-error` `-Wno-error=unguarded-availability`（补丁生效后 626 的顺序） | rc=0，warning |

最后两行说明两件事：组名写 `unguarded-availability` 就能覆盖它旗下的 `unguarded-availability-new`，与 Apple 在 `ios27-*` 两条补丁里的写法一致；顺序决定结果，撤销标志必须排在组级 `-Werror` 之后。626 树 `Base.xcconfig:90` 在 `$(inherited)` 之后追加，所以补丁落点天然满足顺序要求。

## 6. 补丁覆盖八行诊断，其中四行由 WebCore 工程自己编译

18.3.1 日志里下列站点是 WebCore 与 PAL 两个工程共有的同一批诊断：七个文件、八行。日志里的行号是 18.3.1 树的，626 树的对应行号单列一栏：

| 站点（18.3.1 树行号 → 626 树行号） | 名称 | 可用版本 | 自哪个工程编入 | 本补丁生效 |
| --- | --- | --- | --- | --- |
| `PAL/pal/cocoa/CoreMLSoftLink.h:32:33` → `:35` | `MLCPUComputeDevice` | 17.0 | PAL 项目 | 否 |
| `PAL/pal/cocoa/CoreMLSoftLink.h:33:33` → `:36` | `MLGPUComputeDevice` | 17.0 | PAL 项目 | 否 |
| `PAL/pal/cocoa/PassKitSoftLink.h:81:33` → `:84` | `PKDeferredPaymentRequest` | 16.4 | PAL 项目 | 否 |
| `PAL/pal/spi/cocoa/AVFoundationSPI.h:257:4` → `:267` | `AVExternalContentProtectionStatus` | 17.4 | PAL 项目 | 否 |
| `platform/graphics/avfoundation/objc/CDMInstanceFairPlayStreamingAVFObjC.mm:1637:72` → `:1662` | `AVExternalContentProtectionStatus` | 17.4 | WebCore 项目 | 是 |
| `platform/graphics/cg/GradientRendererCG.cpp:693:13` → `:266` | `CGContextDrawConicGradient` | 17.0 | WebCore 项目 | 是 |
| `platform/graphics/cocoa/IOSurface.mm:620:19` → `:923` | `IOSurfaceSetOwnershipIdentity` | 17.4 | WebCore 项目 | 是 |
| `platform/graphics/cocoa/VideoMediaSampleRenderer.mm:59:49` → `:156` | `AVSampleBufferVideoRenderer` | 17.0 | WebCore 项目 | 是 |

两棵树的这几个文件内容不同，行号只在本节这种「同一条诊断落在哪一行」的对照里有意义；判据不读行号，只读文件名与 `:90` 那一行的内容。

PAL 是独立工程：`Source/WebCore/PAL/Configurations/Base.xcconfig:24` 自己 `#include "../../../../Configurations/CommonBase.xcconfig"`，然后 `:87` 另起一个 `WARNING_CFLAGS` 赋值，该行同样以 `$(inherited)` 开头、同样以 `-Wunsafe-buffer-usage;` 结尾，但不含任何 `unguarded-availability` 项。所以 WebCore 工程里追加的降级不带进 PAL 工程，PAL 编译的四个软链接站点仍按组级错误处理。

补丁注释与 `ios27-*` 两条补丁都写明这条补丁只作用于 WebCore 工程。PAL 侧若要降级，需要在 `Source/WebCore/PAL/Configurations/Base.xcconfig:87` 另加一条，本补丁不含该改动。

## 7. 判据：从树读两个文件，626 答 1，18.3.1 答 0

工作流在 `.github/workflows/build-webkit.yml:632` 初始化 `ref_needs_webcore_unguarded_availability_downgrade=0`，在 `:932-937` 计算它。判据三条同时成立才置 1：

1. `Configurations/CommonBase.xcconfig` 含 `-Werror=unguarded-availability`；
2. `Source/WebCore/Configurations/Base.xcconfig` 第 90 行含 `-Wunsafe-buffer-usage`；
3. 同一行不含 `-Wno-error=unguarded-availability`。

第二条与第三条一起确认补丁的锚点行确实是 626 的形状且尚未打补丁。18.3.1 树的第 90 行带 `-Wthread-safety` 而不带 `-Wunsafe-buffer-usage`，第一条也不成立，两条独立地给出 0，所以一个 tag 与一个 sha 对同一棵树给出同一答案。已经打过补丁的树同样答 0：第三条不再成立，补丁没有可追加的内容。

复算（判据里的路径以 `WebKit/` 为根，对应工作流里检出的布局）：

```bash
ref_needs_webcore_unguarded_availability_downgrade=0
if [ -f WebKit/Configurations/CommonBase.xcconfig ] && \
    grep -qF -- '-Werror=unguarded-availability' WebKit/Configurations/CommonBase.xcconfig 2>/dev/null && \
    sed -n '90p' WebKit/Source/WebCore/Configurations/Base.xcconfig 2>/dev/null | grep -qF -- '-Wunsafe-buffer-usage' && \
    ! sed -n '90p' WebKit/Source/WebCore/Configurations/Base.xcconfig 2>/dev/null | grep -qF -- '-Wno-error=unguarded-availability'; then
  ref_needs_webcore_unguarded_availability_downgrade=1
fi
echo "$ref_needs_webcore_unguarded_availability_downgrade"
```

把两棵树分别挂成本目录下的 `WebKit/` 后运行，读数是 626 树 `1`、18.3.1 树 `0`。在 626 树的副本上先做与补丁相同的追加再跑，读数是 `0`。

## 8. 应用与跳过

补丁用工作流的同一条命令验证（零上下文，必须带 `--unidiff-zero`）：

```bash
P=<仓库根>/patches/ios16-webcore-unguarded-availability-downgrade.patch
cd /home/real186/project/ipad-pro-m2/.tmp626 && git apply --check --unidiff-zero "$P"; echo "626 rc=$?"
cd /home/real186/project/ipad-pro-m2/.tmp183/wk183 && git apply --check --unidiff-zero "$P"; echo "183 rc=$?"
```

读数是 `626 rc=0`、`183 rc=1`；18.3.1 树的失败点是 `Source/WebCore/Configurations/Base.xcconfig:90` 与 hunk 内容不符。两棵树执行后 `git status --porcelain | wc -l` 都是 0，`--check` 不落盘。

工作流的 `case` 臂在 `.github/workflows/build-webkit.yml:1183-1199`，位置紧接 `ios16-avsamplebuffer-video-renderer-gate.patch` 的臂之后、`ios16-network-session-proxy-configurations-guard.patch` 的臂之前，因此也早于兜底的 `*`。语义是：`git apply --check` 失败才进入该臂；标志为 1 时打印 `REQUIRED PATCH DOES NOT APPLY: $p` 并 `exit 1`，标志为 0 时打印 `<ref> does not promote -Wunguarded-availability to an error in WebCore: $p` 并跳过。`--check` 成功时补丁直接应用，不经过这个臂。

回显在 `:984`，与其余 `ref_*` 标志的回显放在一起，运行日志里能读到该 ref 的答案。

## 9. README 与索引

`README.md:354` 的文件数从 40 改成 41（39 张增量补丁加 2 份 worktree dump），`:358` 的 `ios16-*` 从 17 改成 18，`:376` 在 `ios16-vector-data-private-callers` 之后按字母序插入本补丁的一行。

`docs/` 索引那行仍写 `docs/ holds 30 records`，磁盘上已有 34 个 `.md`，本文件未列入索引；索引里另有若干早于本次改动就未登记的条目。这是既有状态，不在本补丁的登记范围内。
