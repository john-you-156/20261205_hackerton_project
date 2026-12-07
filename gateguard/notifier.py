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

from .facemask import MASKER

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"


def parse_chat_ids(text):
    """'123, -456 789' → ['123', '-456', '789'] (여러 사람·단체방)."""
    out = []
    for part in str(text or "").replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    return out


def chat_label(chat):
    name = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
    if not name:
        name = chat.get("username") or ""
    kind = {"private": "개인", "group": "단체방", "supergroup": "단체방", "channel": "채널"}.get(chat.get("type"), "")
    return f"{name} ({kind})" if kind else name


class TelegramClient:
    """텔레그램 봇. chat_id 에 여러 개를 쉼표로 적으면 모두에게 보낸다."""

    def __init__(self, token, chat_id):
        self.token = (token or "").strip()
        self.chat_ids = parse_chat_ids(chat_id)

    @property
    def chat_id(self):
        return ",".join(self.chat_ids)

    @property
    def ready(self):
        return bool(self.token and self.chat_ids)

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

    def _each(self, fn):
        errors = []
        for cid in self.chat_ids:
            try:
                fn(cid)
            except Exception as exc:  # noqa: BLE001 - 한 명 실패해도 나머지에게는 보냄
                errors.append(f"{cid}: {exc}")
        if errors and len(errors) == len(self.chat_ids):
            raise RuntimeError("; ".join(errors))
        return errors

    def send_text(self, text):
        return self._each(lambda cid: self._post("sendMessage", {"chat_id": cid, "text": text}))

    def send_photo(self, path, caption=""):
        def one(cid):
            with open(path, "rb") as f:
                self._post("sendPhoto", {"chat_id": cid, "caption": caption[:1000]}, {"photo": (os.path.basename(path), f)})

        return self._each(one)

    def send_video(self, path, caption=""):
        def one(cid):
            data = {"chat_id": cid, "caption": caption[:1000], "supports_streaming": "true"}
            try:
                with open(path, "rb") as f:
                    self._post("sendVideo", data, {"video": (os.path.basename(path), f, "video/mp4")}, timeout=120)
            except RuntimeError:
                with open(path, "rb") as f:
                    self._post("sendDocument", {"chat_id": cid, "caption": caption[:1000]},
                               {"document": (os.path.basename(path), f)}, timeout=120)

        return self._each(one)

    def get_me(self):
        """토큰 확인. 반환: 봇 사용자명(@ 없이)."""
        resp = requests.get(self._url("getMe"), timeout=15)
        try:
            body = resp.json()
        except ValueError:
            body = {"ok": False, "description": resp.text[:200]}
        if not body.get("ok"):
            raise RuntimeError(body.get("description", "토큰이 올바르지 않습니다"))
        return body["result"].get("username", "")

    def poll_chats(self, wait_sec=60, should_stop=None, on_tick=None):
        """봇에게 메시지를 보낸 대화방을 기다렸다가 돌려준다. 반환: [(chat_id, 표시 이름)]."""
        found = {}
        offset = None
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            if should_stop and should_stop():
                break
            if on_tick:
                on_tick(max(0, int(deadline - time.time())))
            params = {"timeout": 5, "allowed_updates": '["message","channel_post","my_chat_member"]'}
            if offset is not None:
                params["offset"] = offset
            resp = requests.get(self._url("getUpdates"), params=params, timeout=15)
            body = resp.json()
            if not body.get("ok"):
                raise RuntimeError(body.get("description", "getUpdates 실패"))
            for upd in body.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or upd.get("channel_post") or upd.get("my_chat_member") or {}
                chat = msg.get("chat") or {}
                if "id" in chat:
                    found[str(chat["id"])] = chat_label(chat)
            if found:
                break
        if offset is not None:  # 읽은 메시지 정리
            try:
                requests.get(self._url("getUpdates"), params={"offset": offset, "timeout": 0}, timeout=10)
            except requests.RequestException:
                pass
        return list(found.items())

    def find_chat_id(self):
        chats = self.poll_chats(wait_sec=1)
        return chats[-1] if chats else (None, "")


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
        if not targets:
            return results
        send_path = path
        tmp_masked = None
        if self.cfg.get("mask_faces", True) and kind in ("photo", "video") and path:
            t0 = time.perf_counter()
            try:
                if kind == "photo":
                    tmp_masked, cnt = MASKER.mask_photo_file(path)
                else:
                    tmp_masked, cnt = MASKER.mask_video_file(path)
                if tmp_masked:
                    send_path = tmp_masked
                    dt = time.perf_counter() - t0
                    self.log(f"[얼굴 마스킹] {item.get('tag', '')} {kind} 완료 ({dt:.2f}초, {MASKER.backend_label()})")
            except Exception as exc:  # noqa: BLE001 - 마스킹 실패해도 전송은 계속
                self.log(f"[얼굴 마스킹] 생략(오류): {exc}")
                tmp_masked = None
        try:
            for target in targets:
                err = ""
                partial = []
                for attempt in range(retries):
                    try:
                        if target == "텔레그램":
                            if kind == "photo":
                                partial = self.telegram.send_photo(send_path, caption) or []
                            elif kind == "video":
                                partial = self.telegram.send_video(send_path, caption) or []
                            else:
                                partial = self.telegram.send_text(caption) or []
                        else:
                            if kind in ("photo", "video"):
                                self.ntfy.send_file(send_path, title, text)
                            else:
                                self.ntfy.send_text(title, text)
                        err = ""
                        break
                    except Exception as exc:  # noqa: BLE001 - 네트워크 오류 등 모두 재시도
                        err = str(exc)[:160]
                        if attempt < retries - 1:
                            time.sleep(2 + attempt * 3)
                if err:
                    results.append(f"{target} 실패 - {err}")
                elif partial:
                    results.append(f"{target} 일부 실패 - {'; '.join(partial)[:200]}")
                else:
                    results.append(f"{target} 성공")
        finally:
            if tmp_masked and os.path.exists(tmp_masked):
                try:
                    os.remove(tmp_masked)
                except OSError:
                    pass
        return results
