"""패키지 설치가 필요한지 확인 (build.bat 이 사용).

    python tools/req_stamp.py check   requirements.txt 가 지난 설치 때와 같으면 0, 다르면 1
    python tools/req_stamp.py write   지금 requirements.txt 로 설치 완료 기록
기록 파일: .venv/gg_requirements.sha
"""
import hashlib
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAMP = os.path.join(REPO, ".venv", "gg_requirements.sha")


def digest():
    h = hashlib.sha256()
    with open(os.path.join(REPO, "requirements.txt"), "rb") as f:
        h.update(f.read())
    h.update(b"pyinstaller|" + sys.version.encode())
    return h.hexdigest()


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "write":
        os.makedirs(os.path.dirname(STAMP), exist_ok=True)
        with open(STAMP, "w", encoding="ascii") as f:
            f.write(digest())
        return 0
    try:
        with open(STAMP, encoding="ascii") as f:
            return 0 if f.read().strip() == digest() else 1
    except OSError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
