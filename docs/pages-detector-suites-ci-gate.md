# `pages/` 的两套探针自检现在由 `build-webkit.yml` 执行

`pages/index.html` 发布到 gh-pages，它读 `pages/detectors.js` 在同一台设备上跑 63 项探针，再用 `pages/matcher.js` 把读数映射到 Safari / iOS 版本区间。这两套自检是 `detectors.js` 唯一的执行者：在此之前 `grep -rn test-detectors .github/workflows/` 在四个工作流文件里都返回 0 行，改坏一个探针要靠人工发现。

本文说明两套自检各自钉住什么、工作流里的步骤怎么写、node 版本为什么必须显式指定，以及「整轮跳过」为什么必须让退出码非零。

## 1. 工作流里的两个新元素

`.github/workflows/build-webkit.yml` 在 `Check the isInteractivelyResizing read keeps its capability test and polarity` 与 `Refuse a document that cites a file this repository does not hold` 之后、`Configure embedded development` 之前插入两个步骤，构建开始前执行：

```yaml
      - uses: actions/setup-node@v4
        with:
          node-version: '24.22.3'

      - name: Check that pages/detectors.js still answers every probe the published page reports
        run: |
          set -euo pipefail
          node --version
          node scripts/test-detectors-platform.mjs
          node scripts/test-detectors-wasm.mjs
```

两个步骤都放在构建前，因为它们只读 `pages/` 和 `scripts/`，不碰 WebKit 检出；放在这个位置时失败会在几分钟内结束，不用等五小时构建。第二个步骤带 `set -euo pipefail`，任一 `node` 以非零码退出就让步骤失败，`node --version` 把实际解释器版本写进日志，用于和下面钉住的版本对账。

两个步骤都不带 `apply_patch` 条件：它们检查的是本仓库的 `pages/` 与 `scripts/`，与是否给 WebKit 打补丁无关，`apply_patch=false` 的运行同样需要这个答案。

## 2. node 版本要显式指定，因为镜像默认版本跑不通 wasm 一套

`macos-15`（镜像 `20261130.0572.1`，即工作流 `runs-on` 的主标签）默认 Node 为 22.23.5，其 V8 为 12.4.254.21，只带已被删除的旧 JSPI API，`WebAssembly.promising`、`WebAssembly.Suspending`、`WebAssembly.SuspendError` 三者都是 `undefined`。同一份镜像在 `Cached Tools` 里另列 Node 22.23.5 与 24.22.3（V8 13.6.233.17），后者三者在带 `--experimental-wasm-jspi` 时都存在。

实测对照（三个版本各跑一次同一份 `scripts/test-detectors-wasm.mjs`，用的是各版本的 linux-x64 构建，V8 版本与同号的 macOS 构建相同）：

| node | `--experimental-wasm-jspi` 下的结果 |
| --- | --- |
| 22.23.5 | 退出码 1，`1 项失败：wasmJspi (API 齐全): expected true, got false` |
| 24.19.0 | 退出码 0，9 项 `ok`、1 项 `skip`、结尾 `全部通过（9 项检查，1 项跳过）` |
| 24.22.3 | 退出码 0，9 项 `ok`、1 项 `skip`、结尾 `全部通过（9 项检查，1 项跳过）` |

`scripts/test-detectors-wasm.mjs` 检测到 `WebAssembly.promising` 缺失时会带 `--experimental-wasm-jspi` 重跑自身，所以上层不需要写这个 flag，但重跑也换不掉 V8 版本：node 22 上 flag 认得、API 不存在。钉住的版本取镜像 `Cached Tools` 里列出的 24.22.3，而不是镜像未列出的 24.19.0：后者虽然同样跑得通，但 `actions/setup-node` 会从 nodejs.org 下载它。`scripts/test-detectors-platform.mjs` 在 22.23.5 上同样通过，两套共用这一个解释器。

## 3. `test-detectors-platform.mjs` 钉住什么

这一套钉住「容器不存在时记 `false`，不是 `null`」、没有 `globalThis` 的宿主里的回答，以及 `pages/catalog.json` 的 `detector` 与 `pages/detectors.js` 注册名是否一致，共 44 项检查：

| 检查 | 钉住的行为 |
| --- | --- |
| `scrollTimeline`、`trustedTypes`、`urlPattern`、`navigationApi`、`webTransport` 各两条 | 容器对象不存在时答 `false`，容器存在时答 `true`；这十条检查一起排除「容器缺失被写成 `null`」和「探针不看容器直接答 `true`」两种反例 |
| `intlSupportedValuesOf` 两条 | `Intl` 存在但没有 `supportedValuesOf` 时答 `false`，能力齐全时答 `true` |
| `structuredClone` 两条 | 全局不存在时答 `false`，能力齐全时答 `true` |
| `bigintSqrt`、`atomPause` 各三条 | 容器不存在、容器存在但缺成员、能力齐全，三条路径分别答 `false`、`false`、`true` |
| `weakRef` 两条 | 容器不存在时答 `false`，能力齐全时答 `true`；`WeakRef` 是构造器而不是容器，没有「存在但缺成员」这条路径 |
| `setup()` 的 key 数量，两条 | 空宿主与删掉 `globalThis` 的宿主上都返回 64 个键；键集合缩水或多出键都失败 |
| 19 个按 `typeof` 判能力的项（`findLast`、`at`、`objectHasOwn`、`objectGroupBy`、`fromAsync`、`toWellFormed`、`setUnion`、`arrayBufferTransfer`、`withResolvers`、`promiseTry`、`regExpEscape`、`uint8arrayBase64`、`jsonRaw`、`mapGetOrInsert`、`mathSumPrecise`、`symbolDispose` 等） | 在删掉 `globalThis` 且逐项移除被测能力的宿主里全部答 `false`；`Symbol.dispose` 是只读属性，这一条把整个 `Symbol` 换掉 |
| `pages/catalog.json` 与 `pages/detectors.js` 的注册名，一条 | 从 `pages/detectors.js` 的 `ok`、`guarded`、`guardedFeature` 三种调用里解析出 63 个注册名，要求每个 probe 的 `detector` 与 `id` 都在其中，反向要求每个注册名都有 probe 的 `detector` 指向它；`detector` 写错、`id` 没有同名注册、注册名无人引用三种情况都记失败 |

`64` 这个数字与 `pages/catalog.json` 的探针数、`pages/index.html` 里的 63 项不是同一个量：`setup()` 返回 64 个键，其中 63 项是探针，另一个是 `__engine`。两处数字由 `setup()` 自身的 key 数量检查与实际返回内容对账，改探针集合时这条会先失败。

## 4. `test-detectors-wasm.mjs` 钉住什么

这一套钉住四个 WASM 探针，用真实字节而不是桩数据，共 10 个用例（9 项检查、1 项跳过）：

| 用例 | 钉住的行为 |
| --- | --- |
| `wasmGc` 正确字节、写坏的变体 | `[0,97,115,109,1,0,0,0,1,3,1,95,0]` 答 `true`；末两字节改成 `0,0` 的变体答 `false` |
| `wasmTailCalls` 正确字节、写坏的变体 | 尾调用字节答 `true`；把返回指令的立即数写坏的变体答 `false` |
| `wasmJspi` 四条 | `WebAssembly.promising`、`Suspending`、`SuspendError` 三者齐全时答 `true`；去掉其中任一成员的普通对象答 `false`。这三个属性在真实引擎上不可枚举，所以反例用逐个赋值的对象，不能用展开或 `Object.create` 复制 |
| `wasmMemory64` 正确字节 | `limits flags 0x04` 的 memory 段能被当前引擎接受，探针答 `true` |
| `wasmMemory64` 写坏的变体 | 本机与 runner 上都没有不支持 memory64 的引擎可以做反证，这一项记为 `skip` |

前两组用例在跑探针之前先在 `detectors.js` 源码里找预期字节，找不到就记失败并打印「字节未在源码中出现」。这条检查把「探针改了但自检没跟上」也变成失败，避免自检在旧字节上继续通过。

## 5. 整轮跳过必须让退出码非零

`check()` 每执行一个用例就给 `checked` 加一，`skip()` 给 `skipped` 加一。全部用例跑完后先看 `checked`：为 0 时打印「`N` 项全部被跳过，没有任何一项执行过：这次运行不能算通过」并以 1 退出，然后才看 `failures`。

分开这两种情况的原因是它们的证据强度不同。一项 `skip` 说的是「这个环境测不了这一项」，同一轮里还有 9 项真的执行过；整轮 `skip` 说的是探针一次都没执行，这一轮没有任何结论。改之前两种情况的结尾都打印 `全部通过`、退出码都是 0，一个连 `detectors.js` 都没读成功的环境会被读成通过。

失败路径的验证用了一份临时副本，仓库里的文件没有被改动：把这一个副本的 `check()` 改成直接记 `skip` 后运行，输出 10 行 `skip`、`rc=1`，并打印上面那句结论。单条合法跳过的现状由 24.22.3 上的实跑确认：9 项 `ok`、1 项 `skip`、`rc=0`。

## 6. 复跑与静态校验

```bash
node scripts/test-detectors-platform.mjs   # 44 项 ok，结尾「全部通过」，rc 0
node scripts/test-detectors-wasm.mjs       # 9 项 ok、1 项 skip，结尾「全部通过（9 项检查，1 项跳过）」，rc 0
```

工作流改动的验证是静态的：YAML 能被 `yaml.safe_load` 解析，共 60 个步骤，其中 54 个带 `run:` 块，54 个全部通过 `bash -n`。新步骤在解析结果里的 0 基下标是 45（1 基第 46 项），紧跟在 0 基下标 44 的 `actions/setup-node@v4` 之后；前一个具名检查步骤是 0 基下标 42 的 `Check the isInteractivelyResizing read keeps its capability test and polarity`，它与新步骤之间隔着 0 基下标 43 的 `Refuse a document that cites a file this repository does not hold`。这些数字是在 M112、M113 合并并删掉重复的扫描步骤之后实测得到的，合并后的 workflow 仍为 60 个步骤。没有触发真实的 GitHub Actions 运行，所以「镜像上 `actions/setup-node` 取到 24.22.3」这一步是按镜像清单推断的：`macos-15` 镜像 `20261130.0572.1` 的 `Cached Tools` 一节列出 Node 22.23.5 与 24.22.3，24.22.3 因此不需要联网下载。若镜像清单更新后不再列这个版本，`actions/setup-node` 会改为下载；那时应把 `node-version` 改成清单里仍有的 24.x，而不是退回 22.x。
