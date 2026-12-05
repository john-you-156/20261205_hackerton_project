"""이벤트 영상 재생 창.

적발되는 순간 자동으로 떠서 '사건 10초 전'부터 재생하고, 사건 뒤 10초는 녹화되는 대로 이어서 보여준다.
녹화가 끝난 영상은 목록에서 다시 볼 수 있다(파일에서 재생).
"""
import os
import shutil
import tempfile
import time
import tkinter as tk
from tkinter import ttk

import cv2
from PIL import Image, ImageTk

from ..paths import ascii_work_dir, is_ascii


class LiveClipSource:
    """녹화 중(또는 방금 끝난) 이벤트 영상 — 메모리의 프레임을 바로 재생."""

    live = True

    def __init__(self, job, post_sec):
        self.job = job
        self.post_sec = float(post_sec)

    def count(self):
        return len(self.job.frames)

    def frame(self, i):
        return self.job.frame(i)

    @property
    def fps(self):
        return self.job.fps

    @property
    def event_index(self):
        return self.job.event_index

    @property
    def expected(self):
        return max(self.count(), self.job.event_index + int(round(self.post_sec * self.fps)))

    @property
    def done(self):
        return self.job.done

    @property
    def path(self):
        return self.job.path if self.job.ok else ""

    def time_of(self, i):
        if not self.job.frames:
            return 0.0
        i = min(i, len(self.job.frames) - 1)
        return self.job.frames[i][0] - self.job.event_t

    def close(self):
        pass


class FileClipSource:
    """저장된 이벤트 영상 파일 재생."""

    live = False
    done = True

    def __init__(self, path, pre_sec):
        self.path = path
        self._tmp = None
        open_path = path
        if not is_ascii(path):  # OpenCV 는 Windows 한글 경로를 못 읽으므로 임시 복사
            self._tmp = os.path.join(ascii_work_dir(tempfile.gettempdir()), f"_gg_play_{int(time.time() * 1000)}.mp4")
            shutil.copyfile(path, self._tmp)
            open_path = self._tmp
        self.cap = cv2.VideoCapture(open_path)
        self.n = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self._fps = self.cap.get(cv2.CAP_PROP_FPS) or 10.0
        self.event_index = int(round(float(pre_sec or 0) * self._fps))
        self.pos = 0

    @property
    def ok(self):
        return self.cap.isOpened() and self.n > 0

    @property
    def fps(self):
        return self._fps

    @property
    def expected(self):
        return self.n

    def count(self):
        return self.n

    def frame(self, i):
        if i != self.pos:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, frame = self.cap.read()
        self.pos = i + 1
        return frame if ok else None

    def time_of(self, i):
        return (i - self.event_index) / self._fps

    def close(self):
        self.cap.release()
        if self._tmp and os.path.exists(self._tmp):
            try:
                os.remove(self._tmp)
            except OSError:
                pass


class EventPlayer(tk.Toplevel):
    def __init__(self, master, open_path):
        super().__init__(master)
        self.open_path = open_path
        self.title("이벤트 영상")
        self.geometry("800x600")
        self.minsize(480, 360)
        self.configure(bg="#111")
        self.protocol("WM_DELETE_WINDOW", self.hide)
        self.source = None
        self.ev = None
        self.pos = 0
        self.playing = False
        self.speed = 1.0
        self.loop = tk.BooleanVar(value=True)
        self._photo = None
        self._after = None
        self._hold_until = 0.0
        self._t0 = 0.0
        self._pos0 = 0
        self._shown = None
        self.visible = False

        self.lbl_title = tk.Label(self, text="", bg="#b3261e", fg="white", font=("", 15, "bold"), anchor="w",
                                  padx=12, pady=6)
        self.lbl_title.pack(fill="x")
        self.canvas = tk.Canvas(self, bg="black", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.img_item = self.canvas.create_image(0, 0, anchor="nw")
        self.time_item = self.canvas.create_text(12, 12, anchor="nw", fill="white", font=("", 16, "bold"), text="")
        self.timeline = tk.Canvas(self, height=28, bg="#1d1d1d", highlightthickness=0, cursor="hand2")
        self.timeline.pack(fill="x")
        self.timeline.bind("<Button-1>", self._seek_click)
        self.timeline.bind("<B1-Motion>", self._seek_click)

        bar = tk.Frame(self, bg="#111")
        bar.pack(fill="x", pady=4)
        style = {"bg": "#2f3646", "fg": "white", "activebackground": "#465066", "activeforeground": "white",
                 "relief": "flat", "padx": 10, "pady": 4, "cursor": "hand2"}

        def btn(text, cmd):
            b = tk.Button(bar, text=text, command=cmd, **style)
            b.pack(side="left", padx=2)
            return b

        btn("⏮ 처음", lambda: self.seek(0))
        btn("◀ 2초", lambda: self.step_sec(-2))
        self.btn_play = btn("⏸ 일시정지", self.toggle)
        btn("2초 ▶", lambda: self.step_sec(2))
        btn("● 사건 시점", self.seek_event)
        self.btn_speed = btn("1x", self.cycle_speed)
        tk.Checkbutton(bar, text="반복", variable=self.loop, bg="#111", fg="white", selectcolor="#333",
                       activebackground="#111", activeforeground="white").pack(side="left", padx=6)
        btn("닫기", self.hide).pack(side="right", padx=4)
        btn("파일 위치 열기", self._open_folder).pack(side="right", padx=2)
        btn("영상 파일 열기", self._open_file).pack(side="right", padx=2)
        self.lbl_status = ttk.Label(self, text="", anchor="w")
        self.lbl_status.pack(fill="x", padx=8, pady=(0, 4))

        self.bind("<space>", lambda _e: self.toggle())
        self.bind("<Left>", lambda _e: self.step_sec(-2))
        self.bind("<Right>", lambda _e: self.step_sec(2))
        self.bind("<Escape>", lambda _e: self.hide())
        self.withdraw()

    # ------------------------------------------------------------------ 제어
    def play(self, ev, source, bring_front=True):
        if self.source is not None and self.source is not source:
            self.source.close()
        self.ev = ev
        self.source = source
        self.pos = 0
        self.playing = True
        self._hold_until = 0.0
        self._shown = None
        self._restart_clock()
        stamp = time.strftime("%H:%M:%S", time.localtime(ev["t"]))
        short = ev.get("kind", "").split(" (")[0]
        self.lbl_title.configure(text=f"⚠ {short}  ·  {ev.get('name', '')}  ·  {stamp}",
                                 bg="#6b6b6b" if ev.get("type") == "test" else "#b3261e")
        self.btn_play.configure(text="⏸ 일시정지")
        if bring_front:
            self.deiconify()
            self.lift()
            try:
                self.attributes("-topmost", True)
                self.after(1200, lambda: self.attributes("-topmost", False))
            except tk.TclError:
                pass
        self.visible = True
        if self._after is None:
            self._after = self.after(10, self._tick)

    def hide(self):
        self.playing = False
        self.visible = False
        if self._after is not None:
            try:
                self.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        self.withdraw()

    def _restart_clock(self):
        """재생 위치를 시간 기준으로 맞춘다(느린 PC 에서도 실제 속도로 재생, 밀리면 프레임 건너뜀)."""
        self._t0 = time.time()
        self._pos0 = self.pos

    def toggle(self):
        if not self.source:
            return
        self.playing = not self.playing
        if self.playing and self.pos >= self.source.count() - 1 and (self.source.done or not self.source.live):
            self.pos = 0
        self._restart_clock()
        self.btn_play.configure(text="⏸ 일시정지" if self.playing else "▶ 재생")

    def seek(self, i):
        if not self.source:
            return
        n = self.source.count()
        if n <= 0:
            return
        self.pos = max(0, min(n - 1, int(i)))
        self._show(self.pos)
        self._restart_clock()
        self._draw_timeline()

    def step_sec(self, sec):
        if self.source:
            self.seek(self.pos + sec * self.source.fps)

    def seek_event(self):
        if self.source:
            self.seek(self.source.event_index)

    def cycle_speed(self):
        self.speed = {1.0: 2.0, 2.0: 0.5, 0.5: 1.0}[self.speed]
        self._restart_clock()
        self.btn_speed.configure(text=f"{self.speed:g}x")

    def _seek_click(self, e):
        if not self.source:
            return
        w = max(1, self.timeline.winfo_width())
        total = max(1, self.source.expected)
        self.seek(e.x / w * total)

    def _open_file(self):
        path = (self.ev or {}).get("clip") or ""
        if not (path and os.path.exists(path)):
            self.lbl_status.configure(text="영상 파일이 아직 저장되지 않았습니다 (사건 후 녹화가 끝나면 저장됩니다).")
            return
        self.open_path(path)

    def _open_folder(self):
        path = (self.ev or {}).get("clip") or (self.ev or {}).get("snapshot") or ""
        if path:
            self.open_path(os.path.dirname(path))

    # ------------------------------------------------------------------ 재생
    def _tick(self):
        self._after = None
        if not self.visible or self.source is None:
            return
        src = self.source
        n = src.count()
        now = time.time()
        if self.playing and now >= self._hold_until and n > 0:
            target = self._pos0 + int((now - self._t0) * src.fps * self.speed)
            if target <= n - 1:
                if target != self.pos or self._shown is None:
                    self.pos = max(0, target)
                    self._show(self.pos)
            elif src.live and not src.done:
                # 녹화 중인 끝부분까지 따라잡음 → 새 장면이 들어오는 대로 이어서 재생
                if self.pos != n - 1:
                    self.pos = n - 1
                    self._show(self.pos)
                self._restart_clock()
            elif self.loop.get():
                self._hold_until = now + 1.5  # 끝에서 잠깐 멈췄다가 처음부터 다시
                self.pos = 0
                self._t0, self._pos0 = self._hold_until, 0
                self._shown = None
            else:
                self.playing = False
                self.btn_play.configure(text="▶ 재생")
        self._draw_timeline()
        self._update_status()
        interval = int(1000 / max(1.0, src.fps * self.speed))
        self._after = self.after(max(15, min(100, interval)), self._tick)

    def _show(self, i):
        frame = self.source.frame(i)
        if frame is None:
            return
        self._shown = i
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        h, w = frame.shape[:2]
        s = min(cw / w, ch / h)
        nw, nh = max(1, int(w * s)), max(1, int(h * s))
        rgb = cv2.cvtColor(cv2.resize(frame, (nw, nh)), cv2.COLOR_BGR2RGB)
        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        ox, oy = (cw - nw) // 2, (ch - nh) // 2
        self.canvas.itemconfigure(self.img_item, image=self._photo)
        self.canvas.coords(self.img_item, ox, oy)
        rel = self.source.time_of(i)
        if abs(rel) < 0.5:
            text, color = "● 사건 시점", "#ff4d4d"
        elif rel < 0:
            text, color = f"사건 {rel:+.1f}초 전", "white"
        else:
            text, color = f"사건 {rel:+.1f}초 후", "#ffd84d"
        self.canvas.itemconfigure(self.time_item, text=text, fill=color)
        self.canvas.coords(self.time_item, ox + 12, oy + 12)
        self.canvas.tag_raise(self.time_item)

    def _draw_timeline(self):
        tl = self.timeline
        tl.delete("all")
        if not self.source:
            return
        w = max(1, tl.winfo_width())
        h = max(1, tl.winfo_height())
        total = max(1, self.source.expected)
        n = self.source.count()
        tl.create_rectangle(0, 6, w, h - 6, fill="#333", outline="")
        tl.create_rectangle(0, 6, w * n / total, h - 6, fill="#555", outline="")
        tl.create_rectangle(0, 10, w * min(self.pos, n) / total, h - 10, fill="#e0e0e0", outline="")
        ex = w * self.source.event_index / total
        tl.create_line(ex, 0, ex, h, fill="#ff3b30", width=3)
        tl.create_text(ex + 4, 2, anchor="nw", text="사건", fill="#ff8a80", font=("", 8, "bold"))
        px = w * min(self.pos, n) / total
        tl.create_oval(px - 5, h / 2 - 5, px + 5, h / 2 + 5, fill="white", outline="")

    def _update_status(self):
        src = self.source
        if src.live and not src.done:
            remain = max(0.0, src.post_sec - max(0.0, src.time_of(src.count() - 1)))
            text = f"녹화 중… 사건 후 {remain:.0f}초 남음 (끝나면 자동 저장)"
        else:
            path = src.path or (self.ev or {}).get("clip", "")
            text = f"저장됨: {path}" if path and os.path.exists(path) else "저장 실패 또는 파일 없음"
        self.lbl_status.configure(text=text)
