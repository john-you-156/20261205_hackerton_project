# models

(선택) AI 사람 확인 기능을 쓰려면 이 폴더에 `yolov8n.onnx` 를 넣으세요.

만드는 법 (인터넷 되는 PC에서 한 번만):

```
pip install ultralytics
python tools/export_yolo_onnx.py
```

모델이 없어도 앱은 움직임 기반 감지로 정상 동작합니다.
