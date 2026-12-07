"""메인 화면."""
import copy
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

from .. import APP_TITLE, __version__, demo
from .. import geometry as geo
from ..capture import MODE_LABELS
from .. import learn, segment_learn, updates
from ..colorutil import DEFAULT_RED_HSV, hsv_to_hex
from ..config import Config
from ..paths import base_dir, data_dir
from ..overlay import draw_rois
from ..pipeline import Monitor
from ..combine import prune_members
from ..detector import BRIGHT_DEFAULTS, auto_threshold, entry_arrow, guess_entry_dir, white_mask
from .binary_monitor import BinaryMonitorWindow
from .dialogs import AlarmRulesDialog, BrightDialog, EntryDialog, SettingsDialog, SourceDialog, ZoneDialog
from .player import EventPlayer, FileClipSource, LiveClipSource
from .playbar import PlaybackBar
from .telegram_dialog import TelegramDialog

DARK = "#1f2430"
SUB_BG = "#262d3d"
BTN = {"bg": "#2f3646", "fg": "white", "activebackground": "#465066", "activeforeground": "white",
       "relief": "flat", "bd": 0, "padx": 10, "pady": 6, "cursor": "hand2"}
SUB_BTN = dict(BTN, bg="#333c4f", activebackground="#4a5670", padx=8, pady=5)
MENU_LABELS = {"roi": "감지·ROI", "screen": "화면", "manage": "경보·설정"}
MODE_GROUP = {"auto": "roi", "rect": "roi", "free": "roi", "learn": "roi", "bright": "roi", "entry": "roi",
              "line": "roi", "calib": "screen", "crop": "screen"}

TWO_POINT = ("line", "rect", "pick", "entry", "crop", "bright")
FREEHAND = ("free", "learn")

ZOOM_HINT = "   |   🔍 Ctrl+휠(또는 휠): 확대·축소, Ctrl+이동: 정밀 감속, 오른쪽 끌기: 이동, 0 키: 원래 크기"
LOUPE_MODES = ("auto", "learn", "pick", "rect", "free", "calib", "entry", "crop", "bright")  # 커서 옆 돋보기 창을 띄우는 설정
LOUPE_PX = 180   # 돋보기 창 크기(화면 픽셀)
LOUPE_MAG = 6    # 돋보기 배율(영상 1픽셀 → 6픽셀)
LOUPE_HIDE_SCALE = 4.0  # 화면이 이미 이만큼 확대돼 있으면 돋보기 창은 숨김
MAX_ZOOM = 16.0

HINTS = {
    "view": "ROI 오른쪽 클릭 → 설정/복사/이진화 모니터 · 빈 곳 오른쪽 클릭/Ctrl+V → 붙여넣기   |   Space: 알람 해제",
    "auto": "자동 설정 (1번 클릭): 불이 켜진 전구 한가운데를 한 번만 클릭하세요! ROI + 이진화 켜짐/정상 학습을 한 번에 마칩니다 (Esc 취소)",
    "rect": "ROI 박스: 감지할 구역을 드래그해서 네모로 그리세요. Ctrl 누른 채 움직이면 천천히 정밀 이동! (Esc 취소)",
    "free": "자유 ROI (연필): 왼쪽 버튼을 누른 채 연필처럼 테두리를 따라 그리세요. Ctrl 누른 채 이동 = 정밀 감속 (Esc 취소)",
    "learn": "켜짐 학습 (이진화·연필): 켜진 불빛 테두리를 연필처럼 따라 그리면 이진화 기준값·면적이 자동 설정됩니다. Ctrl+이동 = 정밀 감속 (Esc 취소)",
    "pick": "색상 범위 추출(학습 안 된 박스용 기본 색): 불빛 부분을 드래그로 감싸세요 (Esc 취소)",
    "entry": "연속 입장 박스: 게이트 통로(사람이 지나가는 길)를 덮도록 드래그하세요. 통로 하나에 박스 하나. "
             "다 그리면 지나가는 방향(양방향/한 방향)을 고릅니다 (Esc 취소)",
    "line": "통과선: 통로를 가로질러 드래그(또는 두 점 클릭). A쪽→B쪽이 통과 방향 기준이 됩니다 (Esc 취소)",
    "calib": "화면 보정: CCTV 화면(또는 분할화면 한 칸)의 네 모서리를 클릭 (Esc 취소)",
    "bright": "흰색 면적 박스: 경광등(작은 전구)의 흰 부분을 넉넉히 감싸게 드래그 — 불이 꺼진 평소 장면에서 그리세요 (Esc 취소)",
    "crop": "영상 확대: 크게 볼 구역(예: 게이트 주변)을 드래그하세요. 그 구역만 키워서 감시·녹화합니다 (Esc 취소)",
}
HINTS = {k: v + ZOOM_HINT for k, v in HINTS.items()}


def build_version():
    """L540 빌드 때 기록한 VERSION.txt (빌드 날짜·커밋)."""
    try:
        with open(os.path.join(base_dir(), "VERSION.txt"), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def open_path(path):
    if not path or not os.path.exists(path):
        return False
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606 - 사용자가 고른 녹화 파일 열기
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])
    return True


class GateGuardApp:
    def __init__(self, root, config, start_demo=False):
        self.root = root
        self.config = config
        self.ui_q = queue.Queue()
        self.monitor = Monitor(config, ui_queue=self.ui_q)
        self.mode = "view"
        self.draft = []
        self.mouse = None
        self._ctrl_slow = False
        self._raw_mouse = None
        self._eff_mouse = None
        self._roi_clip = None     # 복사한 ROI(영역 + 켜짐 학습 + 설정)
        self.bin_mon = None       # 실시간 ROI 이진화 상태 모니터 창
        self.press_xy = None
        self.view = None  # (scale, ox, oy, w, h): 캔버스 x = ox + 영상 x × scale (확대·이동 포함)
        self.zoom = 1.0           # 화면 확대 배율(휠)
        self.zoom_c = (0.5, 0.5)  # 확대 중심(영상 비율 좌표)
        self._last_shown = None   # 마지막으로 그린 영상(확대·돋보기를 새 프레임 없이 다시 그릴 때)
        self._last_clean = None   # 같은 순간의 원본(글자·박스 없음) — 돋보기·학습 확대 화면용
        self._pan = None
        self._loupe_photo = None
        self._loupe_t = 0.0
        self.photo = None
        self.last_disp = -1
        self.events = []
        self.jobs = {}  # 이벤트 ID → 녹화 중/직후 영상(메모리) — 최근 몇 개만
        self.player = None
        self.banner_until = 0.0
        self.banner_text = ""
        self.blink = False
        self.connecting = False
        self._status_t = 0.0
        self._upd_cache = {}
        self._upd_info = None
        self._upd_asked = None
        self._upd_checking = False
        self._upd_status = None
        self._seg_busy = False
        self._upd_notice = None
        self.frozen = False
        self.frozen_clean = None
        self._frozen_roi_ver = 0
        self.shown_clean = None  # 지금 화면에 보이는 장면(ROI 그리기 전)
        self.learn_target = None  # None = 드래그 위치의 박스(없으면 새로 만듦), 숫자 = 그 박스

        ver = build_version()
        self._is_build = bool(ver)  # L540 에서 빌드한 EXE (소스 실행이면 업데이트 상태 줄을 안 보임)
        root.title(f"{APP_TITLE}  v{__version__}" + (f"   [빌드 {ver}]" if ver else ""))
        root.geometry("1280x760")
        root.minsize(980, 600)
        root.configure(bg=DARK)
        self.lines_on = bool((config["features"] if "features" in config.data else {}).get("lines"))
        self._open_menu = None
        self._menu_btns = {}
        self._sub_bars = {}
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<space>", lambda _e: self.ack_alarm())
        root.bind("<Escape>", lambda _e: self.cancel_draw())
        root.bind("<Key-0>", lambda _e: self.reset_zoom())
        root.bind("<KeyRelease-Control_L>", lambda _e: self._exit_ctrl_slow())
        root.bind("<KeyRelease-Control_R>", lambda _e: self._exit_ctrl_slow())
        root.bind("<Control-c>", lambda _e: self._shortcut_copy())
        root.bind("<Control-C>", lambda _e: self._shortcut_copy())
        root.bind("<Control-v>", lambda _e: self._shortcut_paste())
        root.bind("<Control-V>", lambda _e: self._shortcut_paste())
        for seq in ("<MouseWheel>", "<Control-MouseWheel>", "<Button-4>", "<Button-5>",
                    "<Control-Button-4>", "<Control-Button-5>"):
            root.bind(seq, self.on_wheel)
        self.monitor.start()
        root.after(30, self._tick)
        root.after(400, self._blink)
        root.after(6000, self._check_update)
        if start_demo:
            root.after(300, self.setup_demo)
        elif self.config["source"].get("mode") == "file" and self.config["source"].get("file"):
            root.after(200, lambda: self.connect(self.config["source"]))
        else:
            root.after(300, self.choose_source)

    # ------------------------------------------------------------------ 화면 구성
    def _build(self):
        bar = tk.Frame(self.root, bg=DARK)
        bar.pack(side="top", fill="x")
        self.bar = bar

        def button(parent, text, cmd, style=BTN, side="left", padx=3, pady=6, **kw):
            opts = dict(style)
            opts.update(kw)
            b = tk.Button(parent, text=text, command=cmd, **opts)
            b.pack(side=side, padx=padx, pady=pady)
            return b

        def divider(parent, color="#3c465c", pady=7):
            tk.Frame(parent, width=1, bg=color).pack(side="left", fill="y", padx=7, pady=pady)

        # 항상 보이는 1번째 줄(핵심 조작 + 카테고리 토글 + 오른쪽 업데이트)
        button(bar, "영상 소스", self.choose_source)
        self.btn_arm = button(bar, "▶ 감시 시작", self.toggle_arm, bg="#16803c", activebackground="#1ea34d")
        self.btn_freeze = button(bar, "⏸ 화면 정지", self.toggle_freeze)
        divider(bar)
        for key, label in MENU_LABELS.items():
            self._menu_btns[key] = button(bar, f"{label} ▸", lambda k=key: self._toggle_menu(k), fg="#dce3f0")
        self.btn_update = button(bar, "⟳ 업데이트", self.run_update, side="right", padx=(3, 6), fg="#9fe0ff")

        # 2번째 줄(토글 시에만 드러나는 서브 메뉴 바)
        self.sub_wrap = tk.Frame(self.root, bg=SUB_BG)
        tk.Frame(self.sub_wrap, height=1, bg="#46587a").pack(side="top", fill="x")

        def make_sub(key):
            f = tk.Frame(self.sub_wrap, bg=SUB_BG)
            self._sub_bars[key] = f
            button(f, "✕ 접기", lambda: self._toggle_menu(None), style=SUB_BTN, side="right",
                   padx=(3, 6), pady=5, bg=SUB_BG, fg="#9aa3b5", activebackground="#333c4f")
            return f

        sub_roi = make_sub("roi")
        self.btn_auto = button(sub_roi, "✨ 자동 설정", lambda: self.toggle_mode("auto"),
                               style=SUB_BTN, pady=5, fg="#ffd84d")
        self.btn_rect = button(sub_roi, "■ ROI 박스", lambda: self.toggle_mode("rect"),
                               style=SUB_BTN, pady=5, fg="#ff8a8a")
        self.btn_free = button(sub_roi, "✎ 자유 ROI", lambda: self.toggle_mode("free"),
                               style=SUB_BTN, pady=5, fg="#ff8a8a")
        self.btn_learn = button(sub_roi, "◎ 켜짐 학습", lambda: self.toggle_mode("learn"),
                                style=SUB_BTN, pady=5, fg="#9fe0ff")
        button(sub_roi, "○ 정상 학습", lambda: self.learn_off(None), style=SUB_BTN, pady=5, fg="#9fe0ff")
        self.btn_bright = button(sub_roi, "□ 흰색 면적", lambda: self.toggle_mode("bright"),
                                 style=SUB_BTN, pady=5, fg="#d0f4ff")
        self.btn_entry = button(sub_roi, "▣ 연속 입장", lambda: self.toggle_mode("entry"),
                                style=SUB_BTN, pady=5, fg="#ffb86b")
        if self.lines_on:
            self.btn_line = button(sub_roi, "━ 통과선", lambda: self.toggle_mode("line"),
                                   style=SUB_BTN, pady=5, fg="#ffd84d")
        divider(sub_roi, color="#44506a", pady=6)
        button(sub_roi, "전체 삭제", self.clear_rois, style=SUB_BTN, pady=5, fg="#f0a8a8")

        sub_screen = make_sub("screen")
        self.calib_btn = button(sub_screen, "⊞ 4점 화면 보정", self.start_calib, style=SUB_BTN, pady=5)
        button(sub_screen, "보정 해제", self.clear_calib, style=SUB_BTN, pady=5)
        divider(sub_screen, color="#44506a", pady=6)
        self.btn_crop = button(sub_screen, "⤢ 영상 확대", self.start_crop, style=SUB_BTN, pady=5, fg="#ffd84d")
        button(sub_screen, "🔍 확대 초기화", self.reset_zoom, style=SUB_BTN, pady=5, fg="#c9d1e0")
        divider(sub_screen, color="#44506a", pady=6)
        button(sub_screen, "📊 이진화 모니터", lambda: self.open_binary_monitor(), style=SUB_BTN, pady=5, fg="#7be0ff")

        sub_manage = make_sub("manage")
        button(sub_manage, "시험 경보", self.test_alarm, style=SUB_BTN, pady=5)
        button(sub_manage, "경보 조건", self.open_rules, style=SUB_BTN, pady=5, fg="#ffb3b3")
        self.btn_phone = button(sub_manage, "휴대폰 알림", self.open_telegram, style=SUB_BTN, pady=5, fg="#b3ffb3")
        divider(sub_manage, color="#44506a", pady=6)
        button(sub_manage, "설정", self.open_settings, style=SUB_BTN, pady=5)
        button(sub_manage, "녹화 폴더", lambda: open_path(self.monitor.records_root()), style=SUB_BTN, pady=5)

        main = tk.Frame(self.root, bg=DARK)
        main.pack(side="top", fill="both", expand=True)
        left = tk.Frame(main, bg="black")
        left.pack(side="left", fill="both", expand=True, padx=(6, 3), pady=(0, 6))
        self.canvas = tk.Canvas(left, bg="black", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.img_item = self.canvas.create_image(0, 0, anchor="nw")
        self.playbar = PlaybackBar(left, lambda: self.monitor.source, on_log=self.log, before=self.canvas,
                                   on_learn=self.learn_segment)
        self.placeholder = self.canvas.create_text(
            20, 20, anchor="nw", fill="#9aa3b5", font=("", 14),
            text="영상 소스를 연결하세요  (상단 '영상 소스' 버튼)")
        self.banner = tk.Label(left, text="", bg="#d11f1f", fg="white", font=("", 18, "bold"), pady=8)
        self.notice = tk.Label(left, text="", bg="#3d3b8e", fg="white", font=("", 12, "bold"), padx=12, pady=6,
                               cursor="hand2")
        self.notice.bind("<Button-1>", lambda _e: self.notice.place_forget())
        c = self.canvas
        c.bind("<Button-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", self.on_release)
        c.bind("<Motion>", self.on_motion)
        c.bind("<Leave>", self._on_leave)
        # 확대(돋보기): Ctrl+휠(또는 휠) = 확대·축소(root 바인딩), 오른쪽/가운데 버튼 끌기 = 이동, 오른쪽 클릭(안 끌면) = ROI 메뉴
        for btn in ("2", "3"):
            c.bind(f"<Button-{btn}>", self.on_pan_start)
            c.bind(f"<B{btn}-Motion>", self.on_pan_move)
            c.bind(f"<ButtonRelease-{btn}>", self.on_pan_end)

        side = tk.Frame(main, bg="#eef0f4", width=320)
        side.pack(side="right", fill="y", padx=(3, 6), pady=(0, 6))
        side.pack_propagate(False)
        self.btn_ack = tk.Button(side, text="알람 해제 (Space)", command=self.ack_alarm, bg="#7a1c1c", fg="white",
                                 activebackground="#b32626", activeforeground="white", relief="flat",
                                 font=("", 13, "bold"), pady=8, cursor="hand2")
        self.btn_ack.pack(fill="x", pady=(0, 6))

        colf = ttk.LabelFrame(side, text="빨간불 감지 (기본 색·학습 현황)", padding=6)
        colf.pack(fill="x", pady=(0, 6))
        self.swatch = tk.Label(colf, text="      ", bg=hsv_to_hex(self._target_hsv()), relief="solid", bd=1)
        self.swatch.grid(row=0, column=0, rowspan=2, sticky="ns", padx=(0, 8))
        self.lbl_color = ttk.Label(colf, text="")
        self.lbl_color.grid(row=0, column=1, columnspan=2, sticky="w")
        self.btn_pick = ttk.Button(colf, text="색상 범위 추출", command=lambda: self.toggle_mode("pick"))
        self.btn_pick.grid(row=1, column=1, sticky="w")
        ttk.Button(colf, text="기본 빨강", command=self.reset_color).grid(row=1, column=2, sticky="w", padx=4)
        self._refresh_swatch()

        st = ttk.LabelFrame(side, text="상태", padding=6)
        st.pack(fill="x")
        self.lbl_status = ttk.Label(st, text="", justify="left")
        self.lbl_status.pack(anchor="w")
        cnt = ttk.LabelFrame(side, text="입장 집계 (연속 입장 박스)", padding=6)
        cnt.pack(fill="x", pady=(6, 0))
        self.lbl_counts = ttk.Label(cnt, text="연속 입장 박스 없음", justify="left")
        self.lbl_counts.pack(anchor="w")

        evf = ttk.LabelFrame(side, text="경보 이벤트 (더블클릭: 영상 재생)", padding=6)
        evf.pack(fill="both", expand=True, pady=(6, 0))
        self.ev_list = tk.Listbox(evf, height=10, activestyle="none", selectbackground="#ffcc66",
                                  selectforeground="black")
        sb = ttk.Scrollbar(evf, orient="vertical", command=self.ev_list.yview)
        self.ev_list.configure(yscrollcommand=sb.set)
        self.ev_list.pack(side="top", fill="both", expand=True)
        self.ev_list.bind("<Double-Button-1>", lambda _e: self.replay_selected())
        row = ttk.Frame(evf)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="▶ 영상 재생", command=self.replay_selected).pack(side="left")
        ttk.Button(row, text="사진 보기", command=lambda: self.open_selected("snapshot")).pack(side="left", padx=4)
        ttk.Button(row, text="파일 위치", command=self.open_selected_folder).pack(side="left")

        logf = ttk.LabelFrame(side, text="로그", padding=4)
        logf.pack(fill="x", pady=(6, 0))
        self.log_text = tk.Text(logf, height=7, wrap="word", font=("", 8), state="disabled", bg="#f6f6f6")
        self.log_text.pack(fill="x")

        self.hint = tk.Label(self.root, text=HINTS["view"], anchor="w", bg="#11141b", fg="#c9d1e0", padx=8)
        self.hint.pack(side="bottom", fill="x")

    # ------------------------------------------------------------------ 소스
    def choose_source(self):
        if self.mode != "view":
            self.cancel_draw()
        if self.frozen:
            self.toggle_freeze()
        res = SourceDialog(self.root, self.config["source"], on_demo=True).show()
        if not res:
            return
        if res.get("demo"):
            self.setup_demo()
            return
        src = dict(self.config["source"])
        src.update(res)
        self.connect(src)

    def connect(self, src):
        if self.connecting:
            return
        self.zoom, self.zoom_c = 1.0, (0.5, 0.5)
        self.config["source"] = src
        self.config.save()
        self.connecting = True
        self.canvas.itemconfigure(self.placeholder, text=f"{MODE_LABELS.get(src['mode'], '')} 연결 중…")

        def work():
            ok = self.monitor.set_source(src)
            self.root.after(0, lambda: self._connected(ok))

        threading.Thread(target=work, daemon=True).start()

    def _connected(self, ok):
        self.connecting = False
        if ok:
            self.canvas.itemconfigure(self.placeholder, text="")
            return
        self.canvas.itemconfigure(self.placeholder,
                                  text="영상 소스를 열 수 없습니다. '영상 소스'에서 장치 번호/파일을 확인하세요.")
        messagebox.showerror(
            "영상 소스",
            "영상을 열 수 없습니다.\n\n- USB 카메라/캡처보드가 꽂혀 있는지\n- 다른 프로그램(카메라 앱 등)이 쓰고 있지 않은지\n"
            "- 장치 번호(0, 1, 2…)를 바꿔 보세요", parent=self.root)

    def setup_demo(self):
        path = os.path.join(data_dir("demo"), demo.VIDEO_NAME)
        if not os.path.exists(path):
            self.canvas.itemconfigure(self.placeholder, text="시연용 합성 영상 만드는 중…")
            self.root.update_idletasks()
            demo.make_demo_video(path)
        self.cancel_draw()
        has_rois = bool(self.config["zones"] or self.config["lines"])
        if not has_rois or messagebox.askyesno("시연 모드", "기존 ROI 를 시연용 ROI 로 바꿀까요?", parent=self.root):
            demo.apply_preset(self.config)
            self.config["alarm_logic"] = prune_members(self.config.data)
            self.config.save()
            self.monitor.calib_changed()
            self.monitor.rois_changed()
        src = dict(self.config["source"])
        src.update({"mode": "file", "file": path, "loop": True})
        self.connect(src)
        self.log("시연 모드: 합성 개찰구 영상 (경고등 2회, 같은 방향 연속 통과 → / ← 각 1회)")

    # ------------------------------------------------------------------ 감시
    def toggle_arm(self):
        if not self.monitor.armed:
            if not self.config["zones"] and not (self.lines_on and self.config["lines"]):
                messagebox.showinfo("감시 시작", "먼저 '빨간불 ROI 박스'나 '연속 입장 박스'를 하나 이상 그려 주세요.",
                                    parent=self.root)
                return
            if not self.monitor.notifier.enabled:
                self.log("휴대폰 전송이 꺼져 있습니다. (설정 → 휴대폰 전송)")
            self.monitor.arm(True)
            self.btn_arm.configure(text="■ 감시 중지", bg="#a12a2a", activebackground="#c53434")
        else:
            self.monitor.arm(False)
            self.btn_arm.configure(text="▶ 감시 시작", bg="#16803c", activebackground="#1ea34d")

    def ack_alarm(self):
        self.monitor.ack_alarm()
        self.banner_until = 0.0
        self.banner.place_forget()

    def test_alarm(self):
        if self.monitor.get_display()[0] is None:
            messagebox.showinfo("시험 경보", "영상이 들어온 뒤에 시험할 수 있습니다.", parent=self.root)
            return
        self.monitor.fire_test_event()

    def open_settings(self):
        cfg = self.config.snapshot()
        old_width = cfg.get("work_width")
        res = SettingsDialog(self.root, cfg).show()
        if not res:
            return
        for key in ("detect", "color", "alarm", "record", "work_width", "ui"):
            if key in res:
                self.config[key] = res[key]
        self.config.save()
        self.monitor.reload_settings()
        if res.get("work_width") != old_width:
            self.monitor.calib_changed()
        self._refresh_swatch()
        self.log("설정 저장됨")

    # ------------------------------------------------------------------ ROI 그리기
    def _mode_cursor(self):
        if self.mode in FREEHAND:
            return "pencil"
        if self.mode == "pick":
            return "tcross"
        return "crosshair"

    def _ctrl_scale(self):
        pct = int((self.config.data.get("ui") or {}).get("ctrl_slow_pct", 50))
        if pct not in (25, 50, 75):
            pct = 50
        return pct / 100.0

    def _draw_prec_cursor(self, x, y):
        c = self.canvas
        c.delete("prec_cursor")
        for a, b in (((x - 12, y), (x - 3, y)), ((x + 3, y), (x + 12, y)),
                     ((x, y - 12), (x, y - 3)), ((x, y + 3), (x, y + 12))):
            c.create_line(a[0], a[1], b[0], b[1], fill="#ff2a2a", width=2, tags="prec_cursor")
        c.create_oval(x - 1, y - 1, x + 1, y + 1, fill="#ff2a2a", outline="#ff2a2a", tags="prec_cursor")
        pct = int(round(self._ctrl_scale() * 100))
        y_lbl = 34 if self.zoom > 1.0 else 10
        txt = f"🐢 정밀 이동 {pct}% (Ctrl 누름)"
        c.create_text(11, y_lbl + 1, anchor="nw", text=txt, fill="black", font=("", 10, "bold"), tags="prec_cursor")
        c.create_text(10, y_lbl, anchor="nw", text=txt, fill="#ff8080", font=("", 10, "bold"), tags="prec_cursor")
        c.tag_raise("prec_cursor")

    def _exit_ctrl_slow(self):
        if not self._ctrl_slow:
            return
        self._ctrl_slow = False
        self.canvas.delete("prec_cursor")
        self.canvas.configure(cursor=self._mode_cursor() if self.mode != "view" else "crosshair")

    def _pointer(self, e):
        """Ctrl 키를 누른 채 그리기 모드에서 움직이면 마우스 이동 속도를 설정 비율(75/50/25%)로 감속."""
        ctrl = bool(getattr(e, "state", 0) & 0x4) and self.mode != "view"
        if ctrl:
            if not self._ctrl_slow or self._raw_mouse is None or self._eff_mouse is None:
                self._eff_mouse = (float(e.x), float(e.y))
                self._raw_mouse = (e.x, e.y)
                self._ctrl_slow = True
                self.canvas.configure(cursor="none")
            else:
                dx = e.x - self._raw_mouse[0]
                dy = e.y - self._raw_mouse[1]
                scale = self._ctrl_scale()
                cw = max(1, self.canvas.winfo_width())
                ch = max(1, self.canvas.winfo_height())
                ex = min(max(0.0, self._eff_mouse[0] + dx * scale), float(cw - 1))
                ey = min(max(0.0, self._eff_mouse[1] + dy * scale), float(ch - 1))
                self._eff_mouse = (ex, ey)
                self._raw_mouse = (e.x, e.y)
            ix, iy = int(round(self._eff_mouse[0])), int(round(self._eff_mouse[1]))
            self._draw_prec_cursor(ix, iy)
            return ix, iy
        if self._ctrl_slow:
            self._exit_ctrl_slow()
        self._raw_mouse = (e.x, e.y)
        self._eff_mouse = (float(e.x), float(e.y))
        return e.x, e.y

    def set_mode(self, mode):
        if self.monitor.get_display()[0] is None:
            messagebox.showinfo("ROI", "영상이 들어온 뒤에 그릴 수 있습니다.", parent=self.root)
            return
        self.cancel_draw()
        self.mode = mode
        self.hint.configure(text=HINTS[mode], bg="#3b2f0b" if mode != "calib" else "#0b3b22")
        self.canvas.configure(cursor=self._mode_cursor(),
                              highlightthickness=3, highlightbackground="#f5c518")
        self.canvas.focus_set()
        self._refresh_mode_buttons()
        if self.zoom > 1.0:
            self._rerender()

    def toggle_mode(self, mode):
        """같은 버튼을 다시 누르면 설정 모드를 끝낸다."""
        if self.mode == mode:
            self.cancel_draw()
        elif mode == "learn":
            self.start_learn(None)
        else:
            self.set_mode(mode)

    def _toggle_menu(self, key):
        """상단 메뉴 그룹을 토글(펼치기/접기)한다. 같은 버튼을 다시 누르면 접힌다."""
        if key is None or self._open_menu == key:
            self._open_menu = None
            self.sub_wrap.pack_forget()
        else:
            for k, frame in self._sub_bars.items():
                if k == key:
                    frame.pack(side="top", fill="x")
                else:
                    frame.pack_forget()
            self._open_menu = key
            if self.sub_wrap.winfo_manager() != "pack":
                self.sub_wrap.pack(side="top", fill="x", after=self.bar)
        self._refresh_menu_buttons()

    def _refresh_menu_buttons(self):
        """열려 있는 메뉴 그룹과 설정 중인 모드가 속한 그룹을 상단 토글 버튼에 표시."""
        active_group = MODE_GROUP.get(self.mode)
        for key, btn in self._menu_btns.items():
            label = MENU_LABELS[key]
            opened = (self._open_menu == key)
            arrow = "▾" if opened else "▸"
            if active_group == key and not opened:
                btn.configure(text=f"{label} (설정 중) {arrow}", bg="#f5c518", fg="black",
                              activebackground="#ffd84d", activeforeground="black")
            elif opened:
                btn.configure(text=f"{label} {arrow}", bg="#3d5075", fg="white",
                              activebackground="#4c6391", activeforeground="white")
            else:
                btn.configure(text=f"{label} {arrow}", bg=BTN["bg"], fg="#dce3f0",
                              activebackground=BTN["activebackground"], activeforeground="white")

    def _refresh_mode_buttons(self):
        """지금 어떤 설정을 하는 중인지 해당 버튼을 노랗게 표시."""
        active = {"bg": "#f5c518", "fg": "black", "activebackground": "#ffd84d", "activeforeground": "black"}
        normal_fg = {"auto": "#ffd84d", "rect": "#ff8a8a", "free": "#ff8a8a", "learn": "#9fe0ff", "calib": "white",
                     "entry": "#ffb86b", "crop": "#ffd84d", "bright": "#d0f4ff", "line": "#ffd84d"}
        buttons = {"auto": getattr(self, "btn_auto", None), "rect": getattr(self, "btn_rect", None),
                   "free": getattr(self, "btn_free", None), "learn": getattr(self, "btn_learn", None),
                   "calib": getattr(self, "calib_btn", None), "entry": getattr(self, "btn_entry", None),
                   "crop": getattr(self, "btn_crop", None), "bright": getattr(self, "btn_bright", None),
                   "line": getattr(self, "btn_line", None)}
        for mode, btn in buttons.items():
            if btn is None:
                continue
            if self.mode == mode:
                btn.configure(**active)
                btn.configure(text=btn.cget("text").split("  ")[0] + "  (설정 중)")
            else:
                btn.configure(bg=SUB_BTN["bg"], fg=normal_fg[mode], activebackground=SUB_BTN["activebackground"],
                              activeforeground="white")
                btn.configure(text=(btn.cget("text") or "").split("  ")[0])
        if getattr(self, "btn_pick", None) is not None:
            self.btn_pick.configure(text="▶ 추출 중… (다시 누르면 취소)" if self.mode == "pick" else "색상 범위 추출")
        self._refresh_menu_buttons()

    def cancel_draw(self):
        if self.mode == "calib":
            self.monitor.view_raw = False
            self.monitor.calib_preview = []
        if self.mode == "crop":
            self.monitor.view_base = False
            self.monitor.request_redraw()
        self.mode = "view"
        self.draft = []
        self.press_xy = None
        self.learn_target = None
        self._exit_ctrl_slow()
        self.canvas.delete("draft")
        self._hide_loupe()
        if self.zoom > 1.0:
            self._rerender()
        self.canvas.configure(cursor="crosshair", highlightthickness=0)
        self.hint.configure(text=HINTS["view"], bg="#11141b")
        self._refresh_mode_buttons()

    def start_calib(self):
        if self.mode == "calib":
            self.cancel_draw()
            return
        if self.frozen:
            self.toggle_freeze()
        if self.monitor.get_display()[0] is None:
            messagebox.showinfo("화면 보정", "영상이 들어온 뒤에 보정할 수 있습니다.", parent=self.root)
            return
        if self.config["zones"] or self.config["lines"]:
            ans = messagebox.askyesnocancel(
                "화면 보정", "보정 영역이 바뀌면 기존 ROI 위치가 어긋날 수 있습니다.\n\n"
                "예: ROI 지우고 보정   /   아니오: ROI 유지하고 보정", parent=self.root)
            if ans is None:
                return
            if ans:
                self.config["zones"] = []
                self.config["lines"] = []
                self.config.save()
                self.monitor.rois_changed()
        self.set_mode("calib")
        self.monitor.calib_preview = []
        self.monitor.view_raw = True
        self.last_disp = -1

    # ------------------------------------------------------------------ 영상 확대(구역만 키워서 감시)
    def start_crop(self):
        if self.mode == "crop":
            self.cancel_draw()
            return
        if self.frozen:
            self.toggle_freeze()
        if self.monitor.get_display()[0] is None:
            messagebox.showinfo("영상 확대", "영상이 들어온 뒤에 할 수 있습니다.", parent=self.root)
            return
        if geo.valid_crop(self.config.data.get("crop")):
            ans = messagebox.askyesnocancel(
                "영상 확대", "지금 영상을 확대해서 보고 있습니다.\n\n"
                "[예] 확대 구역 다시 정하기\n[아니오] 확대 해제 (원래 전체 화면으로)\n[취소] 그대로 두기",
                parent=self.root)
            if ans is None:
                return
            if ans is False:
                self.apply_crop(None)
                return
        self.zoom, self.zoom_c = 1.0, (0.5, 0.5)
        self.set_mode("crop")
        self.monitor.view_base = True
        self.monitor.request_redraw()
        self.last_disp = -1

    def _finish_crop(self, p2):
        p1 = self.draft[0]
        x1, y1, x2, y2 = self._norm_rect(p1, p2)
        crop = geo.valid_crop([x1, y1, x2, y2])
        if crop is None:
            return  # 너무 작음(클릭 실수) — 다시 드래그
        raw = self.monitor.raw_size()
        times = 1.0 / max(crop[2] - crop[0], crop[3] - crop[1])
        n = len(self.config["zones"]) + (len(self.config["lines"]) if self.lines_on else 0)
        msg = (f"이 구역을 약 {times:.1f}배로 키워서 감시합니다.\n"
               "(화면 표시·감지·녹화·스냅샷 모두 확대된 화면 기준)\n\n")
        if n:
            msg += (f"이미 그린 박스 {n}개는 새 화면에 맞게 옮깁니다.\n"
                    "빨간불 박스는 새 화면에서 켜짐 학습을 한 번 더 하는 것이 좋습니다.\n\n")
        if raw:
            msg += f"(원본 {raw[0]}×{raw[1]} 중 가로 {int((crop[2] - crop[0]) * raw[0])}픽셀 구역)\n\n"
        msg += "적용할까요?"
        if not messagebox.askyesno("영상 확대", msg, parent=self.root):
            return
        self.apply_crop(crop)

    def apply_crop(self, crop):
        """확대 구역 적용(None = 해제). 기존 ROI 는 새 화면 좌표로 옮김."""
        old = geo.valid_crop(self.config.data.get("crop"))
        crop = geo.valid_crop(crop) if crop is not None else None
        outside = 0
        zones = []
        for z in self.config["zones"]:
            z = dict(z)
            z["points"] = geo.crop_remap(z["points"], old, crop)
            if all(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in z["points"]):
                outside += 1
            zones.append(z)
        lines = []
        for ln in self.config["lines"]:
            ln = dict(ln)
            for key in ("p1", "p2"):
                if key in ln:
                    ln[key] = geo.crop_remap([ln[key]], old, crop)[0]
            lines.append(ln)
        self.config["zones"] = zones
        self.config["lines"] = lines
        self.config["crop"] = crop
        self.config.save()
        self.monitor.view_base = False
        self.monitor.calib_changed()
        self.monitor.rois_changed()
        if self.mode == "crop":
            self.cancel_draw()
        self.zoom, self.zoom_c = 1.0, (0.5, 0.5)
        if crop:
            self.log(f"영상 확대 적용: 약 {1.0 / max(crop[2] - crop[0], crop[3] - crop[1]):.1f}배 "
                     "(⤢ 영상 확대 버튼으로 다시 정하거나 해제)")
        else:
            self.log("영상 확대 해제: 전체 화면으로")
        if outside:
            self.log(f"확대 구역 밖으로 나간 박스 {outside}개 — 화면에 안 보입니다. 지우거나 확대 구역을 넓히세요.")

    def clear_calib(self):
        self.config["calib"] = None
        self.config["crop"] = None
        self.config.save()
        self.monitor.calib_changed()
        self.log("화면 보정 해제")

    def clear_rois(self):
        if not (self.config["zones"] or self.config["lines"]):
            return
        if messagebox.askyesno("ROI 삭제", "ROI 영역·연속 입장 박스를 모두 지울까요?\n"
                               "(이 ROI 를 쓰는 경보 규칙도 정리됩니다)",
                               parent=self.root):
            self.config["zones"] = []
            self.config["lines"] = []
            self.config["alarm_logic"] = prune_members(self.config.data)
            self.config.save()
            self.monitor.rois_changed()

    def _to_norm(self, x, y):
        if not self.view:
            return None
        s, ox, oy, w, h = self.view
        nx = (x - ox) / (w * s)
        ny = (y - oy) / (h * s)
        if not (-0.02 <= nx <= 1.02 and -0.02 <= ny <= 1.02):
            return None
        return [min(1.0, max(0.0, round(nx, 4))), min(1.0, max(0.0, round(ny, 4)))]

    def _to_canvas(self, p):
        s, ox, oy, w, h = self.view
        return ox + p[0] * w * s, oy + p[1] * h * s

    def on_press(self, e):
        x, y = self._pointer(e)
        self.mouse = (x, y)
        p = self._to_norm(x, y)
        if p is None or self.mode == "view":
            return
        if self.mode == "auto":
            self._finish_auto_setup(p)
            return
        if self.mode in FREEHAND:
            self.draft = [p]
            self.press_xy = (x, y)
        elif self.mode in TWO_POINT:
            if not self.draft:
                self.draft = [p]
                self.press_xy = (x, y)
            else:
                self._finish_two_point(p)
                return
        elif self.mode == "calib":
            self.draft.append(p)
            self.monitor.calib_preview = list(self.draft)
            if len(self.draft) == 4:
                self._finish_calib()
                return
        self._redraw_draft()
        self._update_loupe()

    def on_drag(self, e):
        x, y = self._pointer(e)
        self.mouse = (x, y)
        if self.mode in FREEHAND and self.draft:
            p = self._to_norm(x, y)
            if p is not None and self.view:
                lx, ly = self._to_canvas(self.draft[-1])
                if (x - lx) ** 2 + (y - ly) ** 2 >= 9 and len(self.draft) < 2000:
                    self.draft.append(p)
            self._redraw_draft()
        elif self.mode in TWO_POINT:
            self._redraw_draft()
        now = time.time()
        if now - self._loupe_t >= 0.015:
            self._loupe_t = now
            self._update_loupe()
        elif not getattr(self, "_loupe_pending", False):
            self._loupe_pending = True
            self.root.after(25, self._loupe_trailing)

    def on_release(self, e):
        x, y = self._pointer(e)
        self.mouse = (x, y)
        if self.mode in FREEHAND:
            if self.draft:
                p = self._to_norm(x, y)
                if p is not None and p != self.draft[-1]:
                    self.draft.append(p)
                if self.mode == "free":
                    self._finish_free()
                else:
                    self._finish_learn_free()
            self.press_xy = None
            return
        if self.mode not in TWO_POINT or len(self.draft) != 1 or self.press_xy is None:
            return
        if abs(x - self.press_xy[0]) + abs(y - self.press_xy[1]) > 15:
            p = self._to_norm(x, y)
            if p is not None:
                self._finish_two_point(p)
        self.press_xy = None

    def on_motion(self, e):
        x, y = self._pointer(e)
        self.mouse = (x, y)
        if (self.mode in TWO_POINT or self.mode == "calib") and self.draft:
            self._redraw_draft()
        now = time.time()
        if now - self._loupe_t >= 0.015:
            self._loupe_t = now
            self._update_loupe()
        elif not getattr(self, "_loupe_pending", False):  # 마우스를 멈춘 마지막 위치도 반영
            self._loupe_pending = True
            self.root.after(25, self._loupe_trailing)

    def on_right(self, e):
        if self.mode != "view" or not self.view:
            return
        hit = self._hit_test(e.x, e.y)
        if hit:
            self._roi_menu(hit, e)
        elif self._roi_clip is not None:
            p = self._to_norm(e.x, e.y)
            if p is not None:
                menu = tk.Menu(self.root, tearoff=0)
                cname = self._roi_clip.get("name", "ROI")
                menu.add_command(label=f"📋 여기에 붙여넣기 ({cname})",
                                 command=lambda pt=p: self.paste_roi(pt))
                try:
                    menu.tk_popup(e.x_root, e.y_root)
                finally:
                    menu.grab_release()

    def _finish_two_point(self, p2):
        if self.mode in ("pick", "learn") and self.view:
            s, _ox, _oy, w, h = self.view
            p1 = self.draft[0]
            if abs(p2[0] - p1[0]) * w * s < 4 or abs(p2[1] - p1[1]) * h * s < 4:
                return
        {"rect": self._finish_rect, "learn": self._finish_learn, "pick": self._finish_pick,
         "entry": self._finish_entry, "crop": self._finish_crop,
         "bright": self._finish_bright}.get(self.mode, self._finish_line)(p2)

    def _finish_rect(self, p2):
        p1 = self.draft[0]
        if self.view:
            s, _ox, _oy, w, h = self.view
            if abs(p2[0] - p1[0]) * w * s < 5 or abs(p2[1] - p1[1]) * h * s < 5:
                return
        x1, x2 = sorted((p1[0], p2[0]))
        y1, y2 = sorted((p1[1], p2[1]))
        zid = self.config.next_id("zones")
        zone = {"id": zid, "name": f"ROI {zid}", "mode": "color",
                "points": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]}
        self.config["zones"] = self.config["zones"] + [zone]
        self.config.save()
        self.monitor.rois_changed()
        self.log(f"ROI {zid} 추가 (현장 불빛 색은 '켜짐 학습'·'색상 추출', 또는 오른쪽 클릭 → 흰색 면적으로 변경)")
        self.cancel_draw()

    def _finish_free(self):
        """연필로 자유롭게 그린 테두리를 닫힌 다각형 ROI 로 저장한다."""
        if len(self.draft) < 3 or not self.view:
            self.draft = []
            self.canvas.delete("draft")
            return
        cpts = [self._to_canvas(p) for p in self.draft]
        xs, ys = [p[0] for p in cpts], [p[1] for p in cpts]
        if max(xs) - min(xs) < 4 or max(ys) - min(ys) < 4:
            self.draft = []
            self.canvas.delete("draft")
            return
        size = self.monitor.work_size() or (int(self.view[3]), int(self.view[4]))
        ww, wh = max(1, int(size[0])), max(1, int(size[1]))
        pts_px = geo.to_px(self.draft, ww, wh).reshape(-1, 1, 2)
        simp = cv2.approxPolyDP(pts_px, 1.0, True)
        poly_px = simp.reshape(-1, 2) if len(simp) >= 3 else pts_px.reshape(-1, 2)
        norm_pts = [[min(1.0, max(0.0, round(float(x) / ww, 4))),
                     min(1.0, max(0.0, round(float(y) / wh, 4)))] for x, y in poly_px]
        if len(norm_pts) < 3 or cv2.countNonZero(geo.poly_mask(norm_pts, ww, wh)) < 4:
            self.draft = []
            self.canvas.delete("draft")
            self.log("자유 ROI 영역이 너무 작습니다. 조금 더 넓게 그려 주세요.", to_file=False)
            return
        zid = self.config.next_id("zones")
        zone = {"id": zid, "name": f"ROI {zid}", "mode": "color", "points": norm_pts}
        self.config["zones"] = self.config["zones"] + [zone]
        self.config.save()
        self.monitor.rois_changed()
        self.log(f"ROI {zid} 추가 (자유 영역 {len(norm_pts)}점 — 오른쪽 클릭으로 흰색 면적·감시 조건 설정)")
        self.cancel_draw()

    def _finish_entry(self, p2):
        p1 = self.draft[0]
        if self.view:
            s, _ox, _oy, w, h = self.view
            if abs(p2[0] - p1[0]) * w * s < 20 or abs(p2[1] - p1[1]) * h * s < 20:
                return  # 너무 작음(클릭 실수)
        x1, y1, x2, y2 = self._norm_rect(p1, p2)
        zid = self.config.next_id("zones")
        n = sum(1 for z in self.config["zones"] if z.get("mode") == "entry") + 1
        pts = [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
        zone = {"id": zid, "name": f"{n}번 통로 연속입장", "mode": "entry", "points": pts,
                "direction": guess_entry_dir(pts), "bidirectional": True, "min_people": 2,
                "window_sec": float(self.config["detect"].get("tailgate_sec", 1.3)), "split_merged": True}
        self.cancel_draw()
        res = EntryDialog(self.root, zone, new=True).show()
        if res:
            zone = res
        self.config["zones"] = self.config["zones"] + [zone]
        self.config["alarm_logic"] = prune_members(self.config.data)
        self.config.save()
        self.monitor.rois_changed()
        self.log(f"{zone['name']} 추가: {self._entry_text(zone)}  (박스를 오른쪽 클릭하면 다시 설정)")

    # ------------------------------------------------------------------ 흰색 면적 박스
    def _bright_measure(self, zone):
        """지금 장면에서 zone 박스의 (흰색 px, 박스 면적, 자동 기준값)."""
        clean = self._clean_quiet()
        size = self.monitor.work_size()
        if clean is None or not size:
            return None
        x1, y1, x2, y2 = self._zone_px_rect(zone, *size)
        if x2 <= x1 or y2 <= y1:
            return None
        mask = geo.poly_mask(zone["points"], *size)[y1:y2, x1:x2]
        thr = zone.get("bright_thr") or auto_threshold(clean, (x1, y1, x2, y2), mask)
        binary = white_mask(clean, (x1, y1, x2, y2), mask, thr)
        return int(cv2.countNonZero(binary)), float(max(1, cv2.countNonZero(mask))), int(thr)

    def _finish_bright(self, p2):
        p1 = self.draft[0]
        if self.view:
            s, _ox, _oy, w, h = self.view
            if abs(p2[0] - p1[0]) * w * s < 5 or abs(p2[1] - p1[1]) * h * s < 5:
                return  # 너무 작음(클릭 실수)
        x1, y1, x2, y2 = self._norm_rect(p1, p2)
        zid = self.config.next_id("zones")
        n = sum(1 for z in self.config["zones"] if z.get("mode") == "bright") + 1
        zone = {"id": zid, "name": f"흰색 {n}", "mode": "bright",
                "points": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]], "light_mode": "any", "hold_sec": 0.3,
                "bright_ratio": BRIGHT_DEFAULTS["bright_ratio"], "bright_add": BRIGHT_DEFAULTS["bright_add"]}
        m = self._bright_measure(zone)
        if m is not None:  # 그린 지금 장면 = 평소, 기준값은 자동(Otsu)
            zone["bright_thr"] = m[2]
            zone["bright_base_frac"] = round(m[0] / m[1], 6)
        self.cancel_draw()
        res = BrightDialog(self.root, zone, self._clean_quiet, self.monitor.work_size, new=True,
                           default_occlude=self.config["color"].get("occlude_pct", 50)).show()
        if res:
            zone = res
        self.config["zones"] = self.config["zones"] + [zone]
        self.config.save()
        self.monitor.rois_changed()
        self.log(f"{zone['name']} 추가: {self._bright_text(zone)}  (박스 오른쪽 클릭 → 흰색 면적 설정)")

    @staticmethod
    def _bright_text(zone):
        ratio = zone.get("bright_ratio", BRIGHT_DEFAULTS["bright_ratio"])
        add = zone.get("bright_add", BRIGHT_DEFAULTS["bright_add"])
        base = "학습함" if zone.get("bright_base_frac") is not None else "자동"
        return (f"밝기 {zone.get('bright_thr', BRIGHT_DEFAULTS['bright_thr'])} 이상 = 흰색, "
                f"평소({base})의 {ratio:g}배·+{add}px 이상 넓어지면 경보")

    def edit_bright(self, rid):
        zone = next((z for z in self.config["zones"] if z["id"] == rid), None)
        if zone is None:
            return
        res = BrightDialog(self.root, zone, self._clean_quiet, self.monitor.work_size,
                           default_occlude=self.config["color"].get("occlude_pct", 50)).show()
        if not res:
            return
        self._update_item("zones", rid, lambda it: it.update(res))
        self.log(f"{res['name']}: {self._bright_text(res)}")

    def relearn_bright(self, rid):
        zone = next((z for z in self.config["zones"] if z["id"] == rid), None)
        m = self._bright_measure(zone) if zone else None
        if m is None:
            return
        frac = round(m[0] / m[1], 6)
        self._update_item("zones", rid, lambda it: it.update(bright_base_frac=frac))
        self.log(f"{zone['name']}: 지금 장면을 평소로 학습 — 흰색 {m[0]}픽셀")

    def to_bright(self, rid):
        """빨간불(색) 박스를 흰색 면적 감지로 바꾸기(색 학습은 그대로 보관)."""
        zone = next((z for z in self.config["zones"] if z["id"] == rid), None)
        if zone is None:
            return
        z = dict(zone, mode="bright")
        z.setdefault("bright_ratio", BRIGHT_DEFAULTS["bright_ratio"])
        z.setdefault("bright_add", BRIGHT_DEFAULTS["bright_add"])
        m = self._bright_measure(z)
        if m is not None:
            z.setdefault("bright_thr", m[2])
            z.setdefault("bright_base_frac", round(m[0] / m[1], 6))
        res = BrightDialog(self.root, z, self._clean_quiet, self.monitor.work_size, new=True,
                           default_occlude=self.config["color"].get("occlude_pct", 50)).show()
        if not res:
            return
        self._update_item("zones", rid, lambda it: it.update(res))
        self.log(f"{res['name']}: 흰색 면적 감지로 변경 — {self._bright_text(res)}")

    @staticmethod
    def _entry_text(zone):
        way = "양방향" if zone.get("bidirectional") else "한 방향"
        return (f"{way} {entry_arrow(zone)}, 같은 방향으로 {zone.get('window_sec', 1.3):g}초 안 "
                f"{zone.get('min_people', 2)}명 이상이면 경보")

    def edit_entry(self, rid):
        zone = next((z for z in self.config["zones"] if z["id"] == rid), None)
        if zone is None:
            return
        res = EntryDialog(self.root, zone).show()
        if not res:
            return
        self._update_item("zones", rid, lambda it: it.update(res))
        self.log(f"{res['name']}: {self._entry_text(res)}")

    # ------------------------------------------------------------------ 색상·학습
    def _target_hsv(self):
        return self.config["color"].get("target_hsv") or DEFAULT_RED_HSV

    def _refresh_swatch(self):
        hsv = self._target_hsv()
        self.swatch.configure(bg=hsv_to_hex(hsv))
        zones = [z for z in self.config["zones"] if z.get("mode", "color") in ("bright", "color")]
        learned = sum(1 for z in zones if z.get("bright_on_frac") is not None or (z.get("learn") or {}).get("on"))
        offs = sum(1 for z in zones if z.get("bright_base_frac") is not None or (z.get("learn") or {}).get("off"))
        text = f"{learn.hue_name(hsv)}  H {hsv[0]} S {hsv[1]} V {hsv[2]}"
        text += f"\n이진화·학습: 켜짐 {learned}/{len(zones)}박스, 정상 {offs}/{len(zones)}박스"
        self.lbl_color.configure(text=text)

    def start_pick(self):
        """기본 감지 색(학습 안 된 박스용)을 범위 드래그로 추출."""
        self.set_mode("pick")

    def start_learn(self, zone_id=None):
        """켜짐 학습: 켜진 경고등을 범위 드래그 → 색 범위 + 형태 학습."""
        self.set_mode("learn")
        if self.mode != "learn":
            return
        self.learn_target = zone_id
        if zone_id is not None:
            self.hint.configure(text=f"[ROI {zone_id}] " + HINTS["learn"])

    def toggle_freeze(self):
        self.frozen = not self.frozen
        if self.frozen:
            self.frozen_clean = self.shown_clean if self.shown_clean is not None else self.monitor.get_clean()
            self._frozen_roi_ver = self.monitor.roi_version  # 이후 ROI 가 바뀌면 멈춘 장면에 다시 그림
            self._last_clean = self.frozen_clean
            self.btn_freeze.configure(text="▶ 화면 재생", bg="#8a5a00")
            self.log("화면 정지 (감시는 계속됩니다)", to_file=False)
        else:
            self.frozen_clean = None
            self.btn_freeze.configure(text="⏸ 화면 정지", bg=BTN["bg"])
            self.last_disp = -1

    def _clean_quiet(self):
        """지금 보고 있는 장면(글자·박스 없음). 없으면 None — 알림 창 없이(미리보기용)."""
        return self.frozen_clean if self.frozen else self.shown_clean

    def _current_clean(self):
        clean = self.frozen_clean if self.frozen else self.shown_clean
        if clean is None:
            messagebox.showinfo("학습", "영상이 들어온 뒤에 할 수 있습니다.", parent=self.root)
        return clean

    @staticmethod
    def _norm_rect(p1, p2):
        x1, x2 = sorted((p1[0], p2[0]))
        y1, y2 = sorted((p1[1], p2[1]))
        return x1, y1, x2, y2

    def _zone_px_rect(self, zone, w, h):
        pts = np.round(geo.to_px(zone["points"], w, h)).astype(np.int32)
        x, y, bw, bh = cv2.boundingRect(pts)
        return max(0, x), max(0, y), min(w, x + bw), min(h, y + bh)

    def _finish_pick(self, p2):
        clean = self._current_clean()
        if clean is None:
            return
        h, w = clean.shape[:2]
        x1, y1, x2, y2 = self._norm_rect(self.draft[0], p2)
        region = clean[int(y1 * h):max(int(y1 * h) + 1, int(y2 * h)), int(x1 * w):max(int(x1 * w) + 1, int(x2 * w))]
        model = learn.color_model_from_region(region)
        if model is None:
            messagebox.showinfo("색상 범위 추출", "선택한 범위에서 색이 있는 불빛을 찾지 못했습니다.\n"
                                "불이 켜진 장면에서 불빛을 감싸 주세요.", parent=self.root)
            return
        col = dict(self.config["color"])
        col["target_hsv"] = model["hsv"]
        col["h_tol"], col["s_tol"], col["v_tol"] = model["tol"]
        self.config["color"] = col
        self.config.save()
        self.monitor.rois_changed()
        self._refresh_swatch()
        self.log(f"기본 감지 색: {learn.hue_name(model['hsv'])} H {model['hsv'][0]}±{model['tol'][0]} "
                 f"S {model['hsv'][1]} V {model['hsv'][2]} ({hsv_to_hex(model['hsv'])})")
        self.cancel_draw()
        if self.frozen:
            self.toggle_freeze()

    def _finish_auto_setup(self, p):
        """원클릭 전구 자동 설정: 켜진 전구 위를 한 번 클릭하면 ROI + 이진화 켜짐/정상 학습까지 자동 완성."""
        clean = self._current_clean()
        if clean is None:
            return
        src = self.monitor.source
        off_finder = None
        if src is not None and getattr(src, "is_file", False):
            path = str(src.cfg.get("file", ""))
            cur_t = float(getattr(src, "pos_sec", 0.0))
            to_work = self.monitor._make_work

            def off_finder(roi_rect, on_mask):
                return learn.find_off_frame_in_video(path, cur_t, to_work, roi_rect, on_mask, clean)

        zone, stats, err = learn.auto_setup_from_click(clean, p, off_finder=off_finder)
        if zone is None:
            messagebox.showinfo("자동 설정", err, parent=self.root)
            return
        if stats["auto_off"]:
            off_txt = (f"· 정상(꺼짐) 자동 학습: 완료 ✓  "
                       f"(평소 {stats['off_white']}px → 경보 기준 {stats['need']:.0f}px 이상)")
        else:
            off_txt = ("· 정상(꺼짐): 감시 중 자동 측정  "
                       "(바로 고정하려면 불 꺼졌을 때 '○ 정상 학습' 클릭)")
        msg = (f"✨ 전구 자동 설정 완료 (이진화)\n\n"
               f"· 찾은 전구 크기: {stats['bulb_w']}×{stats['bulb_h']} px (맞춤 다각형 ROI {stats['points']}점)\n"
               f"· 밝기 기준값: {stats['thr']} 이상 = 흰색\n"
               f"· 켜짐 흰색 면적: {stats['on_white']} px\n"
               f"{off_txt}\n\n이대로 추가할까요?")
        if not messagebox.askyesno("✨ 자동 설정", msg, parent=self.root):
            return
        zid = self.config.next_id("zones")
        zone["id"] = zid
        zone["name"] = f"자동 ROI {zid}"
        h, w = clean.shape[:2]
        zx1, zy1, zx2, zy2 = self._zone_px_rect(zone, w, h)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        if zx2 > zx1 and zy2 > zy1:
            learn.save_png(os.path.join(learn.learn_dir(), f"zone{zid}_on_{stamp}.png"), clean[zy1:zy2, zx1:zx2])
            if stats.get("off_bgr") is not None:
                off_name = f"zone{zid}_off_{stamp}.png"
                learn.save_png(os.path.join(learn.learn_dir(), off_name), stats["off_bgr"][zy1:zy2, zx1:zx2])
                zone["learn"] = {"off": off_name}
        self.config["zones"] = self.config["zones"] + [zone]
        self.config.save()
        self.monitor.rois_changed()
        self._refresh_swatch()
        extra = f", 경보 {stats['need']:.0f}px↑" if stats["need"] is not None else " (평소 자동 측정)"
        self.log(f"✨ {zone['name']} 자동 설정 완료: 기준값 {stats['thr']}, 켜짐 {stats['on_white']}px{extra}")
        self.cancel_draw()
        if self.frozen:
            self.toggle_freeze()

    def _finish_learn_free(self):
        """연필로 자유롭게 그린 켜짐 학습 영역에서 색·형태를 학습한다."""
        if len(self.draft) < 3 or not self.view:
            self.draft = []
            self.canvas.delete("draft")
            return
        cpts = [self._to_canvas(p) for p in self.draft]
        xs, ys = [p[0] for p in cpts], [p[1] for p in cpts]
        if max(xs) - min(xs) < 4 or max(ys) - min(ys) < 4:
            self.draft = []
            self.canvas.delete("draft")
            return
        clean = self._current_clean()
        if clean is None:
            self.draft = []
            self.canvas.delete("draft")
            return
        h, w = clean.shape[:2]
        nxs = [p[0] for p in self.draft]
        nys = [p[1] for p in self.draft]
        nx1, nx2 = min(nxs), max(nxs)
        ny1, ny2 = min(nys), max(nys)
        poly_mask = geo.poly_mask(self.draft, w, h)
        if cv2.countNonZero(poly_mask) < 3:
            self.draft = []
            self.canvas.delete("draft")
            self.log("켜짐 학습 영역이 너무 작습니다. 조금 더 넓게 그려 주세요.", to_file=False)
            return
        self._apply_learn_region(clean, (nx1, ny1, nx2, ny2), poly_mask=poly_mask)

    def _finish_learn(self, p2):
        clean = self._current_clean()
        if clean is None:
            return
        self._apply_learn_region(clean, self._norm_rect(self.draft[0], p2), poly_mask=None)

    def _apply_learn_region(self, clean, norm_box, poly_mask=None):
        """켜짐 학습(이진화 기준): 연필로 고른 켜진 불빛 영역으로 이진화 밝기 기준값·켜짐 면적을 자동 설정."""
        h, w = clean.shape[:2]
        nx1, ny1, nx2, ny2 = norm_box
        cx, cy = (nx1 + nx2) / 2, (ny1 + ny2) / 2
        zones = [z for z in self.config["zones"] if z.get("mode", "color") in ("bright", "color")]
        zone = None
        if self.learn_target is not None:
            zone = next((z for z in zones if z["id"] == self.learn_target), None)
        if zone is None:
            for z in reversed(zones):
                poly = np.array(z["points"], np.float32)
                if cv2.pointPolygonTest(poly, (float(cx), float(cy)), False) >= 0:
                    zone = z
                    break
        created = False
        if zone is None:
            pad_x = max((nx2 - nx1) * 0.5, 10 / w)
            pad_y = max((ny2 - ny1) * 0.5, 10 / h)
            bx1, by1 = max(0.0, nx1 - pad_x), max(0.0, ny1 - pad_y)
            bx2, by2 = min(1.0, nx2 + pad_x), min(1.0, ny2 + pad_y)
            zid = self.config.next_id("zones")
            zone = {"id": zid, "name": f"ROI {zid}", "mode": "bright",
                    "points": [[round(bx1, 4), round(by1, 4)], [round(bx2, 4), round(by1, 4)],
                               [round(bx2, 4), round(by2, 4)], [round(bx1, 4), round(by2, 4)]]}
            self.config["zones"] = self.config["zones"] + [zone]
            created = True
        zx1, zy1, zx2, zy2 = self._zone_px_rect(zone, w, h)
        roi_mask = geo.poly_mask(zone["points"], w, h)[zy1:zy2, zx1:zx2]
        if poly_mask is None:
            poly_mask = np.zeros((h, w), np.uint8)
            cv2.rectangle(poly_mask, (int(nx1 * w), int(ny1 * h)), (int(nx2 * w), int(ny2 * h)), 255, -1)
        upd, stats, err = learn.learn_bright_on(clean, (zx1, zy1, zx2, zy2), roi_mask, poly_mask, zone)
        if upd is None:
            if created:
                self.config["zones"] = [z for z in self.config["zones"] if z["id"] != zone["id"]]
            self.draft = []
            self.canvas.delete("draft")
            messagebox.showinfo("켜짐 학습 (이진화)", err, parent=self.root)
            return
        if stats["off_px"] is not None:
            off_line = (f"· 평소(꺼짐): {stats['off_px']:.0f}px → 경보 기준 {stats['need']:.0f}px 이상 "
                        f"({stats['ratio']:g}배 / +{stats['add']}px)")
        else:
            off_line = "· 평소(꺼짐): 미학습 (불 꺼진 장면에서 '○ 정상 상태 학습'을 눌러 주세요)"
        detail = (f"{zone['name']} 켜짐 학습 (이진화)\n\n"
                  f"· 밝기 기준값: {stats['thr']} 이상 = 흰색\n"
                  f"· 켜짐 흰색 면적: {stats['on_white']}px (ROI의 {stats['on_pct']:.1%})\n"
                  f"{off_line}\n\n이대로 적용할까요?")
        if not messagebox.askyesno("켜짐 학습 (이진화)", detail, parent=self.root):
            if created:
                self.config["zones"] = [z for z in self.config["zones"] if z["id"] != zone["id"]]
            self.cancel_draw()
            return

        stamp = time.strftime("%Y%m%d_%H%M%S")
        learn.save_png(os.path.join(learn.learn_dir(), f"zone{zone['id']}_on_{stamp}.png"), clean[zy1:zy2, zx1:zx2])
        self._update_item("zones", zone["id"], lambda it: it.update(upd))
        self.log(f"{zone['name']} 켜짐 학습(이진화): 기준값 {stats['thr']}, 켜짐 흰색 {stats['on_white']}px"
                 + (f", 경보 {stats['need']:.0f}px↑" if stats["need"] is not None else "")
                 + (" (ROI 자동 생성)" if created else ""))
        self.cancel_draw()
        if self.frozen:
            self.toggle_freeze()
        if stats["off_px"] is None:
            self.log("팁: 불이 꺼진 평소 장면에서 '○ 정상 상태 학습'을 누르면 경보 기준이 자동으로 맞춰집니다.")

    # ------------------------------------------------------------------ 영상 구간으로 점멸 자동 학습
    def learn_segment(self, zone_id=None):
        """재생 막대에서 고른 구간(A~B)을 분석해 깜빡이는 불빛의 점멸 조건·켜짐/정상 학습을 자동으로."""
        src = self.monitor.source
        if src is None or not getattr(src, "is_file", False):
            messagebox.showinfo("구간으로 점멸 학습", "영상 파일 소스에서 쓸 수 있습니다.\n"
                                "경광등이 깜빡이는 장면이 있는 영상 파일을 열어 주세요.", parent=self.root)
            return
        if not src._ab_valid():
            messagebox.showinfo(
                "구간으로 점멸 학습",
                "먼저 아래 재생 막대에서 경광등이 깜빡이는 구간을 고르세요.\n\n"
                "· 타임라인을 마우스 오른쪽 버튼으로 누른 채 끌기\n· 또는 'A 지점'·'B 지점' 버튼\n\n"
                f"깜빡임이 3번 이상 들어가게, {segment_learn.MAX_SEG_SEC:.0f}초 이하로.", parent=self.root)
            return
        work_size = self.monitor.work_size()
        if work_size is None or self._seg_busy:
            return
        zone = None
        roi = None
        if zone_id is not None:
            zone = next((z for z in self.config["zones"] if z["id"] == zone_id), None)
            if zone is None or zone.get("mode", "color") not in ("bright", "color"):
                return
            x1, y1, x2, y2 = self._zone_px_rect(zone, *work_size)
            mx, my = max(6, (x2 - x1) // 2), max(6, (y2 - y1) // 2)  # 박스보다 조금 넓게 봄
            roi = (max(0, x1 - mx), max(0, y1 - my), min(work_size[0], x2 + mx), min(work_size[1], y2 + my))
        a, b = src.ab
        path = str(src.cfg.get("file", ""))
        to_work = self.monitor._make_work
        self._seg_busy = True
        where = zone["name"] if zone else "화면 전체"
        self.log(f"구간 분석 시작: {a:.1f}~{b:.1f}초, {where}")
        self.show_notice(f"구간 분석 중… ({a:.1f}~{b:.1f}초, {where})  잠시만 기다리세요", sec=120)

        def progress(p):
            self.root.after(0, lambda: self.notice.configure(
                text=f"구간 분석 중… {p * 100:.0f}%  ({a:.1f}~{b:.1f}초, {where})"))

        def work():
            results, err = None, None
            try:
                lamps = segment_learn.analyze(path, a, b, to_work, work_size, roi=roi, progress=progress)
                results = []
                for lamp in lamps:
                    on = segment_learn.read_frame(path, lamp["on_frame"], to_work)
                    off = (segment_learn.read_frame(path, lamp["off_frame"], to_work)
                           if lamp["off_frame"] is not None else None)
                    if on is not None:
                        results.append((lamp, on, off))
            except segment_learn.SegmentError as exc:
                err = str(exc)
            except Exception as exc:  # noqa: BLE001 - 분석 실패는 안내만
                err = f"분석 중 오류: {exc!r}"
            self.root.after(0, lambda: self._segment_done(zone_id, a, b, results, err, work_size))

        threading.Thread(target=work, name="segment-learn", daemon=True).start()

    def _segment_done(self, zone_id, a, b, results, err, work_size):
        self._seg_busy = False
        self.notice.place_forget()
        if err or not results:
            messagebox.showinfo("구간으로 점멸 학습", err or "깜빡이는 불빛을 찾지 못했습니다.", parent=self.root)
            self.log(f"구간 분석: {(err or '불빛 없음').splitlines()[0]}")
            return
        stamp = time.strftime("%Y%m%d_%H%M%S")
        plans, saved_all, notes = [], [], []
        next_id = self.config.next_id("zones")
        cand_zones = [z for z in self.config["zones"] if z.get("mode", "color") in ("bright", "color")]
        for i, (lamp, on, off) in enumerate(results):
            bx, by, bw, bh = lamp["bbox"]
            cx, cy = (bx + bw / 2) / work_size[0], (by + bh / 2) / work_size[1]
            target = None
            if zone_id is not None:
                target = next((z for z in cand_zones if z["id"] == zone_id), None)
            else:
                for z in cand_zones:
                    if cv2.pointPolygonTest(np.array(z["points"], np.float32), (float(cx), float(cy)), False) >= 0:
                        target = z
                        break
            created = target is None
            if created:
                target = {"id": next_id, "name": f"자동 ROI {next_id}", "mode": "bright",
                          "points": segment_learn.box_points(lamp["bbox"], work_size)}
                next_id += 1
            target = dict(target)
            settings, text = segment_learn.blink_settings(lamp)
            target.update(settings)
            try:
                upd, saved, st = segment_learn.learn_lamp_bright(lamp, on, off, target, work_size, stamp=f"{stamp}_{i}")
            except segment_learn.SegmentError as exc:
                notes.append(f"■ {target['name']}: {exc}")
                continue
            saved_all += saved
            target.update(upd)
            ver = segment_learn.verify(target, lamp, on, off, self.config["color"], self.config["detect"])
            plans.append((target, created, text, st, ver))
            if zone_id is not None:
                break  # 박스를 지정했으면 가장 뚜렷한 불빛 하나만
        if not plans:
            messagebox.showinfo("구간으로 점멸 학습", "\n".join(notes) or "학습하지 못했습니다.", parent=self.root)
            return
        lines = [f"분석 구간: {a:.1f}~{b:.1f}초 ({b - a:.1f}초)  [이진화 기준]", ""]
        for target, created, text, st, ver in plans:
            need_s = f" → 경보 {st['need']:.0f}px↑" if st.get("need") is not None else ""
            off_s = f" / 평소 {st['off_white']}px" if st.get("off_white") is not None else ""
            lines.append(f"■ {target['name']}" + ("  (새 ROI)" if created else "")
                         + f" — 기준값 {st['thr']}, 켜짐 {st['on_white']}px{off_s}{need_s}")
            lines += ["   " + t for t in text.splitlines()]
            fired = (f"경보 남 ✓ (구간 {ver['fired_at'] - a:.1f}초 지점)" if ver["fired_at"] is not None
                     else "경보 안 남 ✗ (구간을 더 길게 골라 보세요)")
            lit_on = "켜짐 ✓" if ver["lit_on"] else "못 알아봄 ✗"
            lit_off = "꺼짐 ✓" if not ver["lit_off"] else "켜짐으로 봄 ✗"
            lines.append(f"   확인: 켜진 장면 {lit_on} · 꺼진 장면 {lit_off} · 이 구간을 다시 돌리면 {fired}")
            lines.append("")
        lines += notes
        lines.append("이대로 적용할까요? (이진화 켜짐/정상 학습 + 점멸 감시 조건)")
        if not messagebox.askyesno("구간으로 점멸 학습 — 결과", "\n".join(lines), parent=self.root):
            for path in saved_all:
                try:
                    os.remove(path)
                except OSError:
                    pass
            self.log("구간 학습 취소")
            return
        zones = [dict(z) for z in self.config["zones"]]
        for target, created, _text, _sample, _ver in plans:
            if created:
                zones.append(target)
            else:
                zones = [target if z["id"] == target["id"] else z for z in zones]
        self.config["zones"] = zones
        self.config.save()
        self.monitor.rois_changed()
        self._refresh_swatch()
        for target, created, text, _sample, _ver in plans:
            new = " (새 박스)" if created else ""
            self.log(f"구간 학습 적용: {target['name']}{new} — {text.splitlines()[-1].strip('→ ')}")

    def learn_off(self, zone_id=None):
        """정상(꺼짐) 상태 학습(이진화 기준): 지금 화면을 ROI 별 평소 흰색 면적·배경 밝기로 저장."""
        clean = self._current_clean()
        if clean is None:
            return
        zones = [z for z in self.config["zones"] if z.get("mode", "color") in ("bright", "color")
                 and (zone_id is None or z["id"] == zone_id)]
        if not zones:
            messagebox.showinfo("정상 상태 학습", "먼저 ROI 박스나 자유 ROI 를 그리세요.", parent=self.root)
            return
        target = "모든 ROI" if zone_id is None else zones[0]["name"]
        if not messagebox.askyesno(
                "정상 상태 학습 (이진화)", f"지금 화면을 {target}의 '평소(꺼짐)' 이진화 기준으로 기억합니다.\n\n"
                "경고등이 꺼져 있고, 사람이 ROI 를 가리지 않은 장면인가요?", parent=self.root):
            return
        h, w = clean.shape[:2]
        summary = []
        for z in zones:
            x1, y1, x2, y2 = self._zone_px_rect(z, w, h)
            if x2 <= x1 or y2 <= y1:
                continue
            roi_mask = geo.poly_mask(z["points"], w, h)[y1:y2, x1:x2]
            upd, stats = learn.learn_bright_off(clean, (x1, y1, x2, y2), roi_mask, z)
            if upd is None:
                continue
            name = f"zone{z['id']}_off.png"
            learn.save_png(os.path.join(learn.learn_dir(), name), clean[y1:y2, x1:x2])
            self._update_item(
                "zones", z["id"],
                lambda it, u=upd, n=name: (it.update(u), it.update(learn={**(it.get("learn") or {}), "off": n})),
                notify=False,
            )
            summary.append(f"{z['name']}(기준값 {stats['thr']}, 평소 {stats['off_white']}px → 경보 {stats['need']:.0f}px↑)")
        self.config.save()
        self.monitor.rois_changed()
        self._refresh_swatch()
        self.log("정상 상태 학습(이진화) 완료: " + (", ".join(summary) if summary else f"{len(zones)}개"))
        if self.frozen:
            self.toggle_freeze()

    def reset_learning(self, zone_id):
        self._update_item("zones", zone_id, lambda it: it.pop("learn", None))
        self.log(f"ROI {zone_id} 학습 초기화")

    def reset_color(self):
        col = dict(self.config["color"])
        col["target_hsv"] = list(DEFAULT_RED_HSV)
        col["h_tol"], col["s_tol"], col["v_tol"] = 12, 90, 90
        self.config["color"] = col
        self.config.save()
        self.monitor.rois_changed()
        self._refresh_swatch()
        self.log("기본 감지 색을 빨강으로 되돌림")

    def _finish_line(self, p2):
        p1 = self.draft[0]
        if self.view:
            s, _ox, _oy, w, h = self.view
            if np.hypot((p2[0] - p1[0]) * w * s, (p2[1] - p1[1]) * h * s) < 12:
                return
        lid = self.config.next_id("lines")
        self.config["lines"] = self.config["lines"] + [
            {"id": lid, "name": f"통과선 {lid}", "p1": p1, "p2": p2, "allowed": "both"}]
        self.config.save()
        self.monitor.rois_changed()
        self.log(f"통과선 {lid} 추가 (오른쪽 클릭으로 허용 방향 설정)")
        self.cancel_draw()

    def _finish_calib(self):
        pts = geo.order_quad(self.draft).tolist()
        self.config["calib"] = [[round(x, 4), round(y, 4)] for x, y in pts]
        self.config["crop"] = None  # 보정 화면이 바뀌면 확대 구역도 다시
        self.config.save()
        self.monitor.view_raw = False
        self.monitor.calib_preview = []
        self.monitor.calib_changed()
        self.log("화면 보정 완료")
        self.mode = "view"
        self.draft = []
        self.canvas.delete("draft")
        self.canvas.configure(highlightthickness=0)
        self.hint.configure(text=HINTS["view"], bg="#11141b")
        self._refresh_mode_buttons()

    def _redraw_draft(self):
        c = self.canvas
        c.delete("draft")
        if not self.view or not self.draft:
            return
        pts = [self._to_canvas(p) for p in self.draft]
        color = {"rect": "#ff4d4d", "free": "#ff4d4d", "line": "#ffd84d", "calib": "#33dd66", "learn": "#5ad1ff",
                 "pick": "#ffffff", "entry": "#ff9b3d", "crop": "#ffd84d", "bright": "#00dcff"}.get(self.mode, "white")
        if self.mode in FREEHAND:
            if len(pts) >= 2:
                flat = [v for xy in pts for v in xy]
                c.create_line(*flat, fill=color, width=2, tags="draft")
                guide = "#a0e8ff" if self.mode == "learn" else "#ff9999"
                c.create_line(pts[-1][0], pts[-1][1], pts[0][0], pts[0][1],
                              fill=guide, width=1, dash=(4, 4), tags="draft")
            x0, y0 = pts[0]
            c.create_oval(x0 - 3, y0 - 3, x0 + 3, y0 + 3, fill="#ffd84d", outline="black", tags="draft")
            c.tag_raise("loupe")
            c.tag_raise("prec_cursor")
            return
        if self.mode in ("rect", "pick", "entry", "crop", "bright"):
            if self.mouse:
                (x1, y1), (x2, y2) = pts[0], self.mouse
                c.create_rectangle(x1, y1, x2, y2, outline=color, width=2, dash=(6, 3), tags="draft")
                c.tag_raise("loupe")
                c.tag_raise("prec_cursor")
            return
        if self.mouse and self.mode in ("line", "calib"):
            pts_line = pts + [self.mouse]
        else:
            pts_line = pts
        if len(pts_line) >= 2:
            flat = [v for xy in pts_line for v in xy]
            c.create_line(*flat, fill=color, width=2, dash=(6, 3), tags="draft")
        for i, (x, y) in enumerate(pts):
            c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=color, outline="black", tags="draft")
            if self.mode == "calib":
                c.create_text(x + 10, y - 10, text=str(i + 1), fill=color, font=("", 12, "bold"), tags="draft")

    def _hit_test(self, x, y):
        for ln in reversed(self.config["lines"] if self.lines_on else []):
            a = self._to_canvas(ln["p1"])
            b = self._to_canvas(ln["p2"])
            if geo.dist_point_segment((x, y), a, b) <= 10:
                return ("lines", ln["id"])
        hits = []
        for z in self.config["zones"]:
            poly = np.array([self._to_canvas(p) for p in z["points"]], np.float32)
            if cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0:
                hits.append((abs(cv2.contourArea(poly)), z["id"]))
        if hits:  # 겹치면 작은 박스(예: 통로 박스 안의 경고등 박스)를 고른다
            return ("zones", min(hits)[1])
        return None

    def _roi_menu(self, hit, e):
        kind, rid = hit
        item = next((it for it in self.config[kind] if it["id"] == rid), None)
        if item is None:
            return
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=item.get("name", ""), state="disabled")
        menu.add_separator()
        click_pt = self._to_norm(e.x, e.y)

        def add_clip_items(allow_learn_paste=False):
            menu.add_separator()
            menu.add_command(label="📋 복사 (영역 + 학습·설정)", command=lambda: self.copy_roi(rid))
            if self._roi_clip is not None:
                cname = self._roi_clip.get("name", "ROI")
                menu.add_command(label=f"📋 여기에 붙여넣기 ({cname})",
                                 command=lambda pt=click_pt: self.paste_roi(pt))
                has_learn = (self._roi_clip.get("bright_thr") is not None
                             or self._roi_clip.get("bright_on_frac") is not None
                             or bool((self._roi_clip.get("learn") or {}).get("on")))
                if allow_learn_paste and has_learn:
                    menu.add_command(label=f"◎ '{cname}'의 학습값만 이 ROI에 붙여넣기",
                                     command=lambda: self.paste_learn_to(rid))

        if kind == "zones" and item.get("mode") == "bright":
            menu.add_command(label="📊 이진화 상태 모니터 창 열기", command=lambda: self.open_binary_monitor(rid))
            menu.add_command(label="흰색 면적 설정… (밝기 기준값·평소·몇 배)", command=lambda: self.edit_bright(rid))
            menu.add_command(label="◎ 켜짐 학습 (이진화·연필)…" + ("  ✓" if item.get("bright_on_frac") is not None else ""),
                             command=lambda: self.start_learn(rid))
            menu.add_command(label="영상 구간(A~B)으로 점멸 자동 학습…", command=lambda: self.learn_segment(rid))
            menu.add_command(label="○ 정상 상태 학습 (이진화 평소)" + ("  ✓" if item.get("bright_base_frac") is not None else ""),
                             command=lambda: self.learn_off(rid))
            menu.add_command(label="이름 변경…", command=lambda: self._rename(kind, rid))
            add_clip_items(allow_learn_paste=True)
            menu.add_separator()
            menu.add_command(label="빨간불(색상) 감지로 되돌리기", command=lambda: self._set_zone_mode(rid, "color"))
            menu.add_command(label="삭제", command=lambda: self._delete(kind, rid))
            try:
                menu.tk_popup(e.x_root, e.y_root)
            finally:
                menu.grab_release()
            return
        if kind == "zones" and item.get("mode") == "entry":
            menu.add_command(label="연속 입장 조건 설정… (양방향/한 방향·몇 초 안 몇 명)",
                             command=lambda: self.edit_entry(rid))
            menu.add_command(label="이름 변경…", command=lambda: self._rename(kind, rid))
            add_clip_items(allow_learn_paste=False)
            menu.add_separator()
            menu.add_command(label="삭제", command=lambda: self._delete(kind, rid))
            try:
                menu.tk_popup(e.x_root, e.y_root)
            finally:
                menu.grab_release()
            return
        if kind == "zones":
            menu.add_command(label="📊 이진화 상태 모니터 창 열기", command=lambda: self.open_binary_monitor(rid))
            menu.add_command(label="감시 조건 설정… (점등/점멸·학습)", command=lambda: self.edit_zone(rid))
        menu.add_command(label="이름 변경…", command=lambda: self._rename(kind, rid))
        if kind == "zones":
            mvar = tk.StringVar(value=item.get("mode", "color"))
            self._menu_mode_var = mvar
            menu.add_separator()
            menu.add_radiobutton(label="감지 방식: 빨간불(색상)", value="color", variable=mvar,
                                 command=lambda: self._set_zone_mode(rid, "color"))
            menu.add_radiobutton(label="감지 방식: 움직임(침입)", value="motion", variable=mvar,
                                 command=lambda: self._set_zone_mode(rid, "motion"))
            menu.add_command(label="감지 방식: 흰색 면적(밝기 이진화)로 바꾸기…", command=lambda: self.to_bright(rid))
            menu.add_separator()
            lc = item.get("learn") or {}
            menu.add_command(label="◎ 켜짐 학습 (이진화·연필)…",
                             command=lambda: self.start_learn(rid))
            menu.add_command(label="영상 구간(A~B)으로 점멸 자동 학습…", command=lambda: self.learn_segment(rid))
            menu.add_command(label="○ 정상 상태 학습 (이진화 평소)" + ("  ✓" if lc.get("off") else ""),
                             command=lambda: self.learn_off(rid))
            if lc:
                menu.add_command(label="학습 초기화", command=lambda: self.reset_learning(rid))
            add_clip_items(allow_learn_paste=(item.get("mode", "color") == "color"))
        if kind == "lines":
            var = tk.StringVar(value=item.get("allowed", "both"))
            self._menu_var = var
            for value, label in (("both", "양방향 허용 (꼬리물기만 감지)"), ("AtoB", "A→B 만 허용 (반대는 역방향 경보)"),
                                 ("BtoA", "B→A 만 허용 (반대는 역방향 경보)")):
                menu.add_radiobutton(label=label, value=value, variable=var,
                                     command=lambda v=value: self._set_allowed(rid, v))
        menu.add_separator()
        menu.add_command(label="삭제", command=lambda: self._delete(kind, rid))
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()

    def _update_item(self, kind, rid, fn, notify=True):
        items = [dict(it) for it in self.config[kind]]
        for it in items:
            if it["id"] == rid:
                fn(it)
        self.config[kind] = items
        if notify:
            self.config.save()
            self.monitor.rois_changed()
            self._refresh_swatch()

    # ------------------------------------------------------------------ ROI 복사·붙여넣기 & 이진화 모니터
    @staticmethod
    def _zone_center(points):
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0

    @staticmethod
    def _shift_zone(zone, dx, dy):
        z = copy.deepcopy(zone)
        pts = z.get("points") or []
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            dx = max(-min(xs), min(1.0 - max(xs), float(dx)))
            dy = max(-min(ys), min(1.0 - max(ys), float(dy)))
            z["points"] = [[round(min(1.0, max(0.0, p[0] + dx)), 4),
                            round(min(1.0, max(0.0, p[1] + dy)), 4)] for p in pts]
        lc = z.get("learn")
        if isinstance(lc, dict):
            lc.pop("off", None)  # 새 위치의 정상 배경은 다르므로 제외
            shifted_on = []
            for sample in (lc.get("on") or []):
                s = copy.deepcopy(sample)
                sh = s.get("shape")
                if isinstance(sh, dict) and "cx" in sh and "cy" in sh:
                    sh["cx"] = min(1.0, max(0.0, float(sh["cx"]) + dx))
                    sh["cy"] = min(1.0, max(0.0, float(sh["cy"]) + dy))
                shifted_on.append(s)
            if shifted_on:
                lc["on"] = shifted_on
            else:
                z.pop("learn", None)
        return z

    def copy_roi(self, rid):
        zone = next((z for z in self.config["zones"] if z["id"] == rid), None)
        if zone is None:
            return
        self._roi_clip = copy.deepcopy(zone)
        n_on = len(((zone.get("learn") or {}).get("on")) or [])
        if zone.get("mode") == "bright" or zone.get("bright_on_frac") is not None:
            extra = f" · 이진화 기준값 {zone.get('bright_thr', '-')} 포함"
        elif n_on:
            extra = f" · 켜짐 학습 {n_on}개 포함"
        else:
            extra = ""
        self.log(f"ROI 복사됨: {zone.get('name', f'ROI {rid}')}{extra} "
                 "(붙여넣을 곳에서 오른쪽 클릭 → 여기에 붙여넣기, 또는 Ctrl+V)")

    def paste_roi(self, target_norm=None):
        if self._roi_clip is None or not self._roi_clip.get("points"):
            return
        ox, oy = self._zone_center(self._roi_clip["points"])
        if target_norm is not None:
            dx, dy = target_norm[0] - ox, target_norm[1] - oy
        else:
            dx, dy = 0.03, 0.03
        z = self._shift_zone(self._roi_clip, dx, dy)
        zid = self.config.next_id("zones")
        z["id"] = zid
        base_name = (self._roi_clip.get("name") or "ROI").replace(" (복사)", "")
        z["name"] = f"{base_name} (복사)"
        self.config["zones"] = self.config["zones"] + [z]
        self.config["alarm_logic"] = prune_members(self.config.data)
        self.config.save()
        self.monitor.rois_changed()
        self._refresh_swatch()
        n_on = len(((z.get("learn") or {}).get("on")) or [])
        extra = f" (켜짐 학습 {n_on}개 포함 — 새 위치에서 정상 상태 학습을 한 번 눌러 주세요)" if n_on else ""
        self.log(f"ROI 붙여넣기: {z['name']}{extra}")

    def paste_learn_to(self, rid):
        if self._roi_clip is None:
            return
        target = next((z for z in self.config["zones"] if z["id"] == rid), None)
        if target is None or target.get("mode", "color") not in ("bright", "color"):
            return
        src = self._roi_clip
        if src.get("mode") == "bright" or src.get("bright_on_frac") is not None:
            keys = ("mode", "bright_thr", "bright_ratio", "bright_add", "bright_on_frac", "bright_on_val",
                    "bright_on_med", "bright_on_p90", "light_mode", "hold_sec", "blink_count", "blink_window",
                    "occlude_pct")
            upd = {k: copy.deepcopy(src[k]) for k in keys if k in src}
            upd["mode"] = "bright"
            self._update_item("zones", rid, lambda it: it.update(upd))
            self.log(f"{target.get('name', f'ROI {rid}')}: 이진화 학습값 붙여넣기 완료 "
                     "(새 위치에서 '○ 정상 상태 학습'을 한 번 눌러 주세요)")
            return
        src_on = ((src.get("learn") or {}).get("on")) or []
        if not src_on:
            return
        sx, sy = self._zone_center(src["points"])
        tx, ty = self._zone_center(target["points"])
        dx, dy = tx - sx, ty - sy
        shifted = []
        for sample in src_on:
            s = copy.deepcopy(sample)
            sh = s.get("shape")
            if isinstance(sh, dict) and "cx" in sh and "cy" in sh:
                sh["cx"] = min(1.0, max(0.0, float(sh["cx"]) + dx))
                sh["cy"] = min(1.0, max(0.0, float(sh["cy"]) + dy))
            shifted.append(s)

        def apply(it):
            lc = dict(it.get("learn") or {})
            lc["on"] = (list(lc.get("on") or []) + shifted)[-learn.MAX_ON_SAMPLES:]
            it["learn"] = lc

        self._update_item("zones", rid, apply)
        self.log(f"{target.get('name', f'ROI {rid}')}: 켜짐 학습 {len(shifted)}개 붙여넣기 완료")

    def _typing_focused(self):
        return isinstance(self.root.focus_get(), (tk.Entry, tk.Text, ttk.Entry, ttk.Spinbox))

    def _shortcut_copy(self):
        if self._typing_focused() or self.mode != "view":
            return
        if self.mouse and self.view:
            hit = self._hit_test(*self.mouse)
            if hit and hit[0] == "zones":
                self.copy_roi(hit[1])
                return
        if self.config["zones"]:
            self.copy_roi(self.config["zones"][-1]["id"])

    def _shortcut_paste(self):
        if self._typing_focused() or self.mode != "view" or self._roi_clip is None:
            return
        pt = self._to_norm(*self.mouse) if (self.mouse and self.view) else None
        self.paste_roi(pt)

    def open_binary_monitor(self, zone_id=None):
        """설정된 ROI 의 이진화 상태 변화를 실시간으로 보는 별도 창을 연다."""
        if self.bin_mon is not None and self.bin_mon.winfo_exists():
            if zone_id is not None:
                self.bin_mon.select_zone(zone_id)
            else:
                self.bin_mon.lift()
            return
        self.bin_mon = BinaryMonitorWindow(
            self.root,
            get_zones=lambda: self.config["zones"],
            get_frame=self._clean_quiet,
            get_size=self.monitor.work_size,
            get_rules=lambda: self.monitor.rules,
            on_edit=self.edit_zone,
            initial_id=zone_id,
        )

    # ------------------------------------------------------------------ 감시 조건·경보 조건
    def edit_zone(self, rid):
        zone = next((z for z in self.config["zones"] if z["id"] == rid), None)
        if zone is None:
            return
        if zone.get("mode") == "entry":
            self.edit_entry(rid)
            return
        if zone.get("mode") == "bright":
            self.edit_bright(rid)
            return
        res = ZoneDialog(self.root, zone, self.config["color"]).show()
        if not res:
            return
        self._update_item("zones", rid, lambda it: it.update(res["zone"]))
        modes = {"any": "점등·점멸", "steady": "점등", "blink": "점멸"}
        z = res["zone"]
        self.log(f"{z['name']} 감시 조건: {modes.get(z.get('light_mode'), '')}"
                 + (f" ({z['blink_window']:g}초 안 {z['blink_count']}번)" if z.get("light_mode") == "blink" else ""))
        action = res.get("action")
        if action == "learn_on":
            self.start_learn(rid)
        elif action == "learn_off":
            self.learn_off(rid)
        elif action == "reset_learning" and messagebox.askyesno("학습 초기화", "이 박스의 학습을 지울까요?", parent=self.root):
            self.reset_learning(rid)

    def open_rules(self):
        if not self.config["zones"]:
            messagebox.showinfo("경보 조건", "먼저 ROI 박스나 연속 입장 박스를 그려 주세요.", parent=self.root)
            return
        snap = self.config.snapshot()
        if not self.lines_on:
            snap["lines"] = []
        res = AlarmRulesDialog(self.root, snap).show()
        if not res:
            return
        self.config["alarm_logic"] = res
        self.config.save()
        self.monitor.rois_changed()
        self.log(self._logic_status())

    # ------------------------------------------------------------------ 휴대폰 알림
    def _phone_status(self, n):
        from ..notifier import parse_chat_ids

        people = len(parse_chat_ids(n.get("telegram_chat_id")))
        if n.get("telegram_enabled") and n.get("telegram_token") and people:
            return f"휴대폰 알림: 텔레그램 ON ({people}명)"
        return "휴대폰 알림: OFF (위쪽 '휴대폰 알림'에서 설정)"

    def open_telegram(self):
        res = TelegramDialog(self.root, self.config["notify"], frame_getter=self.monitor.get_clean).show()
        if not res:
            return
        self.config["notify"] = res
        self.config.save()
        self.monitor.reload_settings()
        self.log(self._phone_status(res))

    def _logic_status(self):
        logic = self.config["alarm_logic"] if "alarm_logic" in self.config.data else {}
        rules = [r for r in logic.get("rules", []) if r.get("enabled", True)]
        if logic.get("mode") == "rules" and rules:
            return f"경보 방식: 조합 규칙 {len(rules)}개"
        return "경보 방식: ROI 마다 따로"

    def _set_zone_mode(self, rid, mode):
        self._update_item("zones", rid, lambda it: it.update(mode=mode))
        names = {"color": "빨간불(색상)", "motion": "움직임(침입)", "bright": "흰색 면적"}
        self.log(f"ROI {rid} 감지 방식: {names.get(mode, mode)}")

    def _rename(self, kind, rid):
        item = next((it for it in self.config[kind] if it["id"] == rid), None)
        if item is None:
            return
        name = simpledialog.askstring("이름 변경", "새 이름 (예: 3번 게이트, 장애인 통로)", initialvalue=item.get("name", ""),
                                      parent=self.root)
        if name:
            self._update_item(kind, rid, lambda it: it.update(name=name.strip()))

    def _set_allowed(self, rid, value):
        self._update_item("lines", rid, lambda it: it.update(allowed=value))
        self.log(f"통과선 {rid} 허용 방향: {value}")

    def _delete(self, kind, rid):
        if messagebox.askyesno("삭제", "이 ROI 를 삭제할까요?", parent=self.root):
            self.config[kind] = [it for it in self.config[kind] if it["id"] != rid]
            self.config["alarm_logic"] = prune_members(self.config.data)
            self.config.save()
            self.monitor.rois_changed()

    # ------------------------------------------------------------------ 주기 갱신
    def _tick(self):
        try:
            self._drain_queue()
            self._update_video()
            now = time.time()
            if now - getattr(self, "_play_t", 0.0) > 0.2:
                self._play_t = now
                self.playbar.refresh()
            if now - self._status_t > 0.5:
                self._status_t = now
                self._update_status()
        finally:
            self.root.after(30, self._tick)

    def _drain_queue(self):
        for _ in range(50):
            try:
                item = self.ui_q.get_nowait()
            except queue.Empty:
                return
            kind = item[0]
            if kind == "event":
                self._on_event(item[1], item[2] if len(item) > 2 else None)
            elif kind == "clip":
                for ev in self.events:
                    if ev["id"] == item[1]:
                        ev["clip"] = item[2]
            elif kind == "log":
                self.log(item[1], to_file=False)

    def _on_event(self, ev, job=None):
        if job is not None:
            self.jobs[ev["id"]] = job
            for old in list(self.jobs)[:-4]:  # 메모리 보호: 최근 4개만 메모리 재생
                self.jobs.pop(old, None)
            if self.config["record"].get("auto_play", True):
                self.play_event(ev, job)
        self.events.insert(0, ev)
        del self.events[300:]
        stamp = time.strftime("%H:%M:%S", time.localtime(ev["t"]))
        short = ev["kind"].split(" (")[0]
        self.ev_list.insert(0, f"{stamp}  {short}  ·  {ev['name']}")
        self.ev_list.itemconfigure(0, foreground="#b00020" if ev["type"] != "test" else "#555")
        if self.ev_list.size() > 300:
            self.ev_list.delete(300, "end")
        self.banner_text = f"⚠ {short}  —  {ev['name']}   {stamp}"
        self.banner_until = time.time() + max(4.0, float(self.config["alarm"].get("duration_sec", 6)))

    def _update_video(self):
        if self.frozen:
            self._update_frozen()
            return
        frame, clean, did = self.monitor.get_frame_pair()
        if frame is None or did == self.last_disp:
            return
        self.last_disp = did
        self.shown_clean = clean
        self._last_clean = clean
        self._show_frame(frame)

    def _update_frozen(self):
        """화면 정지 중 ROI 를 그리거나 지우면 멈춘 장면 위에 바로 다시 그린다 (감시는 계속 진행 중)."""
        ver = self.monitor.roi_version
        if self.frozen_clean is None or ver == self._frozen_roi_ver:
            return
        self._frozen_roi_ver = ver
        self._last_clean = self.frozen_clean
        disp = self.frozen_clean.copy()
        lines = self.config["lines"] if self.lines_on else []
        try:
            draw_rois(disp, self.config["zones"], lines, self.monitor.rules, time.time(), self.config["color"])
        except Exception:  # noqa: BLE001 - 규칙을 새로 만드는 중이면 상태 없이 그림
            disp = self.frozen_clean.copy()
            draw_rois(disp, self.config["zones"], lines, None, time.time(), self.config["color"])
        self._show_frame(disp)

    def _clean_like(self, frame):
        """frame 과 같은 장면의 원본(글자·박스 없음). 없으면 None."""
        clean = self._last_clean
        return clean if clean is not None and clean.shape == frame.shape else None

    def _show_frame(self, frame):
        """영상을 캔버스에 그린다. 확대(zoom>1)면 확대 중심 주변만 크게.
        켜짐 학습·색 추출 중 확대하면 글자·박스가 불빛을 가리지 않게 원본을 보여 준다."""
        self._last_shown = frame
        if self.zoom > 1.0 and self.mode in ("learn", "pick"):
            frame = self._clean_like(frame) if self._clean_like(frame) is not None else frame
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        h, w = frame.shape[:2]
        base = min(cw / w, ch / h)
        if self.zoom <= 1.0:
            s = base
            nw, nh = max(1, int(w * s)), max(1, int(h * s))
            ox, oy = (cw - nw) // 2, (ch - nh) // 2
            interp = cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR
            img = cv2.resize(frame, (nw, nh), interpolation=interp)
            pos = (ox, oy)
        else:
            s = base * self.zoom
            vw, vh = min(w, cw / s), min(h, ch / s)
            x0 = min(max(0.0, self.zoom_c[0] * w - vw / 2), w - vw)
            y0 = min(max(0.0, self.zoom_c[1] * h - vh / 2), h - vh)
            self.zoom_c = ((x0 + vw / 2) / w, (y0 + vh / 2) / h)
            ox = ((cw - w * s) / 2 if w * s < cw else 0.0) - x0 * s
            oy = ((ch - h * s) / 2 if h * s < ch else 0.0) - y0 * s
            # 픽셀 i 가 캔버스 [ox + i·s, ox + (i+1)·s) 에 오도록(좌표 변환과 같은 기준)
            m = np.float32([[s, 0, ox + 0.5 * s - 0.5], [0, s, oy + 0.5 * s - 0.5]])
            interp = cv2.INTER_NEAREST if s >= 3 else cv2.INTER_LINEAR
            img = cv2.warpAffine(frame, m, (cw, ch), flags=interp, borderMode=cv2.BORDER_CONSTANT)
            pos = (0, 0)
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        self.photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.canvas.itemconfigure(self.img_item, image=self.photo)
        self.canvas.coords(self.img_item, *pos)
        new_view = (s, ox, oy, w, h)
        if new_view != self.view:
            self.view = new_view
            self._redraw_draft()
        self._zoom_label()
        self.canvas.tag_raise("draft")
        if self.mode in LOUPE_MODES:
            self._update_loupe()
        else:
            self.canvas.tag_raise("loupe")
        if self._ctrl_slow:
            self.canvas.tag_raise("prec_cursor")

    # ------------------------------------------------------------------ 확대(돋보기)
    def _rerender(self):
        if self._last_shown is not None:
            self._show_frame(self._last_shown)
        else:
            self._update_loupe()

    def _zoom_label(self):
        c = self.canvas
        c.delete("zoomlbl")
        if self.zoom > 1.0:
            text = f"🔍 {self.zoom:.1f}배   Ctrl+휠: 확대·축소 · 오른쪽 끌기: 이동 · 0 키: 원래 크기"
            if self.mode in ("learn", "pick"):
                text += "   (학습용 원본 화면: 글자·박스 숨김)"
            c.create_text(11, 11, anchor="nw", text=text, fill="black", font=("", 11, "bold"), tags="zoomlbl")
            c.create_text(10, 10, anchor="nw", text=text, fill="#ffd84d", font=("", 11, "bold"), tags="zoomlbl")

    def zoom_at(self, x, y, zoom):
        """캔버스 (x, y) 아래의 영상 지점을 그 자리에 둔 채 배율을 바꾼다."""
        if not self.view or self._last_shown is None:
            return
        zoom = min(MAX_ZOOM, max(1.0, zoom))
        if abs(zoom - self.zoom) < 1e-6:
            return
        s, ox, oy, w, h = self.view
        fx = min(max((x - ox) / s, 0.0), float(w))
        fy = min(max((y - oy) / s, 0.0), float(h))
        self.zoom = zoom
        if zoom <= 1.0:
            self.zoom_c = (0.5, 0.5)
        else:
            cw = max(1, self.canvas.winfo_width())
            ch = max(1, self.canvas.winfo_height())
            s2 = min(cw / w, ch / h) * zoom
            vw, vh = min(w, cw / s2), min(h, ch / s2)
            padx = (cw - w * s2) / 2 if w * s2 < cw else 0.0
            pady = (ch - h * s2) / 2 if h * s2 < ch else 0.0
            x0 = (padx - (x - fx * s2)) / s2
            y0 = (pady - (y - fy * s2)) / s2
            self.zoom_c = ((x0 + vw / 2) / w, (y0 + vh / 2) / h)
        self._rerender()

    def reset_zoom(self):
        if self.zoom != 1.0:
            self.zoom = 1.0
            self.zoom_c = (0.5, 0.5)
            self._rerender()

    def on_wheel(self, e):
        c = self.canvas
        xr, yr = getattr(e, "x_root", None), getattr(e, "y_root", None)
        if xr is not None and yr is not None:
            if c.winfo_containing(xr, yr) is not c:
                return
            cx = xr - c.winfo_rootx()
            cy = yr - c.winfo_rooty()
        else:
            cx, cy = e.x, e.y
        if self._ctrl_slow and self._eff_mouse is not None:
            cx, cy = int(round(self._eff_mouse[0])), int(round(self._eff_mouse[1]))
        self.mouse = (cx, cy)
        up = getattr(e, "delta", 0) > 0 or getattr(e, "num", 0) == 4
        self.zoom_at(cx, cy, self.zoom * (1.25 if up else 0.8))
        return "break"

    def on_pan_start(self, e):
        self._pan = {"x": e.x, "y": e.y, "c": self.zoom_c, "moved": False}

    def on_pan_move(self, e):
        pan = self._pan
        if not pan or self.zoom <= 1.0 or not self.view:
            return
        dx, dy = e.x - pan["x"], e.y - pan["y"]
        if not pan["moved"] and abs(dx) + abs(dy) < 4:
            return
        pan["moved"] = True
        s, _ox, _oy, w, h = self.view
        self.zoom_c = (pan["c"][0] - dx / s / w, pan["c"][1] - dy / s / h)
        self.canvas.configure(cursor="fleur")
        self._rerender()

    def on_pan_end(self, e):
        pan, self._pan = self._pan, None
        self.canvas.configure(cursor=self._mode_cursor())
        if pan and not pan["moved"] and getattr(e, "num", 3) != 2:
            self.on_right(e)  # 끌지 않은 오른쪽 클릭 = ROI 메뉴

    def _loupe_trailing(self):
        self._loupe_pending = False
        self._loupe_t = time.time()
        self._update_loupe()

    def _on_leave(self, _e=None):
        self.mouse = None
        self._exit_ctrl_slow()
        self._hide_loupe()

    def _hide_loupe(self):
        self.canvas.delete("loupe")

    def _update_loupe(self):
        """그리기 중 커서 옆에 영상 6배 돋보기 창(가운데 십자선, 그리는 박스 표시)."""
        if (self.mode not in LOUPE_MODES or self._last_shown is None or not self.view
                or not self.mouse or self._pan):
            self._hide_loupe()
            return
        s, ox, oy, w, h = self.view
        x, y = self.mouse
        fx, fy = (x - ox) / s, (y - oy) / s
        if s >= LOUPE_HIDE_SCALE or not (-2 <= fx <= w + 2 and -2 <= fy <= h + 2):
            self._hide_loupe()  # 이미 충분히 확대했거나 영상 밖
            return
        mag, size = LOUPE_MAG, LOUPE_PX
        r = size / mag / 2.0
        m = np.float32([[mag, 0, -(fx - r) * mag + 0.5 * mag - 0.5], [0, mag, -(fy - r) * mag + 0.5 * mag - 0.5]])
        src = self._last_shown
        if self.mode in ("auto", "learn", "pick", "rect", "free") and self._clean_like(src) is not None:
            src = self._clean_like(src)  # 불빛을 가리는 글자·박스 없이
        img = cv2.warpAffine(src, m, (size, size), flags=cv2.INTER_NEAREST,
                             borderMode=cv2.BORDER_CONSTANT, borderValue=(40, 40, 40))
        c0 = size // 2
        for a, b in (((c0 - 14, c0), (c0 - 3, c0)), ((c0 + 3, c0), (c0 + 14, c0)),
                     ((c0, c0 - 14), (c0, c0 - 3)), ((c0, c0 + 3), (c0, c0 + 14))):
            cv2.line(img, a, b, (0, 0, 255), 2)  # 중앙 십자 커서(빨간색)
        if self.draft and self.mode in FREEHAND:
            lpts = np.array([[(p[0] * w - (fx - r)) * mag, (p[1] * h - (fy - r)) * mag]
                             for p in self.draft], dtype=np.int32)
            if len(lpts) >= 2:
                cv2.polylines(img, [lpts], False, (255, 220, 60), 2, cv2.LINE_AA)
            cv2.circle(img, (int(lpts[0][0]), int(lpts[0][1])), 3, (77, 216, 255), -1)
        elif self.draft and self.mode in TWO_POINT:
            p1 = self.draft[0]
            ax, ay = (p1[0] * w - (fx - r)) * mag, (p1[1] * h - (fy - r)) * mag
            cv2.rectangle(img, (int(ax), int(ay)), (c0, c0), (255, 220, 60), 2)  # 그리는 박스(하늘색)
        elif self.mode == "calib":
            for p in self.draft:
                px, py = (p[0] * w - (fx - r)) * mag, (p[1] * h - (fy - r)) * mag
                cv2.circle(img, (int(px), int(py)), 5, (60, 220, 60), -1)
        cv2.rectangle(img, (0, 0), (size - 1, size - 1), (77, 216, 255), 2)
        self._loupe_photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
        cw = max(1, self.canvas.winfo_width())
        lx = x + 28 if x + 28 + size <= cw else x - 28 - size
        ly = y - 28 - size if y - 28 - size >= 0 else y + 28
        c = self.canvas
        c.delete("loupe")
        c.create_image(lx, ly, anchor="nw", image=self._loupe_photo, tags="loupe")
        c.create_text(lx + 6, ly + size - 6, anchor="sw", text=f"돋보기 ×{mag}", fill="#ffd84d",
                      font=("", 9, "bold"), tags="loupe")
        c.tag_raise("loupe")

    def _crop_status(self):
        crop = geo.valid_crop(self.config.data.get("crop"))
        if not crop:
            return "영상 확대: 없음 (⤢ 버튼으로 게이트 주변만 크게)"
        return f"영상 확대: 약 {1.0 / max(crop[2] - crop[0], crop[3] - crop[1]):.1f}배 (⤢ 버튼으로 변경·해제)"

    def _update_status(self):
        m = self.monitor
        src = m.source
        n = self.config["notify"]
        lines = [
            f"소스: {src.describe() if src else '없음'}",
            self._crop_status(),
            f"입력: {src.status if src else '-'}  ({src.fps:.0f}fps)" if src else "입력: -",
            f"처리: {m.fps:.1f} fps   화면보정: {'적용' if self.config['calib'] else '없음'}",
            f"감시: {'● 감시 중' if m.armed else '○ 대기'}",
            f"AI 확인: {m.ai_status}",
            self._logic_status(),
            self._phone_status(n),
        ]
        if self._is_build:
            lines.append(updates.l540_health(self._upd_status))
        self.lbl_status.configure(text="\n".join(lines))
        if self.lbl_counts is not None:
            rows = []
            for r in (m.rules.entry_rules if m.rules else []):
                if r.bidirectional:
                    row = f"{r.name}: {r.arrows['in']} {r.counts['in']}명  {r.arrows['out']} {r.counts['out']}명"
                else:
                    row = f"{r.name}: 입장 {r.counts['in']}명  (반대 {r.counts['out']}명)"
                if r.last_gap is not None:
                    row += f"\n   최근 같은 방향 간격 {r.last_gap:.1f}초  (경보: {r.window:g}초 안 {r.min_people}명)"
                rows.append(row)
            if self.lines_on:
                rows += [f"{r.name}:  A→B {r.counts['AtoB']}   B→A {r.counts['BtoA']}"
                         for r in (m.rules.line_rules if m.rules else [])]
            self.lbl_counts.configure(text="\n".join(rows) if rows else "연속 입장 박스 없음")

    def _blink(self):
        try:
            active = self.monitor.alarm_active or time.time() < self.banner_until
            if active and self.banner_text:
                self.blink = not self.blink
                self.banner.configure(text=self.banner_text, bg="#d11f1f" if self.blink else "#7a0e0e")
                self.banner.place(relx=0, rely=0, relwidth=1)
                self.btn_ack.configure(bg="#d11f1f" if self.blink else "#7a1c1c")
            else:
                self.banner.place_forget()
                self.btn_ack.configure(bg="#7a1c1c")
        finally:
            self.root.after(400, self._blink)

    # ------------------------------------------------------------------ 기타
    # ------------------------------------------------------------------ 이벤트 영상
    def play_event(self, ev, job=None):
        if self.player is None:
            self.player = EventPlayer(self.root, open_path)
        source = None
        if job is not None:
            source = LiveClipSource(job, self.config["record"].get("post_sec", 10))
        elif ev.get("clip") and os.path.exists(ev["clip"]):
            pre = ev.get("clip_pre_sec", self.config["record"].get("pre_sec", 10))
            source = FileClipSource(ev["clip"], pre)
            if not source.ok:
                source.close()
                source = None
        if source is None:
            if not open_path(ev.get("snapshot", "")):
                messagebox.showinfo("이벤트 영상", "재생할 영상이 없습니다 (영상 신호 끊김 알림 등).", parent=self.root)
            return
        self.player.play(ev, source)

    def replay_selected(self):
        sel = self.ev_list.curselection()
        if not sel or sel[0] >= len(self.events):
            return
        ev = self.events[sel[0]]
        self.play_event(ev, self.jobs.get(ev["id"]))

    def open_selected_folder(self):
        sel = self.ev_list.curselection()
        if not sel or sel[0] >= len(self.events):
            return
        ev = self.events[sel[0]]
        path = ev.get("clip") or ev.get("snapshot")
        if path:
            open_path(os.path.dirname(path))

    def open_selected(self, key):
        sel = self.ev_list.curselection()
        if not sel or sel[0] >= len(self.events):
            return
        path = self.events[sel[0]].get(key, "")
        if not open_path(path):
            messagebox.showinfo("열기", "파일이 아직 없거나 저장되지 않았습니다." if key == "clip" else "사진 파일이 없습니다.",
                                parent=self.root)

    def log(self, msg, to_file=True):
        if to_file:
            self.monitor.log.info(msg)
        line = f"{time.strftime('%H:%M:%S')} {msg}\n"
        t = self.log_text
        t.configure(state="normal")
        t.insert("end", line)
        if int(t.index("end-1c").split(".")[0]) > 300:
            t.delete("1.0", "50.0")
        t.see("end")
        t.configure(state="disabled")

    # ------------------------------------------------------------------ 새 버전 자동 확인
    def _check_update(self):
        """30초마다 새 버전 ZIP 과 L540 빌드 상태를 조용히 확인 (파일 탐색은 별도 스레드)."""
        if not self._upd_checking:
            self._upd_checking = True

            def work():
                try:
                    info = updates.find_update(self._upd_cache)
                except Exception:  # noqa: BLE001 - 확인 실패는 무시하고 다음에 다시
                    info = None
                try:
                    status = updates.read_status()
                except Exception:  # noqa: BLE001
                    status = None
                self.root.after(0, lambda: self._on_update_check(info, status))

            threading.Thread(target=work, name="update-check", daemon=True).start()
        self.root.after(updates.CHECK_SEC * 1000, self._check_update)

    def show_notice(self, text, sec=20):
        """영상 아래쪽에 잠깐 뜨는 안내(경보 배너와 구분되는 남색, 클릭하면 닫힘)."""
        self.notice.configure(text=text + "   ✕")
        self.notice.place(relx=0.5, rely=1.0, y=-8, anchor="s")
        self._notice_until = time.time() + sec
        self.root.after(int(sec * 1000) + 100, self._hide_notice)

    def _hide_notice(self):
        if time.time() >= getattr(self, "_notice_until", 0):
            self.notice.place_forget()

    def _on_update_check(self, info, status=None):
        self._upd_checking = False
        self._upd_info = info
        self._upd_status = status
        if info is None:
            kind, text = updates.describe_status(status)
            if kind == "building":
                self.btn_update.configure(text="⟳ 새 버전 준비 중…", bg="#3d3b8e")
            elif kind == "ready":
                self.btn_update.configure(text="⟳ 새 버전 받는 중…", bg="#3d3b8e")
            else:
                self.btn_update.configure(text="⟳ 업데이트", bg=BTN["bg"])
            key = (kind, (status or {}).get("commit"), (status or {}).get("started"))
            if kind and key != self._upd_notice:
                self._upd_notice = key
                self.log(text)
                if kind == "building":
                    self.show_notice(f"새 버전 준비 중 — {text.split(': ', 1)[-1]}. 도착하면 바로 알려 드립니다.")
                elif kind == "failed":
                    self.show_notice(text, sec=30)
            return
        self.btn_update.configure(text="⟳ 새 버전 업데이트", bg="#b35c00")
        if self._upd_asked == info["version"]:
            return
        self.log(f"새 버전 도착: {info['version']} ({info['path']})")
        busy = self.monitor.armed or self.mode != "view" or self.frozen or self.root.grab_current() is not None
        if busy:
            self.log("감시 중이라 업데이트는 나중에: 위쪽 '⟳ 새 버전 업데이트' 버튼을 누르세요.", to_file=False)
            self._upd_asked = info["version"]
            return
        self._upd_asked = info["version"]
        if messagebox.askyesno(
                "새 버전", f"새 버전이 도착했습니다.\n\n지금: {updates.current_version()}\n새 버전: {info['version']}\n\n"
                "지금 업데이트할까요? (프로그램이 잠시 꺼졌다 자동으로 다시 켜집니다.\n"
                "ROI·설정·학습·녹화는 그대로 유지)", parent=self.root):
            self.run_update(confirm=False)

    def run_update(self, confirm=True):
        """클라우드 폴더·다운로드·카톡 받은 파일·USB 의 최신 GateGuard.zip 으로 업데이트 (update.bat 실행 후 종료)."""
        script = os.path.join(base_dir(), "update.bat")
        if not os.path.exists(script):
            messagebox.showinfo("업데이트", "업데이트는 L540에서 빌드한 GateGuard.exe 폴더에서 쓸 수 있습니다.\n"
                                "(이 폴더에 update.bat 이 없습니다)", parent=self.root)
            return
        if confirm and not messagebox.askyesno(
                "업데이트", "가장 최근 GateGuard.zip 을 찾아 업데이트합니다.\n"
                "(구글 드라이브·OneDrive 의 GateGuard_release, 다운로드, 바탕화면, 카카오톡 받은 파일, USB)\n\n"
                "프로그램이 잠시 꺼졌다가 자동으로 다시 켜집니다.\n(ROI·설정·학습·녹화는 그대로 유지)\n\n진행할까요?",
                parent=self.root):
            return
        try:
            self.config.save()
        except OSError:
            pass
        if sys.platform.startswith("win"):
            os.startfile(script)  # noqa: S606 - 같은 폴더의 업데이트 스크립트
        else:
            subprocess.Popen(["sh", script])
        self.monitor.stop()
        self.root.destroy()

    def on_close(self):
        if self.monitor.armed and not messagebox.askyesno("종료", "감시 중입니다. 종료할까요?", parent=self.root):
            return
        if self.bin_mon is not None and self.bin_mon.winfo_exists():
            try:
                self.bin_mon.destroy()
            except tk.TclError:
                pass
        try:
            self.config.save()
        except OSError:
            pass
        self.monitor.stop()
        self.root.destroy()


def _windows_tweaks(root):
    if not sys.platform.startswith("win"):
        return
    try:
        import tkinter.font as tkfont

        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family="Malgun Gothic", size=10)
    except tk.TclError:
        pass
    try:
        root.state("zoomed")
    except tk.TclError:
        pass


def run_app(start_demo=False):
    updates.quiet_drive_errors()
    if sys.platform.startswith("win"):
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    config = Config()
    root = tk.Tk()
    _windows_tweaks(root)
    try:
        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
    except tk.TclError:
        pass
    GateGuardApp(root, config, start_demo=start_demo)
    root.mainloop()
