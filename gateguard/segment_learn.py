"""영상 구간으로 경광등 점멸 자동 학습.

사용자가 재생 막대에서 '경광등이 깜빡이는 구간'(A~B)을 고르면
  1) 그 구간 장면들에서 같은 자리의 색이 여러 번 왔다 갔다 하는 점(= 깜빡이는 불빛)을 찾고
     (지나가는 사람은 한두 번만 바뀌므로 걸러짐)
  2) 켜짐·꺼짐 시각을 재서 점멸 조건(○초 안에 ○번, 한 번 켜짐·꺼짐의 최대 길이)을 계산하고
  3) 가장 선명하게 켜진 장면·꺼진 장면으로 켜짐 학습 + 정상 상태 학습을 하고
  4) 실제 판정(ColorRule)으로 그 구간을 다시 돌려 경보가 나는지 확인한다.
느낌으로 '몇 초에 몇 번'을 맞추던 것을 영상에서 직접 재서 정한다.

계산은 두 번 훑기(평균·공분산 → 주된 색 변화 방향으로 투영)라 메모리를 거의 안 쓴다.
"""
import os
import time

import cv2
import numpy as np

from . import learn
from .detector import BrightRule, ColorRule

MAX_SEG_SEC = 20.0   # 이보다 긴 구간은 받지 않음(분석 시간)
SAMPLE_FPS = 15.0    # 구간 안에서 초당 이만큼만 분석(점멸 0.1초 단위면 충분)
AMP_MIN = 12.0       # 색 변화 크기(표준편차, 0~255) 이보다 작으면 불빛 아님
MAX_CAND = 150_000   # 후보 픽셀 수 상한(메모리)
MIN_FLIPS = 4        # 켜짐/꺼짐 바뀜이 이만큼 이상(= 2번 이상 깜빡임)
MIN_RISES_AUTO = 3   # 화면 전체에서 찾을 때: 3번 이상 깜빡인 것만(지나가는 사람은 1~2번)
MIN_SYNC = 0.6       # 불빛 픽셀들이 함께 켜지고 꺼지는 정도(상관). 지나가는 사람은 픽셀마다 시각이 달라 낮음
MAX_SIZE = 0.25      # 불빛 덩어리는 화면 가로·세로의 이 비율보다 작음


class SegmentError(Exception):
    """사용자에게 보여 줄 수 있는 실패 이유."""


def _iter_frames(path, a, b, to_work, roi, progress=None):
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise SegmentError("영상 파일을 열 수 없습니다.")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    fps = fps if 1 < fps <= 240 else 30.0
    start, end = int(round(a * fps)), int(round(b * fps))
    step = max(1, int(round(fps / SAMPLE_FPS)))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    x1, y1, x2, y2 = roi
    idx = start
    try:
        while idx <= end:
            if not cap.grab():
                break
            if (idx - start) % step == 0:
                ok, frame = cap.retrieve()
                if ok and frame is not None:
                    work = to_work(frame)
                    yield idx, idx / fps, work[y1:y2, x1:x2]
                    if progress:
                        progress((idx - start) / max(1, end - start))
            idx += 1
    finally:
        cap.release()


def read_frame(path, frame_idx, to_work):
    cap = cv2.VideoCapture(path)
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(frame_idx))
        ok, frame = cap.read()
        return to_work(frame) if ok and frame is not None else None
    finally:
        cap.release()


def _hysteresis(series, lo, hi):
    state = series[0] > (lo + hi) / 2
    out = np.empty(len(series), bool)
    for i, v in enumerate(series):
        if state and v < lo:
            state = False
        elif not state and v > hi:
            state = True
        out[i] = state
    return out


def _runs(states, times):
    """연속 구간 [(상태, 시작, 끝, 시작 인덱스, 끝 인덱스)]."""
    runs = []
    s0 = 0
    for i in range(1, len(states) + 1):
        if i == len(states) or states[i] != states[s0]:
            runs.append((bool(states[s0]), times[s0], times[i - 1], s0, i - 1))
            s0 = i
    return runs


def analyze(path, a, b, to_work, work_size, roi=None, progress=None, max_lamps=3, need_blink=None):
    """구간에서 깜빡이는 불빛 찾기. 반환: 불빛 목록(점수 높은 순).

    각 불빛: {"bbox": (x, y, w, h) 작업 좌표, "rises": [...], "on": [...], "off": [...],
              "period", "on_frame", "off_frame", "states", "times", "score"}
    """
    if b - a < 0.4:
        raise SegmentError("구간이 너무 짧습니다. 깜빡임이 2~3번 이상 들어가게 고르세요.")
    if b - a > MAX_SEG_SEC:
        raise SegmentError(f"구간이 너무 깁니다({b - a:.0f}초). {MAX_SEG_SEC:.0f}초 이하로 골라 주세요.")
    ww, wh = work_size
    if need_blink is None:
        need_blink = roi is None  # 화면 전체에서 찾을 때는 3번 이상 규칙적으로 깜빡인 것만
    roi = roi or (0, 0, ww, wh)
    half = (lambda p: progress(p * 0.5)) if progress else None
    # 1차: 픽셀마다 색 평균·공분산
    n = 0
    s1 = s2 = None
    for _i, _t, crop in _iter_frames(path, a, b, to_work, roi, half):
        x = crop.reshape(-1, 3).astype(np.float32)
        if s1 is None:
            s1 = np.zeros_like(x)
            s2 = np.zeros((x.shape[0], 6), np.float32)
        s1 += x
        s2 += np.stack([x[:, 0] * x[:, 0], x[:, 1] * x[:, 1], x[:, 2] * x[:, 2],
                        x[:, 0] * x[:, 1], x[:, 0] * x[:, 2], x[:, 1] * x[:, 2]], axis=1)
        n += 1
    if n < 5:
        raise SegmentError("구간에서 영상을 읽지 못했습니다.")
    mean = s1 / n
    e = s2 / n
    var = np.stack([e[:, 0] - mean[:, 0] ** 2, e[:, 1] - mean[:, 1] ** 2, e[:, 2] - mean[:, 2] ** 2], axis=1)
    total = var.sum(axis=1)
    thr = AMP_MIN ** 2
    cand = np.flatnonzero(total >= thr)
    if cand.size > MAX_CAND:
        cand = cand[np.argsort(total[cand])[-MAX_CAND:]]
    if cand.size == 0:
        raise SegmentError("구간에서 색이 바뀌는 곳을 찾지 못했습니다. 불빛이 켜졌다 꺼지는 장면이 들어가게 고르세요.")
    m = mean[cand]
    cov = np.empty((cand.size, 3, 3), np.float32)
    cov[:, 0, 0], cov[:, 1, 1], cov[:, 2, 2] = var[cand, 0], var[cand, 1], var[cand, 2]
    cov[:, 0, 1] = cov[:, 1, 0] = e[cand, 3] - m[:, 0] * m[:, 1]
    cov[:, 0, 2] = cov[:, 2, 0] = e[cand, 4] - m[:, 0] * m[:, 2]
    cov[:, 1, 2] = cov[:, 2, 1] = e[cand, 5] - m[:, 1] * m[:, 2]
    vals, vecs = np.linalg.eigh(cov)
    amp = np.sqrt(np.maximum(vals[:, 2], 0))
    u = vecs[:, :, 2]
    keep = amp >= AMP_MIN
    cand, m, u, amp = cand[keep], m[keep], u[keep], amp[keep]
    if cand.size == 0:
        raise SegmentError("구간에서 색이 뚜렷하게 바뀌는 곳을 찾지 못했습니다.")
    # 2차: 주된 색 변화 방향으로 투영 → 픽셀마다 켜짐/꺼짐 바뀐 횟수
    proj, idxs, times = [], [], []
    rest = (lambda p: progress(0.5 + p * 0.5)) if progress else None
    for i, t, crop in _iter_frames(path, a, b, to_work, roi, rest):
        x = crop.reshape(-1, 3)[cand].astype(np.float32)
        proj.append(((x - m) * u).sum(axis=1).astype(np.float16))
        idxs.append(i)
        times.append(t)
    proj = np.stack(proj)  # (프레임, 후보)
    dead = (0.35 * amp).astype(np.float16)
    state = proj[0] > 0
    flips = np.zeros(cand.size, np.int16)
    for row in proj[1:]:
        new = np.where(row > dead, True, np.where(row < -dead, False, state))
        flips += (new != state)
        state = new
    rw, rh = roi[2] - roi[0], roi[3] - roi[1]
    blink = np.zeros(rh * rw, np.uint8)
    blink[cand[flips >= MIN_FLIPS]] = 255
    blink = cv2.morphologyEx(blink.reshape(rh, rw), cv2.MORPH_CLOSE, learn.KERNEL3)
    count, labels, stats, _c = cv2.connectedComponentsWithStats(blink, connectivity=8)
    pos = {int(p): k for k, p in enumerate(cand)}
    times = np.array(times)
    lamps = []
    for lab in range(1, count):
        x, y, w, h, area = stats[lab]
        if area < 3 or w > MAX_SIZE * ww or h > MAX_SIZE * wh:
            continue
        pix = np.flatnonzero(labels.reshape(-1) == lab)
        cols = [pos[p] for p in pix if p in pos and flips[pos[p]] >= MIN_FLIPS]
        if len(cols) < 3:
            continue
        lamp = _lamp_timing(proj[:, cols].astype(np.float32), m[cols], u[cols], amp[cols], times, idxs)
        if lamp is None or lamp["sync"] < MIN_SYNC:
            continue
        if need_blink and (len(lamp["rises"]) < MIN_RISES_AUTO or lamp["regular"] < 1.0):
            continue
        lamp["bbox"] = (int(x + roi[0]), int(y + roi[1]), int(w), int(h))
        lamp["score"] = float(len(cols)) * float(np.mean(flips[cols])) * lamp["regular"]
        lamps.append(lamp)
    lamps.sort(key=lambda d: -d["score"])
    if lamps:
        best = lamps[0]["score"]
        lamps = [lp for lp in lamps if lp["score"] >= 0.15 * best]  # 가장 뚜렷한 불빛보다 한참 약한 것은 버림
    if not lamps:
        raise SegmentError("이 구간에서 깜빡이는 불빛을 찾지 못했습니다.\n"
                           "경광등이 3번 이상 깜빡이는 장면이 들어가게 구간을 다시 골라 보세요.")
    return lamps[:max_lamps]


def _lamp_timing(x, m, u, amp, times, idxs):
    # 픽셀마다 방향(부호)을 맞춰 평균 → 불빛 하나의 시간 그래프
    ref = x[:, int(np.argmax(amp))]
    sign = np.sign((x * ref[:, None]).sum(axis=0))
    sign[sign == 0] = 1
    aligned = x * sign
    series = aligned.mean(axis=1)
    # 함께 켜지고 꺼지는 정도: 픽셀별 그래프와 평균 그래프의 상관 평균
    zc = (aligned - aligned.mean(axis=0)) / (aligned.std(axis=0) + 1e-6)
    zs = (series - series.mean()) / (series.std() + 1e-6)
    sync = float((zc * zs[:, None]).mean())
    lo, hi = float(series.min()), float(series.max())
    if hi - lo < 1e-3:
        return None
    z = (series - lo) / (hi - lo)
    high = _hysteresis(z, 0.4, 0.6)
    # 두 상태의 평균 색 → 더 '불빛다운'(채도·밝기, 빨강) 쪽이 켜짐
    def state_color(mask):
        if not mask.any():
            return None
        v = (x[mask] * sign).mean(axis=0)  # 픽셀별 평균 투영값(부호 맞춘 것)
        col = m + (v * sign)[:, None] * u
        bgr = np.clip(col.mean(axis=0), 0, 255).astype(np.uint8).reshape(1, 1, 3)
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[0, 0].astype(float)
    c_hi, c_lo = state_color(high), state_color(~high)
    if c_hi is None or c_lo is None:
        return None

    def lampness(hsv):
        red = 1.0 if (hsv[0] <= 12 or hsv[0] >= 168) and hsv[1] >= 80 else 0.0
        bright = (hsv[2] / 255.0) ** 2  # 하얗게 밝아지는 전구도 '켜짐'으로 판별
        sat_val = (hsv[1] * hsv[2]) / (255.0 * 255.0)
        return 0.65 * bright + 0.35 * sat_val + 0.35 * red
    on = high if lampness(c_hi) >= lampness(c_lo) else ~high
    runs = _runs(on, times)
    rises = [r[1] for r in runs if r[0] and r[3] > 0]
    on_d = [r[2] - r[1] + (times[1] - times[0]) for r in runs if r[0] and r[3] > 0 and r[4] < len(on) - 1]
    off_d = [r[2] - r[1] + (times[1] - times[0]) for r in runs if not r[0] and r[3] > 0 and r[4] < len(on) - 1]
    if not rises:
        return None
    period = float(np.median(np.diff(rises))) if len(rises) >= 2 else None
    regular = 1.0
    if len(rises) >= 3:
        d = np.diff(rises)
        regular = 1.0 if np.std(d) / max(1e-6, np.mean(d)) < 0.35 else 0.3
    on_runs = [r for r in runs if r[0]]
    off_runs = [r for r in runs if not r[0]]
    best_on = max(on_runs, key=lambda r: r[4] - r[3])
    best_off = max(off_runs, key=lambda r: r[4] - r[3]) if off_runs else None
    on_i = (best_on[3] + best_on[4]) // 2
    off_i = (best_off[3] + best_off[4]) // 2 if best_off else None
    return {
        "rises": [round(float(t), 3) for t in rises], "on": [float(v) for v in on_d],
        "off": [float(v) for v in off_d], "period": period, "sync": sync,
        "regular": regular, "on_frame": idxs[on_i], "off_frame": idxs[off_i] if off_i is not None else None,
        "states": on.tolist(), "times": [float(t) for t in times],
        "on_hsv": [int(v) for v in (c_hi if on is high else c_lo)],
    }


def blink_settings(lamp):
    """측정값 → 감시 조건. 반환: (zone 에 넣을 dict, 사람이 읽을 설명)."""
    rises, on_d, off_d, period = lamp["rises"], lamp["on"], lamp["off"], lamp["period"]
    longest = max(on_d + off_d) if (on_d or off_d) else 0.0
    if len(rises) >= 2 and period and period <= 6.0:
        k = 3 if len(rises) >= 3 else 2
        window = round(max(0.5, (k - 1) * period * 1.3 + 0.3), 1)
        phase_max = round(max(ColorRule.MAX_PHASE, longest * 1.5 + 0.2), 1)
        cfg = {"light_mode": "blink", "blink_count": k, "blink_window": window, "blink_phase_max": phase_max}
        on_txt = f"켜짐 약 {np.median(on_d):.2f}초" if on_d else ""
        off_txt = f"꺼짐 약 {np.median(off_d):.2f}초" if off_d else ""
        detail = " · ".join(x for x in (on_txt, off_txt) if x)
        text = (f"깜빡임 {len(rises)}번 측정 ({detail}, 약 {period:.2f}초마다)\n"
                f"→ 감시 조건: 점멸, {window:g}초 안에 {k}번 깜빡이면 경보")
        return cfg, text
    hold = round(min(1.0, max(0.2, (on_d[0] if on_d else 1.0) * 0.5)), 1)
    return ({"light_mode": "steady", "hold_sec": hold},
            f"한 번 켜진 뒤 계속 켜져 있음 → 감시 조건: 점등, {hold:g}초 이상 켜지면 경보")


def lamp_region(bbox, work_size, pad=2):
    x, y, w, h = bbox
    ww, wh = work_size
    return (max(0, x - pad), max(0, y - pad), min(ww, x + w + pad), min(wh, y + h + pad))


def box_points(bbox, work_size):
    """불빛 둘레로 알맞은 크기의 박스(불빛 크기만큼 사방 여유, 최소 8픽셀) — 정규화 좌표 4점."""
    x, y, w, h = bbox
    ww, wh = work_size
    px, py = max(w, 8), max(h, 8)
    x1, y1 = max(0, x - px), max(0, y - py)
    x2, y2 = min(ww, x + w + px), min(wh, y + h + py)
    n = lambda vx, vy: [round(vx / ww, 4), round(vy / wh, 4)]  # noqa: E731
    return [n(x1, y1), n(x2, y1), n(x2, y2), n(x1, y2)]


def verify(zone, lamp, work_on, work_off, color_cfg, params):
    """학습한 박스로 켜짐·꺼짐 장면을 판정하고, 측정한 켜짐/꺼짐 순서로 경보가 나는지 시험."""
    h, w = work_on.shape[:2]
    cls = BrightRule if zone.get("mode") == "bright" else ColorRule
    rule = cls(zone, w, h, color_cfg, params)
    lit_on = rule.measure(work_on)
    lit_off = rule.measure(work_off) if work_off is not None else False
    rule = cls(zone, w, h, color_cfg, params)
    fired = None
    for i, t in enumerate(lamp["times"]):
        lit = lamp["states"][i]
        rule._track(bool(lit), t)
        if lit and rule.start is None:
            rule.start = t
        if not lit:
            rule.start = None
        if rule._condition(bool(lit), t):
            fired = t
            break
    return {"lit_on": bool(lit_on), "lit_off": bool(lit_off), "fired_at": fired}


def learn_lamp_bright(lamp, work_on, work_off, zone, work_size, stamp=None):
    """구간 학습 결과를 이진화(mode='bright') 기준으로 학습.

    반환: (zone 갱신 dict, 저장한 파일 목록, stats dict) 또는 SegmentError.
    """
    from . import geometry as geo

    ww, wh = work_size
    pts = np.round(geo.to_px(zone["points"], ww, wh)).astype(np.int32)
    rx, ry, rw, rh = cv2.boundingRect(pts)
    x1, y1, x2, y2 = max(0, rx), max(0, ry), min(ww, rx + rw), min(wh, ry + rh)
    if x2 <= x1 or y2 <= y1:
        raise SegmentError("ROI 영역이 올바르지 않습니다.")
    roi_mask = geo.poly_mask(zone["points"], ww, wh)[y1:y2, x1:x2]
    bx1, by1, bx2, by2 = lamp_region(lamp["bbox"], work_size, pad=1)
    on_mask = np.zeros((wh, ww), np.uint8)
    cv2.rectangle(on_mask, (bx1, by1), (bx2, by2), 255, -1)

    z = dict(zone, mode="bright")
    off_stats = None
    if work_off is not None:
        u_off, _ = learn.learn_bright_off(work_off, (x1, y1, x2, y2), roi_mask, z)
        if u_off:
            z.update(u_off)
    u_on, on_stats, err = learn.learn_bright_on(work_on, (x1, y1, x2, y2), roi_mask, on_mask, z)
    if u_on is None:
        raise SegmentError(f"이진화 켜짐 학습 실패: {err}")
    z.update(u_on)
    if work_off is not None:
        u_off2, off_stats = learn.learn_bright_off(work_off, (x1, y1, x2, y2), roi_mask, z)
        if u_off2:
            z.update(u_off2)

    stamp = stamp or time.strftime("%Y%m%d_%H%M%S")
    saved = []
    lc = dict(z.get("learn") or {})
    if work_off is not None:
        name = f"zone{zone['id']}_off_{stamp}.png"
        path = os.path.join(learn.learn_dir(), name)
        if learn.save_png(path, work_off[y1:y2, x1:x2]):
            saved.append(path)
            lc["off"] = name
    on_path = os.path.join(learn.learn_dir(), f"zone{zone['id']}_on_{stamp}.png")
    if learn.save_png(on_path, work_on[y1:y2, x1:x2]):
        saved.append(on_path)

    upd = {k: z[k] for k in ("mode", "bright_thr", "bright_ratio", "bright_add", "bright_on_frac",
                             "bright_on_val", "bright_on_med", "bright_on_p90", "bright_base_frac",
                             "bright_off_p95") if k in z}
    upd["learn"] = lc
    stats = {
        "thr": z["bright_thr"],
        "on_white": on_stats["on_white"],
        "off_white": off_stats["off_white"] if off_stats else None,
        "need": off_stats["need"] if off_stats else None,
    }
    return upd, saved, stats


def learn_lamp(lamp, work_on, work_off, zone, work_size, stamp=None):
    """켜짐 학습 표본 + 정상(꺼짐) 장면 PNG. 반환: (zone 갱신 dict, 저장한 파일 목록) 또는 SegmentError."""
    region = lamp_region(lamp["bbox"], work_size)
    sample, err = learn.learn_on(work_on, region, work_off)
    if sample is None:
        raise SegmentError(f"켜짐 학습 실패: {err}")
    stamp = stamp or time.strftime("%Y%m%d_%H%M%S")
    saved = []
    pts = np.round(np.array(zone["points"]) * np.array(work_size)).astype(int)
    x1, y1 = pts.min(axis=0)
    x2, y2 = pts.max(axis=0)
    x1, y1 = max(0, x1), max(0, y1)
    upd = {}
    lc = dict(zone.get("learn") or {})
    lc["on"] = (list(lc.get("on") or []) + [sample])[-learn.MAX_ON_SAMPLES:]
    if work_off is not None and x2 > x1 and y2 > y1:
        name = f"zone{zone['id']}_off_{stamp}.png"
        path = os.path.join(learn.learn_dir(), name)
        if learn.save_png(path, work_off[y1:y2, x1:x2]):
            saved.append(path)
            lc["off"] = name
    on_name = os.path.join(learn.learn_dir(), f"zone{zone['id']}_on_{stamp}.png")
    if learn.save_png(on_name, work_on[y1:y2, x1:x2]):
        saved.append(on_name)
    upd["learn"] = lc
    return upd, saved, sample
