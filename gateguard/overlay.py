"""영상 위에 ROI·상태·한글 글자를 그린다."""
import os
import time

import cv2
import numpy as np

from . import geometry as geo
from .colorutil import DEFAULT_RED_HSV, hsv_to_bgr

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    Image = None

FONT_CANDIDATES = [
    "C:/Windows/Fonts/malgunbd.ttf",
    "C:/Windows/Fonts/malgun.ttf",
    "C:/Windows/Fonts/gulim.ttc",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
]

RED = (40, 40, 235)
YELLOW = (0, 215, 255)
GREEN = (80, 200, 60)
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)


class TextRenderer:
    """한글 글자를 작은 RGBA 조각으로 만들어 캐시 후 합성(매 프레임 PIL 변환 없음)."""

    def __init__(self):
        self.font_path = next((p for p in FONT_CANDIDATES if os.path.exists(p)), None)
        self._fonts = {}
        self._cache = {}

    def _font(self, size):
        if size not in self._fonts:
            self._fonts[size] = ImageFont.truetype(self.font_path, size)
        return self._fonts[size]

    def _sprite(self, text, size, color, bg):
        key = (text, size, color, bg)
        sprite = self._cache.get(key)
        if sprite is not None:
            return sprite
        if len(self._cache) > 400:
            self._cache.clear()
        if Image is None or self.font_path is None:
            sprite = self._cv_sprite(text, size, color, bg)
        else:
            font = self._font(size)
            box = font.getbbox(text)
            pad = max(2, size // 5)
            w = box[2] - box[0] + pad * 2
            h = box[3] - box[1] + pad * 2
            img = Image.new("RGBA", (max(1, w), max(1, h)), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            if bg is not None:
                draw.rectangle([0, 0, w, h], fill=(bg[2], bg[1], bg[0], 190))
            draw.text((pad - box[0], pad - box[1]), text, font=font, fill=(color[2], color[1], color[0], 255))
            arr = np.array(img)
            sprite = (arr[:, :, [2, 1, 0]].astype(np.float32), arr[:, :, 3:4].astype(np.float32) / 255.0)
        self._cache[key] = sprite
        return sprite

    @staticmethod
    def _cv_sprite(text, size, color, bg):
        safe = text.encode("ascii", "replace").decode()
        scale = size / 30.0
        (tw, th), base = cv2.getTextSize(safe, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
        img = np.zeros((th + base + 6, tw + 6, 3), np.uint8)
        alpha = np.zeros(img.shape[:2] + (1,), np.float32)
        if bg is not None:
            img[:] = bg
            alpha[:] = 0.75
        cv2.putText(img, safe, (3, th + 3), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 2, cv2.LINE_AA)
        mask = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) > 0
        alpha[mask] = 1.0
        return img.astype(np.float32), alpha

    def put(self, frame, text, org, size=18, color=WHITE, bg=BLACK, anchor="lt"):
        rgb, alpha = self._sprite(text, size, color, bg)
        h, w = rgb.shape[:2]
        x, y = int(org[0]), int(org[1])
        if "r" in anchor:
            x -= w
        if "b" in anchor:
            y -= h
        if "c" in anchor:
            x -= w // 2
            y -= h // 2
        fh, fw = frame.shape[:2]
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(fw, x + w), min(fh, y + h)
        if x2 <= x1 or y2 <= y1:
            return (w, h)
        sx, sy = x1 - x, y1 - y
        roi = frame[y1:y2, x1:x2].astype(np.float32)
        a = alpha[sy:sy + (y2 - y1), sx:sx + (x2 - x1)]
        src = rgb[sy:sy + (y2 - y1), sx:sx + (x2 - x1)]
        frame[y1:y2, x1:x2] = (src * a + roi * (1 - a)).astype(np.uint8)
        return (w, h)


TEXT = TextRenderer()


def draw_rois(frame, zones, lines, rules=None, now=None, color_cfg=None):
    now = now or time.time()
    h, w = frame.shape[:2]
    zone_state = {r.id: r for r in (rules.zone_rules if rules else [])}
    color_state = {r.id: r for r in (rules.color_rules if rules else [])}
    line_state = {r.id: r for r in (rules.line_rules if rules else [])}
    entry_state = {r.id: r for r in (getattr(rules, "entry_rules", []) if rules else [])}
    default_hsv = (color_cfg or {}).get("target_hsv") or DEFAULT_RED_HSV
    alert_polys = []
    for z in zones:
        rule = zone_state.get(z["id"]) or color_state.get(z["id"]) or entry_state.get(z["id"])
        if rule is not None and rule.alert_until > now and len(z["points"]) >= 3:
            alert_polys.append(np.round(geo.to_px(z["points"], w, h)).astype(np.int32))
    if alert_polys:
        overlay = frame.copy()
        cv2.fillPoly(overlay, alert_polys, RED)
        cv2.addWeighted(overlay, 0.35, frame, 0.65, 0, frame)
    for z in zones:
        pts = np.round(geo.to_px(z["points"], w, h)).astype(np.int32)
        if len(pts) < 3:
            continue
        top = pts[np.argmin(pts[:, 1])]
        if z.get("mode") == "entry":
            draw_entry(frame, z, pts, entry_state.get(z["id"]), now)
            continue
        if z.get("mode") == "bright":
            draw_bright(frame, z, pts, color_state.get(z["id"]), now)
            continue
        if z.get("mode", "color") == "motion":
            rule = zone_state.get(z["id"])
            alert = rule is not None and rule.alert_until > now
            cv2.polylines(frame, [pts], True, RED, 3 if alert else 2, cv2.LINE_AA)
            label = (z.get("name") or f"움직임 {z['id']}") + " [움직임]"
            if rule is not None and rule.occ > 0.01:
                label += f" {rule.occ:.0%}"
            TEXT.put(frame, label, (top[0], top[1] - 4), 15, WHITE, RED, anchor="lb")
            continue
        rule = color_state.get(z["id"])
        target = rule.target if rule is not None else (z.get("color_hsv") or default_hsv)
        swatch = hsv_to_bgr(target)
        lit = rule is not None and rule.lit
        occ = rule is not None and getattr(rule, "occluded", False)
        alert = rule is not None and rule.alert_until > now
        border_col = (140, 140, 180) if occ else swatch
        cv2.polylines(frame, [pts], True, border_col, 4 if (lit or alert) else 2, cv2.LINE_AA)
        if not lit:
            cv2.polylines(frame, [pts], True, WHITE, 1, cv2.LINE_AA)
        if rule is not None and not occ and rule.best_box is not None and (lit or rule.score >= 0.2):
            bx, by, bw, bh = rule.best_box
            cv2.rectangle(frame, (bx - 3, by - 3), (bx + bw + 3, by + bh + 3), GREEN if lit else (160, 160, 160), 2)
        label = z.get("name") or f"ROI {z['id']}"
        if rule is not None:
            if occ:
                label += f" [가림 예외 {rule.occlude_cov:.0%}]"
            else:
                if rule.learned:
                    label += f" [학습{len(rule.shapes)}] 일치 {rule.score:.0%}"
                else:
                    label += f" {rule.pixels}px"
                if rule.off_hsv is not None:
                    label += " ·배경"
                label += " ON" if lit else ""
                if rule.light_mode != "any":
                    label += f"  {rule.state_text}"
        tw, th = TEXT.put(frame, label, (top[0] + 16, top[1] - 4), 14, WHITE, (40, 40, 40), anchor="lb")
        sx, sy = int(top[0]), int(top[1] - 4 - th)
        cv2.rectangle(frame, (sx, sy), (sx + 14, sy + th), swatch, -1)
        cv2.rectangle(frame, (sx, sy), (sx + 14, sy + th), WHITE, 1)
    for ln in lines:
        p1 = (ln["p1"][0] * w, ln["p1"][1] * h)
        p2 = (ln["p2"][0] * w, ln["p2"][1] * h)
        rule = line_state.get(ln["id"])
        alert = rule is not None and rule.alert_until > now
        color = RED if alert else YELLOW
        center, side_a, side_b = geo.line_bands(p1, p2, h)
        for quad, active in (
            (side_a, rule is not None and rule.side_a.active),
            (side_b, rule is not None and rule.side_b.active),
        ):
            if quad is not None:
                cv2.polylines(frame, [quad], True, (0, 255, 255) if active else (60, 120, 140), 1, cv2.LINE_AA)
        ip1 = tuple(int(v) for v in p1)
        ip2 = tuple(int(v) for v in p2)
        cv2.line(frame, ip1, ip2, color, 4 if alert or (rule and rule.center.active) else 2, cv2.LINE_AA)
        d, n, length = geo.line_frame(p1, p2)
        if d is None:
            continue
        mid = (np.asarray(p1) + np.asarray(p2)) / 2
        off = max(18.0, h * 0.045)
        TEXT.put(frame, "A", tuple(mid + n * off), 16, BLACK, YELLOW, anchor="c")
        TEXT.put(frame, "B", tuple(mid - n * off), 16, BLACK, YELLOW, anchor="c")
        allowed = ln.get("allowed", "both")
        alen = max(30.0, h * 0.08)
        if allowed in ("AtoB", "BtoA"):
            arrow = geo.arrow_points(p1, p2, towards_a=(allowed == "BtoA"), length=alen)
            if arrow:
                cv2.arrowedLine(frame, arrow[0], arrow[1], GREEN, 3, cv2.LINE_AA, tipLength=0.35)
        label = ln.get("name") or f"통과선 {ln['id']}"
        if rule is not None:
            label += f"  A→B {rule.counts['AtoB']} / B→A {rule.counts['BtoA']}"
        TEXT.put(frame, label, (ip1[0], ip1[1] + 6), 14, BLACK, YELLOW, anchor="lt")
    return frame


ORANGE = (40, 150, 255)
ENTRY_ARROW = {"right": (1, 0), "left": (-1, 0), "down": (0, 1), "up": (0, -1)}


def _dashed(frame, p1, p2, color, thick=1, dash=8):
    p1, p2 = np.asarray(p1, np.float32), np.asarray(p2, np.float32)
    length = float(np.linalg.norm(p2 - p1))
    if length < 1:
        return
    step = (p2 - p1) / length
    pos = 0.0
    while pos < length:
        a = p1 + step * pos
        b = p1 + step * min(length, pos + dash)
        cv2.line(frame, (int(a[0]), int(a[1])), (int(b[0]), int(b[1])), color, thick, cv2.LINE_AA)
        pos += dash * 2


def draw_entry(frame, zone, pts, rule, now):
    """연속 입장 박스: 주황 박스 + 들어가는 방향 화살표 + 세는 선(가운데 점선) + 사람 점."""
    alert = rule is not None and rule.alert_until > now
    color = RED if alert else ORANGE
    cv2.polylines(frame, [pts], True, color, 4 if alert else 2, cv2.LINE_AA)
    x, y, bw, bh = cv2.boundingRect(pts)
    cx, cy = x + bw / 2.0, y + bh / 2.0
    direction = rule.direction if rule is not None else zone.get("direction", "right")
    dx, dy = ENTRY_ARROW.get(direction, (1, 0))
    if dx:  # 세는 선은 화살표와 직각
        _dashed(frame, (cx, y + 2), (cx, y + bh - 2), color, 1)
    else:
        _dashed(frame, (x + 2, cy), (x + bw - 2, cy), color, 1)
    half = (bw if dx else bh) * 0.32
    tail = (int(cx - dx * half), int(cy - dy * half))
    tip = (int(cx + dx * half), int(cy + dy * half))
    cv2.arrowedLine(frame, tail, tip, color, 3, cv2.LINE_AA, tipLength=0.3)
    if (rule.bidirectional if rule is not None else zone.get("bidirectional")):
        cv2.arrowedLine(frame, tip, tail, color, 3, cv2.LINE_AA, tipLength=0.3)  # 양방향 ↔
    if rule is not None:
        sx = frame.shape[1] / float(rule.scale[0])
        sy = frame.shape[0] / float(rule.scale[1])
        for b in rule.blobs:
            cv2.circle(frame, (int(b[0] * sx), int(b[1] * sy)), 6, (255, 220, 80), -1, cv2.LINE_AA)
    label = zone.get("name") or f"연속입장 {zone['id']}"
    if rule is not None:
        label += f"  {rule.count_text()}"
        if rule.last_gap is not None and rule.last_gap < 10 and now - rule.gap_t < 10:
            label += f" · 간격 {rule.last_gap:.1f}초"
        label += f" · 기준 {rule.min_people}명/{rule.window:g}초"
    top = pts[np.argmin(pts[:, 1])]
    TEXT.put(frame, label, (top[0], top[1] - 4), 14, WHITE, (20, 90, 170) if not alert else RED, anchor="lb")


CYAN = (255, 220, 0)


def draw_bright(frame, zone, pts, rule, now):
    """흰색 면적 박스: 이진화로 흰색으로 센 점을 하늘색(켜지면 노랑)으로 칠하고 면적·평소·기준 표시."""
    lit = rule is not None and rule.lit
    occ = rule is not None and getattr(rule, "occluded", False)
    alert = rule is not None and rule.alert_until > now
    color = RED if alert else ((140, 140, 180) if occ else ((0, 230, 255) if lit else CYAN))
    if rule is not None and not occ and rule.white_px is not None:
        x1, y1, x2, y2 = rule.rect
        roi = frame[y1:y2, x1:x2]
        if roi.shape[:2] == rule.white_px.shape[:2]:
            roi[rule.white_px > 0] = (0, 230, 255) if lit else CYAN
    cv2.polylines(frame, [pts], True, color, 3 if (lit or alert) else 2, cv2.LINE_AA)
    label = (zone.get("name") or f"흰색 {zone['id']}") + " [흰색 면적]"
    if rule is not None:
        if occ:
            label += f" [가림 예외 {rule.occlude_cov:.0%}]"
        else:
            base = rule.baseline()
            if base is None:
                label += f" {rule.white}px · 평소 면적 재는 중…"
            else:
                label += f" {rule.white}px / 평소 {base:.0f} → 기준 {rule.threshold_area():.0f}"
            label += " ON" if lit else ""
            if rule.light_mode != "any":
                label += f"  {rule.state_text}"
    top = pts[np.argmin(pts[:, 1])]
    TEXT.put(frame, label, (top[0], top[1] - 4), 14, BLACK if not alert else WHITE, color, anchor="lb")


def draw_status(frame, station, armed, fps, extra="", alarm=False, now=None):
    now = now or time.time()
    h, w = frame.shape[:2]
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    state = "● 감시중" if armed else "○ 대기"
    text = f"{stamp}  {station}  {state}  {fps:4.1f}fps"
    if extra:
        text += f"  {extra}"
    TEXT.put(frame, text, (6, 6), 16, WHITE, (30, 30, 30))
    if alarm and int(now * 3) % 2 == 0:
        cv2.rectangle(frame, (0, 0), (w - 1, h - 1), RED, 10)


def draw_calibration(frame, points):
    h, w = frame.shape[:2]
    pts = [(int(x * w), int(y * h)) for x, y in points]
    for i, p in enumerate(pts):
        cv2.circle(frame, p, 7, (0, 255, 0), -1, cv2.LINE_AA)
        TEXT.put(frame, str(i + 1), (p[0] + 8, p[1] - 8), 16, BLACK, (0, 255, 0), anchor="lb")
    if len(pts) >= 2:
        cv2.polylines(frame, [np.array(pts, np.int32)], len(pts) == 4, (0, 255, 0), 2, cv2.LINE_AA)
    return frame
