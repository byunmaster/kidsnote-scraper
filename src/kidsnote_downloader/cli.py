"""명령줄 인터페이스."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from .client import KidsNoteClient, KidsNoteError
from .scraper import CONTENT_TYPES, DEFAULT_TYPES, Scraper, discover_endpoints


def _load_dotenv() -> None:
    """.env 파일이 있으면 환경변수로 로드한다(python-dotenv 없어도 동작)."""
    path = os.path.join(os.getcwd(), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip().strip('"').strip("'")
            os.environ.setdefault(key, val)


def _make_client(args) -> KidsNoteClient:
    username = args.username or os.environ.get("KIDSNOTE_USERNAME")
    password = args.password or os.environ.get("KIDSNOTE_PASSWORD")
    if not username or not password:
        raise KidsNoteError(
            "로그인 정보가 없습니다. --username/--password 또는 "
            "KIDSNOTE_USERNAME/KIDSNOTE_PASSWORD(.env)를 설정하세요."
        )
    client = KidsNoteClient(request_delay=args.delay)
    client.login(username, password)
    return client


def _select_children(client: KidsNoteClient, only_ids: list[int] | None):
    children = client.get_children()
    if only_ids:
        children = [c for c in children if c.id in only_ids]
    return children


def cmd_children(args) -> int:
    client = _make_client(args)
    children = client.get_children()
    if not children:
        print("연결된 아이가 없습니다.")
        return 1
    print(f"아이 {len(children)}명:")
    for c in children:
        print(f"  - id={c.id}  이름={c.name}  center_id={c.center_id}")
    return 0


def cmd_discover(args) -> int:
    client = _make_client(args)
    children = _select_children(client, args.children)
    if not children:
        print("아이를 찾지 못했습니다.")
        return 1
    child = children[0]
    print(f"[{child.name}] 기준으로 엔드포인트를 탐색합니다...\n")
    resolved = discover_endpoints(client, child)
    print("\n탐색 결과:")
    for ctype, template in resolved.items():
        label = CONTENT_TYPES[ctype]["label"]
        print(
            f"  {label:8s}: {template or '못 찾음 — 브라우저 개발자도구로 확인 필요'}"
        )
    return 0


def cmd_gui(args) -> int:
    """데스크톱 GUI 를 실행한다(pywebview 필요)."""
    try:
        from .gui.app import main as gui_main
    except ImportError:
        print(
            "GUI 실행에 pywebview 가 필요합니다.\n"
            "설치: pip install 'kidsnote-downloader[gui]'",
            file=sys.stderr,
        )
        return 1
    gui_main()
    return 0


def cmd_download(args) -> int:
    client = _make_client(args)
    children = _select_children(client, args.children)
    if not children:
        print("다운로드할 아이를 찾지 못했습니다.")
        return 1

    types = args.types or DEFAULT_TYPES

    # 엔드포인트 자동 탐색(기본 켜짐). trailing slash 형태가 계정/버전에 따라
    # 다를 수 있어, 다운로드 전에 실제로 동작하는 경로를 찾아둔다.
    endpoints = None
    if not args.no_discover:
        print("엔드포인트 자동 탐색 중...")
        resolved = discover_endpoints(client, children[0], types)
        endpoints = {}
        for t in types:
            if resolved.get(t):
                endpoints[t] = resolved[t]
            else:
                label = CONTENT_TYPES[t]["label"]
                print(
                    f"  경고: '{label}' 접근 가능한 엔드포인트를 못 찾음 — 건너뜁니다"
                )
                # None 으로 두면 Scraper 가 해당 타입을 건너뛴다.
                endpoints[t] = None

    scraper = Scraper(
        client,
        output_dir=args.out,
        types=types,
        endpoints=endpoints,
        page_size=args.page_size,
        workers=args.workers,
        include_files=args.include_files,
        overwrite=args.overwrite,
        since=args.since,
        set_date=not args.no_date,
    )
    labels = ", ".join(CONTENT_TYPES[t]["label"] for t in types)
    out_path = os.path.expanduser(args.out)
    print(f"대상: 아이 {len(children)}명 x {labels}  →  저장 위치: {out_path}\n")
    stats = scraper.run(children)
    print(
        f"\n완료. 새로 받음 {stats.downloaded}, "
        f"스킵 {stats.skipped}, 실패 {stats.failed}"
    )
    return 0 if stats.failed == 0 else 2


def _add_common_auth(p: argparse.ArgumentParser) -> None:
    p.add_argument("--username", help="키즈노트 아이디(이메일/전화번호)")
    p.add_argument("--password", help="키즈노트 비밀번호")
    p.add_argument(
        "--delay",
        type=float,
        default=0.3,
        help="요청 간 지연(초). 서버 부담을 줄인다 (기본 0.3)",
    )
    p.add_argument(
        "--children",
        type=_int_list,
        default=None,
        help="특정 아이 id만. 쉼표 구분 (예: 12345,67890)",
    )


def _int_list(s: str) -> list[int]:
    return [int(x) for x in s.split(",") if x.strip()]


def _type_list(s: str) -> list[str]:
    types = [t.strip() for t in s.split(",") if t.strip()]
    for t in types:
        if t not in CONTENT_TYPES:
            raise argparse.ArgumentTypeError(
                f"알 수 없는 타입: {t} (가능: {', '.join(CONTENT_TYPES)})"
            )
    return types


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kidsnote-downloader",
        description="키즈노트 알림장·앨범의 사진/동영상 일괄 다운로드",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="상세 로그")
    sub = parser.add_subparsers(dest="command", required=True)

    p_children = sub.add_parser("children", help="연결된 아이 목록 조회")
    _add_common_auth(p_children)
    p_children.set_defaults(func=cmd_children)

    p_discover = sub.add_parser(
        "discover", help="콘텐츠 타입별 API 엔드포인트 자동 탐색"
    )
    _add_common_auth(p_discover)
    p_discover.set_defaults(func=cmd_discover)

    p_gui = sub.add_parser("gui", help="데스크톱 GUI 실행(pywebview)")
    p_gui.set_defaults(func=cmd_gui)

    p_dl = sub.add_parser("download", help="사진/동영상 다운로드")
    _add_common_auth(p_dl)
    types_help = (
        f"콘텐츠 타입 쉼표 구분 "
        f"(기본: {','.join(DEFAULT_TYPES)}; 가능: {','.join(CONTENT_TYPES)})"
    )
    p_dl.add_argument("--types", type=_type_list, default=None, help=types_help)
    p_dl.add_argument(
        "--out",
        "-o",
        default="./kidsnote_download",
        help="저장 폴더 (기본 ./kidsnote_download)",
    )
    p_dl.add_argument("--page-size", type=int, default=60, help="페이지당 항목 수")
    p_dl.add_argument(
        "--workers", type=int, default=8, help="동시 다운로드 수 (기본 8)"
    )
    p_dl.add_argument("--since", default=None, help="이 날짜(YYYY-MM-DD) 이후 항목만")
    p_dl.add_argument(
        "--include-files",
        action="store_true",
        help="이미지/영상 외 첨부파일도 다운로드",
    )
    p_dl.add_argument(
        "--overwrite", action="store_true", help="이미 받은 파일도 다시 받기"
    )
    p_dl.add_argument(
        "--no-date",
        action="store_true",
        help="파일 날짜·EXIF 촬영일 보정을 하지 않음(원본 그대로)",
    )
    p_dl.add_argument(
        "--no-discover",
        action="store_true",
        help="엔드포인트 자동 탐색을 끄고 기본 경로를 그대로 사용",
    )
    p_dl.set_defaults(func=cmd_download)

    return parser


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
    )

    try:
        return args.func(args)
    except KidsNoteError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n중단됨.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
