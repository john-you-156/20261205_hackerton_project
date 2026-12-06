"""영상 입력: USB 카메라 / HDMI 캡처보드 / 영상 파일·URL.

HDMI 캡처보드(USB 동글형)는 대부분 UVC 장치로 잡히므로 USB 카메라와 같은 방식으로
열되, 기본 해상도를 1920x1080 MJPG 로 요청한다.
"""
import os
import threading
import time

import cv2

MODE_LABELS = {
    "usb": "USB 카메라 모드",
    "hdmi": "HDMI 캡처 모드",
    "file": "영상 파일/URL 모드",
}


def _backends():
    if os.name == "nt":
        return [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY]
    if hasattr(cv2, "CAP_V4L2"):
        return [cv2.CAP_V4L2, cv2.CAP_ANY]
    return [cv2.CAP_ANY]


def open_device(index, width=0, height=0, fourcc="MJPG"):
    for backend in _backends():
        cap = cv2.VideoCapture(int(index), backend)
        if not cap.isOpened():
            cap.release()
            continue
        if fourcc:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc[:4]))
        if width and height:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except cv2.error:
            pass
        ok = False
        for _ in range(10):
            ok, _frame = cap.read()
            if ok:
                break
            time.sleep(0.05)
        if ok:
            return cap
        cap.release()
    return None


def probe_devices(max_index=6):
    """연결된 카메라/캡처보드 번호와 해상도 목록."""
    found = []
    for idx in range(max_index):
        cap = open_device(idx, fourcc="")
        if cap is None:
            continue
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        found.append((idx, w, h))
        cap.release()
    return found


class VideoSource:
    """별도 스레드에서 계속 읽어 항상 최신 프레임만 넘겨준다(지연 누적 방지).

    영상 파일이면 재생 조작(일시정지, 탐색, 속도, 전체 반복 / 구간(A-B) 반복 / 반복 없음)을 지원한다.
    """

    SPEEDS = (0.5, 1.0, 2.0)
    MAX_OUT_FPS = 30   # 영상 파일은 초당 이만큼만 화면·판정으로 넘김(60fps 파일이면 1장 건너 1장)
    HW_NAMES = {0: "", 1: "하드웨어", 2: "하드웨어(D3D11)", 3: "하드웨어(VAAPI)", 4: "하드웨어(Intel)"}

    def __init__(self, src_cfg):
        self.cfg = dict(src_cfg)
        self.mode = self.cfg.get("mode", "usb")
        target = str(self.cfg.get("file", "")).lower()
        self.is_file = self.mode == "file" and not target.startswith(("rtsp://", "http://", "https://"))
        self.cap = None
        self._lock = threading.Lock()
        self._frame = None
        self._frame_id = 0
        self._frame_t = 0.0
        self._running = False
        self._thread = None
        self.status = "연결 전"
        self.fps = 0.0
        self.size = (0, 0)
        self.last_ok = 0.0
        # 파일 재생 상태
        self.file_fps = 15.0
        self.total_frames = 0
        self.pos_frame = 0
        self.paused = False
        self.ended = False
        self.speed = 1.0
        self.loop_mode = "all" if self.cfg.get("loop", True) else "none"  # all / ab / none
        self.ab = [None, None]
        self._seek_req = None
        self.hw = ""          # 하드웨어 디코딩 사용 중이면 그 이름
        self.play_ratio = 1.0  # 실제 재생 속도 / 원래 속도 (무거운 영상이면 1 보다 작음)

    # ------------------------------------------------------------------ 파일 재생 조작
    @property
    def duration(self):
        return self.total_frames / self.file_fps if self.total_frames else 0.0

    @property
    def position(self):
        return self.pos_frame / self.file_fps if self.file_fps else 0.0

    def seek(self, sec):
        if self.is_file:
            dur = self.duration
            self._seek_req = max(0.0, min(float(sec), dur - 1.0 / self.file_fps if dur else float(sec)))

    def set_paused(self, paused):
        self.paused = bool(paused)
        if not self.paused and self.ended:
            self.ended = False
            self.seek(self.ab[0] if self.loop_mode == "ab" and self.ab[0] is not None else 0.0)

    def set_speed(self, speed):
        self.speed = float(speed)

    def set_loop_mode(self, mode):
        self.loop_mode = mode if mode in ("all", "ab", "none") else "all"

    def set_ab(self, a=None, b=None):
        self.ab = [a, b]
        if a is not None and b is not None and b < a:
            self.ab = [b, a]

    def _ab_valid(self):
        a, b = self.ab
        return a is not None and b is not None and b - a >= 0.2

    # ------------------------------------------------------------------
    def describe(self):
        label = MODE_LABELS.get(self.mode, self.mode)
        if self.mode == "file":
            return f"{label}: {os.path.basename(str(self.cfg.get('file', '')))}"
        return f"{label}: 장치 {self.cfg.get('device', 0)}"

    def _open_file(self, target, hw=True):
        """영상 파일 열기. 가능하면 그래픽 장치(GPU)로 디코딩, 안 되면 보통 방식."""
        self.hw = ""
        accel = getattr(cv2, "CAP_PROP_HW_ACCELERATION", None)
        if hw and accel is not None and self.cfg.get("hw_decode", True):
            try:
                cap = cv2.VideoCapture(target, cv2.CAP_FFMPEG, [accel, cv2.VIDEO_ACCELERATION_ANY])
            except (cv2.error, TypeError):
                cap = None
            if cap is not None and cap.isOpened():
                ok = cap.grab()  # 첫 장이 읽히는지 확인 후 처음으로 되돌림
                if ok:
                    kind = int(cap.get(accel) or 0)
                    self.hw = self.HW_NAMES.get(kind, "하드웨어") if kind else ""
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    return cap
            if cap is not None:
                cap.release()
        cap = cv2.VideoCapture(target)
        return cap if cap.isOpened() else None

    def _open(self):
        if self.mode == "file":
            target = str(self.cfg.get("file", "")).strip()
            if not target:
                return None
            if self.is_file:
                return self._open_file(target)
            cap = cv2.VideoCapture(target)
            return cap if cap.isOpened() else None
        if self.mode == "hdmi":
            w = self.cfg.get("width") or 1920
            h = self.cfg.get("height") or 1080
        else:
            w = self.cfg.get("width") or 1280
            h = self.cfg.get("height") or 720
        return open_device(self.cfg.get("device", 0), w, h, self.cfg.get("fourcc", "MJPG"))

    def start(self):
        self.cap = self._open()
        if self.cap is None:
            self.status = "영상 소스를 열 수 없음"
            return False
        self.size = (
            int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        )
        if self.is_file:
            fps = self.cap.get(cv2.CAP_PROP_FPS) or 0.0
            self.file_fps = fps if 1 < fps <= 120 else 15.0
            self.total_frames = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self.status = "수신 중"
        self.last_ok = time.time()
        self._running = True
        target = self._loop_file if self.is_file else self._loop_live
        self._thread = threading.Thread(target=target, name="capture", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
        if self.cap is not None:
            self.cap.release()
            self.cap = None

    def read_latest(self):
        with self._lock:
            return self._frame, self._frame_id, self._frame_t

    def _publish(self, frame):
        now = time.time()
        with self._lock:
            self._frame = frame
            self._frame_id += 1
            self._frame_t = now
        self.last_ok = now
        self.size = (frame.shape[1], frame.shape[0])
        return now

    # ------------------------------------------------------------------ 카메라 / 캡처보드 / RTSP
    def _loop_live(self):
        fails = 0
        count = 0
        t_fps = time.time()
        while self._running:
            if self.cap is None:
                time.sleep(1.0)
                self.cap = self._open()
                if self.cap is None:
                    self.status = "재연결 시도 중"
                    continue
                self.status = "수신 중"
            ok, frame = self.cap.read()
            if not ok or frame is None:
                fails += 1
                self.status = "영상 신호 없음"
                if fails > 30:
                    self.cap.release()
                    self.cap = None
                    fails = 0
                time.sleep(0.05)
                continue
            fails = 0
            now = self._publish(frame)
            self.status = "수신 중"
            count += 1
            if now - t_fps >= 1.0:
                self.fps = count / (now - t_fps)
                count = 0
                t_fps = now

    # ------------------------------------------------------------------ 영상 파일
    def _seek_to_frame(self, idx):
        idx = max(0, int(idx))
        if self.total_frames:
            idx = min(idx, self.total_frames - 1)
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        self.pos_frame = idx

    def _restart_clock(self, shown):
        """지금 보이는 장면(shown 번째 프레임)부터 실제 시간에 맞춰 재생(이동·반복·속도 변경 때마다)."""
        self._t0 = time.time()
        self._f0 = shown
        self._shown = shown
        self._rate_used = self.file_fps * self.speed
        self._rt, self._rf = self._t0, 0.0  # 실제 재생 속도 측정도 새로

    def _wrap(self):
        """끝에 도달: 반복 설정에 따라 처음/A 지점으로, 아니면 재생 끝."""
        if self.loop_mode == "ab" and self._ab_valid():
            self._seek_to_frame(self.ab[0] * self.file_fps)
        elif self.loop_mode == "all":
            self._seek_to_frame(0)
        else:
            self.ended = True
            return False
        self._restart_clock(self.pos_frame - 1)
        return True

    def _reopen_software(self):
        """하드웨어 디코딩이 중간에 실패하면 보통 방식으로 다시 열어 같은 위치부터."""
        pos = self.pos_frame
        self.cap.release()
        self.cap = self._open_file(str(self.cfg.get("file", "")).strip(), hw=False)
        if self.cap is None:
            return False
        self._seek_to_frame(pos)
        return True

    def _loop_file(self):
        """실제 시간에 맞춰 재생한다.

        무거운 영상(고해상도·60fps)은 디코딩이 느려 예전에는 슬로 모션처럼 재생됐다.
        이제는 '지금 보여야 할 프레임'을 시계로 계산해, 그 사이 프레임은 색 변환 없이 건너뛰고(grab)
        보여 줄 프레임만 꺼낸다(retrieve). 판정·화면은 초당 MAX_OUT_FPS 장이면 충분하다.
        """
        count = 0
        t_fps = time.time()
        self._restart_clock(self.pos_frame - 1)
        while self._running:
            if self.cap is None:  # 다시 열기에 실패한 경우
                self.status = "영상 파일을 다시 여는 중"
                time.sleep(1.0)
                self.cap = self._open()
                if self.cap is not None:
                    self._seek_to_frame(self.pos_frame)
                    self._restart_clock(self.pos_frame - 1)
                continue
            if self._seek_req is not None:
                sec, self._seek_req = self._seek_req, None
                self._seek_to_frame(sec * self.file_fps)
                self.ended = False
                ok, frame = self.cap.read()
                if ok and frame is not None:
                    self._publish(frame)  # 일시정지 중에도 이동한 장면을 보여 줌
                    self.pos_frame += 1
                self._restart_clock(self.pos_frame - 1)
                continue
            if self.paused or self.ended:
                self.status = "재생 끝" if self.ended else "일시정지"
                time.sleep(0.03)
                self._restart_clock(self.pos_frame - 1)
                continue
            if self.loop_mode == "ab" and self._ab_valid() and self.position >= self.ab[1]:
                self._seek_to_frame(self.ab[0] * self.file_fps)
                self._restart_clock(self.pos_frame - 1)
            rate = self.file_fps * self.speed
            if rate != self._rate_used:  # 속도를 바꾸면 지금 장면부터 새 속도로
                self._restart_clock(self._shown)
            step = max(1, int(round(rate / self.MAX_OUT_FPS)))
            now = time.time()
            due = self._f0 + (now - self._t0) * rate  # 지금 보여야 할 프레임
            if due < self._shown + step:
                time.sleep(min(0.05, max(0.001, (self._shown + step - due) / rate)))
                continue
            advance = int(due) - self._shown
            if advance > rate * 2:  # 2초 넘게 밀림 = 이 PC 로는 실시간이 안 됨 → 시계를 다시 맞춤
                advance = step
                self._t0, self._f0 = time.time(), self._shown
            if self.loop_mode == "ab" and self._ab_valid():  # 구간 끝(B)을 넘어 건너뛰지 않게
                advance = max(1, min(advance, int(self.ab[1] * self.file_fps) - self._shown))
            ok = True
            for _ in range(advance):
                ok = self.cap.grab()
                if not ok:
                    break
                self.pos_frame += 1
            frame = None
            if ok:
                ok, frame = self.cap.retrieve()
            if not ok or frame is None:
                near_end = self.total_frames and self.pos_frame >= self.total_frames - 2
                if self.hw and not near_end and self._reopen_software():
                    self.status = "하드웨어 디코딩 실패 → 보통 방식으로 재생"
                    self._restart_clock(self.pos_frame - 1)
                    continue
                if not self._wrap():
                    continue
                ok, frame = self.cap.read()
                if not ok or frame is None:
                    self.status = "영상을 읽을 수 없음"
                    time.sleep(0.2)
                    continue
                self.pos_frame += 1
                self._restart_clock(self.pos_frame - 1)
            else:
                self._shown += advance
            now = self._publish(frame)
            self._rf += advance
            count += 1
            if now - t_fps >= 1.0:
                self.fps = count / (now - t_fps)
                count = 0
                t_fps = now
            if now - self._rt >= 2.0:
                self.play_ratio = self._rf / (now - self._rt) / rate if rate else 1.0
                self._rt, self._rf = now, 0.0
            state = f"재생 중 {self.speed:g}x" if self.speed != 1 else "재생 중"
            if self.play_ratio < 0.9:
                state += f" (영상이 무거워 {self.play_ratio:.1f}배 속도)"
            self.status = state + (f" · {self.hw}" if self.hw else "")
