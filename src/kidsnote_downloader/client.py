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
    """API 호출 실패를 나타내는 예외.

    메시지는 그대로 사용자에게 보여지므로 기술 용어(HTTP 코드, 예외 이름)를
    노출하지 않는다. 원인 추적용 기술 상세는 로그로만 남기고, 화면에는
    끝에 짧은 식별 코드(예: ``(코드: TIMEOUT)``)만 덧붙인다.
    """


def _network_message(exc: Exception) -> str:
    """네트워크 예외를 사용자용 안내 문구로 바꾼다."""
    if isinstance(exc, requests.Timeout):
        return (
            "키즈노트 서버가 응답하지 않습니다. "
            "잠시 후 다시 시도해 주세요. (코드: TIMEOUT)"
        )
    if isinstance(exc, requests.exceptions.ProxyError):
        return (
            "인터넷 연결(프록시) 설정 때문에 접속하지 못했습니다. "
            "회사·학교 네트워크라면 다른 네트워크에서 시도해 보세요. (코드: PROXY)"
        )
    if isinstance(exc, requests.exceptions.SSLError):
        return (
            "보안 연결에 실패했습니다. 백신이나 방화벽이 막고 있을 수 있습니다. "
            "(코드: SSL)"
        )
    return (
        "키즈노트에 접속하지 못했습니다. 인터넷 연결을 확인한 뒤 "
        "다시 시도해 주세요. (코드: NETWORK)"
    )


def _login_message(status: int, err_code: str) -> str:
    """로그인 실패 응답을 사용자용 안내 문구로 바꾼다."""
    code = err_code.lower()
    if status in (400, 401, 403) and (
        not code or any(k in code for k in ("password", "invalid", "not_found", "user"))
    ):
        return "아이디 또는 비밀번호가 올바르지 않습니다. 다시 확인해 주세요."
    # 409 는 짧은 시간에 로그인을 반복하면 돌아온다(실측). 비밀번호 문제가
    # 아니므로 자격 증명을 의심하게 만드는 문구를 쓰지 않는다.
    if status in (409, 429):
        return (
            "로그인 시도가 많아 잠시 제한되었습니다. "
            "몇 분 뒤에 다시 시도해 주세요. (코드: BUSY)"
        )
    if status >= 500:
        return (
            "키즈노트 서버에 일시적인 문제가 있습니다. "
            "잠시 후 다시 시도해 주세요. (코드: SERVER)"
        )
    return (
        "로그인하지 못했습니다. 아이디와 비밀번호를 확인하거나 "
        f"잠시 후 다시 시도해 주세요. (코드: L{status})"
    )


def _http_message(status: int, *, code: str) -> str:
    """HTTP 상태 코드를 사용자용 안내 문구로 바꾼다."""
    if status == 429:
        return (
            "요청이 너무 많아 잠시 제한되었습니다. "
            "몇 분 뒤에 다시 시도해 주세요. (코드: BUSY)"
        )
    if status >= 500:
        return (
            "키즈노트 서버에 일시적인 문제가 있습니다. "
            "잠시 후 다시 시도해 주세요. (코드: SERVER)"
        )
    return (
        "키즈노트에서 정보를 가져오지 못했습니다. "
        f"잠시 후 다시 시도해 주세요. (코드: {code}{status})"
    )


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
            logger.warning("로그인 요청 실패(네트워크): %r", exc)
            raise KidsNoteError(_network_message(exc)) from exc

        # 응답 본문 파싱 (실패해도 계속 진행)
        try:
            data = resp.json()
        except ValueError:
            data = {}

        if resp.status_code >= 400:
            err = str(data.get("err_code") or data.get("detail") or "")
            logger.warning(
                "로그인 실패: HTTP %s, err_code=%s, body=%.200s",
                resp.status_code,
                err or "-",
                resp.text,
            )
            raise KidsNoteError(_login_message(resp.status_code, err))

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
            logger.error("로그인 응답에 세션 쿠키가 없습니다: %.200s", resp.text)
            raise KidsNoteError(
                "로그인에는 성공했지만 접속 정보를 받지 못했습니다. "
                "키즈노트 쪽 변경일 수 있으니 잠시 후 다시 시도해 주세요. "
                "(코드: SESSION)"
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
                    logger.warning("다운로드 실패: %s (HTTP %s)", url, resp.status_code)
                    raise KidsNoteError(
                        f"파일을 내려받지 못했습니다. (코드: D{resp.status_code})"
                    )
                with open(tmp_path, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=1 << 16):
                        if chunk:
                            fh.write(chunk)
            os.replace(tmp_path, dest_path)
        except requests.RequestException as exc:
            _safe_remove(tmp_path)
            logger.warning("다운로드 실패(네트워크): %s (%r)", url, exc)
            raise KidsNoteError(_network_message(exc)) from exc
        except OSError as exc:  # 디스크 공간 부족·권한 등
            _safe_remove(tmp_path)
            logger.warning("파일 저장 실패: %s (%r)", dest_path, exc)
            raise KidsNoteError(
                "파일을 저장하지 못했습니다. 저장 위치의 여유 공간과 "
                "권한을 확인해 주세요. (코드: DISK)"
            ) from exc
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
            logger.warning("요청 실패(네트워크): %s (%r)", url, exc)
            raise KidsNoteError(_network_message(exc)) from exc
        if resp.status_code in (401, 403):
            logger.warning("접근 거부: %s (HTTP %s)", url, resp.status_code)
            raise KidsNoteError(
                "키즈노트 접속이 만료되었습니다. 다시 로그인해 주세요. (코드: LOGOUT)"
            )
        if resp.status_code != 200:
            logger.warning("요청 실패: %s (HTTP %s)", url, resp.status_code)
            raise KidsNoteError(_http_message(resp.status_code, code="R"))
        try:
            return resp.json()
        except ValueError as exc:
            logger.warning("응답 형식 오류: %s (%.200s)", url, resp.text)
            raise KidsNoteError(
                "키즈노트에서 받은 정보를 읽지 못했습니다. "
                "잠시 후 다시 시도해 주세요. (코드: FORMAT)"
            ) from exc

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
