"""무단통과 판정 규칙.

1) 빨간불 ROI 박스 : 게이트 경고등(무단통과 시 빨갛게 켜지는 표시등)을 박스로 지정.
                    '켜짐 학습'으로 불빛의 색 범위와 형태를 배우면, 그와 닮은 불빛이 나타날 때
                    '경고등 감지'. 학습 전에는 기본 감지 색 픽셀 수로 판정.
                    감시 시작 때 이미 켜져 있던 불은 무시한다.
2) 통과선(노랑)     : 게이트 통로를 가로지르는 선. 선 위 띠와 양옆(A/B) 띠의 움직임 순서로
                    통과 방향을 판단한다.
                    - 같은 방향 통과가 짧은 간격으로 두 번 → '꼬리물기 의심'
                    - (선택) 허용하지 않은 방향으로 통과 → '역방향 통과'
3) (선택) 움직임 ROI : ROI 감지 방식을 '움직임'으로 바꾸면 사람이 들어가면 안 되는 곳의 침입 감지.
4) 연속 입장 박스    : 통로 위 박스 + 진행 방향(한 방향 또는 양방향). 같은 방향으로 정해진 시간 안에
                    정해진 인원 이상 지나가면 '연속 입장(꼬리물기 의심)'. (EntryRule)

움직임은 배경차분(MOG2)으로 구한다. CPU 가 약한 L540 에서도 돌도록 판정은 축소 영상에서 한다.
"""
import collections
import os
import time

import cv2
import numpy as np

from . import geometry as geo
from . import learn
from .colorutil import DEFAULT_RED_HSV, color_bounds

EVENT_KINDS = {
    "color": "빨간불 감지 (게이트 경고등)",
    "zone": "금지구역 침입 (뛰어넘기·우회 의심)",
    "tailgate": "꼬리물기 의심 (연속 통과)",
    "reverse": "역방향 통과",
    "signal": "영상 신호 끊김",
    "combo": "조합 조건 경보",
    "pass": "통과",
    "entry": "연속 입장 (꼬리물기 의심)",
    "bright": "흰색 면적 증가 (경광등)",
}


class MotionDetector:
    def __init__(self, sensitivity=55):
        self.sensitivity = sensitivity
        self.reset()

    def reset(self):
        s = max(1, min(100, int(self.sensitivity)))
        var = 64.0 - (s / 100.0) * 54.0  # 민감도 100 → 10, 1 → 63
        self.bg = cv2.createBackgroundSubtractorMOG2(history=400, varThreshold=var, detectShadows=False)
        self.kernel_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        self.kernel_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        self.frames = 0
        self.scene_changes = 0

    def apply(self, gray):
        """gray: 축소·블러 처리된 흑백 영상. 반환: (전경 마스크, 전체 전경 비율, 화면급변 여부)."""
        self.frames += 1
        fg = self.bg.apply(gray)
        _, fg = cv2.threshold(fg, 200, 255, cv2.THRESH_BINARY)
        ratio = float(cv2.countNonZero(fg)) / fg.size
        if ratio > 0.6 and self.frames > 5:
            # 카메라 노출 변화·모니터 화면 전환 등 화면 전체가 바뀐 경우 → 배경 재학습
            self.bg.apply(gray, learningRate=1.0)
            self.scene_changes += 1
            return np.zeros_like(fg), ratio, True
        fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, self.kernel_open)
        fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, self.kernel_close)
        return fg, ratio, False


def _occupancy(fg, mask, area):
    if area <= 0:
        return 0.0
    return float(cv2.countNonZero(cv2.bitwise_and(fg, mask))) / area


class ZoneRule:
    def __init__(self, zone, det_w, det_h, params):
        self.zone = zone
        self.id = zone["id"]
        self.name = zone.get("name") or f"금지구역 {self.id}"
        self.mask = geo.poly_mask(zone["points"], det_w, det_h)
        self.area = float(cv2.countNonZero(self.mask))
        self.p = params
        self.start = None
        self.fired = False
        self.last_fire = -1e9
        self.next_check = 0.0
        self.occ = 0.0
        self.alert_until = 0.0

    def update(self, fg, t):
        thr = self.p["zone_occupancy"]
        self.occ = _occupancy(fg, self.mask, self.area)
        if self.occ >= thr:
            if self.start is None:
                self.start = t
            if (
                not self.fired
                and t - self.start >= self.p["zone_hold_sec"]
                and t - self.last_fire >= self.p["cooldown_sec"]
                and t >= self.next_check
            ):
                return {
                    "type": "zone",
                    "rule": "zone",
                    "rule_id": self.id,
                    "name": self.name,
                    "detail": f"움직임 점유율 {self.occ:.0%}, {t - self.start:.1f}초 지속",
                    "needs_ai": True,
                }
        elif self.occ < thr * 0.5:
            self.start = None
            self.fired = False
        return None

    def accept(self, t):
        self.fired = True
        self.last_fire = t
        self.alert_until = t + 3.0

    def reject(self, t):
        self.next_check = t + 0.5


class ColorRule:
    """ROI 박스 안 경고등이 켜졌는지 판정.

    - 학습된 박스: 켜짐 예시의 색 범위로 불빛 덩어리를 찾고, 학습한 형태(면적·모양·위치)와
      닮은 정도(일치 점수)가 기준 이상이면 켜짐.
    - 학습 안 된 박스: 기본 감지 색 픽셀 수가 기준 이상이면 켜짐(박스 크기와 무관).
    - 정상(꺼짐) 학습이 있으면 평소에도 같은 색인 부분은 빼고 본다.
    """

    BLINK_GAP = 0.6     # (둘 다 모드) 이보다 짧게 꺼졌다 켜지면 한 번의 점등으로 본다
    MIN_PHASE = 0.08    # 점멸 판정: 켜짐/꺼짐 한 번의 최소 길이(노이즈 제외)
    MAX_PHASE = 1.5     # 점멸 판정: 켜짐/꺼짐 한 번의 최대 길이(이보다 길면 깜빡임 아님)
    STEADY_GLITCH = 0.15  # 점등 판정: 이보다 짧은 꺼짐은 무시
    MODE_LABELS = {"any": "점등·점멸", "steady": "점등", "blink": "점멸"}

    def __init__(self, zone, work_w, work_h, color_cfg, params):
        self.zone = zone
        self.id = zone["id"]
        self.name = zone.get("name") or f"빨간불 {self.id}"
        pts = np.round(geo.to_px(zone["points"], work_w, work_h)).astype(np.int32)
        x, y, w, h = cv2.boundingRect(pts)
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(work_w, x + w), min(work_h, y + h)
        self.rect = (x1, y1, x2, y2)
        self._work_size = (work_w, work_h)
        full = geo.poly_mask(zone["points"], work_w, work_h)
        self.mask = full[y1:y2, x1:x2]
        self.area = float(cv2.countNonZero(self.mask)) if self.mask.size else 0.0
        # 물체 가림(옷·신체 등) 판정용 외곽 링 마스크 (ROI 바로 바깥 띠)
        occ_raw = zone.get("occlude_pct")
        if occ_raw is None:
            occ_raw = color_cfg.get("occlude_pct", 50)
        self.occlude_pct = max(0, min(100, int(round(float(occ_raw)))))
        self.occlude_ratio = self.occlude_pct / 100.0
        pad_ring = max(8, min(20, int(round(min(max(1, x2 - x1), max(1, y2 - y1)) * 0.45))))
        rx1, ry1 = max(0, x1 - pad_ring), max(0, y1 - pad_ring)
        rx2, ry2 = min(work_w, x2 + pad_ring), min(work_h, y2 + pad_ring)
        self.ring_rect = (rx1, ry1, rx2, ry2)
        full_crop = full[ry1:ry2, rx1:rx2]
        if full_crop.size:
            rk = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad_ring * 2 + 1, pad_ring * 2 + 1))
            self.ring_mask = cv2.subtract(cv2.dilate(full_crop, rk), full_crop)
            self.ring_area = float(cv2.countNonZero(self.ring_mask))
        else:
            self.ring_mask = None
            self.ring_area = 0.0
        self.occluded = False
        self.occlude_cov = 0.0
        self._inner_match_ratio = 0.0
        self.target = list(zone.get("color_hsv") or color_cfg.get("target_hsv") or DEFAULT_RED_HSV)
        self.custom_color = bool(zone.get("color_hsv"))
        self.default_bounds = color_bounds(self.target, color_cfg.get("h_tol", 12), color_cfg.get("s_tol", 90),
                                           color_cfg.get("v_tol", 90))
        self.min_pixels = int(color_cfg.get("min_pixels", 15))
        self.match_score = float(zone.get("match_score") or color_cfg.get("match_score", 0.45))
        self.light_mode = zone.get("light_mode", "any") if zone.get("light_mode") in self.MODE_LABELS else "any"
        default_hold = 0.2 if self.light_mode == "any" else 0.5
        self.hold = float(zone.get("hold_sec", color_cfg.get("hold_sec", default_hold) if self.light_mode == "any"
                                   else default_hold))
        self.blink_count = max(2, int(zone.get("blink_count", 3)))
        self.blink_window = max(0.5, float(zone.get("blink_window", 4.0)))
        # 한 번 켜짐/꺼짐의 최대 길이(이보다 길면 깜빡임 아님). 구간 학습이 경광등에 맞춰 정해 줌
        self.max_phase = max(0.3, float(zone.get("blink_phase_max", self.MAX_PHASE)))
        self.ignore_initial = bool(color_cfg.get("ignore_initial", True))
        self.cooldown = float(params["cooldown_sec"])
        learn_cfg = zone.get("learn") or {}
        self.shapes = []
        for sample in (learn_cfg.get("on") or [])[-learn.MAX_ON_SAMPLES:]:
            try:
                self.shapes.append(learn.LearnedShape(sample, work_w, work_h, self.rect))
            except (KeyError, TypeError, ValueError):
                continue
        self.learned = bool(self.shapes)
        if self.learned:
            self.target = list(learn_cfg["on"][-1]["color"]["hsv"])
        self.off_hsv = None
        off_file = learn_cfg.get("off")
        if off_file and self.mask.size:
            off = learn.load_png(os.path.join(learn.learn_dir(), off_file))
            if off is not None:
                if off.shape[:2] != self.mask.shape[:2]:
                    off = cv2.resize(off, (self.mask.shape[1], self.mask.shape[0]))
                self.off_hsv = cv2.cvtColor(off, cv2.COLOR_BGR2HSV)
        self.off_default = self._off_mask(self.default_bounds)
        for s in self.shapes:
            s.off_mask = self._off_mask(s.bounds)
        self.first = True
        self.lit = False
        self.start = None
        self.off_since = None
        self.fired = False
        self.last_fire = -1e9
        self.score = 0.0
        self.pixels = 0
        self.best_box = None
        self.alert_until = 0.0
        # 점멸·점등 판정용 상태
        self.last_rise = None
        self.last_fall = None
        self.blink_rises = collections.deque()
        self.blinks = 0
        self.steady_start = None
        self.state_text = ""

    def _off_mask(self, bounds):
        if self.off_hsv is None:
            return None
        return cv2.bitwise_not(cv2.dilate(learn.lamp_mask(self.off_hsv, bounds), learn.KERNEL5))

    def _masked(self, hsv, bounds, off_keep):
        m = cv2.bitwise_and(learn.lamp_mask(hsv, bounds), self.mask)
        if off_keep is not None:
            m = cv2.bitwise_and(m, off_keep)
        return m

    def measure(self, work):
        """켜짐 여부 판단 값 계산. 반환: True/False (켜짐)."""
        x1, y1, x2, y2 = self.rect
        self.best_box = None
        self._inner_match_ratio = 0.0
        if self.area <= 0 or x2 <= x1 or y2 <= y1:
            self.score, self.pixels = 0.0, 0
            return False
        hsv = cv2.cvtColor(work[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
        if self.learned:
            best, box, best_px = 0.0, None, 0
            for s in self.shapes:
                mm = self._masked(hsv, s.bounds, s.off_mask)
                px = int(cv2.countNonZero(mm))
                if px > best_px:
                    best_px = px
                sc, bx = s.score(mm)
                if sc > best:
                    best, box = sc, bx
            self.score = best
            self.pixels = best_px
            self._inner_match_ratio = best_px / self.area
            if box is not None:
                self.best_box = (box[0] + x1, box[1] + y1, box[2], box[3])
            return best >= self.match_score
        m = self._masked(hsv, self.default_bounds, self.off_default)
        self.pixels = int(cv2.countNonZero(m))
        self._inner_match_ratio = self.pixels / self.area
        self.score = min(1.0, self.pixels / max(1.0, float(self.min_pixels)))
        if self.pixels:
            bx, by, bw, bh = cv2.boundingRect(m)
            self.best_box = (bx + x1, by + y1, bw, bh)
        return self.pixels >= self.min_pixels

    def _outer_match_ratio(self, work):
        """ROI 바깥 링에도 같은 감지 색이 퍼져 있는 비율(정지한 큰 물체 가림 확인용)."""
        if self.ring_mask is None or self.ring_area <= 0:
            return 0.0
        rx1, ry1, rx2, ry2 = self.ring_rect
        hsv = cv2.cvtColor(work[ry1:ry2, rx1:rx2], cv2.COLOR_BGR2HSV)
        if self.learned and self.shapes:
            best = 0.0
            for s in self.shapes:
                m = cv2.bitwise_and(learn.lamp_mask(hsv, s.bounds), self.ring_mask)
                r = float(cv2.countNonZero(m)) / self.ring_area
                if r > best:
                    best = r
            return best
        m = cv2.bitwise_and(learn.lamp_mask(hsv, self.default_bounds), self.ring_mask)
        return float(cv2.countNonZero(m)) / self.ring_area

    def _check_occlusion(self, work, fg=None):
        """다른 물체(옷·신체 등)가 ROI 의 occlude_pct(%) 이상을 덮었는지 판정.

        작은 전구 불빛만 켜진 경우와 구분하기 위해:
          1) 움직임(fg)이 ROI 내부 occlude_ratio 이상 AND 바깥 링 25% 이상(외부에서 덮고 지나가는 큰 물체)
          2) 또는 감지 픽셀 자체가 ROI 내부 occlude_ratio 이상 AND 바깥 링 30% 이상(멈춰 선 흰 옷·빨간 옷 등)
        """
        if self.occlude_pct <= 0 or self.area <= 0 or self.ring_mask is None or self.ring_area <= 0:
            return False, 0.0
        rx1, ry1, rx2, ry2 = self.ring_rect
        x1, y1, x2, y2 = self.rect
        if fg is not None and fg.size > 0:
            ww, wh = self._work_size
            sx = fg.shape[1] / float(max(1, ww))
            sy = fg.shape[0] / float(max(1, wh))
            fx1, fy1 = max(0, int(rx1 * sx)), max(0, int(ry1 * sy))
            fx2 = min(fg.shape[1], max(fx1 + 1, int(round(rx2 * sx))))
            fy2 = min(fg.shape[0], max(fy1 + 1, int(round(ry2 * sy))))
            patch = cv2.resize(fg[fy1:fy2, fx1:fx2], (rx2 - rx1, ry2 - ry1), interpolation=cv2.INTER_NEAREST)
            inner_fg = patch[y1 - ry1:y2 - ry1, x1 - rx1:x2 - rx1]
            if inner_fg.shape == self.mask.shape:
                fg_in = float(cv2.countNonZero(cv2.bitwise_and(inner_fg, self.mask))) / self.area
                if fg_in >= self.occlude_ratio:
                    fg_out = float(cv2.countNonZero(cv2.bitwise_and(patch, self.ring_mask))) / self.ring_area
                    if fg_out >= 0.25:
                        return True, fg_in
        if self._inner_match_ratio >= self.occlude_ratio:
            outer_r = self._outer_match_ratio(work)
            if outer_r >= 0.30:
                return True, self._inner_match_ratio
        return False, 0.0

    def _track(self, lit, t):
        """켜짐/꺼짐 전환을 따라가며 깜빡임 횟수와 연속 점등 시간을 계산."""
        if lit and not self.lit:  # 켜짐
            valid = False
            if self.last_rise is not None and self.last_fall is not None:
                on_dur = self.last_fall - self.last_rise
                off_dur = t - self.last_fall
                valid = (self.MIN_PHASE <= on_dur <= self.max_phase) and (self.MIN_PHASE <= off_dur <= self.max_phase)
            if not valid:
                self.blink_rises.clear()
            self.blink_rises.append(t)
            if self.steady_start is None or self.last_fall is None or t - self.last_fall > self.STEADY_GLITCH:
                self.steady_start = t
            self.last_rise = t
        elif not lit and self.lit:  # 꺼짐
            self.last_fall = t
        if not lit and self.last_fall is not None and t - self.last_fall > self.STEADY_GLITCH:
            self.steady_start = None
        # 너무 오래 켜져 있거나 꺼져 있으면 깜빡임이 끝난 것
        if lit and self.last_rise is not None and t - self.last_rise > self.max_phase:
            self.blink_rises.clear()
        if not lit and self.last_fall is not None and t - self.last_fall > self.max_phase:
            self.blink_rises.clear()
        while self.blink_rises and t - self.blink_rises[0] > self.blink_window:
            self.blink_rises.popleft()
        self.blinks = len(self.blink_rises)
        self.lit = lit

    def _condition(self, lit, t):
        if self.light_mode == "blink":
            return self.blinks >= self.blink_count
        if self.light_mode == "steady":
            return lit and self.steady_start is not None and t - self.steady_start >= self.hold
        return lit and self.start is not None and t - self.start >= self.hold

    def update(self, work, t, fg=None):
        lit = self.measure(work)
        occ, cov = self._check_occlusion(work, fg)
        self.occluded = occ
        self.occlude_cov = cov if occ else 0.0
        if occ:
            lit = False
        self._track(lit, t)
        gap = self.max_phase + 0.2 if self.light_mode == "blink" else self.BLINK_GAP
        if lit:
            self.off_since = None
            if self.start is None:
                self.start = t
        else:
            if self.off_since is None:
                self.off_since = t
            elif t - self.off_since >= gap:
                self.start = None
                self.fired = False
        if occ:
            self.state_text = f"가림 예외({cov:.0%})"
        elif self.light_mode == "blink":
            self.state_text = f"점멸 {self.blinks}/{self.blink_count}회"
        elif self.light_mode == "steady":
            dur = t - self.steady_start if (lit and self.steady_start is not None) else 0.0
            self.state_text = f"점등 {dur:.1f}/{self.hold:.1f}초"
        else:
            self.state_text = ""
        if self.first:
            self.first = False
            if lit and self.ignore_initial:
                self.fired = True  # 처음부터 켜져 있던 불: 한 번 꺼졌다 다시 켜질 때만 경보
        if self._condition(lit, t) and not self.fired and t - self.last_fire >= self.cooldown:
            how = f"학습 일치 {self.score:.0%}" if self.learned else f"지정 색 {self.pixels}px"
            if self.light_mode == "blink":
                cond = f"점멸 {self.blinks}회({self.blink_window:g}초 안)"
            elif self.light_mode == "steady":
                cond = f"점등 {t - self.steady_start:.1f}초 유지"
            else:
                cond = f"{t - (self.start or t):.1f}초 지속"
            return {
                "type": "color",
                "rule": "color",
                "rule_id": self.id,
                "name": self.name,
                "detail": f"{cond} / {how}",
                "needs_ai": False,
            }
        return None

    def accept(self, t):
        self.fired = True
        self.last_fire = t
        self.alert_until = t + 3.0

    def silence(self, _t):
        """감시 대기 중 켜진 불은 기준 상태로 보고 경보하지 않는다."""
        if self.ignore_initial:
            self.fired = True

    def reject(self, _t):
        pass


BRIGHT_DEFAULTS = {"bright_thr": 200, "bright_ratio": 1.5, "bright_add": 3}


def white_mask(work, rect, mask, thr):
    """박스 안을 흑백으로 바꿔 기준값 이상 = 흰색(255), 미만 = 0 (이진화)."""
    x1, y1, x2, y2 = rect
    if x2 <= x1 or y2 <= y1:
        return None
    gray = cv2.cvtColor(work[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    _t, binary = cv2.threshold(gray, int(thr) - 1, 255, cv2.THRESH_BINARY)
    return cv2.bitwise_and(binary, mask) if mask is not None and mask.shape == binary.shape else binary


def auto_threshold(work, rect, mask=None):
    """밝은 점과 어두운 바탕을 가르는 기준값(Otsu). 너무 낮거나 높지 않게 120~245."""
    x1, y1, x2, y2 = rect
    gray = cv2.cvtColor(work[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    vals = gray[mask > 0] if mask is not None and mask.shape == gray.shape else gray.reshape(-1)
    if vals.size < 4:
        return BRIGHT_DEFAULTS["bright_thr"]
    t, _b = cv2.threshold(vals.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return int(min(245, max(120, round(t))))


class BrightRule(ColorRule):
    """흰색 면적 감지: 박스 안을 이진화(기준값 이상 = 흰색)해서 흰 점 면적을 세고,
    평소 면적보다 bright_ratio 배(그리고 bright_add 픽셀) 이상 넓어지면 '켜짐'.
    켜짐 이후 판정(점등/점멸/둘 다, 유지 시간, 경보·쿨다운)은 ColorRule 과 같다.

    평소 면적: '평소 학습'으로 저장한 값(박스 면적 대비 비율로 저장 → 확대·해상도가 바뀌어도 유지).
    학습 전이면 최근 몇 초의 '꺼짐' 상태 면적 하위 25% 값을 평소로 쓴다(시작 후 1초 동안은 경보 없음).
    """

    HISTORY = 150  # 자동 평소 면적: 최근 꺼짐 상태 면적 몇 개(약 10초)

    def __init__(self, zone, work_w, work_h, color_cfg, params):
        zone = dict(zone)
        zone.pop("learn", None)  # 색 학습은 쓰지 않음
        super().__init__(zone, work_w, work_h, color_cfg, params)
        self.name = zone.get("name") or f"흰색 {self.id}"
        self.thr = int(zone.get("bright_thr", BRIGHT_DEFAULTS["bright_thr"]))
        self.ratio = max(1.0, float(zone.get("bright_ratio", BRIGHT_DEFAULTS["bright_ratio"])))
        self.add = max(0, int(zone.get("bright_add", BRIGHT_DEFAULTS["bright_add"])))
        frac = zone.get("bright_base_frac")
        self.base_learned = frac is not None
        self.base = float(frac) * self.area if frac is not None else None
        self.history = collections.deque(maxlen=self.HISTORY)
        self.white = 0
        self.need = None
        self.white_px = None  # 영상 위 표시용(박스 안 흰 점 마스크)
        self.target = [0, 0, 255]

    def baseline(self):
        if self.base is not None:
            return self.base
        if len(self.history) >= 15:
            return float(np.percentile(self.history, 25))  # 하위 25%: 시작할 때 켜져 있어도 평소가 커지지 않게
        return None

    def threshold_area(self):
        base = self.baseline()
        if base is None:
            return None
        return max(base * self.ratio, base + self.add, 1.0)

    def _outer_match_ratio(self, work):
        """ROI 바깥 링에도 기준값 이상 흰색이 퍼져 있는 비율(정지한 흰 옷·가방 등 가림 확인용)."""
        if self.ring_mask is None or self.ring_area <= 0:
            return 0.0
        m = white_mask(work, self.ring_rect, self.ring_mask, self.thr)
        return float(cv2.countNonZero(m)) / self.ring_area if m is not None else 0.0

    def measure(self, work):
        m = white_mask(work, self.rect, self.mask, self.thr)
        self.white_px = m
        self.white = int(cv2.countNonZero(m)) if m is not None else 0
        self.pixels = self.white
        self._inner_match_ratio = self.white / max(1.0, self.area)
        self.need = self.threshold_area()
        self.best_box = None
        if m is not None and self.white:
            bx, by, bw, bh = cv2.boundingRect(m)
            self.best_box = (bx + self.rect[0], by + self.rect[1], bw, bh)
        lit = self.need is not None and self.white >= self.need
        self.score = min(1.0, self.white / self.need) if self.need else 0.0
        return lit

    def update(self, work, t, fg=None):
        ev = super().update(work, t, fg=fg)
        if not self.lit and not self.occluded and not self.base_learned:
            self.history.append(self.white)  # 가림이 아닌 꺼짐 상태 면적으로만 평소를 자동 갱신
        if ev:
            base = self.baseline() or 0.0
            ev["type"] = "bright"
            ev["detail"] = (ev["detail"].split(" / ")[0]
                            + f" / 흰색 {self.white}px (평소 {base:.0f}px의 {self.white / max(1.0, base):.1f}배)")
        return ev


ENTRY_DIRS = {"right": (1.0, 0.0), "left": (-1.0, 0.0), "down": (0.0, 1.0), "up": (0.0, -1.0)}
ENTRY_DIR_LABELS = {"right": "→ 오른쪽으로", "left": "← 왼쪽으로", "down": "↓ 아래로", "up": "↑ 위로"}
ARROWS = {"right": "→", "left": "←", "down": "↓", "up": "↑"}
OPPOSITE = {"right": "left", "left": "right", "down": "up", "up": "down"}


def guess_entry_dir(points):
    """박스 모양으로 진행 방향 추정: 가로로 길면 →, 세로로 길면 ↓."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return "right" if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else "down"


def entry_arrow(zone):
    """화면·목록 표시용 방향 기호: 양방향이면 ↔/↕."""
    d = zone.get("direction") if zone.get("direction") in ENTRY_DIRS else "right"
    if zone.get("bidirectional"):
        return "↔" if d in ("right", "left") else "↕"
    return ARROWS[d]


class _Track:
    __slots__ = ("pos", "vel", "hits", "s", "min_s", "max_s", "last_t", "counted", "max_len", "split")

    def __init__(self, pos, s, t, length):
        self.pos = pos
        self.vel = np.zeros(2, np.float32)  # det px/초
        self.hits = 1
        self.s = s
        self.min_s = s
        self.max_s = s
        self.last_t = t
        self.counted = None  # None / "in"(화살표 방향) / "out"(반대 방향)
        self.max_len = length
        self.split = False

    def predict(self, t):
        return self.pos + self.vel * min(0.5, max(0.0, t - self.last_t))

    def move(self, pos, t):
        dt = t - self.last_t
        if dt > 1e-3:
            inst = (pos - self.pos) / dt
            self.vel = inst if self.hits == 1 else self.vel * 0.5 + inst * 0.5
        self.pos = pos
        self.hits += 1
        self.last_t = t


class EntryRule:
    """연속 입장 박스: 통로 위 박스 + 진행 방향.

    박스 안 움직임 덩어리(사람)를 따라가다가 박스 가운데 선을 넘어가면 그 방향으로 '1명 통과'.
    - 한 방향 박스: 화살표 방향(in)만 경보 대상, 반대 방향(out)은 세기만 한다.
    - 양방향 박스(bidirectional): 두 방향을 따로 세고, 어느 쪽이든 '같은 방향'으로
      window_sec 안에 min_people 명 이상 지나가면 경보.
    - 반대 방향으로 누가 지나가면 그 앞의 연속은 끊긴다(한 사람 지나간 뒤 맞은편에서 오는 것은 정상).
    두 사람이 바짝 붙어 한 덩어리로 보이면: 지금까지 지나간 사람들의 보통 길이(진행 방향)보다
    SPLIT_RATIO 배 이상 긴 덩어리를 2명으로 본다(5명 이상 지나간 뒤부터, 끌 수 있음).
    """

    HYST = 0.15       # 가운데선 앞뒤 여유(박스 길이 절반 대비) — 선 위에서 흔들리는 것은 세지 않음
    LOST_SEC = 0.7    # 이 시간 동안 안 보이면 사라진 사람
    MIN_GAP = 0.25    # 같은 방향으로 이보다 짧은 간격의 통과는 같은 사람(몸이 갈라져 보인 것)
    SPLIT_RATIO = 1.7  # 보통 1명 길이의 이 배 이상인 덩어리 = 붙어서 지나간 2명
    SPLIT_MIN_SAMPLES = 5

    def __init__(self, zone, det_w, det_h, params):
        self.zone = zone
        self.id = zone["id"]
        self.name = zone.get("name") or f"연속입장 {self.id}"
        self.direction = zone.get("direction") if zone.get("direction") in ENTRY_DIRS else guess_entry_dir(
            zone["points"])
        self.bidirectional = bool(zone.get("bidirectional", False))
        self.arrows = {"in": ARROWS[self.direction], "out": ARROWS[OPPOSITE[self.direction]]}
        self.watch = ("in", "out") if self.bidirectional else ("in",)
        self.d = np.array(ENTRY_DIRS[self.direction], np.float32)
        self.min_people = max(2, int(zone.get("min_people", 2)))
        self.window = max(0.2, float(zone.get("window_sec", params.get("tailgate_sec", 1.3))))
        self.cooldown = float(params["cooldown_sec"])
        pts = np.round(geo.to_px(zone["points"], det_w, det_h)).astype(np.int32)
        x, y, w, h = cv2.boundingRect(pts)
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(det_w, x + w), min(det_h, y + h)
        self.rect = (x1, y1, x2, y2)
        self.scale = (det_w, det_h)
        full = geo.poly_mask(zone["points"], det_w, det_h)
        self.mask = full[y1:y2, x1:x2]
        self.area = float(cv2.countNonZero(self.mask)) if self.mask.size else 0.0
        self.center = np.array([(x1 + x2) / 2.0, (y1 + y2) / 2.0], np.float32)
        self.half = max(1.0, (abs(self.d[0]) * (x2 - x1) + abs(self.d[1]) * (y2 - y1)) / 2.0)
        frac = float(params.get("entry_min_blob", 0.03))
        self.min_blob = max(12.0, self.area * frac)
        self.match_dist = max(12.0, self.half * 0.9)
        self.tracks = []
        self.blobs = []  # 화면 표시용 (det 좌표 중심)
        self.passes = {"in": collections.deque(), "out": collections.deque()}  # 방향별 최근 통과 시각
        self.counts = {"in": 0, "out": 0}
        self.last_pass = {"in": -1e9, "out": -1e9}
        self.last_entry = -1e9   # 마지막 통과 시각(방향 무관)
        self.last_gap = None     # 최근 '같은 방향' 연속 통과 간격
        self.gap_t = -1e9
        self.last_fire = -1e9
        self.alert_until = 0.0
        self.split_on = bool(zone.get("split_merged", True))
        self.lengths = collections.deque(maxlen=40)  # 1명으로 지나간 덩어리 길이(보통 길이 학습)
        self.notes = {}

    @property
    def person_len(self):
        if len(self.lengths) < self.SPLIT_MIN_SAMPLES:
            return None
        return float(np.median(self.lengths))

    @property
    def recent(self):
        return max(len(self.passes[k]) for k in self.watch)

    def count_text(self):
        if self.bidirectional:
            return f"{self.arrows['in']}{self.counts['in']} {self.arrows['out']}{self.counts['out']}"
        return f"입장 {self.counts['in']}"

    def _find_blobs(self, fg):
        x1, y1, x2, y2 = self.rect
        if self.area <= 0 or x2 <= x1 or y2 <= y1:
            return []
        roi = cv2.bitwise_and(fg[y1:y2, x1:x2], self.mask)
        n, _lab, stats, cents = cv2.connectedComponentsWithStats(roi, connectivity=8)
        out = []
        along = cv2.CC_STAT_WIDTH if abs(self.d[0]) > 0 else cv2.CC_STAT_HEIGHT
        for i in range(1, n):
            if stats[i, cv2.CC_STAT_AREA] >= self.min_blob:
                out.append((np.array([cents[i][0] + x1, cents[i][1] + y1], np.float32), float(stats[i, along])))
        return out

    def _s(self, pos):
        return float(np.dot(pos - self.center, self.d)) / self.half

    def _pass(self, way, t, note=""):
        """way 방향으로 1명 통과. 반대 방향의 연속은 끊는다."""
        self.counts[way] += 1
        other = "out" if way == "in" else "in"
        if self.last_pass[way] > max(-1e8, self.last_pass[other]):  # 사이에 반대 방향 통과가 없을 때만
            self.last_gap = t - self.last_pass[way]
            self.gap_t = t
        self.last_pass[way] = t
        self.last_entry = t
        self.passes[way].append(t)
        self.passes[other].clear()
        if note:
            self.notes[way] = note

    def update(self, fg, t):
        found = self._find_blobs(fg)
        blobs = [b for b, _len in found]
        self.blobs = blobs
        # 가까운 것끼리 짝짓기(이미 있는 사람의 '예상 위치' ↔ 이번 덩어리).
        # 예상 위치를 쓰므로 막 박스를 빠져나간 사람이 맞은편에서 들어오는 사람과 섞이지 않는다.
        preds = [tr.predict(t) for tr in self.tracks]
        pairs = sorted(
            ((float(np.linalg.norm(preds[ti] - b)), ti, bi)
             for ti in range(len(self.tracks)) for bi, b in enumerate(blobs)),
            key=lambda p: p[0])
        used_t, used_b = set(), set()
        for dist, ti, bi in pairs:
            if dist > self.match_dist or ti in used_t or bi in used_b:
                continue
            used_t.add(ti)
            used_b.add(bi)
            tr = self.tracks[ti]
            tr.move(blobs[bi], t)
            tr.s = self._s(tr.pos)
            tr.min_s = min(tr.min_s, tr.s)
            tr.max_s = max(tr.max_s, tr.s)
            tr.max_len = max(tr.max_len, found[bi][1])
        for bi, (b, length) in enumerate(found):
            if bi not in used_b:
                self.tracks.append(_Track(b, self._s(b), t, length))
        alive = []
        for tr in self.tracks:
            gone = t - tr.last_t > self.LOST_SEC or (tr.last_t < t and abs(self._s(tr.predict(t))) > 1.3)
            if not gone:
                alive.append(tr)
            elif tr.counted and not tr.split:
                self.lengths.append(tr.max_len)  # 1명으로 지나간 덩어리 → 보통 길이 학습
        self.tracks = alive

        moved = set()
        self.notes = {}
        plen = self.person_len if self.split_on else None
        for tr in self.tracks:
            if tr.counted is None:
                way = None
                if tr.min_s <= -self.HYST and tr.s >= self.HYST:
                    way = "in"
                elif tr.max_s >= self.HYST and tr.s <= -self.HYST:
                    way = "out"
                if way:
                    tr.counted = way
                    if t - self.last_pass[way] >= self.MIN_GAP:
                        moved.add(way)
                        self._pass(way, t)
            if tr.counted and not tr.split and plen and tr.max_len >= plen * self.SPLIT_RATIO:
                tr.split = True  # 바짝 붙은 두 사람이 한 덩어리로 보인 것
                moved.add(tr.counted)
                self._pass(tr.counted, t, f"붙어서 한 덩어리로 통과(보통 1명 길이의 {tr.max_len / plen:.1f}배)")
        for q in self.passes.values():
            while q and t - q[0] > self.window:
                q.popleft()
        event = None
        for way in self.watch:
            q = self.passes[way]
            if way in moved and len(q) >= self.min_people and t - self.last_fire >= self.cooldown:
                span = q[-1] - q[-self.min_people]
                how = self.notes.get(way) or f"{span:.2f}초 사이 같은 방향 연속 통과"
                event = {
                    "type": "entry",
                    "rule": "entry",
                    "rule_id": self.id,
                    "name": self.name,
                    "detail": f"{self.arrows[way]} {len(q)}명, {how} (기준 {self.min_people}명/{self.window:g}초)",
                    "needs_ai": False,
                }
                break
        return event

    def accept(self, t):
        self.last_fire = t
        self.alert_until = t + 3.0
        for q in self.passes.values():
            q.clear()  # 같은 무리로 다시 경보하지 않게

    def reject(self, _t):
        pass


class _Band:
    def __init__(self, mask, on_thr, gap_merge):
        self.mask = mask
        self.area = float(cv2.countNonZero(mask))
        self.on_thr = on_thr
        self.off_thr = on_thr * 0.5
        self.gap_merge = gap_merge
        self.active = False
        self.rise_t = -1e9
        self.below_since = None
        self.occ = 0.0

    def update(self, fg, t):
        """반환: 'rise' / 'fall' / None."""
        self.occ = _occupancy(fg, self.mask, self.area)
        if not self.active:
            if self.occ >= self.on_thr:
                self.active = True
                self.rise_t = t
                self.below_since = None
                return "rise"
            return None
        if self.occ < self.off_thr:
            if self.below_since is None:
                self.below_since = t
            elif t - self.below_since >= self.gap_merge:
                self.active = False
                return "fall"
        else:
            self.below_since = None
        return None


class LineRule:
    def __init__(self, line, det_w, det_h, params):
        self.line = line
        self.id = line["id"]
        self.name = line.get("name") or f"통과선 {self.id}"
        self.allowed = line.get("allowed", "both")
        self.p = params
        p1 = (line["p1"][0] * det_w, line["p1"][1] * det_h)
        p2 = (line["p2"][0] * det_w, line["p2"][1] * det_h)
        center, side_a, side_b = geo.line_bands(p1, p2, det_h)
        masks = []
        for quad in (center, side_a, side_b):
            m = np.zeros((det_h, det_w), np.uint8)
            if quad is not None:
                cv2.fillPoly(m, [quad], 255)
            masks.append(m)
        thr = params["line_occupancy"]
        gm = params["gap_merge_sec"]
        self.center = _Band(masks[0], thr, gm)
        self.side_a = _Band(masks[1], thr * 0.8, gm)
        self.side_b = _Band(masks[2], thr * 0.8, gm)
        self.pulse_start = None
        self.entry = None
        self.seen = {"A": False, "B": False}
        self.exit_snap = None
        self.passes = collections.deque(maxlen=10)
        self.counts = {"AtoB": 0, "BtoA": 0}
        self.last_fire = {}
        self.alert_until = 0.0
        self.last_dir = None

    @staticmethod
    def _side_hint(band_x, band_y, t0, window):
        """t0 직전에 먼저 반응한 쪽."""
        cand = []
        for label, band in (("A", band_x), ("B", band_y)):
            if band.active or t0 - band.rise_t <= window:
                cand.append((band.rise_t, label))
        if not cand:
            return None
        if len(cand) == 2 and band_x.active != band_y.active:
            return "A" if band_x.active else "B"
        cand.sort()
        return cand[-1][1]

    def _bands(self):
        return (("A", self.side_a), ("B", self.side_b))

    def update(self, fg, t):
        events = []
        self.side_a.update(fg, t)
        self.side_b.update(fg, t)
        rc = self.center.update(fg, t)
        if rc == "rise":
            self.pulse_start = t
            self.entry = self._side_hint(self.side_a, self.side_b, t, 2.0)
            self.seen = {lbl: band.active for lbl, band in self._bands()}
            self.exit_snap = None
        elif self.center.active and self.pulse_start is not None:
            for lbl, band in self._bands():
                self.seen[lbl] = self.seen[lbl] or band.active
            if self.center.below_since is not None:
                if self.exit_snap is None:
                    # 사람이 선 위를 막 벗어난 순간, 반응 중인 쪽이 나간 쪽
                    self.exit_snap = [(band.rise_t, lbl) for lbl, band in self._bands() if band.active]
            else:
                self.exit_snap = None
        if rc == "fall" and self.pulse_start is not None:
            exit_side = self._exit_side()
            direction = self._direction(self.entry, exit_side, self.seen)
            if direction:
                events.extend(self._on_pass(self.pulse_start, direction, t))
            self.pulse_start = None
            self.entry = None
        return events

    def _exit_side(self):
        start = self.pulse_start - 0.05
        cands = self.exit_snap
        if not cands:
            cands = [(band.rise_t, lbl) for lbl, band in self._bands() if band.rise_t >= start]
        if not cands:
            return None
        after = sorted(c for c in cands if c[0] >= start)
        if after:
            return after[0][1]
        others = [c for c in cands if c[1] != self.entry]
        return others[0][1] if others else None

    @staticmethod
    def _direction(entry, exit_side, seen):
        if exit_side:
            other = "B" if exit_side == "A" else "A"
            if entry == exit_side and not seen.get(other):
                return None  # 들어왔다가 같은 쪽으로 되돌아감
            return "AtoB" if exit_side == "B" else "BtoA"
        if entry:
            return "AtoB" if entry == "A" else "BtoA"
        return None

    def _cooldown_ok(self, kind, t):
        return t - self.last_fire.get(kind, -1e9) >= self.p["cooldown_sec"]

    def _on_pass(self, start_t, direction, t):
        events = []
        self.counts[direction] += 1
        self.last_dir = direction
        prev = [p for p in self.passes if p[1] == direction]
        self.passes.append((start_t, direction))
        arrow = "A→B" if direction == "AtoB" else "B→A"
        events.append({"type": "pass", "rule": "line", "rule_id": self.id, "name": self.name,
                       "detail": f"{arrow} 통과", "needs_ai": False})
        if self.allowed in ("AtoB", "BtoA") and direction != self.allowed:
            if self._cooldown_ok("reverse", t):
                self.last_fire["reverse"] = t
                self.alert_until = t + 3.0
                events.append(
                    {
                        "type": "reverse",
                        "rule": "line",
                        "rule_id": self.id,
                        "name": self.name,
                        "detail": f"{arrow} 방향 통과 (허용: {'A→B' if self.allowed == 'AtoB' else 'B→A'})",
                        "needs_ai": False,
                    }
                )
        if prev:
            gap = start_t - prev[-1][0]
            if 0 < gap <= self.p["tailgate_sec"] and self._cooldown_ok("tailgate", t):
                self.last_fire["tailgate"] = t
                self.alert_until = t + 3.0
                events.append(
                    {
                        "type": "tailgate",
                        "rule": "line",
                        "rule_id": self.id,
                        "name": self.name,
                        "detail": f"{arrow} 연속 통과 간격 {gap:.2f}초",
                        "needs_ai": False,
                    }
                )
        return events


class RuleEngine:
    """ROI 목록으로 규칙을 만들고 매 프레임 판정한다."""

    def __init__(self, zones, lines, det_size, params, work_size=None, color_cfg=None):
        self.det_w, self.det_h = det_size
        self.params = params
        work_w, work_h = work_size or (self.det_w * 2, self.det_h * 2)
        valid = [z for z in zones if len(z.get("points", [])) >= 3]
        self.zone_rules = [ZoneRule(z, self.det_w, self.det_h, params) for z in valid if z.get("mode") == "motion"]
        self.entry_rules = [EntryRule(z, self.det_w, self.det_h, params) for z in valid if z.get("mode") == "entry"]
        self.color_rules = [(BrightRule if z.get("mode") == "bright" else ColorRule)(
                            z, work_w, work_h, color_cfg or {}, params)
                            for z in valid if z.get("mode", "color") not in ("motion", "entry")]
        self.line_rules = [LineRule(ln, self.det_w, self.det_h, params) for ln in lines]

    def update(self, fg, t=None, work=None):
        t = time.time() if t is None else t
        out = []
        if work is not None:
            for rule in self.color_rules:
                ev = rule.update(work, t, fg=fg)
                if ev:
                    ev["_rule_obj"] = rule
                    out.append(ev)
        for rule in self.entry_rules:
            ev = rule.update(fg, t)
            if ev:
                ev["_rule_obj"] = rule
                out.append(ev)
        for rule in self.zone_rules:
            ev = rule.update(fg, t)
            if ev:
                ev["_rule_obj"] = rule
                out.append(ev)
        for rule in self.line_rules:
            for ev in rule.update(fg, t):
                ev["_rule_obj"] = rule
                out.append(ev)
        return out

    def counts(self):
        return {r.id: dict(r.counts) for r in self.line_rules}
