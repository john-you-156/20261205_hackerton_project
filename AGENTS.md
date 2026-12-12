# AGENTS.md — GateGuard 작업 규칙 (Antigravity·Claude 등 AI 에이전트 공통)

> **먼저 `HANDOFF.md` 를 읽으세요.** 지금 상태, 전체 개발 결과, 로컬 미커밋 변경, 다음 할 일이 거기 있습니다.
> 작업을 마치고 푸시할 때마다 `HANDOFF.md` 를 갱신해서, Claude Code·Antigravity 어느 에이전트든 바로 이어받을 수 있게 합니다.
> **운영/시연 주의**: `feature/gateguard-app` 에 코드 푸시 = L540 자동 빌드·Victus 배포(문서 `.md` 만 변경 시 빌드 생략). 현장 시연·발표 중에는 코드 푸시 금지.

## 프로젝트 한 줄
지하철 개찰구 CCTV 화면(USB 카메라로 모니터 촬영 또는 HDMI 분배·캡처)을 보며 **게이트 경광등 빨간불**과
**같은 방향 연속 통과(꼬리물기)** 를 감지하면 경보음 + 스냅샷 + 사건 전후 10초 녹화 + **텔레그램 전송**을 하는 Windows 앱.
해커톤(빅테크 해커톤, 2026-12) 참가작. Python 3.11 + Tkinter + OpenCV, PyInstaller 로 EXE.

## 사용자
- 코레일 역무원(태평역). 개발자가 아님 → **한국어로, 짧고 쉽게**, 사용자가 할 일은 클릭 단위 순서로 안내.
- 화면 글자·로그·README 는 한국어. 전문 용어는 풀어서.

## PC 와 배포 흐름 (중요)
| PC | 역할 | 위치 |
|---|---|---|
| **L540** | 빌드 전용. 저장소 클론 + `.venv`, 작업 스케줄러 `GateGuardAutoBuild` 가 `tools/auto_build.py` 상주 실행 | `C:\GateGuard` (저장소) |
| **Victus** (yc-laptop) | 실행 PC. 빌드된 EXE 사용 | `C:\GateGuard\GateGuard\GateGuard.exe` |

- 저장소: https://github.com/john-you-156/20261205_hackerton_project (Public), 작업 브랜치 **`feature/gateguard-app`** (`v1.0` 커밋 `6b6f71b` 기준 `main` 병합·동기화 완료; L540 자동 빌드는 `feature/gateguard-app` 감시)
- **푸시 = 배포**: L540 이 20초마다 새 커밋 확인 → 빌드(셀프테스트 통과해야) → 구글 드라이브 `내 드라이브\GateGuard_release\GateGuard.zip`
  + `GateGuard_status.json`(빌드 중/완성/실패) → Victus 앱이 30초마다 보고 "업데이트할까요?"
- 그래서 **깨진 코드를 푸시하지 말 것.** 푸시 전 반드시 셀프테스트 통과.
- 수동 배포: L540 `update_build.bat` → Victus 위쪽 `⟳ 업데이트`.

## 개발·검사 명령 (어느 PC 든 Python 3.9+ 64bit)
```
pip install -r requirements.txt
python main.py --selftest      # 필수: 합성 영상으로 9가지 점검, 끝에 "결과: 통과 ✅"
python main.py --demo          # 시연 모드(화면)
python main.py                 # 일반 실행
```
- 셀프테스트는 화면 없이 돈다. 화면(UI) 코드만 바꿨으면 최소한 `python -c "import gateguard.ui.app"` 로 문법 확인.
- 리눅스에서 `h264_v4l2m2m ... Failed to initialize VideoWriter` 오류 줄은 무시(코덱 자동 대체).
- 줄바꿈: `.bat`·`.ps1` 는 `.gitattributes` 로 CRLF. `.ps1` 는 **UTF-8 BOM 유지**(한글 깨짐 방지).

## 코드 지도
```
main.py                     진입점 (--demo, --selftest, --make-demo)
gateguard/capture.py        영상 입력(USB/HDMI/파일). 파일은 실제 시간에 맞춰 재생(무거우면 색 변환 없이 건너뜀), GPU 디코딩 시도
gateguard/pipeline.py       감시 루프: 보정→(영상 확대 구역)→축소→움직임(MOG2)→판정→경보·스냅샷·녹화·전송
                            원본→작업 화면 행렬 하나(_matrix)에 보정·확대가 합쳐짐. config["crop"]=[x1,y1,x2,y2](보정 화면 비율)
gateguard/detector.py       판정: ColorRule(경광등 점등/점멸·학습), BrightRule(흰색 면적: 이진화 흰 점 면적이 평소의 ○배↑,
                            ColorRule 상속 — 점등/점멸·경보 처리 공유, mode "bright"), EntryRule(연속 입장, 양방향), ZoneRule(움직임)
gateguard/combine.py        경보 조건 AND/OR 규칙
gateguard/learn.py          경광등 켜짐/정상 학습(이진화 통합 + 색·형태) + 전구 1클릭 ✨ 자동 설정(auto_setup_from_click, 꺼짐 장면 자동 탐색)
gateguard/segment_learn.py  영상 구간(A~B)에서 깜빡이는 불빛 찾기 → 이진화(learn_lamp_bright)·색상 점멸 조건·켜짐/정상 학습 자동 + 판정 검증
gateguard/recorder.py       사건 전 10초 메모리 버퍼, 이벤트 영상, 상시 녹화, 용량 정리
gateguard/notifier.py       텔레그램 전송 큐(전송 직전 얼굴 자동 마스킹 호출)
gateguard/facemask.py       텔레그램 전송용 사진·영상 사람 얼굴 자동 마스킹(YuNet ONNX 우선, Haar 자동 대체; PC 원본 미변경)
gateguard/updates.py        Victus: 새 버전 ZIP·L540 상태 파일 확인
gateguard/overlay.py        영상 위 표시(한글)
gateguard/demo.py           합성 시연 영상(demo_gate_v2.mp4) + ROI 프리셋
gateguard/selftest.py       화면 없는 점검 9가지
gateguard/ui/app.py         메인 화면(돋보기·휠 확대 포함), ui/dialogs.py 설정 창들, ui/playbar.py 파일 재생 막대(오른쪽 끌기 구간 선택),
                            ui/player.py 이벤트 영상 창, ui/entry_preview.py 연속 입장 설정 창의 움직이는 예시,
                            ui/dialogs.py BrightDialog(흰색 면적 설정: 기준값 슬라이더 + 실시간 이진화 미리보기),
                            ui/binary_monitor.py ROI 이진화 상태 변화 실시간 모니터링 별도 창(원본·이진화·15초 그래프·전환 로그)
tools/auto_build.py         L540 상주 자동 빌드·전달·상태 파일
tools/update.ps1            Victus 업데이트(설정·학습·녹화 보존)
build.bat / make_zip.bat    L540 빌드
```

## 지켜야 할 설계 (되돌리지 말 것)
- **A-B 통과선은 사용자 요청으로 꺼 둠**(`config.features.lines=false`). 꼬리물기는 연속 입장 박스로 한다.
- 연속 입장 박스: 새 박스 기본 **양방향**. 같은 방향으로 ○초 안 ○명이면 경보, 반대 방향 통과가 끼면 연속 끊김.
- 판정 시간은 **벽시계** 기준 → 영상 파일은 반드시 실제 속도로 재생돼야 함(capture.py `_loop_file`).
- 영상 확대 구역을 바꾸면 ROI 좌표를 `geo.crop_remap` 으로 옮긴다(app.apply_crop). 보정을 바꾸면 확대 구역은 해제.
- 설정(`config.json`), 학습(`learn/`), 녹화(`records/`)는 업데이트해도 보존. 설정 키를 바꾸면 `config.py` 기본값·마이그레이션도.
- 시연 영상 장면을 바꾸면 `demo.VIDEO_NAME` 버전을 올리고 `demo.EXPECTED`·셀프테스트 기대값을 맞출 것.
- `config.json` 에는 **텔레그램 봇 토큰**이 있다. 절대 커밋·출력·공유하지 말 것(.gitignore 에 있음).
- CCTV 영상·사진은 개인정보. 저장소에 올리지 말 것.

## 커밋·푸시 습관
1. 셀프테스트 통과 확인 → 2. `HANDOFF.md` 갱신(현재 상태·다음 할 일·최신 커밋) → 3. 한국어 커밋 메시지 → 4. `git push origin feature/gateguard-app`
5. 사용자에게: 무엇이 바뀌었는지 + Victus 에서 할 일(보통 "업데이트할까요?" → 예)만 짧게.
