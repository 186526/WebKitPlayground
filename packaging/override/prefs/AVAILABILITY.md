# 偏好 bundle 可用的 Preferences 私有类

这份清单来自设备实测，不是推测。写控制器之前先看这一页。

## 判据来源

在设备上起一个加载了 `Preferences.framework` 的 `python3` 进程，用 `objc_getClassList`
枚举全部 19836 个类（`PS` 前缀 219 个），再用 `objc_getClass` 逐个确认。

```
/var/jb/usr/bin/python3 -c '... objc_getClassList ...'
```

`Preferences.framework` 的二进制只在 dyld 共享缓存里，磁盘上没有，`rabin2` 静态枚举不可用。

## 存在并且已在实际渲染中使用

| 类 | 用法 |
| --- | --- |
| `PSListController` | 页面基类 |
| `PSSpecifier` | 每个单元格一个 |
| `PSTableCell` | 只读状态行、可点行、按钮行全部用它 |
| `PSEditableTableCell` | L2-A 的搜索框 |
| `PSSwitchTableCell` | 类存在，但按 specifier 构造出来的实例实际是 `PSTableCell`，`accessoryView` 为 nil，开关行不能用它；开关统一用 `PSTableCell` 自挂 `UISwitch` 加 target-action |

`PSTableCell` 的构造函数是 `-initWithStyle:reuseIdentifier:specifier:`，框架在渲染时调用
`-refreshCellContentsWithSpecifier:` 填 `textLabel.text`。`detailTextLabel` 属性存在且可写，
但 refresh 不填它，specifier 的 `value` 属性也不会映射过去；状态值统一挂到 `accessoryView`
上的右对齐 `UILabel`。

## 不存在，不要声明

`PSGroupCell`、`PSButtonCell`、`PSStaticTextCell`、`PSTitleValueCell`、`PSEditTextCell`、
`PSSwitchCell`、`PSMultiValueSpecifier`、`PSChildPaneSpecifier`。

这八个类在 `objc_getClassList` 的结果里都没有，`rabin2 -qs` 在
`/System/Library/PrivateFrameworks/Preferences.framework/Preferences` 与
`PreferencesUI.framework` 里也搜不到符号。声明它们会让 `dyld` 在加载阶段报
`symbol not found in flat namespace '_OBJC_CLASS_$_PSButtonCell'`。

`+[PSSpecifier groupSpecifierWithName:]` 与 `+emptyGroupSpecifier` 确实可用，它们产出的
分组行不需要 `PSGroupCell` 参与。

## 形态约束（实测）

设备上 8 个能在设置里加载的 bundle 全部是 **arm64e fat、`MH_DYLIB`、带 `LC_CODE_SIGNATURE`**。
`-bundle`（`MH_BUNDLE`）没有成功先例：本机实验产物 `wkoexp.bundle` 是 arm64 thin
`MH_BUNDLE`，Settings 进程的 `image list` 里查到 0 次，它从未被加载。

所以编译用 `-dynamiclib`，目标 `arm64-apple-ios16.0`。签名不能省：没有签名时 dyld 报
`mapped file has no cdhash, completely unsigned? Code has to be at least ad-hoc signed.`，
所以产物靠编译器默认的 ad-hoc 签名落地，构建脚本不额外调 `ldid`。

## 替代做法

- **搜索框**：`PSEditableTableCell`（`OpenSshPort` 与 `podsgrantsettings` 已实证）。
- **显示范围（三选项）**：三行 `PSTableCell`，选中行挂
  `UITableViewCellAccessoryCheckmark`，点一行改写控制器内存态后按新数组调
  `-setSpecifiers:` 重建分组索引。
- **只读状态行**：`PSSpecifier` 配 `PSTableCell`，状态文本放进 specifier 的自定义属性，
  在 `-tableView:cellForRowAtIndexPath:` 里设成 `accessoryView` 的文本。
- **按钮行**：`PSSpecifier` 配 `PSTableCell`，在 `-tableView:didSelectRowAtIndexPath:`
  里按 specifier 的属性派发动作。
- **分组标题**：`+[PSSpecifier groupSpecifierWithName:]`，不要写 `PSGroupCell`。

## 写回 specifiers 的方式

`PSListController` 的 `-loadView` 直接读 `_specifiers` ivar 建分组索引，不走
`-specifiers` 取值。所以必须覆写 `-loadView`，在 `[super loadView]` 之前把这个 ivar 写上，
否则 `numberOfSections` 恒为 0，随后触发
`Requested the number of rows for section (0) which is out of bounds`。写法见
`WKOPrefsModel.m` 的 `WKOBaseListController -loadView`。

用 `class_copyMethodList` 读 `PSListController` 的方法表，`-setSpecifiers:` 与
`-reloadSpecifiers` 都存在。两者的差别在分组索引：`-reloadSpecifiers` 只刷新表格，
调用后 `numberOfSections` 会变成 0；`-setSpecifiers:` 会重建分组索引。切筛选条件与搜索后
保持分组只能用后者，写法见 `WKOBaseListController -refreshSpecifiers`。

早前用 `ctypes` 探针测 `respondsToSelector:` 得到「不存在」是误判：探针把选择器名按
`NSString` 传给了 `BOOL` 返回的 C 函数，签名不匹配，返回值读出来恒为假。

## 验证手段的限制

**不要用 `lldb image lookup` 查这些类是否存在。** 实测：`lldb -b -o "process attach
--pid <Settings pid>" -o "image lookup -n OBJC_CLASS_\$_PSListController"` 会挂起，
被 `timeout` 杀掉后目标进程留在 `STAT=Ts`（停止态），必须 `kill -CONT <pid>` 才恢复。

设备上唯一安全的 lldb 用法是 `image list`：attach 之后立刻 `detach`，并且每次 attach
后用 `ps -o pid,stat -p <pid>` 确认目标不是 `T`，是 `T` 就 `kill -CONT <pid>`。
