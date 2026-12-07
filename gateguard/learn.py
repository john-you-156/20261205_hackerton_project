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


# ---------------------------------------------------------------------- 이진화 기준 학습 (켜짐 / 정상)
def _bright_threshold_between(bg_hi, on_core_lo, on_core_med, on_p90):
    """어두운 배경 상한(bg_hi)과 켜진 불빛 본체 밝기 사이의 최적 이진화 기준값(120~245).

    오탐을 줄이기 위해 배경보다 불빛 쪽에 살짝 가까운 지점(배경 35% + 불빛 65%)을 택한다.
    """
    on_ref = 0.5 * (float(on_core_lo) + float(on_core_med))
    raw = 0.35 * float(bg_hi) + 0.65 * on_ref
    hi_cap = max(120.0, float(on_p90) - 5.0)
    return int(min(245, max(120, round(min(raw, hi_cap)))))


def _bright_alarm_params(off_px, on_px, cur_ratio=1.5):
    """평소(off_px)와 켜짐(on_px) 흰색 면적의 중간 지점으로 경보 기준(ratio, add)을 계산."""
    gap = float(on_px) - float(off_px)
    if gap <= 2.0:
        return round(max(1.2, float(cur_ratio)), 2), 3
    target = float(off_px) + max(3.0, gap * 0.5)
    add = max(3, int(round(target - float(off_px))))
    if off_px >= 2.0:
        ratio = round(max(1.2, min(5.0, target / float(off_px))), 2)
    else:
        ratio = 1.5
    return ratio, add


def learn_bright_on(work_bgr, roi_rect, roi_mask, on_mask, zone=None):
    """이진화 기준 켜짐 학습: 사용자가 연필로 고른 켜진 불빛 영역(on_mask)으로
    최적 밝기 기준값(bright_thr)과 켜짐 흰색 면적(bright_on_frac)을 계산한다.

    반환: (updates_dict, stats_dict, err_msg)
    """
    from .detector import BRIGHT_DEFAULTS, auto_threshold, white_mask

    zone = zone or {}
    x1, y1, x2, y2 = roi_rect
    if work_bgr is None or x2 <= x1 or y2 <= y1 or roi_mask is None or roi_mask.size == 0:
        return None, None, "ROI 영역이 올바르지 않습니다."
    roi_area = float(cv2.countNonZero(roi_mask))
    if roi_area < 4:
        return None, None, "ROI 영역이 너무 작습니다."

    gray = cv2.cvtColor(work_bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    local_on = on_mask[y1:y2, x1:x2] if on_mask is not None and on_mask.shape == work_bgr.shape[:2] else roi_mask
    in_on = cv2.bitwise_and(local_on, roi_mask)
    if cv2.countNonZero(in_on) < 3:
        in_on = local_on if cv2.countNonZero(local_on) >= 3 else roi_mask
    on_vals = gray[in_on > 0]
    if on_vals.size < 3:
        return None, None, "선택한 영역이 너무 작습니다. 불빛을 조금 더 넓게 그려 주세요."

    # 연필로 그릴 때 살짝 딸려 들어온 어두운 테두리를 제외하고 밝은 상위 50% 를 불빛 본체로 계산
    top_cut = float(np.percentile(on_vals, 50))
    core = on_vals[on_vals >= top_cut]
    if core.size < 3:
        core = on_vals
    on_core_lo = float(np.percentile(core, 25))
    on_core_med = float(np.percentile(core, 50))
    on_p90 = float(np.percentile(on_vals, 90))

    # 배경 밝기 기준: 정상 상태 학습값이 있으면 최우선, 없으면 ROI 안 선택 밖 영역
    bg_hi = None
    if zone.get("bright_off_p95") is not None:
        bg_hi = float(zone["bright_off_p95"])
    else:
        bg_mask = cv2.bitwise_and(roi_mask, cv2.bitwise_not(in_on))
        if cv2.countNonZero(bg_mask) >= 6:
            bg_hi = float(np.percentile(gray[bg_mask > 0], 95))

    if bg_hi is not None and on_core_med > bg_hi + 8.0:
        thr = _bright_threshold_between(bg_hi, on_core_lo, on_core_med, on_p90)
    else:
        thr = auto_threshold(work_bgr, roi_rect, in_on)
        if on_p90 > 125:
            thr = min(thr, int(round(on_p90 - 5)))
        thr = int(min(245, max(120, thr)))

    wmask = white_mask(work_bgr, roi_rect, roi_mask, thr)
    on_white = int(cv2.countNonZero(wmask)) if wmask is not None else 0
    if on_white < 2:
        thr = int(min(245, max(120, round(on_core_med - 5))))
        wmask = white_mask(work_bgr, roi_rect, roi_mask, thr)
        on_white = int(cv2.countNonZero(wmask)) if wmask is not None else 0

    on_frac = round(on_white / roi_area, 6)
    base_frac = zone.get("bright_base_frac")
    cur_ratio = float(zone.get("bright_ratio", BRIGHT_DEFAULTS["bright_ratio"]))
    if base_frac is not None:
        off_px = float(base_frac) * roi_area
        ratio, add = _bright_alarm_params(off_px, on_white, cur_ratio)
    else:
        off_px = None
        ratio = round(max(1.2, cur_ratio), 2)
        add = max(3, int(round(on_white * 0.35)))

    upd = {
        "mode": "bright",
        "bright_thr": thr,
        "bright_on_frac": on_frac,
        "bright_on_val": int(round(on_core_lo)),
        "bright_on_med": int(round(on_core_med)),
        "bright_on_p90": int(round(on_p90)),
        "bright_ratio": ratio,
        "bright_add": add,
        "light_mode": zone.get("light_mode", "any"),
        "hold_sec": float(zone.get("hold_sec", 0.3)),
    }
    stats = {
        "thr": thr,
        "on_white": on_white,
        "roi_area": int(round(roi_area)),
        "on_pct": on_white / roi_area,
        "off_px": off_px,
        "ratio": ratio,
        "add": add,
        "need": (max(off_px * ratio, off_px + add, 1.0) if off_px is not None else None),
    }
    return upd, stats, ""


def learn_bright_off(work_bgr, roi_rect, roi_mask, zone=None):
    """이진화 기준 정상(꺼짐) 상태 학습: 평소 화면의 배경 밝기와 평소 흰색 면적(bright_base_frac)을 저장하고,
    켜짐 학습 정보가 있으면 둘 사이의 최적 밝기 기준값과 경보 기준을 자동 계산한다.

    반환: (updates_dict, stats_dict)
    """
    from .detector import BRIGHT_DEFAULTS, auto_threshold, white_mask

    zone = zone or {}
    x1, y1, x2, y2 = roi_rect
    if work_bgr is None or x2 <= x1 or y2 <= y1 or roi_mask is None or roi_mask.size == 0:
        return None, None
    roi_area = float(cv2.countNonZero(roi_mask))
    if roi_area < 4:
        return None, None

    gray = cv2.cvtColor(work_bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    off_vals = gray[roi_mask > 0]
    if off_vals.size < 3:
        return None, None
    off_p95 = float(np.percentile(off_vals, 95))
    off_p98 = float(np.percentile(off_vals, 98))

    if zone.get("bright_on_val") is not None and zone.get("bright_on_med") is not None:
        on_p25 = float(zone["bright_on_val"])
        on_p50 = float(zone["bright_on_med"])
        on_p90 = float(zone.get("bright_on_p90", on_p50))
        if on_p50 > off_p95 + 8.0:
            thr = _bright_threshold_between(off_p95, on_p25, on_p50, on_p90)
        else:
            thr = int(zone.get("bright_thr", BRIGHT_DEFAULTS["bright_thr"]))
    elif zone.get("bright_thr") is not None:
        thr = int(zone["bright_thr"])
    else:
        thr = int(min(240, max(140, round(max(auto_threshold(work_bgr, roi_rect, roi_mask), off_p98 + 12.0)))))

    wmask = white_mask(work_bgr, roi_rect, roi_mask, thr)
    off_white = int(cv2.countNonZero(wmask)) if wmask is not None else 0
    base_frac = round(off_white / roi_area, 6)

    upd = {
        "mode": "bright",
        "bright_thr": thr,
        "bright_base_frac": base_frac,
        "bright_off_p95": int(round(off_p95)),
        "light_mode": zone.get("light_mode", "any"),
        "hold_sec": float(zone.get("hold_sec", 0.3)),
    }
    cur_ratio = float(zone.get("bright_ratio", BRIGHT_DEFAULTS["bright_ratio"]))
    cur_add = int(zone.get("bright_add", BRIGHT_DEFAULTS["bright_add"]))
    if zone.get("bright_on_frac") is not None:
        on_px = float(zone["bright_on_frac"]) * roi_area
        ratio, add = _bright_alarm_params(off_white, on_px, cur_ratio)
        upd["bright_ratio"] = ratio
        upd["bright_add"] = add
    else:
        ratio, add = cur_ratio, cur_add
        upd.setdefault("bright_ratio", ratio)
        upd.setdefault("bright_add", add)

    need = max(off_white * ratio, off_white + add, 1.0)
    stats = {
        "thr": thr,
        "off_white": off_white,
        "roi_area": int(round(roi_area)),
        "need": need,
    }
    return upd, stats


# ---------------------------------------------------------------------- 원클릭 전구 자동 설정
def _local_bulb_component(gray, cx, cy, radius=32):
    """클릭한 점 (cx, cy) 주변에서 가장 밝은 전구 덩어리 마스크와 bbox 를 찾는다."""
    h, w = gray.shape[:2]
    px1, py1 = max(0, cx - radius), max(0, cy - radius)
    px2, py2 = min(w, cx + radius + 1), min(h, cy + radius + 1)
    patch = gray[py1:py2, px1:px2]
    if patch.size < 16:
        return None, None, "클릭 위치가 화면 가장자리에 너무 가깝습니다."

    # 클릭 지점 ±6px 안에서 가장 밝은 점으로 살짝 스냅(손이 약간 빗나가도 전구 중심을 잡음)
    sr = 6
    sx1, sy1 = max(px1, cx - sr), max(py1, cy - sr)
    sx2, sy2 = min(px2, cx + sr + 1), min(py2, cy + sr + 1)
    sub = gray[sy1:sy2, sx1:sx2]
    _, max_val, _, max_loc = cv2.minMaxLoc(sub)
    peak_x, peak_y = sx1 + max_loc[0], sy1 + max_loc[1]
    peak_val = float(max_val)
    bg_val = float(np.percentile(patch, 35))
    if peak_val - bg_val < 18.0:
        return None, None, "클릭한 위치 주변에서 밝은 전구 불빛을 찾지 못했습니다.\n불이 켜진 전구 한가운데를 클릭해 주세요."

    otsu_t, _ = cv2.threshold(patch.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    blend = 0.40 * bg_val + 0.60 * peak_val
    seg_t = max(bg_val + 12.0, min(peak_val - 5.0, 0.5 * float(otsu_t) + 0.5 * blend))

    def extract(thr_val):
        bw = (patch >= thr_val).astype(np.uint8) * 255
        n, labels, stats, _c = cv2.connectedComponentsWithStats(bw, connectivity=8)
        lab = int(labels[peak_y - py1, peak_x - px1])
        if lab <= 0 or lab >= n:
            return None, None, 0
        comp = (labels == lab).astype(np.uint8) * 255
        area = int(stats[lab, cv2.CC_STAT_AREA])
        bx, by, cw, ch = (int(v) for v in stats[lab, :4])
        return comp, (px1 + bx, py1 + by, cw, ch), area

    comp, bbox, area = extract(seg_t)
    # 덩어리가 패치 대부분을 차지하면(흰 벽 등) 기준을 더 높여 전구 코어만 추출
    if comp is not None and area > patch.size * 0.55:
        seg_t2 = 0.20 * bg_val + 0.80 * peak_val
        comp2, bbox2, area2 = extract(seg_t2)
        if comp2 is not None and 3 <= area2 <= patch.size * 0.60:
            comp, bbox, area = comp2, bbox2, area2

    full_on = np.zeros((h, w), np.uint8)
    if comp is None or area < 3 or area > patch.size * 0.70:
        # 예외 시 전구 중심 기준 7px 반지름 원으로 안전하게 생성
        cv2.circle(full_on, (peak_x, peak_y), 7, 255, -1)
        bbox = (max(0, peak_x - 7), max(0, peak_y - 7), 15, 15)
    else:
        full_on[py1:py2, px1:px2] = comp
    return full_on, bbox, ""


def find_off_frame_in_video(path, cur_t, to_work, roi_rect, on_mask, on_work, samples=16, span_sec=10.0):
    """영상 파일에서 현재 시각 주변의 장면 중 전구가 가장 어두운(꺼진) 깨끗한 프레임을 찾는다.

    주변 외곽 링이 켜짐 장면과 비슷한 프레임만 골라, 사람이 가려서 어두운 장면을 '꺼짐'으로 오인하지 않게 한다.
    """
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        return None
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if not (1.0 <= fps <= 240.0):
            fps = 30.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total < 5:
            return None
        dur = total / fps
        t_lo = max(0.0, float(cur_t) - span_sec)
        t_hi = min(dur, float(cur_t) + span_sec)
        if t_hi - t_lo < 2.0:
            t_lo, t_hi = 0.0, dur
        ts = np.linspace(t_lo, t_hi, max(6, int(samples)))
        x1, y1, x2, y2 = roi_rect
        on_gray = cv2.cvtColor(on_work[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
        local_on = on_mask[y1:y2, x1:x2]
        if cv2.countNonZero(local_on) < 3:
            return None
        on_mean = float(on_gray[local_on > 0].mean())

        # 바깥 테두리 비교용(사람 가림 제외)
        h, w = on_work.shape[:2]
        pad = 12
        rx1, ry1, rx2, ry2 = max(0, x1 - pad), max(0, y1 - pad), min(w, x2 + pad), min(h, y2 + pad)
        ref_ring = cv2.cvtColor(on_work[ry1:ry2, rx1:rx2], cv2.COLOR_BGR2GRAY)
        ring_m = np.ones_like(ref_ring, np.uint8)
        ring_m[y1 - ry1:y2 - ry1, x1 - rx1:x2 - rx1] = 0
        has_ring = cv2.countNonZero(ring_m) >= 10

        best_frame = None
        best_val = on_mean - 10.0  # 최소 10 이상 어두워진 장면만 '꺼짐' 후보
        seen_idx = set()
        for t in ts:
            idx = int(round(t * fps))
            idx = max(0, min(total - 1, idx))
            if idx in seen_idx:
                continue
            seen_idx.add(idx)
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, raw = cap.read()
            if not ok or raw is None:
                continue
            work = to_work(raw)
            if work is None or work.shape[:2] != (h, w):
                continue
            if has_ring:
                cand_ring = cv2.cvtColor(work[ry1:ry2, rx1:rx2], cv2.COLOR_BGR2GRAY)
                diff = float(cv2.absdiff(cand_ring, ref_ring)[ring_m > 0].mean())
                if diff > 28.0:
                    continue  # 주변에 사람이 지나가거나 화면이 가려진 프레임 제외
            cand_gray = cv2.cvtColor(work[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
            val = float(cand_gray[local_on > 0].mean())
            if val < best_val:
                best_val = val
                best_frame = work
        return best_frame
    finally:
        cap.release()


def auto_setup_from_click(work_bgr, click_norm, off_bgr=None, off_finder=None):
    """전구 한 번 클릭으로 다각형 ROI + 이진화 켜짐 학습 + (가능 시) 정상 상태 학습까지 한 번에 구성.

    off_finder: (roi_rect, on_mask) -> off_bgr 또는 None (영상 파일일 때 꺼진 장면 자동 탐색 콜백).
    반환: (zone_dict, stats_dict, err_msg)
    """
    h, w = work_bgr.shape[:2]
    cx = int(min(w - 1, max(0, round(click_norm[0] * w))))
    cy = int(min(h - 1, max(0, round(click_norm[1] * h))))
    gray = cv2.cvtColor(work_bgr, cv2.COLOR_BGR2GRAY)
    radius = max(24, min(48, int(round(min(w, h) * 0.06))))
    on_mask, bbox, err = _local_bulb_component(gray, cx, cy, radius=radius)
    if on_mask is None:
        return None, None, err

    bx, by, bw, bh = bbox
    pad = max(4, min(10, int(round(max(bw, bh) * 0.30))))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad * 2 + 1, pad * 2 + 1))
    roi_full = cv2.dilate(on_mask, k)
    cnts, _ = cv2.findContours(roi_full, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None, None, "전구 윤곽선을 추출하지 못했습니다."
    cnt = max(cnts, key=cv2.contourArea)
    simp = cv2.approxPolyDP(cnt, 1.0, True).reshape(-1, 2)
    if len(simp) < 3:
        x1, y1, x2, y2 = max(0, bx - pad), max(0, by - pad), min(w, bx + bw + pad), min(h, by + bh + pad)
        simp = np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.int32)
    norm_pts = [[min(1.0, max(0.0, round(float(px) / w, 4))),
                 min(1.0, max(0.0, round(float(py) / h, 4)))] for px, py in simp]

    rx, ry, rw, rh = cv2.boundingRect(simp.astype(np.int32))
    roi_rect = (max(0, rx), max(0, ry), min(w, rx + rw), min(h, ry + rh))
    roi_mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(roi_mask, [simp.astype(np.int32)], 255)
    local_roi = roi_mask[roi_rect[1]:roi_rect[3], roi_rect[0]:roi_rect[2]]

    if off_bgr is None and off_finder is not None:
        off_bgr = off_finder(roi_rect, on_mask)

    zone = {"mode": "bright", "points": norm_pts, "light_mode": "any", "hold_sec": 0.3}
    off_stats = None
    if off_bgr is not None and off_bgr.shape[:2] == (h, w):
        u_off, _ = learn_bright_off(off_bgr, roi_rect, local_roi, zone)
        if u_off:
            zone.update(u_off)
    u_on, on_stats, err = learn_bright_on(work_bgr, roi_rect, local_roi, on_mask, zone)
    if u_on is None:
        return None, None, err
    zone.update(u_on)
    if off_bgr is not None and off_bgr.shape[:2] == (h, w):
        u_off2, off_stats = learn_bright_off(off_bgr, roi_rect, local_roi, zone)
        if u_off2:
            zone.update(u_off2)

    stats = {
        "bulb_w": bw,
        "bulb_h": bh,
        "points": len(norm_pts),
        "thr": zone["bright_thr"],
        "on_white": on_stats["on_white"],
        "off_white": off_stats["off_white"] if off_stats else None,
        "need": off_stats["need"] if off_stats else None,
        "auto_off": off_stats is not None,
        "off_bgr": off_bgr,
    }
    return zone, stats, ""
