"""GateGuard 실행 진입점.

  python main.py              화면 실행
  python main.py --demo       시연 모드(합성 개찰구 영상 + ROI 자동 설정)
  python main.py --selftest   화면 없이 감지 엔진 점검
  python main.py --make-demo out.mp4   시연용 합성 영상만 만들기
"""
import argparse
import sys


def main():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    ap = argparse.ArgumentParser(description="GateGuard 개찰구 무단통과 감지")
    ap.add_argument("--demo", action="store_true", help="시연 모드로 시작")
    ap.add_argument("--selftest", nargs="?", const="", metavar="VIDEO", help="화면 없이 감지 엔진 점검")
    ap.add_argument("--make-demo", metavar="OUT", help="시연용 합성 영상 생성")
    args = ap.parse_args()

    if args.selftest is not None:
        from gateguard.selftest import run_selftest

        sys.exit(run_selftest(args.selftest or None, keep=bool(args.selftest)))
    if args.make_demo:
        from gateguard.demo import make_demo_video

        print("생성:", make_demo_video(args.make_demo))
        return
    from gateguard.ui.app import run_app

    run_app(start_demo=args.demo)


if __name__ == "__main__":
    main()
