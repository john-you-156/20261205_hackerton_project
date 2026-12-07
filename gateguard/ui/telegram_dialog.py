"""휴대폰 알림(텔레그램) 설정 창.

① 봇 만들기(토큰 확인) → ② 받을 사람 연결(봇에게 메시지 → 자동으로 찾기, 여러 명 가능)
→ ③ 보낼 내용 선택 → 테스트 전송(사진 포함)
"""
import os
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import cv2

from ..facemask import MASKER
from ..notifier import TelegramClient, parse_chat_ids
from .dialogs import _Modal

GUIDE_BOT = ("텔레그램 앱 → 검색창에 @BotFather → [시작] → /newbot 입력\n"
             "→ 봇 이름(예: 태평역 게이트) → 봇 아이디(영문, _bot 으로 끝나게) → 받은 토큰(숫자:영문)을 아래에 붙여넣기")
GUIDE_CHAT = ("휴대폰 텔레그램에서 방금 만든 봇을 검색해 [시작] 또는 아무 메시지나 보낸 뒤 [받는 사람 찾기]를 누르세요.\n"
              "여러 명: 각자 봇에게 메시지를 보내고 다시 찾기 · 단체방: 봇을 초대하고 방에서 /start 입력")


class TelegramDialog(_Modal):
    def __init__(self, parent, notify_cfg, frame_getter=None):
        super().__init__(parent, "휴대폰 알림 (텔레그램)")
        self.resizable(True, True)
        n = dict(notify_cfg)
        self.n = n
        self.frame_getter = frame_getter
        self._stop_poll = False
        names = dict(n.get("telegram_chat_names") or {})
        self.chats = [(cid, names.get(cid, "")) for cid in parse_chat_ids(n.get("telegram_chat_id"))]
        self.v = {
            "enabled": tk.BooleanVar(value=bool(n.get("telegram_enabled"))),
            "token": tk.StringVar(value=n.get("telegram_token", "")),
            "station": tk.StringVar(value=n.get("station_name", "")),
            "send_photo": tk.BooleanVar(value=bool(n.get("send_photo", True))),
            "send_video": tk.BooleanVar(value=bool(n.get("send_video", True))),
            "mask_faces": tk.BooleanVar(value=bool(n.get("mask_faces", True))),
            "notify_signal_lost": tk.BooleanVar(value=bool(n.get("notify_signal_lost", True))),
            "notify_arm": tk.BooleanVar(value=bool(n.get("notify_arm", False))),
            "manual": tk.StringVar(value=""),
        }
        self.bot_status = tk.StringVar(value="")
        self.chat_status = tk.StringVar(value="")

        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="적발 순간 사진과 사건 영상(앞뒤 10초)을 휴대폰 텔레그램으로 보냅니다.",
                  font=("", 11, "bold")).pack(anchor="w")

        s1 = ttk.LabelFrame(f, text="① 봇 만들기", padding=8)
        s1.pack(fill="x", pady=(8, 0))
        ttk.Label(s1, text=GUIDE_BOT, foreground="#444", justify="left").pack(anchor="w")
        row = ttk.Frame(s1)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="봇 토큰").pack(side="left")
        ttk.Entry(row, textvariable=self.v["token"], width=52).pack(side="left", padx=6)
        ttk.Button(row, text="토큰 확인", command=self.check_token).pack(side="left")
        ttk.Label(s1, textvariable=self.bot_status, foreground="#0a6").pack(anchor="w", pady=(4, 0))

        s2 = ttk.LabelFrame(f, text="② 받을 사람 연결", padding=8)
        s2.pack(fill="both", expand=True, pady=(8, 0))
        ttk.Label(s2, text=GUIDE_CHAT, foreground="#444", justify="left").pack(anchor="w")
        row = ttk.Frame(s2)
        row.pack(fill="x", pady=(6, 0))
        self.btn_find = ttk.Button(row, text="받는 사람 찾기 (60초 기다림)", command=self.find_chats)
        self.btn_find.pack(side="left")
        ttk.Label(row, textvariable=self.chat_status, foreground="#0a6").pack(side="left", padx=8)
        self.listbox = tk.Listbox(s2, height=4, activestyle="none")
        self.listbox.pack(fill="both", expand=True, pady=(6, 0))
        row = ttk.Frame(s2)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="선택 삭제", command=self.remove_chat).pack(side="left")
        ttk.Label(row, text="   ID 직접 추가").pack(side="left")
        ttk.Entry(row, textvariable=self.v["manual"], width=16).pack(side="left", padx=4)
        ttk.Button(row, text="추가", command=self.add_manual).pack(side="left")

        s3 = ttk.LabelFrame(f, text="③ 보낼 내용", padding=8)
        s3.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(s3)
        row.pack(fill="x")
        ttk.Label(row, text="역/위치 이름").pack(side="left")
        ttk.Entry(row, textvariable=self.v["station"], width=24).pack(side="left", padx=6)
        row = ttk.Frame(s3)
        row.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(row, text="적발 사진 (바로)", variable=self.v["send_photo"]).pack(side="left")
        ttk.Checkbutton(row, text="사건 영상 (앞뒤 10초)", variable=self.v["send_video"]).pack(side="left", padx=8)
        ttk.Checkbutton(row, text="영상 끊김", variable=self.v["notify_signal_lost"]).pack(side="left")
        ttk.Checkbutton(row, text="감시 시작·중지", variable=self.v["notify_arm"]).pack(side="left", padx=8)
        row2 = ttk.Frame(s3)
        row2.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(row2, text=f"사람 얼굴 자동 마스킹 (전송 사진·영상만, PC 원본 유지 · {MASKER.backend_label()})",
                        variable=self.v["mask_faces"]).pack(side="left")

        bottom = ttk.Frame(f)
        bottom.pack(fill="x", pady=(12, 0))
        ttk.Checkbutton(bottom, text="텔레그램 알림 사용", variable=self.v["enabled"]).pack(side="left")
        ttk.Button(bottom, text="테스트 전송 (사진 포함)", command=self.test_send).pack(side="left", padx=10)
        ttk.Button(bottom, text="저장", command=self.ok).pack(side="right", padx=4)
        ttk.Button(bottom, text="취소", command=self.cancel).pack(side="right")
        self._refresh_list()

    # ------------------------------------------------------------------
    def _client(self):
        return TelegramClient(self.v["token"].get(), ",".join(cid for cid, _ in self.chats))

    def _refresh_list(self):
        self.listbox.delete(0, "end")
        for cid, name in self.chats:
            self.listbox.insert("end", f"{name or '(이름 없음)'}   —   ID {cid}")
        if not self.chats:
            self.listbox.insert("end", "(아직 받는 사람이 없습니다)")

    def _later(self, fn):
        try:
            self.after(0, fn)
        except tk.TclError:
            pass

    def check_token(self):
        token = self.v["token"].get().strip()
        if not token:
            self.bot_status.set("토큰을 붙여넣으세요.")
            return
        self.bot_status.set("확인 중…")

        def work():
            try:
                name = TelegramClient(token, "").get_me()
                msg = f"✓ 봇 확인: @{name}  — 휴대폰 텔레그램에서 @{name} 을 찾아 [시작]을 누르세요"
            except Exception as exc:  # noqa: BLE001
                msg = f"✗ 토큰 확인 실패: {exc}"
            self._later(lambda: self.bot_status.set(msg))

        threading.Thread(target=work, daemon=True).start()

    def find_chats(self):
        token = self.v["token"].get().strip()
        if not token:
            messagebox.showinfo("텔레그램", "먼저 ① 봇 토큰을 넣으세요.", parent=self)
            return
        self.btn_find.configure(state="disabled")
        self.chat_status.set("기다리는 중… 휴대폰에서 봇에게 메시지를 보내세요")

        def tick(left):
            self._later(lambda: self.chat_status.set(f"기다리는 중… 휴대폰에서 봇에게 메시지를 보내세요 ({left}초)"))

        def work():
            client = TelegramClient(token, "")
            try:
                found = client.poll_chats(wait_sec=60, should_stop=lambda: self._stop_poll, on_tick=tick)
                err = ""
            except Exception as exc:  # noqa: BLE001
                found, err = [], str(exc)
            for cid, _name in found:
                try:
                    TelegramClient(token, cid).send_text("✅ GateGuard 알림이 이 채팅으로 옵니다.")
                except Exception:  # noqa: BLE001
                    pass
            self._later(lambda: self._found(found, err))

        threading.Thread(target=work, daemon=True).start()

    def _found(self, found, err):
        try:
            self.btn_find.configure(state="normal")
        except tk.TclError:
            return
        if err:
            self.chat_status.set("")
            messagebox.showerror("텔레그램", f"찾기 실패: {err}", parent=self)
            return
        if not found:
            self.chat_status.set("60초 동안 메시지가 없었습니다. 봇에게 메시지를 보낸 뒤 다시 누르세요.")
            return
        known = {cid for cid, _ in self.chats}
        added = [(cid, name) for cid, name in found if cid not in known]
        self.chats += added
        self._refresh_list()
        names = ", ".join(name for _cid, name in found)
        self.chat_status.set(f"✓ 연결됨: {names} (확인 메시지를 보냈습니다)")
        self.v["enabled"].set(True)

    def remove_chat(self):
        sel = self.listbox.curselection()
        if sel and sel[0] < len(self.chats):
            del self.chats[sel[0]]
            self._refresh_list()

    def add_manual(self):
        for cid in parse_chat_ids(self.v["manual"].get()):
            if cid not in {c for c, _ in self.chats}:
                self.chats.append((cid, ""))
        self.v["manual"].set("")
        self._refresh_list()

    def test_send(self):
        client = self._client()
        if not client.ready:
            messagebox.showinfo("테스트 전송", "봇 토큰과 받는 사람이 있어야 합니다.", parent=self)
            return
        frame = self.frame_getter() if self.frame_getter else None
        station = self.v["station"].get().strip()
        do_mask = bool(self.v["mask_faces"].get())
        self.chat_status.set("테스트 전송 중…")

        def work():
            out = []
            try:
                client.send_text(f"🔔 [{station}] GateGuard 테스트 알림입니다. ({time.strftime('%H:%M:%S')})")
                out.append("글: 성공")
            except Exception as exc:  # noqa: BLE001
                out.append(f"글: 실패 - {exc}")
            if frame is not None:
                path = os.path.join(tempfile.gettempdir(), f"gg_test_{int(time.time())}.jpg")
                try:
                    img = MASKER.mask_frame(frame)[0] if do_mask else frame
                    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
                    with open(path, "wb") as fp:
                        fp.write(buf.tobytes())
                    client.send_photo(path, f"🔔 [{station}] 테스트 사진 (지금 화면)")
                    out.append("사진: 성공")
                except Exception as exc:  # noqa: BLE001
                    out.append(f"사진: 실패 - {exc}")
                finally:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            self._later(lambda: (self.chat_status.set(""),
                                 messagebox.showinfo("테스트 전송", "\n".join(out), parent=self)))

        threading.Thread(target=work, daemon=True).start()

    def cancel(self):
        self._stop_poll = True
        super().cancel()

    def ok(self):
        self._stop_poll = True
        n = dict(self.n)
        n["telegram_enabled"] = bool(self.v["enabled"].get())
        n["telegram_token"] = self.v["token"].get().strip()
        n["telegram_chat_id"] = ",".join(cid for cid, _ in self.chats)
        n["telegram_chat_names"] = {cid: name for cid, name in self.chats if name}
        n["station_name"] = self.v["station"].get().strip()
        for key in ("send_photo", "send_video", "mask_faces", "notify_signal_lost", "notify_arm"):
            n[key] = bool(self.v[key].get())
        if n["telegram_enabled"] and not (n["telegram_token"] and self.chats):
            if not messagebox.askyesno("텔레그램", "토큰이나 받는 사람이 없어 알림이 가지 않습니다.\n그래도 저장할까요?",
                                       parent=self):
                return
        self.result = n
        self.destroy()
