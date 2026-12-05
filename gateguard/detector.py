"""무단통과 판정 규칙.

1) 빨간불 ROI 박스 : 게이트 경고등(무단통과 시 빨갛게 켜지는 표시등)을 박스로 지정.
                    박스 안에 지정한 색(기본 빨강, 현장에서 색상 추출로 변경)이 일정 비율 이상
                    켜지면 '경고등 감지'. 감시 시작 때 이미 켜져 있던 불은 무시한다.
2) 통과선(노랑)     : 게이트 통로를 가로지르는 선. 선 위 띠와 양옆(A/B) 띠의 움직임 순서로
                    통과 방향을 판단한다.
                    - 같은 방향 통과가 짧은 간격으로 두 번 → '꼬리물기 의심'
                    - (선택) 허용하지 않은 방향으로 통과 → '역방향 통과'
3) (선택) 움직임 ROI : ROI 감지 방식을 '움직임'으로 바꾸면 사람이 들어가면 안 되는 곳의 침입 감지.

움직임은 배경차분(MOG2)으로 구한다. CPU 가 약한 L540 에서도 돌도록 판정은 축소 영상에서 한다.
"""
import collections
import time

import cv2
import numpy as np

from . import geometry as geo
from .colorutil import DEFAULT_RED_HSV, color_bounds, color_mask

EVENT_KINDS = {
    "color": "빨간불 감지 (게이트 경고등)",
    "zone": "금지구역 침입 (뛰어넘기·우회 의심)",
    "tailgate": "꼬리물기 의심 (연속 통과)",
    "reverse": "역방향 통과",
    "signal": "영상 신호 끊김",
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
    """ROI 박스 안에 지정 색 불빛이 켜졌는지(색 비율) 판정."""

    BLINK_GAP = 0.6  # 이보다 짧게 꺼졌다 켜지면(깜빡임) 한 번의 점등으로 본다

    def __init__(self, zone, work_w, work_h, color_cfg, params):
        self.zone = zone
        self.id = zone["id"]
        self.name = zone.get("name") or f"빨간불 {self.id}"
        pts = np.round(geo.to_px(zone["points"], work_w, work_h)).astype(np.int32)
        x, y, w, h = cv2.boundingRect(pts)
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(work_w, x + w), min(work_h, y + h)
        self.rect = (x1, y1, x2, y2)
        full = geo.poly_mask(zone["points"], work_w, work_h)
        self.mask = full[y1:y2, x1:x2]
        self.area = float(cv2.countNonZero(self.mask)) if self.mask.size else 0.0
        self.target = list(zone.get("color_hsv") or color_cfg.get("target_hsv") or DEFAULT_RED_HSV)
        self.custom_color = bool(zone.get("color_hsv"))
        self.bounds = color_bounds(self.target, color_cfg.get("h_tol", 12), color_cfg.get("s_tol", 90),
                                   color_cfg.get("v_tol", 90))
        self.thr = float(color_cfg.get("ratio", 0.08))
        self.hold = float(color_cfg.get("hold_sec", 0.2))
        self.ignore_initial = bool(color_cfg.get("ignore_initial", True))
        self.cooldown = float(params["cooldown_sec"])
        self.first = True
        self.lit = False
        self.start = None
        self.off_since = None
        self.fired = False
        self.last_fire = -1e9
        self.ratio = 0.0
        self.alert_until = 0.0

    def measure(self, work):
        x1, y1, x2, y2 = self.rect
        if self.area <= 0 or x2 <= x1 or y2 <= y1:
            return 0.0
        m = color_mask(work[y1:y2, x1:x2], self.bounds)
        return float(cv2.countNonZero(cv2.bitwise_and(m, self.mask))) / self.area

    def update(self, work, t):
        self.ratio = self.measure(work)
        lit = self.ratio >= self.thr
        if self.first:
            self.first = False
            if lit and self.ignore_initial:
                self.fired = True  # 처음부터 켜져 있던 불: 한 번 꺼졌다 다시 켜질 때만 경보
        if lit:
            self.lit = True
            self.off_since = None
            if self.start is None:
                self.start = t
            if not self.fired and t - self.start >= self.hold and t - self.last_fire >= self.cooldown:
                return {
                    "type": "color",
                    "rule": "color",
                    "rule_id": self.id,
                    "name": self.name,
                    "detail": f"지정 색 일치 {self.ratio:.0%} ({t - self.start:.1f}초 지속)",
                    "needs_ai": False,
                }
        elif self.ratio < self.thr * 0.5:
            self.lit = False
            # 깜빡이는 경고등은 짧게 꺼져도 같은 불로 본다
            if self.off_since is None:
                self.off_since = t
            elif t - self.off_since >= self.BLINK_GAP:
                self.start = None
                self.fired = False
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
        self.color_rules = [ColorRule(z, work_w, work_h, color_cfg or {}, params)
                            for z in valid if z.get("mode", "color") != "motion"]
        self.line_rules = [LineRule(ln, self.det_w, self.det_h, params) for ln in lines]

    def update(self, fg, t=None, work=None):
        t = time.time() if t is None else t
        out = []
        if work is not None:
            for rule in self.color_rules:
                ev = rule.update(work, t)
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
