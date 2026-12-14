# 被 source，不单独执行。套件删掉 SIM_ROOT 整棵树之前用它拒绝那些一旦传错
# 就会删到宿主的取值，并把被拒绝的原值打进 stderr。
#
#   . "$HERE/sim-root-guard.sh"
#   require_safe_sim_root "$SIM_ROOT" || exit 1
#
# 只用 bash 内建与字符串展开，所以 bash 与 Python 测试都能在不装 dpkg、不跑
# unshare、不需要 deb 的情况下直接 source 它。展开里不出现数组：macOS 自带的
# bash 3.2 在 `set -u` 下读空数组会被当成未定义变量，而套件的测试在
# build-webkit.yml 的 macOS runner 上跑。
#
# 拒绝：空值、相对路径、规范化之后是根目录（/、//、/tmp/..）、只有一层目录的
# 路径（/tmp、/home）、仓库根与 $HOME 本身及其上级目录。
# 接受：$HERE/../../.tmp/override-sim 这个默认值、/tmp/<x>/sim 这类至少两层、
# 又不包含仓库根或 $HOME 的绝对路径。`..` 在路径中间照常参与规范化。

sim_root_reject() {
  printf "拒绝 SIM_ROOT='%s'：%s\n" "$1" "$2" >&2
}

require_safe_sim_root() {
  local value=${1-}
  local component rest normalized repo_root home_root

  if [ -z "$value" ]; then
    sim_root_reject "$value" "值为空"
    return 1
  fi
  case $value in
    /*) ;;
    *)
      sim_root_reject "$value" "不是绝对路径"
      return 1
      ;;
  esac

  # 逐段规范化：丢掉空段与 `.`，`..` 回退一段，已经在根目录时留在根目录。
  # 只看 `${rest%%/*}` 与 `${rest#*/}` 两种截取，不对变量做单词切分，所以值里
  # 带 `*` 或空格时不会被宿主的目录或词法规则改写。
  rest=${value#/}
  normalized=
  while [ -n "$rest" ]; do
    case $rest in
      */*) component=${rest%%/*}; rest=${rest#*/} ;;
      *) component=$rest; rest= ;;
    esac
    case $component in
      ''|.) ;;
      ..) normalized=${normalized%/*} ;;
      *) normalized=$normalized/$component ;;
    esac
  done

  if [ -z "$normalized" ]; then
    sim_root_reject "$value" "规范化之后是根目录"
    return 1
  fi
  case $normalized in
    /*/*) ;;
    *)
      sim_root_reject "$value" "只有一层目录，删除它会清空一个顶层目录"
      return 1
      ;;
  esac

  repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
  case $repo_root in
    "$normalized"|"$normalized"/*)
      sim_root_reject "$value" "与仓库根相同或是它的上级目录"
      return 1
      ;;
  esac

  if [ -n "${HOME:-}" ] && [ -d "$HOME" ]; then
    home_root=$(cd "$HOME" && pwd -P)
    case $home_root in
      "$normalized"|"$normalized"/*)
        sim_root_reject "$value" "与 \$HOME 相同或是它的上级目录"
        return 1
        ;;
    esac
  fi

  return 0
}
