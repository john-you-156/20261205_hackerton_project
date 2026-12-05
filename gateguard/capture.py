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
    """별도 스레드에서 계속 읽어 항상 최신 프레임만 넘겨준다(지연 누적 방지)."""

    def __init__(self, src_cfg):
        self.cfg = dict(src_cfg)
        self.mode = self.cfg.get("mode", "usb")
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
        self.status = "수신 중"
        self.last_ok = time.time()
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="capture", daemon=True)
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

    # ------------------------------------------------------------------
    def _loop(self):
        is_file = self.mode == "file" and not str(self.cfg.get("file", "")).lower().startswith(
            ("rtsp://", "http://", "https://")
        )
        file_fps = 0.0
        if is_file and self.cap is not None:
            file_fps = self.cap.get(cv2.CAP_PROP_FPS) or 0.0
            if file_fps <= 1 or file_fps > 120:
                file_fps = 15.0
        period = 1.0 / file_fps if is_file else 0.0
        next_t = time.time()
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
                if is_file and self.cfg.get("loop", True):
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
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
            now = time.time()
            with self._lock:
                self._frame = frame
                self._frame_id += 1
                self._frame_t = now
            self.last_ok = now
            self.status = "수신 중"
            self.size = (frame.shape[1], frame.shape[0])
            count += 1
            if now - t_fps >= 1.0:
                self.fps = count / (now - t_fps)
                count = 0
                t_fps = now
            if period:
                next_t += period
                delay = next_t - time.time()
                if delay > 0:
                    time.sleep(delay)
                else:
                    next_t = time.time()
