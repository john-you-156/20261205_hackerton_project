"""외부 휴대폰으로 알림 전송.

- 텔레그램 봇 : 사진·영상을 바로 받아볼 수 있음(무료). 봇 토큰 + 채팅 ID 필요.
- ntfy        : 가입 없이 앱에서 '토픽'만 구독하면 됨(무료). 첨부 15MB 이하.
전송은 별도 스레드 큐에서 처리하므로 네트워크가 느려도 감시가 멈추지 않는다.
"""
import os
import queue
import threading
import time

import requests

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"


class TelegramClient:
    def __init__(self, token, chat_id):
        self.token = (token or "").strip()
        self.chat_id = str(chat_id or "").strip()

    @property
    def ready(self):
        return bool(self.token and self.chat_id)

    def _url(self, method):
        return TELEGRAM_API.format(token=self.token, method=method)

    def _post(self, method, data, files=None, timeout=20):
        resp = requests.post(self._url(method), data=data, files=files, timeout=timeout)
        try:
            body = resp.json()
        except ValueError:
            body = {"ok": False, "description": resp.text[:200]}
        if not body.get("ok"):
            raise RuntimeError(f"Telegram {method} 실패: {body.get('description', resp.status_code)}")
        return body

    def send_text(self, text):
        return self._post("sendMessage", {"chat_id": self.chat_id, "text": text})

    def send_photo(self, path, caption=""):
        with open(path, "rb") as f:
            return self._post(
                "sendPhoto", {"chat_id": self.chat_id, "caption": caption[:1000]}, {"photo": (os.path.basename(path), f)}
            )

    def send_video(self, path, caption=""):
        data = {"chat_id": self.chat_id, "caption": caption[:1000], "supports_streaming": "true"}
        try:
            with open(path, "rb") as f:
                return self._post("sendVideo", data, {"video": (os.path.basename(path), f, "video/mp4")}, timeout=120)
        except RuntimeError:
            with open(path, "rb") as f:
                return self._post(
                    "sendDocument", {"chat_id": self.chat_id, "caption": caption[:1000]},
                    {"document": (os.path.basename(path), f)}, timeout=120,
                )

    def find_chat_id(self):
        """사용자가 봇에게 아무 메시지나 보낸 뒤 호출하면 가장 최근 채팅 ID 를 돌려준다."""
        resp = requests.get(self._url("getUpdates"), timeout=15)
        body = resp.json()
        if not body.get("ok"):
            raise RuntimeError(body.get("description", "getUpdates 실패"))
        for upd in reversed(body.get("result", [])):
            msg = upd.get("message") or upd.get("channel_post") or upd.get("my_chat_member") or {}
            chat = msg.get("chat") or {}
            if "id" in chat:
                name = chat.get("title") or chat.get("first_name") or chat.get("username") or ""
                return str(chat["id"]), name
        return None, ""


class NtfyClient:
    def __init__(self, server, topic):
        self.server = (server or "https://ntfy.sh").rstrip("/")
        self.topic = (topic or "").strip()

    @property
    def ready(self):
        return bool(self.topic)

    def _url(self):
        return f"{self.server}/{self.topic}"

    def send_text(self, title, message, priority=5):
        resp = requests.post(
            self._url(),
            params={"title": title, "priority": str(priority), "tags": "rotating_light"},
            data=message.encode("utf-8"),
            timeout=15,
        )
        resp.raise_for_status()

    def send_file(self, path, title, message, priority=5):
        with open(path, "rb") as f:
            resp = requests.put(
                self._url(),
                params={
                    "title": title,
                    "message": message,
                    "filename": os.path.basename(path),
                    "priority": str(priority),
                    "tags": "rotating_light",
                },
                data=f,
                timeout=120,
            )
        resp.raise_for_status()


class Notifier:
    """알림 큐. enqueue() 는 즉시 반환된다."""

    def __init__(self, cfg_notify, log=None):
        self.log = log or (lambda msg: None)
        self._q = queue.Queue()
        self.update(cfg_notify)
        self._thread = threading.Thread(target=self._loop, name="notifier", daemon=True)
        self._thread.start()

    def update(self, cfg_notify):
        self.cfg = dict(cfg_notify)
        self.telegram = TelegramClient(self.cfg.get("telegram_token"), self.cfg.get("telegram_chat_id"))
        self.ntfy = NtfyClient(self.cfg.get("ntfy_server"), self.cfg.get("ntfy_topic"))

    @property
    def enabled(self):
        return (self.cfg.get("telegram_enabled") and self.telegram.ready) or (
            self.cfg.get("ntfy_enabled") and self.ntfy.ready
        )

    def enqueue(self, kind, title, text, path=None, tag=""):
        """kind: text / photo / video"""
        if not self.enabled:
            return False
        if kind == "photo" and not self.cfg.get("send_photo", True):
            kind = "text"
        if kind == "video" and not self.cfg.get("send_video", True):
            return False
        self._q.put({"kind": kind, "title": title, "text": text, "path": path, "tag": tag})
        return True

    def send_now(self, kind, title, text, path=None):
        """설정창 '테스트 전송'용 동기 전송. 반환: 결과 문자열 목록."""
        return self._deliver({"kind": kind, "title": title, "text": text, "path": path, "tag": "test"}, retries=1)

    def _loop(self):
        while True:
            item = self._q.get()
            results = self._deliver(item, retries=3)
            for r in results:
                self.log(f"[전송] {item.get('tag', '')} {item['kind']}: {r}")

    def _deliver(self, item, retries=3):
        results = []
        kind, title, text, path = item["kind"], item["title"], item["text"], item.get("path")
        if kind != "text" and (not path or not os.path.exists(path)):
            kind = "text"
        caption = f"{title}\n{text}" if text else title
        targets = []
        if self.cfg.get("telegram_enabled") and self.telegram.ready:
            targets.append("텔레그램")
        if self.cfg.get("ntfy_enabled") and self.ntfy.ready:
            targets.append("ntfy")
        for target in targets:
            err = ""
            for attempt in range(retries):
                try:
                    if target == "텔레그램":
                        if kind == "photo":
                            self.telegram.send_photo(path, caption)
                        elif kind == "video":
                            self.telegram.send_video(path, caption)
                        else:
                            self.telegram.send_text(caption)
                    else:
                        if kind in ("photo", "video"):
                            self.ntfy.send_file(path, title, text)
                        else:
                            self.ntfy.send_text(title, text)
                    err = ""
                    break
                except Exception as exc:  # noqa: BLE001 - 네트워크 오류 등 모두 재시도
                    err = str(exc)[:160]
                    if attempt < retries - 1:
                        time.sleep(2 + attempt * 3)
            results.append(f"{target} {'성공' if not err else '실패 - ' + err}")
        return results
