# CLAUDE.md — Claude Code 프로젝트 안내 (GateGuard)

> 세션을 시작하면 **`AGENTS.md`**(작업 규칙·설계 불변식·코드 지도)와 **`HANDOFF.md`**(최신 개발 결과·미커밋 변경·다음 과제)를 먼저 읽으세요.

## 프로젝트 요약
- **GateGuard** (`v0.1.0`, GitHub Release `v1.0` / 커밋 `6b6f71b`): 지하철 개찰구 CCTV 화면(USB 카메라 / HDMI 캡처 / 영상 파일)을 감시해 **게이트 경광등 점등·점멸(색상 + 밝기 이진화)** 및 **같은 방향 연속 입장(꼬리물기)** 을 감지하고, 경보음·한국어 음성 안내·사건 전후 10초 녹화·**얼굴 자동 마스킹 텔레그램 전송**을 수행하는 Windows 데스크톱 앱(Python 3.11 + Tkinter + OpenCV + PyInstaller).
- **사용자**: 코레일 역무원(태평역), 비개발자. **항상 한국어로 짧고 쉽게**, 사용자가 할 일은 클릭 순서대로 안내하고 전문 용어는 풀어서 설명한다.

## 저장소·브랜치·PC 환경
- 원격 저장소: `https://github.com/john-you-156/20261205_hackerton_project` (Public)
- 작업 브랜치: **`feature/gateguard-app`** (`main` 도 `v1.0` 시점 동기화됨; L540 자동 빌드는 `feature/gateguard-app` 감시)
- 개발 폴더(현재 PC): `C:\dev\GateGuard_src` (가상환경: `.venv\Scripts\python.exe`)
- **절대 금지**: `C:\GateGuard\GateGuard` (Victus 실운영 앱 폴더) 직접 수정 금지.

## 필수 작업 규칙
1. **코드 변경 전 확인**: 단순 설정 숫자 조정으로 해결 가능한지 먼저 보고, 코드 수정·브랜치 병합·대량 삭제·설정 구조 변경 전에는 사용자에게 먼저 묻는다.
2. **푸시 전 필수 검증**: 코드(`.py` 등)를 바꾸면 반드시 `.venv\Scripts\python.exe main.py --selftest` 가 끝에 **`결과: 통과 ✅`** 로 끝나는지 확인한 뒤 푸시한다.
3. **자동 배포 주의**: `feature/gateguard-app` 에 코드 커밋을 푸시하면 L540(`tools/auto_build.py`)이 20초 내 감지 → 자동 빌드 → Google Drive `GateGuard_release\GateGuard.zip` 업로드 → Victus 업데이트 알림으로 이어진다. *(문서 `.md` 만 바뀐 커밋은 빌드를 자동 생략함.)*
4. **인계 문서 동기화**: 푸시할 때마다 `HANDOFF.md` 를 최신 상태로 갱신한다.
5. **보안·개인정보 엄수**: `config.json`(텔레그램 봇 토큰), `learn/`, `records/`, `logs/`, 실제 CCTV 영상·사진은 절대 커밋하거나 화면에 출력하지 않는다.
6. **줄바꿈·인코딩**: `.bat`·`.ps1` 은 CRLF, `.ps1` 은 **UTF-8 BOM** 유지. Windows PowerShell 5.1 환경에서 한글 커밋 메시지는 UTF-8 파일로 `git commit -F <file>` 사용 권장.
7. **설계 불변식 (`AGENTS.md` 준수)**: A-B 통과선 기본 OFF(`features.lines=false`), 연속 입장 박스 기본 양방향, 영상 파일 벽시계 실속 재생, 확대 시 `geo.crop_remap`, 업데이트 시 `config.json`/`learn/`/`records/`/`logs/` 보존.

## 자주 쓰는 명령 (`C:\dev\GateGuard_src`)
```powershell
.\.venv\Scripts\python.exe main.py --selftest   # 9종 자동 점검 (화면 없음, 필수)
.\.venv\Scripts\python.exe main.py --demo       # 합성 시연 영상 + ROI 자동 설정 실행
.\.venv\Scripts\python.exe main.py              # 일반 실행
```
