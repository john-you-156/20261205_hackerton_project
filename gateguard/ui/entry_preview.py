"""연속 입장 박스 설정 창의 '움직이는 예시'.

지금 고른 방향·인원·시간 그대로 사람(동그라미)이 박스를 지나가는 짧은 장면을 번갈아 보여 준다.
  1) 경보 예: 기준 시간 안에 기준 인원이 같은 방향으로 붙어서 → 경보
  2) 정상 예: 같은 인원이지만 간격이 넓어서 → 정상
  3) 양방향: 한 사람 뒤 맞은편에서 번갈아 → 정상 / 한 방향: 반대쪽에서 오는 사람은 세지 않음 → 정상
경보가 나는지는 감지 엔진(EntryRule)과 같은 규칙으로 계산해서 글자로 보여 준다.
Tk 캔버스에 도형 몇 개를 초당 25번 옮기는 정도라 가볍다(영상 파일·디코딩 없음).
"""
import time
import tkinter as tk

ARROW_SIGN = {"right": (1, 0), "left": (-1, 0), "down": (0, 1), "up": (0, -1)}


def simulate(people, n, window, bidirectional):
    """people: [(가운데 통과 시각, "in"|"out")] → 경보 시각과 그때 인원(없으면 None, 0).

    EntryRule 과 같은 규칙: 방향별로 따로 세고, 반대 방향 통과가 끼면 연속이 끊기고,
    window 초 안에 n 명 이상이면 경보. 한 방향 박스는 반대 방향(out)을 경보에 쓰지 않는다.
    """
    queues = {"in": [], "out": []}
    for t, way in sorted(people):
        other = "out" if way == "in" else "in"
        queues[way].append(t)
        queues[other].clear()
        queues[way] = [x for x in queues[way] if t - x <= window]
        if (bidirectional or way == "in") and len(queues[way]) >= n:
            return t, len(queues[way])
    return None, 0


def scenarios(n, window, bidirectional):
    """설정값으로 예시 장면 3개."""
    n = max(2, int(n))
    window = max(0.2, float(window))
    gap_alarm = window / (n - 1) * 0.7
    gap_ok = window / (n - 1) * 1.5
    out = [
        {"title": f"{n}명이 붙어서 같은 방향", "people": [(i * gap_alarm, "in") for i in range(n)]},
        {"title": f"{n}명이지만 간격이 넓음", "people": [(i * gap_ok, "in") for i in range(n)]},
    ]
    if bidirectional:
        g = window * 0.6
        out.append({"title": "맞은편에서 번갈아 지나감", "people": [(0.0, "in"), (g, "out"), (2 * g, "in")]})
    else:
        out.append({"title": "반대쪽에서 오는 사람", "people": [(i * gap_alarm, "out") for i in range(n)]})
    for sc in out:
        sc["alarm_at"], sc["alarm_n"] = simulate(sc["people"], n, window, bidirectional)
        last = max(t for t, _w in sc["people"])
        sc["duration"] = last + 1.8
    return out


class EntryPreview(tk.Canvas):
    W, H = 300, 250
    TOP, BOTTOM = 44, 56  # 위·아래 글자 띠(사람은 그 밑으로 지나감)
    SPEED = 90.0     # 화면 px/초 (사람 걷는 속도)
    LEAD = 1.5       # 첫 사람이 가운데 선에 닿기 전 보여 주는 시간(초)
    MAX_SCENE = 9.0  # 장면이 이보다 길면 빨리 감기

    def __init__(self, master, **kw):
        super().__init__(master, width=self.W, height=self.H, bg="#23262e", highlightthickness=0, **kw)
        self.params = ("right", True, 2, 1.3)
        self.scenes = scenarios(2, 1.3, True)
        self.idx = 0
        self.t0 = time.time()
        self._job = None
        self._tick()

    def set_params(self, direction, bidirectional, n, window):
        params = (direction, bool(bidirectional), int(n), float(window))
        if params == self.params:
            return
        self.params = params
        self.scenes = scenarios(n, window, bidirectional)
        self.idx = 0
        self.t0 = time.time()

    def destroy(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        super().destroy()

    # ------------------------------------------------------------------ 그리기
    def _tick(self):
        try:
            self.draw(time.time())
        except tk.TclError:
            return
        self._job = self.after(40, self._tick)

    def draw(self, now):
        direction, bidir, n, window = self.params
        sc = self.scenes[self.idx]
        speed_up = max(1.0, (sc["duration"] + self.LEAD) / self.MAX_SCENE)
        t = (now - self.t0) * speed_up - self.LEAD  # 0 = 첫 사람이 가운데 선을 넘는 순간
        if t > sc["duration"]:
            self.idx = (self.idx + 1) % len(self.scenes)
            self.t0 = now
            sc = self.scenes[self.idx]
            speed_up = max(1.0, (sc["duration"] + self.LEAD) / self.MAX_SCENE)
            t = -self.LEAD
        c = self
        c.delete("all")
        dx, dy = ARROW_SIGN.get(direction, (1, 0))
        horiz = dx != 0
        cx, cy = self.W / 2, self.TOP + (self.H - self.TOP - self.BOTTOM) / 2
        half_len, half_w = (62, 34) if horiz else (58, 32)
        if horiz:
            box = (cx - half_len, cy - half_w, cx + half_len, cy + half_w)
        else:
            box = (cx - half_w, cy - half_len, cx + half_w, cy + half_len)
        alarm = sc["alarm_at"] is not None and t >= sc["alarm_at"]
        c.create_rectangle(*box, outline="#e24b4a" if alarm else "#ff9b3d", width=3 if alarm else 2,
                           fill="#5a2020" if alarm else "")
        if horiz:
            c.create_line(cx, box[1] + 3, cx, box[3] - 3, fill="#ff9b3d", dash=(4, 3))
            a, b = (cx - 30 * dx, cy), (cx + 30 * dx, cy)
        else:
            c.create_line(box[0] + 3, cy, box[2] - 3, cy, fill="#ff9b3d", dash=(4, 3))
            a, b = (cx, cy - 30 * dy), (cx, cy + 30 * dy)
        c.create_line(*a, *b, fill="#ff9b3d", width=3, arrow="both" if bidir else "last", arrowshape=(10, 12, 4))
        # 사람(동그라미): 가운데 선을 통과하는 시각에 맞춰 움직임
        crossed = {"in": 0, "out": 0}
        for i, (tc, way) in enumerate(sc["people"], start=1):
            sign = 1 if way == "in" else -1
            s = (t - tc) * self.SPEED * sign
            if t >= tc:
                crossed[way] += 1
            if abs(s) > 150:
                continue
            x, y = (cx + s * dx, cy + (i % 2) * 8 - 4) if horiz else (cx + (i % 2) * 8 - 4, cy + s * dy)
            col = "#5aa9ff" if way == "in" else "#b4b2a9"
            c.create_oval(x - 10, y - 10, x + 10, y + 10, fill=col, outline="white")
            c.create_text(x, y, text=str(i), fill="black", font=("", 9, "bold"))
        # 글자 띠(사람 동그라미를 덮어 글자와 겹치지 않게)
        c.create_rectangle(0, 0, self.W, self.TOP, outline="", fill="#23262e")
        c.create_rectangle(0, self.H - self.BOTTOM, self.W, self.H, outline="", fill="#23262e")
        k = self.idx + 1
        c.create_text(8, 6, anchor="nw", fill="white", font=("", 10, "bold"),
                      text=f"예시 {k}/{len(self.scenes)}: {sc['title']}")
        c.create_text(8, 24, anchor="nw", fill="#9aa3b5", font=("", 9),
                      text=f"기준: {window:g}초 안에 같은 방향 {n}명"
                      + (f"   ({speed_up:.1f}배속)" if speed_up > 1 else ""))
        firsts = [tc for tc, _w in sc["people"]]
        if t < firsts[0]:
            status, color = "사람이 다가오는 중…", "#c9d1e0"
        elif alarm:
            status, color = f"경보! {sc['alarm_n']}명이 {sc['alarm_at']:.1f}초 안에 같은 방향", "#ff6b6b"
        elif t >= max(firsts):
            status, color = "정상 — 경보 없음", "#7ddc7d"
        else:
            status = f"지나간 사람: {crossed['in'] + crossed['out']}명 ({max(0.0, t):.1f}초)"
            color = "#c9d1e0"
        c.create_text(self.W / 2, self.H - 36, fill=color, font=("", 11, "bold"), text=status)
        # 시간 막대: 첫 사람 통과부터 기준 시간(window)까지 채워짐
        x0, x1, yb = 30, self.W - 30, self.H - 14
        c.create_rectangle(x0, yb - 4, x1, yb + 4, outline="#555", fill="#30343e")
        frac = min(1.0, max(0.0, t) / window) if t >= 0 else 0.0
        c.create_rectangle(x0, yb - 4, x0 + (x1 - x0) * frac, yb + 4, outline="",
                           fill="#e24b4a" if alarm else "#5aa9ff")
        c.create_text(x1 + 4, yb, anchor="w", fill="#9aa3b5", font=("", 8), text=f"{window:g}초")
