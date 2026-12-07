"""경고등 학습.

- 켜짐 학습: 경고등이 켜진 장면에서 불빛 부분을 '범위(드래그)'로 지정하면
    1) 색 범위(H 중심·허용폭, 최소 채도·밝기)를 영역 안 픽셀 분포로 계산하고
    2) 불빛 덩어리의 형태(면적·가로세로·모양 템플릿·위치)를 기억한다.
  여러 번 학습하면 예시가 쌓이고(최대 5개), 판정 때 가장 잘 맞는 예시를 쓴다.
- 정상(꺼짐) 학습: 불이 꺼진 평소 화면을 기억해, 평소에도 같은 색인 부분(스티커·광고 등)은
  판정에서 뺀다.
학습에 쓴 장면은 learn/ 폴더에 PNG 로 저장되어 나중에 AI 학습 자료로도 쓸 수 있다.
"""
import math
import os
import time

import cv2
import numpy as np

from .colorutil import color_bounds
from .paths import data_dir

TMPL = 16
MAX_ON_SAMPLES = 5
KERNEL5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
KERNEL3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


# ---------------------------------------------------------------------- 파일
def learn_dir():
    return data_dir("learn")


def save_png(path, img):
    ok, buf = cv2.imencode(".png", img)
    if ok:
        with open(path, "wb") as f:
            f.write(buf.tobytes())
    return ok


def load_png(path):
    if not path or not os.path.exists(path):
        return None
    data = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


# ---------------------------------------------------------------------- 색
def _circular_stats(hues):
    ang = hues.astype(np.float64) * (2 * math.pi / 180.0)
    c, s = float(np.cos(ang).mean()), float(np.sin(ang).mean())
    mean = (math.degrees(math.atan2(s, c)) / 2.0) % 180
    r = min(1.0, math.hypot(c, s))
    std = math.degrees(math.sqrt(max(0.0, -2.0 * math.log(max(r, 1e-9))))) / 2.0
    return mean, std


def color_model_from_region(region_bgr, off_region=None, region_mask=None):
    """영역 안에서 '색이 있는 밝은 픽셀'(불빛)을 골라 색 범위를 만든다.

    off_region(같은 위치의 정상 화면)이 있으면 평소와 달라진 픽셀만 불빛 후보로 본다.
    region_mask(2D uint8)가 있으면 마스크 안쪽 픽셀만 사용한다.
    반환: {"hsv": [h, s, v], "tol": [h_tol, s_tol, v_tol]} 또는 None
    """
    if region_bgr is None or region_bgr.size == 0:
        return None
    hsv = cv2.cvtColor(region_bgr, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float64)
    keep = (hsv[:, 1] >= 50) & (hsv[:, 2] >= 90)
    if region_mask is not None and region_mask.shape == region_bgr.shape[:2]:
        keep &= (region_mask.reshape(-1) > 0)
    if off_region is not None and off_region.shape == region_bgr.shape:
        diff = cv2.absdiff(region_bgr, off_region).max(axis=2).reshape(-1)
        changed = keep & (diff >= 40)
        if changed.sum() >= 3:
            keep = changed
    cand = hsv[keep]
    if len(cand) < 3:
        return None
    score = cand[:, 1] * cand[:, 2]
    top = cand[score >= np.percentile(score, 60)]
    if len(top) < 3:
        top = cand
    hue, hue_std = _circular_stats(top[:, 0])
    s_med, v_med = float(np.median(top[:, 1])), float(np.median(top[:, 2]))
    s_lo = max(40.0, float(np.percentile(top[:, 1], 10)) - 25)
    v_lo = max(60.0, float(np.percentile(top[:, 2], 10)) - 30)
    h_tol = int(round(min(25.0, max(6.0, 2.5 * hue_std + 4))))
    return {
        "hsv": [int(round(hue)) % 180, int(round(s_med)), int(round(v_med))],
        "tol": [h_tol, int(max(0, round(s_med - s_lo))), int(max(0, round(v_med - v_lo)))],
    }


def bounds_of(model):
    h_tol, s_tol, v_tol = model.get("tol", [12, 90, 90])
    return color_bounds(model["hsv"], h_tol, s_tol, v_tol)


def lamp_mask(hsv, bounds):
    """색 범위 마스크 + 하얗게 날아간 불빛 가운데(색 픽셀 바로 옆의 아주 밝은 픽셀)까지 포함."""
    mask = None
    for lo, hi in bounds:
        m = cv2.inRange(hsv, lo, hi)
        mask = m if mask is None else cv2.bitwise_or(mask, m)
    if cv2.countNonZero(mask):
        bright = cv2.inRange(hsv, (0, 0, 225), (179, 255, 255))
        near = cv2.dilate(mask, KERNEL5)
        mask = cv2.bitwise_or(mask, cv2.bitwise_and(bright, near))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, KERNEL3)
    return mask


# ---------------------------------------------------------------------- 형태
def _template_bits(blob_mask):
    small = cv2.resize(blob_mask, (TMPL, TMPL), interpolation=cv2.INTER_AREA)
    return "".join("1" if v > 127 else "0" for v in small.ravel())


def template_array(bits):
    if not bits or len(bits) != TMPL * TMPL:
        return None
    return np.frombuffer(bits.encode("ascii"), dtype=np.uint8).reshape(TMPL, TMPL) == ord("1")


HUE_NAMES = [(8, "빨강"), (22, "주황"), (35, "노랑"), (85, "초록"), (100, "청록"), (130, "파랑"), (150, "보라"),
             (170, "분홍"), (180, "빨강")]


def hue_name(hsv):
    h, s, v = hsv
    if s < 50:
        return "흰색·회색 계열" if v > 150 else "어두운 색"
    return next(name for limit, name in HUE_NAMES if h < limit) + " 계열"


def learn_on(work_bgr, region_px, off_work=None, poly_mask=None):
    """켜진 불빛 영역(작업 영상 픽셀 좌표 x1,y1,x2,y2)에서 색·형태 예시 하나를 만든다.

    off_work: 같은 크기의 정상(꺼짐) 화면. 있으면 평소와 달라진 부분만 불빛으로 본다.
    poly_mask: 전체 작업 영상 크기의 자유 다각형 마스크(선택). 있으면 안쪽 픽셀만 학습.
    반환: (sample, "") 또는 (None, 오류 메시지)
    """
    h, w = work_bgr.shape[:2]
    x1, y1, x2, y2 = (int(round(v)) for v in region_px)
    x1, x2 = sorted((max(0, x1), min(w, x2)))
    y1, y2 = sorted((max(0, y1), min(h, y2)))
    if x2 - x1 < 2 or y2 - y1 < 2:
        return None, "영역이 너무 작습니다."
    region = work_bgr[y1:y2, x1:x2]
    off_region = off_work[y1:y2, x1:x2] if off_work is not None and off_work.shape == work_bgr.shape else None
    rmask = poly_mask[y1:y2, x1:x2] if poly_mask is not None and poly_mask.shape == (h, w) else None
    model = color_model_from_region(region, off_region, region_mask=rmask)
    if model is None:
        return None, "선택한 범위에서 색이 있는 불빛을 찾지 못했습니다.\n불이 켜진 장면에서 불빛을 감싸 주세요."
    mask = lamp_mask(cv2.cvtColor(region, cv2.COLOR_BGR2HSV), bounds_of(model))
    if rmask is not None:
        mask = cv2.bitwise_and(mask, rmask)
    n, labels, stats, cents = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return None, "불빛 모양을 찾지 못했습니다. 범위를 불빛에 조금 더 맞춰 주세요."
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    bx, by, bw, bh, area = (int(v) for v in stats[i])
    blob = ((labels[by:by + bh, bx:bx + bw] == i).astype(np.uint8)) * 255
    cx, cy = x1 + float(cents[i][0]), y1 + float(cents[i][1])
    shape = {
        "area": area / float(w * h),
        "w": bw / float(w),
        "h": bh / float(h),
        "cx": cx / float(w),
        "cy": cy / float(h),
        "tmpl": _template_bits(blob),
    }
    return {"color": model, "shape": shape, "t": time.time()}, ""


class LearnedShape:
    """판정용으로 픽셀 단위로 풀어 둔 학습 예시."""

    def __init__(self, sample, work_w, work_h, roi_rect):
        self.bounds = bounds_of(sample["color"])
        sh = sample["shape"]
        rx1, ry1, _rx2, _ry2 = roi_rect
        self.area = max(1.0, sh["area"] * work_w * work_h)
        self.aspect = max(1e-3, (sh["w"] * work_w) / max(1e-3, sh["h"] * work_h))
        self.cx = sh["cx"] * work_w - rx1  # ROI 기준 좌표
        self.cy = sh["cy"] * work_h - ry1
        self.tmpl = template_array(sh.get("tmpl"))
        self.pos_tol = 2.5 * math.sqrt(self.area) + 6.0
        self.off_mask = None

    def score(self, mask):
        """마스크 안 덩어리 중 학습한 불빛과 가장 닮은 것의 점수(0~1)와 박스."""
        n, labels, stats, cents = cv2.connectedComponentsWithStats(mask, connectivity=8)
        best, best_box = 0.0, None
        for j in range(1, n):
            a = float(stats[j, cv2.CC_STAT_AREA])
            if a < max(2.0, 0.2 * self.area):
                continue
            d = math.hypot(cents[j][0] - self.cx, cents[j][1] - self.cy)
            pos = max(0.0, 1.0 - d / self.pos_tol)
            if pos <= 0:
                continue
            size = min(a / self.area, self.area / a)
            bx, by, bw, bh = (int(v) for v in stats[j, :4])
            asp = bw / max(1.0, bh)
            aspect = min(asp / self.aspect, self.aspect / asp)
            iou = 0.5
            if self.tmpl is not None:
                blob = ((labels[by:by + bh, bx:bx + bw] == j).astype(np.uint8)) * 255
                cur = cv2.resize(blob, (TMPL, TMPL), interpolation=cv2.INTER_AREA) > 127
                union = np.logical_or(cur, self.tmpl).sum()
                iou = float(np.logical_and(cur, self.tmpl).sum()) / union if union else 0.0
            s = math.sqrt(size) * (0.6 + 0.4 * aspect) * (0.5 + 0.5 * iou) * math.sqrt(pos)
            if s > best:
                best, best_box = s, (bx, by, bw, bh)
        return best, best_box
