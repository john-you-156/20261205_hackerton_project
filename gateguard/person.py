"""(선택) AI 사람 확인 — YOLOv8n ONNX 를 OpenCV DNN 으로 CPU 실행.

움직임으로 1차 감지된 순간에만 돌리므로 L540 같은 저사양 CPU 에서도 부담이 작다.
모델 파일: models/yolov8n.onnx  (tools/export_yolo_onnx.py 로 생성)
"""
import os

import cv2
import numpy as np

from .paths import resource


class PersonDetector:
    def __init__(self, model_path=None, input_size=320, conf=0.35):
        self.model_path = model_path or resource("models", "yolov8n.onnx")
        self.input_size = input_size
        self.conf = conf
        self.net = None
        self.error = ""
        if not os.path.exists(self.model_path):
            self.error = "모델 파일 없음 (models/yolov8n.onnx)"
            return
        try:
            self.net = cv2.dnn.readNetFromONNX(self.model_path)
            self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
            self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        except cv2.error as exc:  # pragma: no cover - 환경 의존
            self.net = None
            self.error = f"모델 로드 실패: {exc}"

    @property
    def available(self):
        return self.net is not None

    def detect(self, frame):
        """반환: [(x, y, w, h, conf), ...] 사람(class 0) 박스, 원본 프레임 좌표."""
        if self.net is None:
            return []
        h, w = frame.shape[:2]
        sz = self.input_size
        blob = cv2.dnn.blobFromImage(frame, 1 / 255.0, (sz, sz), swapRB=True, crop=False)
        self.net.setInput(blob)
        out = self.net.forward()
        out = np.squeeze(out)
        if out.ndim != 2:
            return []
        if out.shape[0] < out.shape[1]:  # YOLOv8: (84, N) → (N, 84)
            out = out.T
            scores = out[:, 4:]
            person = scores[:, 0]
            best = scores.max(axis=1)
        else:  # YOLOv5: (N, 85) obj + cls
            person = out[:, 4] * out[:, 5]
            best = out[:, 4] * out[:, 5:].max(axis=1)
        keep = (person >= self.conf) & (person >= best - 1e-6)
        if not np.any(keep):
            return []
        boxes_c = out[keep, :4]
        confs = person[keep]
        sx, sy = w / sz, h / sz
        boxes = []
        for cx, cy, bw, bh in boxes_c:
            boxes.append([int((cx - bw / 2) * sx), int((cy - bh / 2) * sy), int(bw * sx), int(bh * sy)])
        idx = cv2.dnn.NMSBoxes(boxes, confs.astype(float).tolist(), self.conf, 0.45)
        idx = np.array(idx).reshape(-1) if len(idx) else []
        return [(*boxes[i], float(confs[i])) for i in idx]

    @staticmethod
    def overlaps(boxes, mask, min_ratio=0.1):
        """사람 박스 중 금지구역 마스크와 일정 비율 이상 겹치는 것이 있는지."""
        mh, mw = mask.shape[:2]
        for x, y, bw, bh, _c in boxes:
            x1, y1 = max(0, x), max(0, y)
            x2, y2 = min(mw, x + bw), min(mh, y + bh)
            if x2 <= x1 or y2 <= y1:
                continue
            inter = float(np.count_nonzero(mask[y1:y2, x1:x2]))
            if inter / max(1.0, bw * bh) >= min_ratio:
                return True
        return False
