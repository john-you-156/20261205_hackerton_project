"""ROI 이진화 상태 변화 실시간 모니터링 창 (비모달 Toplevel)."""
import collections
import time
import tkinter as tk
from tkinter import ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

from .. import geometry as geo
from ..detector import BRIGHT_DEFAULTS, auto_threshold, white_mask

BG = "#1f2430"
CARD = "#262d3d"
FG = "#e8edf5"
MUTED = "#9aa3b5"


class BinaryMonitorWindow(tk.Toplevel):
    """설정한 ROI 영역의 원본·이진화 화면과 흰색 면적(상태 변화) 그래프를 실시간으로 보여 준다."""

    PREV_W, PREV_H = 220, 156
    CHART_W, CHART_H = 456, 136
    MAX_HIST = 120  # 약 15초 (125ms 간격)

    def __init__(self, parent, get_zones, get_frame, get_size, get_rules, on_edit=None, initial_id=None):
        super().__init__(parent)
        self.title("ROI 이진화 상태 모니터 (실시간)")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.get_zones = get_zones
        self.get_frame = get_frame
        self.get_size = get_size
        self.get_rules = get_rules
        self.on_edit = on_edit

        self._zone_map = {}
        self._cur_id = initial_id
        self._hist = collections.deque(maxlen=self.MAX_HIST)
        self._prev_lit = None
        self._photos = []
        self._job = None
        self._color_thr = {}  # 색상 ROI 임시 미리보기용 기준값

        self._sel_var = tk.StringVar(value="")
        self._thr_var = tk.IntVar(value=BRIGHT_DEFAULTS["bright_thr"])

        self._build()
        self._refresh_zones(select_id=initial_id)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._tick()

    # ------------------------------------------------------------------ UI
    def _build(self):
        top = tk.Frame(self, bg=BG, padx=12, pady=10)
        top.pack(fill="both", expand=True)

        # 1) ROI 선택 + 버튼
        bar = tk.Frame(top, bg=BG)
        bar.pack(fill="x", pady=(0, 8))
        tk.Label(bar, text="감시 ROI", bg=BG, fg=FG, font=("", 10, "bold")).pack(side="left")
        self.cmb = ttk.Combobox(bar, textvariable=self._sel_var, state="readonly", width=26)
        self.cmb.pack(side="left", padx=6)
        self.cmb.bind("<<ComboboxSelected>>", self._on_select)
        tk.Button(bar, text="⚙ 이 ROI 설정", command=self._edit_current, bg="#333c4f", fg="white",
                  activebackground="#4a5670", activeforeground="white", relief="flat", padx=8, pady=3,
                  cursor="hand2").pack(side="left", padx=2)
        tk.Button(bar, text="그래프 초기화", command=self._clear_hist, bg="#333c4f", fg="#c9d1e0",
                  activebackground="#4a5670", activeforeground="white", relief="flat", padx=8, pady=3,
                  cursor="hand2").pack(side="right")

        # 2) 상태 배너
        self.banner = tk.Label(top, text="ROI 를 선택하세요", bg="#333c4f", fg="white",
                               font=("", 12, "bold"), pady=6, padx=10, anchor="w")
        self.banner.pack(fill="x", pady=(0, 8))

        # 3) 원본 확대 / 이진화 나란히
        hdr = tk.Frame(top, bg=BG)
        hdr.pack(fill="x")
        tk.Label(hdr, text="ROI 원본 확대", bg=BG, fg=MUTED, font=("", 9, "bold")).pack(side="left")
        tk.Label(hdr, text="실시간 이진화 (흰색 = 기준값 이상)", bg=BG, fg="#7be0ff",
                 font=("", 9, "bold")).pack(side="right")
        self.cv_img = tk.Canvas(top, width=self.PREV_W * 2 + 16, height=self.PREV_H,
                                bg="#11141b", highlightthickness=1, highlightbackground="#364054")
        self.cv_img.pack(pady=(3, 6))

        # 4) 수치 요약 + (색상 ROI 용) 임시 기준값 조절
        self.lbl_stats = tk.Label(top, text="", bg=CARD, fg=FG, font=("", 10), justify="left",
                                  anchor="w", padx=10, pady=6)
        self.lbl_stats.pack(fill="x", pady=(0, 6))

        self.thr_row = tk.Frame(top, bg=BG)
        tk.Label(self.thr_row, text="미리보기 밝기 기준값 (색상 ROI 참고용)", bg=BG, fg=MUTED,
                 font=("", 9)).pack(side="left")
        self.thr_scale = tk.Scale(self.thr_row, from_=60, to=250, orient="horizontal", length=160,
                                  variable=self._thr_var, bg=BG, fg=FG, troughcolor="#333c4f",
                                  highlightthickness=0, showvalue=True, command=self._on_thr_change)
        self.thr_scale.pack(side="left", padx=6)

        # 5) 실시간 변화 그래프
        gh = tk.Frame(top, bg=BG)
        gh.pack(fill="x", pady=(4, 2))
        self._chart_hdr = gh
        tk.Label(gh, text="흰색 면적 변화 그래프 (최근 15초)", bg=BG, fg=FG,
                 font=("", 9, "bold")).pack(side="left")
        tk.Label(gh, text="━ 흰색 면적   ┄ 평소   ┄ 경보 기준", bg=BG, fg=MUTED,
                 font=("", 8)).pack(side="right")
        self.cv_chart = tk.Canvas(top, width=self.CHART_W, height=self.CHART_H,
                                  bg="#11141b", highlightthickness=1, highlightbackground="#364054")
        self.cv_chart.pack()

        # 6) 최근 켜짐/꺼짐 전환 로그
        tk.Label(top, text="최근 상태 변화", bg=BG, fg=MUTED, font=("", 9, "bold"),
                 anchor="w").pack(fill="x", pady=(6, 2))
        self.log_box = tk.Text(top, height=4, bg="#151922", fg="#d7deea", font=("", 9),
                               relief="flat", state="disabled", padx=6, pady=4)
        self.log_box.pack(fill="x")

    # ------------------------------------------------------------------ ROI 선택
    def select_zone(self, rid):
        self._refresh_zones(select_id=rid)
        self.lift()

    def _eligible_zones(self):
        return [z for z in (self.get_zones() or []) if z.get("mode", "color") in ("bright", "color")]

    def _zone_label(self, z):
        tag = "흰색 면적" if z.get("mode") == "bright" else "색상 ROI"
        return f"[{tag}] {z.get('name') or 'ROI ' + str(z['id'])} (#{z['id']})"

    def _refresh_zones(self, select_id=None):
        zones = self._eligible_zones()
        # 흰색 면적 ROI 를 위로 정렬
        zones.sort(key=lambda z: (0 if z.get("mode") == "bright" else 1, z["id"]))
        new_map = {self._zone_label(z): z["id"] for z in zones}
        labels = list(new_map.keys())
        self._zone_map = new_map
        self.cmb.configure(values=labels)
        if not labels:
            self._cur_id = None
            self._sel_var.set("")
            return
        target = select_id if select_id is not None else self._cur_id
        chosen = next((lbl for lbl, zid in new_map.items() if zid == target), labels[0])
        new_id = new_map[chosen]
        if new_id != self._cur_id:
            self._cur_id = new_id
            self._hist.clear()
            self._prev_lit = None
        if self._sel_var.get() != chosen:
            self._sel_var.set(chosen)

    def _on_select(self, _e=None):
        zid = self._zone_map.get(self._sel_var.get())
        if zid != self._cur_id:
            self._cur_id = zid
            self._hist.clear()
            self._prev_lit = None
            self._clear_log_box()

    def _on_thr_change(self, _val=None):
        if self._cur_id is not None:
            self._color_thr[self._cur_id] = int(self._thr_var.get())

    def _clear_hist(self):
        self._hist.clear()
        self._prev_lit = None
        self._clear_log_box()

    def _clear_log_box(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _append_log(self, line):
        self.log_box.configure(state="normal")
        self.log_box.insert("1.0", line + "\n")
        if int(self.log_box.index("end-1c").split(".")[0]) > 40:
            self.log_box.delete("41.0", "end")
        self.log_box.configure(state="disabled")

    def _edit_current(self):
        if self._cur_id is not None and self.on_edit:
            self.on_edit(self._cur_id)

    # ------------------------------------------------------------------ 주기 갱신
    def _tick(self):
        try:
            self._update()
        except tk.TclError:
            return
        self._job = self.after(125, self._tick)

    def _update(self):
        self._refresh_zones()
        zones = self._eligible_zones()
        zone = next((z for z in zones if z["id"] == self._cur_id), None)
        if zone is None:
            self.banner.configure(text="표시할 ROI 가 없습니다 (먼저 ROI 박스나 흰색 면적 박스를 그려 주세요)",
                                  bg="#333c4f")
            self.lbl_stats.configure(text="감지·ROI ▸ 메뉴에서 영역을 추가하면 여기에 실시간 표시됩니다.")
            self.cv_img.delete("all")
            self.cv_chart.delete("all")
            self.thr_row.pack_forget()
            return

        is_bright = zone.get("mode") == "bright"
        if is_bright:
            if self.thr_row.winfo_manager():
                self.thr_row.pack_forget()
        else:
            if not self.thr_row.winfo_manager():
                self.thr_row.pack(fill="x", before=self._chart_hdr, pady=(0, 4))

        frame = self.get_frame()
        size = self.get_size()
        if frame is None or not size:
            self.banner.configure(text="영상이 들어오면 실시간 모니터링이 시작됩니다", bg="#333c4f")
            return

        ww, wh = size
        pts = np.round(geo.to_px(zone["points"], ww, wh)).astype(np.int32)
        if len(pts) < 3:
            return
        x, y, bw, bh = cv2.boundingRect(pts)
        x1, y1, x2, y2 = max(0, x), max(0, y), min(ww, x + bw), min(wh, y + bh)
        if x2 <= x1 or y2 <= y1:
            return

        mask = geo.poly_mask(zone["points"], ww, wh)[y1:y2, x1:x2]
        area = float(max(1, cv2.countNonZero(mask)))

        # 실행 중인 실제 규칙 객체(BrightRule)가 있으면 그 기준을 그대로 사용
        rules = self.get_rules()
        live_rule = None
        if rules is not None:
            live_rule = next((r for r in getattr(rules, "color_rules", []) if r.id == zone["id"]), None)

        if is_bright:
            thr = int(zone.get("bright_thr", BRIGHT_DEFAULTS["bright_thr"]))
            ratio = max(1.0, float(zone.get("bright_ratio", BRIGHT_DEFAULTS["bright_ratio"])))
            add = max(0, int(zone.get("bright_add", BRIGHT_DEFAULTS["bright_add"])))
        else:
            if zone["id"] not in self._color_thr:
                self._color_thr[zone["id"]] = auto_threshold(frame, (x1, y1, x2, y2), mask)
            thr = self._color_thr[zone["id"]]
            if self._thr_var.get() != thr:
                self._thr_var.set(thr)
            ratio = BRIGHT_DEFAULTS["bright_ratio"]
            add = BRIGHT_DEFAULTS["bright_add"]

        binary = white_mask(frame, (x1, y1, x2, y2), mask, thr)
        white = int(cv2.countNonZero(binary)) if binary is not None else 0

        occ = bool(live_rule is not None and getattr(live_rule, "occluded", False))
        occ_cov = float(getattr(live_rule, "occlude_cov", 0.0)) if occ else 0.0
        occ_pct = int(getattr(live_rule, "occlude_pct", zone.get("occlude_pct", 50)))

        if is_bright and live_rule is not None and hasattr(live_rule, "baseline"):
            base = live_rule.baseline()
            need = live_rule.threshold_area()
            lit = bool(live_rule.lit) and not occ
        else:
            frac = zone.get("bright_base_frac") if is_bright else None
            base = float(frac) * area if frac is not None else None
            if base is None and len(self._hist) >= 8:
                base = float(np.percentile([h[1] for h in self._hist], 25))
            need = max(base * ratio, base + add, 1.0) if base is not None else None
            lit = bool(need is not None and white >= need) and not occ

        now = time.time()
        self._hist.append((now, white, base, need, lit))

        # 상태 전환 기록
        if self._prev_lit is not None and lit != self._prev_lit:
            stamp = time.strftime("%H:%M:%S", time.localtime(now))
            if lit:
                need_s = f"{need:.0f}px" if need is not None else "-"
                self._append_log(f"{stamp}  ● 켜짐   흰색 {white}px (기준 {need_s} 이상)")
            else:
                self._append_log(f"{stamp}  ○ 꺼짐   흰색 {white}px (평소로 복귀)")
        self._prev_lit = lit

        # 배너 & 수치 갱신
        if occ:
            self.banner.configure(
                text=f"⊘ 물체 가림 예외 처리 중 ({occ_cov:.0%} 덮임 · 기준 {occ_pct}%) — 오탐 방지", bg="#8a5a00")
            self.lbl_stats.configure(
                text=f"흰색 면적: {white} px / 전체 {area:.0f} px   |   물체 가림({occ_cov:.0%})으로 판정 제외   |   밝기 기준: {thr}")
        elif base is None:
            self.banner.configure(text=f"◌ 평소 면적 재는 중…   (지금 흰색 {white} px)", bg="#44506a")
            self.lbl_stats.configure(
                text=f"흰색 면적: {white} px / 전체 {area:.0f} px ({white / area:.0%})   |   밝기 기준값: {thr}")
        else:
            mult = white / max(1.0, base)
            if lit:
                self.banner.configure(
                    text=f"● 켜짐 (경보 기준 초과!)   —   흰색 {white} px (평소의 {mult:.1f}배)", bg="#c92a2a")
            else:
                self.banner.configure(
                    text=f"○ 꺼짐 (평소 상태)   —   흰색 {white} px (평소의 {mult:.1f}배)", bg="#1b6e35")
            mode_note = "" if is_bright else "  [색상 ROI · 이진화 참고]"
            self.lbl_stats.configure(
                text=(f"흰색 면적: {white} px / 전체 {area:.0f} px ({white / area:.0%})   |   "
                      f"평소: {base:.0f} px   |   경보 기준: {need:.0f} px 이상   |   밝기 기준: {thr}{mode_note}"))

        self._draw_previews(frame[y1:y2, x1:x2], pts - np.array([x1, y1]), mask, binary, lit)
        self._draw_chart()

    def _draw_previews(self, crop, local_pts, mask, binary, lit):
        h, w = crop.shape[:2]
        scale = min(self.PREV_W / max(1, w), self.PREV_H / max(1, h))
        sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))

        # 왼쪽: 원본 확대 + ROI 다각형 테두리
        left = cv2.resize(crop, (sw, sh), interpolation=cv2.INTER_NEAREST)
        spts = np.round(local_pts.astype(np.float32) * scale).astype(np.int32)
        if len(spts) >= 3:
            cv2.polylines(left, [spts], True, (0, 230, 255) if lit else (255, 220, 0), 2, cv2.LINE_AA)
        left_rgb = cv2.cvtColor(left, cv2.COLOR_BGR2RGB)

        # 오른쪽: 이진화 (ROI 밖 = 어두운 회색, ROI 안 0 = 검정, 1 = 흰색/켜짐 시 노랑-빨강)
        vis = np.full((h, w, 3), (38, 44, 56), dtype=np.uint8)
        vis[mask > 0] = (12, 12, 16)
        if binary is not None:
            vis[binary > 0] = (255, 225, 60) if lit else (235, 250, 255)
        right_rgb = cv2.resize(vis, (sw, sh), interpolation=cv2.INTER_NEAREST)

        self._photos = [
            ImageTk.PhotoImage(Image.fromarray(left_rgb)),
            ImageTk.PhotoImage(Image.fromarray(right_rgb)),
        ]
        c = self.cv_img
        c.delete("all")
        ox_l = (self.PREV_W - sw) // 2
        oy = (self.PREV_H - sh) // 2
        ox_r = self.PREV_W + 16 + (self.PREV_W - sw) // 2
        c.create_image(ox_l, oy, anchor="nw", image=self._photos[0])
        c.create_line(self.PREV_W + 8, 4, self.PREV_W + 8, self.PREV_H - 4, fill="#364054")
        c.create_image(ox_r, oy, anchor="nw", image=self._photos[1])

    def _draw_chart(self):
        c = self.cv_chart
        c.delete("all")
        if len(self._hist) < 2:
            return
        pad_l, pad_r, pad_t, pad_b = 40, 10, 10, 18
        cw = self.CHART_W - pad_l - pad_r
        ch = self.CHART_H - pad_t - pad_b
        vals = [h[1] for h in self._hist]
        bases = [h[2] for h in self._hist if h[2] is not None]
        needs = [h[3] for h in self._hist if h[3] is not None]
        ymax = max([10.0] + [float(v) for v in vals] + [float(v) for v in needs]) * 1.2

        def y_of(v):
            return pad_t + ch - (min(ymax, max(0.0, float(v))) / ymax) * ch

        # 격자 + Y축 숫자
        for frac in (0.0, 0.5, 1.0):
            yv = ymax * frac
            yp = y_of(yv)
            c.create_line(pad_l, yp, pad_l + cw, yp, fill="#232a38")
            c.create_text(pad_l - 4, yp, text=f"{yv:.0f}", anchor="e", fill=MUTED, font=("", 8))

        # 평소선(초록 점선) / 경보 기준선(빨강 점선)
        if bases:
            yb = y_of(bases[-1])
            c.create_line(pad_l, yb, pad_l + cw, yb, fill="#3ddc84", dash=(4, 4), width=1)
        if needs:
            yn = y_of(needs[-1])
            c.create_line(pad_l, yn, pad_l + cw, yn, fill="#ff5c5c", dash=(5, 3), width=2)

        # 시계열 선 (켜짐 구간은 빨강, 평소 구간은 하늘색)
        n = len(self._hist)
        pts = []
        for i, (_t, wpx, _b, _n, lit) in enumerate(self._hist):
            xp = pad_l + (i / max(1, self.MAX_HIST - 1)) * cw
            yp = y_of(wpx)
            pts.append((xp, yp, lit))
        for i in range(1, len(pts)):
            x0, y0, lit0 = pts[i - 1]
            x1, y1, lit1 = pts[i]
            if lit0 or lit1:
                c.create_rectangle(x0, pad_t, x1, pad_t + ch, fill="#3a161b", outline="")
            c.create_line(x0, y0, x1, y1, fill="#ff4d4d" if (lit0 or lit1) else "#4dd8ff", width=2)
        lx, ly, last_lit = pts[-1]
        c.create_oval(lx - 3, ly - 3, lx + 3, ly + 3, fill="#ff4d4d" if last_lit else "#4dd8ff", outline="white")

    def destroy(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        super().destroy()
