"""경보음 + 음성 안내.

- 경보음: assets/alarm.wav (없으면 자동 생성). 원하는 소리로 바꿔도 된다.
- 음성: assets/voice_zone.wav / voice_tailgate.wav / voice_reverse.wav 가 있으면 재생,
        없으면 Windows 내장 음성합성(한국어 음성)으로 안내한다.
"""
import math
import os
import shutil
import struct
import subprocess
import threading
import time
import wave

from .paths import resource

IS_WIN = os.name == "nt"
if IS_WIN:
    import winsound  # noqa: E402


def make_siren_wav(path, seconds=1.6, rate=22050):
    """두 음 사이렌 wav 생성(외부 파일 없이 동작하도록)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    frames = bytearray()
    n = int(seconds * rate)
    for i in range(n):
        t = i / rate
        freq = 960 if int(t * 4) % 2 == 0 else 720
        env = min(1.0, i / 400, (n - i) / 400)
        val = 0.55 * env * (math.sin(2 * math.pi * freq * t) + 0.3 * math.sin(4 * math.pi * freq * t))
        frames += struct.pack("<h", int(max(-1.0, min(1.0, val)) * 32000))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return path


def _play_wav_blocking(path):
    if not path or not os.path.exists(path):
        time.sleep(1.0)
        return
    if IS_WIN:
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_NODEFAULT)
        return
    for player in ("paplay", "aplay", "afplay"):
        exe = shutil.which(player)
        if exe:
            subprocess.run([exe, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            return
    print("\a", end="", flush=True)
    time.sleep(1.0)


def speak_windows(text):
    """Windows 내장 음성합성. 한국어 음성이 설치돼 있으면 그것을 고른다."""
    if not IS_WIN or not text:
        return
    safe = text.replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'ko-KR' } | Select-Object -First 1;"
        "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) };"
        "$s.Rate = 1;"
        f"$s.Speak('{safe}')"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


class AlarmPlayer:
    def __init__(self, cfg_alarm):
        self.cfg = dict(cfg_alarm)
        self._lock = threading.Lock()
        self._end = 0.0
        self._stop = threading.Event()
        self._thread = None
        self._pending_voice = None
        self.siren = self._siren_path()

    def _siren_path(self):
        path = resource(*self.cfg.get("sound_file", "assets/alarm.wav").replace("\\", "/").split("/"))
        if not os.path.exists(path):
            try:
                path = make_siren_wav(path)
            except OSError:
                return ""
        return path

    def update(self, cfg_alarm):
        self.cfg = dict(cfg_alarm)
        self.siren = self._siren_path()

    @property
    def active(self):
        return time.time() < self._end and not self._stop.is_set()

    def trigger(self, event_type="zone", spoken=""):
        if not self.cfg.get("enabled", True):
            return
        with self._lock:
            self._end = time.time() + float(self.cfg.get("duration_sec", 6))
            self._pending_voice = (event_type, spoken)
            self._stop.clear()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="alarm", daemon=True)
                self._thread.start()

    def stop(self):
        self._stop.set()
        self._end = 0.0
        if IS_WIN:
            try:
                winsound.PlaySound(None, 0)
            except RuntimeError:
                pass

    def _voice(self):
        with self._lock:
            pending, self._pending_voice = self._pending_voice, None
        if not pending:
            return
        event_type, spoken = pending
        custom = resource("assets", f"voice_{event_type}.wav")
        if os.path.exists(custom):
            _play_wav_blocking(custom)
        elif self.cfg.get("tts", True):
            speak_windows(spoken)

    def _loop(self):
        while not self._stop.is_set() and time.time() < self._end:
            _play_wav_blocking(self.siren)
            if self._stop.is_set():
                break
            self._voice()
