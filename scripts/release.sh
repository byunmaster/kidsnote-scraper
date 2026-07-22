#!/bin/zsh
set -euo pipefail

# 버전을 올리고 커밋·태그·푸시하는 릴리스 스크립트.
# ↑↓ 로 patch/minor/major 를 고르면 pyproject.toml 버전을 올리고,
# vX.Y.Z 태그를 만들어 origin/main 으로 푸시한다.
# 태그가 push 되면 GitHub Actions 가 macOS/Windows 를 빌드해 Release 를 만든다.

cd "${0:A:h}/.."
REPO_ROOT="$(pwd)"

# ─── Guards ───
CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$CURRENT_BRANCH" != "main" ]]; then
  echo "❌ main 브랜치에서만 실행 가능합니다. 현재: $CURRENT_BRANCH"
  exit 1
fi

if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "❌ 커밋되지 않은 변경사항이 있습니다. 커밋 또는 stash 후 다시 실행하세요."
  exit 1
fi

echo "📡 origin/main 최신 상태 확인..."
git fetch origin main --quiet
if [[ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]]; then
  echo "❌ 로컬 main 이 origin/main 과 다릅니다. pull/push 후 다시 실행하세요."
  exit 1
fi

# ─── 최신 태그 조회 (v 접두사 제거 후 파싱) ───
LATEST_TAG="$(git tag -l --sort=-v:refname | head -n 1)"
LATEST_TAG="${LATEST_TAG:-v0.0.0}"
LATEST_NUM="${LATEST_TAG#v}"
IFS='.' read -r -A VERSION_PARTS <<< "$LATEST_NUM"
MAJOR="${VERSION_PARTS[1]}"
MINOR="${VERSION_PARTS[2]}"
PATCH="${VERSION_PARTS[3]}"

# 미리보기 버전 계산
PATCH_VERSION="${MAJOR}.${MINOR}.$((PATCH + 1))"
MINOR_VERSION="${MAJOR}.$((MINOR + 1)).0"
MAJOR_VERSION="$((MAJOR + 1)).0.0"

BUMP_LABELS=("patch" "minor" "major")
BUMP_PREVIEWS=("$PATCH_VERSION" "$MINOR_VERSION" "$MAJOR_VERSION")

# ─── 화살표 키 선택 UI ───
select_bump() {
  local selected=1 total=${#BUMP_LABELS[@]}

  _draw() {
    if (( ${1:-0} )); then
      printf "\033[%dA" "$total"
    fi
    for i in {1..$total}; do
      printf "\033[2K"
      if (( i == selected )); then
        printf "\033[36m❯ %-6s\033[0m \033[37m%s\033[0m\n" "${BUMP_LABELS[$i]}" "${BUMP_PREVIEWS[$i]}"
      else
        printf "  %-6s \033[2m%s\033[0m\n" "${BUMP_LABELS[$i]}" "${BUMP_PREVIEWS[$i]}"
      fi
    done
  }

  echo "현재 버전: $LATEST_TAG"
  echo "버전 bump 선택 (↑↓ 이동, Enter 선택)"

  tput civis
  _draw 0

  local _key="" old_tty
  old_tty=$(stty -g </dev/tty 2>/dev/null) || true
  stty isig </dev/tty 2>/dev/null || true
  trap 'tput cnorm; stty "$old_tty" </dev/tty 2>/dev/null; echo ""; exit 1' INT

  while true; do
    read -rsk1 _key </dev/tty
    if [[ "$_key" == $'\e' ]]; then
      read -rsk1 _key </dev/tty
      if [[ "$_key" == "[" ]]; then
        read -rsk1 _key </dev/tty
        case "$_key" in
          A) (( selected > 1 )) && (( selected-- )) ;;
          B) (( selected < total )) && (( selected++ )) ;;
        esac
      fi
      _draw 1
    elif [[ "$_key" == $'\n' || "$_key" == $'\r' || "$_key" == "" ]]; then
      break
    fi
  done

  tput cnorm
  stty "$old_tty" </dev/tty 2>/dev/null || true
  trap - INT

  SELECTED_BUMP="${BUMP_LABELS[$selected]}"
  SELECTED_VERSION="${BUMP_PREVIEWS[$selected]}"
}

select_bump

echo ""
echo "선택: $SELECTED_BUMP → v$SELECTED_VERSION"
echo ""
read "REPLY?릴리즈를 진행할까요? (Y/n) "
if [[ -n "$REPLY" && ! "$REPLY" =~ ^[yY]$ ]]; then
  echo "중단됨."
  exit 1
fi
echo ""

TAG="v$SELECTED_VERSION"

# ─── pyproject.toml 버전 동기화 ───
echo "📝 pyproject.toml version → $SELECTED_VERSION"
python3 - "$SELECTED_VERSION" <<'PY'
import pathlib, re, sys
version = sys.argv[1]
p = pathlib.Path("pyproject.toml")
text = p.read_text(encoding="utf-8")
new, n = re.subn(r'(?m)^version = ".*"', f'version = "{version}"', text, count=1)
if n != 1:
    sys.exit("pyproject.toml 에서 version 줄을 찾지 못했습니다.")
p.write_text(new, encoding="utf-8")
PY

# ─── 커밋 + 태그 + 푸시 ───
echo "📦 커밋 생성..."
git add pyproject.toml
git commit -m "chore: release $TAG"

echo "🏷️  태그 생성: $TAG"
git tag -a "$TAG" -m "chore: release $TAG"

echo "🚀 origin/main 으로 푸시 (--follow-tags)..."
git push --follow-tags origin main

echo ""
echo "✅ 릴리즈 완료: $TAG"
echo "   https://github.com/byunmaster/kidsnote-downloader/releases/tag/$TAG"
