# 用到的上下文必须在对应 workflow 键下可用

`scripts/check-workflow-context-availability.py` 读 `.github/workflows/` 下的每个 YAML 文件，把每个表达式里点名的上下文与 GitHub 的 Context availability 表逐行比对，遇到该键不允许的上下文就报出文件名、行号、键名与上下文名并以 1 退出。这条门禁来自一个真实的缺陷：`.github/workflows/override-deb-test.yml` 在 job 级 `env:` 里写了 `${{ runner.temp }}`，GitHub 在加载工作流时就拒绝整份文件，一个步骤都不会执行；当时仓库里没有任何检查器发现这件事。

本文记录表里被执行的每一行、M147 那个缺陷的形状、检查器如何定位到表达式的真实行号，以及为什么要用 Python 读 YAML 而不是把 actionlint 变成 CI 依赖。

## 1. 缺陷的形状

M147 新增 `.github/workflows/override-deb-test.yml`，第 36、37 行在 `jobs.<job_id>.env` 下写了：

```yaml
    env:
      LOGS: ${{ github.workspace }}/diagnostics
      DEB_DIR: ${{ runner.temp }}/override-deb
      SIM_ROOT: ${{ runner.temp }}/override-sim
```

`jobs.<job_id>.env` 允许的上下文是 github、needs、strategy、matrix、vars、secrets、inputs，`runner` 不在其中。GitHub 在加载阶段就拒绝这份工作流，所以这个 job 从未运行过任何一个步骤，一次都没跑过那套 `packaging/test-override-deb.sh`。该分支后来把这两行改到步骤级 `env:` 上，那里允许 `runner`。

同一张表对顶层 `env:` 与 `jobs.<job_id>.env` 给出不同的集合：顶层 `env:` 允许 github、secrets、inputs、vars，不含 needs 与 matrix；`jobs.<job_id>.env` 允许 needs 与 matrix，不含 runner。这条不对称正是 M147 撞上的地方，检查器对两个键分别按各自的集合判定。

## 2. 被执行的表行

下表的每一行都由检查器的 `ROWS` 逐字执行，并由 `scripts/test-check-workflow-context-availability.py` 与本文件逐行比对，所以文档与代码不会各自漂移。键里的 `<job_id>`、`<secret_id>`、`<service_id>`、`<inputs_id>`、`<output_id>` 是占位段，可以匹配任意一个键名。

| Workflow key | Context |
| --- | --- |
| `run-name` | `github`, `inputs`, `vars` |
| `concurrency` | `github`, `inputs`, `vars` |
| `env` | `github`, `secrets`, `inputs`, `vars` |
| `jobs.<job_id>.concurrency` | `github`, `needs`, `strategy`, `matrix`, `inputs`, `vars` |
| `jobs.<job_id>.container` | `github`, `needs`, `strategy`, `matrix`, `vars`, `inputs` |
| `jobs.<job_id>.container.credentials` | `github`, `needs`, `strategy`, `matrix`, `env`, `vars`, `secrets`, `inputs` |
| `jobs.<job_id>.container.env` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `inputs` |
| `jobs.<job_id>.container.image` | `github`, `needs`, `strategy`, `matrix`, `vars`, `inputs` |
| `jobs.<job_id>.continue-on-error` | `github`, `needs`, `strategy`, `vars`, `matrix`, `inputs` |
| `jobs.<job_id>.defaults.run` | `github`, `needs`, `strategy`, `matrix`, `env`, `vars`, `inputs` |
| `jobs.<job_id>.env` | `github`, `needs`, `strategy`, `matrix`, `vars`, `secrets`, `inputs` |
| `jobs.<job_id>.environment` | `github`, `needs`, `strategy`, `matrix`, `vars`, `inputs` |
| `jobs.<job_id>.environment.url` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `steps`, `inputs` |
| `jobs.<job_id>.if` | `github`, `needs`, `vars`, `inputs` |
| `jobs.<job_id>.name` | `github`, `needs`, `strategy`, `matrix`, `vars`, `inputs` |
| `jobs.<job_id>.outputs` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `steps`, `inputs` |
| `jobs.<job_id>.runs-on` | `github`, `needs`, `strategy`, `matrix`, `vars`, `inputs` |
| `jobs.<job_id>.secrets.<secret_id>` | `github`, `needs`, `strategy`, `matrix`, `secrets`, `inputs`, `vars` |
| `jobs.<job_id>.services` | `github`, `needs`, `strategy`, `matrix`, `vars`, `inputs` |
| `jobs.<job_id>.services.<service_id>.credentials` | `github`, `needs`, `strategy`, `matrix`, `env`, `vars`, `secrets`, `inputs` |
| `jobs.<job_id>.services.<service_id>.env` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `inputs` |
| `jobs.<job_id>.steps.continue-on-error` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `steps`, `inputs` |
| `jobs.<job_id>.steps.env` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `steps`, `inputs` |
| `jobs.<job_id>.steps.if` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `steps`, `inputs` |
| `jobs.<job_id>.steps.name` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `steps`, `inputs` |
| `jobs.<job_id>.steps.run` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `steps`, `inputs` |
| `jobs.<job_id>.steps.timeout-minutes` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `steps`, `inputs` |
| `jobs.<job_id>.steps.with` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `steps`, `inputs` |
| `jobs.<job_id>.steps.working-directory` | `github`, `needs`, `strategy`, `matrix`, `job`, `runner`, `env`, `vars`, `secrets`, `steps`, `inputs` |
| `jobs.<job_id>.strategy` | `github`, `needs`, `vars`, `inputs` |
| `jobs.<job_id>.timeout-minutes` | `github`, `needs`, `strategy`, `matrix`, `vars`, `inputs` |
| `jobs.<job_id>.with` | `github`, `needs`, `strategy`, `matrix`, `inputs`, `vars` |
| `on.workflow_call.inputs.<inputs_id>.default` | `github`, `inputs`, `vars` |
| `on.workflow_call.outputs.<output_id>.value` | `github`, `jobs`, `vars`, `inputs` |

`jobs.<job_id>.steps.if` 是 steps 各行里唯一不含 `secrets` 的一行，表就是这么写的，检查器也按此判定；`steps.name`、`steps.timeout-minutes`、`steps.working-directory` 的上下文集合与 `steps.run` 相同，差别只在于它们的特殊函数一栏不同，而本检查器不检查特殊函数。

表里的特殊函数一栏（`hashFiles`、`always`、`cancelled`、`success`、`failure`）不在本检查器的范围内：它判定的是上下文，特殊函数用错不会让工作流加载失败。容器、服务与 `workflow_call` 这几行在当前仓库里还没有工作流写过，检查器照样执行它们，因为表是规格，而不是这几个文件当下用到的键的清单。

## 3. 表达式在哪里被读

GitHub 只在两种位置替换表达式：字面量里的 `${{ ... }}`，以及 `if:` 与 `continue-on-error:` 接受的不带标记形式。检查器按这两条读取。`${{ ... }}` 的结束位置按 GitHub 自己的 `TemplateReader.ParseScalar` 判定：只有单引号字符串之外的 `}}` 才算结束，引号内的 `}}` 属于字面量。所以 `fromJSON('{"retry":{"max":3}}')` 之后还写了 `runner.temp` 的表达式读完整段，不会被截断在字面量里那一对括号上——截断会让后面的上下文一个都不判，正是本门禁要拦的那种放行。YAML 自身的 `#` 注释不是标量，从不读取，所以注释掉的一行不会让运行失败；`run: |` 块里的 `#` 是 shell 注释，但它属于字符串值的一部分，GitHub 在 shell 看到那一行之前就先替换了表达式，所以检查器照常读取它。

映射键上的表达式同样读取：GitHub 的 schema 允许 `env` 这类键写成表达式，转换器对 `pair.Key is ExpressionToken` 有专门分支。键上的表达式按父键的上下文集合判定，键名本身不进入路径，所以顶层 `env:` 下写成 `${{ runner.temp }}: value` 的一对会报成 `env` 不允许 `runner`。

只有开头标记、没有引号外闭合 `}}` 的表达式落一条文件级 finding，与「YAML 解析失败」「非 UTF-8」同级，并点名文件与行号。GitHub 不会跳过它：`TemplateReader.ParseScalar` 走到末尾仍未找到闭合标记时直接报 `ExpressionNotClosed`，整份文件在加载阶段被拒绝，所以静默跳过就是放行一份永远不加载的工作流。这种表达式的正文不参与上下文判定，因为它没有 GitHub 会求值的内容。

判定上下文名的规则是「十二个名字中的任意一个以完整标识符的形式出现」，左右两侧都要求前后不是标识符字符。所以 `secrets.X`、`matrix.os`、`runner['temp']`、`toJson(runner)`、`runner != null` 以及表达式末尾单独出现的 `runner` 都算点名了该上下文；`my_secrets.x` 这类更长的标识符、以及 `startsWith(` 这种函数名不算。

名字比较不区分大小写，因为 GitHub 的表达式解析器把这些名字放在 `StringComparer.OrdinalIgnoreCase` 的字典里，Contexts 文档也写明 "The variable names are case insensitive"。`RUNNER.TEMP` 就是 `runner`，在 `jobs.<job_id>.env` 下同样会在加载阶段被拒绝，所以检查器把命中的名字先转成小写再与允许集合比较。

引号内的字符串是数据而不是名字：`contains(github.event.pull_request.title, 'runner.temp in job env')` 把这段文字交给函数，没有点名 `runner`，这个工作流能正常加载。检查器在匹配前把 `'...'` 与 `"..."` 两段字面量替换成等长空格，既让字面量不参与匹配，又保持其余字符的位置不变，于是同一行上字面量之外的 `runner.os` 照常判定。

行号来自 `yaml.compose` 保留的源码位置，而不是 `safe_load` 之后的值。字面量块（`|`）的值保留每个换行，按值内换行数就能换算到真实行号；折行块（`>`）把换行折成空格，值里的换行数少于源码行数，按换行数换算会把每个表达式都报成指示符的下一行，所以这种块回退到源码切片里查找表达式所在的那一行。折行块里一个表达式也可能自己跨源码行，此时值里是 `jobs.a.outputs .b` 这样一整段，源码却分写在两行，查找按「每段空白都可能是一个换行」来匹配，报出表达式开始的那一行。合成用例里两种块各有覆盖，跨行表达式单独有一例；检查器对 9 处违规报出的行号与 `actionlint` 报出的行号逐条相同。

一份不是 UTF-8 的工作流在读取阶段就失败，与此前的解析失败同样落成一条文件级 finding（`not readable as UTF-8`），而不是抛出 traceback：GitHub 对这份文件同样会在加载阶段拒绝。

## 4. 为什么用 Python 读 YAML，而不是调用 actionlint

本机用 Go 源码编译的 `actionlint`（`v1.7.12`）确实能报出 M147 那个缺陷，报的是 `[expression]`。它同时会报 `build-jsc-27-probe.yml:34` 的 `runs-on: xcode-27` 为 `[runner-label]`：那是自托管 runner 的标签，仓库有意这么写，属于必须保持绿色的唯一一条既有告警。

把 actionlint 接进 CI 有两个代价：要么把二进制变成 CI 依赖，要么配一份 `actionlint.yaml` 把 `xcode-27` 列进自托管标签来消掉那条告警，两种做法都改动了本仓库之外的东西。检查器因此直接在 Python 里解析 YAML，只执行上下文可用性这一条规则，`xcode-27` 这类标签不在它的判定范围内，所以唯一那条既有告警保持不动。

代价是这份表成了仓库里的一份副本。`scripts/test-check-workflow-context-availability.py` 用两个办法守住它：一是逐个键在两个方向各建一个合成工作流，表说允许的必须通过、说不允许的必须失败；二是把检查器的 `ROWS` 与本文第 2 节的表格逐行比对，键的顺序与每行的上下文集合必须完全一致，任何一侧改了另一侧没改都会失败。

## 5. 两种计数都必须非零

脚本打印读到的文件数与受表管辖的表达式数，两个数都必须大于零才算通过。一个丢掉了工作流的目录、一份全部表达式都落在表之外的树，原本会打印「通过」而实际什么都没检查。空目录、不存在的目录、没有一份工作流能解析、以及没有一处表达式受表管辖，四种情况各自以 1 退出并说明原因；一份解析不了的 YAML 本身也是一条 finding，因为 GitHub 同样会在加载阶段拒绝它。

## 6. 工作流里的两个注册点

构建前的那个步骤只读 `.github/workflows/`，不碰 WebKit 检出，因此与其它仓库级检查排在一起、在 `Build` 之前；构建后那个步骤排在 `Build` 与 `Assert iOS 16.1 deployment gates` 之后，用同一份判定复核这个 job 实际读到的树。两处都按步骤标题定位，不写第几步，因为任何新门禁都会把后面的序号推开。`scripts/test-check-workflow-context-availability.py` 由 `Run every checker test suite before the build starts` 的 `scripts/test-*.py` 通配符发现，不需要单独登记。

构建前：

```yaml
      - name: Refuse a workflow expression that names a context its key does not allow
        run: |
          set -euo pipefail
          python3 scripts/check-workflow-context-availability.py
```

构建后：

```yaml
      - name: Recheck every workflow expression against the context availability table
        if: success()
        run: |
          set -euo pipefail
          python3 scripts/check-workflow-context-availability.py
```

两个步骤都不带 `apply_patch` 条件：它们检查的是本仓库的 `.github/workflows/`，与是否给 WebKit 打补丁无关。检查器需要 PyYAML，两个步骤沿用 `scripts/check-workflow-anchors.py` 那一处的做法，先探测 `import yaml`，缺了就装进一个临时 venv，不碰镜像自带的 `python3`。

## 7. 复跑

```bash
python3 scripts/check-workflow-context-availability.py
python3 scripts/test-check-workflow-context-availability.py
```

本 tip 上运行读到 5 个工作流、76 处受表管辖的表达式，`Result: PASS`、退出 0。M147 在门禁加入前已经修好 `override-deb-test.yml`（把两行移到步骤级），所以那份文件现在是 5 处受表管辖、全部通过。把 M147 提交 `f20ae9f` 里的 `override-deb-test.yml` 单独取出运行，得到 2 条 finding，分别点名第 36、37 行的 `jobs.<job_id>.env`，退出 1；这是门禁在缺陷仍存在时会给出的答案，而不是本 tip 的读数。

行号是否落在表达式所在的那一行，用本机 `~/go/bin/actionlint`（`v1.7.12`，Go 源码编译）对照过一次：一份写了 run-name、顶层 concurrency、顶层 env、runs-on、`jobs.<job_id>.if`、timeout-minutes、name、`steps.if` 八处违规的合成工作流，actionlint 报 9 条 `[expression]`，检查器报出同样的 9 条，行号与上下文名逐条相同。这次对照是手工执行的一次核对，不是 CI 的一环；检查器本身不调用 actionlint，见第 4 节。

`scripts/test-check-workflow-context-availability.py` 在本机跑完 99 项检查用时约 4 秒，最后一行 `all cases pass`。第 8 节那 11 项由权限守卫带来，其余用例把本节改掉的识别缺陷各自钉住两个方向：`RUNNER.TEMP` 被拒而 `GITHUB.REF` 通过；`toJson(runner)` 被拒而 `toJson(github)` 通过；裸 `if: runner != null` 被拒且计入受表管辖的计数，而 `if: github.ref == ...` 通过；引号字面量里的 `runner.temp` 不判为上下文，而同一行字面量之外的 `runner.os` 仍被拒；单引号字面量里的 `}}` 不结束表达式，而同一字面量里没有 `}}` 时照常通过；键上的表达式按父键判定，父键允许时通过；折行块里跨源码行的表达式报开始那一行；只有开头标记、没有引号外闭合 `}}` 的表达式在单独一棵树与真实 5 文件树上都落一条文件级 finding 并退出 1。另有折行 `>` 块报真实行号、同一折行块里两处相同表达式各报自己那一行、非 UTF-8 文件落成 finding 而不是 traceback 三个用例。拿整套 88 项去跑改动前更早的检查器（`8f3ba43`），15 项失败，说明这些断言不是空转的；其中 `a bare if: github.ref == 'refs/heads/main' passes` 与 `a refused context outside the literal on the same line is still refused` 在旧检查器上恰好也给出正确结论。本轮修复对应的用例拿最近两版 tip 的检查器跑：`372c541` 上六项失败，分别是字面量里的 `}}`、键上表达式两例、跨行的表达式行号、未闭合表达式的两例；`1a63b80` 上两项失败，即未闭合表达式的两例。另有一项（字面量里 `}}` 之后没有点名任何被拒上下文则该通过）在旧检查器上本来就通过，它守的是不要修过头。

## 8. 每个工作流只申请读权限

五个工作流都只做两件事：`actions/checkout@v4` 取本仓库的树，`actions/upload-artifact@v4` 上传产物；`build-webkit.yml` 另用 `actions/cache/restore@v4`、`actions/cache/save@v4` 与 `actions/setup-node@v4`。没有一份执行 `git push`、创建 release、评论 PR，也没有一处读 `secrets` 或在表达式里点 `GITHUB_TOKEN`。这些都不需要写权限，而没写顶层 `permissions:` 的工作流会继承仓库默认值，那个默认值可能是可写的。

所以五份文件都声明同一个顶层块：

```yaml
permissions:
  contents: read
```

这份声明放在文件末尾，不放在顶部的 `name:` 之后。每个门禁都会把下方每一行往下推，而仓库里已有按行号引用这些工作流的句子，一共七处：`patches/ios16-ipc-message-number-translation.patch` 引用 `build-webkit.yml` 的一处行号（`77`），它的 `-626` 双胞胎引用两处（`77` 与 `706-707`），`docs/ios16-patched-dyld-install-and-verify.md` 引用 `basebin-build.yml` 的三处行号，本文第 4 节引用 `build-jsc-27-probe.yml` 的 `runs-on` 那一行。在 `name:` 之后插入三行会把这些行号整体移动，`scripts/check-workflow-anchors.py` 随即对这七处各报一条 finding，`Result: FAIL (7 finding(s))`。放在文件末尾时下方没有被引用的行，行号一个都不动，该检查器在改动后仍 `Result: PASS`。

YAML 里顶层键的先后不影响语义，GitHub 读的是映射而不是行序，所以末尾这份块与写在顶部等价。它属于最上层的映射：与 `jobs:` 同缩进、前面不接任何列表项，所以不会被读成某个 step 的键。

真的需要更高权限的 job 应当写在 `jobs.<job_id>.permissions` 下，顶层这份默认值继续压住其余 job；当前五份文件没有这样的 job，因此没有一条 job 级声明。

`scripts/test-check-workflow-context-availability.py` 读真实的 `.github/workflows/` 目录，后缀取检查器自己的 `WORKFLOW_SUFFIXES`（`*.yml` 与 `*.yaml` 两种，GitHub 两种都加载），要求每份文件都有顶层 `permissions:`，且值恰好是 `{contents: read}`，缺块、空块、更宽的作用域各自失败。它读的是目录而不是写死的文件名列表，所以新增第六份工作流却没写这份块时，这个用例会在下一次运行时失败，不需要有人改脚本；只看 `*.yml` 的话，新增的 `.yaml` 工作流会被放过，那正是这份守卫要拦的形状。另有一组用例把树复制到临时目录后种一份第六工作流，分别钉住「没有块」「`contents: write`」「空块」三种失败与「job 级例外」那种通过，再为 `.yaml` 种三份：没有块、`contents: write`、`contents: read`，钉住放宽后缀后既不漏判也不误判。目录里一份工作流都没有时这个用例失败，所以更宽的通配符不会变成空转。
