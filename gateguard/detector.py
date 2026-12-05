"""무단통과 판정 규칙.

1) 금지구역(빨강) : 게이트 본체 위·옆 펜스 등 사람이 지나가면 안 되는 곳에 움직임이
                    일정 시간 이상 있으면 '뛰어넘기·우회 의심'.
2) 통과선(노랑)   : 게이트 통로를 가로지르는 선. 선 위 띠와 양옆(A/B) 띠의 움직임 순서로
                    통과 방향을 판단한다.
                    - 같은 방향 통과가 짧은 간격으로 두 번 → '꼬리물기 의심'
                    - 허용하지 않은 방향으로 통과 → '역방향 통과'

움직임은 배경차분(MOG2)으로 구한다. CPU 가 약한 L540 에서도 돌도록 판정은 축소 영상에서 한다.
"""
import collections
import time

import cv2
import numpy as np

from . import geometry as geo

EVENT_KINDS = {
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

    def __init__(self, zones, lines, det_size, params):
        self.det_w, self.det_h = det_size
        self.params = params
        self.zone_rules = [ZoneRule(z, self.det_w, self.det_h, params) for z in zones if len(z.get("points", [])) >= 3]
        self.line_rules = [LineRule(ln, self.det_w, self.det_h, params) for ln in lines]

    def update(self, fg, t=None):
        t = time.time() if t is None else t
        out = []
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
