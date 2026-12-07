"""텔레그램 전송용 사진·영상 사람 얼굴 자동 마스킹.

- 1순위: OpenCV 내장 YuNet (cv2.FaceDetectorYN + models/face_detection_yunet_2023mar.onnx, 약 230KB)
  CCTV 각도·작은 얼굴·약간 옆모습에도 강하고 CPU 에서 장당 약 9ms 로 빠르다.
- 2순위(자동 대체): 모델 파일이 없으면 OpenCV 기본 Haar Cascade 사용.
- PC 녹화 폴더의 원본 파일은 절대 수정하지 않고, 전송용 임시 파일만 만들어 반환한다.
"""
import os
import shutil
import tempfile
import threading
import time

import cv2
import numpy as np

from .paths import ascii_work_dir, is_ascii, resource

MODEL_NAME = "face_detection_yunet_2023mar.onnx"


def _ascii_copy(src_path, name):
    """OpenCV C++ 로더가 한글 경로를 못 읽는 경우를 대비해 ASCII 임시 경로로 복사."""
    if is_ascii(src_path):
        return src_path
    dst = os.path.join(ascii_work_dir(tempfile.gettempdir()), name)
    if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src_path):
        shutil.copy2(src_path, dst)
    return dst


class FaceMasker:
    """스레드 안전한 얼굴 감지·모자이크 처리기."""

    def __init__(self, score_thr=0.52):
        self.score_thr = float(score_thr)
        self._lock = threading.Lock()
        self._loaded = False
        self._yunet = None
        self._haar = None
        self.backend = "none"

    def _ensure(self):
        if self._loaded:
            return
        self._loaded = True
        model_path = resource("models", MODEL_NAME)
        if hasattr(cv2, "FaceDetectorYN") and os.path.exists(model_path):
            try:
                safe = _ascii_copy(model_path, MODEL_NAME)
                self._yunet = cv2.FaceDetectorYN.create(safe, "", (320, 320), self.score_thr, 0.3, 50)
                self.backend = "yunet"
                return
            except Exception:  # noqa: BLE001 - 로드 실패 시 Haar 로 자동 대체
                self._yunet = None
        try:
            haar_xml = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
            if os.path.exists(haar_xml):
                safe = _ascii_copy(haar_xml, "gg_haar_face.xml")
                c = cv2.CascadeClassifier(safe)
                if not c.empty():
                    self._haar = c
                    self.backend = "haar"
        except Exception:  # noqa: BLE001
            self._haar = None

    def backend_label(self):
        with self._lock:
            self._ensure()
            return {"yunet": "YuNet AI", "haar": "Haar 기본"}.get(self.backend, "사용 불가")

    def detect(self, frame, max_w=540):
        """frame(BGR)에서 얼굴 박스 [(x, y, w, h), ...] 반환."""
        if frame is None or frame.size == 0:
            return []
        fh, fw = frame.shape[:2]
        scale = min(1.0, float(max_w) / max(1, fw))
        sw, sh = max(32, int(round(fw * scale))), max(32, int(round(fh * scale)))
        small = cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA) if scale < 0.99 else frame
        inv = 1.0 / scale
        with self._lock:
            self._ensure()
            boxes = []
            if self._yunet is not None:
                try:
                    self._yunet.setInputSize((sw, sh))
                    _ok, faces = self._yunet.detect(small)
                    if faces is not None:
                        for f in faces:
                            x, y, w, h = float(f[0]) * inv, float(f[1]) * inv, float(f[2]) * inv, float(f[3]) * inv
                            if w >= 6 and h >= 6:
                                boxes.append((int(round(x)), int(round(y)), int(round(w)), int(round(h))))
                except cv2.error:
                    pass
                return boxes
            if self._haar is not None:
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                found = self._haar.detectMultiScale(gray, scaleFactor=1.18, minNeighbors=4, minSize=(16, 16))
                for (x, y, w, h) in found:
                    boxes.append((int(round(x * inv)), int(round(y * inv)),
                                  int(round(w * inv)), int(round(h * inv))))
            return boxes

    @staticmethod
    def apply_boxes(frame, boxes, pad=0.18):
        """얼굴 영역만 타원형 모자이크+블러 처리한 복사본 반환(원본 미변경)."""
        out = frame.copy()
        if not boxes:
            return out
        fh, fw = out.shape[:2]
        for (x, y, w, h) in boxes:
            px, py = int(round(w * pad)), int(round(h * pad))
            x1, y1 = max(0, x - px), max(0, y - py)
            x2, y2 = min(fw, x + w + px), min(fh, y + h + py)
            rw, rh = x2 - x1, y2 - y1
            if rw < 4 or rh < 4:
                continue
            roi = out[y1:y2, x1:x2]
            # 픽셀 모자이크(6~10칸) + 부드러운 블러 → 작아도/커도 깔끔하게 비식별화
            cells_x = max(4, min(10, rw // 6))
            cells_y = max(4, min(10, rh // 6))
            mosaic = cv2.resize(cv2.resize(roi, (cells_x, cells_y), interpolation=cv2.INTER_AREA),
                                (rw, rh), interpolation=cv2.INTER_NEAREST)
            k = max(3, (min(rw, rh) // 6) | 1)
            mosaic = cv2.GaussianBlur(mosaic, (k, k), 0)
            mask = np.zeros((rh, rw), np.uint8)
            cv2.ellipse(mask, (rw // 2, rh // 2), (max(1, rw // 2), max(1, rh // 2)), 0, 0, 360, 255, -1)
            roi[mask > 0] = mosaic[mask > 0]
        return out

    def mask_frame(self, frame):
        boxes = self.detect(frame)
        return self.apply_boxes(frame, boxes), len(boxes)

    def mask_photo_file(self, src_path):
        """사진 파일을 읽어 얼굴 마스킹된 임시 JPG 경로를 반환. 반환: (tmp_path, 얼굴 수)."""
        data = np.fromfile(src_path, dtype=np.uint8)
        frame = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
        if frame is None:
            return None, 0
        masked, n = self.mask_frame(frame)
        ok, buf = cv2.imencode(".jpg", masked, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            return None, 0
        tmp_dir = ascii_work_dir(tempfile.gettempdir())
        tmp = os.path.join(tmp_dir, f"gg_mask_{os.getpid()}_{int(time.time() * 1000)}.jpg")
        with open(tmp, "wb") as f:
            f.write(buf.tobytes())
        return tmp, n

    def mask_video_file(self, src_path, detect_every=3):
        """MP4 영상의 얼굴을 마스킹한 임시 MP4 경로를 반환. 반환: (tmp_path, 감지된 프레임 수).

        detect_every 프레임마다 얼굴을 찾고 사이 프레임은 직전 위치를 살짝 넓혀 유지해
        속도를 3배 높이고 깜빡임을 줄인다.
        """
        from .recorder import finish_writer, open_writer

        read_path = src_path
        tmp_in = None
        if not is_ascii(src_path):
            tmp_dir = ascii_work_dir(tempfile.gettempdir())
            tmp_in = os.path.join(tmp_dir, f"gg_in_{os.getpid()}_{int(time.time() * 1000)}.mp4")
            shutil.copy2(src_path, tmp_in)
            read_path = tmp_in
        try:
            cap = cv2.VideoCapture(read_path)
            if not cap.isOpened():
                return None, 0
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 12.0)
            if not (1.0 <= fps <= 60.0):
                fps = 12.0
            ok, first = cap.read()
            if not ok or first is None:
                cap.release()
                return None, 0
            h, w = first.shape[:2]
            tmp_dir = ascii_work_dir(tempfile.gettempdir())
            out_path = os.path.join(tmp_dir, f"gg_mask_{os.getpid()}_{int(time.time() * 1000)}.mp4")
            writer, work_path, used = open_writer(out_path, fps, (w, h))
            if writer is None:
                cap.release()
                return None, 0
            last_boxes = []
            hold_left = 0  # 잠깐 놓쳐도 2프레임은 마스킹 유지(깜빡임 방지)
            masked_frames = 0
            idx = 0
            frame = first
            while True:
                if idx % max(1, int(detect_every)) == 0:
                    boxes = self.detect(frame)
                    if boxes:
                        last_boxes = boxes
                        hold_left = max(2, int(detect_every) + 1)
                    elif hold_left > 0:
                        hold_left -= 1
                    else:
                        last_boxes = []
                if last_boxes:
                    masked_frames += 1
                    frame = self.apply_boxes(frame, last_boxes, pad=0.22)
                writer.write(frame)
                idx += 1
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                if frame.shape[0] != h or frame.shape[1] != w:
                    frame = cv2.resize(frame, (w, h))
            cap.release()
            if not finish_writer(writer, work_path, out_path, used):
                return None, 0
            return out_path, masked_frames
        finally:
            if tmp_in and os.path.exists(tmp_in):
                try:
                    os.remove(tmp_in)
                except OSError:
                    pass


MASKER = FaceMasker()
