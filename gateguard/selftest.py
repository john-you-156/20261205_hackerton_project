"""화면 없이 감지 엔진을 점검한다:  python main.py --selftest [영상파일]

영상을 지정하지 않으면 합성 개찰구 영상을 만들어 두 가지 방식으로 확인한다(카메라 없이 설치 확인용).
  1) 기본 색 판정  : 경고등에 딱 맞춘 박스 + 기본 빨강
  2) 학습 판정     : 일부러 크게 그린 박스(사람이 지나가는 통로까지 포함) + 켜짐/정상 학습
     → 주황 옷 승객이 박스를 지나가도 오경보 없이 경고등만 잡아야 통과
     (1·2 는 빨간불 2회)
  3) 불빛 조건      : 1번 박스 '점멸', 2번 박스 '점등(0.5초)' → 깜빡이는 경고등이므로 1번만 경보
  4) 조합 규칙      : AND(1번+2번 경고등, 6초), OR(1번 또는 3번 경고등),
                      OR(2번 통로 연속입장 또는 3번 경고등) 는 경보 /
                      AND(1번+2번, 3초)·AND(3번 포함)·AND(1번 경고등+1번 통로 연속입장) 은 경보 없음
  5) 연속 입장 박스 : 2번 통로 → 두 사람(0.75초 간격), 1번 통로 ← 두 사람(0.7초 간격)
                      → 한 방향 박스는 자기 방향만, 양방향 박스는 양쪽 모두 경보 /
                      반대 방향 박스·0.5초 기준 박스·1번 통로 → (11초 간격) 경보 없음, 방향별 인원 수도 확인
  6) 구간 점멸 학습 : 17.5~20.5초 구간만 보고 1번 경광등을 찾아 박스·점멸 조건·켜짐/정상 학습을 자동으로 만든 뒤
                      영상 전체를 돌려 1번 경광등 경보 1번(2번 경광등은 박스 없음 → 경보 없음)
  7) 영상 확대      : 게이트 주변만 2배로 확대(ROI 자동 이동)해도 1) 과 같은 경보 4개
  8) 흰색 면적      : 작은 전구의 흰 부분이 3x3 → 7x7 픽셀로 넓어지는 영상에서 흰색 면적 경보 1번
                      (박스 밖 흰 옷 사람은 무시)
  9) 물체 가림 예외 : 흰 옷(사람)이 ROI 를 50% 이상 통째로 덮고 지나가면 오경보 0번,
                      이후 전구 불빛이 실제로 켜질 때만 경보 1번
"""
import os
import queue
import shutil
import tempfile
import time

import cv2
import numpy as np


_LAST_COUNTS = {}


def _frame_at(video, t, fps):
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(t * fps)))
    ok, frame = cap.read()
    cap.release()
    return frame if ok else None


def make_bright_video(path, seconds=9, fps=15):
    """흰색 면적 시험 영상: 4.5~6.5초에 작은 전구의 흰 부분이 넓어짐 + 박스 밖 흰 옷 사람."""
    w, h = 640, 360
    wr = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    rng = np.random.default_rng(3)
    for i in range(int(seconds * fps)):
        t = i / fps
        f = np.full((h, w, 3), 105, np.uint8)
        cv2.rectangle(f, (300, 180), (330, 204), (45, 45, 50), -1)
        r = 3 if 4.5 <= t < 6.5 else 1
        cv2.rectangle(f, (315 - r, 190 - r), (315 + r, 190 + r), (250, 250, 250), -1)
        x = int(-60 + t * 90)
        cv2.rectangle(f, (x, 250), (x + 40, 340), (245, 245, 245), -1)
        f = np.clip(f.astype(np.int16) + rng.normal(0, 4, f.shape).astype(np.int16), 0, 255).astype(np.uint8)
        wr.write(f)
    wr.release()
    return [[295 / w, 175 / h], [335 / w, 175 / h], [335 / w, 209 / h], [295 / w, 209 / h]]


def make_occlude_video(path, seconds=11, fps=15):
    """물체 가림 시험 영상: 3.5~5.5초에 흰 옷이 ROI 를 완전히 덮음(무시돼야 함) + 7.0~9.0초에 실제 전구 점등."""
    w, h = 640, 360
    wr = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    rng = np.random.default_rng(11)
    for i in range(int(seconds * fps)):
        t = i / fps
        f = np.full((h, w, 3), 105, np.uint8)
        cv2.rectangle(f, (300, 180), (330, 204), (45, 45, 50), -1)
        r = 3 if 7.0 <= t < 9.0 else 1
        cv2.rectangle(f, (315 - r, 190 - r), (315 + r, 190 + r), (250, 250, 250), -1)
        if 3.5 <= t < 5.5:
            # 흰 옷/신체가 ROI 와 주변까지 통째로 덮고 지나감
            cx = int(280 + (t - 3.5) * 35)
            cv2.rectangle(f, (cx - 45, 130), (cx + 45, 260), (248, 248, 248), -1)
        f = np.clip(f.astype(np.int16) + rng.normal(0, 3, f.shape).astype(np.int16), 0, 255).astype(np.uint8)
        wr.write(f)
    wr.release()
    return [[295 / w, 175 / h], [335 / w, 175 / h], [335 / w, 209 / h], [295 / w, 209 / h]]


def _run(cfg, video):
    from .pipeline import Monitor

    ui_q = queue.Queue()
    mon = Monitor(cfg, ui_queue=ui_q, enable_sound=False)
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    fake = {"t": time.time()}
    t_start = fake["t"]
    mon.clock = lambda: fake["t"]
    mon.arm(True)
    n = 0
    frame = None
    t0 = time.time()
    while True:
        ok, img = cap.read()
        if not ok:
            break
        frame = img
        fake["t"] += 1.0 / fps
        mon._process(frame)
        n += 1
    elapsed = time.time() - t0
    for _ in range(int(fps * (mon.recorder.post_sec + 1))):  # 남은 녹화 마무리
        fake["t"] += 1.0 / fps
        if frame is not None:
            mon.recorder.push(frame, fake["t"])
    mon.continuous.close()
    events = []
    while not ui_q.empty():
        item = ui_q.get()
        if item[0] == "event":
            events.append(item[1])
    deadline = time.time() + 30  # 이벤트 영상 저장(별도 스레드) 끝날 때까지 대기
    while time.time() < deadline and not all(os.path.exists(e["clip"]) for e in events if e.get("clip")):
        time.sleep(0.2)
    print(f"  처리 프레임 {n}개, {elapsed:.1f}초 → 처리 속도 {n / max(elapsed, 1e-6):.1f} fps")
    for ev in events:
        print(f"  [{ev['t'] - t_start:5.1f}s] {ev['kind']:<22} {ev['name']:<12} {ev.get('detail', '')}")
    for rule in mon.rules.line_rules:
        print(f"  {rule.name}: A→B {rule.counts['AtoB']}회, B→A {rule.counts['BtoA']}회")
    for rule in mon.rules.entry_rules:
        print(f"  {rule.name}: {rule.arrows['in']} {rule.counts['in']}명, {rule.arrows['out']} {rule.counts['out']}명")
    _LAST_COUNTS["entry"] = {r.id: dict(r.counts) for r in mon.rules.entry_rules}
    clips = [e["clip"] for e in events if e.get("clip")]
    saved = [c for c in clips if os.path.exists(c)]
    print(f"  스냅샷 {sum(1 for e in events if e.get('snapshot'))}개, 이벤트 영상 {len(saved)}/{len(clips)}개 저장"
          f" (이벤트 전 {cfg['record']['pre_sec']}초 + 후 {cfg['record']['post_sec']}초)")
    cont_dir = os.path.join(mon.records_root(), "continuous")
    segs = [os.path.join(r, f) for r, _d, fs in os.walk(cont_dir) for f in fs if f.endswith(".mp4")]
    print(f"  상시 녹화 파일 {len(segs)}개")
    return events


def _learned_zones(video, fps):
    """크게 그린 박스 + 켜짐/정상 학습 (사용자가 화면에서 하는 것과 같은 절차)."""
    from . import demo, learn
    from . import geometry as geo

    off = _frame_at(video, 1.0, fps)
    zones = []
    for i, (y0, y1) in enumerate(demo.CABINETS):
        pts = [demo._n(380, y0 - 10), demo._n(620, y0 - 10), demo._n(620, y1 + 35), demo._n(380, y1 + 35)]
        zones.append({"id": i + 1, "name": f"{i + 1}번 게이트(학습)", "mode": "color", "points": pts})
    # 정상 학습: 박스마다 평소 화면 저장
    for z in zones:
        box = np.round(geo.to_px(z["points"], demo.W, demo.H)).astype(np.int32)
        x, y, w, h = cv2.boundingRect(box)
        name = f"selftest_zone{z['id']}_off.png"
        learn.save_png(os.path.join(learn.learn_dir(), name), off[y:y + h, x:x + w])
        z["learn"] = {"off": name, "on": []}
    # 켜짐 학습: 경고등이 켜진 장면에서 불빛 범위를 드래그한 것처럼
    for gate, t in ((1, 18.05), (2, 24.05)):
        frame = _frame_at(video, t, fps)
        y0, y1 = demo.CABINETS[gate - 1]
        cy = (y0 + y1) // 2
        sample, err = learn.learn_on(frame, (demo.LAMP_X - 14, cy - 14, demo.LAMP_X + 14, cy + 14), off)
        if sample is None:
            raise RuntimeError(err)
        zones[gate - 1]["learn"]["on"].append(sample)
        print(f"  {gate}번 켜짐 학습: {learn.hue_name(sample['color']['hsv'])} {sample['color']}")
    return zones


def run_selftest(video=None, keep=False):
    home = tempfile.mkdtemp(prefix="gateguard_selftest_")
    os.environ["GATEGUARD_HOME"] = home
    from . import demo
    from .config import Config

    use_demo = video is None
    if use_demo:
        video = os.path.join(home, "demo_gate.mp4")
        print("합성 시연 영상 생성:", video)
        demo.make_demo_video(video)

    def base_cfg(name):
        cfg = Config(os.path.join(home, name))
        cfg["notify"]["telegram_enabled"] = False
        cfg["notify"]["ntfy_enabled"] = False
        cfg["alarm"]["enabled"] = False
        return cfg

    if not use_demo:
        print("\n[영상 점검] (ROI 없음 → 처리 속도만 확인)")
        _run(base_cfg("config.json"), video)
        print("결과 폴더:", home)
        return 0

    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    cap.release()

    passes = []
    cfg1 = base_cfg("config_basic.json")
    demo.apply_preset(cfg1)
    passes.append(("1) 기본 색 판정 (경고등에 맞춘 작은 박스)", cfg1))
    cfg2 = base_cfg("config_learned.json")
    demo.apply_preset(cfg2)
    print("\n[학습 준비]")
    cfg2["zones"] = _learned_zones(video, fps)
    passes.append(("2) 학습 판정 (통로까지 덮는 큰 박스 + 켜짐/정상 학습)", cfg2))

    passes = [(title, cfg, sorted(demo.EXPECTED)) for title, cfg in passes]
    passes[1] = (passes[1][0], passes[1][1], ["color", "color"])  # 학습 판정은 경고등 박스만

    cfg3 = base_cfg("config_light.json")
    demo.apply_preset(cfg3)
    cfg3["zones"][0].update(light_mode="blink", blink_count=3, blink_window=4)
    cfg3["zones"][1].update(light_mode="steady", hold_sec=0.5)
    passes.append(("3) 불빛 조건 (1번 점멸 / 2번 점등 0.5초)", cfg3, ["color", "entry", "entry"]))

    cfg4 = base_cfg("config_rules.json")
    demo.apply_preset(cfg4)
    z = lambda i: {"kind": "zones", "id": i}  # noqa: E731
    cfg4["alarm_logic"] = {"mode": "rules", "rules": [
        {"id": 3, "name": "R3 경고등1+2", "logic": "and", "window_sec": 6, "members": [z(1), z(2)]},
        {"id": 4, "name": "R4 경고등1+2 짧게", "logic": "and", "window_sec": 3, "members": [z(1), z(2)]},
        {"id": 5, "name": "R5 경고등3 포함", "logic": "and", "window_sec": 10, "members": [z(3), z(1)]},
        {"id": 6, "name": "R6 경고등1 또는 3", "logic": "or", "members": [z(1), z(3)]},
        {"id": 7, "name": "R7 경고등1+1번통로 연속입장", "logic": "and", "window_sec": 5, "members": [z(1), z(4)]},
        {"id": 8, "name": "R8 2번통로 연속입장 또는 경고등3", "logic": "or", "members": [z(5), z(3)]},
    ]}
    passes.append(("4) 조합 규칙 (AND/OR)", cfg4,
                   ["R3 경고등1+2", "R6 경고등1 또는 3", "R8 2번통로 연속입장 또는 경고등3"]))

    cfg5 = base_cfg("config_entry.json")
    demo.apply_preset(cfg5)
    lane2 = demo.DEMO_ENTRIES[1]["points"]
    lane1 = demo.DEMO_ENTRIES[0]["points"]
    cfg5["zones"] = [
        {"id": 1, "name": "2번통로 →", "mode": "entry", "direction": "right", "min_people": 2, "window_sec": 1.3,
         "points": lane2},
        {"id": 2, "name": "2번통로 ←(반대)", "mode": "entry", "direction": "left", "min_people": 2, "window_sec": 1.3,
         "points": lane2},
        {"id": 3, "name": "2번통로 0.5초", "mode": "entry", "direction": "right", "min_people": 2, "window_sec": 0.5,
         "points": lane2},
        {"id": 4, "name": "1번통로 →", "mode": "entry", "direction": "right", "min_people": 2, "window_sec": 1.3,
         "points": lane1},
        {"id": 5, "name": "1번통로 ↔", "mode": "entry", "direction": "right", "bidirectional": True,
         "min_people": 2, "window_sec": 1.3, "points": lane1},
        {"id": 6, "name": "2번통로 ↔", "mode": "entry", "direction": "right", "bidirectional": True,
         "min_people": 2, "window_sec": 1.3, "points": lane2},
    ]
    passes.append(("5) 연속 입장 박스 (한 방향·양방향)", cfg5, ["entry", "entry", "entry"],
                   {1: (3, 0), 2: (0, 3), 3: (3, 0), 4: (2, 2), 5: (2, 2), 6: (3, 0)}))

    print("\n[구간 점멸 학습 준비]")
    from . import segment_learn as SL

    def ident(f):
        return f

    lamps = SL.analyze(video, 17.5, 20.5, ident, (demo.W, demo.H))
    lamp = lamps[0]
    on = SL.read_frame(video, lamp["on_frame"], ident)
    off = SL.read_frame(video, lamp["off_frame"], ident)
    zone = {"id": 1, "name": "구간학습 경광등", "mode": "color",
            "points": SL.box_points(lamp["bbox"], (demo.W, demo.H))}
    settings, text = SL.blink_settings(lamp)
    zone.update(settings)
    upd, _saved, _sample = SL.learn_lamp(lamp, on, off, zone, (demo.W, demo.H))
    zone.update(upd)
    print(f"  찾은 불빛 {lamp['bbox']}, {text.splitlines()[-1].strip()}")
    cfg6 = base_cfg("config_segment.json")
    demo.apply_preset(cfg6)
    cfg6["zones"] = [zone]
    passes.append(("6) 구간 점멸 학습 (자동 박스·조건·학습)", cfg6, ["color"]))

    from . import geometry as geo
    cfg7 = base_cfg("config_crop.json")
    demo.apply_preset(cfg7)
    crop = [0.30, 0.15, 0.80, 0.85]
    cfg7["zones"] = [dict(z, points=geo.crop_remap(z["points"], None, crop)) for z in cfg7["zones"]]
    cfg7["crop"] = crop
    passes.append(("7) 영상 확대 (게이트 주변 2배, ROI 자동 이동)", cfg7, sorted(demo.EXPECTED)))

    bright_video = os.path.join(home, "bright.mp4")
    box = make_bright_video(bright_video)
    cfg8 = base_cfg("config_bright.json")
    cfg8["zones"] = [{"id": 1, "name": "전구 흰색", "mode": "bright", "points": box, "bright_thr": 200,
                      "bright_base_frac": round(9 / (40 * 34), 6), "bright_ratio": 1.5, "bright_add": 3}]
    passes.append(("8) 흰색 면적 (전구 흰 부분이 넓어지면)", cfg8, ["bright"], None, bright_video))

    occ_video = os.path.join(home, "occlude.mp4")
    obox = make_occlude_video(occ_video)
    cfg9 = base_cfg("config_occlude.json")
    cfg9["zones"] = [{"id": 1, "name": "전구 흰색(가림예외)", "mode": "bright", "points": obox, "bright_thr": 200,
                      "bright_base_frac": round(9 / (40 * 34), 6), "bright_ratio": 1.5, "bright_add": 3,
                      "occlude_pct": 50}]
    passes.append(("9) 물체 가림 예외 (옷이 ROI 50%+ 덮으면 무시, 전구만 경보)", cfg9, ["bright"], None, occ_video))

    result = 0
    for title, cfg, expected, *extra in passes:
        print(f"\n[{title}]")
        evs = _run(cfg, extra[1] if len(extra) > 1 else video)
        extra = [x for x in extra[:1] if x]
        got = sorted(e["name"] if e["type"] == "combo" else e["type"] for e in evs)
        ok = got == sorted(expected)
        if extra and ok:
            counts = _LAST_COUNTS.get("entry", {})
            want = {rid: {"in": i, "out": o} for rid, (i, o) in extra[0].items()}
            if counts != want:
                print(f"  입장 인원 기대 {want}, 실제 {counts}")
                ok = False
        if ok:
            print(f"  → 통과 ✅ (기대한 경보 {len(expected)}개, 오경보 없음)")
        else:
            print(f"  → 확인 필요 ❌  기대 {sorted(expected)}, 실제 {got}")
            result = 1

    print("\n결과:", "통과 ✅" if result == 0 else "확인 필요 ❌")
    print("결과 폴더:", home)
    if not keep and result == 0:
        shutil.rmtree(home, ignore_errors=True)
    return result
