#!/usr/bin/env bash
# 把 pages/ 发布成一个孤儿提交，供 gh-pages 分支使用。
#
#   bash packaging/publish-pages.sh            # 只打印 sha，不推
#   bash packaging/publish-pages.sh --push     # 推到 origin 的 gh-pages
#
# 默认 dry-run：只在本地的对象库里造出提交，工作区与当前分支都不动。
# 站点目录没有 .nojekyll 也没关系：文件名不带下划线。
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
PAGES=$REPO/pages
BRANCH=gh-pages

[ -d "$PAGES" ] || { echo "缺目录：$PAGES" >&2; exit 1; }
[ -f "$PAGES/index.html" ] || { echo "缺文件：$PAGES/index.html" >&2; exit 1; }
[ -f "$PAGES/catalog.json" ] || { echo "缺文件：$PAGES/catalog.json" >&2; exit 1; }
[ -f "$PAGES/detectors.js" ] || { echo "缺文件：$PAGES/detectors.js" >&2; exit 1; }
[ -f "$PAGES/matcher.js" ] || { echo "缺文件：$PAGES/matcher.js" >&2; exit 1; }

push=0
case "${1:-}" in
  "") ;;
  --push) push=1 ;;
  *) echo "未知参数：$1" >&2; exit 2 ;;
esac

cd "$REPO"
tmp_index=$(mktemp "${TMPDIR:-/tmp}/pages-index.XXXXXX")
trap 'rm -f "$tmp_index"' EXIT
export GIT_INDEX_FILE=$tmp_index

# 空白索引里先放一棵空树，再逐个写入 blob，目录结构由路径本身表达。
git read-tree --empty
while IFS= read -r -d '' file; do
  relative=${file#"$PAGES"/}
  blob=$(git hash-object -w "$file")
  git update-index --add --cacheinfo "100644,$blob,$relative"
done < <(find "$PAGES" -type d -name __pycache__ -prune -o -type f -not -name '*.pyc' -print0 | sort -z)

tree=$(git write-tree)
commit=$(printf 'Publish version probe site\n\nTree built from pages/ by packaging/publish-pages.sh.\n' |
  git commit-tree "$tree")

echo "tree   $tree"
echo "commit $commit"
echo "文件   $(git ls-tree -r --name-only "$tree" | tr '\n' ' ')"

if [ "$push" -eq 0 ]; then
  echo ""
  echo "dry-run：没有推送。要发布请跑 bash packaging/publish-pages.sh --push"
  exit 0
fi

git push --force origin "$commit:refs/heads/$BRANCH"
echo "已推送 $commit 到 origin/$BRANCH"
