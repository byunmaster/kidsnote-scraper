"""키즈노트 알림장·앨범의 사진/동영상을 일괄 다운로드하는 프로그램."""

from importlib.metadata import PackageNotFoundError, version

try:
    # 설치된 패키지 메타데이터(pyproject.toml 의 version)를 그대로 쓴다.
    # 하드코딩하면 릴리스마다 pyproject 와 어긋나므로 여기서 끌어온다.
    __version__ = version("kidsnote-downloader")
except PackageNotFoundError:  # 설치 없이 소스로 실행하는 경우
    __version__ = "0.0.0+dev"
