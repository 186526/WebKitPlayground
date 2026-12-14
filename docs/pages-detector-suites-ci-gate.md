# `pages/` 的三套自检现在由 `build-webkit.yml` 执行

`pages/index.html` 发布到 gh-pages，它读 `pages/detectors.js` 在同一台设备上跑 63 项探针，再用 `pages/matcher.js` 把读数映射到 Safari / iOS 版本区间。这三套自检是 `detectors.js` 与 `matcher.js` 唯一的执行者：在此之前 `grep -rn test-detectors .github/workflows/` 在四个工作流文件里都返回 0 行，改坏一个探针或改坏区间判定要靠人工发现。

本文说明三套自检各自钉住什么、工作流里的步骤怎么写、node 版本为什么必须显式指定，以及「整轮跳过」为什么必须让退出码非零。

## 1. 工作流里的步骤

`.github/workflows/build-webkit.yml` 在 `Check the isInteractivelyResizing read keeps its capability test and polarity` 与 `Refuse a document that cites a file this repository does not hold` 之后、`Configure embedded development` 之前插入三个步骤，构建开始前执行：先是 `Resolve every workflow line the documents and the patches cite`，再由下面两个 `node` 步骤跑 `pages/` 的三套自检。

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
          node scripts/test-matcher.mjs
```

两个步骤都放在构建前，因为它们只读 `pages/` 和 `scripts/`，不碰 WebKit 检出；放在这个位置时失败会在几分钟内结束，不用等五小时构建。第二个步骤带 `set -euo pipefail`，任一 `node` 以非零码退出就让步骤失败，`node --version` 把实际解释器版本写进日志，用于和下面钉住的版本对账。第三行 `node scripts/test-matcher.mjs` 与另外两行共用同一个解释器和同一个步骤，三个套件跑完都退出 0 才算通过。

两个步骤都不带 `apply_patch` 条件：它们检查的是本仓库的 `pages/` 与 `scripts/`，与是否给 WebKit 打补丁无关，`apply_patch=false` 的运行同样需要这个答案。

步骤标题只说 `detectors.js`，因为它在 `matcher.js` 那套加入前就存在，且 `README.md` 按标题引用它；标题没有为第三个套件改名。

## 2. node 版本要显式指定，因为镜像默认版本跑不通 wasm 一套

`macos-15`（镜像 `20261130.0572.1`，即工作流 `runs-on` 的主标签）默认 Node 为 22.23.5，其 V8 为 12.4.254.21，只带已被删除的旧 JSPI API，`WebAssembly.promising`、`WebAssembly.Suspending`、`WebAssembly.SuspendError` 三者都是 `undefined`。同一份镜像在 `Cached Tools` 里另列 Node 22.23.5 与 24.22.3（V8 13.6.233.17），后者三者在带 `--experimental-wasm-jspi` 时都存在。

实测对照（三个版本各跑一次同一份 `scripts/test-detectors-wasm.mjs`，用的是各版本的 linux-x64 构建，V8 版本与同号的 macOS 构建相同）：

| node | `--experimental-wasm-jspi` 下的结果 |
| --- | --- |
| 22.23.5 | 退出码 1，`1 项失败：wasmJspi (API 齐全): expected true, got false` |
| 24.19.0 | 退出码 0，9 项 `ok`、1 项 `skip`、结尾 `全部通过（9 项检查，1 项跳过）` |
| 24.22.3 | 退出码 0，9 项 `ok`、1 项 `skip`、结尾 `全部通过（9 项检查，1 项跳过）` |

`scripts/test-detectors-wasm.mjs` 检测到 `WebAssembly.promising` 缺失时会带 `--experimental-wasm-jspi` 重跑自身，所以上层不需要写这个 flag，但重跑也换不掉 V8 版本：node 22 上 flag 认得、API 不存在。钉住的版本取镜像 `Cached Tools` 里列出的 24.22.3，而不是镜像未列出的 24.19.0：后者虽然同样跑得通，但 `actions/setup-node` 会从 nodejs.org 下载它。`scripts/test-detectors-platform.mjs` 与 `scripts/test-matcher.mjs` 在 22.23.5 上同样通过，三套共用这一个解释器。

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

## 5. `test-matcher.mjs` 钉住什么

这一套钉住 `pages/matcher.js` 的三态判定、分组过滤、`minCompared` 下限、区间合并与最近邻排序，共 85 项检查，用时不到 0.1 秒。输入一律取真实的 `pages/catalog.json`：63 个 probe（js 40、wasm 8、web 15），`safari` 与 `safariIos` 各 51 行。需要特定零差异组合的地方，也从真实 probe 里取字段拼成行，行里的 `group` 因此就是页面调用时的同一份分组数据。

| 检查 | 条数 | 钉住的行为 |
| --- | --- | --- |
| catalog 形状：probe 数与三个分组计数，加上两张表各 4 条 | 12 | catalog 没有被换成更小的表；每行写全 63 个 probe；51 行逐行自比时每一行都精确命中自己所在的那一段，`compared` 为 63，`intervals` 只有这一段。先把这一点钉住，下面的行号与段数才有意义 |
| `compare()` 的三态 | 9 | 参考侧为 `null`、实测侧为 `null` 都使 `compared` 不增；参考 `false` 对着实测 `false` 计一项、零差异；参考 `true` 对着实测 `false` 计一项差异，并写出两边的值。一条实测 `null` 让 `compared` 少 1，一条实测 `false` 不让 `compared` 少。`fetch` 在 9 上是 `false`、在 17.5 上是 `true`，这两行是现成对照 |
| `compare()` 的分组过滤与 `webObservable` | 11 | 全组 63、js 40、wasm 8、web 15、js+wasm 48；`groups` 为 `null` 时不过滤。`webObservable=false` 时比对数落到 48，三组各翻一项时三项差异只剩 js 与 wasm 两项，web 组一项不剩 |
| `match()` 的空输入（每表 2 条） | 4 | 空对象与全 `null` 实测值在两张表上都返回 `insufficient`、`compared` 0、`intervals` 与 `neighbors` 为空 |
| `match()` 的下限两侧（每表 9 条） | 18 | 8 项探针（`shadowRoot`、`asyncFunction`、`arrayFlat`、`abortController`、`promiseAllSettled`、`optionalChaining`、`arrayBufferTransfer`、`viewTransition`）在两张表里都唯一确定 `17.4–17.6`；7 项就只够缩到九个候选段，返回 `insufficient`。省略 `minCompared` 时取下限 8：8 项零差异答 `exact`，这一条区分不开下限，所以另有 7 项零差异在省略 `minCompared` 时答 `insufficient`，默认值被改小到 7 或更低时它失败 |
| `segments()`（每表 9 条） | 18 | 每表 24 段；各段版本按原顺序拼回整张表；段内整行特征相同、相邻段不同；`from`/`to` 取段首段尾；首段为 `9,9.1`（Safari）与 `9,9.3`（iOS），末段为 `27.3`。真实 catalog 里没有首尾相同、中间不同的相邻排列，另一条把 `9`、`17.5`、`9` 三行依次喂进去要求三段，按 key 全局合并的实现在这里会并成两段 |
| 最近邻排序 | 7 | 差异数升序、同差异数按 `compared` 降序、最多两段、`none` 不带精确区间；真实 catalog 上全反实测值时状态为 `none`，两个最近邻的差异数按升序排列 |
| `insufficient` 里的区间 | 6 | 见下一节 |
| 合计 | 85 | `node scripts/test-matcher.mjs` 的输出行数与这一列相等 |

## 6. `insufficient` 结果的 `intervals` 只收达到下限的段

`match()` 在 `best.compared < minCompared` 时返回 `insufficient`。`pages/index.html` 把非空的 `intervals` 当作精确命中：`intervalsText()` 直接把它渲染成版本区间，`versionsLabel()` 见到它就置 `exact: true`。所以 `insufficient` 结果里出现的每一段都必须按它自己的 `compared` 达到下限，否则页面会一边说证据不足、一边显示一个「已命中」的区间。

修之前的 `match()` 从所有零差异段里取 `exactIntervals`，只要求 `compared > 0`，没有再看 `minCompared`。用四项真实 probe（`shadowRoot`、`asyncFunction`、`viewTransition`、`wasmTailCalls`）和 `minCompared` 4 构造：1 号行只有 1 项可比、零差异，2 号行 4 项可比、差一项。实测值全部为 `true` 时，1 号的证据最少，`best.compared` 为 1，状态是 `insufficient`，但 `intervals` 里仍带着 1 号那一段。

修法是把选取条件从 `compared > 0` 改成 `compared >= minCompared`，`insufficient` 分支原样保留传下去的 `exactIntervals`。这样 1 号（1 项）被滤掉，3 号（4 项、零差异）仍然出现在 `intervals` 里。另一条路是把 `insufficient` 分支的 `intervals` 一律清空，但那会连 3 号这种有四项证据的段一起丢掉。两个用例分别钉住两侧：只有薄段时 `intervals` 为空，混入厚段时只剩厚段。

修法写在 `pages/matcher.js` 顶部注释里：`intervals` 只放零差异的段，且每段参与比对的探针数不少于 `minCompared`。

## 7. 整轮跳过必须让退出码非零

`check()` 每执行一个用例就给 `checked` 加一，`skip()` 给 `skipped` 加一。全部用例跑完后先看 `checked`：为 0 时打印「`N` 项全部被跳过，没有任何一项执行过：这次运行不能算通过」并以 1 退出，然后才看 `failures`。

分开这两种情况的原因是它们的证据强度不同。一项 `skip` 说的是「这个环境测不了这一项」，同一轮里还有 9 项真的执行过；整轮 `skip` 说的是探针一次都没执行，这一轮没有任何结论。改之前两种情况的结尾都打印 `全部通过`、退出码都是 0，一个连 `detectors.js` 都没读成功的环境会被读成通过。

失败路径的验证用了一份临时副本，仓库里的文件没有被改动：把这一个副本的 `check()` 改成直接记 `skip` 后运行，输出 10 行 `skip`、`rc=1`，并打印上面那句结论。单条合法跳过的现状由 24.22.3 上的实跑确认：9 项 `ok`、1 项 `skip`、`rc=0`。

`scripts/test-matcher.mjs` 沿用同一套输出格式，但没有 `skip`：它只读 `pages/catalog.json` 与 `pages/matcher.js`，不依赖引擎能力，所以每一项都必须执行。

## 8. 复跑与静态校验

```bash
node scripts/test-detectors-platform.mjs   # 44 项 ok，结尾「全部通过」，rc 0
node scripts/test-detectors-wasm.mjs       # 9 项 ok、1 项 skip，结尾「全部通过（9 项检查，1 项跳过）」，rc 0
node scripts/test-matcher.mjs              # 85 项 ok，结尾「全部通过」，rc 0
```

三套在 node 24.15.0 上依次运行，退出码都是 0，`test-matcher.mjs` 用时约 0.06 秒。

工作流改动的验证是静态的：YAML 能被 `yaml.safe_load` 解析，每个 `run:` 块都通过 `bash -n`。这个步骤只加了一行 `node scripts/test-matcher.mjs`，既没有增加也没有减少 `run:` 块，而步骤总数本文不记录，因为它随每次改动变化。没有触发真实的 GitHub Actions 运行，所以「镜像上 `actions/setup-node` 取到 24.22.3」这一步是按镜像清单推断的：`macos-15` 镜像 `20261130.0572.1` 的 `Cached Tools` 一节列出 Node 22.23.5 与 24.22.3，24.22.3 因此不需要联网下载。若镜像清单更新后不再列这个版本，`actions/setup-node` 会改为下载；那时应把 `node-version` 改成清单里仍有的 24.x，而不是退回 22.x。
