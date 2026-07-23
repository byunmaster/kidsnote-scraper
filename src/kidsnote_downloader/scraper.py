"""콘텐츠 순회 · 첨부 추출 · 폴더 구성 · 다운로드 오케스트레이션."""

from __future__ import annotations

import json
import logging
import os
import re
import struct
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .client import Child, KidsNoteClient, KidsNoteError

logger = logging.getLogger(__name__)

_KST = timezone(timedelta(hours=9))


# 콘텐츠 타입별 API 엔드포인트. 여러 후보가 있으면 discover 가 순서대로 실제
# 호출해 200 을 주는 첫 경로를 사용한다. 앨범은 웹이 v1_3 을 쓰므로 이를 우선하고
# v1_2 를 폴백으로 남긴다. trailing slash 유무도 discover 가 두 형태를 시도한다.
# 목록 요청에는 client 가 tz=Asia/Seoul 을 자동으로 붙인다(날짜 정확도).
#
# 참고: 공지사항(notices)은 `/api/v1_2/notices` 엔드포인트가 존재하지만,
# 어떤 파라미터로 스코핑되는지 확인되지 않아(임의 쿼리파라미터가 무시됨)
# 아직 지원하지 않는다. 재원 중 계정에서 스키마를 확인한 뒤 향후 추가 예정.
CONTENT_TYPES: dict[str, dict] = {
    "report": {
        "label": "알림장",
        # 웹 확인: 알림장은 v1_2 를 사용한다(앨범만 v1_3).
        "endpoints": ["/api/v1_2/children/{child_id}/reports"],
    },
    "album": {
        "label": "앨범",
        "endpoints": [
            "/api/v1_3/children/{child_id}/albums",
            "/api/v1_2/children/{child_id}/albums",
        ],
    },
}

DEFAULT_TYPES = ["report", "album"]


@dataclass
class Attachment:
    """다운로드 대상 첨부 파일 하나."""

    url: str
    filename: str
    size: int | None = None
    kind: str = "image"  # image | video | file
    date: str | None = None  # 항목 날짜(YYYY-MM-DD, KST) — 파일 날짜 보정용
    ts: float | None = None  # 항목의 정확한 시각(epoch). 없으면 날짜 정오로 대체


@dataclass
class Stats:
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0

    def merge(self, other: Stats) -> None:
        self.downloaded += other.downloaded
        self.skipped += other.skipped
        self.failed += other.failed


class Scraper:
    """로그인된 클라이언트로 아이별·콘텐츠타입별 첨부를 내려받는다."""

    def __init__(
        self,
        client: KidsNoteClient,
        output_dir: str,
        *,
        types: list[str] | None = None,
        endpoints: dict[str, str] | None = None,
        page_size: int = 60,
        workers: int = 8,
        include_files: bool = False,
        overwrite: bool = False,
        since: str | None = None,
        set_date: bool = True,
        progress=None,
    ) -> None:
        self.client = client
        self.output_dir = os.path.expanduser(output_dir)
        self.types = types or DEFAULT_TYPES
        # 타입 -> 실제 사용할 엔드포인트 템플릿
        self.endpoints = endpoints or {
            t: CONTENT_TYPES[t]["endpoints"][0] for t in self.types
        }
        self.page_size = page_size
        self.workers = workers
        self.include_files = include_files
        self.overwrite = overwrite
        self.since = since  # 'YYYY-MM-DD' 이전 항목은 건너뜀
        # 다운로드 후 파일 날짜(mtime)와 JPEG EXIF 촬영일을 항목 날짜로 보정
        self.set_date = set_date
        # GUI 등에서 진행 상황을 받기 위한 선택적 콜백. event dict 를 받는다.
        self.progress = progress
        # 협조적 취소용 플래그(스레드 안전). cancel() 로 설정.
        self._cancel = threading.Event()

    def cancel(self) -> None:
        """진행 중인 수집/다운로드를 가능한 지점에서 중단시킨다."""
        self._cancel.set()

    def _emit(self, **event) -> None:
        """진행 이벤트를 콜백으로 전달(콜백이 없거나 오류나도 무시)."""
        if self.progress is None:
            return
        try:
            self.progress(event)
        except Exception:  # 콜백 오류가 다운로드를 막지 않도록
            pass

    # ------------------------------------------------------------------
    def run(self, children: list[Child]) -> Stats:
        total = Stats()
        errors = 0  # 아이/콘텐츠 조합 단위로 통째로 실패한 횟수
        for child in children:
            for ctype in self.types:
                if self._cancel.is_set():
                    break
                label = CONTENT_TYPES[ctype]["label"]
                template = self.endpoints.get(ctype)
                if not template:
                    continue
                logger.info("▶ %s / %s 수집 시작", child.name, label)
                self._emit(phase="content_start", child=child.name, label=label)
                try:
                    stats = self._process_content_type(child, ctype, template)
                except (KidsNoteError, OSError) as exc:
                    # 이 조합만 건너뛰고 나머지는 계속한다. 다만 조용히 넘어가면
                    # 일부만 받고도 '완료'로 보이므로 UI 에도 반드시 알린다.
                    errors += 1
                    logger.error(
                        "  %s / %s 실패: %s (엔드포인트: %s)",
                        child.name,
                        label,
                        exc,
                        template,
                    )
                    logger.error(
                        "  → 'discover' 명령으로 올바른 엔드포인트를 찾아보세요."
                    )
                    self._emit(
                        phase="content_error",
                        child=child.name,
                        label=label,
                        error=str(exc),
                    )
                    continue
                total.merge(stats)
                logger.info(
                    "◀ %s / %s 완료 — 받음 %d, 스킵 %d, 실패 %d",
                    child.name,
                    label,
                    stats.downloaded,
                    stats.skipped,
                    stats.failed,
                )
                self._emit(
                    phase="content_done",
                    child=child.name,
                    label=label,
                    downloaded=stats.downloaded,
                    skipped=stats.skipped,
                    failed=stats.failed,
                )
        if errors:
            logger.warning(
                "일부 콘텐츠를 받지 못했습니다(%d건). 재실행하면 이미 "
                "받은 파일은 건너뜁니다.",
                errors,
            )
        self._emit(
            phase="all_done",
            cancelled=self._cancel.is_set(),
            downloaded=total.downloaded,
            skipped=total.skipped,
            failed=total.failed,
            errors=errors,
        )
        return total

    # ------------------------------------------------------------------
    def _process_content_type(self, child: Child, ctype: str, template: str) -> Stats:
        label = CONTENT_TYPES[ctype]["label"]
        stats = Stats()
        tasks: list[tuple[Attachment, str]] = []

        # 1) 목록 순회하며 다운로드 대상 수집(페이지네이션). 조용하지 않도록
        #    항목 수를 주기적으로 알린다. 페이지 중복에 대비해 항목 id 로 중복 제거.
        collected = 0
        duplicates = 0
        seen_ids: set = set()
        for item in self.client.iter_content(template, child, page_size=self.page_size):
            if self._cancel.is_set():
                break
            item_id = item.get("id")
            if item_id is not None:
                if item_id in seen_ids:
                    duplicates += 1
                    continue
                seen_ids.add(item_id)
            date = _item_date(item)
            if self.since and date and date < self.since:
                continue
            item_ts = _item_timestamp(item, date)
            item_dir = self._item_dir(child.name, label, item, date)
            attachments = extract_attachments(item, include_files=self.include_files)
            if not attachments and not _item_has_text(item):
                continue
            _write_metadata(item_dir, item)
            for att in attachments:
                att.date = date
                att.ts = item_ts
                dest = os.path.join(item_dir, att.filename)
                tasks.append((att, dest))
            collected += 1
            if collected % 100 == 0:
                logger.info(
                    "  수집 중... %s %d건, 파일 %d개", label, collected, len(tasks)
                )
                self._emit(
                    phase="collect",
                    label=label,
                    collected=collected,
                    files=len(tasks),
                )

        if duplicates:
            logger.info("  (중복 항목 %d건 제외됨)", duplicates)

        total_files = len(tasks)
        logger.info(
            "  수집 완료: %s %d건, 파일 %d개 — 다운로드 시작(동시 %d)",
            label,
            collected,
            total_files,
            self.workers,
        )
        self._emit(
            phase="collect_done",
            label=label,
            collected=collected,
            total=total_files,
        )

        # 2) 병렬 다운로드(진행률 표시). 취소되면 대기 중 작업을 버리고 빠져나온다.
        done = 0
        pool = ThreadPoolExecutor(max_workers=self.workers)
        try:
            futures = {
                pool.submit(self._download_one, att, dest): (att, dest)
                for att, dest in tasks
            }
            for fut in as_completed(futures):
                if self._cancel.is_set():
                    break
                att, dest = futures[fut]
                try:
                    if fut.result():
                        stats.downloaded += 1
                    else:
                        stats.skipped += 1
                except KidsNoteError as exc:
                    stats.failed += 1
                    logger.warning("  다운로드 실패: %s (%s)", dest, exc)
                done += 1
                if total_files and (done % 100 == 0 or done == total_files):
                    logger.info(
                        "  다운로드 %d/%d (받음 %d, 스킵 %d, 실패 %d)",
                        done,
                        total_files,
                        stats.downloaded,
                        stats.skipped,
                        stats.failed,
                    )
                    self._emit(
                        phase="download",
                        label=label,
                        done=done,
                        total=total_files,
                        downloaded=stats.downloaded,
                        skipped=stats.skipped,
                        failed=stats.failed,
                    )
        finally:
            # 취소 시 대기 중인 작업을 즉시 취소(진행 중 몇 개는 백그라운드에서 마무리).
            pool.shutdown(wait=False, cancel_futures=True)
        return stats

    def _download_one(self, att: Attachment, dest: str) -> bool:
        # 이미 받아서 날짜 보정까지 끝난 파일이면 스킵한다. EXIF 주입으로 파일
        # 크기가 바뀌어 다운로더의 '크기 일치' 스킵이 실패 → 매번 재다운로드되는
        # 문제를 막는다. mtime 이 항목 날짜면 우리가 처리 완료한 파일이다.
        if (
            self.set_date
            and not self.overwrite
            and att.date
            and _already_dated(dest, att.date, att.ts)
        ):
            return False
        new = self.client.download_file(
            att.url, dest, expected_size=att.size, overwrite=self.overwrite
        )
        # 날짜 보정 적용(EXIF 는 없을 때만, mtime 은 항상).
        if self.set_date and att.date and os.path.exists(dest):
            _apply_file_date(dest, att.date, att.kind, att.ts)
        return new

    def _item_dir(
        self, child_name: str, label: str, item: dict, date: str | None
    ) -> str:
        # 폴더명 = 날짜_제목 (제목이 없으면 날짜만). 같은 이름이 다른 항목과
        # 충돌하는 드문 경우에만 항목 id 를 덧붙여 구분한다.
        title = item.get("title") or _first_line(item.get("content", "")) or ""
        base = _sanitize(date or "nodate")
        if title:
            # 먼저 40자로 자른 뒤 정제 → 잘린 끝의 공백/마침표까지 제거된다.
            base = f"{base}_{_sanitize(title[:40])}"
        parent = os.path.join(self.output_dir, _sanitize(child_name), _sanitize(label))
        candidate = os.path.join(parent, base)
        item_id = item.get("id")
        if item_id is not None and _dir_has_other_id(candidate, item_id):
            candidate = os.path.join(parent, f"{base}_{item_id}")
        return candidate


# ----------------------------------------------------------------------
# 첨부 추출
# ----------------------------------------------------------------------
def extract_attachments(item: dict, *, include_files: bool = False) -> list[Attachment]:
    """콘텐츠 항목 하나에서 다운로드할 사진/동영상/파일 목록을 뽑는다."""
    out: list[Attachment] = []

    for img in item.get("attached_images") or []:
        url = img.get("original") or img.get("large_thumbnail") or img.get("high")
        if not url:
            continue
        img_id = img.get("id", len(out))
        ext = _ext_from_url(url, default="jpg")
        out.append(
            Attachment(
                url=url,
                filename=f"{img_id}.{ext}",
                size=img.get("file_size"),
                kind="image",
            )
        )

    # 알림장은 attached_video(단수 dict), 앨범(v1_3)은 attached_videos(복수 list).
    videos: list[dict] = []
    single = item.get("attached_video")
    if isinstance(single, dict):
        videos.append(single)
    for v in item.get("attached_videos") or []:
        if isinstance(v, dict):
            videos.append(v)
    for video in videos:
        att = _video_attachment(video)
        if att:
            out.append(att)

    if include_files:
        for f in item.get("attached_files") or []:
            url = f.get("source") or f.get("download") or f.get("original_file")
            if not url:
                continue
            name = f.get("original_file_name") or f"file_{f.get('id', len(out))}"
            out.append(
                Attachment(
                    url=url,
                    filename=_sanitize(name),
                    size=f.get("file_size"),
                    kind="file",
                )
            )

    return out


_VIDEO_EXTS = {"mp4", "mov", "avi", "mkv", "webm", "m4v"}


def _video_attachment(video: dict) -> Attachment | None:
    """동영상 dict 에서 다운로드용 Attachment 를 만든다(없으면 None)."""
    url = (
        video.get("high")
        or video.get("low")
        or video.get("original")
        or video.get("source")
        or video.get("url")
    )
    if not url:
        return None
    # 확장자는 URL(예: video_high.mp4)에서 뽑는다. original_file_name 은
    # '42-video.data' 처럼 엉뚱한 확장자를 주는 경우가 있어 그대로 믿지 않는다.
    ext = _ext_from_url(url, default="mp4")
    name = video.get("original_file_name") or ""
    _, dot, orig_ext = name.rpartition(".")
    if dot and orig_ext.lower() in _VIDEO_EXTS:
        filename = _sanitize(name)
    else:
        filename = f"video_{video.get('id', 0)}.{ext}"
    return Attachment(
        url=url, filename=filename, size=video.get("file_size"), kind="video"
    )


# ----------------------------------------------------------------------
# 헬퍼
# ----------------------------------------------------------------------
_INVALID = re.compile(r'[\\/:*?"<>|\n\r\t]+')
# 이름 끝의 공백/마침표(일반·전각) — Windows 는 이런 이름을 금지한다.
_TRAILING = " .\t　"


def _sanitize(name: str) -> str:
    name = _INVALID.sub("_", str(name))
    # 양끝 공백/마침표 제거(Windows 호환). strip 은 지정 문자 집합을 모두 제거.
    name = name.strip().strip(_TRAILING)
    return name or "untitled"


def _item_date(item: dict) -> str | None:
    """항목의 날짜를 'YYYY-MM-DD'(한국 시간 기준)로 반환.

    알림장은 로컬 날짜 ``date_written`` 을 주지만, 앨범(v1_3)은 UTC ``created``
    만 준다. UTC 값(``...Z``)은 KST(+9h)로 변환한 뒤 날짜를 뽑아, 밤 시간대
    항목이 하루 밀리는 것을 막는다.
    """
    local = item.get("date_written")
    if isinstance(local, str) and len(local) >= 10:
        return local[:10]
    for key in ("created", "modified"):
        val = item.get(key)
        if isinstance(val, str) and len(val) >= 10:
            return _to_kst_date(val)
    return None


def _to_kst_date(value: str) -> str:
    """ISO 8601 문자열을 KST 날짜(YYYY-MM-DD)로 변환. 실패 시 앞 10자."""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return value[:10]
        return dt.astimezone(_KST).date().isoformat()
    except ValueError:
        return value[:10]


def _date_to_ts(date_str: str) -> float | None:
    """'YYYY-MM-DD' → 그 날 정오(KST) 타임스탬프. 실패 시 None."""
    try:
        y, m, d = (int(x) for x in date_str[:10].split("-"))
        return datetime(y, m, d, 12, 0, 0, tzinfo=_KST).timestamp()
    except (ValueError, TypeError):
        return None


def _item_timestamp(item: dict, date_str: str | None) -> float | None:
    """항목의 정확한 시각(epoch)을 반환. 알 수 없으면 None(= 정오로 대체).

    앨범은 ``created`` 에 실제 시각(UTC)이 들어 있어 그대로 쓸 수 있다. 알림장의
    ``date_written`` 은 날짜뿐이라 시각을 알 수 없다.

    폴더 날짜와 파일 시각이 어긋나면 혼란스러우므로, 뽑아낸 시각의 KST 날짜가
    항목 날짜와 다르면 쓰지 않는다.
    """
    for key in ("created", "modified"):
        value = item.get(key)
        if not isinstance(value, str) or len(value) < 19:
            continue
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:
            continue  # 시간대를 모르면 해석할 수 없다
        if date_str and dt.astimezone(_KST).date().isoformat() != date_str:
            continue
        return dt.timestamp()
    return None


def _already_dated(path: str, date_str: str, ts: float | None = None) -> bool:
    """파일 mtime 이 이미 항목 시각으로 설정돼 있으면 True(=처리 완료).

    예전 버전은 항상 정오를 썼으므로 정오도 '처리 완료'로 인정한다. 그러지
    않으면 기존에 받아 둔 자료를 전부 다시 받게 된다.
    """
    candidates = [t for t in (ts, _date_to_ts(date_str)) if t is not None]
    if not candidates:
        return False
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return False
    return any(abs(mtime - t) < 2 for t in candidates)


def _apply_file_date(
    path: str, date_str: str, kind: str, ts: float | None = None
) -> None:
    """파일 날짜를 항목 시각으로 보정한다.

    - 파일 수정/접근 시각(mtime) → 파일 탐색기·일부 사진앱의 날짜 정렬에 반영.
    - JPEG 은 EXIF 촬영일(DateTimeOriginal)이 없을 때만 주입 → 사진앱(애플/
      구글 포토)의 날짜 분류에 반영하되, 기존 EXIF 는 보존.
    - MP4/MOV 는 컨테이너(QuickTime) 생성시각이 비어 있을 때만 채운다 →
      Immich 등 사진 서버가 촬영일로 인식한다.

    ``ts`` 는 항목의 정확한 시각. 알 수 없으면(알림장 등) 그 날 정오(KST)를
    쓴다 — 자정 근처 값은 보는 쪽 시간대에 따라 날짜가 밀리기 때문이다.
    """
    if ts is None:
        ts = _date_to_ts(date_str)
    if ts is None:
        return
    # 이미 이 시각으로 보정된 파일이면 전부 건너뛴다(재실행 시 매우 빠름).
    if _already_dated(path, date_str, ts):
        return
    # 메타데이터 쓰기가 파일을 건드려 mtime 을 갱신하므로, 메타데이터를 먼저
    # 처리하고 파일 시각(mtime)은 맨 마지막에 설정한다.
    lower = path.lower()
    if kind == "image" and lower.endswith((".jpg", ".jpeg")):
        _set_jpeg_exif_date(path, datetime.fromtimestamp(ts, _KST))
    elif lower.endswith((".mp4", ".m4v", ".mov")):
        _set_mp4_date(path, ts)
    try:
        os.utime(path, (ts, ts))
    except OSError:
        pass


# EXIF(APP1)는 파일 맨 앞에 있으므로 앞부분만 읽어 촬영일 유무를 판단한다.
_EXIF_HEAD_BYTES = 65536


# 촬영일 태그(DateTimeOriginal)에는 시간대 필드가 없다. 오프셋을 함께 적어 두면
# 사진 서버가 그 시각을 UTC 로 오해하지 않는다(EXIF 2.31 OffsetTime*).
# 키즈노트는 한국 서비스이고 사진도 한국에서 찍히므로 KST 로 본다.
_EXIF_OFFSET = b"+09:00"


def _set_jpeg_exif_date(path: str, dt: datetime) -> None:
    """JPEG 의 EXIF 날짜 정보를 보완한다. 기존 값은 절대 덮어쓰지 않는다.

    - 촬영일이 없으면 항목 시각을 주입한다.
    - 촬영일은 있는데 시간대 오프셋이 없으면 오프셋만 채운다(촬영일은 그대로).

    확인은 파일 전체가 아니라 앞부분(_EXIF_HEAD_BYTES)만 읽어서 하고, 실제
    재작성(전체 파일)은 채울 것이 있을 때만 일어난다.
    """
    try:
        import piexif
    except ImportError:
        return
    try:
        with open(path, "rb") as fh:
            head = fh.read(_EXIF_HEAD_BYTES)
        exif = piexif.load(head)
    except Exception:
        return  # 판단 불가 → 원본을 건드리지 않음

    exif_ifd = exif.setdefault("Exif", {})
    changed = False

    if not exif_ifd.get(piexif.ExifIFD.DateTimeOriginal):
        stamp = dt.strftime("%Y:%m:%d %H:%M:%S").encode()
        exif_ifd[piexif.ExifIFD.DateTimeOriginal] = stamp
        exif_ifd[piexif.ExifIFD.DateTimeDigitized] = stamp
        exif.setdefault("0th", {})[piexif.ImageIFD.DateTime] = stamp
        changed = True

    # 오프셋은 비어 있는 것만 채운다(휴대폰이 남긴 값이 있으면 그대로 둔다).
    for tag in (
        piexif.ExifIFD.OffsetTimeOriginal,
        piexif.ExifIFD.OffsetTimeDigitized,
        piexif.ExifIFD.OffsetTime,
    ):
        if not exif_ifd.get(tag):
            exif_ifd[tag] = _EXIF_OFFSET
            changed = True

    if not changed:
        return
    try:
        piexif.insert(piexif.dump(exif), path)
    except Exception:
        pass


# MP4/QuickTime 시각은 1904-01-01(UTC) 기준 초. 유닉스 epoch 과의 차이.
_MP4_EPOCH_DELTA = 2082844800
# version/flags 다음에 creation·modification time 이 이어지는 박스들.
_MP4_TIME_BOXES = (b"mvhd", b"tkhd", b"mdhd")
# 하위 박스를 품고 있어 재귀 탐색이 필요한 컨테이너 박스.
_MP4_CONTAINERS = (b"moov", b"trak", b"mdia", b"minf", b"stbl")
# 애플이 쓰는 촬영일시 키. 시간대 오프셋을 포함한 문자열이라 해석의 여지가 없다.
_MP4_CREATIONDATE_KEY = b"com.apple.quicktime.creationdate"


def _set_mp4_date(path: str, ts: float) -> None:
    """MP4/MOV 에 촬영일시를 기록한다(비어 있을 때만).

    두 곳에 쓴다. 읽는 쪽이 참고하는 필드가 제각각이라 하나만 쓰면 어긋난다.

    - ``mvhd``/``tkhd``/``mdhd`` 의 생성·수정 시각: 규격상 **UTC** 절대 시각.
    - ``moov/meta`` 의 ``com.apple.quicktime.creationdate``: **로컬시각 +
      오프셋** 문자열(예: ``2023-07-27T12:00:00+0900``).

    키즈노트 동영상은 두 값이 모두 없어 사진 서버가 촬영일을 알 수 없다. 이미
    값이 있으면 실제 촬영 정보로 보고 건드리지 않는다.
    """
    try:
        with open(path, "rb") as fh:
            data = bytearray(fh.read())
    except OSError:
        return

    try:
        if not _patch_mp4_times(data, 0, len(data), int(ts) + _MP4_EPOCH_DELTA):
            return  # 채울 시각 필드가 없었다(이미 값이 있거나 형식이 다름)
        stamp = datetime.fromtimestamp(ts, _KST).strftime("%Y-%m-%dT%H:%M:%S%z")
        data = _insert_mp4_creationdate(data, stamp)
        if not _mp4_structure_ok(data):
            return  # 결과가 이상하면 원본을 그대로 둔다
    except (ValueError, struct.error, IndexError):
        return

    # 통째로 다시 쓰므로, 중간에 실패해도 원본이 남도록 임시 파일 → 교체.
    tmp = path + ".meta"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _mp4_boxes(data, start: int, end: int):
    """[start, end) 구간의 박스를 (offset, size, type, body) 로 순회한다."""
    off = start
    while off + 8 <= end:
        size, box_type = struct.unpack(">I4s", data[off : off + 8])
        body = off + 8
        if size == 1:  # 64비트 확장 크기
            size = struct.unpack(">Q", data[off + 8 : off + 16])[0]
            body = off + 16
        elif size == 0:  # 파일 끝까지
            size = end - off
        if size < 8 or off + size > end:
            return  # 손상됐거나 우리가 다룰 수 있는 형식이 아님
        yield off, size, box_type, body
        off += size


def _mp4_find(data, start: int, end: int, box_type: bytes):
    for off, size, typ, body in _mp4_boxes(data, start, end):
        if typ == box_type:
            return off, size, body
    return None


def _patch_mp4_times(data: bytearray, start: int, end: int, stamp: int) -> int:
    """mvhd/tkhd/mdhd 의 시각이 0 이면 채운다. 채운 박스 수를 반환."""
    filled = 0
    for off, size, typ, body in _mp4_boxes(data, start, end):
        if typ in _MP4_CONTAINERS:
            filled += _patch_mp4_times(data, body, off + size, stamp)
        elif typ in _MP4_TIME_BOXES:
            wide = data[body] == 1  # version
            fmt = ">QQ" if wide else ">II"
            width = struct.calcsize(fmt)
            at = body + 4  # version(1) + flags(3) 다음
            if at + width > off + size:
                continue
            created, modified = struct.unpack_from(fmt, data, at)
            if created or modified:
                continue  # 이미 값이 있음 → 보존
            if not wide and stamp > 0xFFFFFFFF:
                continue  # 32비트 필드에 담기지 않는 값
            struct.pack_into(fmt, data, at, stamp, stamp)
            filled += 1
    return filled


def _insert_mp4_creationdate(data: bytearray, stamp: str) -> bytearray:
    """moov 에 creationdate 키를 담은 meta 박스를 추가한다.

    삽입한 만큼 mdat 이 뒤로 밀리므로 stco/co64 의 청크 오프셋도 함께 옮긴다.
    이 보정을 빠뜨리면 재생이 깨진다. moov 에 이미 meta 가 있으면 손대지 않는다.
    """
    moov = _mp4_find(data, 0, len(data), b"moov")
    if not moov:
        return data
    moov_off, moov_size, moov_body = moov
    moov_end = moov_off + moov_size
    if _mp4_find(data, moov_body, moov_end, b"meta"):
        return data

    meta = _build_mp4_keys_meta(stamp)
    _shift_mp4_chunk_offsets(data, moov_body, moov_end, moov_end, len(meta))
    struct.pack_into(">I", data, moov_off, moov_size + len(meta))
    return data[:moov_end] + meta + data[moov_end:]


def _build_mp4_keys_meta(stamp: str) -> bytearray:
    """creationdate 키 하나를 담은 meta(hdlr+keys+ilst) 박스를 만든다."""

    def box(box_type: bytes, payload: bytes) -> bytes:
        return struct.pack(">I4s", 8 + len(payload), box_type) + payload

    # 핸들러 종류 'mdta' = 키 기반 메타데이터.
    hdlr = box(b"hdlr", bytes(8) + b"mdta" + bytes(13))
    key = struct.pack(">I4s", 8 + len(_MP4_CREATIONDATE_KEY), b"mdta")
    keys = box(b"keys", bytes(4) + struct.pack(">I", 1) + key + _MP4_CREATIONDATE_KEY)
    # data 박스: 타입 1 = UTF-8 문자열, 로케일 0.
    value = box(b"data", struct.pack(">II", 1, 0) + stamp.encode())
    # ilst 항목의 '타입' 자리에는 keys 의 1-기반 인덱스가 들어간다.
    ilst = box(b"ilst", struct.pack(">II", 8 + len(value), 1) + value)
    # moov 직속 meta 는 QuickTime 스타일이라 version/flags 를 두지 않는다.
    return bytearray(box(b"meta", hdlr + keys + ilst))


def _shift_mp4_chunk_offsets(
    data: bytearray, start: int, end: int, insert_at: int, delta: int
) -> None:
    """stco/co64 항목 중 삽입 지점 이후를 가리키는 값에 delta 를 더한다."""
    for off, size, typ, body in _mp4_boxes(data, start, end):
        if typ in _MP4_CONTAINERS:
            _shift_mp4_chunk_offsets(data, body, off + size, insert_at, delta)
        elif typ in (b"stco", b"co64"):
            fmt = ">Q" if typ == b"co64" else ">I"
            width = struct.calcsize(fmt)
            count = struct.unpack_from(">I", data, body + 4)[0]
            at = body + 8
            for _ in range(count):
                if at + width > off + size:
                    break
                (value,) = struct.unpack_from(fmt, data, at)
                if value >= insert_at:
                    struct.pack_into(fmt, data, at, value + delta)
                at += width


def _mp4_structure_ok(data) -> bool:
    """최상위 박스들이 파일 끝까지 빈틈없이 이어지는지 확인한다."""
    covered = 0
    for off, size, _typ, _body in _mp4_boxes(data, 0, len(data)):
        if off != covered:
            return False
        covered = off + size
    return covered == len(data)


def _first_line(text: str | None) -> str:
    if not text:
        return ""
    return text.strip().splitlines()[0] if text.strip() else ""


def _item_has_text(item: dict) -> bool:
    return bool((item.get("content") or item.get("title") or "").strip())


def _ext_from_url(url: str, *, default: str) -> str:
    path = urlsplit(url).path
    _, dot, ext = path.rpartition(".")
    if dot and 1 <= len(ext) <= 5 and ext.isalnum():
        return ext.lower()
    return default


def _dir_has_other_id(item_dir: str, item_id) -> bool:
    """item_dir 에 다른 항목의 metadata.json 이 이미 존재하면 True.

    같은 날짜·제목이라도 서로 다른 항목이면 폴더를 분리하기 위한 판별.
    같은 항목(id 일치)이면 재실행 시 같은 폴더를 재사용한다.
    """
    meta_path = os.path.join(item_dir, "metadata.json")
    if not os.path.exists(meta_path):
        return False
    try:
        with open(meta_path, encoding="utf-8") as fh:
            existing = json.load(fh)
    except (OSError, ValueError):
        return False
    return existing.get("id") != item_id


def _write_metadata(item_dir: str, item: dict) -> None:
    """항목의 원본 JSON과 본문 텍스트를 함께 저장한다."""
    os.makedirs(item_dir, exist_ok=True)
    meta_path = os.path.join(item_dir, "metadata.json")
    if not os.path.exists(meta_path):
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(item, fh, ensure_ascii=False, indent=2)
    content = (item.get("content") or "").strip()
    if content:
        txt_path = os.path.join(item_dir, "content.txt")
        if not os.path.exists(txt_path):
            with open(txt_path, "w", encoding="utf-8") as fh:
                if item.get("title"):
                    fh.write(item["title"] + "\n\n")
                fh.write(content + "\n")


def _slash_variants(template: str) -> list[str]:
    """trailing slash 유무 두 형태를 반환(있는 형태 먼저).

    쿼리스트링(``?...``)이 있으면 슬래시를 붙이지 않고 그대로 둔다.
    """
    if "?" in template:
        return [template]
    stripped = template.rstrip("/")
    return [stripped + "/", stripped]


def discover_endpoints(
    client: KidsNoteClient, child: Child, types: list[str] | None = None
) -> dict[str, str | None]:
    """콘텐츠 타입별로 후보 엔드포인트를 실제 호출해 동작하는 것을 찾는다.

    각 후보에 대해 trailing slash 유무 두 형태를 모두 시도한다. 200 응답에
    ``results`` 가 들어있으면 그 형태를 확정된 엔드포인트로 반환한다.
    """
    from .client import BASE_URL

    types = types or list(CONTENT_TYPES.keys())
    resolved: dict[str, str | None] = {}
    for ctype in types:
        found: str | None = None
        for base_template in CONTENT_TYPES[ctype]["endpoints"]:
            for template in _slash_variants(base_template):
                path = template.format(child_id=child.id)
                status, count = client.probe(BASE_URL + path)
                logger.info(
                    "  [%s] %s → HTTP %s%s",
                    CONTENT_TYPES[ctype]["label"],
                    template,
                    status,
                    f" (count={count})" if count is not None else "",
                )
                if status == 200 and count is not None:
                    found = template
                    break
            if found:
                break
        resolved[ctype] = found
    return resolved
