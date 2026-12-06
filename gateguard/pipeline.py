"""감시 파이프라인: 영상 → 보정 → 움직임 → 판정 → 경보·스냅샷·녹화·전송."""
import os
import queue
import threading
import time

import cv2
import numpy as np

from . import geometry as geo
from .alarm import AlarmPlayer
from .capture import VideoSource
from .combine import RuleCombiner
from .detector import EVENT_KINDS, MotionDetector, RuleEngine
from .eventlog import EventLog
from .notifier import Notifier
from .overlay import draw_calibration, draw_rois, draw_status
from .person import PersonDetector
from .recorder import ClipRecorder, ContinuousRecorder, StorageJanitor, records_root, save_jpg, sub_dir

SPOKEN = {
    "color": "빨간불 경고등",
    "bright": "경광등 흰색 면적",
    "zone": "금지구역 침입",
    "tailgate": "꼬리물기",
    "reverse": "역방향 통과",
    "signal": "영상 신호 끊김",
    "test": "시험 경보",
    "combo": "조합 경보",
    "entry": "연속 입장",
}


class Monitor:
    def __init__(self, config, ui_queue=None, enable_sound=True):
        self.clock = time.time  # 셀프테스트에서 가짜 시계로 교체
        self.config = config
        self.cfg = config.snapshot()
        self.ui_q = ui_queue if ui_queue is not None else queue.Queue()
        self.log = EventLog()
        self.notifier = Notifier(self.cfg["notify"], log=self._log)
        self.alarm = AlarmPlayer(self.cfg["alarm"]) if enable_sound else None
        rec = self.cfg["record"]
        self.recorder = ClipRecorder(rec["pre_sec"], rec["post_sec"], rec["fps"])
        self.continuous = ContinuousRecorder(rec, log=self._log)
        self.janitor = StorageJanitor(lambda: self.cfg["record"], log=self._log,
                                      protect=lambda: (self.continuous.current,))
        self.motion = MotionDetector(self.cfg["detect"]["sensitivity"])
        self.source = None
        self.person = None
        self.ai_status = "사용 안 함"
        self.armed = False
        self.view_raw = False
        self.view_base = False  # 영상 확대 구역 고르는 중: 확대 전 화면(보정만 적용)을 보여 줌
        self._base = (None, None)  # (원본→기준 화면 행렬 또는 None, 기준 화면 크기)
        self.calib_preview = []
        self.rules = None
        self.combiner = RuleCombiner(self.cfg.get("alarm_logic"), self.cfg["detect"]["cooldown_sec"])
        self.zone_masks_work = {}
        self.events = []
        self.fps = 0.0
        self._event_seq = 0
        self._rules_dirty = True
        self._calib_dirty = True
        self._matrix = None
        self._work_size = None
        self._raw_size = None
        self._warm_start = self.clock()
        self._signal_alerted = False
        self._display = None
        self._display_id = 0
        self._clean = None
        self._lock = threading.Lock()
        self._running = False
        self._thread = None
        self._redraw_req = False  # ROI·보정이 바뀌면 새 프레임이 없어도(일시정지 등) 화면을 다시 그림
        self.roi_version = 0      # 화면 정지 중인 UI 가 ROI 변경을 알아채는 용도
        self._init_ai()

    # ------------------------------------------------------------------ 제어
    def _log(self, msg):
        self.log.info(msg)
        self.ui_q.put(("log", msg))

    def set_source(self, src_cfg):
        old = self.source
        if old is not None:
            old.stop()
        src = VideoSource(src_cfg)
        ok = src.start()
        self.source = src
        self._calib_dirty = True
        self._warm_start = self.clock()
        self.motion.reset()
        self._log(f"영상 소스: {src.describe()} → {'연결됨' if ok else src.status}")
        return ok

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="monitor", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=3)
        if self.source:
            self.source.stop()
        self.recorder.flush()
        self.continuous.close()
        self.janitor.stop()
        if self.alarm:
            self.alarm.stop()

    def arm(self, on):
        self.armed = bool(on)
        self._warm_start = self.clock() if on else self._warm_start
        self._signal_alerted = False
        self._log("감시 시작" if on else "감시 중지")
        n = self.cfg["notify"]
        if n.get("notify_arm"):
            station = n.get("station_name", "")
            self.notifier.enqueue("text", f"{'🟢' if on else '⚪'} [{station}] 감시 {'시작' if on else '중지'}",
                                  time.strftime("%Y-%m-%d %H:%M:%S"), tag="arm")

    def reload_settings(self):
        self.cfg = self.config.snapshot()
        self.notifier.update(self.cfg["notify"])
        if self.alarm:
            self.alarm.update(self.cfg["alarm"])
        rec = self.cfg["record"]
        self.recorder.pre_sec = float(rec["pre_sec"])
        self.recorder.post_sec = float(rec["post_sec"])
        self.recorder.fps = max(2.0, float(rec["fps"]))
        self.continuous.configure(rec)
        if self.motion.sensitivity != self.cfg["detect"]["sensitivity"]:
            self.motion.sensitivity = self.cfg["detect"]["sensitivity"]
            self.motion.reset()
            self._warm_start = self.clock()
        self._init_ai()
        self._rules_dirty = True
        self.request_redraw()

    def rois_changed(self):
        self.cfg = self.config.snapshot()
        self._rules_dirty = True
        self.request_redraw()

    def calib_changed(self):
        self.cfg = self.config.snapshot()
        self._calib_dirty = True
        self.request_redraw()

    def request_redraw(self):
        """영상이 멈춰 있어도(일시정지·재생 끝·신호 없음) 마지막 장면에 ROI 를 새로 그리게 한다."""
        self.roi_version += 1
        self._redraw_req = True

    def ack_alarm(self):
        if self.alarm:
            self.alarm.stop()

    @property
    def alarm_active(self):
        return bool(self.alarm and self.alarm.active)

    def _init_ai(self):
        det = self.cfg["detect"]
        if not det.get("use_ai"):
            self.person = None
            self.ai_status = "사용 안 함"
            return
        if self.person is None or not self.person.available:
            self.person = PersonDetector(conf=det.get("ai_conf", 0.35))
        self.person.conf = det.get("ai_conf", 0.35)
        self.ai_status = "사용 중 (YOLOv8n)" if self.person.available else self.person.error

    def get_display(self):
        with self._lock:
            return self._display, self._display_id

    def get_clean(self):
        """ROI·글자를 그리기 전 영상(색상 추출용)."""
        with self._lock:
            return self._clean

    def get_frame_pair(self):
        """화면에 보여줄 영상과 같은 순간의 깨끗한 영상을 함께 (학습은 사용자가 본 그 장면으로)."""
        with self._lock:
            return self._display, self._clean, self._display_id

    def records_root(self):
        return records_root(self.cfg["record"])

    def work_size(self):
        return self._work_size

    def raw_size(self):
        return self._raw_size

    # ------------------------------------------------------------------ 루프
    def _prepare_geometry(self, raw_w, raw_h):
        work_width = int(self.cfg.get("work_width", 960))
        out_width = min(work_width, raw_w)
        calib = self.cfg.get("calib")
        self._matrix = None
        if calib and len(calib) == 4:
            matrix, size = geo.compute_warp(calib, raw_w, raw_h, out_width)
            if matrix is not None:
                self._matrix, self._work_size = matrix, size
        if self._matrix is None:
            self._work_size = geo.scaled_size(raw_w, raw_h, out_width)
        # 기준 화면(보정만 적용) — 영상 확대 구역은 이 화면 위에서 고른다
        self._base = (self._matrix, self._work_size)
        crop = geo.valid_crop(self.cfg.get("crop"))
        if crop is not None:
            wb, hb = self._work_size
            base = self._matrix if self._matrix is not None else np.diag([wb / raw_w, hb / raw_h, 1.0])
            self._matrix, self._work_size = geo.crop_matrix(base, (wb, hb), crop, work_width,
                                                            raw_per_base=raw_w / float(wb))
        self._raw_size = (raw_w, raw_h)
        self._calib_dirty = False
        self._rules_dirty = True
        self.motion.reset()
        self._warm_start = self.clock()

    def _lines(self):
        return self.cfg["lines"] if (self.cfg.get("features") or {}).get("lines") else []

    def _build_rules(self):
        ww, wh = self._work_size
        det_size = (ww // 2, wh // 2)
        self.rules = RuleEngine(self.cfg["zones"], self._lines(), det_size, self.cfg["detect"],
                                work_size=(ww, wh), color_cfg=self.cfg.get("color"))
        self.zone_masks_work = {z["id"]: geo.poly_mask(z["points"], ww, wh) for z in self.cfg["zones"]
                                if len(z["points"]) >= 3 and z.get("mode") == "motion"}
        self.combiner = RuleCombiner(self.cfg.get("alarm_logic"), self.cfg["detect"]["cooldown_sec"])
        self._rules_dirty = False

    REDRAW_IDLE_SEC = 0.25  # 새 프레임이 없을 때 화면(ROI·시각·경보 테두리)을 다시 그리는 간격

    def _loop(self):
        last_id = -1
        frames = 0
        t_fps = time.time()
        t_draw = time.time()
        while self._running:
            src = self.source
            if src is None:
                time.sleep(0.05)
                continue
            frame, fid, _ft = src.read_latest()
            if frame is None or fid == last_id:
                self._check_signal(src)
                now = time.time()
                if frame is not None and (self._redraw_req or now - t_draw >= self.REDRAW_IDLE_SEC):
                    t_draw = now
                    try:
                        self._redraw(frame)
                    except Exception as exc:  # noqa: BLE001 - 다시 그리기 실패로 감시가 멈추지 않게
                        self._log(f"화면 갱신 오류: {exc}")
                time.sleep(0.005)
                continue
            last_id = fid
            t_draw = time.time()
            try:
                self._process(frame)
            except Exception as exc:  # noqa: BLE001 - 한 프레임 오류로 감시가 멈추지 않게
                self._log(f"처리 오류: {exc}")
                time.sleep(0.2)
            frames += 1
            now = time.time()
            if now - t_fps >= 1.0:
                self.fps = frames / (now - t_fps)
                frames = 0
                t_fps = now

    def _check_signal(self, src):
        if not self.armed or self._signal_alerted:
            return
        if getattr(src, "is_file", False) and (src.paused or src.ended):
            return  # 영상 파일을 일부러 멈춘 것은 신호 끊김이 아님
        lost = time.time() - (src.last_ok or self._warm_start)
        if lost >= float(self.cfg["detect"].get("signal_lost_sec", 10)):
            self._signal_alerted = True
            ev = {"type": "signal", "name": src.describe(), "detail": f"{lost:.0f}초 동안 영상 없음 ({src.status})"}
            self._emit(ev, None, time.time())

    def _geometry_for(self, frame):
        raw_h, raw_w = frame.shape[:2]
        if self._calib_dirty or self._raw_size != (raw_w, raw_h):
            self._prepare_geometry(raw_w, raw_h)

    def _show_raw(self, frame):
        """화면 보정 중: 보정 전 원본 화면 + 찍은 점."""
        raw_h, raw_w = frame.shape[:2]
        out_w, out_h = geo.scaled_size(raw_w, raw_h, min(raw_w, int(self.cfg.get("work_width", 960))))
        disp = geo.shrink(frame, (out_w, out_h))
        draw_calibration(disp, self.calib_preview)
        draw_status(disp, "화면 보정: CCTV 화면의 네 모서리를 차례로 클릭", False, self.fps)
        self._publish(disp, None)

    def _show_base(self, frame):
        """영상 확대 구역 고르는 중: 확대 전(보정만 적용한) 화면 + 지금 확대 구역 점선."""
        matrix, (wb, hb) = self._base
        if matrix is not None:
            base = cv2.warpPerspective(frame, matrix, (wb, hb), flags=cv2.INTER_LINEAR)
        else:
            base = geo.shrink(frame, (wb, hb))
        disp = base.copy()
        crop = geo.valid_crop(self.cfg.get("crop"))
        if crop is not None:
            x1, y1, x2, y2 = int(crop[0] * wb), int(crop[1] * hb), int(crop[2] * wb), int(crop[3] * hb)
            for i in range(x1, x2, 12):
                cv2.line(disp, (i, y1), (min(i + 6, x2), y1), (77, 216, 255), 2)
                cv2.line(disp, (i, y2), (min(i + 6, x2), y2), (77, 216, 255), 2)
            for j in range(y1, y2, 12):
                cv2.line(disp, (x1, j), (x1, min(j + 6, y2)), (77, 216, 255), 2)
                cv2.line(disp, (x2, j), (x2, min(j + 6, y2)), (77, 216, 255), 2)
        draw_status(disp, "영상 확대: 크게 볼 구역을 드래그하세요 (점선 = 지금 확대 구역)", False, self.fps)
        self._publish(disp, base)

    def _make_work(self, frame):
        raw_h, raw_w = frame.shape[:2]
        ww, wh = self._work_size
        if self._matrix is not None:
            return cv2.warpPerspective(frame, self._matrix, (ww, wh), flags=cv2.INTER_LINEAR)
        if (raw_w, raw_h) != (ww, wh):
            return geo.shrink(frame, (ww, wh))  # 고해상도면 1/2 씩 먼저 줄여 빠르게
        return frame.copy()

    def _redraw(self, frame):
        """같은 장면을 다시 그리기만 한다(판정·녹화 없음). 일시정지 중 ROI 를 지우거나 그렸을 때 바로 보이게."""
        self._redraw_req = False
        self._geometry_for(frame)
        if self.view_raw:
            self._show_raw(frame)
            return
        if self.view_base:
            self._show_base(frame)
            return
        work = self._make_work(frame)
        if self._rules_dirty or self.rules is None:
            self._build_rules()
        t = self.clock()
        warm = t - self._warm_start >= float(self.cfg["detect"].get("warmup_sec", 3))
        disp = work.copy()
        draw_rois(disp, self.cfg["zones"], self._lines(), self.rules, t, self.cfg.get("color"))
        draw_status(disp, self.cfg["notify"].get("station_name", ""), self.armed, self.fps,
                    "" if warm else "배경 학습 중…", alarm=self.alarm_active, now=t)
        self._publish(disp, work)

    def _process(self, frame):
        t = self.clock()
        self._redraw_req = False
        self._signal_alerted = False
        self._geometry_for(frame)

        if self.view_raw:
            self._show_raw(frame)
            return
        if self.view_base:
            self._show_base(frame)
            return

        ww, wh = self._work_size
        work = self._make_work(frame)

        small = cv2.resize(work, (ww // 2, wh // 2), interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        fg, _ratio, _changed = self.motion.apply(gray)

        if self._rules_dirty or self.rules is None:
            self._build_rules()

        warm = t - self._warm_start >= float(self.cfg["detect"].get("warmup_sec", 3))
        events = self.rules.update(fg, t, work=work) if warm else []
        confirmed = []
        if not self.armed:
            for ev in events:
                if ev["type"] in ("color", "bright"):
                    ev["_rule_obj"].silence(t)
        else:
            for ev in events:
                rule = ev.pop("_rule_obj")
                if ev["type"] in ("color", "entry", "bright"):
                    rule.accept(t)
                elif ev["type"] == "zone":
                    if self.person is not None and self.person.available:
                        boxes = self.person.detect(work)
                        mask = self.zone_masks_work.get(ev["rule_id"])
                        if mask is None or not self.person.overlaps(boxes, mask):
                            rule.reject(t)
                            continue
                        ev["detail"] += f" / AI 사람 확인 {len(boxes)}명"
                    rule.accept(t)
                confirmed.append(ev)
            if self.combiner.active:
                for ev in confirmed:
                    if ev["type"] != "pass":
                        self._log(f"[감지] {ev['name']} {EVENT_KINDS.get(ev['type'], '')} - {ev.get('detail', '')}")
                confirmed = self.combiner.feed(confirmed, t)
            else:
                confirmed = [ev for ev in confirmed if ev["type"] != "pass"]

        disp = work.copy()
        draw_rois(disp, self.cfg["zones"], self._lines(), self.rules, t, self.cfg.get("color"))
        extra = "" if warm else "배경 학습 중…"
        draw_status(disp, self.cfg["notify"].get("station_name", ""), self.armed, self.fps, extra,
                    alarm=self.alarm_active, now=t)
        self.recorder.push(disp, t)  # 이벤트 전 10초 확보용(메모리)
        if self.armed:
            self.continuous.push(disp, t)  # 상시 녹화(파일)
        for ev in confirmed:
            self._emit(ev, disp, t)
        self._publish(disp, work)

    def _publish(self, disp, clean):
        with self._lock:
            self._display = disp
            self._clean = clean
            self._display_id += 1

    # ------------------------------------------------------------------ 이벤트
    def fire_test_event(self):
        """전체 경로(경보·스냅샷·녹화·전송) 점검용 시험 경보."""
        disp, _ = self.get_display()
        ev = {"type": "test", "name": "시험", "detail": "설정 점검용 시험 경보"}
        self._emit(ev, disp.copy() if disp is not None else None, self.clock(), force_clip=True)

    def _emit(self, ev, frame, t, force_clip=False):
        self._event_seq += 1
        lt = time.localtime(t)
        ev["id"] = f"E{time.strftime('%Y%m%d-%H%M%S', lt)}-{self._event_seq:03d}"
        ev["t"] = t
        ev["kind"] = EVENT_KINDS.get(ev["type"], "시험 경보 (테스트)")
        ev.setdefault("rule_id", 0)
        try:
            day_dir = sub_dir(self.cfg["record"], "events", t)
        except OSError:
            day_dir = sub_dir({}, "events", t)
        base = f"{time.strftime('%Y%m%d_%H%M%S', lt)}_{ev['type']}_{ev.get('rule', 'x')}{ev['rule_id']}_{self._event_seq:03d}"
        ev["snapshot"] = ""
        ev["clip"] = ""
        job = None
        if frame is not None:
            snap = os.path.join(day_dir, base + ".jpg")
            if save_jpg(snap, frame):
                ev["snapshot"] = snap
            if self.armed or force_clip:
                clip = os.path.join(day_dir, base + ".mp4")
                job = self.recorder.start_clip(ev["id"], clip, t, on_done=self._clip_done)
                if job is not None:
                    ev["clip"] = clip
                    ev["clip_pre_sec"] = round(job.pre_sec, 2)
        self.events.append(ev)
        del self.events[:-200]
        self.log.write_event(ev)
        self._log(f"[경보] {ev['id']} {ev['kind']} - {ev['name']} ({ev.get('detail', '')})")
        if self.alarm and ev["type"] != "signal":
            self.alarm.trigger(ev["type"], f"무단통과 의심. {ev['name']}, {SPOKEN.get(ev['type'], '')} 감지.")
        station = self.cfg["notify"].get("station_name", "")
        title = f"🚨 [{station}] {SPOKEN.get(ev['type'], '경보')}"
        text = (
            f"유형: {ev['kind']}\n위치: {ev['name']}\n"
            f"시각: {time.strftime('%Y-%m-%d %H:%M:%S', lt)}\n상세: {ev.get('detail', '')}\nID: {ev['id']}"
        )
        if ev["snapshot"]:
            self.notifier.enqueue("photo", title, text, ev["snapshot"], tag=ev["id"])
        elif ev["type"] != "signal" or self.cfg["notify"].get("notify_signal_lost", True):
            self.notifier.enqueue("text", title, text, tag=ev["id"])
        self.ui_q.put(("event", dict(ev), job))

    def _clip_done(self, event_id, path, ok):
        if not ok:
            self._log(f"[녹화] {event_id} 영상 저장 실패")
            return
        self._log(f"[녹화] {event_id} 저장: {path}")
        ev = next((e for e in self.events if e["id"] == event_id), None)
        title = f"🎬 녹화영상 {event_id}"
        text = f"{ev['kind']} / {ev['name']}" if ev else ""
        self.notifier.enqueue("video", title, text, path, tag=event_id)
        self.ui_q.put(("clip", event_id, path))
