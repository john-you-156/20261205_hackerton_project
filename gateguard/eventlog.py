"""이벤트 기록: logs/events_YYYYMMDD.csv (엑셀에서 바로 열림) + logs/app_YYYYMMDD.log."""
import csv
import os
import threading
import time

from .paths import data_dir

FIELDS = ["이벤트ID", "일시", "유형", "ROI", "상세", "스냅샷", "녹화영상"]


class EventLog:
    def __init__(self):
        self.dir = data_dir("logs")
        self._lock = threading.Lock()

    def _day(self):
        return time.strftime("%Y%m%d")

    def write_event(self, ev):
        path = os.path.join(self.dir, f"events_{self._day()}.csv")
        new = not os.path.exists(path)
        row = [
            ev["id"],
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ev["t"])),
            ev["kind"],
            ev["name"],
            ev.get("detail", ""),
            ev.get("snapshot", ""),
            ev.get("clip", ""),
        ]
        with self._lock:
            with open(path, "a", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(FIELDS)
                w.writerow(row)

    def info(self, msg):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n"
        path = os.path.join(self.dir, f"app_{self._day()}.log")
        with self._lock:
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass
