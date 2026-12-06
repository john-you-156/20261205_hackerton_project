"""시연·시험용 합성 개찰구 영상과 그에 맞는 ROI 프리셋.

위에서 내려다본 개찰구(게이트 본체 3개, 통로 2개)에 사람이 지나가는 장면을 만든다.
게이트 본체 앞쪽에는 경고등이 있고 평소에는 초록, 무단통과 때 빨갛게 깜빡인다.
  5초  : 1번 통로 정상 통과
  10초 : 2번 통로 두 사람이 0.75초 간격으로 붙어서 통과 → 2번 통로 연속 입장 박스 '연속 입장'
        (1번 통로의 5초·16초 두 사람은 11초 간격이라 경보 없음)
  16초 : 1번 통로 태그 없이 밀고 통과 → 1번 게이트 경고등 빨간불 → 빨간불 감지
  21초 : 가운데 게이트 본체 위로 넘어감 → 2번 게이트 경고등 빨간불 → 빨간불 감지
  27초 : 2번 통로 정상 통과
  27.5초: 1번 통로 반대쪽(오른쪽)에서 두 사람이 0.7초 간격으로 ← 방향 통과 → 양방향 박스 '← 연속 입장'
(통로 박스는 양방향: 방향별로 따로 세고, 같은 방향으로 1.3초 안 2명이면 경보)
"""
import os

import cv2
import numpy as np

from .colorutil import DEFAULT_RED_HSV

W, H, FPS, SECONDS = 960, 540, 15, 32
CABINETS = [(150, 180), (270, 300), (390, 420)]  # y 범위
GATE_X = (400, 600)
LANES = {1: 225, 2: 345}

# (시작초, 시작x, 시작y, 끝x, 끝y, 속도 px/s, 색)
PEOPLE = [
    (5.0, -40, LANES[1], 1000, LANES[1], 220, (60, 90, 200)),
    (10.0, -40, LANES[2], 1000, LANES[2], 220, (50, 160, 60)),
    (10.75, -40, LANES[2], 1000, LANES[2], 220, (160, 80, 40)),
    (16.0, -40, LANES[1], 1000, LANES[1], 220, (40, 140, 200)),
    (21.0, -40, 285, 1000, 285, 220, (150, 50, 150)),
    (27.0, -40, LANES[2], 1000, LANES[2], 220, (70, 70, 180)),
    (27.5, 1000, LANES[1], -40, LANES[1], 220, (170, 110, 40)),   # ← 방향 두 사람(바짝 붙음)
    (28.2, 1000, LANES[1], -40, LANES[1], 220, (60, 150, 90)),
]

# (게이트 번호, 시작초, 지속초) 경고등이 빨갛게 깜빡이는 구간
LAMP_ALERTS = [(1, 18.0, 2.0), (2, 23.0, 2.0)]
LAMP_X = GATE_X[0] + 30
LAMP_R = 7
GREEN_LAMP = (60, 200, 60)
RED_LAMP = (40, 40, 230)

EXPECTED = ["color", "color", "entry", "entry"]  # 통과선(꼬리물기)을 켜면 "tailgate" 가 더 나옴
VIDEO_NAME = "demo_gate_v2.mp4"  # 장면이 바뀌면 이름을 올려서 예전에 만들어 둔 영상을 다시 쓰지 않게


def _n(x, y):
    return [round(x / W, 4), round(y / H, 4)]


def _box(cx, cy, half=16):
    return [_n(cx - half, cy - half), _n(cx + half, cy - half), _n(cx + half, cy + half), _n(cx - half, cy + half)]


DEMO_ZONES = [
    {"id": i + 1, "name": f"{i + 1}번 게이트 경고등", "mode": "color", "points": _box(LAMP_X, (y0 + y1) // 2)}
    for i, (y0, y1) in enumerate(CABINETS)
]
DEMO_ENTRIES = [
    {"id": 3 + i, "name": f"{i}번 통로 연속입장", "mode": "entry", "direction": "right", "bidirectional": True,
     "min_people": 2, "window_sec": 1.3,
     "points": [_n(430, cy - 33), _n(570, cy - 33), _n(570, cy + 33), _n(430, cy + 33)]}
    for i, cy in LANES.items()
]
DEMO_LINES = [
    {"id": 1, "name": "1번 통로", "p1": _n(500, 268), "p2": _n(500, 182), "allowed": "both"},
    {"id": 2, "name": "2번 통로", "p1": _n(500, 388), "p2": _n(500, 302), "allowed": "both"},
]


def _background():
    bg = np.full((H, W, 3), 150, np.uint8)
    for x in range(0, W, 60):
        cv2.line(bg, (x, 0), (x, H), (140, 140, 140), 1)
    for y in range(0, H, 60):
        cv2.line(bg, (0, y), (W, y), (140, 140, 140), 1)
    for y0, y1 in CABINETS:
        cv2.rectangle(bg, (GATE_X[0], y0), (GATE_X[1], y1), (70, 70, 75), -1)
        cv2.rectangle(bg, (GATE_X[0] + 6, y0 + 6), (GATE_X[1] - 6, y1 - 6), (110, 110, 118), -1)
    cv2.putText(bg, "IN  >>>", (40, 520), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (90, 90, 90), 2)
    return bg


def _person_pos(p, t):
    start, x0, y0, x1, y1, speed, _c = p
    if t < start:
        return None
    dist = np.hypot(x1 - x0, y1 - y0)
    travelled = (t - start) * speed
    if travelled > dist:
        return None
    k = travelled / dist
    return x0 + (x1 - x0) * k, y0 + (y1 - y0) * k


def make_demo_video(path, seconds=SECONDS, fps=FPS, seed=7):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    rng = np.random.default_rng(seed)
    bg = _background()
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    if not writer.isOpened():
        raise RuntimeError("데모 영상을 만들 수 없습니다: " + path)
    for i in range(int(seconds * fps)):
        t = i / fps
        frame = bg.copy()
        for gate, (y0, y1) in enumerate(CABINETS, start=1):
            color = GREEN_LAMP
            for g, start, dur in LAMP_ALERTS:
                if g == gate and start <= t < start + dur and (t - start) % 0.5 < 0.3:
                    color = RED_LAMP
            cv2.circle(frame, (LAMP_X, (y0 + y1) // 2), LAMP_R, color, -1, cv2.LINE_AA)
        for p in PEOPLE:
            pos = _person_pos(p, t)
            if pos is None:
                continue
            x, y = int(pos[0]), int(pos[1])
            cv2.ellipse(frame, (x, y), (20, 26), 0, 0, 360, p[6], -1, cv2.LINE_AA)
            cv2.circle(frame, (x, y), 11, (40, 40, 40), -1, cv2.LINE_AA)
        # CCTV 모니터를 카메라로 찍은 듯한 노이즈·밝기 흔들림
        gain = 1.0 + rng.normal(0, 0.015)
        noise = rng.normal(0, 4, frame.shape)
        frame = np.clip(frame.astype(np.float32) * gain + noise, 0, 255).astype(np.uint8)
        frame = cv2.GaussianBlur(frame, (3, 3), 0)
        writer.write(frame)
    writer.release()
    return path


def apply_preset(config):
    config["zones"] = [dict(z) for z in DEMO_ZONES] + [dict(z) for z in DEMO_ENTRIES]
    lines_on = bool((config["features"] if "features" in config.data else {}).get("lines"))
    config["lines"] = [dict(ln) for ln in DEMO_LINES] if lines_on else []
    config["calib"] = None
    col = dict(config["color"])
    col["target_hsv"] = list(DEFAULT_RED_HSV)
    config["color"] = col
