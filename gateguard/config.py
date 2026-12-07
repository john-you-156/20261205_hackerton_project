"""설정 파일(config.json) 읽기/쓰기."""
import copy
import json
import os
import threading

from .paths import base_dir

CONFIG_VERSION = 2

DEFAULTS = {
    "config_version": CONFIG_VERSION,
    "source": {
        # usb  : CCTV 모니터 화면을 USB 카메라로 촬영
        # hdmi : CCTV 모니터 출력을 분배기 → HDMI 캡처보드로 입력
        # file : 영상 파일 / RTSP URL (시연·테스트)
        "mode": "usb",
        "device": 0,
        "width": 1280,
        "height": 720,
        "fourcc": "MJPG",
        "file": "",
        "loop": True,
    },
    # 4점 원근 보정(정규화 좌표, 원본 프레임 기준). None 이면 보정 없음
    "calib": None,
    # 영상 확대 구역 [x1, y1, x2, y2] (보정된 화면 기준 비율). None = 전체 화면. 이 구역만 키워서 감시·녹화
    "crop": None,
    # 화면·조작 설정 (Ctrl 정밀 이동 속도: 75 / 50 / 25 %)
    "ui": {
        "ctrl_slow_pct": 50,
    },
    "work_width": 960,
    # ROI 박스: {"id": 1, "name": "빨간불 1", "points": [[x, y] x4], "mode": "color",
    #            "learn": {"on": [켜짐 예시(색 범위+형태)...], "off": "정상 화면 png 파일명"}}
    # mode "color" = 빨간불(경고등) 색상 감지, "motion" = 움직임(침입) 감지,
    #      "entry" = 연속 입장 박스 {"direction": "right|left|down|up", "min_people": 2, "window_sec": 1.3,
    #                               "split_merged": true(붙어서 한 덩어리로 보이면 2명으로)}
    "zones": [],
    "lines": [],
    # 통과선(A-B, 꼬리물기)은 사용자 요청으로 꺼 둠. 다시 쓰려면 true
    "features": {"lines": False},
    # 경보 조건: "each" = ROI 마다 따로 경보, "rules" = 아래 조합 규칙(AND/OR)으로만 경보 (gateguard/combine.py)
    "alarm_logic": {"mode": "each", "rules": []},  # {"id": 1, "name": "통과선 1", "p1": [x, y], "p2": [x, y], "allowed": "both"}
    "detect": {
        "sensitivity": 55,        # 1~100, 높을수록 작은 변화도 움직임으로 봄
        "zone_occupancy": 0.12,   # 금지구역 면적 중 움직임 비율 기준
        "zone_hold_sec": 0.4,     # 기준 이상이 이 시간 이상 지속되면 경보
        "line_occupancy": 0.22,   # 통과선 띠 면적 중 움직임 비율 기준
        "tailgate_sec": 1.3,      # 같은 방향 연속 통과 간격이 이보다 짧으면 꼬리물기(새 연속 입장 박스의 기본값)
        "entry_min_blob": 0.03,   # 연속 입장 박스: 박스 면적 중 이 비율보다 작은 움직임은 사람으로 안 봄
        "gap_merge_sec": 0.25,    # 이보다 짧은 끊김은 한 사람으로 봄
        "cooldown_sec": 8,        # 같은 ROI·같은 유형 재경보 대기
        "warmup_sec": 3,          # 시작 직후 배경 학습 시간
        "use_ai": False,          # models/yolov8n.onnx 로 사람 여부 2차 확인
        "ai_conf": 0.35,
        "signal_lost_sec": 10,    # 영상 끊김 알림 기준
    },
    "color": {
        "target_hsv": [0, 210, 230],  # 기본 감지 색(빨강). 화면에서 '색상 추출'로 현장 색으로 바꿈
        "h_tol": 12,                  # 색상(H) 허용 범위 ±
        "s_tol": 90,                  # 채도 허용(목표보다 이만큼 낮아도 인정)
        "v_tol": 90,                  # 밝기 허용(목표보다 이만큼 어두워도 인정)
        "min_pixels": 15,             # (학습 안 된 박스) 지정 색 픽셀이 이 이상이면 '불 켜짐'
        "match_score": 0.45,          # (학습된 박스) 학습한 불빛과 닮은 정도가 이 이상이면 '불 켜짐'
        "hold_sec": 0.2,              # 이 시간 이상 켜져 있으면 경보
        "ignore_initial": True,       # 감시 시작 때 이미 켜져 있던 불은 무시(새로 켜질 때만 경보)
        "occlude_pct": 50,            # 옷·신체 등 다른 물체가 ROI 의 이 비율(%) 이상 덮으면 오탐 방지 예외 처리(0=끔)
    },
    "record": {
        "pre_sec": 10,          # 이벤트 전 저장(초) — 메모리에 항상 보관
        "post_sec": 10,         # 이벤트 후 저장(초)
        "fps": 12,              # 이벤트 영상 fps
        "auto_play": True,      # 적발 즉시 이벤트 영상 재생 창 띄우기
        "dir": "",              # 녹화 폴더(비우면 프로그램 폴더\records). 외장 SSD 등으로 변경 가능
        "continuous": True,     # 감시 중 상시 녹화(5분 단위 파일)
        "cont_fps": 8,
        "segment_min": 5,
        "cont_cap_gb": 10,      # 상시 녹화 최대 용량 → 넘으면 오래된 것부터 삭제
        "event_cap_gb": 3,      # 이벤트 영상·사진 최대 용량 → 넘으면 오래된 것부터 삭제
        "min_free_gb": 5,       # 디스크 여유가 이보다 적으면 상시 녹화부터 삭제
    },
    "alarm": {
        "enabled": True,
        "duration_sec": 6,
        "tts": True,
        "sound_file": "assets/alarm.wav",
    },
    "notify": {
        "station_name": "OO역 개찰구",
        "telegram_enabled": False,
        "telegram_token": "",
        "telegram_chat_id": "",          # 여러 명이면 쉼표로 구분
        "telegram_chat_names": {},       # 채팅 ID → 이름 (표시용)
        "ntfy_enabled": False,
        "ntfy_server": "https://ntfy.sh",
        "ntfy_topic": "",
        "send_photo": True,
        "send_video": True,
        "mask_faces": True,              # 텔레그램 전송 사진·영상만 얼굴 자동 마스킹 (PC 원본 유지)
        "notify_signal_lost": True,
        "notify_arm": False,             # 감시 시작·중지도 알림
    },
}


def _merge(base, override):
    out = copy.deepcopy(base)
    if not isinstance(override, dict):
        return out
    for key, val in override.items():
        if key in out and isinstance(out[key], dict) and isinstance(val, dict):
            out[key] = _merge(out[key], val)
        else:
            out[key] = copy.deepcopy(val)
    return out


class Config:
    def __init__(self, path=None):
        self.path = path or os.path.join(base_dir(), "config.json")
        self._lock = threading.RLock()
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self):
        with self._lock:
            if os.path.exists(self.path):
                try:
                    with open(self.path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    self.data = _merge(DEFAULTS, loaded)
                    self._migrate(loaded.get("config_version", 1) if isinstance(loaded, dict) else 1)
                except (OSError, ValueError):
                    self.data = copy.deepcopy(DEFAULTS)
        return self

    def _migrate(self, version):
        if version < 2:
            # v2: 이벤트 영상 앞뒤 5초 → 10초, 비율 판정 → 픽셀/학습 판정
            self.data["record"]["pre_sec"] = max(10, self.data["record"].get("pre_sec", 10))
            self.data["record"]["post_sec"] = max(10, self.data["record"].get("post_sec", 10))
            self.data.get("color", {}).pop("ratio", None)
        self.data["config_version"] = CONFIG_VERSION

    def save(self):
        with self._lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)

    def snapshot(self):
        with self._lock:
            return copy.deepcopy(self.data)

    def __getitem__(self, key):
        return self.data[key]

    def __setitem__(self, key, value):
        with self._lock:
            self.data[key] = value

    def next_id(self, kind):
        items = self.data.get(kind, [])
        return (max((it.get("id", 0) for it in items), default=0)) + 1
