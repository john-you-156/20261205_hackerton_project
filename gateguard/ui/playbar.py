"""영상 파일 재생 막대 (영상 소스가 파일일 때만 보임).

⏮ 처음 · ◀ 5초 · ⏸/▶ · 5초 ▶ · 속도 · [타임라인: 클릭·드래그로 이동, 오른쪽 버튼 끌기로 구간 선택] · 시간
반복: 전체 반복 / 구간 반복 / 반복 없음 · A 지점 · B 지점 · 구간 해제 · ◎ 구간으로 점멸 학습
"""
import tkinter as tk

BG = "#161a22"
BTN = {"bg": "#2f3646", "fg": "white", "activebackground": "#465066", "activeforeground": "white",
       "relief": "flat", "bd": 0, "padx": 8, "pady": 3, "cursor": "hand2"}
ON = {"bg": "#f5c518", "fg": "black", "activebackground": "#ffd84d", "activeforeground": "black"}
OFF = {"bg": BTN["bg"], "fg": "white", "activebackground": BTN["activebackground"], "activeforeground": "white"}


def fmt(sec):
    sec = max(0, int(sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def fmt1(sec):
    """구간 표시용(0.1초까지)."""
    sec = max(0.0, float(sec))
    return f"{int(sec // 60):02d}:{sec % 60:04.1f}"


class PlaybackBar(tk.Frame):
    def __init__(self, master, get_source, on_log=None, before=None, on_learn=None):
        super().__init__(master, bg=BG)
        self.on_learn = on_learn
        self._sel = None  # 오른쪽 버튼으로 끄는 중인 구간 (시작초, 끝초)
        self.get_source = get_source
        self.before = before
        self.on_log = on_log or (lambda msg: None)
        self.visible = False
        self._dragging = False

        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=6, pady=(4, 0))

        def b(parent, text, cmd, **kw):
            opts = dict(BTN)
            opts.update(kw)
            w = tk.Button(parent, text=text, command=cmd, **opts)
            w.pack(side="left", padx=2)
            return w

        b(top, "⏮ 처음", lambda: self._seek_abs(0))
        b(top, "◀ 5초", lambda: self._seek_rel(-5))
        self.btn_play = b(top, "⏸ 일시정지", self.toggle_pause)
        b(top, "5초 ▶", lambda: self._seek_rel(5))
        self.btn_speed = b(top, "속도 1x", self.cycle_speed)
        self.lbl_time = tk.Label(top, text="00:00 / 00:00", bg=BG, fg="#c9d1e0", font=("", 10, "bold"))
        self.lbl_time.pack(side="left", padx=10)
        right = tk.Frame(top, bg=BG)
        right.pack(side="right")
        self.loop_btns = {}
        for mode, text in (("all", "전체 반복"), ("ab", "구간 반복"), ("none", "반복 없음")):
            self.loop_btns[mode] = b(right, text, lambda m=mode: self.set_loop(m))
        tk.Frame(right, width=10, bg=BG).pack(side="left")
        self.btn_a = b(right, "A 지점", self.set_a)
        self.btn_b = b(right, "B 지점", self.set_b)
        b(right, "구간 해제", self.clear_ab)
        if on_learn is not None:
            tk.Frame(right, width=10, bg=BG).pack(side="left")
            b(right, "◎ 구간으로 점멸 학습", lambda: self.on_learn(None), fg="#9fe0ff")

        self.timeline = tk.Canvas(self, height=22, bg="#20242e", highlightthickness=0, cursor="hand2")
        self.timeline.pack(fill="x", padx=8, pady=(4, 6))
        self.timeline.bind("<Button-1>", self._on_press)
        self.timeline.bind("<B1-Motion>", self._on_drag)
        self.timeline.bind("<ButtonRelease-1>", self._on_release)
        # 오른쪽 버튼(또는 휠 버튼)으로 끌기 = 구간(A~B) 선택 — 경광등이 깜빡이는 부분을 고를 때
        for btn in ("2", "3"):
            self.timeline.bind(f"<Button-{btn}>", self._sel_start)
            self.timeline.bind(f"<B{btn}-Motion>", self._sel_drag)
            self.timeline.bind(f"<ButtonRelease-{btn}>", self._sel_end)

    # ------------------------------------------------------------------ 조작
    def _src(self):
        src = self.get_source()
        return src if src is not None and getattr(src, "is_file", False) else None

    def _seek_abs(self, sec):
        src = self._src()
        if src:
            src.seek(sec)

    def _seek_rel(self, delta):
        src = self._src()
        if src:
            src.seek(src.position + delta)

    def toggle_pause(self):
        src = self._src()
        if src:
            src.set_paused(not src.paused)
            self.refresh()

    def cycle_speed(self):
        src = self._src()
        if not src:
            return
        speeds = list(src.SPEEDS)
        i = speeds.index(src.speed) if src.speed in speeds else 1
        src.set_speed(speeds[(i + 1) % len(speeds)])
        self.refresh()

    def set_loop(self, mode):
        src = self._src()
        if not src:
            return
        if mode == "ab" and not src._ab_valid():
            self.on_log("구간 반복: 먼저 'A 지점'과 'B 지점'을 정하세요.")
            return
        src.set_loop_mode(mode)
        if mode == "ab":
            src.seek(src.ab[0])
        self.refresh()

    def set_a(self):
        src = self._src()
        if src:
            src.set_ab(src.position, src.ab[1])
            self._after_ab(src)

    def set_b(self):
        src = self._src()
        if src:
            src.set_ab(src.ab[0], src.position)
            self._after_ab(src)

    def _after_ab(self, src):
        a, b = src.ab
        if src._ab_valid():
            src.set_loop_mode("ab")
            self.on_log(f"구간 반복: {fmt(a)} ~ {fmt(b)}")
        self.refresh()

    def clear_ab(self):
        src = self._src()
        if src:
            src.set_ab(None, None)
            if src.loop_mode == "ab":
                src.set_loop_mode("all")
            self.refresh()

    def _x_to_sec(self, x):
        src = self._src()
        w = max(1, self.timeline.winfo_width())
        return max(0.0, min(1.0, x / w)) * (src.duration if src else 0.0)

    def _on_press(self, e):
        self._dragging = True
        self._seek_abs(self._x_to_sec(e.x))

    def _on_drag(self, e):
        self._seek_abs(self._x_to_sec(e.x))

    def _on_release(self, e):
        self._dragging = False
        self._seek_abs(self._x_to_sec(e.x))

    def _sel_start(self, e):
        if self._src():
            sec = self._x_to_sec(e.x)
            self._sel = (sec, sec)
            self.refresh()

    def _sel_drag(self, e):
        if self._sel is not None:
            self._sel = (self._sel[0], self._x_to_sec(e.x))
            self.refresh()

    def _sel_end(self, e):
        sel, self._sel = self._sel, None
        src = self._src()
        if sel is None or src is None:
            return
        a, b = sorted((sel[0], self._x_to_sec(e.x)))
        if b - a >= 0.3:
            src.set_ab(a, b)
            src.set_loop_mode("ab")
            src.seek(a)
            self.on_log(f"구간 선택: {fmt1(a)} ~ {fmt1(b)} ({b - a:.1f}초) — 구간 반복 재생."
                        + (" '◎ 구간으로 점멸 학습'으로 경광등 조건을 자동으로 맞출 수 있습니다."
                           if self.on_learn else ""))
        self.refresh()

    # ------------------------------------------------------------------ 표시
    def refresh(self):
        src = self._src()
        if src is None:
            if self.visible:
                self.pack_forget()
                self.visible = False
            return
        if not self.visible:
            if self.before is not None:
                self.pack(side="bottom", fill="x", before=self.before)
            else:
                self.pack(side="bottom", fill="x")
            self.visible = True
        if src.ended:
            self.btn_play.configure(text="▶ 처음부터")
        else:
            self.btn_play.configure(text="▶ 재생" if src.paused else "⏸ 일시정지")
        self.btn_speed.configure(text=f"속도 {src.speed:g}x")
        self.lbl_time.configure(text=f"{fmt(src.position)} / {fmt(src.duration)}")
        for mode, btn in self.loop_btns.items():
            btn.configure(**(ON if src.loop_mode == mode else OFF))
        a, b = src.ab
        self.btn_a.configure(text=f"A {fmt1(a)}" if a is not None else "A 지점")
        self.btn_b.configure(text=f"B {fmt1(b)}" if b is not None else "B 지점")
        self._draw(src)

    def _draw(self, src):
        tl = self.timeline
        tl.delete("all")
        w = max(1, tl.winfo_width())
        h = max(1, tl.winfo_height())
        dur = max(0.001, src.duration)
        tl.create_rectangle(0, 8, w, h - 8, fill="#3a4050", outline="")
        a, b = src.ab
        if a is not None and b is not None:
            color = "#8a6d00" if src.loop_mode == "ab" else "#4a4430"
            tl.create_rectangle(w * a / dur, 4, w * b / dur, h - 4, fill=color, outline="")
        if self._sel is not None:  # 끄는 중인 구간
            s0, s1 = sorted(self._sel)
            tl.create_rectangle(w * s0 / dur, 2, w * s1 / dur, h - 2, fill="#2f6f9f", outline="#9fe0ff")
        for mark, text in ((a, "A"), (b, "B")):
            if mark is not None:
                x = w * mark / dur
                tl.create_line(x, 0, x, h, fill="#ffd84d", width=2)
                tl.create_text(x + 3, 1, anchor="nw", text=text, fill="#ffd84d", font=("", 8, "bold"))
        px = w * src.position / dur
        tl.create_rectangle(0, 9, px, h - 9, fill="#9fe0ff", outline="")
        tl.create_oval(px - 6, h / 2 - 6, px + 6, h / 2 + 6, fill="white", outline="")
