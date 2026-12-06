"""L540 자동 빌드 (작업 스케줄러가 10분마다 창 없이 실행).

저장소(GitHub)에 새 코드가 올라왔으면 받아서 빌드하고, 만든 GateGuard.zip 을
구글 드라이브/OneDrive 의 GateGuard_release 폴더(및 release_target.txt 경로, 꽂혀 있는 USB)로 보낸다.
Victus 의 GateGuard 가 그 ZIP 을 발견하면 '업데이트할까요?' 를 띄운다.

    python tools/auto_build.py          새 코드가 있을 때만 빌드
    python tools/auto_build.py --force  무조건 빌드
기록: 저장소 폴더의 auto_build.log
"""
import os
import shutil
import string
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(REPO, "auto_build.log")
LOCK = os.path.join(REPO, ".auto_build.lock")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
RELEASE_DIR = "GateGuard_release"


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n"
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 400_000:
            with open(LOG, "rb") as f:
                f.seek(-200_000, os.SEEK_END)
                tail = f.read()
            with open(LOG, "wb") as f:
                f.write(tail)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def run(cmd, timeout, env=None):
    proc = subprocess.run(
        cmd, cwd=REPO, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=timeout, creationflags=NO_WINDOW,
    )
    out = proc.stdout.decode("utf-8", errors="replace") if proc.stdout else ""
    return proc.returncode, out.strip()


def drive_roots(kinds=(2, 3)):
    if os.name != "nt":
        return []
    import ctypes

    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x8000)
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    roots = []
    for i, letter in enumerate(string.ascii_uppercase):
        root = f"{letter}:\\"
        if mask & (1 << i) and ctypes.windll.kernel32.GetDriveTypeW(root) in kinds:
            roots.append(root)
    return roots


def targets():
    out = []
    for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        val = os.environ.get(key)
        if val and os.path.isdir(val):
            out.append(os.path.join(val, RELEASE_DIR))
    for root in drive_roots((3,)):
        for name in ("내 드라이브", "My Drive"):
            path = os.path.join(root, name)
            if os.path.isdir(path):
                out.append(os.path.join(path, RELEASE_DIR))
    home = os.path.expanduser("~")
    for name in ("내 드라이브", "My Drive", "Google Drive", os.path.join("Google Drive", "내 드라이브"),
                 os.path.join("Google Drive", "My Drive")):
        path = os.path.join(home, name)
        if os.path.isdir(path):
            out.append(os.path.join(path, RELEASE_DIR))
    extra = os.path.join(REPO, "release_target.txt")
    if os.path.exists(extra):
        with open(extra, encoding="utf-8-sig") as f:
            out += [line.strip() for line in f if line.strip()]
    out += drive_roots((2,))  # 꽂혀 있는 USB
    seen, uniq = set(), []
    for t in out:
        k = os.path.normcase(os.path.abspath(t))
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    return uniq


def build_and_publish():
    env = dict(os.environ, GG_QUIET="1", PYTHONIOENCODING="utf-8")
    log("빌드 시작 (build.bat)")
    code, out = run(["cmd", "/c", "build.bat", "nopause"], 3600, env)
    tail = "\n".join(out.splitlines()[-15:])
    zip_path = os.path.join(REPO, "dist", "GateGuard.zip")
    if code != 0 or not os.path.exists(zip_path):
        log(f"빌드 실패 (코드 {code})\n{tail}")
        return False
    log("빌드 완료")
    sent = 0
    for t in targets():
        try:
            os.makedirs(t, exist_ok=True)
            dst = os.path.join(t, "GateGuard.zip")
            tmp = dst + ".part"
            shutil.copyfile(zip_path, tmp)  # 동기화 도중 반쪽 파일이 보이지 않게 다 쓴 뒤 이름 변경
            os.replace(tmp, dst)
            log(f"전달: {dst}")
            sent += 1
        except OSError as exc:
            log(f"전달 실패: {t} ({exc})")
    if not sent:
        log("구글 드라이브/OneDrive/USB 가 없어 전달 못 함 → dist\\GateGuard.zip 을 직접 보내세요")
    return True


def main():
    force = "--force" in sys.argv
    if os.path.exists(LOCK) and time.time() - os.path.getmtime(LOCK) < 7200:
        return  # 이전 빌드가 아직 진행 중
    try:
        with open(LOCK, "w") as f:
            f.write(str(os.getpid()))
        code, out = run(["git", "fetch", "--quiet"], 180)
        if code != 0:
            log(f"git fetch 실패 (인터넷/로그인 확인): {out[-300:]}")
            return
        _c, head = run(["git", "rev-parse", "HEAD"], 30)
        _c, upstream = run(["git", "rev-parse", "@{u}"], 30)
        if head == upstream and not force:
            return  # 새 코드 없음
        if head != upstream:
            _c, subject = run(["git", "log", "-1", "--format=%h %s", "@{u}"], 30)
            log(f"새 코드 발견: {subject}")
            code, out = run(["git", "pull", "--ff-only"], 300)
            if code != 0:
                log(f"git pull 실패: {out[-500:]}")
                return
        build_and_publish()
    except Exception as exc:  # noqa: BLE001 - 예기치 못한 오류도 기록만 하고 다음 주기에 재시도
        log(f"오류: {exc!r}")
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


if __name__ == "__main__":
    main()
