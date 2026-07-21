# kidsnote-scraper

키즈노트(KidsNote)의 **알림장·앨범**에 올라온 아이 **사진·동영상**을 한 번에 내려받는 스크래퍼입니다.

키즈노트 웹/앱이 내부적으로 사용하는 JSON API를 그대로 호출해서, 로그인한 계정에 연결된 아이별로 콘텐츠를 순회하며 첨부된 원본 이미지와 고화질 영상을 폴더 구조로 정리해 저장합니다.

**두 가지 방식**으로 쓸 수 있습니다:
- **GUI(데스크톱 앱)** — 터미널이 낯선 분용. 아이디/비번 입력 → 콘텐츠 선택 → 클릭 한 번.
- **CLI(명령줄)** — 자동화·반복 실행에 편리.

> **개인 백업 용도로만 사용하세요.** 본인 자녀의 자료를, 본인 계정으로 로그인해서 내려받는 것을 전제로 합니다. 키즈노트는 공식 API를 제공하지 않으므로 엔드포인트가 예고 없이 바뀔 수 있습니다. 서버에 부담을 주지 않도록 요청 간 지연이 기본 적용되어 있습니다.

## 설치

Python 3.10 이상이 필요합니다.

```bash
git clone <이 저장소 URL>
cd kidsnote-scraper
python3 -m venv .venv && source .venv/bin/activate
pip install -e .          # kidsnote-scraper 명령이 설치됩니다
```

설치 후에는 `python -m kidsnote_scraper ...` 대신 `kidsnote-scraper ...` 로 실행할 수 있습니다. (아래 예시는 두 방식 모두 동작합니다.)

## GUI(데스크톱 앱)

터미널 없이 쓰고 싶다면 GUI를 사용하세요. 아이디·비밀번호를 입력하고 콘텐츠를 골라 버튼만 누르면 됩니다.

```bash
pip install -e ".[gui]"     # pywebview 포함 설치
kidsnote-scraper gui        # 또는 kidsnote-scraper-gui
```

창에서: **로그인 → 받을 아이/콘텐츠 선택 → 저장 위치 지정 → 다운로드 시작.** 진행률과 로그가 실시간으로 표시되고, 끝나면 저장 폴더를 바로 열 수 있습니다. (기본 저장 위치는 `~/Downloads/kidsnote_download`)

> 비개발자용 **실행파일(.app/.exe)** 은 추후 [Releases](../../releases)에 올릴 예정입니다. 그러면 파이썬 설치 없이 내려받아 더블클릭으로 실행할 수 있습니다.

## 로그인 정보 설정 (CLI)

`.env.example`을 `.env`로 복사한 뒤 값을 채웁니다. (`.env`는 `.gitignore`에 포함되어 커밋되지 않습니다.)

```bash
cp .env.example .env
# .env 를 열어 아이디/비밀번호 입력
```

또는 실행할 때 `--username` / `--password` 로 직접 넘겨도 됩니다.

## 사용법

```bash
# 1) 연결된 아이 목록 확인
python -m kidsnote_scraper children

# 2) (권장) 콘텐츠 타입별 API 엔드포인트가 유효한지 자동 탐색
python -m kidsnote_scraper discover

# 3) 알림장 + 앨범 사진·동영상 다운로드 (기본값)
python -m kidsnote_scraper download --out ./내려받기

# 알림장만 받고 싶다면
python -m kidsnote_scraper download --types report

# 특정 날짜 이후만, 첨부파일(문서 등)까지, 특정 아이만
python -m kidsnote_scraper download --since 2025-03-01 --include-files --children 12345
```

### 주요 옵션 (`download`)

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `--types` | 대상 콘텐츠. `report`(알림장), `album`(앨범) 중 쉼표 구분 | `report,album` |
| `--out`, `-o` | 저장 폴더 | `./kidsnote_download` |
| `--children` | 특정 아이 id만 (쉼표 구분) | 전체 |
| `--since` | 이 날짜(YYYY-MM-DD) 이후 항목만 | 전체 |
| `--workers` | 동시 다운로드 수 | 4 |
| `--delay` | 요청 간 지연(초) | 0.3 |
| `--include-files` | 사진·영상 외 첨부파일도 받기 | 끔 |
| `--overwrite` | 이미 받은 파일도 다시 받기 | 끔 |
| `--no-date` | 파일 날짜·EXIF 촬영일 보정을 끔(원본 그대로) | 끔(보정 켜짐) |
| `--no-discover` | 엔드포인트 자동 탐색을 끄고 기본 경로 사용 | 끔(탐색 켜짐) |

## 저장 구조

```
kidsnote_download/
└─ 홍길동/                      # 아이 이름 (계정에 아이가 여러 명일 수 있음)
   ├─ 알림장/
   │  └─ 2025-05-01_즐거운소풍/   # 날짜_제목
   │     ├─ metadata.json      # 항목 원본 데이터
   │     ├─ content.txt        # 본문 텍스트
   │     ├─ 111.jpg
   │     ├─ 112.jpg
   │     └─ video_5.mp4
   └─ 앨범/
      └─ 2025-05-03_봄소풍/
         └─ ...
```

폴더명은 `날짜_제목`이며, 같은 날짜·제목이 서로 다른 항목과 겹치는 드문 경우에만 뒤에 항목 id를 붙여 구분합니다(예: `2025-05-03_봄소풍_54321`).

이미 내려받은 파일은 **크기를 비교해 자동으로 건너뜁니다.** 그래서 주기적으로 다시 실행하면 새 항목만 추가로 받습니다.

### 파일 날짜 보정

키즈노트(카카오 CDN)가 업로드 과정에서 사진의 EXIF 촬영일을 지우는 경우가 있어, 사진앱에서 날짜별 정렬이 어긋날 수 있습니다. 그래서 다운로드 후 **항목 날짜(한국 시간)로 자동 보정**합니다:

- **파일 수정시각(mtime)** → 항목 날짜로 (모든 파일)
- **JPEG EXIF 촬영일** → 촬영일이 **없을 때만** 주입 (기존 EXIF는 그대로 보존)

이미 받아둔 파일도 다시 실행하면 보정됩니다(EXIF는 없는 것만 채우므로 안전). 원본을 손대지 않으려면 `--no-date` 를 쓰세요.

## 프로젝트 구조

PyPA 권장 **src layout**을 따릅니다.

```
kidsnote-scraper/
├─ pyproject.toml          # 패키지 메타데이터 · 의존성 · 콘솔 명령 · ruff 설정
├─ README.md
├─ LICENSE
├─ .env.example
└─ src/
   └─ kidsnote_scraper/
      ├─ client.py         # 로그인 · API 호출 · 파일 다운로드
      ├─ scraper.py        # 콘텐츠 순회 · 첨부 추출 · 폴더 정리 (진행 콜백 지원)
      ├─ cli.py            # 명령줄 인터페이스
      ├─ __main__.py       # python -m kidsnote_scraper 진입점
      └─ gui/              # pywebview 데스크톱 앱
         ├─ app.py         # 네이티브 창 + JS↔파이썬 브리지
         └─ web/index.html # UI (로그인·옵션·진행률)
packaging/
├─ launch_gui.py          # PyInstaller 진입점
└─ kidsnote.spec          # 크로스플랫폼 빌드 스펙
.github/workflows/build.yml  # 태그 푸시 시 OS별 빌드 → Release 첨부
```

## 개발

린트·포맷은 [ruff](https://docs.astral.sh/ruff/)를 사용합니다.

```bash
pip install -e ".[dev]"
ruff check src/      # 린트
ruff format src/     # 포맷
```

## 빌드 · 릴리스

실행파일(.app/.exe)은 [PyInstaller](https://pyinstaller.org)로 만듭니다. 로컬에서:

```bash
pip install -e ".[gui]" pyinstaller
pyinstaller packaging/kidsnote.spec --noconfirm
# 결과: dist/KidsnoteDownloader.app (macOS) / dist/KidsnoteDownloader.exe (Windows)
```

**자동 릴리스:** `v`로 시작하는 태그를 푸시하면 GitHub Actions가 macOS(`.app` zip)와 Windows(단일 `.exe`)를 빌드해 [Releases](../../releases)에 첨부합니다. 버전 올리기·태그·푸시는 스크립트로 한 번에 합니다(↑↓로 patch/minor/major 선택):

```bash
./scripts/release.sh
```

수동으로 하려면:

```bash
git tag v1.0.0 && git push origin v1.0.0
```

> macOS 앱은 서명·공증을 하지 않아 첫 실행 시 "확인되지 않은 개발자" 경고가 뜹니다. **우클릭 → 열기**로 실행하세요. (정식 배포하려면 Apple 개발자 인증서로 서명 필요)
>
> Linux는 자동 빌드 대상이 아닙니다. 필요하면 위 `pyinstaller` 명령으로 직접 빌드하거나 CLI로 사용하세요.

## API 엔드포인트 확인

기본 대상인 알림장(`reports`)·앨범(`albums`)은 **아이 단위** 콘텐츠로, 각각 `GET /api/v1_2/children/{child_id}/reports`·`.../albums` 로 확인됐습니다. 아이 사진·동영상은 대부분 이 둘에 들어 있습니다. 로그인 계정에서 어떤 경로가 동작하는지 직접 확인하려면:

```bash
python -m kidsnote_scraper discover
```

## 향후 계획

- **공지사항(공지/notices)**: `GET /api/v1_2/notices` 엔드포인트는 존재하지만, 어떤 파라미터로 특정 반/기관의 공지를 조회하는지 아직 확인되지 않아(임의 쿼리파라미터가 무시됨) 지원하지 않습니다. 공지사항은 **반(class) 단위** 게시물이라 졸업/퇴원 후에는 접근이 막히는 점도 있습니다. 재원 중 계정에서 요청 스키마가 확인되면 추가할 예정입니다.

## API 동작 방식 (참고)

1. `POST /api/web/login` — 아이디/비밀번호(JSON)로 로그인, 세션 쿠키 확보
2. `GET /api/v1/me/info` — 연결된 아이 목록(`children[]`)
3. `GET /api/v1_2/children/{id}/reports/` 등 — 페이지네이션(`next`)하며 항목 순회
4. 각 항목의 `attached_images[].original`(원본 사진), `attached_video.high`(고화질 영상)를 같은 세션으로 다운로드

## 면책

이 도구는 키즈노트/운영사와 무관한 비공식 프로젝트입니다. 사용에 따른 책임은 사용자 본인에게 있으며, 서비스 이용약관을 준수하는 범위에서 개인 백업 목적으로만 사용하세요.

## 라이선스

MIT
