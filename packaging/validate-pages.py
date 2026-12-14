#!/usr/bin/env python3
"""发布前校验 pages/ 里两份站点数据文件，判据取自 docs/webkit-override-agent.md。

packaging/publish-pages.sh 在造 gh-pages 提交之前调用本脚本。缺一个数据文件时它自己
就退出 1；文件在但内容抄错了，由本脚本以 1 退出并点名文件与第一条不成立的地方。
两处都发生在提交对象创建之前，所以 gh-pages 不会带上半个站点。

pages/catalog.json 的判据：

  probes 有 63 条，id 互不重复；
  safari 与 safariIos 各 51 行，版本号互不重复；
  每一行的 features 恰好覆盖 63 个 probe id，不多不少。

「恰好」是两侧都查：少一个键时页面对该 probe 没有读数，多一个键说明行里写了一个
probes 没有声明的 id，两种都是抄错。probe 数与分组数另由 scripts/test-matcher.mjs
钉住，这里只查发布出去的那份文件自己是否自洽。

pages/macos-availability.json 的判据：

  顶层是 releases 对象，有 23 个键；
  每个键是发布说明标题里的 Safari 版本，去掉末尾 .0 后必须能在 catalog.json 的
  safari 版本号里找到（pages/index.html 的 macosNames() 就是这么归一化后比对的）；
  每条的 macos 是数组，每一项都必须在同一条的 quote 里逐字出现。

最后一条是本文件唯一的语义检查：macos 名字是人从发布说明抄的，quote 是原文，
名字不在自己的 quote 里就说明抄错了版本或抄错了平台名。

退出码：0 通过并打印两项读数，1 有文件不成立（点名文件与第一条违规），
2 文件缺失或调用本身有问题。

用法：python3 packaging/validate-pages.py [pages 目录]
回归测试：python3 scripts/test-validate-pages.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

DEFAULT_PAGES = Path(__file__).resolve().parent.parent / "pages"

PROBE_COUNT = 63
TABLE_COUNT = 51
RELEASE_COUNT = 23


def load(pages: Path, name: str) -> tuple[object, str | None, int]:
    """读 pages/<name>，返回 (数据, 失败说明, 失败时的退出码)。

    读不到文件是调用环境的问题，以 2 退出；文件在但不是合法 JSON 属于数据判据之一，
    与其它违例一样以 1 退出，并且同样点名文件。
    """
    path = pages / name
    if not path.is_file():
        return None, f"{path}: 缺文件", 2
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return None, f"{path}: 读不了：{error}", 2
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        return None, f"{path}: 不是合法 JSON：{error}", 1
    if not isinstance(value, dict):
        return None, f"{path}: 顶层不是对象", 1
    return value, None, 0


def check_catalog(data: dict) -> tuple[str | None, str | None]:
    """返回 (第一条违规, 通过时的读数)。"""
    probes = data.get("probes")
    if not isinstance(probes, list):
        return "probes 不是数组", None
    if len(probes) != PROBE_COUNT:
        return f"probes 有 {len(probes)} 条，判据是 {PROBE_COUNT} 条", None
    ids = [probe.get("id") if isinstance(probe, dict) else None for probe in probes]
    for position, probe_id in enumerate(ids, 1):
        if not isinstance(probe_id, str):
            return f"probes 里第 {position} 条的 id 不是字符串", None
    if len(set(ids)) != len(ids):
        duplicated = sorted({i for i in ids if ids.count(i) > 1})
        return f"probes 的 id 重复：{', '.join(duplicated)}", None

    for table in ("safari", "safariIos"):
        rows = data.get(table)
        if not isinstance(rows, list):
            return f"{table} 不是数组", None
        if len(rows) != TABLE_COUNT:
            return f"{table} 有 {len(rows)} 行，判据是 {TABLE_COUNT} 行", None
        versions = [row.get("version") if isinstance(row, dict) else None for row in rows]
        for position, version in enumerate(versions, 1):
            if not isinstance(version, str):
                return f"{table} 里第 {position} 行没有字符串 version", None
        if len(set(versions)) != len(versions):
            return f"{table} 的版本号重复", None
        for row, version in zip(rows, versions):
            features = row.get("features")
            if not isinstance(features, dict):
                return f"{table} {version} 的 features 不是对象", None
            missing = [probe_id for probe_id in ids if probe_id not in features]
            if missing:
                return f"{table} {version} 的 features 缺 {len(missing)} 个 probe：{', '.join(missing)}", None
            unknown = [key for key in features if key not in ids]
            if unknown:
                return f"{table} {version} 的 features 有 {len(unknown)} 个 probes 未声明的 id：{', '.join(unknown)}", None

    return None, f"catalog.json：probes {len(ids)} 条，safari 与 safariIos 各 {TABLE_COUNT} 行"


def check_macos(data: dict, safari_versions: list[str]) -> tuple[str | None, str | None]:
    releases = data.get("releases")
    if not isinstance(releases, dict):
        return "releases 不是对象", None
    if len(releases) != RELEASE_COUNT:
        return f"releases 有 {len(releases)} 个键，判据是 {RELEASE_COUNT} 个", None

    for key in releases:
        normalised = key[:-2] if key.endswith(".0") else key
        if normalised not in safari_versions:
            return f"releases 的键 {key} 去掉末尾 .0 后不在 catalog.json 的 safari 版本里", None
        entry = releases[key]
        if not isinstance(entry, dict):
            return f"releases[{key}] 不是对象", None
        quote = entry.get("quote")
        macos = entry.get("macos")
        if not isinstance(quote, str):
            return f"releases[{key}] 没有 quote 字符串", None
        if not isinstance(macos, list):
            return f"releases[{key}] 的 macos 不是数组", None
        for name in macos:
            if not isinstance(name, str) or name not in quote:
                return f"releases[{key}] 的 macos 名字 {name!r} 不在自己的 quote 里", None

    return None, f"macos-availability.json：releases {len(releases)} 个键"


def report(problem: str, status: int) -> int:
    """打印一条失败说明并返回退出码；调用环境的问题是 stderr，数据违例是 stdout。"""
    stream = sys.stdout if status == 1 else sys.stderr
    stream.write(problem + "\n")
    return status


def main(argv: list[str]) -> int:
    if len(argv) > 2:
        sys.stderr.write("用法：validate-pages.py [pages 目录]\n")
        return 2
    pages = Path(argv[1]) if len(argv) == 2 else DEFAULT_PAGES

    catalog, problem, status = load(pages, "catalog.json")
    if problem is not None:
        return report(problem, status)
    violation, reading = check_catalog(catalog)
    if violation is not None:
        print(f"{pages / 'catalog.json'}: {violation}")
        return 1
    catalog_reading = reading

    safari_versions = [row["version"] for row in catalog["safari"]]
    macos, problem, status = load(pages, "macos-availability.json")
    if problem is not None:
        return report(problem, status)
    violation, reading = check_macos(macos, safari_versions)
    if violation is not None:
        print(f"{pages / 'macos-availability.json'}: {violation}")
        return 1

    print(f"站点数据通过：{catalog_reading}；{reading}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
