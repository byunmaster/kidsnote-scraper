"""pywebview 데스크톱 앱.

HTML/JS 프런트엔드(web/index.html)를 네이티브 창에 띄우고, JS 에서
``window.pywebview.api`` 로 아래 Api 메서드를 호출한다. 다운로드는 백그라운드
스레드에서 실행하며 진행 상황을 ``window.onProgress(event)`` 로 밀어준다.
"""

from __future__ import annotations

import json
import os
import threading
from importlib.resources import files

from ..client import KidsNoteClient, KidsNoteError
from ..scraper import CONTENT_TYPES, DEFAULT_TYPES, Scraper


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

    # -- 메타 --------------------------------------------------------
    def get_meta(self) -> dict:
        """콘텐츠 타입 라벨과 기본 저장 경로 등 초기 정보."""
        return {
            "types": [
                {"key": k, "label": v["label"], "default": k in DEFAULT_TYPES}
                for k, v in CONTENT_TYPES.items()
            ],
            "default_out": _default_output_dir(),
        }

    # -- 인증 --------------------------------------------------------
    def login(self, username: str, password: str) -> dict:
        try:
            client = KidsNoteClient()
            client.login(username, password)
            children = [{"id": c.id, "name": c.name} for c in client.get_children()]
        except KidsNoteError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # 예기치 못한 오류도 UI 로 전달
            return {"ok": False, "error": f"오류: {exc}"}
        self.client = client
        return {"ok": True, "children": children}

    # -- 저장 폴더 선택 ---------------------------------------------
    def choose_folder(self) -> str | None:
        import webview

        result = self.window.create_file_dialog(webview.FOLDER_DIALOG)
        if result:
            return result[0]
        return None

    def open_folder(self, path: str) -> None:
        """완료 후 결과 폴더를 파일 탐색기로 연다."""
        import subprocess
        import sys

        if not path or not os.path.isdir(path):
            return
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", path], check=False)
            elif sys.platform.startswith("win"):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.run(["xdg-open", path], check=False)
        except Exception:
            pass

    # -- 다운로드 ----------------------------------------------------
    def start_download(self, opts: dict) -> dict:
        if self.client is None:
            return {"ok": False, "error": "먼저 로그인하세요."}
        if self._thread and self._thread.is_alive():
            return {"ok": False, "error": "이미 다운로드가 진행 중입니다."}
        self._thread = threading.Thread(
            target=self._run, args=(opts or {},), daemon=True
        )
        self._thread.start()
        return {"ok": True}

    def cancel_download(self) -> dict:
        if self._scraper is not None:
            self._scraper.cancel()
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
            self._emit({"phase": "start", "out": out_dir})
            scraper.run(children)
        except KidsNoteError as exc:
            self._emit({"phase": "error", "error": str(exc)})
        except Exception as exc:
            self._emit({"phase": "error", "error": f"오류: {exc}"})
        finally:
            self._scraper = None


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
