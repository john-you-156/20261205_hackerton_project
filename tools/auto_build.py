"""L540 자동 빌드 — 상주 감시 (작업 스케줄러가 창 없이 실행·유지).

20초마다 저장소(GitHub)에 새 코드가 올라왔는지 보고, 있으면 바로 받아서 빌드한 뒤
GateGuard.zip 을 구글 드라이브/OneDrive 의 GateGuard_release 폴더(및 release_target.txt 경로, USB)로 보낸다.

Victus 가 곧바로 알 수 있게 같은 폴더에 GateGuard_status.json 을 쓴다.
  - 빌드 시작 즉시 {"state": "building", "commit", "subject", "started", "expected_sec"}
  - 끝나면 "ready"(ZIP 전달 완료) 또는 "failed"(이유)
  - 쉬는 동안에도 5분마다 "checked"(L540 이 살아 있다는 표시) 갱신
Victus 의 GateGuard 는 30초마다 이 파일과 ZIP 을 보고 '새 버전 준비 중' / '업데이트할까요?' 를 띄운다.

    pythonw tools/auto_build.py           상주 감시 (작업 스케줄러가 실행)
    python  tools/auto_build.py --once    한 번만 확인해서 새 코드면 빌드
    python  tools/auto_build.py --force   지금 바로 빌드
기록: 저장소 폴더의 auto_build.log
"""
import json
import os
import shutil
import socket
import string
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(REPO, "auto_build.log")
LOCK = os.path.join(REPO, ".auto_build.lock")
STATS = os.path.join(REPO, ".auto_build_stats.json")
TASK_MARK = os.path.join(REPO, ".auto_build_task_v2")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
RELEASE_DIR = "GateGuard_release"
STATUS_NAME = "GateGuard_status.json"

POLL_SEC = 20            # 새 코드 확인 주기
HEARTBEAT_SEC = 300      # 쉬는 동안 '살아 있음' 기록 주기
MAX_RUN_SEC = 100 * 60   # 이만큼 돌고 나면 스스로 끝냄 → 작업 스케줄러가 1분 안에 다시 실행(옛 2시간 제한 대비)
DEFAULT_BUILD_SEC = 360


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


# ---------------------------------------------------------------------- 전달 위치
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


def cloud_targets():
    """두 PC 가 같은 계정으로 동기화하는 클라우드 폴더 + release_target.txt."""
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
    return _uniq(out)


def targets():
    return _uniq(cloud_targets() + drive_roots((2,)))  # + 꽂혀 있는 USB


def _uniq(paths):
    seen, uniq = set(), []
    for t in paths:
        k = os.path.normcase(os.path.abspath(t))
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    return uniq


# ---------------------------------------------------------------------- Victus 에게 알리는 상태 파일
_status = {}
_status_errors = set()


def write_status(**fields):
    """GateGuard_status.json 갱신 (클라우드 폴더에만, 다 쓴 뒤 이름 바꾸기)."""
    _status.update(fields)
    _status["pc"] = socket.gethostname()
    _status["checked"] = time.time()
    data = json.dumps(_status, ensure_ascii=False, indent=1)
    for t in cloud_targets():
        try:
            os.makedirs(t, exist_ok=True)
            dst = os.path.join(t, STATUS_NAME)
            tmp = dst + ".part"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, dst)
            _status_errors.discard(t)
        except OSError as exc:
            if t not in _status_errors:  # 같은 오류를 20초마다 기록하지 않게
                _status_errors.add(t)
                log(f"상태 파일 쓰기 실패: {t} ({exc})")


def expected_build_sec():
    try:
        with open(STATS, encoding="utf-8") as f:
            durs = json.load(f).get("durations", [])
    except (OSError, ValueError):
        durs = []
    if not durs:
        return DEFAULT_BUILD_SEC
    durs = sorted(durs[-5:])
    return int(durs[len(durs) // 2])


def record_build_sec(sec):
    try:
        with open(STATS, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data["durations"] = (data.get("durations", []) + [round(sec)])[-10:]
    try:
        with open(STATS, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError:
        pass


# ---------------------------------------------------------------------- 빌드
def _venv_python():
    win = os.path.join(REPO, ".venv", "Scripts", "python.exe")
    return win if os.path.exists(win) else sys.executable


def build_and_publish():
    """반환: (성공 여부, 실패 이유). 자동 점검(셀프테스트)을 빌드와 동시에 돌리고, 둘 다 통과해야 전달."""
    env = dict(os.environ, GG_QUIET="1", PYTHONIOENCODING="utf-8")
    vpy = _venv_python()
    parallel = run([vpy, os.path.join("tools", "req_stamp.py"), "check"], 60)[0] == 0
    selftest = None
    st_log = os.path.join(REPO, ".auto_build_selftest.log")
    if parallel:  # 패키지가 그대로면 셀프테스트를 빌드와 동시에(시간 절약)
        st_out = open(st_log, "wb")
        selftest = subprocess.Popen([vpy, "main.py", "--selftest"], cwd=REPO, env=env, stdin=subprocess.DEVNULL,
                                    stdout=st_out, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
    log("빌드 시작 (build.bat fast" + (", 셀프테스트 동시 실행)" if parallel else ", 패키지 설치 포함)"))
    try:
        code, out = run(["cmd", "/c", "build.bat", "nopause", "fast"], 3600, env)
    except BaseException:
        if selftest is not None:
            selftest.kill()
            st_out.close()
        raise
    tail = "\n".join(out.splitlines()[-15:])
    if selftest is None:
        with open(st_log, "wb") as st_out:
            st_code = subprocess.run([vpy, "main.py", "--selftest"], cwd=REPO, env=env, stdin=subprocess.DEVNULL,
                                     stdout=st_out, stderr=subprocess.STDOUT, timeout=1800,
                                     creationflags=NO_WINDOW).returncode
    else:
        try:
            st_code = selftest.wait(timeout=1800)
        finally:
            st_out.close()
    zip_path = os.path.join(REPO, "dist", "GateGuard.zip")
    if code != 0 or not os.path.exists(zip_path):
        log(f"빌드 실패 (코드 {code})\n{tail}")
        return False, "빌드 실패 (L540 auto_build.log 참고)"
    if st_code != 0:
        try:
            with open(st_log, encoding="utf-8", errors="replace") as f:
                st_tail = "\n".join(f.read().splitlines()[-25:])
        except OSError:
            st_tail = ""
        log(f"셀프테스트 실패 → 전달하지 않음\n{st_tail}")
        return False, "자동 점검(셀프테스트) 실패 → 이 버전은 보내지 않음"
    log("빌드·셀프테스트 완료")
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
        return False, "전달할 구글 드라이브 폴더 없음"
    return True, ""


def dist_version():
    try:
        with open(os.path.join(REPO, "dist", "GateGuard", "VERSION.txt"), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


# ---------------------------------------------------------------------- 새 코드 확인
def upstream_ref():
    code, ref = run(["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], 30)
    if code != 0 or "/" not in ref:
        return None, None
    remote, branch = ref.split("/", 1)
    return remote, branch


def remote_sha():
    """GitHub 의 최신 커밋(가벼운 ls-remote). 실패하면 None."""
    remote, branch = upstream_ref()
    if not remote:
        return None
    code, out = run(["git", "ls-remote", remote, f"refs/heads/{branch}"], 60)
    if code != 0 or not out:
        return None
    return out.split()[0]


_net_ok = True


def cycle(force=False):
    """새 코드가 있으면 받아서 빌드. 반환: 자동 빌드 프로그램(tools/auto_build.py)이 바뀌었는지."""
    global _net_ok
    _c, head = run(["git", "rev-parse", "HEAD"], 30)
    sha = remote_sha()
    if sha is None:
        if _net_ok:
            log("GitHub 확인 실패 (인터넷/로그인 확인) — 계속 다시 시도합니다")
        _net_ok = False
        return False
    if not _net_ok:
        log("GitHub 확인 다시 됨")
    _net_ok = True
    if sha == head and not force:
        return False
    changed_self = False
    if sha != head:
        code, out = run(["git", "fetch", "--quiet"], 180)
        if code != 0:
            log(f"git fetch 실패: {out[-300:]}")
            return False
        _c, subject = run(["git", "log", "-1", "--format=%h %s", "@{u}"], 30)
        log(f"새 코드 발견: {subject}")
        code, out = run(["git", "pull", "--ff-only"], 300)
        if code != 0:
            log(f"git pull 실패: {out[-500:]}")
            write_status(state="failed", commit=sha[:7], subject=subject.split(" ", 1)[-1],
                         finished=time.time(), reason="L540 에서 코드 받기 실패(git pull)")
            return False
        _c, diff = run(["git", "diff", "--name-only", head, "HEAD", "--", "tools/auto_build.py"], 30)
        changed_self = bool(diff.strip())
        _c, names = run(["git", "diff", "--name-only", head, "HEAD"], 30)
        files = [n.strip() for n in names.splitlines() if n.strip()]
        if files and all(n.lower().endswith(".md") for n in files) and not force:
            log("문서(.md)만 바뀜 → 빌드 생략")  # HANDOFF.md 등 인계 문서 갱신은 앱에 영향 없음
            return changed_self
    _c, short = run(["git", "rev-parse", "--short", "HEAD"], 30)
    _c, subject = run(["git", "log", "-1", "--format=%s", "HEAD"], 30)
    t0 = time.time()
    expected = expected_build_sec()
    write_status(state="building", commit=short, subject=subject, started=t0, expected_sec=expected,
                 finished=None, reason="", version="")
    ok, reason = build_and_publish()
    dur = time.time() - t0
    if ok:
        record_build_sec(dur)
        log(f"새 버전 전달 완료 ({dur / 60:.1f}분)")
        write_status(state="ready", finished=time.time(), version=dist_version(), build_sec=round(dur))
    else:
        write_status(state="failed", finished=time.time(), reason=reason)
    return changed_self


def upgrade_task():
    """옛 설치(10분마다, 2시간 제한)를 1분마다·시간 제한 없음으로 바꾼다(한 번만). 실패해도 감시는 동작."""
    if os.name != "nt" or os.path.exists(TASK_MARK):
        return
    ps = ("$t = Get-ScheduledTask -TaskName 'GateGuardAutoBuild' -ErrorAction Stop; "
          "$t.Triggers[0].Repetition.Interval = 'PT1M'; "
          "$t.Settings.ExecutionTimeLimit = 'PT0S'; "
          "Set-ScheduledTask -InputObject $t -ErrorAction Stop | Out-Null; 'OK'")
    try:
        code, out = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], 120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        code, out = 1, repr(exc)
    if code == 0 and out.strip().endswith("OK"):
        log("작업 스케줄러 설정 갱신: 1분마다 확인, 시간 제한 없음")
        with open(TASK_MARK, "w", encoding="ascii") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S"))
    else:
        log("작업 스케줄러 설정 갱신 실패(그래도 감시는 됩니다. 원하면 install_auto_build.bat 다시 실행): "
            + out[-200:])
        with open(TASK_MARK, "w", encoding="ascii") as f:  # 매번 다시 시도하지 않게
            f.write("failed")


# ---------------------------------------------------------------------- 한 개만 실행
def pid_alive(pid):
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire_lock():
    try:
        with open(LOCK, encoding="ascii") as f:
            pid = int(f.read().strip() or 0)
    except (OSError, ValueError):
        pid = 0
    if pid and pid != os.getpid() and pid_alive(pid):
        return False
    with open(LOCK, "w", encoding="ascii") as f:
        f.write(str(os.getpid()))
    return True


def release_lock():
    try:
        with open(LOCK, encoding="ascii") as f:
            if f.read().strip() == str(os.getpid()):
                os.remove(LOCK)
    except OSError:
        pass


def main():
    force = "--force" in sys.argv
    once = "--once" in sys.argv or force
    if not acquire_lock():
        if once:
            print("자동 빌드가 이미 돌고 있습니다 (잠시 뒤 다시).")
        return
    try:
        if once:
            cycle(force=force)
            return
        upgrade_task()
        log("자동 빌드 감시 시작 (20초마다 확인)")
        write_status()
        start = last_beat = time.time()
        while time.time() - start < MAX_RUN_SEC:
            try:
                if cycle():
                    log("자동 빌드 프로그램이 새 버전으로 바뀜 → 다시 시작")
                    break
            except Exception as exc:  # noqa: BLE001 - 예기치 못한 오류도 기록만 하고 계속
                log(f"오류: {exc!r}")
            if time.time() - last_beat >= HEARTBEAT_SEC:
                write_status()
                last_beat = time.time()
            time.sleep(POLL_SEC)
    finally:
        release_lock()


if __name__ == "__main__":
    main()
