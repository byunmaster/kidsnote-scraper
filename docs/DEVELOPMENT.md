# 개발 문서

키즈노트 다운로더의 개발·빌드·내부 동작 문서입니다. 일반 사용법은 [README](../README.md)를 보세요.

Python 3.10 이상이 필요합니다.

## 설치 (소스에서)

```bash
git clone <이 저장소 URL>
cd kidsnote-downloader
python3 -m venv .venv && source .venv/bin/activate
pip install -e .            # kidsnote-downloader 명령이 설치됩니다
```

설치 후 `kidsnote-downloader ...` 또는 `python -m kidsnote_downloader ...` 로 실행할 수 있습니다.

## GUI 실행

```bash
pip install -e ".[gui]"     # pywebview 포함
kidsnote-downloader gui        # 또는 kidsnote-downloader-gui
```

## CLI 사용법

로그인 정보는 `--username`/`--password` 로 넘기거나, `.env` 파일로 둘 수 있습니다.

```bash
cp .env.example .env        # .env 에 아이디/비밀번호 입력 (.gitignore 처리됨)
```

```bash
# 연결된 아이 목록
kidsnote-downloader children

# 콘텐츠 타입별 API 엔드포인트 자동 탐색
kidsnote-downloader discover

# 알림장 + 앨범 사진·동영상 다운로드 (기본값)
kidsnote-downloader download --out ./내려받기

# 알림장만
kidsnote-downloader download --types report

# 특정 날짜 이후만 / 첨부파일 포함 / 특정 아이만
kidsnote-downloader download --since 2025-03-01 --include-files --children 12345
```

### `download` 옵션

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `--types` | 대상 콘텐츠. `report`(알림장), `album`(앨범) 중 쉼표 구분 | `report,album` |
| `--out`, `-o` | 저장 폴더 | `./kidsnote_download` |
| `--children` | 특정 아이 id만 (쉼표 구분) | 전체 |
| `--since` | 이 날짜(YYYY-MM-DD) 이후 항목만 | 전체 |
| `--workers` | 동시 다운로드 수 | 8 |
| `--delay` | 요청 간 지연(초) | 0.3 |
| `--include-files` | 사진·영상 외 첨부파일도 받기 | 끔 |
| `--overwrite` | 이미 받은 파일도 다시 받기 | 끔 |
| `--no-date` | 파일 날짜·EXIF 촬영일 보정을 끔(원본 그대로) | 끔(보정 켜짐) |
| `--no-discover` | 엔드포인트 자동 탐색을 끄고 기본 경로 사용 | 끔(탐색 켜짐) |

이미 내려받은 파일은 **크기를 비교해 자동으로 건너뜁니다.** 주기적으로 다시 실행하면 새 항목만 추가로 받습니다.

## 저장 구조

```
kidsnote_download/
└─ 홍길동/                      # 아이 이름 (계정에 아이가 여러 명일 수 있음)
   ├─ 알림장/
   │  └─ 2025-05-01_즐거운소풍/   # 날짜_제목
   │     ├─ metadata.json      # 항목 원본 데이터
   │     ├─ content.txt        # 본문 텍스트
   │     ├─ 111.jpg
   │     └─ video_5.mp4
   └─ 앨범/
      └─ 2025-05-03_봄소풍/
```

폴더명은 `날짜_제목`이며, 같은 날짜·제목이 서로 다른 항목과 겹치는 드문 경우에만 뒤에 항목 id를 붙입니다(예: `2025-05-03_봄소풍_54321`).

## 파일 날짜 보정

키즈노트(카카오 CDN)가 업로드 과정에서 사진 EXIF 촬영일을 지우는 경우가 있어, 사진앱의 날짜 정렬이 어긋날 수 있습니다. 그래서 다운로드 후 항목 날짜(한국 시간)로 보정합니다.

- **파일 수정시각(mtime)** → 항목 날짜로 (모든 파일)
- **JPEG EXIF 촬영일** → 촬영일이 **없을 때만** 주입 (기존 EXIF는 보존)
- **MP4/MOV 생성시각** → QuickTime 생성시각이 **비어 있을 때만**(0) 채움

시각은 모두 해당 날짜의 **정오(KST)** 로 맞춥니다. 자정 근처 값은 보는 쪽 시간대에 따라 날짜가 하루씩 밀리는데, 정오면 앞뒤로 12시간 여유가 생겨 사실상 모든 시간대에서 날짜가 유지됩니다.

시간대 해석이 갈리지 않도록 함께 적어 두는 값들:

- JPEG: `OffsetTimeOriginal`/`OffsetTimeDigitized`/`OffsetTime` = `+09:00`. `DateTimeOriginal` 자체에는 시간대 필드가 없어서, 이게 없으면 사진 서버가 값을 UTC로 오해할 수 있습니다.
- MP4/MOV: **두 곳에 씁니다.** 읽는 쪽이 참고하는 필드가 제각각이라 하나만 쓰면 어긋납니다.
  - `mvhd`/`tkhd`/`mdhd` 의 creation·modification time — 규격상 **UTC 기준 1904-01-01 이후 초**. 정오(KST)에 해당하는 UTC 값(03:00Z)을 씁니다. 고정 크기 필드 덮어쓰기라 파일 길이가 변하지 않습니다.
  - `moov/meta` 의 `com.apple.quicktime.creationdate`(exiftool 의 `Keys:CreationDate`) — **로컬시각 + 오프셋** 문자열(`2023-07-27T12:00:00+0900`). 시간대가 값 안에 들어 있어 해석의 여지가 없습니다.

  키즈노트 동영상은 두 값이 모두 비어 있어 사진 서버가 촬영일을 알 수 없는데, 채워 두면 Immich 등이 촬영일로 인식합니다. 어느 쪽도 재인코딩하지 않습니다.

`meta` 박스를 새로 넣으면 `mdat` 이 뒤로 밀리므로 **`stco`/`co64` 의 청크 오프셋을 전부 같이 옮깁니다**(안 하면 재생이 깨집니다). 쓰기 전에 최상위 박스가 파일 끝까지 빈틈없이 이어지는지 검사하고, 임시 파일에 쓴 뒤 교체해 중간에 실패해도 원본이 남게 합니다. `moov` 에 이미 `meta` 가 있거나 시각 값이 이미 채워져 있으면 손대지 않습니다.

검증은 exiftool 로 세 값을 비교합니다(두 번째와 세 번째가 같아야 정상):

```bash
exiftool -s3 -QuickTime:CreateDate v.mp4                                   # 원시(UTC)
TZ=Asia/Seoul exiftool -api QuickTimeUTC=1 -s3 -QuickTime:CreateDate v.mp4 # 로컬 변환
exiftool -s3 -Keys:CreationDate v.mp4                                      # 로컬+오프셋
```

`metadata.json` 은 API 응답 원본이라 `created` 등은 UTC 그대로입니다.

EXIF를 쓰면 파일 크기가 바뀌므로, 이미 보정된 파일(mtime 일치)은 다운로드/재작성을 건너뜁니다. 원본을 손대지 않으려면 `--no-date` 를 쓰세요.

## 프로젝트 구조

PyPA 권장 **src layout** 을 따릅니다.

```
kidsnote-downloader/
├─ pyproject.toml            # 패키지 메타데이터 · 의존성 · 콘솔 명령 · ruff 설정
├─ README.md                 # 사용자용
├─ docs/DEVELOPMENT.md       # 이 문서
├─ scripts/release.sh        # 버전 bump + 태그 + 푸시
├─ packaging/
│  ├─ launch_gui.py          # PyInstaller 진입점
│  ├─ kidsnote.spec          # 빌드 스펙 (mac .app / win .exe)
│  └─ make_icon.py, icon.*   # 앱 아이콘
├─ tests/gui_harness.js      # GUI 프런트엔드 로직 테스트 (node)
├─ .github/workflows/build.yaml   # 태그 푸시 시 OS별 빌드 → Release 첨부
└─ src/kidsnote_downloader/
   ├─ client.py              # 로그인 · API 호출 · 파일 다운로드
   ├─ scraper.py             # 콘텐츠 순회 · 첨부 추출 · 폴더 정리 · 날짜 보정
   ├─ cli.py                 # 명령줄 인터페이스
   ├─ __main__.py            # python -m kidsnote_downloader 진입점
   └─ gui/
      ├─ app.py              # pywebview 창 + JS↔파이썬 브리지
      └─ web/index.html      # UI (로그인·옵션·진행률)
```

## 개발

린트·포맷은 [ruff](https://docs.astral.sh/ruff/)를 사용합니다.

```bash
pip install -e ".[dev]"
ruff check src/      # 린트
ruff format src/     # 포맷
```

### GUI 로직 테스트

`gui/web/index.html` 의 프런트엔드 로직은 node 로 검사합니다. 브라우저·pywebview
없이 `<script>` 블록만 떼어내 최소 DOM 스텁 위에서 실행하고, 파이썬 브리지 자리에
가짜 구현을 꽂아 **실패 상황**(브리지 미준비, 호출 예외, `{ok:false}` 응답)을
주입합니다. 검사 항목은 "사유를 사용자에게 알리는가"와 "버튼이 항상 다시 시도
가능한 상태로 돌아오는가"(소프트락 방지)입니다.

```bash
node tests/gui_harness.js
```

UI 동작이나 오류 처리를 건드렸다면 커밋 전에 실행하세요. 렌더링(CSS·레이아웃)과
실제 WebView 동작은 이 테스트의 범위가 아닙니다.

## 빌드 · 릴리스

실행파일은 [PyInstaller](https://pyinstaller.org)로 만듭니다.

```bash
pip install -e ".[gui]" pyinstaller
pyinstaller packaging/kidsnote.spec --noconfirm
# 결과: dist/KidsnoteDownloader.app (macOS) / dist/KidsnoteDownloader.exe (Windows)
```

**자동 릴리스:** `v`로 시작하는 태그를 푸시하면 GitHub Actions가 macOS(`.app` zip)와 Windows(단일 `.exe`)를 빌드해 [Releases](../../releases)에 첨부합니다. 버전 올리기·태그·푸시는 스크립트로 한 번에 합니다(↑↓로 patch/minor/major 선택):

```bash
./scripts/release.sh
```

> macOS 앱은 서명·공증을 하지 않아 첫 실행 시 Gatekeeper 경고가 뜹니다(우클릭 → 열기). 정식 배포하려면 Apple 개발자 인증서로 서명·공증이 필요합니다.
>
> Linux는 자동 빌드 대상이 아닙니다. 위 `pyinstaller` 명령으로 직접 빌드하거나 CLI로 사용하세요.

## API 동작 방식

키즈노트 웹/앱이 쓰는 비공식 JSON API를 그대로 호출합니다.

1. `POST /api/web/login` — 아이디/비밀번호(JSON)로 로그인, 세션 쿠키 확보
2. `GET /api/v1/me/info` — 연결된 아이 목록(`children[]`)
3. 콘텐츠 목록을 페이지네이션하며 순회 — `next` 토큰을 `?page=` 로 넘김
   - 알림장: `GET /api/v1_2/children/{id}/reports`
   - 앨범: `GET /api/v1_3/children/{id}/albums` (v1_2 폴백)
   - 목록 요청에 `tz=Asia/Seoul` 을 붙여 날짜를 KST 로 받음
4. 각 항목의 `attached_images[].original`(원본 사진), `attached_video.high` / `attached_videos[].high`(고화질 영상)를 같은 세션으로 다운로드

`discover` 명령으로 로그인 계정에서 어떤 경로가 200을 주는지 실측할 수 있습니다.

## 향후 계획

- **공지사항(notices)**: `GET /api/v1_2/notices` 엔드포인트는 존재하지만, 어떤 파라미터로 특정 반/기관의 공지를 조회하는지 확인되지 않아(임의 쿼리파라미터가 무시됨) 아직 지원하지 않습니다. 공지사항은 **반(class) 단위** 게시물이라 졸업/퇴원 후에는 접근이 막히는 점도 있습니다. 재원 중 계정에서 요청 스키마가 확인되면 추가 예정입니다.
