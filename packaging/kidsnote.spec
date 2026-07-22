# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 스펙 — 크로스플랫폼 GUI 빌드.

- web/index.html 을 번들에 포함(경로 구분자 문제 없이 datas 튜플로 처리).
- macOS 는 .app 번들, Windows 는 단일 실행파일(exe)로 생성.
- 빌드: pyinstaller packaging/kidsnote.spec --noconfirm  (저장소 루트에서 실행)
"""

import os
import sys

APP_NAME = "KidsnoteDownloader"
# SPECPATH 는 이 스펙 파일이 있는 packaging/ 디렉터리. 그 상위가 저장소 루트.
ROOT = os.path.dirname(SPECPATH)

ICON_ICNS = os.path.join(ROOT, "packaging", "icon.icns")  # macOS
ICON_ICO = os.path.join(ROOT, "packaging", "icon.ico")  # Windows

datas = [
    (
        os.path.join(ROOT, "src", "kidsnote_downloader", "gui", "web", "index.html"),
        os.path.join("kidsnote_downloader", "gui", "web"),
    ),
]

a = Analysis(
    [os.path.join(ROOT, "packaging", "launch_gui.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=[],
    datas=datas,
    hiddenimports=["piexif"],  # 지연 import 라 명시적으로 포함
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

if sys.platform == "darwin":
    # macOS: onedir + .app 번들 (GUI 앱은 디렉터리 번들이 정석)
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        name=APP_NAME,
    )
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=ICON_ICNS,
        bundle_identifier="com.byunmaster.kidsnote-downloader",
        info_plist={
            "NSHighResolutionCapable": True,
            "CFBundleName": "키즈노트 다운로더",
            "CFBundleDisplayName": "키즈노트 다운로더",
        },
    )
else:
    # Windows: 단일 실행파일(onefile) — 압축 없이 그대로 배포
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=APP_NAME,
        icon=ICON_ICO,  # Windows .exe 아이콘
        console=False,  # 창 앱(콘솔 없음)
        disable_windowed_traceback=False,
        argv_emulation=False,
    )
