"""영상 소스 선택 창 · 설정 창."""
import os
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

from ..capture import probe_devices
from ..colorutil import DEFAULT_RED_HSV, hsv_to_bgr, hsv_to_hex, rgb_to_hsv
import cv2
import numpy as np
from PIL import Image, ImageTk

from .. import geometry as geo
from ..detector import BRIGHT_DEFAULTS, auto_threshold, entry_arrow, white_mask
from .entry_preview import EntryPreview
from ..paths import resource

RESOLUTIONS = ["640x480", "1280x720", "1920x1080"]
DEFAULT_RES = {"usb": "1280x720", "hdmi": "1920x1080"}


class _Modal(tk.Toplevel):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.resizable(False, False)
        self.result = None
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda _e: self.cancel())

    def show(self):
        self.update_idletasks()
        par = self.master
        x = par.winfo_rootx() + max(0, (par.winfo_width() - self.winfo_width()) // 2)
        y = par.winfo_rooty() + max(0, (par.winfo_height() - self.winfo_height()) // 3)
        self.geometry(f"+{x}+{y}")
        self.grab_set()
        self.focus_set()
        self.wait_window(self)
        return self.result

    def cancel(self):
        self.result = None
        self.destroy()


# ---------------------------------------------------------------------- 소스
class SourceDialog(_Modal):
    def __init__(self, parent, src_cfg, on_demo=None):
        super().__init__(parent, "영상 소스 선택")
        self.on_demo = on_demo
        self.mode = tk.StringVar(value=src_cfg.get("mode", "usb"))
        self.device = tk.StringVar(value=str(src_cfg.get("device", 0)))
        res = f"{src_cfg.get('width', 1280)}x{src_cfg.get('height', 720)}"
        self.res = tk.StringVar(value=res)
        self.file = tk.StringVar(value=src_cfg.get("file", ""))
        self.loop = tk.BooleanVar(value=bool(src_cfg.get("loop", True)))
        self.probe_msg = tk.StringVar(value="")

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="CCTV 화면을 어떻게 받아올까요?", font=("", 12, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        options = [
            ("usb", "① USB 카메라 모드", "CCTV 모니터 화면을 USB 카메라로 비춰서 받음 (설치 간단, 화질↓)"),
            ("hdmi", "② HDMI 캡처 모드", "CCTV 모니터 출력을 HDMI 분배기 → 캡처보드로 받음 (화질↑)"),
            ("file", "③ 영상 파일 / URL", "녹화 영상·RTSP 주소로 시험하거나 시연할 때"),
        ]
        r = 1
        for value, title, desc in options:
            ttk.Radiobutton(body, text=title, value=value, variable=self.mode,
                            command=self._mode_changed).grid(row=r, column=0, columnspan=3, sticky="w")
            ttk.Label(body, text="     " + desc, foreground="#555").grid(row=r + 1, column=0, columnspan=3, sticky="w")
            r += 2

        ttk.Separator(body).grid(row=r, column=0, columnspan=3, sticky="ew", pady=8)
        r += 1
        self.dev_frame = ttk.Frame(body)
        self.dev_frame.grid(row=r, column=0, columnspan=3, sticky="ew")
        ttk.Label(self.dev_frame, text="장치 번호").grid(row=0, column=0, sticky="w")
        ttk.Combobox(self.dev_frame, textvariable=self.device, values=[str(i) for i in range(6)], width=5).grid(
            row=0, column=1, sticky="w", padx=6)
        ttk.Button(self.dev_frame, text="장치 검색", command=self._probe).grid(row=0, column=2, padx=4)
        ttk.Label(self.dev_frame, text="해상도").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Combobox(self.dev_frame, textvariable=self.res, values=RESOLUTIONS, width=12).grid(
            row=1, column=1, sticky="w", padx=6, pady=(6, 0))
        ttk.Label(self.dev_frame, textvariable=self.probe_msg, foreground="#0a6").grid(
            row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        r += 1
        self.file_frame = ttk.Frame(body)
        self.file_frame.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(self.file_frame, text="파일/URL").grid(row=0, column=0, sticky="w")
        ttk.Entry(self.file_frame, textvariable=self.file, width=42).grid(row=0, column=1, padx=6)
        ttk.Button(self.file_frame, text="찾아보기", command=self._browse).grid(row=0, column=2)
        ttk.Checkbutton(self.file_frame, text="끝나면 처음부터 반복", variable=self.loop).grid(
            row=1, column=1, sticky="w", pady=(4, 0))
        ttk.Button(self.file_frame, text="시연용 합성 영상 + ROI 자동 설정", command=self._demo).grid(
            row=2, column=1, sticky="w", pady=(4, 0))
        r += 1
        btns = ttk.Frame(body)
        btns.grid(row=r, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(btns, text="연결", command=self.ok).pack(side="right", padx=4)
        ttk.Button(btns, text="취소", command=self.cancel).pack(side="right")
        self.bind("<Return>", lambda _e: self.ok())
        self._mode_changed(initial=True)

    def _mode_changed(self, initial=False):
        mode = self.mode.get()
        state_dev = "normal" if mode in ("usb", "hdmi") else "disabled"
        state_file = "normal" if mode == "file" else "disabled"
        for child in self.dev_frame.winfo_children():
            try:
                child.configure(state=state_dev)
            except tk.TclError:
                pass
        for child in self.file_frame.winfo_children():
            try:
                child.configure(state=state_file)
            except tk.TclError:
                pass
        if not initial and mode in DEFAULT_RES:
            self.res.set(DEFAULT_RES[mode])

    def _probe(self):
        self.probe_msg.set("검색 중… (몇 초 걸립니다)")

        def work():
            try:
                found = probe_devices()
            except Exception as exc:  # noqa: BLE001
                found = []
                msg = f"검색 실패: {exc}"
            else:
                if found:
                    msg = "발견: " + ", ".join(f"{i}번({w}x{h})" for i, w, h in found)
                else:
                    msg = "발견된 장치 없음 (사용 중인 장치는 목록에 안 나올 수 있음)"
            self.after(0, lambda: self.probe_msg.set(msg))

        threading.Thread(target=work, daemon=True).start()

    def _browse(self):
        path = filedialog.askopenfilename(
            parent=self, title="영상 파일 선택",
            filetypes=[("영상", "*.mp4 *.avi *.mkv *.mov *.wmv"), ("모든 파일", "*.*")])
        if path:
            self.file.set(path)

    def _demo(self):
        if self.on_demo:
            self.result = {"demo": True}
            self.destroy()

    def ok(self):
        mode = self.mode.get()
        try:
            w, h = (int(v) for v in self.res.get().lower().split("x"))
        except ValueError:
            w, h = (1920, 1080) if mode == "hdmi" else (1280, 720)
        try:
            device = int(self.device.get())
        except ValueError:
            device = 0
        if mode == "file" and not self.file.get().strip():
            messagebox.showwarning("영상 소스", "영상 파일 또는 URL 을 입력하세요.", parent=self)
            return
        self.result = {"mode": mode, "device": device, "width": w, "height": h,
                       "file": self.file.get().strip(), "loop": bool(self.loop.get())}
        self.destroy()


# ---------------------------------------------------------------------- 설정
class SettingsDialog(_Modal):
    def __init__(self, parent, cfg):
        super().__init__(parent, "설정")
        self.cfg = cfg
        d, a, rec = cfg["detect"], cfg["alarm"], cfg["record"]
        col = cfg["color"]
        self.color_hsv = list(col.get("target_hsv") or DEFAULT_RED_HSV)
        self.v = {
            "c_h_tol": tk.IntVar(value=int(col["h_tol"])),
            "c_s_tol": tk.IntVar(value=int(col["s_tol"])),
            "c_v_tol": tk.IntVar(value=int(col["v_tol"])),
            "c_min_px": tk.IntVar(value=int(col.get("min_pixels", 15))),
            "c_match": tk.IntVar(value=int(round(col.get("match_score", 0.45) * 100))),
            "c_hold": tk.DoubleVar(value=col["hold_sec"]),
            "c_ignore": tk.BooleanVar(value=bool(col["ignore_initial"])),
            "c_occlude": tk.IntVar(value=int(col.get("occlude_pct", 50))),
            "sensitivity": tk.IntVar(value=int(d["sensitivity"])),
            "zone_occupancy": tk.IntVar(value=int(round(d["zone_occupancy"] * 100))),
            "zone_hold_sec": tk.DoubleVar(value=d["zone_hold_sec"]),
            "line_occupancy": tk.IntVar(value=int(round(d["line_occupancy"] * 100))),
            "tailgate_sec": tk.DoubleVar(value=d["tailgate_sec"]),
            "gap_merge_sec": tk.DoubleVar(value=d["gap_merge_sec"]),
            "cooldown_sec": tk.IntVar(value=int(d["cooldown_sec"])),
            "warmup_sec": tk.IntVar(value=int(d["warmup_sec"])),
            "use_ai": tk.BooleanVar(value=bool(d["use_ai"])),
            "alarm_enabled": tk.BooleanVar(value=bool(a["enabled"])),
            "duration_sec": tk.IntVar(value=int(a["duration_sec"])),
            "tts": tk.BooleanVar(value=bool(a["tts"])),
            "pre_sec": tk.IntVar(value=int(rec["pre_sec"])),
            "post_sec": tk.IntVar(value=int(rec["post_sec"])),
            "rec_fps": tk.IntVar(value=int(rec["fps"])),
            "auto_play": tk.BooleanVar(value=bool(rec.get("auto_play", True))),
            "continuous": tk.BooleanVar(value=bool(rec.get("continuous", True))),
            "cont_fps": tk.IntVar(value=int(rec.get("cont_fps", 8))),
            "segment_min": tk.IntVar(value=int(rec.get("segment_min", 5))),
            "cont_cap_gb": tk.DoubleVar(value=float(rec.get("cont_cap_gb", 10))),
            "event_cap_gb": tk.DoubleVar(value=float(rec.get("event_cap_gb", 3))),
            "min_free_gb": tk.DoubleVar(value=float(rec.get("min_free_gb", 5))),
            "rec_dir": tk.StringVar(value=str(rec.get("dir", ""))),
            "work_width": tk.StringVar(value=str(cfg.get("work_width", 960))),
            "ctrl_slow_pct": tk.IntVar(value=int((cfg.get("ui") or {}).get("ctrl_slow_pct", 50))),
        }
        self.status = tk.StringVar(value="")

        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        nb = ttk.Notebook(outer)
        nb.pack(fill="both", expand=True)
        nb.add(self._tab_color(nb), text="빨간불 감지")
        nb.add(self._tab_detect(nb), text="움직임")
        nb.add(self._tab_alarm(nb), text="경보·녹화")
        bottom = ttk.Frame(outer)
        bottom.pack(fill="x", pady=(10, 0))
        ttk.Label(bottom, textvariable=self.status, foreground="#0a6").pack(side="left")
        ttk.Button(bottom, text="저장", command=self.ok).pack(side="right", padx=4)
        ttk.Button(bottom, text="취소", command=self.cancel).pack(side="right")

    # -- 공통 위젯
    @staticmethod
    def _row(parent, r, label, widget_factory, hint=""):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", pady=3)
        w = widget_factory(parent)
        w.grid(row=r, column=1, sticky="w", padx=8, pady=3)
        if hint:
            ttk.Label(parent, text=hint, foreground="#666").grid(row=r, column=2, sticky="w")
        return w

    def _spin(self, key, lo, hi, step, width=7):
        return lambda p: ttk.Spinbox(p, from_=lo, to=hi, increment=step, textvariable=self.v[key], width=width)

    def _tab_color(self, nb):
        f = ttk.Frame(nb, padding=12)

        def swatch_row(p):
            box = ttk.Frame(p)
            self.swatch = tk.Label(box, text="      ", bg=hsv_to_hex(self.color_hsv), relief="solid", bd=1)
            self.swatch.pack(side="left")
            self.swatch_txt = ttk.Label(box, text="")
            self.swatch_txt.pack(side="left", padx=6)
            ttk.Button(box, text="색상표에서 고르기", command=self._choose_color).pack(side="left", padx=2)
            ttk.Button(box, text="기본 빨강", command=lambda: self._set_color(list(DEFAULT_RED_HSV))).pack(side="left")
            return box

        self._row(f, 0, "기본 감지 색", swatch_row)
        self._set_color(self.color_hsv)
        ttk.Label(f, foreground="#555", justify="left",
                  text="가장 정확한 방법: 메인 화면 '◎ 켜짐 학습'(불빛 드래그) + '○ 정상 상태 학습'.\n"
                       "아래 기본 색·픽셀 수는 아직 학습하지 않은 박스에만 쓰입니다.").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self._row(f, 2, "색상(H) 허용 범위 ±", self._spin("c_h_tol", 1, 40, 1), "넓히면 주황·분홍도 인정")
        self._row(f, 3, "채도 허용", self._spin("c_s_tol", 0, 200, 5), "불빛이 하얗게 번지면 늘리기")
        self._row(f, 4, "밝기 허용", self._spin("c_v_tol", 0, 200, 5), "어둡게 찍히면 늘리기")
        self._row(f, 5, "학습 안 된 박스: 최소 픽셀", self._spin("c_min_px", 1, 5000, 1), "기본 색 픽셀이 이 이상이면 켜짐")
        self._row(f, 6, "학습된 박스: 일치 기준(%)", self._spin("c_match", 10, 95, 5), "학습한 불빛과 닮은 정도 (낮추면 민감)")
        self._row(f, 7, "켜짐 지속 시간(초)", self._spin("c_hold", 0.0, 5, 0.1), "깜빡임은 0.6초 안이면 계속 켜진 것으로 봄")
        self._row(f, 8, "이미 켜져 있던 불 무시", lambda p: ttk.Checkbutton(p, variable=self.v["c_ignore"]),
                  "감시 시작 때 켜져 있던 불은 꺼졌다 다시 켜질 때만 경보")
        self._row(f, 9, "물체 가림 예외 기준(%)", self._spin("c_occlude", 0, 100, 5),
                  "옷·신체 등이 ROI의 이 비율 이상 덮으면 오탐 무시 (0=끄기, 기본 50%)")
        return f

    def _set_color(self, hsv):
        self.color_hsv = [int(v) for v in hsv]
        if hasattr(self, "swatch"):
            self.swatch.configure(bg=hsv_to_hex(self.color_hsv))
            self.swatch_txt.configure(text="H {} S {} V {}".format(*self.color_hsv))

    def _choose_color(self):
        b, g, r = hsv_to_bgr(self.color_hsv)
        rgb, _hex = colorchooser.askcolor(color=f"#{r:02x}{g:02x}{b:02x}", parent=self, title="감지할 불빛 색")
        if rgb:
            self._set_color(rgb_to_hsv(rgb))

    def _tab_detect(self, nb):
        f = ttk.Frame(nb, padding=12)
        sens_lbl = tk.StringVar(value=str(self.v["sensitivity"].get()))

        def scale(p):
            box = ttk.Frame(p)
            s = ttk.Scale(box, from_=1, to=100, orient="horizontal", length=200,
                          command=lambda val: (self.v["sensitivity"].set(int(float(val))),
                                               sens_lbl.set(str(int(float(val))))))
            s.set(self.v["sensitivity"].get())
            s.pack(side="left")
            ttk.Label(box, textvariable=sens_lbl, width=4).pack(side="left", padx=4)
            return box

        self._row(f, 0, "움직임 민감도", scale, "높을수록 작은 변화도 감지")
        self._row(f, 1, "움직임 ROI 경보 기준(%)", self._spin("zone_occupancy", 2, 80, 1), "감지 방식이 '움직임'인 ROI 만")
        self._row(f, 2, "움직임 ROI 지속 시간(초)", self._spin("zone_hold_sec", 0.1, 5, 0.1), "이 시간 이상 머물면 경보")
        self._row(f, 3, "통과선 반응 기준(%)", self._spin("line_occupancy", 5, 80, 1), "선 위 띠 면적 중 움직임 비율")
        self._row(f, 4, "꼬리물기 판정 간격(초)", self._spin("tailgate_sec", 0.3, 5, 0.1), "같은 방향 연속 통과 간격")
        self._row(f, 5, "한 사람으로 묶는 끊김(초)", self._spin("gap_merge_sec", 0.05, 1, 0.05))
        self._row(f, 6, "같은 경보 재알림 대기(초)", self._spin("cooldown_sec", 1, 300, 1))
        self._row(f, 7, "시작 시 배경 학습(초)", self._spin("warmup_sec", 1, 30, 1))
        model_ok = os.path.exists(resource("models", "yolov8n.onnx"))
        ai_hint = "모델 있음" if model_ok else "models/yolov8n.onnx 없음 → README 참고"
        self._row(f, 8, "AI 사람 확인(움직임 ROI)", lambda p: ttk.Checkbutton(p, variable=self.v["use_ai"]), ai_hint)
        return f

    def _tab_alarm(self, nb):
        f = ttk.Frame(nb, padding=12)
        self._row(f, 0, "경보음 사용", lambda p: ttk.Checkbutton(p, variable=self.v["alarm_enabled"]))
        self._row(f, 1, "경보 지속(초)", self._spin("duration_sec", 1, 120, 1), "알람 해제(Space)로 바로 끌 수 있음")
        self._row(f, 2, "음성 안내", lambda p: ttk.Checkbutton(p, variable=self.v["tts"]),
                  "Windows 음성 또는 assets/voice_*.wav")
        ttk.Separator(f).grid(row=3, column=0, columnspan=3, sticky="ew", pady=6)
        self._row(f, 4, "이벤트 전 저장(초)", self._spin("pre_sec", 1, 60, 1), "메모리에 항상 보관")
        self._row(f, 5, "이벤트 후 저장(초)", self._spin("post_sec", 1, 60, 1))
        self._row(f, 6, "이벤트 영상 FPS", self._spin("rec_fps", 5, 25, 1))
        self._row(f, 7, "적발 즉시 영상 재생", lambda p: ttk.Checkbutton(p, variable=self.v["auto_play"]),
                  "이벤트 영상 창이 자동으로 뜸")
        ttk.Separator(f).grid(row=8, column=0, columnspan=3, sticky="ew", pady=6)
        self._row(f, 9, "상시 녹화 (감시 중)", lambda p: ttk.Checkbutton(p, variable=self.v["continuous"]),
                  "블랙박스처럼 계속 저장")
        self._row(f, 10, "상시 녹화 FPS / 파일 길이(분)",
                  lambda p: self._pair(p, "cont_fps", (1, 15, 1), "segment_min", (1, 30, 1)))
        self._row(f, 11, "최대 용량 GB (상시 / 이벤트)",
                  lambda p: self._pair(p, "cont_cap_gb", (1, 2000, 1), "event_cap_gb", (0.5, 2000, 0.5)),
                  "넘으면 오래된 파일부터 자동 삭제")
        self._row(f, 12, "디스크 최소 여유(GB)", self._spin("min_free_gb", 1, 500, 1), "부족하면 상시 녹화부터 삭제")

        def dir_row(p):
            box = ttk.Frame(p)
            ttk.Entry(box, textvariable=self.v["rec_dir"], width=30).pack(side="left")
            ttk.Button(box, text="찾아보기", command=self._browse_dir).pack(side="left", padx=4)
            return box

        self._row(f, 13, "녹화 폴더", dir_row, "비우면 프로그램 폴더\\records (외장 SSD 지정 가능)")
        ttk.Separator(f).grid(row=14, column=0, columnspan=3, sticky="ew", pady=6)
        self._row(f, 15, "처리 해상도(가로)",
                  lambda p: ttk.Combobox(p, textvariable=self.v["work_width"], values=["640", "800", "960", "1280"],
                                         width=7), "Victus 1280 가능, 저사양 PC 960 이하")

        def slow_row(p):
            box = ttk.Frame(p)
            for pct, text in ((75, "75%"), (50, "50% (기본)"), (25, "25%")):
                ttk.Radiobutton(box, text=text, value=pct, variable=self.v["ctrl_slow_pct"]).pack(side="left", padx=(0, 8))
            return box

        self._row(f, 16, "Ctrl 정밀 이동 속도", slow_row, "ROI·켜짐 학습 중 Ctrl 누른 채 이동 시 감속")
        return f

    def _pair(self, parent, key1, r1, key2, r2):
        box = ttk.Frame(parent)
        ttk.Spinbox(box, from_=r1[0], to=r1[1], increment=r1[2], textvariable=self.v[key1], width=6).pack(side="left")
        ttk.Label(box, text=" / ").pack(side="left")
        ttk.Spinbox(box, from_=r2[0], to=r2[1], increment=r2[2], textvariable=self.v[key2], width=6).pack(side="left")
        return box

    def _browse_dir(self):
        path = filedialog.askdirectory(parent=self, title="녹화 폴더 선택 (영어 경로 권장)")
        if path:
            self.v["rec_dir"].set(path)

    def _get(self, key, cast, fallback):
        try:
            return cast(self.v[key].get())
        except (tk.TclError, ValueError):
            return fallback

    def ok(self):
        c = self.cfg
        d, a, rec = c["detect"], c["alarm"], c["record"]
        col = c["color"]
        col["target_hsv"] = list(self.color_hsv)
        col["h_tol"] = max(1, min(89, self._get("c_h_tol", int, col["h_tol"])))
        col["s_tol"] = max(0, self._get("c_s_tol", int, col["s_tol"]))
        col["v_tol"] = max(0, self._get("c_v_tol", int, col["v_tol"]))
        col.pop("ratio", None)
        col["min_pixels"] = max(1, self._get("c_min_px", int, col.get("min_pixels", 15)))
        col["match_score"] = max(10, min(95, self._get("c_match", int, int(col.get("match_score", 0.45) * 100)))) / 100.0
        col["hold_sec"] = max(0.0, self._get("c_hold", float, col["hold_sec"]))
        col["ignore_initial"] = bool(self.v["c_ignore"].get())
        col["occlude_pct"] = max(0, min(100, self._get("c_occlude", int, col.get("occlude_pct", 50))))
        d["sensitivity"] = max(1, min(100, self._get("sensitivity", int, d["sensitivity"])))
        d["zone_occupancy"] = self._get("zone_occupancy", int, int(d["zone_occupancy"] * 100)) / 100.0
        d["zone_hold_sec"] = self._get("zone_hold_sec", float, d["zone_hold_sec"])
        d["line_occupancy"] = self._get("line_occupancy", int, int(d["line_occupancy"] * 100)) / 100.0
        d["tailgate_sec"] = self._get("tailgate_sec", float, d["tailgate_sec"])
        d["gap_merge_sec"] = self._get("gap_merge_sec", float, d["gap_merge_sec"])
        d["cooldown_sec"] = self._get("cooldown_sec", int, d["cooldown_sec"])
        d["warmup_sec"] = self._get("warmup_sec", int, d["warmup_sec"])
        d["use_ai"] = bool(self.v["use_ai"].get())
        a["enabled"] = bool(self.v["alarm_enabled"].get())
        a["duration_sec"] = self._get("duration_sec", int, a["duration_sec"])
        a["tts"] = bool(self.v["tts"].get())
        rec["pre_sec"] = self._get("pre_sec", int, rec["pre_sec"])
        rec["post_sec"] = self._get("post_sec", int, rec["post_sec"])
        rec["fps"] = self._get("rec_fps", int, rec["fps"])
        rec["auto_play"] = bool(self.v["auto_play"].get())
        rec["continuous"] = bool(self.v["continuous"].get())
        rec["cont_fps"] = max(1, self._get("cont_fps", int, rec.get("cont_fps", 8)))
        rec["segment_min"] = max(1, self._get("segment_min", int, rec.get("segment_min", 5)))
        rec["cont_cap_gb"] = max(0.5, self._get("cont_cap_gb", float, rec.get("cont_cap_gb", 10)))
        rec["event_cap_gb"] = max(0.5, self._get("event_cap_gb", float, rec.get("event_cap_gb", 3)))
        rec["min_free_gb"] = max(0.0, self._get("min_free_gb", float, rec.get("min_free_gb", 5)))
        rec["dir"] = self.v["rec_dir"].get().strip()
        c["work_width"] = max(320, self._get("work_width", int, c.get("work_width", 960)))
        pct = self._get("ctrl_slow_pct", int, 50)
        if pct not in (25, 50, 75):
            pct = 50
        c["ui"] = dict(c.get("ui") or {}, ctrl_slow_pct=pct)
        self.result = c
        self.destroy()


# ---------------------------------------------------------------------- ROI 감시 조건
LIGHT_MODES = [("any", "점등·점멸 둘 다 (켜지기만 하면)"), ("steady", "점등 (계속 켜져 있을 때)"),
               ("blink", "점멸 (깜빡일 때만 — 늘 켜진 상태등은 무시)")]


class ZoneDialog(_Modal):
    """빨간불 ROI 박스 한 개의 감시 조건."""

    def __init__(self, parent, zone, color_cfg):
        super().__init__(parent, f"감시 조건 - {zone.get('name', '')}")
        self.zone = dict(zone)
        light = zone.get("light_mode", "any")
        default_hold = color_cfg.get("hold_sec", 0.2) if light == "any" else 0.5
        lc = zone.get("learn") or {}
        self.v = {
            "name": tk.StringVar(value=zone.get("name", "")),
            "mode": tk.StringVar(value=zone.get("mode", "color")),
            "light": tk.StringVar(value=light),
            "hold": tk.DoubleVar(value=float(zone.get("hold_sec", default_hold))),
            "blink_count": tk.IntVar(value=int(zone.get("blink_count", 3))),
            "blink_window": tk.DoubleVar(value=float(zone.get("blink_window", 4.0))),
            "match": tk.IntVar(value=int(round(float(zone.get("match_score") or color_cfg.get("match_score", 0.45)) * 100))),
            "occlude": tk.IntVar(value=int(zone.get("occlude_pct") if zone.get("occlude_pct") is not None
                                           else color_cfg.get("occlude_pct", 50))),
        }
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        r = 0
        ttk.Label(f, text="이름").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Entry(f, textvariable=self.v["name"], width=28).grid(row=r, column=1, columnspan=3, sticky="w")
        r += 1
        ttk.Label(f, text="감지 방식").grid(row=r, column=0, sticky="nw", pady=3)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=3, sticky="w")
        ttk.Radiobutton(box, text="빨간불(색상)", value="color", variable=self.v["mode"]).pack(side="left")
        ttk.Radiobutton(box, text="움직임(침입)", value="motion", variable=self.v["mode"]).pack(side="left", padx=8)
        r += 1
        ttk.Separator(f).grid(row=r, column=0, columnspan=4, sticky="ew", pady=6)
        r += 1
        ttk.Label(f, text="불빛 조건", font=("", 10, "bold")).grid(row=r, column=0, sticky="nw", pady=3)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=3, sticky="w")
        for value, label in LIGHT_MODES:
            ttk.Radiobutton(box, text=label, value=value, variable=self.v["light"]).pack(anchor="w")
        r += 1
        ttk.Label(f, text="점등 유지 시간(초)").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Spinbox(f, from_=0.1, to=10, increment=0.1, textvariable=self.v["hold"], width=6).grid(row=r, column=1, sticky="w")
        ttk.Label(f, text="점등·둘 다: 이 시간 이상 켜지면 경보", foreground="#666").grid(
            row=r, column=2, columnspan=2, sticky="w")
        r += 1
        ttk.Label(f, text="점멸 판정").grid(row=r, column=0, sticky="w", pady=3)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=3, sticky="w")
        ttk.Spinbox(box, from_=0.5, to=30, increment=0.5, textvariable=self.v["blink_window"], width=5).pack(side="left")
        ttk.Label(box, text="초 안에").pack(side="left", padx=(2, 8))
        ttk.Spinbox(box, from_=2, to=20, increment=1, textvariable=self.v["blink_count"], width=4).pack(side="left")
        ttk.Label(box, text="번 이상 깜빡이면 경보").pack(side="left", padx=2)
        r += 1
        ttk.Label(f, text="학습 일치 기준(%)").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Spinbox(f, from_=10, to=95, increment=5, textvariable=self.v["match"], width=6).grid(row=r, column=1, sticky="w")
        ttk.Label(f, text="학습한 박스만 해당 (낮추면 민감)", foreground="#666").grid(row=r, column=2, columnspan=2, sticky="w")
        r += 1
        ttk.Label(f, text="물체 가림 예외(%)").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Spinbox(f, from_=0, to=100, increment=5, textvariable=self.v["occlude"], width=6).grid(row=r, column=1, sticky="w")
        ttk.Label(f, text="옷·신체 등이 이 비율 이상 덮으면 무시 (0=끄기)", foreground="#666").grid(
            row=r, column=2, columnspan=2, sticky="w")
        r += 1
        ttk.Separator(f).grid(row=r, column=0, columnspan=4, sticky="ew", pady=6)
        r += 1
        status = f"켜짐 학습 {len(lc.get('on') or [])}개 · 정상 상태 학습 {'있음' if lc.get('off') else '없음'}"
        ttk.Label(f, text="이 박스 학습", font=("", 10, "bold")).grid(row=r, column=0, sticky="w")
        ttk.Label(f, text=status).grid(row=r, column=1, columnspan=3, sticky="w")
        r += 1
        box = ttk.Frame(f)
        box.grid(row=r, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Button(box, text="◎ 켜짐 학습 시작", command=lambda: self._finish("learn_on")).pack(side="left")
        ttk.Button(box, text="○ 정상 상태 학습", command=lambda: self._finish("learn_off")).pack(side="left", padx=4)
        if lc:
            ttk.Button(box, text="학습 초기화", command=lambda: self._finish("reset_learning")).pack(side="left")
        r += 1
        btns = ttk.Frame(f)
        btns.grid(row=r, column=0, columnspan=4, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="저장", command=lambda: self._finish(None)).pack(side="right", padx=4)
        ttk.Button(btns, text="취소", command=self.cancel).pack(side="right")

    def _num(self, key, cast, default):
        try:
            return cast(self.v[key].get())
        except (tk.TclError, ValueError):
            return default

    def _finish(self, action):
        z = self.zone
        z["name"] = self.v["name"].get().strip() or z.get("name", "")
        z["mode"] = self.v["mode"].get()
        z["light_mode"] = self.v["light"].get()
        z["hold_sec"] = max(0.05, self._num("hold", float, 0.5))
        z["blink_count"] = max(2, self._num("blink_count", int, 3))
        z["blink_window"] = max(0.5, self._num("blink_window", float, 4.0))
        z["match_score"] = max(10, min(95, self._num("match", int, 45))) / 100.0
        z["occlude_pct"] = max(0, min(100, self._num("occlude", int, 50)))
        self.result = {"zone": z, "action": action}
        self.destroy()


# ---------------------------------------------------------------------- 연속 입장 박스
ENTRY_DIR_CHOICES = [("both_h", "↔ 양방향 (왼쪽·오른쪽 모두)"), ("both_v", "↕ 양방향 (위·아래 모두)"),
                     ("right", "→ 한 방향: 오른쪽으로"), ("left", "← 한 방향: 왼쪽으로"),
                     ("down", "↓ 한 방향: 아래로"), ("up", "↑ 한 방향: 위로")]


def entry_choice(zone):
    d = zone.get("direction", "right")
    if zone.get("bidirectional"):
        return "both_h" if d in ("right", "left") else "both_v"
    return d


def entry_from_choice(choice):
    """선택 → (direction, bidirectional)."""
    if choice == "both_h":
        return "right", True
    if choice == "both_v":
        return "down", True
    return choice, False


class EntryDialog(_Modal):
    """연속 입장 박스 한 개의 조건: 진행 방향(양방향/한 방향) + ○초 안에 ○명."""

    def __init__(self, parent, zone, new=False):
        super().__init__(parent, ("연속 입장 박스 만들기 - " if new else "연속 입장 조건 - ") + zone.get("name", ""))
        self.zone = dict(zone)
        self.v = {
            "name": tk.StringVar(value=zone.get("name", "")),
            "dir": tk.StringVar(value=entry_choice(zone)),
            "people": tk.IntVar(value=int(zone.get("min_people", 2))),
            "window": tk.DoubleVar(value=float(zone.get("window_sec", 1.3))),
            "split": tk.BooleanVar(value=bool(zone.get("split_merged", True))),
        }
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        r = 0
        if new:
            ttk.Label(f, text="이 통로로 사람이 지나가는 방향을 골라 주세요.", font=("", 11, "bold")).grid(
                row=r, column=0, columnspan=3, sticky="w", pady=(0, 8))
            r += 1
        ttk.Label(f, text="이름").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Entry(f, textvariable=self.v["name"], width=26).grid(row=r, column=1, columnspan=2, sticky="w")
        r += 1
        ttk.Label(f, text="지나가는 방향\n(화면 기준)").grid(row=r, column=0, sticky="nw", pady=3)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, sticky="nw")
        for value, label in ENTRY_DIR_CHOICES:
            ttk.Radiobutton(box, text=label, value=value, variable=self.v["dir"],
                            command=self._preview).pack(anchor="w")
        side = ttk.Frame(f)
        side.grid(row=0, column=3, rowspan=12, sticky="n", padx=(16, 0))
        ttk.Label(side, text="▶ 지금 설정으로 이렇게 됩니다 (예시)", font=("", 10, "bold")).pack(anchor="w")
        self.cv = EntryPreview(side)
        self.cv.pack(pady=(4, 0))
        ttk.Label(side, foreground="#555", justify="left", text=(
            "파란 동그라미 = 화살표 방향, 회색 = 반대 방향\n"
            "아래 막대 = 첫 사람이 지나간 뒤 흐른 시간")).pack(anchor="w")
        r += 1
        ttk.Separator(f).grid(row=r, column=0, columnspan=3, sticky="ew", pady=8)
        r += 1
        ttk.Label(f, text="경보 조건", font=("", 10, "bold")).grid(row=r, column=0, sticky="w", pady=3)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=2, sticky="w")
        ttk.Spinbox(box, from_=0.3, to=10, increment=0.1, textvariable=self.v["window"], width=5).pack(side="left")
        ttk.Label(box, text="초 안에").pack(side="left", padx=(2, 8))
        ttk.Spinbox(box, from_=2, to=10, increment=1, textvariable=self.v["people"], width=4).pack(side="left")
        ttk.Label(box, text="명 이상 같은 방향으로 지나가면 경보").pack(side="left", padx=2)
        r += 1
        ttk.Label(f, foreground="#555", justify="left", text=(
            "예) 1.3초 안에 2명 → 앞사람 바로 뒤에 붙어 같은 방향으로 지나가면 경보, 혼자 지나가면 경보 없음\n"
            "· 양방향: 양쪽을 따로 셉니다. 한 사람이 지나간 뒤 맞은편에서 오는 사람은 정상(경보 없음)\n"
            "· 한 방향: 화살표 방향만 경보 대상, 반대 방향은 세기만 합니다\n"
            "· 박스는 통로 하나에 하나씩, 게이트 통로를 덮도록 그려 주세요")).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(2, 6))
        r += 1
        ttk.Checkbutton(f, text="바짝 붙어 한 덩어리로 보여도 2명으로 보기", variable=self.v["split"]).grid(
            row=r, column=0, columnspan=3, sticky="w")
        r += 1
        ttk.Label(f, foreground="#555", justify="left", text=(
            "   보통 1명 길이의 1.7배 이상인 덩어리를 2명으로 셉니다 (5명 이상 지나간 뒤부터).\n"
            "   유모차·큰 짐 때문에 오경보가 나면 끄세요.")).grid(row=r, column=0, columnspan=3, sticky="w")
        r += 1
        btns = ttk.Frame(f)
        btns.grid(row=r, column=0, columnspan=4, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="저장", command=self.ok).pack(side="right", padx=4)
        ttk.Button(btns, text="취소" if not new else "기본값으로 두기", command=self.cancel).pack(side="right")
        for key in ("people", "window", "dir"):  # 값을 바꾸면 예시도 바로 바뀜
            if hasattr(self.v[key], "trace_add"):
                self.v[key].trace_add("write", lambda *_a: self._preview())
        self._preview()

    def _preview(self):
        d, both = entry_from_choice(self.v["dir"].get())
        n = max(2, min(10, self._num("people", int, 2)))
        window = max(0.3, min(10.0, self._num("window", float, 1.3)))
        self.cv.set_params(d, both, n, window)

    def _num(self, key, cast, default):
        try:
            return cast(self.v[key].get())
        except (tk.TclError, ValueError):
            return default

    def ok(self):
        z = self.zone
        z["name"] = self.v["name"].get().strip() or z.get("name", "")
        z["direction"], z["bidirectional"] = entry_from_choice(self.v["dir"].get())
        z["min_people"] = max(2, min(10, self._num("people", int, 2)))
        z["window_sec"] = round(max(0.3, min(10.0, self._num("window", float, 1.3))), 2)
        z["split_merged"] = bool(self.v["split"].get())
        self.result = z
        self.destroy()


# ---------------------------------------------------------------------- 흰색 면적 박스
class BrightDialog(_Modal):
    """흰색 면적 감지 설정: 기준값(이진화) + 평소 면적 + 몇 배 넓어지면 경보. 실시간 이진화 미리보기."""

    PREV_W, PREV_H = 200, 150

    def __init__(self, parent, zone, get_frame, get_size, new=False, default_occlude=50):
        super().__init__(parent, ("흰색 면적 박스 만들기 - " if new else "흰색 면적 설정 - ") + zone.get("name", ""))
        self.zone = dict(zone)
        self.get_frame, self.get_size = get_frame, get_size
        self.base_frac = zone.get("bright_base_frac")
        light = zone.get("light_mode", "any")
        occ_init = zone.get("occlude_pct") if zone.get("occlude_pct") is not None else default_occlude
        self.v = {
            "name": tk.StringVar(value=zone.get("name", "")),
            "thr": tk.IntVar(value=int(zone.get("bright_thr", BRIGHT_DEFAULTS["bright_thr"]))),
            "ratio": tk.DoubleVar(value=float(zone.get("bright_ratio", BRIGHT_DEFAULTS["bright_ratio"]))),
            "add": tk.IntVar(value=int(zone.get("bright_add", BRIGHT_DEFAULTS["bright_add"]))),
            "light": tk.StringVar(value=light),
            "hold": tk.DoubleVar(value=float(zone.get("hold_sec", 0.2 if light == "any" else 0.5))),
            "blink_count": tk.IntVar(value=int(zone.get("blink_count", 3))),
            "blink_window": tk.DoubleVar(value=float(zone.get("blink_window", 4.0))),
            "occlude": tk.IntVar(value=int(occ_init)),
        }
        self._photos = []
        self._job = None
        self._now = (0, None, None)  # (흰색 px, 박스 면적, 마지막 장면)
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        r = 0
        if new:
            ttk.Label(f, foreground="#0a5", justify="left", text=(
                "박스를 그린 지금 장면을 '평소'로 학습했습니다.\n"
                "불이 켜진 장면이었다면, 불이 꺼졌을 때 [지금 장면을 평소로 학습]을 다시 누르세요.")).grid(
                row=r, column=0, columnspan=3, sticky="w", pady=(0, 8))
            r += 1
        ttk.Label(f, text="이름").grid(row=r, column=0, sticky="w", pady=3)
        ttk.Entry(f, textvariable=self.v["name"], width=24).grid(row=r, column=1, columnspan=2, sticky="w")
        r += 1
        ttk.Label(f, text="밝기 기준값\n(이 값 이상 = 흰색)").grid(row=r, column=0, sticky="nw", pady=3)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=2, sticky="w")
        ttk.Scale(box, from_=0, to=255, orient="horizontal", length=200, variable=self.v["thr"],
                  command=lambda _v: self.v["thr"].set(int(round(float(self.v["thr"].get()))))).pack(side="left")
        ttk.Spinbox(box, from_=0, to=255, increment=1, textvariable=self.v["thr"], width=5).pack(side="left", padx=6)
        ttk.Button(box, text="자동", command=self._auto_thr).pack(side="left")
        r += 1
        ttk.Label(f, text="평소 흰색 면적").grid(row=r, column=0, sticky="w", pady=3)
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=2, sticky="w")
        self.lbl_base = ttk.Label(box, text="", width=16)
        self.lbl_base.pack(side="left")
        ttk.Button(box, text="지금 장면을 평소로 학습", command=self._learn_base).pack(side="left", padx=4)
        ttk.Button(box, text="자동(최근 꺼진 상태)", command=self._auto_base).pack(side="left")
        r += 1
        ttk.Label(f, text="경보 조건", font=("", 10, "bold")).grid(row=r, column=0, sticky="w", pady=(8, 3))
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=2, sticky="w", pady=(8, 3))
        ttk.Label(box, text="평소의").pack(side="left")
        ttk.Spinbox(box, from_=1.1, to=10, increment=0.1, textvariable=self.v["ratio"],
                    width=5).pack(side="left", padx=3)
        ttk.Label(box, text="배 이상, 그리고").pack(side="left")
        ttk.Spinbox(box, from_=0, to=500, increment=1, textvariable=self.v["add"], width=5).pack(side="left", padx=3)
        ttk.Label(box, text="픽셀 이상 넓어지면 '켜짐'").pack(side="left")
        r += 1
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=2, sticky="w")
        for value, label in (("any", "켜지면"), ("steady", "계속 켜져 있으면(점등)"), ("blink", "깜빡이면(점멸)")):
            ttk.Radiobutton(box, text=label, value=value, variable=self.v["light"]).pack(side="left", padx=(0, 6))
        r += 1
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=2, sticky="w")
        ttk.Spinbox(box, from_=0.1, to=10, increment=0.1, textvariable=self.v["hold"], width=5).pack(side="left")
        ttk.Label(box, text="초 이상 유지(켜지면·점등)   점멸:").pack(side="left", padx=(2, 4))
        ttk.Spinbox(box, from_=0.5, to=30, increment=0.5, textvariable=self.v["blink_window"],
                    width=5).pack(side="left")
        ttk.Label(box, text="초 안에").pack(side="left", padx=2)
        ttk.Spinbox(box, from_=2, to=20, increment=1, textvariable=self.v["blink_count"], width=4).pack(side="left")
        ttk.Label(box, text="번").pack(side="left", padx=2)
        r += 1
        ttk.Label(f, text="물체 가림 예외").grid(row=r, column=0, sticky="w", pady=(6, 3))
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=2, sticky="w", pady=(6, 3))
        ttk.Spinbox(box, from_=0, to=100, increment=5, textvariable=self.v["occlude"], width=5).pack(side="left")
        ttk.Label(box, text="% 이상 옷·신체 등이 덮으면 오탐 무시 (0=끄기)", foreground="#555").pack(side="left", padx=4)
        r += 1
        side = ttk.Frame(f)
        side.grid(row=0, column=3, rowspan=12, sticky="n", padx=(16, 0))
        ttk.Label(side, text="▶ 지금 화면 (왼쪽: 박스 안 확대 / 오른쪽: 이진화)", font=("", 10, "bold")).pack(anchor="w")
        self.cv = tk.Canvas(side, width=self.PREV_W * 2 + 10, height=self.PREV_H, bg="#202020", highlightthickness=0)
        self.cv.pack(pady=(4, 2))
        self.lbl_now = tk.Label(side, text="", font=("", 12, "bold"), fg="#222", justify="left")
        self.lbl_now.pack(anchor="w")
        ttk.Label(side, foreground="#555", justify="left", text=(
            "오른쪽 흰 점 = 기준값 이상(1), 검정 = 미만(0)\n"
            "기준값을 움직여 평소에는 흰 점이 작고, 불이 켜지면 넓어지게 맞추세요.")).pack(anchor="w")
        btns = ttk.Frame(f)
        btns.grid(row=r, column=0, columnspan=4, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="저장", command=self.ok).pack(side="right", padx=4)
        ttk.Button(btns, text="취소", command=self.cancel).pack(side="right")
        self._tick()

    # ----------------------------------------------------------------- 계산
    def _num(self, key, cast, default):
        try:
            return cast(self.v[key].get())
        except (tk.TclError, ValueError):
            return default

    def _rect_mask(self):
        size = self.get_size()
        if not size:
            return None, None
        ww, wh = size
        pts = np.round(geo.to_px(self.zone["points"], ww, wh)).astype(np.int32)
        x, y, w, h = cv2.boundingRect(pts)
        x1, y1, x2, y2 = max(0, x), max(0, y), min(ww, x + w), min(wh, y + h)
        if x2 <= x1 or y2 <= y1:
            return None, None
        mask = geo.poly_mask(self.zone["points"], ww, wh)[y1:y2, x1:x2]
        return (x1, y1, x2, y2), mask

    def _measure(self):
        frame = self.get_frame()
        rect, mask = self._rect_mask()
        if frame is None or rect is None:
            return None
        thr = max(0, min(255, int(self._num("thr", float, 200))))
        binary = white_mask(frame, rect, mask, thr)
        x1, y1, x2, y2 = rect
        return frame[y1:y2, x1:x2], binary, int(cv2.countNonZero(binary)), float(max(1, cv2.countNonZero(mask)))

    def _auto_thr(self):
        frame = self.get_frame()
        rect, mask = self._rect_mask()
        if frame is not None and rect is not None:
            self.v["thr"].set(auto_threshold(frame, rect, mask))

    def _learn_base(self):
        m = self._measure()
        if m is not None:
            self.base_frac = round(m[2] / m[3], 6)

    def _auto_base(self):
        self.base_frac = None

    def _tick(self):
        try:
            self._draw()
        except tk.TclError:
            return
        self._job = self.after(150, self._tick)

    def _draw(self):
        m = self._measure()
        if m is None:
            self.lbl_now.configure(text="영상이 들어오면 미리보기가 나옵니다", fg="#555")
            return
        crop, binary, white, area = m
        base = self.base_frac * area if self.base_frac is not None else None
        ratio = max(1.0, self._num("ratio", float, 1.5))
        add = max(0, self._num("add", int, 3))
        self.lbl_base.configure(text=f"{base:.0f}픽셀" if base is not None else "자동(꺼진 상태 평균)")
        if base is None:
            self.lbl_now.configure(text=f"지금 흰색 {white}픽셀   (평소: 감시 중 자동으로 잼)", fg="#222")
        else:
            need = max(base * ratio, base + add, 1.0)
            on = white >= need
            self.lbl_now.configure(
                text=f"지금 흰색 {white}픽셀 · 평소 {base:.0f} · 기준 {need:.0f} 이상\n→ " + ("켜짐 (경보 조건)" if on else "꺼짐(평소)"),
                fg="#c00" if on else "#0a5")
        h, w = crop.shape[:2]
        scale = min(self.PREV_W / w, self.PREV_H / h)
        size = (max(1, int(w * scale)), max(1, int(h * scale)))
        left = cv2.cvtColor(cv2.resize(crop, size, interpolation=cv2.INTER_NEAREST), cv2.COLOR_BGR2RGB)
        right = cv2.resize(binary, size, interpolation=cv2.INTER_NEAREST)
        self._photos = [ImageTk.PhotoImage(Image.fromarray(left)), ImageTk.PhotoImage(Image.fromarray(right))]
        c = self.cv
        c.delete("all")
        c.create_image(0, 0, anchor="nw", image=self._photos[0])
        c.create_image(self.PREV_W + 10, 0, anchor="nw", image=self._photos[1])

    def destroy(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        super().destroy()

    def ok(self):
        z = self.zone
        z["name"] = self.v["name"].get().strip() or z.get("name", "")
        z["bright_thr"] = max(0, min(255, int(self._num("thr", float, 200))))
        z["bright_ratio"] = round(max(1.0, min(10.0, self._num("ratio", float, 1.5))), 2)
        z["bright_add"] = max(0, min(500, self._num("add", int, 3)))
        if self.base_frac is None:
            z.pop("bright_base_frac", None)
        else:
            z["bright_base_frac"] = self.base_frac
        z["light_mode"] = self.v["light"].get() if self.v["light"].get() in ("any", "steady", "blink") else "any"
        z["hold_sec"] = round(max(0.1, self._num("hold", float, 0.2)), 2)
        z["blink_count"] = max(2, self._num("blink_count", int, 3))
        z["blink_window"] = round(max(0.5, self._num("blink_window", float, 4.0)), 1)
        z["occlude_pct"] = max(0, min(100, self._num("occlude", int, 50)))
        self.result = z
        self.destroy()


# ---------------------------------------------------------------------- 경보 조건(조합 규칙)
LINE_CHOICES = [("", "사용 안 함"), ("alarm", "꼬리물기·역방향"), ("pass", "통과(모든 통과)")]


class RuleEditor(_Modal):
    def __init__(self, parent, cfg, rule):
        super().__init__(parent, "규칙 만들기" if rule is None else "규칙 수정")
        self.cfg = cfg
        rule = dict(rule or {})
        self.rule = rule
        members = {(m.get("kind"), m.get("id")): m for m in rule.get("members", [])}
        self.v_name = tk.StringVar(value=rule.get("name", ""))
        self.v_logic = tk.StringVar(value=rule.get("logic", "and"))
        self.v_window = tk.DoubleVar(value=float(rule.get("window_sec", 3)))
        self.v_enabled = tk.BooleanVar(value=bool(rule.get("enabled", True)))
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="규칙 이름").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(f, textvariable=self.v_name, width=30).grid(row=0, column=1, columnspan=2, sticky="w")
        ttk.Label(f, text="조건").grid(row=1, column=0, sticky="nw", pady=3)
        box = ttk.Frame(f)
        box.grid(row=1, column=1, columnspan=2, sticky="w")
        ttk.Radiobutton(box, text="모두 감지되면 (AND)", value="and", variable=self.v_logic).pack(anchor="w")
        ttk.Radiobutton(box, text="하나라도 감지되면 (OR)", value="or", variable=self.v_logic).pack(anchor="w")
        ttk.Label(f, text="AND 판정 시간(초)").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Spinbox(f, from_=0.5, to=60, increment=0.5, textvariable=self.v_window, width=6).grid(row=2, column=1, sticky="w")
        ttk.Label(f, text="이 시간 안에 모두 감지돼야 경보", foreground="#666").grid(row=2, column=2, sticky="w")
        ttk.Separator(f).grid(row=3, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Label(f, text="대상 ROI", font=("", 10, "bold")).grid(row=4, column=0, sticky="nw")
        lst = ttk.Frame(f)
        lst.grid(row=4, column=1, columnspan=2, sticky="w")
        self.zone_vars = {}
        modes = {"any": "점등·점멸", "steady": "점등", "blink": "점멸"}
        row = 0
        for z in cfg.get("zones", []):
            var = tk.BooleanVar(value=("zones", z["id"]) in members)
            self.zone_vars[z["id"]] = var
            if z.get("mode") == "bright":
                kind = f"흰색 면적·{modes.get(z.get('light_mode', 'any'), '')}"
                mark = "□"
            elif z.get("mode") == "entry":
                arrow = entry_arrow(z)
                kind = f"연속 입장 {arrow} {z.get('min_people', 2)}명/{z.get('window_sec', 1.3):g}초"
                mark = "▣"
            else:
                kind = "움직임" if z.get("mode") == "motion" else f"빨간불·{modes.get(z.get('light_mode', 'any'), '')}"
                mark = "■"
            ttk.Checkbutton(lst, text=f"{mark} {z.get('name', z['id'])}  ({kind})", variable=var).grid(
                row=row, column=0, columnspan=2, sticky="w")
            row += 1
        self.line_vars = {}
        for ln in cfg.get("lines", []):
            cur = members.get(("lines", ln["id"]), {}).get("cond", "") if ("lines", ln["id"]) in members else ""
            var = tk.StringVar(value=dict(LINE_CHOICES).get(cur, "사용 안 함"))
            self.line_vars[ln["id"]] = var
            ttk.Label(lst, text=f"━ {ln.get('name', ln['id'])}").grid(row=row, column=0, sticky="w")
            ttk.Combobox(lst, textvariable=var, values=[label for _v, label in LINE_CHOICES], state="readonly",
                         width=16).grid(row=row, column=1, sticky="w", padx=6)
            row += 1
        if row == 0:
            ttk.Label(lst, text="먼저 빨간불 ROI 박스나 연속 입장 박스를 그리세요.", foreground="#b00").grid(
                row=0, column=0)
        ttk.Checkbutton(f, text="이 규칙 사용", variable=self.v_enabled).grid(row=5, column=1, sticky="w", pady=(8, 0))
        btns = ttk.Frame(f)
        btns.grid(row=6, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="확인", command=self.ok).pack(side="right", padx=4)
        ttk.Button(btns, text="취소", command=self.cancel).pack(side="right")

    def ok(self):
        members = [{"kind": "zones", "id": zid} for zid, var in self.zone_vars.items() if var.get()]
        label_to_cond = {label: v for v, label in LINE_CHOICES}
        for lid, var in self.line_vars.items():
            cond = label_to_cond.get(var.get(), "")
            if cond:
                members.append({"kind": "lines", "id": lid, "cond": cond})
        if not members:
            messagebox.showwarning("규칙", "대상 ROI 를 하나 이상 고르세요.", parent=self)
            return
        logic = self.v_logic.get()
        if logic == "and" and len(members) < 2:
            if not messagebox.askyesno("규칙", "AND 는 대상이 2개 이상일 때 의미가 있습니다.\n하나만으로 저장할까요?",
                                       parent=self):
                return
        try:
            window = max(0.5, float(self.v_window.get()))
        except (tk.TclError, ValueError):
            window = 3.0
        rule = dict(self.rule)
        rule.update(name=self.v_name.get().strip() or rule.get("name") or "규칙", logic=logic, window_sec=window,
                    enabled=bool(self.v_enabled.get()), members=members)
        self.result = rule
        self.destroy()


class AlarmRulesDialog(_Modal):
    """경보 조건: ROI 마다 따로 / 조합 규칙(AND·OR)."""

    def __init__(self, parent, cfg):
        super().__init__(parent, "경보 조건")
        self.cfg = cfg
        logic = cfg.get("alarm_logic") or {}
        self.rules = [dict(r) for r in logic.get("rules", [])]
        self.v_mode = tk.StringVar(value=logic.get("mode", "each"))
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="경보를 언제 낼까요?", font=("", 12, "bold")).pack(anchor="w")
        ttk.Radiobutton(f, text="ROI 마다 따로 — 어느 하나라도 감지되면 바로 경보 (기본)", value="each",
                        variable=self.v_mode).pack(anchor="w", pady=(6, 0))
        ttk.Radiobutton(f, text="조합 규칙으로만 — 아래 규칙이 맞을 때만 경보 (각 ROI 감지는 로그에만 기록)", value="rules",
                        variable=self.v_mode).pack(anchor="w")
        ttk.Label(f, text="규칙 목록 (더블클릭: 수정)").pack(anchor="w", pady=(10, 2))
        self.listbox = tk.Listbox(f, height=8, width=78, activestyle="none")
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<Double-Button-1>", lambda _e: self.edit())
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="규칙 추가", command=self.add).pack(side="left")
        ttk.Button(row, text="수정", command=self.edit).pack(side="left", padx=4)
        ttk.Button(row, text="켜기/끄기", command=self.toggle).pack(side="left")
        ttk.Button(row, text="삭제", command=self.delete).pack(side="left", padx=4)
        ttk.Label(f, foreground="#555", justify="left", text=(
            "예) '1번 경고등 AND 2번 경고등 (3초 안)' → 두 경고등이 모두 켜질 때만 경보\n"
            "예) '1번 경고등 OR 2번 경고등' → 둘 중 하나만 켜져도 경보 (이 규칙 이름으로 알림)\n"
            "예) '1번 경고등 AND 1번 통로 연속입장 (3초 안)' → 경고등도 켜지고 연달아 들어갈 때만 경보")).pack(
            anchor="w", pady=(8, 0))
        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="저장", command=self.ok).pack(side="right", padx=4)
        ttk.Button(btns, text="취소", command=self.cancel).pack(side="right")
        self._refresh()

    def _refresh(self):
        from ..combine import rule_text

        self.listbox.delete(0, "end")
        for rule in self.rules:
            self.listbox.insert("end", rule_text(rule, self.cfg))

    def _selected(self):
        sel = self.listbox.curselection()
        return sel[0] if sel and sel[0] < len(self.rules) else None

    def _edit_rule(self, rule):
        res = RuleEditor(self, self.cfg, rule).show()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        return res

    def add(self):
        new_id = max((r.get("id", 0) for r in self.rules), default=0) + 1
        res = self._edit_rule({"id": new_id, "name": f"규칙 {new_id}", "logic": "and", "window_sec": 3})
        if res:
            self.rules.append(res)
            self._refresh()

    def edit(self):
        i = self._selected()
        if i is None:
            return
        res = self._edit_rule(self.rules[i])
        if res:
            self.rules[i] = res
            self._refresh()

    def toggle(self):
        i = self._selected()
        if i is not None:
            self.rules[i]["enabled"] = not self.rules[i].get("enabled", True)
            self._refresh()

    def delete(self):
        i = self._selected()
        if i is not None and messagebox.askyesno("규칙 삭제", "이 규칙을 지울까요?", parent=self):
            del self.rules[i]
            self._refresh()

    def ok(self):
        mode = self.v_mode.get()
        if mode == "rules" and not any(r.get("enabled", True) for r in self.rules):
            if not messagebox.askyesno("경보 조건", "사용 중인 규칙이 없어 경보가 나지 않습니다.\n"
                                       "'ROI 마다 따로'로 저장할까요?", parent=self):
                return
            mode = "each"
        self.result = {"mode": mode, "rules": self.rules}
        self.destroy()
