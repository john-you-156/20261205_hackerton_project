"""화면 없이 감지 엔진을 점검한다:  python main.py --selftest [영상파일]

영상을 지정하지 않으면 합성 개찰구 영상을 만들어 꼬리물기·역방향·금지구역 경보가
정확히 한 번씩 나는지 확인한다(카메라 없이 L540 에서 설치 확인용).
"""
import os
import queue
import shutil
import tempfile
import time

import cv2


def run_selftest(video=None, keep=False):
    home = tempfile.mkdtemp(prefix="gateguard_selftest_")
    os.environ["GATEGUARD_HOME"] = home
    from . import demo
    from .config import Config
    from .pipeline import Monitor

    use_demo = video is None
    if use_demo:
        video = os.path.join(home, "demo_gate.mp4")
        print("합성 시연 영상 생성:", video)
        demo.make_demo_video(video)

    cfg = Config(os.path.join(home, "config.json"))
    cfg["notify"]["telegram_enabled"] = False
    cfg["notify"]["ntfy_enabled"] = False
    cfg["alarm"]["enabled"] = False
    if use_demo:
        demo.apply_preset(cfg)

    ui_q = queue.Queue()
    mon = Monitor(cfg, ui_queue=ui_q, enable_sound=False)
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    fake = {"t": time.time()}
    t_start = fake["t"]
    mon.clock = lambda: fake["t"]
    mon.arm(True)
    n = 0
    t0 = time.time()
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        fake["t"] += 1.0 / fps
        mon._process(frame)
        n += 1
    elapsed = time.time() - t0
    # 남은 녹화 마무리
    for _ in range(int(fps * (mon.recorder.post_sec + 1))):
        fake["t"] += 1.0 / fps
        mon.recorder.push(frame, fake["t"])
    time.sleep(1.5)

    events = []
    while not ui_q.empty():
        item = ui_q.get()
        if item[0] == "event":
            events.append(item[1])
    print(f"\n처리 프레임 {n}개, {elapsed:.1f}초 → 처리 속도 {n / max(elapsed, 1e-6):.1f} fps")
    for ev in events:
        rel = ev["t"] - t_start
        print(f"  [{rel:5.1f}s] {ev['kind']:<22} {ev['name']:<10} {ev.get('detail', '')}")
    for rule in mon.rules.line_rules:
        print(f"  {rule.name}: A→B {rule.counts['AtoB']}회, B→A {rule.counts['BtoA']}회")
    clips = [e["clip"] for e in events if e.get("clip")]
    saved = [c for c in clips if os.path.exists(c)]
    print(f"  스냅샷 {sum(1 for e in events if e.get('snapshot'))}개, 녹화 {len(saved)}/{len(clips)}개 저장")

    result = 0
    if use_demo:
        got = [e["type"] for e in events]
        if sorted(got) == sorted(demo.EXPECTED):
            print("\n결과: 통과 ✅ (꼬리물기·역방향·금지구역 각 1회, 오경보 없음)")
        else:
            print(f"\n결과: 확인 필요 ❌  기대 {demo.EXPECTED}, 실제 {got}")
            result = 1
    print("결과 폴더:", home)
    if not keep and result == 0:
        shutil.rmtree(home, ignore_errors=True)
    return result
