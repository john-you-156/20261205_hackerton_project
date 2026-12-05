"""색상 감지 도구: 현장 색 추출(스포이드), HSV 범위 마스크, 표시용 색 변환.

HSV 는 OpenCV 기준(H 0~179, S 0~255, V 0~255). 빨강은 H 가 0 과 179 양 끝에 걸쳐 있으므로
색상 거리를 원형으로 계산한다.
"""
import math

import cv2
import numpy as np

DEFAULT_RED_HSV = [0, 210, 230]


def sample_hsv(bgr, x, y, radius=4):
    """(x, y) 주변 작은 영역에서 '불빛 색'을 뽑는다.

    불빛 가운데는 하얗게 날아가는 경우가 많아, 채도×밝기가 높은 절반의 픽셀만 사용한다.
    """
    h, w = bgr.shape[:2]
    x, y = int(round(x)), int(round(y))
    x1, x2 = max(0, x - radius), min(w, x + radius + 1)
    y1, y2 = max(0, y - radius), min(h, y + radius + 1)
    if x2 <= x1 or y2 <= y1:
        return None
    hsv = cv2.cvtColor(bgr[y1:y2, x1:x2], cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float64)
    score = hsv[:, 1] * hsv[:, 2]
    top = hsv[score >= np.percentile(score, 50)]
    ang = top[:, 0] * (2 * math.pi / 180.0)
    hue = (math.degrees(math.atan2(np.sin(ang).mean(), np.cos(ang).mean())) / 2.0) % 180
    return [int(round(hue)) % 180, int(np.median(top[:, 1])), int(np.median(top[:, 2]))]


def hsv_to_bgr(hsv):
    px = np.uint8([[[int(hsv[0]) % 180, int(hsv[1]), int(hsv[2])]]])
    b, g, r = cv2.cvtColor(px, cv2.COLOR_HSV2BGR)[0, 0]
    return int(b), int(g), int(r)


def hsv_to_hex(hsv):
    b, g, r = hsv_to_bgr(hsv)
    return f"#{r:02x}{g:02x}{b:02x}"


def rgb_to_hsv(rgb):
    r, g, b = (int(v) for v in rgb[:3])
    h, s, v = cv2.cvtColor(np.uint8([[[b, g, r]]]), cv2.COLOR_BGR2HSV)[0, 0]
    return [int(h), int(s), int(v)]


def color_bounds(target, h_tol, s_tol, v_tol, s_floor=40, v_floor=40):
    """inRange 에 쓸 (lo, hi) 쌍 목록. 빨강처럼 H 가 경계를 넘으면 두 구간으로 나눈다."""
    th, ts, tv = (int(v) for v in target)
    h_tol = int(max(1, min(89, h_tol)))
    s_lo = int(max(s_floor, min(255, ts - s_tol)))
    v_lo = int(max(v_floor, min(255, tv - v_tol)))
    lo_h, hi_h = th - h_tol, th + h_tol
    ranges = []
    if lo_h < 0:
        ranges.append(((0, s_lo, v_lo), (hi_h, 255, 255)))
        ranges.append(((180 + lo_h, s_lo, v_lo), (179, 255, 255)))
    elif hi_h > 179:
        ranges.append(((lo_h, s_lo, v_lo), (179, 255, 255)))
        ranges.append(((0, s_lo, v_lo), (hi_h - 180, 255, 255)))
    else:
        ranges.append(((lo_h, s_lo, v_lo), (hi_h, 255, 255)))
    return [(np.array(lo, np.uint8), np.array(hi, np.uint8)) for lo, hi in ranges]


def color_mask(bgr, bounds):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = None
    for lo, hi in bounds:
        m = cv2.inRange(hsv, lo, hi)
        mask = m if mask is None else cv2.bitwise_or(mask, m)
    return mask
