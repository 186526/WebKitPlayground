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

同一份日志里另外三个 target 的编译行对照（取各自的 `CompileC` 行之后第二行）：

| target | `CompileC` 行 | 组级 `-Werror` | 组级 `-Wno-error` | 裸 `-Wno-error` |
| --- | --- | --- | --- | --- |
| WebCore | 134713 | 131 | 无 | 162、169 |
| PAL | 127160 | 112 | 无 | 143、150 |
| WebGPU | 111300 | 116 | 146 | 147、152 |
| ANGLE | 86434 | 120 | 131 | 137、142 |

WebGPU 与 ANGLE 的组级 `-Wno-error` 来自 `patches/ios27-webgpu-unguarded-availability.patch` 与 `patches/ios27-angle-unguarded-availability.patch`，作业日志里两条都记了 `APPLIED`；WebCore 与 PAL 没有对应的降级。该 run 里 `-Wunguarded-availability-new` 共 155 次，其中 `warning:` 152 条、`error:` 3 条，152 条全部来自 WebGPU（120）与 ANGLE（32）。target WebCore 的那条编译行在三条 `error:` 上终止，它没有留下 `warning:`；target PAL 一条这类诊断都没有产生，97 个编译单元全部编完并链接成 `libPAL.a`。

三条错误都在 target WebCore 的同一个编译单元里，位置分别是 `WebSampleBufferVideoRendering.h:33:13`（`AVVideoPerformanceMetrics`，17.4）、`WebAVSampleBufferListener.mm:56:17`（`AVSampleBufferVideoRenderer`，17.0）与 `:249:37`（`isReadyForDisplay`，17.4），随后 `BUILD FAILED` 出现在 `:134889`。这三处由 `patches/ios16-avsamplebuffer-video-renderer-gate.patch` 处理；本补丁处理的是同一个 target 里其后才会编到的那批单元。

## 5. 降级必须写组名，写裸 `-Wno-error` 无效

工作流的构建步骤给 `OTHER_CFLAGS` 与 `OTHER_CPLUSPLUSFLAGS` 传了裸 `-Wno-error`（`.github/workflows/build-webkit.yml` 里这两个变量的赋值行），626 的 WebCore 编译行也带着两个裸 `-Wno-error`（162、169），诊断照样是错误。原因是 clang 的两条规则：`-Werror=<group>` 只被同组的 `-Wno-error=<group>` 撤销；裸 `-Wno-error` 清除的是全局 `-Werror` 状态，撤不掉按组设定的错误。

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

## 6. 补丁覆盖八行诊断，这八行的归属要按 target 逐条读日志

18.3.1 日志里下列站点是七个文件、八行诊断。日志里的行号是 18.3.1 树的，626 树的对应行号单列一栏。「自哪个 target 编入」一列按最近一个 `CompileC` 行的 target 逐条统计，同一行可以在多个 target 里各报一次：

| 站点（18.3.1 树行号 → 626 树行号） | 名称 | 可用版本 | 18.3.1 日志里报出该行的 target（条数） | 补丁对哪些 target 的实例生效 |
| --- | --- | --- | --- | --- |
| `PAL/pal/cocoa/CoreMLSoftLink.h:32:33` → `:35` | `MLCPUComputeDevice` | 17.0 | `WebCore`（2） | WebCore 的实例被降级 |
| `PAL/pal/cocoa/CoreMLSoftLink.h:33:33` → `:36` | `MLGPUComputeDevice` | 17.0 | `WebCore`（2） | WebCore 的实例被降级 |
| `PAL/pal/cocoa/PassKitSoftLink.h:81:33` → `:84` | `PKDeferredPaymentRequest` | 16.4 | `WebCore`（8）、`WebKitPlatform`（6）、`WebKit`（14）、`TestIPC`（2） | WebCore 的实例被降级；`WebKit`、`WebKitPlatform`、`TestIPC` 的实例不被降级 |
| `PAL/pal/spi/cocoa/AVFoundationSPI.h:257:4` → `:267` | `AVExternalContentProtectionStatus` | 17.4 | `PAL`（2）、`WebCore`（18）、`WebKit`（3） | WebCore 的实例被降级；`PAL`、`WebKit` 的实例不被降级 |
| `platform/graphics/avfoundation/objc/CDMInstanceFairPlayStreamingAVFObjC.mm:1637:72` → `:1662` | `AVExternalContentProtectionStatus` | 17.4 | `WebCore`（1） | WebCore 的实例被降级 |
| `platform/graphics/cg/GradientRendererCG.cpp:693:13` → `:266` | `CGContextDrawConicGradient` | 17.0 | `WebCore`（1） | WebCore 的实例被降级 |
| `platform/graphics/cocoa/IOSurface.mm:620:19` → `:923` | `IOSurfaceSetOwnershipIdentity` | 17.4 | `WebCore`（1） | WebCore 的实例被降级 |
| `platform/graphics/cocoa/VideoMediaSampleRenderer.mm:59:49` → `:156` | `AVSampleBufferVideoRenderer` | 17.0 | `WebCore`（1） | WebCore 的实例被降级 |

补丁追加的是 `Source/WebCore/Configurations/Base.xcconfig:90` 的 `WARNING_CFLAGS`，WebCore 工程的每个编译单元都带这组 flag，因此凡是落在 WebCore 单元里的诊断都被降级，无论诊断来自哪个头文件。其余 target 各自有独立的 `WARNING_CFLAGS`，那些实例不在本补丁的作用范围里。

复算（按最近一个 `CompileC` 行的 target 归属，`RuleScriptExecution` 行不计入；`totals` 累加的是诊断条数，`sites` 只用来给每行分组）：

```bash
python3 - /path/to/run47167532813/build.log <<'PY'
import re, sys
from collections import Counter, defaultdict
target_re = re.compile(r"^\s*CompileC .* \(in target '([^']+)' from project '[^']+'\)")
diag_re = re.compile(r"^(.*?):(\d+):\d+: (warning|error): .*unguarded-availability-new")
cur = None
totals = Counter()
sites = defaultdict(Counter)
for line in open(sys.argv[1], 'r', errors='replace'):
    m = target_re.match(line)
    if m:
        cur = m.group(1)
        continue
    d = diag_re.match(line)
    if d:
        totals[cur] += 1
        sites[(d.group(1).rsplit('/', 1)[-1], int(d.group(2)))][cur] += 1
print("per-target totals:", dict(totals.most_common(6)), "sum:", sum(totals.values()))
for key in sorted(sites):
    print(key, dict(sites[key]))
PY
```

读数是累加 2839 条，`WebCore` 1293 条、`libJavaScriptCore` 688 条、`WebKit` 399 条、`PAL` 14 条，其余分布在各测试与 GPU target。上表八行里，六条只由 `WebCore` 编入（其中四条是 `.mm`/`.cpp`），一条由四个 target 编入，一条由三个 target 编入（含 `PAL`）。

两棵树的这几个文件内容不同，行号只在本节这种「同一条诊断落在哪一行」的对照里有意义；判据不读行号，只读文件名与 `:90` 那一行的内容。

target `PAL` 在 18.3.1 里报出这类诊断的四个站点是 `AVFoundationSPI.h:257` 与 `AVFoundationSoftLink.h:69`、`:91`、`:108`，合计 14 条（`AVFoundationSPI.h:257` 2 条，另三行各 4 条）。`AVFoundationSoftLink.h` 的三行不在上表里；`AVFoundationSPI.h:257` 就是上表第 4 行，那一行的 target 列已经写明它同时落在 `PAL`（2）与 `WebCore`（18）两个 target 上。

PAL 是独立工程：`Source/WebCore/PAL/Configurations/Base.xcconfig:24` 自己 `#include "../../../../Configurations/CommonBase.xcconfig"`，然后 `:87` 另起一个 `WARNING_CFLAGS` 赋值，该行同样以 `$(inherited)` 开头、不含任何 `unguarded-availability` 项。所以 WebCore 工程里追加的降级不带进 PAL 工程。

补丁注释与 `ios27-*` 两条补丁都写明这条补丁只作用于 WebCore 工程。PAL 侧若要降级，需要在 `Source/WebCore/PAL/Configurations/Base.xcconfig:87` 另加一条，本补丁不含该改动。

## 7. 626 上 target PAL 一条这类诊断都不产生，本机没有复现出原因

run `48939417381` 的日志 134895 行，按上面的方法归属：`-Wunguarded-availability-new` 共 155 条，其中 `warning:` 152 条、`error:` 3 条。152 条全部来自 `WebGPU`（120）与 `ANGLE (dynamic)`（32），target `PAL` 一条都没有，任何 target 的 `warning:` 与 `error:` 里来自 `SoftLink.h` 或 `SPI.h` 的也是 0 条；日志里另有 3 条 `note:` 来自 `WebKitBuild/Release-iphoneos/usr/local/include/wtf/spi/cocoa/IOSurfaceSPI.h:142`（`:111044`、`:111355`、`:111974`），不计入上面的统计。target `PAL` 完整跑完 97 个编译单元，`:127180` 有 `Libtool ... libPAL.a normal (in target 'PAL' from project 'PAL')`；日志里 PAL 属下的诊断只有 20 条 `libtool: warning: '...' has no symbols`。

两棵树这四个头文件的守卫写法不同：

```bash
for f in pal/cocoa/CoreMLSoftLink.h pal/cocoa/PassKitSoftLink.h \
         pal/cocoa/AVFoundationSoftLink.h pal/spi/cocoa/AVFoundationSPI.h; do
  echo "$f 626=$(grep -c '__has_feature(modules)' /home/real186/project/ipad-pro-m2/.tmp626/Source/WebCore/PAL/$f) \
1831=$(grep -c '__has_feature(modules)' /home/real186/project/ipad-pro-m2/.tmp183/wk183/Source/WebCore/PAL/$f)"
done
```

读数是 626 四个文件各 3 处，18.3.1 四个文件各 0 处。626 这四个文件的 3 处读数由一行注释、守卫的开头 `#if !__has_feature(modules)` 与结尾 `#endif // !__has_feature(modules)` 组成，注释行是 `// FIXME: Remove the \`__has_feature(modules)\` condition when possible.`，`PassKitSoftLink.h` 那句多带一个 `rdar://167375656`。守卫从文件头包到文件尾：`AVFoundationSoftLink.h:29` 到 `:469`，`AVFoundationSPI.h:29` 到 `:503`，`CoreMLSoftLink.h:29` 到 `:38`，`PassKitSoftLink.h:29` 到 `:171`。18.3.1 这四个文件里 `__has_feature` 一次都不出现。

两棵树的编译单元在 `-fmodules` 上也不同。626 的日志从 run `48939417381` 的 `build-diagnostics` 工件取（该工件 id 为 `16604675056`）：

```bash
gh run download 48939417381 -R 186526/WebKitPlayground -n build-diagnostics -D art489
```

按每个 `CompileC` 行之后的命令行动态统计三个模块开关：

```bash
python3 - art489/build.log /path/to/run47167532813/build.log <<'PY'
import re, sys
from collections import Counter
logs = {'626': sys.argv[1], '1831': sys.argv[2]}
t = re.compile(r"^\s*CompileC .* \(in target '([^']+)'")
for label, path in logs.items():
    lines = open(path, 'r', errors='replace').read().split('\n')
    total, fmodules, gmodules, no_cxx = Counter(), Counter(), Counter(), Counter()
    for i, line in enumerate(lines):
        m = t.match(line)
        if not m:
            continue
        target = m.group(1)
        cmd = lines[i + 2].split()
        total[target] += 1
        fmodules[target] += '-fmodules' in cmd
        gmodules[target] += '-gmodules' in cmd
        no_cxx[target] += '-fno-cxx-modules' in cmd
    for target in ('PAL', 'WebCore'):
        print(label, target, 'units', total[target], '-fmodules', fmodules[target],
              '-gmodules', gmodules[target], '-fno-cxx-modules', no_cxx[target])
PY
```

读数：626 `PAL` 97 个单元、`-fmodules` 97、`-gmodules` 0、`-fno-cxx-modules` 97；626 `WebCore` 28 条 `CompileC`、`-fmodules` 27、`-gmodules` 27、`-fno-cxx-modules` 27；18.3.1 `PAL` 80 个单元、三个开关都是 0；18.3.1 `WebCore` 751 个单元、`-fmodules` 0、`-gmodules` 751、`-fno-cxx-modules` 0。

626 的 PAL 单元带着 `-fmodules` 不等于它会进入 cc1：本机三个版本的 clang 在 Objective-C++ 命令行上同时收到 `-fmodules` 与 `-fno-cxx-modules` 时，会把 `-fmodules` 整个丢掉。626 的 `WebCore` 在本次构建里编了 27 个不同单元，`CompileC` 行有 28 条，`:134893` 是失败清单里重复列出的同一条 `WebAVSampleBufferListener.o`；这 27 个单元都同时带这两个开关。18.3.1 的 `WebCore` 751 个单元带 `-gmodules`、不带 `-fmodules`，它的 `PAL` 两个开关都不带。

本机 clang 19.1.7、21.1.8、23.1.7 对这三种组合的读数一致。`-fmodules` 单独出现时 `__has_feature(modules)` 为 1，`-gmodules` 与两者都不带时为 0：

```bash
CC=/usr/lib/llvm-23/bin/clang
printf '#if __has_feature(modules)\n#error ON\n#endif\n' > p.mm
$CC -x objective-c++ -target arm64e-apple-ios16.1 -fmodules -fsyntax-only p.mm   # rc=1，报了 ON，即 1
$CC -x objective-c++ -target arm64e-apple-ios16.1 -gmodules -fsyntax-only p.mm   # rc=0，即 0
$CC -x objective-c++ -target arm64e-apple-ios16.1 -fsyntax-only p.mm             # rc=0，即 0
$CC -x objective-c++ -target arm64e-apple-ios16.1 -fmodules -fno-cxx-modules -fsyntax-only p.mm   # rc=0，即 0
```

最后一条是 626 PAL 的实际组合。三个版本在 Objective-C++ 上给出同样的读数：同时给 `-fmodules` 与 `-fno-cxx-modules` 时 `-fmodules` 被驱动丢掉，`-###` 打印的 cc1 命令行里搜不到它；同一组合在 Objective-C 下没有这个问题。

把声明与用法都放进 `#if !__has_feature(modules)` 里，只给 `-fmodules` 时整段被跳过、不产生诊断（rc=0）；给 626 PAL 那种组合时声明照常进入编译，`-Werror=unguarded-availability-new` 把它判成错误（rc=1）。即在本机工具链上，626 的守卫不会跳过声明。

626 的日志另有一条反证。两棵树里 PAL 只有 `OutputContext.mm` 与 `OutputDevice.mm` 两个编译单元包含 `AVFoundationSoftLink.h`（18.3.1 同样是这两个），`OutputContext.mm:51` 与 `:53` 调用 `getAVOutputContextClassSingleton()`，该函数只在上述守卫内部声明。这两个单元在 626 上都编译通过，日志里 `undeclared identifier` 0 条。若 626 的守卫在构建时真的跳过整段声明，这两行会成为未声明标识符。

因此本机无法确认 PAL 侧 0 条诊断由 modules 条件造成：守卫是否在 Apple clang 下生效、PAL 侧零诊断由哪一步造成，本节都没有验证，只记录上文的读数与这条反证。

截至本节，626 上能确证的只有两件事：PAL 侧 0 条这类诊断（原因见上，本机未复现）；WebCore 侧这次编了 27 个不同单元，三条 `error:` 位于 `WebSampleBufferVideoRendering.h:33`、`WebAVSampleBufferListener.mm:56` 与 `:249`，这三处由 `patches/ios16-avsamplebuffer-video-renderer-gate.patch` 处理。这三条错误没有让 target WebCore 立刻停下，`:134768` 与 `:134772` 之后仍编完了 `WebAVPlayerLayerView.o` 与 `WebAVPlayerLayer.o`；它的 `warning:` 计数是 0，因为组级 `-Werror` 把每条这类诊断都变成了错误或随单元终止被丢弃。上表里属于 WebCore 的四条 `.mm`/`.cpp`，在 626 这次构建里 `CDMInstanceFairPlayStreamingAVFObjC.mm`、`GradientRendererCG.cpp`、`VideoMediaSampleRenderer.mm` 一次 `CompileC` 都没有，WebCore 的 `platform/graphics/cocoa/IOSurface.mm` 也没有；626 日志里 `cocoa/IOSurface.mm` 出现 0 次。日志里名为 `PresentationContextIOSurface.o` 的那条来自 `Source/WebGPU/WebGPU/PresentationContextIOSurface.mm`，是 WebGPU 工程的另一个文件，不是 WebCore 的 `IOSurface.mm`。所以补丁覆盖的是这四条在 626 上尚未编到的位置，本节按 18.3.1 的日志推断它们会在 626 上以同样形态触发；626 上的直接读数是零，本补丁覆盖它们之后 626 的 WebCore 还剩哪些站点，要等一条越过那三条错误的构建才能回答。

## 8. 判据：从树读两个文件，626 答 1，18.3.1 答 0

工作流用 `ref_needs_webcore_unguarded_availability_downgrade=0` 初始化该标志（`.github/workflows/build-webkit.yml` 里搜该初始化行），随后在 `if [ -f WebKit/Configurations/CommonBase.xcconfig ]` 起的判断里把 `ref_needs_webcore_unguarded_availability_downgrade` 置 1。判据三条同时成立才置 1：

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

## 9. 应用与跳过

补丁用工作流的同一条命令验证（零上下文，必须带 `--unidiff-zero`）：

```bash
P=<仓库根>/patches/ios16-webcore-unguarded-availability-downgrade.patch
cd /home/real186/project/ipad-pro-m2/.tmp626 && git apply --check --unidiff-zero "$P"; echo "626 rc=$?"
cd /home/real186/project/ipad-pro-m2/.tmp183/wk183 && git apply --check --unidiff-zero "$P"; echo "183 rc=$?"
```

读数是 `626 rc=0`、`183 rc=1`；18.3.1 树的失败点是 `Source/WebCore/Configurations/Base.xcconfig:90` 与 hunk 内容不符。两棵树执行后 `git status --porcelain | wc -l` 都是 0，`--check` 不落盘。

工作流的 `case` 臂是 `ios16-webcore-unguarded-availability-downgrade.patch)`（`.github/workflows/build-webkit.yml` 的应用循环里），位置紧接 `ios16-avsamplebuffer-video-renderer-gate.patch)` 的臂之后、`ios16-network-session-proxy-configurations-guard.patch)` 的臂之前，因此也早于兜底的 `*`。语义是：`git apply --check` 失败才进入该臂；标志为 1 时打印 `REQUIRED PATCH DOES NOT APPLY: $p` 并 `exit 1`，标志为 0 时打印 `<ref> does not promote -Wunguarded-availability to an error in WebCore: $p` 并跳过。`--check` 成功时补丁直接应用，不经过这个臂。

回显是 `echo "the WebCore unguarded-availability downgrade patch is required in ${WEBKIT_REF}: ${ref_needs_webcore_unguarded_availability_downgrade}"`，与其余 `ref_*` 标志的回显放在一起，运行日志里能读到该 ref 的答案。

## 10. README 与索引

`README.md:354` 说 `patches/` 有 41 个文件（39 张增量补丁加 2 份 worktree dump），`:358` 说 `ios16-*` 有 18 个，这两行与本文所在的树一致：

```bash
cd /home/real186/project/ipad-pro-m2/WebKitPlayground/.tower/worktrees/wt-74
git ls-tree --name-only HEAD patches/ | wc -l                 # 41
git ls-tree --name-only HEAD patches/ | grep -c ios16-        # 18
git ls-tree --name-only HEAD patches/ | grep -c worktree      # 2
```

本补丁自己的文件 `patches/ios16-webcore-unguarded-availability-downgrade.patch` 已由另一条提交写进 `patches/`，计数里已经包含它；本分支只增加 `README.md` 的一行表格与本文，不新增补丁文件。相对本分支的起点，多出来的那一个文件是 `patches/ios16-avsamplebuffer-video-renderer-gate.patch`，它由 main 上的合并 `b85f7d7` 带入（该文件由 `6e29e1c` 新增，M72 的 `ec354b1` 负责在 workflow 里按名注册它），所以合入 main 后两个计数从 40 与 17 变成 41 与 18。`:376` 在 `ios16-vector-data-private-callers` 之后按字母序插入本补丁的一行。

`docs/` 索引那行在 M74 时写 `docs/ holds 34 records`，与当时磁盘上的 34 个 `.md` 一致；此后每新增一篇文档，这个数字与该文档所在的分组条目数一起增长。本次改动把四个此前未登记的文件补进了 `Building (5)` 这一组：`ios16-cm-tagged-buffer-group-gates.md`、`ios16-vector-data-private-data.md`、`ios16-avsamplebuffer-video-renderer-gate.md` 与本文。校验脚本按 `README.md` 里声明的数字、各分组条目数、链接条数三处核对：

```bash
cd /home/real186/project/ipad-pro-m2/WebKitPlayground/.tower/worktrees/wt-74
python3 - <<'PY'
import re, os
text = open('README.md', encoding='utf-8').read()
declared = int(re.search(r'`docs/` holds (\d+) records', text).group(1))
on_disk = sorted(f for f in os.listdir('docs') if f.endswith('.md'))
linked = sorted(set(re.findall(r'\(docs/([^)]+\.md)\)', text)))
print("declared", declared, "on_disk", len(on_disk), "linked", len(linked))
print("missing", sorted(set(on_disk) - set(linked)))
print("extra", sorted(set(linked) - set(on_disk)))
PY
```

读数是 `declared 34 on_disk 34 linked 34`，缺失与多余两组都是空列表。
