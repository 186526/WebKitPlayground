# 脱敏检查覆盖哪些树，以及设备地址的写法

`packaging/scan-secrets.py` 是仓库的脱敏检查：它按五条规则读一遍给定的根路径，读到内网地址或口令字面量就停下构建。`packaging/build-override-deb.sh` 的第 10 步在打 deb 之前调用它，CI 的 `Refuse a package that names a private address or a credential` 步骤在拉取 WebKit 源码之前用同一组根路径再跑一次。本文记录覆盖范围、设备地址的占位符写法，以及为什么根路径清单本身也有测试。

## 覆盖的四个树

| 根路径 | 内容 | 为什么在内 |
| --- | --- | --- |
| `packaging/` | deb 的载荷、`DEBIAN/control`、构建与测试脚本 | 直接打进包里 |
| `pages/` | gh-pages 探测站 | 发布到公网 |
| `scripts/` | 主机侧探测、打包与门禁脚本 | 发布在仓库里，且大量记录设备地址与操作步骤 |
| `docs/` | 全部记录文档 | 同上；这也是当前命中最多的一棵树 |

`docs/` 按整个目录传，所以 `docs/webkit-override.md` 与 `docs/webkit-override-agent.md` 不再单独列为根路径。早期版本只把这四个树里的三个目录加两份文档传给扫描器，`scripts/` 与 `docs/` 从来没有被扫过，而扫描器的模块说明当时写的是「扫描 packaging/ 与 pages/」。命中的内容不是凭据，是测试设备的局域网地址；真正的问题是门禁声明的范围与实际范围不一致。

以下树不在覆盖范围内，理由是它们不随 deb 或 gh-pages 发布：

- `tools/`——设备侧工具的源码，含 `tools/idevice-webkit/src/claim_images.c` 与 `tools/basebin-resign/README.md` 两处设备地址记录，今天仍会命中。
- `ct/`——嵌套的上游 WebKit 检出，不参与本仓库的门禁。
- `dopamine-basebin/`——上游 basebin 补丁与逻辑校验工具。
- `patches/`——应用补丁前的上游源码，60 个文件，内容随上游走。
- 仓库根文件——`README.md`、`AGENTS.md` 等，由 `packaging/build-override-deb.sh` 自身的断言覆盖。

扩展范围只需改一处：`packaging/build-override-deb.sh` 第 10 步的命令行。CI 那一步与它重复同一组根路径，`scripts/test-scan-secrets.py` 从构建脚本里解析出清单并对四个树各断言一次，掉一棵树就会让测试失败。

## 五条规则

| 规则 | 匹配内容 |
| --- | --- |
| `内网地址` | `192.168.` 开头的四段局域网地址 |
| `热点地址` | iPhone 关联模式网段的四段地址 |
| `私有地址` | `10.` 开头的四段地址 |
| `疑似口令赋值` | `pass`、`password`、`passwd`（可带 `sudo_` 前缀）后跟 `=` 与六位以上的非空白内容 |
| `内联口令` | `sudo -S` 与 here-string 重定向出现在同一行 |

规则写在脚本里而不是命令行上，脚本自身在扫描时被豁免，避免规则字面量把自己扫出来。本文因此不抄写具体的地址与命令行字样，只描述它们的形状；需要看原文时读 `packaging/scan-secrets.py` 的 `RULES`。不为让某棵树通过而收窄规则。

## 设备地址的占位符

设备是 iPad Pro 11 英寸 M2（`iPad14,4`）、iPadOS 16.1。它的局域网地址随网络变化，记录里先后出现过两个 `.135` 与 `.136` 结尾的地址，接手机热点时落在热点网段。文档与脚本一律写成占位符：

| 占位符 | 代替 |
| --- | --- |
| `<device-ip>` | 设备在当前局域网里的地址，随网络变化 |
| `<hotspot-ip>` | 手机热点网段里的设备地址 |

写成 `mobile@<device-ip>` 这样保留用户名与 `@` 的形式，句子仍然可以照着读，测量记录也仍然成立：读数属于那台设备，不属于某个具体地址。需要写清测量设备时，紧接着写型号与系统版本，例如「在 iPad14,4（iPadOS 16.1）上测得」，而不是把地址当成设备的标识。

### 脚本里不能用尖括号占位符

`<` 在 shell 里是重定向，未加引号的 `--ssh-target mobile@<device-ip>` 会被解析成一次重定向而不是一个参数，`bash: device-ip: No such file or directory`。所以 shell 代码里用保留的不解析域名：

- `mobile@device.invalid`——`.invalid` 由 RFC 2606 保留，永远不解析，读代码的人一眼知道它是占位符。

`scripts/probe-webkit-override-endpoints.sh` 的 `--ssh-target` 没有默认值。旧版默认值是记录时的那个局域网地址，设备换址后每次不带参数的运行都在第一次 ssh 失败；现在不带 `--ssh-target` 也不设 `PROBE_SSH_TARGET` 时，脚本在参数解析阶段就以「no ssh target」报错并退出 2，错误信息直接给出两个选项。

`scripts/probe-override-harness/run.sh` 传 `mobile@device.invalid`，它替换掉的是 ssh 桩程序，域名不会被解析。

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 至少读到一个文件，且没有命中任何规则 |
| 1 | 有命中，逐个打印 `文件:行号: 规则: 内容` |
| 2 | 调用本身有问题：根路径不存在、根路径既不是目录也不是普通文件、根路径以 `-` 开头，或者所有根路径加起来一个文件也没读到 |

2 与 1 分开，是因为这两种失败要改的东西不同。1 要清掉命中的内容，2 是检查自己没跑起来，清内容是白费工夫。

## 根路径的三种形态

- 目录：遍历其下的普通文件，跳过 `.git`、`__pycache__`、`node_modules` 三个目录和后缀属于 `.pyc`、`.deb`、`.png`、`.jpg`、`.woff`、`.woff2` 的文件。包载荷里指向未安装框架的悬空符号链接也在遍历时跳过。
- 普通文件：直接读这一个文件。
- 其他：不存在、是设备文件或管道、是以 `-` 开头的旗标，一律在扫描开始前报出该根路径并以 2 退出。`--help` 因此不会被当成根路径。

所有根路径的文件数合计为 0 时以 2 退出，并把每个根路径的文件数报到 stderr。一个没有读到文件的检查没有验证任何事情，所以它不能与「读完全部且干净」共享退出码 0。

## 测试

`python3 scripts/test-scan-secrets.py` 覆盖：

- 四个覆盖树各植入一个局域网地址，一次运行里逐棵断言非零退出并报出植入了地址的那个文件；
- `scripts/` 与 `docs/` 各自单独作为根路径时也命中，证明它们是被点名覆盖的，不是搭 `packaging/` 的便车；
- 从 `packaging/build-override-deb.sh` 解析根路径清单，断言四个树都在同一次调用里，且两份 override 文档不再单独列出；
- 四个覆盖树的干净副本通过，且通过行报出四个文件；
- 真实检出按同一组根路径通过，且读数非零。

把清单里的 `scripts` 与 `docs` 删掉再跑，第三项会失败并把解析到的清单打印出来，这就是这套断言存在的理由。
