"""pywebview 데스크톱 앱.

HTML/JS 프런트엔드(web/index.html)를 네이티브 창에 띄우고, JS 에서
``window.pywebview.api`` 로 아래 Api 메서드를 호출한다. 다운로드는 백그라운드
스레드에서 실행하며 진행 상황을 ``window.onProgress(event)`` 로 밀어준다.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from importlib.resources import files

from ..client import KidsNoteClient, KidsNoteError
from ..scraper import CONTENT_TYPES, DEFAULT_TYPES, Scraper

logger = logging.getLogger(__name__)


def _load_html() -> str:
    return (files("kidsnote_downloader.gui") / "web" / "index.html").read_text(
        encoding="utf-8"
    )


WINDOW_WIDTH = 580


def _default_output_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Downloads", "kidsnote_download")


class Api:
    """JS 에서 호출 가능한 백엔드 API."""

    def __init__(self) -> None:
        self.client: KidsNoteClient | None = None
        self.window = None
        self._thread: threading.Thread | None = None
        self._scraper: Scraper | None = None
        # 스크레이퍼가 만들어지기 전에 중단을 누른 경우를 위한 예약 플래그.
        self._cancel_requested = False

    # -- 메타 --------------------------------------------------------
    def get_meta(self) -> dict:
        """콘텐츠 타입 라벨과 기본 저장 경로 등 초기 정보."""
        try:
            default_out = _default_output_dir()
        except Exception:  # 홈 디렉터리를 못 구하는 드문 환경
            default_out = "kidsnote_download"
        return {
            "types": [
                {"key": k, "label": v["label"], "default": k in DEFAULT_TYPES}
                for k, v in CONTENT_TYPES.items()
            ],
            "default_out": default_out,
        }

    # -- 인증 --------------------------------------------------------
    def login(self, username: str, password: str) -> dict:
        # 로그인과 아이 목록 조회는 별개의 API 호출이다. 둘을 한 덩어리로 묶으면
        # 아이 목록 조회만 실패했을 때도 "아이디/비밀번호를 확인하세요"로 보여
        # 사용자가 원인을 오해한다. 단계별로 에러를 구분해서 돌려준다.
        client = KidsNoteClient()
        try:
            client.login(username, password)
        except KidsNoteError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception:  # 예기치 못한 오류도 UI 로 전달
            logger.exception("로그인 중 예기치 못한 오류")
            return {
                "ok": False,
                "error": "로그인 중 문제가 발생했습니다. 다시 시도해 주세요. "
                "(코드: LOGIN)",
            }

        try:
            children = [{"id": c.id, "name": c.name} for c in client.get_children()]
        except KidsNoteError as exc:
            return {
                "ok": False,
                "error": f"로그인은 되었지만 아이 정보를 불러오지 못했습니다. {exc}",
            }
        except Exception:
            logger.exception("아이 정보 조회 중 예기치 못한 오류")
            return {
                "ok": False,
                "error": "아이 정보를 불러오지 못했습니다. 다시 시도해 주세요. "
                "(코드: CHILDREN)",
            }

        self.client = client
        return {"ok": True, "children": children}

    # -- 저장 폴더 선택 ---------------------------------------------
    def choose_folder(self) -> dict:
        """폴더 선택 대화상자. 취소하면 path 가 None."""
        import webview

        if self.window is None:
            return {"ok": False, "error": "창이 준비되지 않았습니다."}
        try:
            result = self.window.create_file_dialog(webview.FOLDER_DIALOG)
        except Exception:
            logger.exception("폴더 선택 창 열기 실패")
            return {
                "ok": False,
                "error": "폴더 선택 창을 열지 못했습니다. 다시 시도해 주세요. "
                "(코드: DIALOG)",
            }
        return {"ok": True, "path": result[0] if result else None}

    def open_folder(self, path: str) -> dict:
        """완료 후 결과 폴더를 파일 탐색기로 연다."""
        import subprocess
        import sys

        if not path or not os.path.isdir(path):
            return {"ok": False, "error": "저장 폴더를 찾을 수 없습니다."}
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", path], check=False)
            elif sys.platform.startswith("win"):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.run(["xdg-open", path], check=False)
        except Exception:
            logger.exception("결과 폴더 열기 실패")
            return {
                "ok": False,
                "error": "저장 폴더를 열지 못했습니다. 직접 열어서 확인해 주세요.",
            }
        return {"ok": True}

    # -- 다운로드 ----------------------------------------------------
    def start_download(self, opts: dict) -> dict:
        if self.client is None:
            return {"ok": False, "error": "먼저 로그인하세요."}
        if self._thread and self._thread.is_alive():
            return {"ok": False, "error": "이미 다운로드가 진행 중입니다."}
        self._cancel_requested = False
        thread = threading.Thread(target=self._run, args=(opts or {},), daemon=True)
        try:
            thread.start()
        except Exception:  # 스레드 생성 실패(리소스 부족 등)
            logger.exception("다운로드 스레드 시작 실패")
            return {
                "ok": False,
                "error": "다운로드를 시작하지 못했습니다. 앱을 다시 실행해 주세요. "
                "(코드: START)",
            }
        self._thread = thread
        return {"ok": True}

    def cancel_download(self) -> dict:
        # 스크레이퍼가 아직 만들어지기 전(로그인 정보 조회 중 등)에 눌러도
        # 취소가 무시되지 않도록 플래그로 예약해 둔다.
        self._cancel_requested = True
        scraper = self._scraper
        if scraper is not None:
            try:
                scraper.cancel()
            except Exception:
                logger.exception("다운로드 중단 실패")
                return {
                    "ok": False,
                    "error": "중단하지 못했습니다. 잠시 후 다시 눌러 주세요.",
                }
        return {"ok": True}

    def _emit(self, event: dict) -> None:
        if self.window is None:
            return
        payload = json.dumps(event, ensure_ascii=False)
        try:
            self.window.evaluate_js(f"window.onProgress({payload})")
        except Exception:
            pass

    def _run(self, opts: dict) -> None:
        types = opts.get("types") or DEFAULT_TYPES
        out_dir = opts.get("out") or _default_output_dir()
        child_ids = opts.get("children") or None
        try:
            children = self.client.get_children()
            if child_ids:
                child_ids = set(child_ids)
                children = [c for c in children if c.id in child_ids]
            if not children:
                self._emit({"phase": "error", "error": "대상 아이가 없습니다."})
                return
            scraper = Scraper(
                self.client,
                output_dir=out_dir,
                types=types,
                progress=self._emit,
            )
            self._scraper = scraper
            # 스크레이퍼 생성 전에 눌린 중단을 반영.
            if self._cancel_requested:
                scraper.cancel()
            self._emit({"phase": "start", "out": out_dir})
            scraper.run(children)
        except KidsNoteError as exc:
            self._emit({"phase": "error", "error": str(exc)})
        except Exception:
            logger.exception("다운로드 중 예기치 못한 오류")
            self._emit(
                {
                    "phase": "error",
                    "error": "다운로드 중 문제가 발생했습니다. "
                    "다시 시도해 주세요. (코드: RUN)",
                }
            )
        finally:
            self._scraper = None
            # 어떤 경로로 끝나든 UI 가 '실행 중' 상태에 갇히지 않도록
            # 항상 종료 신호를 보낸다.
            self._emit({"phase": "ended"})


def main() -> None:
    import webview

    api = Api()
    window = webview.create_window(
        "키즈노트 다운로더",
        html=_load_html(),
        js_api=api,
        width=WINDOW_WIDTH,
        height=690,
        min_size=(460, 560),
    )
    api.window = window
    webview.start()


if __name__ == "__main__":
    main()
