"""(선택) AI 사람 확인용 YOLOv8n ONNX 모델 만들기.

인터넷이 되는 PC에서 한 번만 실행하면 models/yolov8n.onnx (약 12MB)가 생긴다.
L540 이 아닌 다른 PC(예: 개발 노트북)에서 만들어 복사해도 된다.

    pip install ultralytics
    python tools/export_yolo_onnx.py

참고: YOLOv8(ultralytics)은 AGPL-3.0 라이선스다. 해커톤·연구용은 문제없지만
상용 배포 시에는 라이선스 조건을 확인할 것.
"""
import os
import shutil

from ultralytics import YOLO

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "models", "yolov8n.onnx")


def main():
    model = YOLO("yolov8n.pt")
    exported = model.export(format="onnx", imgsz=320, opset=12, simplify=False, dynamic=False)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    shutil.move(str(exported), OUT)
    print("완료:", OUT)


if __name__ == "__main__":
    main()
