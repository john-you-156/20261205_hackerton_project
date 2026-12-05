"""실행 위치(소스/EXE)에 따라 데이터·리소스 폴더를 정한다."""
import os
import sys
import tempfile


def base_dir() -> str:
    """config.json, records/, logs/ 가 놓이는 폴더 (EXE 옆 또는 저장소 루트)."""
    override = os.environ.get("GATEGUARD_HOME")
    if override:
        os.makedirs(override, exist_ok=True)
        return override
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_dir() -> str:
    """번들된 assets/ 를 찾는 폴더 (PyInstaller 는 _MEIPASS)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return meipass
    return base_dir()


def resource(*parts: str) -> str:
    """사용자가 EXE 옆에 둔 파일을 우선 사용하고, 없으면 번들 리소스를 쓴다."""
    local = os.path.join(base_dir(), *parts)
    if os.path.exists(local):
        return local
    return os.path.join(resource_dir(), *parts)


def data_dir(name: str) -> str:
    path = os.path.join(base_dir(), name)
    os.makedirs(path, exist_ok=True)
    return path


def is_ascii(path: str) -> bool:
    try:
        path.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def ascii_work_dir(preferred: str) -> str:
    """OpenCV VideoWriter 는 Windows 에서 한글 경로에 쓰지 못하므로 ASCII 경로를 찾는다."""
    candidates = [
        preferred,
        tempfile.gettempdir(),
        os.environ.get("PUBLIC", ""),
        "C:\\GateGuard_tmp" if os.name == "nt" else "/tmp/gateguard_tmp",
    ]
    for cand in candidates:
        if not cand or not is_ascii(cand):
            continue
        try:
            os.makedirs(cand, exist_ok=True)
        except OSError:
            continue
        if os.access(cand, os.W_OK):
            return cand
    return preferred
