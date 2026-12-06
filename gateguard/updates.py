"""새 버전 자동 확인 (Victus, 30초마다).

L540 자동 빌드가 빌드를 시작하자마자 GateGuard_release/GateGuard_status.json 에 '빌드 중'을 적으므로
ZIP 이 오기 전에 '새 버전 준비 중'을 먼저 알 수 있다.
L540 자동 빌드가 구글 드라이브/OneDrive 의 GateGuard_release 폴더로 보낸 ZIP, 또는 카카오톡·메일로 받아
다운로드 폴더 등에 둔 ZIP 중에서 지금 실행 중인 것보다 새 빌드가 있는지 찾는다.
ZIP 안의 VERSION.txt(빌드 날짜·커밋)로 비교하고, 압축은 풀지 않는다.
"""
import glob
import json
import os
import string
import sys
import time
import zipfile

from .paths import base_dir

RELEASE_DIR = "GateGuard_release"
STATUS_NAME = "GateGuard_status.json"  # L540 자동 빌드가 쓰는 상태(빌드 중/완료/실패, 마지막 확인 시각)
CHECK_SEC = 30                          # Victus 가 새 버전을 확인하는 주기


def _exists_dir(path):
    try:
        return bool(path) and os.path.isdir(path)
    except OSError:
        return False


def quiet_drive_errors():
    """빈 카드리더·CD 드라이브를 살펴볼 때 Windows '디스크 없음' 창이 뜨지 않게 한다."""
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x8000)
        except (AttributeError, OSError):
            pass


def _drive_roots():
    if os.name != "nt":
        return []
    roots = []
    try:
        import ctypes

        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letter in enumerate(string.ascii_uppercase):
            if mask & (1 << i):
                root = f"{letter}:\\"
                if ctypes.windll.kernel32.GetDriveTypeW(root) in (2, 3):  # 이동식, 고정 디스크
                    roots.append(root)
    except (AttributeError, OSError):
        pass
    return roots


def sync_folders():
    """두 PC 가 같은 계정으로 동기화하는 클라우드 폴더 안의 GateGuard_release."""
    out = []
    for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        val = os.environ.get(key)
        if _exists_dir(val):
            out.append(os.path.join(val, RELEASE_DIR))
    for root in _drive_roots():
        for name in ("내 드라이브", "My Drive"):
            path = os.path.join(root, name)
            if _exists_dir(path):
                out.append(os.path.join(path, RELEASE_DIR))
    home = os.path.expanduser("~")
    for name in ("내 드라이브", "My Drive", "Google Drive", os.path.join("Google Drive", "내 드라이브"),
                 os.path.join("Google Drive", "My Drive")):
        path = os.path.join(home, name)
        if _exists_dir(path):
            out.append(os.path.join(path, RELEASE_DIR))
    return out


def search_places():
    home = os.path.expanduser("~")
    places = [base_dir()] + sync_folders()
    for sub in ("Downloads", "Desktop", os.path.join("OneDrive", "Desktop"), os.path.join("OneDrive", "바탕 화면"),
                os.path.join("Documents", "카카오톡 받은 파일"), os.path.join("OneDrive", "문서", "카카오톡 받은 파일"),
                os.path.join("Downloads", "KakaoTalk")):
        places.append(os.path.join(home, sub))
    places += _drive_roots()
    src = os.path.join(base_dir(), "update_source.txt")
    if os.path.exists(src):
        try:
            with open(src, encoding="utf-8-sig") as f:
                places += [line.strip() for line in f if line.strip()]
        except OSError:
            pass
    return places


def candidate_zips():
    seen = set()
    found = []
    for place in search_places():
        key = os.path.normcase(os.path.abspath(place))
        if key in seen or not _exists_dir(place):
            continue
        seen.add(key)
        for path in glob.glob(os.path.join(glob.escape(place), "GateGuard*.zip")):
            try:
                found.append((os.path.getmtime(path), path))
            except OSError:
                continue
    found.sort(reverse=True)
    return found


def zip_version(path):
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if name.replace("\\", "/").rsplit("/", 1)[-1] == "VERSION.txt":
                    raw = zf.read(name)
                    for enc in ("utf-8", "cp949"):
                        try:
                            return raw.decode(enc).strip()
                        except UnicodeDecodeError:
                            continue
    except (OSError, zipfile.BadZipFile):
        return ""
    return ""


def current_version():
    try:
        with open(os.path.join(base_dir(), "VERSION.txt"), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _installed_time():
    target = sys.executable if getattr(sys, "frozen", False) else os.path.join(base_dir(), "VERSION.txt")
    try:
        return os.path.getmtime(target)
    except OSError:
        return 0.0


def find_update(cache=None):
    """지금보다 새 빌드 ZIP 이 있으면 {"path", "version", "mtime"} 를, 없으면 None."""
    cur = current_version()
    if not cur:
        return None  # 소스로 실행 중이거나 버전 정보 없는 옛 빌드
    cache = cache if cache is not None else {}
    installed = _installed_time()
    for mtime, path in candidate_zips():
        if mtime < installed + 30:
            break  # 이보다 오래된 ZIP 은 볼 필요 없음
        key = (path, mtime)
        if key not in cache:
            cache[key] = zip_version(path)
        ver = cache[key]
        if not ver:
            continue
        if ver == cur:
            return None  # 가장 새 ZIP 이 지금 버전
        return {"path": path, "version": ver, "mtime": mtime}
    return None


def read_status():
    """L540 자동 빌드 상태(가장 최근 것). 없으면 None."""
    best = None
    for folder in sync_folders():
        path = os.path.join(folder, STATUS_NAME)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and (best is None or data.get("checked", 0) > best.get("checked", 0)):
            best = data
    return best


def version_commit(ver):
    """VERSION.txt 끝의 커밋(짧은 해시)."""
    parts = (ver or "").split()
    return parts[-1] if parts else ""


def describe_status(status, now=None):
    """상태 → (종류, 사람이 읽을 문장). 종류: building / failed / ready / None(지금 버전과 같거나 정보 없음)."""
    if not status:
        return None, ""
    now = time.time() if now is None else now
    commit = status.get("commit") or ""
    cur = version_commit(current_version())
    if not commit or (cur and commit.startswith(cur[:7])) or (cur and cur.startswith(commit[:7])):
        return None, ""
    state = status.get("state")
    subject = status.get("subject") or ""
    if state == "building":
        started = float(status.get("started") or now)
        if now - started > 3 * 3600:
            return None, ""  # 오래된 기록(L540 이 중간에 꺼짐)
        left = float(status.get("expected_sec") or 360) - (now - started)
        eta = f"약 {max(1, round(left / 60))}분 후 도착" if left > 45 else "곧 도착"
        return "building", f"L540 에서 새 버전 만드는 중: {subject} ({eta})"
    if state == "failed":
        return "failed", f"L540 새 버전 만들기 실패: {subject} — {status.get('reason', '')}"
    if state == "ready":
        return "ready", f"새 버전 완성, 구글 드라이브로 받는 중: {subject}"
    return None, ""


def l540_health(status, now=None):
    """L540 자동 빌드가 살아 있는지 한 줄."""
    if not status:
        return "L540 자동 빌드: 정보 없음"
    now = time.time() if now is None else now
    ago = max(0.0, now - float(status.get("checked") or 0))
    if ago > 15 * 60:
        return f"L540 자동 빌드: 응답 없음 ({ago / 60:.0f}분 전 마지막 확인)"
    return f"L540 자동 빌드: 정상 ({ago / 60:.0f}분 전 확인)"
