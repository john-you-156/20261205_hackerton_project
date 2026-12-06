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

    def _open(self):
        if self.mode == "file":
            target = str(self.cfg.get("file", "")).strip()
            if not target:
                return None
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

    def _loop_file(self):
        next_t = time.time()
        count = 0
        t_fps = time.time()
        while self._running:
            if self._seek_req is not None:
                sec, self._seek_req = self._seek_req, None
                self._seek_to_frame(sec * self.file_fps)
                self.ended = False
                ok, frame = self.cap.read()
                if ok and frame is not None:
                    self._publish(frame)  # 일시정지 중에도 이동한 장면을 보여 줌
                    self.pos_frame += 1
                next_t = time.time()
                continue
            if self.paused or self.ended:
                self.status = "재생 끝" if self.ended else "일시정지"
                time.sleep(0.03)
                next_t = time.time()
                continue
            if self.loop_mode == "ab" and self._ab_valid() and self.position >= self.ab[1]:
                self._seek_to_frame(self.ab[0] * self.file_fps)
            skip = int(round(self.speed)) - 1 if self.speed > 1 else 0
            for _ in range(skip):
                if self.cap.grab():
                    self.pos_frame += 1
            ok, frame = self.cap.read()
            if not ok or frame is None:
                if self.loop_mode == "ab" and self._ab_valid():
                    self._seek_to_frame(self.ab[0] * self.file_fps)
                elif self.loop_mode == "all":
                    self._seek_to_frame(0)
                else:
                    self.ended = True
                    continue
                ok, frame = self.cap.read()
                if not ok or frame is None:
                    self.status = "영상을 읽을 수 없음"
                    time.sleep(0.2)
                    continue
            self.pos_frame += 1
            now = self._publish(frame)
            self.status = f"재생 중 {self.speed:g}x" if self.speed != 1 else "재생 중"
            count += 1
            if now - t_fps >= 1.0:
                self.fps = count / (now - t_fps)
                count = 0
                t_fps = now
            period = 1.0 / (self.file_fps * min(1.0, self.speed))
            next_t += period
            delay = next_t - time.time()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.time()
