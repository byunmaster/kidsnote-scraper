"""키즈노트 내부 JSON API 클라이언트.

키즈노트 웹/앱이 사용하는 비공식 JSON API를 그대로 호출한다. 공식 문서가 없는
비공개 API이므로 엔드포인트가 언제든 바뀔 수 있다. 개인이 본인 자녀의 자료를
백업하는 용도로만 사용할 것.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

BASE_URL = "https://www.kidsnote.com"
LOGIN_URL = BASE_URL + "/api/web/login"
ME_INFO_URL = BASE_URL + "/api/v1/me/info"

# 브라우저처럼 보이는 UA. 없으면 일부 엔드포인트가 차단될 수 있다.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)

# 목록 조회에 붙이는 기본 파라미터. tz 를 지정하면 created 등의 날짜가
# 한국 시간 기준으로 내려와 날짜별 폴더 분류가 자정 근처에도 어긋나지 않는다.
DEFAULT_TZ = "Asia/Seoul"


class KidsNoteError(Exception):
    """API 호출 실패를 나타내는 예외."""


@dataclass
class Child:
    """아이 한 명의 프로필."""

    id: int
    name: str
    center_id: int | None = None
    class_id: int | None = None
    gender: str = ""
    date_birth: str = ""
    raw: dict = field(default_factory=dict, repr=False)


class KidsNoteClient:
    """로그인 세션을 유지하며 키즈노트 API를 호출하는 클라이언트."""

    def __init__(
        self,
        *,
        request_delay: float = 0.3,
        timeout: float = 30.0,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.request_delay = request_delay
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept": "application/json, text/plain, */*",
                "Referer": BASE_URL + "/",
                "Origin": BASE_URL,
            }
        )

        # 네트워크 오류/일시적 5xx에 대한 자동 재시도.
        retry = Retry(
            total=4,
            backoff_factor=1.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET", "POST"),
            respect_retry_after_header=True,
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

        self._logged_in = False

    # ------------------------------------------------------------------
    # 인증
    # ------------------------------------------------------------------
    def login(self, username: str, password: str) -> None:
        """아이디/비밀번호로 로그인하고 세션 쿠키를 확보한다."""
        payload = {"username": username, "password": password, "remember_me": True}
        try:
            resp = self.session.post(LOGIN_URL, json=payload, timeout=self.timeout)
        except requests.RequestException as exc:  # 네트워크 레벨 오류
            raise KidsNoteError(f"로그인 요청 실패: {exc}") from exc

        # 응답 본문 파싱 (실패해도 계속 진행)
        try:
            data = resp.json()
        except ValueError:
            data = {}

        if resp.status_code >= 400:
            err = data.get("err_code") or data.get("detail") or resp.text[:200]
            raise KidsNoteError(
                f"로그인 실패 (HTTP {resp.status_code}): {err}. "
                "아이디/비밀번호를 확인하세요."
            )

        # requests.Session 이 Set-Cookie 를 자동 저장하지만,
        # 일부 응답은 session_id 를 본문으로만 준다. 이 경우 직접 심는다.
        session_id = data.get("session_id")
        if session_id and "session_id" not in self.session.cookies:
            self.session.cookies.set("session_id", session_id, domain=".kidsnote.com")
        if username and "current_user" not in self.session.cookies:
            self.session.cookies.set(
                "current_user", username, domain="www.kidsnote.com"
            )

        if "session_id" not in self.session.cookies and not session_id:
            raise KidsNoteError(
                "로그인은 됐으나 세션 쿠키를 찾지 못했습니다. "
                "API 응답 형식이 바뀌었을 수 있습니다."
            )

        self._logged_in = True
        logger.info("로그인 성공: %s", username)

    @classmethod
    def from_env(cls, **kwargs) -> KidsNoteClient:
        """환경변수(KIDSNOTE_USERNAME/PASSWORD)로 로그인된 클라이언트를 생성한다."""
        username = os.environ.get("KIDSNOTE_USERNAME")
        password = os.environ.get("KIDSNOTE_PASSWORD")
        if not username or not password:
            raise KidsNoteError(
                "KIDSNOTE_USERNAME / KIDSNOTE_PASSWORD 환경변수를 설정하세요."
            )
        client = cls(**kwargs)
        client.login(username, password)
        return client

    # ------------------------------------------------------------------
    # 조회
    # ------------------------------------------------------------------
    def get_children(self) -> list[Child]:
        """로그인한 계정에 연결된 아이 목록을 반환한다."""
        data = self._get_json(ME_INFO_URL)
        children: list[Child] = []
        for c in data.get("children", []):
            enrollment = c.get("enrollment") or []
            first = enrollment[0] if enrollment else {}
            children.append(
                Child(
                    id=c.get("id"),
                    name=c.get("name", "unknown"),
                    center_id=first.get("center_id"),
                    class_id=first.get("belong_to_class"),
                    gender=c.get("gender", ""),
                    date_birth=c.get("date_birth", ""),
                    raw=c,
                )
            )
        if not children:
            logger.warning("연결된 아이가 없습니다. 계정을 확인하세요.")
        return children

    def iter_content(
        self,
        url_template: str,
        child: Child,
        *,
        page_size: int = 60,
    ) -> Iterator[dict]:
        """콘텐츠 목록 엔드포인트를 페이지네이션하며 항목을 하나씩 내보낸다.

        url_template 예: ``/api/v1_2/children/{child_id}/reports/``
        키즈노트는 응답의 ``next`` 토큰(불투명 문자열 또는 페이지 번호)을
        ``?page=<next>`` 로 넘겨 다음 페이지를 요청한다. ``next`` 가 완전한
        URL 이면 그대로 따라간다.
        """
        base_url = BASE_URL + url_template.format(child_id=child.id)
        base_params = {"page_size": page_size, "tz": DEFAULT_TZ}

        url: str | None = base_url
        params: dict | None = dict(base_params)
        seen_ids: set = set()
        seen_pages: set[str] = set()  # 커서/페이지/URL 반복 감지용

        while url:
            data = self._get_json(url, params=params)
            results = data.get("results") if isinstance(data, dict) else None
            if results is None:
                # 페이지네이션이 아닌 단일 객체거나 형식이 다른 경우
                results = data if isinstance(data, list) else []

            # 이 페이지에서 처음 보는 항목만 내보낸다.
            new_in_page = 0
            for item in results:
                item_id = item.get("id") if isinstance(item, dict) else None
                if item_id is not None:
                    if item_id in seen_ids:
                        continue
                    seen_ids.add(item_id)
                new_in_page += 1
                yield item

            next_val = data.get("next") if isinstance(data, dict) else None
            if not next_val:
                break
            # 새 항목이 하나도 없으면(커서 무시/순환 등) 무한 루프이므로 중단.
            if new_in_page == 0:
                logger.warning(
                    "새 항목이 없어 페이지네이션을 중단합니다(중복 루프 추정)."
                )
                break
            # 같은 페이지 키가 재등장해도 중단(추가 안전장치).
            key = str(next_val)
            if key in seen_pages:
                logger.warning("페이지네이션이 반복되어 중단합니다.")
                break
            seen_pages.add(key)
            if isinstance(next_val, str) and next_val.startswith("http"):
                url, params = next_val, None  # 완전한 URL: 쿼리 포함
            else:
                # 키즈노트: next 토큰을 page 파라미터로 넘긴다.
                url, params = base_url, {**base_params, "page": next_val}

    # ------------------------------------------------------------------
    # 다운로드
    # ------------------------------------------------------------------
    def download_file(
        self,
        url: str,
        dest_path: str,
        *,
        expected_size: int | None = None,
        overwrite: bool = False,
    ) -> bool:
        """파일을 내려받는다. 이미 같은 크기로 존재하면 건너뛴다.

        반환값: 실제로 새로 받았으면 True, 스킵했으면 False.
        """
        if not overwrite and _exists_with_size(dest_path, expected_size):
            logger.debug("스킵(이미 존재): %s", dest_path)
            return False

        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        tmp_path = dest_path + ".part"
        try:
            with self.session.get(url, stream=True, timeout=self.timeout) as resp:
                if resp.status_code != 200:
                    raise KidsNoteError(
                        f"다운로드 실패 (HTTP {resp.status_code}): {url}"
                    )
                with open(tmp_path, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=1 << 16):
                        if chunk:
                            fh.write(chunk)
            os.replace(tmp_path, dest_path)
        except requests.RequestException as exc:
            _safe_remove(tmp_path)
            raise KidsNoteError(f"다운로드 실패: {url} ({exc})") from exc
        except BaseException:
            _safe_remove(tmp_path)
            raise
        return True

    # ------------------------------------------------------------------
    # 내부 헬퍼
    # ------------------------------------------------------------------
    def _get_json(self, url: str, params: dict | None = None) -> dict:
        if self.request_delay:
            time.sleep(self.request_delay)
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
        except requests.RequestException as exc:
            raise KidsNoteError(f"요청 실패: {url} ({exc})") from exc
        if resp.status_code == 403:
            raise KidsNoteError(
                f"접근 거부(403): {url} — 로그인 세션이 만료됐거나 권한이 없습니다."
            )
        if resp.status_code != 200:
            raise KidsNoteError(f"요청 실패 (HTTP {resp.status_code}): {url}")
        try:
            return resp.json()
        except ValueError as exc:
            raise KidsNoteError(f"JSON 파싱 실패: {url}") from exc

    def probe(self, url: str) -> tuple[int, int | None]:
        """엔드포인트 존재 여부 확인용. (status_code, results 개수) 반환."""
        if self.request_delay:
            time.sleep(self.request_delay)
        resp = self.session.get(
            url, params={"page_size": 1, "tz": DEFAULT_TZ}, timeout=self.timeout
        )
        count = None
        if resp.status_code == 200:
            try:
                body = resp.json()
                if isinstance(body, dict) and "results" in body:
                    count = body.get("count", len(body.get("results", [])))
            except ValueError:
                pass
        return resp.status_code, count


def _exists_with_size(path: str, expected_size: int | None) -> bool:
    if not os.path.exists(path):
        return False
    if expected_size is None or expected_size <= 0:
        return True  # 크기 정보가 없으면 존재만으로 스킵
    return os.path.getsize(path) == expected_size


def _safe_remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
