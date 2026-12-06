"""녹화.

1) 이벤트 영상  : 메모리에 항상 최근 N초(기본 10초)를 JPEG 로 압축해 들고 있다가, 이벤트가 나면
                  '이벤트 10초 전 ~ 10초 후' 를 MP4 로 저장한다. 메모리는 1분에 수십 MB 수준.
2) 상시 녹화    : 감시 화면을 5분 단위 MP4 파일로 계속 저장(블랙박스처럼).
3) 용량 관리    : 상시 녹화·이벤트 영상 각각 최대 용량을 넘거나 디스크 여유 공간이 부족하면
                  오래된 파일부터 자동 삭제한다.

폴더 구조:  <녹화 폴더>/events/날짜/…jpg,mp4   <녹화 폴더>/continuous/날짜/…mp4
"""
import collections
import os
import queue
import shutil
import threading
import time

import cv2
import numpy as np

from .paths import ascii_work_dir, data_dir, is_ascii

VIDEO_EXT = (".mp4", ".avi", ".jpg", ".png")


def records_root(rec_cfg):
    """녹화 폴더. 설정에서 지정(예: 외장 SSD)하지 않으면 프로그램 폴더\\records."""
    path = str((rec_cfg or {}).get("dir") or "").strip()
    if path:
        try:
            os.makedirs(path, exist_ok=True)
            return path
        except OSError:
            pass
    return data_dir("records")


def sub_dir(rec_cfg, kind, t=None):
    day = time.strftime("%Y-%m-%d", time.localtime(t or time.time()))
    path = os.path.join(records_root(rec_cfg), kind, day)
    os.makedirs(path, exist_ok=True)
    return path


def save_jpg(path, frame, quality=90):
    """한글 경로에서도 저장되도록 imencode 후 파일로 쓴다."""
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        return False
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return True


_FAILED_CODECS = set()  # 열리긴 했지만 빈 파일을 만든 코덱은 다음부터 건너뜀


def open_writer(path, fps, size):
    """MP4 저장기 열기. 다 쓸 때까지 _gg_ 임시 이름으로 쓰고 끝나면 진짜 이름으로 옮긴다
    (파일이 보이면 완성된 것). 한글 경로면 ASCII 임시 폴더에 쓴다.

    반환: (writer, 실제로 쓰는 경로, 사용한 코덱) 또는 (None, None, None)
    """
    target_dir = os.path.dirname(path)
    tmp_name = f"_gg_{os.getpid()}_{int(time.time() * 1000)}_{os.path.basename(path)}"
    work_dir = target_dir if is_ascii(path) else ascii_work_dir(target_dir)
    work_path = os.path.join(work_dir, tmp_name if is_ascii(tmp_name) else f"_gg_{int(time.time() * 1000)}.mp4")
    attempts = []
    if os.name == "nt" and hasattr(cv2, "CAP_MSMF"):
        # Windows 기본 H.264 인코더(Media Foundation) → 아이폰 텔레그램에서도 바로 재생됨
        attempts.append((cv2.CAP_MSMF, "H264"))
    attempts += [(None, "avc1"), (None, "mp4v")]
    for api, codec in attempts:
        if (api, codec) in _FAILED_CODECS:
            continue
        try:
            if api is None:
                writer = cv2.VideoWriter(work_path, cv2.VideoWriter_fourcc(*codec), float(fps), size)
            else:
                writer = cv2.VideoWriter(work_path, api, cv2.VideoWriter_fourcc(*codec), float(fps), size)
        except cv2.error:
            continue
        if writer.isOpened():
            return writer, work_path, (api, codec)
        writer.release()
    return None, None, None


def finish_writer(writer, work_path, final_path, used=None):
    writer.release()
    if not work_path or not os.path.exists(work_path) or os.path.getsize(work_path) < 1024:
        if work_path and os.path.exists(work_path):
            os.remove(work_path)
        if used is not None:
            _FAILED_CODECS.add(used)
        return False
    if os.path.abspath(work_path) != os.path.abspath(final_path):
        shutil.move(work_path, final_path)
    return True


class _Throttle:
    """원본 fps 가 달라도 목표 fps 에 맞춰 프레임을 고른다."""

    def __init__(self, fps):
        self.set_fps(fps)
        self.next_due = 0.0

    def set_fps(self, fps):
        self.period = 1.0 / max(1.0, float(fps))

    def due(self, t):
        if t + self.period * 0.5 < self.next_due:
            return False
        self.next_due = self.next_due + self.period if t - self.next_due < self.period else t + self.period
        return True


# ---------------------------------------------------------------------- 이벤트 영상
class ClipJob:
    def __init__(self, event_id, path, frames, event_t, end_t, on_done):
        self.event_id = event_id
        self.path = path
        self.frames = frames  # [(t, jpeg bytes)], 녹화 중에는 계속 늘어남
        self.event_index = len(frames)
        self.event_t = event_t
        self.end_t = end_t
        self.on_done = on_done
        self.done = False
        self.ok = False

    @property
    def pre_sec(self):
        return self.event_t - self.frames[0][0] if self.frames else 0.0

    @property
    def fps(self):
        if len(self.frames) < 2:
            return 10.0
        span = self.frames[-1][0] - self.frames[0][0]
        return max(2.0, min(30.0, (len(self.frames) - 1) / span)) if span > 0 else 10.0

    def frame(self, i):
        data = self.frames[i][1]
        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


class ClipRecorder:
    def __init__(self, pre_sec=10, post_sec=10, fps=12, quality=85):
        self.pre_sec = float(pre_sec)
        self.post_sec = float(post_sec)
        self.quality = int(quality)
        self.throttle = _Throttle(fps)
        self.buffer = collections.deque()
        self.jobs = []
        self._writer_q = queue.Queue()
        self._thread = threading.Thread(target=self._writer_loop, name="clip-writer", daemon=True)
        self._thread.start()

    @property
    def fps(self):
        return 1.0 / self.throttle.period

    @fps.setter
    def fps(self, value):
        self.throttle.set_fps(value)

    def push(self, frame, t):
        """감시 중 매 프레임 호출. 녹화 fps 에 맞춰 골라 JPEG 로 보관한다."""
        if not self.throttle.due(t):
            return
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if not ok:
            return
        item = (t, buf.tobytes())
        self.buffer.append(item)
        while self.buffer and t - self.buffer[0][0] > self.pre_sec:
            self.buffer.popleft()
        done = []
        for job in self.jobs:
            job.frames.append(item)
            if t >= job.end_t:
                done.append(job)
        for job in done:
            self.jobs.remove(job)
            self._writer_q.put(job)

    def start_clip(self, event_id, path, t, on_done=None):
        """이벤트 영상 녹화 시작. 반환: ClipJob (재생 창이 녹화 중인 프레임을 바로 볼 수 있음)."""
        if len(self.jobs) >= 6:  # 동시 녹화 제한(메모리 보호)
            return None
        job = ClipJob(event_id, path, list(self.buffer), t, t + self.post_sec, on_done)
        self.jobs.append(job)
        return job

    def flush(self):
        """종료 시 진행 중인 녹화를 마저 저장."""
        for job in list(self.jobs):
            self._writer_q.put(job)
        self.jobs.clear()

    def _writer_loop(self):
        while True:
            job = self._writer_q.get()
            ok = False
            try:
                ok = self._write(job)
            except Exception:  # noqa: BLE001 - 녹화 실패가 앱을 멈추면 안 됨
                ok = False
            job.ok, job.done = ok, True
            if job.on_done:
                try:
                    job.on_done(job.event_id, job.path if ok else "", ok)
                except Exception:  # noqa: BLE001
                    pass

    def _write(self, job):
        frames = list(job.frames)
        if len(frames) < 2:
            return False
        first = job.frame(0)
        h, w = first.shape[:2]
        for _attempt in range(3):  # 코덱이 빈 파일을 만들면 다음 코덱으로 다시
            writer, work_path, used = open_writer(job.path, job.fps, (w, h))
            if writer is None:
                return False
            for i in range(len(frames)):
                frame = first if i == 0 else job.frame(i)
                if frame is None:
                    continue
                if frame.shape[0] != h or frame.shape[1] != w:
                    frame = cv2.resize(frame, (w, h))
                writer.write(frame)
            if finish_writer(writer, work_path, job.path, used):
                return True
        return False


# ---------------------------------------------------------------------- 상시 녹화
class ContinuousRecorder:
    """감시 화면을 일정 길이(기본 5분) MP4 파일로 계속 저장."""

    def __init__(self, rec_cfg, log=None):
        self.log = log or (lambda msg: None)
        self.q = queue.Queue(maxsize=90)
        self.dropped = 0
        self.current = None
        self.configure(rec_cfg)
        self._thread = threading.Thread(target=self._loop, name="continuous", daemon=True)
        self._thread.start()

    def configure(self, rec_cfg):
        self.rec_cfg = dict(rec_cfg)
        self.enabled = bool(self.rec_cfg.get("continuous", True))
        self.fps = max(1.0, float(self.rec_cfg.get("cont_fps", 8)))
        self.segment_sec = max(30.0, float(self.rec_cfg.get("segment_min", 5)) * 60)
        if not hasattr(self, "throttle"):
            self.throttle = _Throttle(self.fps)
        self.throttle.set_fps(self.fps)

    def push(self, frame, t):
        if not self.enabled or not self.throttle.due(t):
            return
        try:
            self.q.put_nowait((t, frame))
        except queue.Full:
            self.dropped += 1

    def close(self):
        self.q.put(None)
        self._thread.join(timeout=5)

    def _loop(self):
        writer = work_path = final_path = used = None
        seg_start = 0.0
        size = None
        day = None

        def close_segment():
            nonlocal writer, work_path, final_path
            if writer is not None:
                try:
                    finish_writer(writer, work_path, final_path, used)
                except OSError as exc:
                    self.log(f"[상시 녹화] 파일 마무리 실패: {exc}")
            writer = work_path = final_path = None
            self.current = None

        while True:
            try:
                item = self.q.get(timeout=1.0)
            except queue.Empty:
                if writer is not None and not self.enabled:
                    close_segment()
                continue
            if item is None:
                close_segment()
                return
            t, frame = item
            h, w = frame.shape[:2]
            today = time.strftime("%Y%m%d", time.localtime(t))
            if writer is None or (w, h) != size or t - seg_start >= self.segment_sec or today != day:
                close_segment()
                try:
                    folder = sub_dir(self.rec_cfg, "continuous", t)
                except OSError as exc:
                    self.log(f"[상시 녹화] 폴더를 만들 수 없음: {exc}")
                    continue
                final_path = os.path.join(folder, time.strftime("%Y%m%d_%H%M%S", time.localtime(t)) + ".mp4")
                writer, work_path, used = open_writer(final_path, self.fps, (w, h))
                if writer is None:
                    self.log("[상시 녹화] 영상 저장기를 열 수 없음")
                    final_path = None
                    continue
                self.current = work_path
                seg_start, size, day = t, (w, h), today
            writer.write(frame)


# ---------------------------------------------------------------------- 용량 관리
def _remove_stale_temp(folder, older_than=3600):
    now = time.time()
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if name.startswith("_gg_"):
                path = os.path.join(root, name)
                try:
                    if now - os.path.getmtime(path) > older_than:
                        os.remove(path)
                except OSError:
                    pass


def _list_files(folder):
    out = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if name.startswith("_gg_") or not name.lower().endswith(VIDEO_EXT):
                continue
            path = os.path.join(root, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            out.append((st.st_mtime, st.st_size, path))
    out.sort()
    return out


def _remove_empty_dirs(folder):
    for root, dirs, files in os.walk(folder, topdown=False):
        if root != folder and not dirs and not files:
            try:
                os.rmdir(root)
            except OSError:
                pass


def enforce_cap(folder, cap_bytes, protect=(), keep_recent_sec=60):
    """폴더 합계가 cap 을 넘으면 오래된 파일부터 지워 cap 의 90% 아래로. 반환: (지운 개수, 지운 바이트)."""
    if cap_bytes <= 0 or not os.path.isdir(folder):
        return 0, 0
    files = _list_files(folder)
    total = sum(f[1] for f in files)
    if total <= cap_bytes:
        return 0, 0
    target = cap_bytes * 0.9
    now = time.time()
    removed = freed = 0
    for mtime, size, path in files:
        if total <= target:
            break
        if path in protect or now - mtime < keep_recent_sec:
            continue
        try:
            os.remove(path)
        except OSError:
            continue
        total -= size
        removed += 1
        freed += size
    _remove_empty_dirs(folder)
    return removed, freed


class StorageJanitor:
    """1분마다 용량을 점검해 오래된 녹화부터 지운다."""

    def __init__(self, get_rec_cfg, log=None, protect=None, interval=60):
        self.get_rec_cfg = get_rec_cfg
        self.log = log or (lambda msg: None)
        self.protect = protect or (lambda: ())
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="janitor", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        wait = 5.0
        while not self._stop.wait(wait):
            wait = self.interval
            try:
                self.run_once()
            except Exception as exc:  # noqa: BLE001
                self.log(f"[용량 관리] 오류: {exc}")

    def run_once(self):
        rec = self.get_rec_cfg()
        root = records_root(rec)
        gb = 1024 ** 3
        protect = set(p for p in self.protect() if p)
        for kind, key, default in (("continuous", "cont_cap_gb", 10), ("events", "event_cap_gb", 3)):
            _remove_stale_temp(os.path.join(root, kind))
            n, freed = enforce_cap(os.path.join(root, kind), float(rec.get(key, default)) * gb, protect)
            if n:
                label = "상시 녹화" if kind == "continuous" else "이벤트 영상"
                self.log(f"[용량 관리] {label} 용량 초과 → 오래된 파일 {n}개 삭제 ({freed / gb:.2f}GB)")
        min_free = float(rec.get("min_free_gb", 5)) * gb
        try:
            free = shutil.disk_usage(root).free
        except OSError:
            return
        if free < min_free:
            cont = os.path.join(root, "continuous")
            files = _list_files(cont) if os.path.isdir(cont) else []
            n = 0
            for _mtime, size, path in files:
                if free >= min_free or path in protect:
                    continue
                try:
                    os.remove(path)
                except OSError:
                    continue
                free += size
                n += 1
            _remove_empty_dirs(cont)
            if n:
                self.log(f"[용량 관리] 디스크 여유 부족 → 상시 녹화 {n}개 삭제")
            if free < min_free:
                self.log(f"[용량 관리] 디스크 여유 공간이 {free / gb:.1f}GB 로 부족합니다. 녹화 폴더를 다른 드라이브로 바꾸세요.")
