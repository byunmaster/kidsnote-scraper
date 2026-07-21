"""앱 아이콘 생성 스크립트.

키즈노트 스타일의 따뜻한 노랑 배경에 사진(그림) + 다운로드 화살표 글리프를 얹은
아이콘을 그려 icon.png / icon.ico / icon.icns(맥, iconutil 필요)로 내보낸다.

사용:  python packaging/make_icon.py
"""

from __future__ import annotations

import os
import subprocess
import sys

from PIL import Image, ImageChops, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
SS = 2048  # 슈퍼샘플링 후 축소해 부드럽게

# 색상 (키즈노트 계열 따뜻한 노랑~주황)
TOP = (255, 209, 71)
BOTTOM = (250, 179, 22)
WHITE = (255, 255, 255, 255)
SKIN = (255, 214, 170, 255)
HAIR = (74, 55, 45, 255)
SHIRT = (226, 66, 62, 255)
CHEEK = (255, 158, 140, 210)
FACE_DARK = (60, 46, 40, 255)
BAND = (243, 90, 130, 255)  # 머리끈


def _rounded_mask(size: int, radius: int) -> Image.Image:
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def draw_icon() -> Image.Image:
    img = Image.new("RGBA", (SS, SS), (0, 0, 0, 0))

    # 배경: 세로 그라데이션을 둥근 사각형으로 마스킹
    grad = Image.new("RGB", (SS, SS))
    gd = ImageDraw.Draw(grad)
    for y in range(SS):
        t = y / SS
        gd.line(
            [(0, y), (SS, y)],
            fill=(
                int(TOP[0] * (1 - t) + BOTTOM[0] * t),
                int(TOP[1] * (1 - t) + BOTTOM[1] * t),
                int(TOP[2] * (1 - t) + BOTTOM[2] * t),
            ),
        )
    img.paste(grad, (0, 0), _rounded_mask(SS, int(SS * 0.225)))
    d = ImageDraw.Draw(img)

    # 사진 카드(흰색 둥근 사각형) — 여백을 줄여 크게
    m = int(SS * 0.15)
    top = int(SS * 0.125)
    card = [m, top, SS - m, top + int(SS * 0.47)]
    card_radius = int(SS * 0.055)
    d.rounded_rectangle(card, radius=card_radius, fill=WHITE)

    cx0, cy0, cx1, cy1 = card
    cw = cx1 - cx0
    ch = cy1 - cy0
    cx = cx0 + cw // 2

    # 어린아이 초상(카드 안에 그린 뒤 카드 모양으로 클리핑)
    kid = Image.new("RGBA", (SS, SS), (0, 0, 0, 0))
    kd = ImageDraw.Draw(kid)

    hr = int(cw * 0.19)
    hcy = cy0 + int(ch * 0.44)

    # 옷(빨간 상의)
    sh_w = int(cw * 0.40)
    sh_h = int(ch * 0.36)
    sh_cy = cy1 + int(ch * 0.03)
    kd.ellipse([cx - sh_w, sh_cy - sh_h, cx + sh_w, sh_cy + sh_h], fill=SHIRT)

    # 목(살짝 보이게)
    kd.rounded_rectangle(
        [cx - int(hr * 0.38), hcy + int(hr * 0.55), cx + int(hr * 0.38), hcy + int(hr * 1.28)],
        radius=int(hr * 0.2), fill=SKIN,
    )

    # 양갈래 묶은 머리(머리 뒤·양옆). 머리 뒤에 그려 머리에 살짝 가리게.
    pw, ph = int(hr * 0.46), int(hr * 0.72)
    for sx in (-1, 1):
        pcx = cx + sx * int(hr * 1.02)
        pcy = hcy + int(hr * 0.02)
        kd.ellipse([pcx - pw, pcy - ph, pcx + pw, pcy + ph], fill=HAIR)

    # 얼굴
    head = [cx - hr, hcy - hr, cx + hr, hcy + hr]
    kd.ellipse(head, fill=SKIN)

    # 윗머리 + 앞머리(정수리부터 이마까지 덮기)
    kd.pieslice(
        [cx - hr, hcy - hr, cx + hr, hcy + hr - int(hr * 0.28)],
        180, 360, fill=HAIR,
    )

    # 머리끈(양갈래 묶은 자리)
    tie_r = int(hr * 0.16)
    for sx in (-1, 1):
        tcx = cx + sx * int(hr * 0.82)
        tcy = hcy + int(hr * 0.05)
        kd.ellipse([tcx - tie_r, tcy - tie_r, tcx + tie_r, tcy + tie_r], fill=BAND)

    # 볼(발그레)
    ck_r = int(hr * 0.16)
    for sx in (-1, 1):
        ccx = cx + sx * int(hr * 0.55)
        ccy = hcy + int(hr * 0.34)
        kd.ellipse([ccx - ck_r, ccy - ck_r, ccx + ck_r, ccy + ck_r], fill=CHEEK)
    # 눈
    eye_r = int(hr * 0.11)
    for sx in (-1, 1):
        ecx = cx + sx * int(hr * 0.40)
        ecy = hcy + int(hr * 0.14)
        kd.ellipse([ecx - eye_r, ecy - eye_r, ecx + eye_r, ecy + eye_r], fill=FACE_DARK)
    # 미소
    kd.arc(
        [cx - int(hr * 0.40), hcy + int(hr * 0.16), cx + int(hr * 0.40), hcy + int(hr * 0.74)],
        start=20, end=160, fill=FACE_DARK, width=int(SS * 0.012),
    )

    # 카드 밖으로 새는 부분 잘라내기
    card_mask = Image.new("L", (SS, SS), 0)
    ImageDraw.Draw(card_mask).rounded_rectangle(card, radius=card_radius, fill=255)
    r_, g_, b_, a_ = kid.split()
    kid.putalpha(ImageChops.multiply(a_, card_mask))
    img.alpha_composite(kid)
    d = ImageDraw.Draw(img)

    # 다운로드 화살표 (카드 아래, 겹치지 않게)
    ax = SS // 2
    shaft_w = int(SS * 0.062)
    shaft_top = int(SS * 0.645)
    shaft_bot = int(SS * 0.75)
    d.rounded_rectangle(
        [ax - shaft_w // 2, shaft_top, ax + shaft_w // 2, shaft_bot],
        radius=shaft_w // 2,
        fill=WHITE,
    )
    head = int(SS * 0.092)
    d.polygon(
        [
            (ax - head, shaft_bot - int(SS * 0.005)),
            (ax + head, shaft_bot - int(SS * 0.005)),
            (ax, shaft_bot + int(SS * 0.082)),
        ],
        fill=WHITE,
    )
    # 받침 선(트레이)
    tray_w = int(SS * 0.19)
    tray_y = int(SS * 0.875)
    th = int(SS * 0.028)
    d.rounded_rectangle(
        [ax - tray_w, tray_y, ax + tray_w, tray_y + th],
        radius=th // 2,
        fill=WHITE,
    )

    return img.resize((1024, 1024), Image.LANCZOS)


def main() -> None:
    icon = draw_icon()
    png_path = os.path.join(HERE, "icon.png")
    ico_path = os.path.join(HERE, "icon.ico")
    icon.save(png_path)
    icon.save(
        ico_path,
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("saved:", png_path)
    print("saved:", ico_path)

    # macOS: iconutil 로 .icns 생성
    if sys.platform == "darwin":
        iconset = os.path.join(HERE, "icon.iconset")
        os.makedirs(iconset, exist_ok=True)
        specs = [
            (16, "16x16"), (32, "16x16@2x"),
            (32, "32x32"), (64, "32x32@2x"),
            (128, "128x128"), (256, "128x128@2x"),
            (256, "256x256"), (512, "256x256@2x"),
            (512, "512x512"), (1024, "512x512@2x"),
        ]
        for size, name in specs:
            icon.resize((size, size), Image.LANCZOS).save(
                os.path.join(iconset, f"icon_{name}.png")
            )
        icns_path = os.path.join(HERE, "icon.icns")
        subprocess.run(
            ["iconutil", "-c", "icns", iconset, "-o", icns_path], check=True
        )
        print("saved:", icns_path)


if __name__ == "__main__":
    main()
