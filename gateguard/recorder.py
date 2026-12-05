"""이벤트 전후 녹화(사전 버퍼 + 사후 녹화)와 스냅샷 저장."""
import collections
import os
import queue
import shutil
import threading
import time

import cv2

from .paths import ascii_work_dir


def save_jpg(path, frame, quality=90):
    """한글 경로에서도 저장되도록 imencode 후 파일로 쓴다."""
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        return False
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return True


class _ClipJob:
    def __init__(self, event_id, path, frames, end_t, on_done):
        self.event_id = event_id
        self.path = path
        self.frames = frames
        self.end_t = end_t
        self.on_done = on_done


class ClipRecorder:
    def __init__(self, pre_sec=5, post_sec=5, fps=12):
        self.pre_sec = float(pre_sec)
        self.post_sec = float(post_sec)
        self.fps = max(2.0, float(fps))
        self.buffer = collections.deque()
        self.jobs = []
        self._last_push = 0.0
        self._writer_q = queue.Queue()
        self._thread = threading.Thread(target=self._writer_loop, name="clip-writer", daemon=True)
        self._thread.start()

    def push(self, frame, t):
        """감시 중 매 프레임 호출. 녹화 fps 에 맞춰 솎아서 보관한다."""
        if t - self._last_push < 1.0 / self.fps * 0.9:
            return
        self._last_push = t
        self.buffer.append((t, frame))
        while self.buffer and t - self.buffer[0][0] > self.pre_sec:
            self.buffer.popleft()
        done = []
        for job in self.jobs:
            job.frames.append((t, frame))
            if t >= job.end_t:
                done.append(job)
        for job in done:
            self.jobs.remove(job)
            self._writer_q.put(job)

    def start_clip(self, event_id, path, t, on_done=None):
        if len(self.jobs) >= 4:  # 동시 녹화 제한(메모리 보호)
            return False
        job = _ClipJob(event_id, path, list(self.buffer), t + self.post_sec, on_done)
        self.jobs.append(job)
        return True

    def flush(self):
        """종료 시 진행 중인 녹화를 마저 저장."""
        for job in list(self.jobs):
            self._writer_q.put(job)
        self.jobs.clear()

    # ------------------------------------------------------------------
    def _writer_loop(self):
        while True:
            job = self._writer_q.get()
            ok = False
            try:
                ok = self._write(job)
            except Exception:  # noqa: BLE001 - 녹화 실패가 앱을 멈추면 안 됨
                ok = False
            if job.on_done:
                try:
                    job.on_done(job.event_id, job.path if ok else "", ok)
                except Exception:  # noqa: BLE001
                    pass

    def _write(self, job):
        frames = job.frames
        if len(frames) < 2:
            return False
        span = frames[-1][0] - frames[0][0]
        fps = (len(frames) - 1) / span if span > 0 else self.fps
        fps = max(2.0, min(30.0, fps))
        h, w = frames[0][1].shape[:2]
        target_dir = os.path.dirname(job.path)
        work_dir = ascii_work_dir(target_dir)
        tmp_path = os.path.join(work_dir, f"_gg_{job.event_id}_{int(time.time() * 1000)}.mp4")
        for codec in ("avc1", "mp4v"):
            writer = cv2.VideoWriter(tmp_path, cv2.VideoWriter_fourcc(*codec), fps, (w, h))
            if not writer.isOpened():
                writer.release()
                continue
            for _t, frame in frames:
                if frame.shape[0] != h or frame.shape[1] != w:
                    frame = cv2.resize(frame, (w, h))
                writer.write(frame)
            writer.release()
            if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 1024:
                if os.path.abspath(tmp_path) != os.path.abspath(job.path):
                    shutil.move(tmp_path, job.path)
                return True
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        return False
