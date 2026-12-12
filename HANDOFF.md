# HANDOFF — GateGuard 개발 결과 종합 및 Claude Code 인수인계서

마지막 갱신: **2026-12-13 (KST)** · 작성: **Antigravity** → 인계 대상: **Claude Code**  
저장소: `https://github.com/john-you-156/20261205_hackerton_project` (Public)  
브랜치: **`feature/gateguard-app`** (최신 코드 커밋 **`6b6f71b`**, 태그 **`v1.0`**, `main` 브랜치도 `6b6f71b` 기준 병합·동기화 완료)  
작업 규칙·코드 지도는 `AGENTS.md`, Claude Code 자동 로드 지침은 `CLAUDE.md`, 전체 사용법은 `README.md` 참고.

---

## 0. 인수인계 즉시 확인 사항 (최우선)

### ① 로컬 미커밋 수정 1건 있음 (`C:\dev\GateGuard_src\gateguard\ui\app.py:1113`)
- 2026-12-12 05:42에 로컬 워킹트리에 아래 1줄 수정이 적용되어 있으며 **아직 미커밋·미푸시 상태**입니다(이 인계 문서 커밋에서는 의도적으로 건드리지 않고 그대로 두었습니다):
  ```python
  # gateguard/ui/app.py:1113 (_finish_auto_setup 내부)
  - cur_t = float(getattr(src, "pos_sec", 0.0))
  + cur_t = float(getattr(src, "position", 0.0) or 0.0)  # 지금 보고 있는 영상 위치(초)
  ```
- **원인 및 판단**: `gateguard/capture.py:113` 의 `VideoSource` 실제 프로퍼티명이 `position` 이므로, 기존 `pos_sec` 는 항상 `0.0` 으로 떨어져 영상 파일의 `✨ 자동 설정` 시 꺼짐 장면 자동 탐색이 현재 재생 위치가 아닌 0초 근처만 찾던 실제 버그를 고치는 **유효한 수정**입니다.
- **권장 조치**: 사용자 동의 후 `.venv\Scripts\python.exe main.py --selftest` 통과 확인 → 커밋·푸시(`feature/gateguard-app` 및 필요 시 `main` 반영).

### ② 빌드·배포·제출 현황 (2026-12-13 기준)
- **L540 자동 빌드 (`tools/auto_build.py`)**: 정상 상주 동작 중 (`G:\내 드라이브\GateGuard_release\GateGuard_status.json` 하트비트 최신).
  - `feature/gateguard-app` 에 코드 커밋을 푸시하면 20초 내 자동 감지 → 셀프테스트+PyInstaller 빌드(~10분) → `GateGuard.zip` 업로드 → Victus 자동 업데이트 알림.
  - **문서(`.md`)만 바뀐 커밋은 L540 빌드를 자동 생략**합니다(`c0f0f33`).
- **최신 빌드 ZIP**: `G:\내 드라이브\GateGuard_release\GateGuard.zip` (`2026-12-07 12:05 6b6f71b`, 72.5 MB).
- **해커톤 제출·타 PC 배포용 통합 패키지(로컬 생성, `.gitignore` 대상)**:
  - `C:\dev\GateGuard_src\dist\GateGuard_submit.zip` 및 `C:\Users\yc884\Downloads\GateGuard_submit.zip` (73.2 MB)
    - 구성: `GateGuard.exe` + 전체 번들 DLL(Python/OpenCV/FFmpeg/Tcl-Tk/VC++ 런타임/certifi) + `models/face_detection_yunet_2023mar.onnx` + `demo/demo_gate_v2.mp4`(사전 생성 합성 영상) + `install.bat`/`uninstall.bat`(비관리자 권한 `%LOCALAPPDATA%\GateGuard` 폴백·`Unblock-File`·바탕화면/시작메뉴 바로가기) + `START_HERE.txt` + `source/`(git 추적 소스 전체).
    - 검증 완료: `GateGuard.exe --selftest` 종료코드 0, 전체 PE DLL 의존성 누락 0건, 한글+공백 경로 설치/실행/삭제 통과, `config.json`/토큰/`records`/`learn`/`logs` 완전 제외.
  - `C:\dev\GateGuard_src\dist\GateGuard_source.zip` (0.72 MB, 경량 소스 전용 + `start_demo_python.bat`).
- **GitHub 상태**: Public 저장소, `main`·`feature/gateguard-app`·태그 `v1.0` 모두 `6b6f71b` 기준 완료.

### ③ 절대 원칙 (작업 시 엄수)
- **사용자**: 코레일 역무원(태평역), 비개발자 → **한국어로 짧고 쉽게**, 할 일은 클릭 순서대로 안내.
- **절대 건드리지 말 것**: `C:\GateGuard\GateGuard` (Victus 실운영 앱 폴더).
- **절대 커밋·출력 금지**: `config.json`(텔레그램 봇 토큰), `learn/`, `records/`, `logs/`, 실제 CCTV 영상·사진.
- **코드 변경 전 확인**: 앱 설정 값 조정으로 해결 가능한지 먼저 보고, 코드 수정·브랜치 병합·설정 구조 변경 전 사용자에게 확인. 푸시 전 `main.py --selftest` → `"결과: 통과 ✅"` 필수.

---

## 1. 전체 개발 결과 종합 (`v0.1.0` / Release `v1.0`, 코드 커밋 31개)

Claude Code(1차 코어·감지·녹화·텔레그램·자동배포·연속입장·구간학습·흰색면적 기반 구축)와 Antigravity(2차 UI 개편·자유 ROI·얼굴 마스킹·이진화 모니터·가림 오탐 예외·이진화 학습 통합·1클릭 자동화·타 PC 포터블 패키징)가 이어받아 완성한 전체 기능 요약입니다.

| 영역 | 주요 구현 기능 | 핵심 파일 |
|---|---|---|
| **영상 입력·보정·성능** | USB 웹캠 / HDMI 캡처 / 영상 파일·RTSP 입력, 벽시계 기준 프레임 스킵(`grab`/`retrieve`)으로 4K·60fps 영상도 실속 재생, GPU(D3D11) 디코딩 시도, 4점 원근 보정 + `⤢ 영상 확대` 단일 행렬 합성 및 ROI 자동 좌표 변환(`crop_remap`), 일시정지 중 ROI 즉시 표시·신호 끊김 오경보 방지 | `capture.py`, `geometry.py`, `pipeline.py` |
| **경광등 감지 (색상 + 이진화)** | ① `ColorRule`: 색 범위+형태(16×16 템플릿)·점등/점멸·유지시간 ② `BrightRule(ColorRule)`: 흑백 이진화 흰색 면적이 평소 대비 ○배·+○px 증가 시 켜짐(점등/점멸·경보 로직 공유) ③ **물체 가림 오탐 예외 처리**: 옷·신체 등이 ROI의 `occlude_pct`(기본 50%, 0~100% 전역/개별 조정) 이상 덮고 바깥 링까지 이어지면 `occluded=True` 로 경보 제외 및 평소 면적 오염 방지 | `detector.py`, `colorutil.py`, `overlay.py` |
| **학습·자동화 파이프라인** | ① **`◎ 켜짐 학습`·`○ 정상 학습` 이진화 기준 통합**(`learn_bright_on` / `learn_bright_off`): 연필 자유 그리기 + `Ctrl` 정밀 감속(75/50/25%), 켜짐→정상 / 정상→켜짐 어느 순서든 동일 수렴 ② **`✨ 자동 설정`(전구 1클릭)**: 켜진 전구 1클릭 → ±6px 밝기 피크 스냅 → 전구 윤곽선 자동 분할 → 맞춤 다각형 ROI + 이진화 켜짐 학습 + (영상 파일) 가림 없는 꺼짐 장면 자동 탐색(`find_off_frame_in_video`)으로 정상 학습·경보 기준까지 원스톱 완료 ③ **`◎ 구간으로 점멸 학습` 이진화 업그레이드**: 하얗게 번지는 전구도 `lampness` 가 정확히 켜짐 판별 + `learn_lamp_bright`·`BrightRule` 검증으로 이진화 ROI·점멸 조건·최적 기준값 자동 생성 | `learn.py`, `segment_learn.py`, `ui/app.py` |
| **꼬리물기(연속 입장) & 조합 경보** | 통로별 **양방향(기본)/한 방향** 연속 입장 박스(같은 방향 ○초 안 ○명 경보, 반대 방향 통과 시 연속 끊김, 밀착 1.7배 덩어리 2명 분할), 설정 창 실시간 움직이는 예시(`entry_preview.py`), 다중 ROI **AND/OR** 조합 규칙(`combine.py`). *(A-B 통과선은 사용자 요청으로 기본 OFF `features.lines=false`)* | `detector.py`, `combine.py`, `ui/entry_preview.py`, `ui/dialogs.py` |
| **UI·모니터링·조작 편의** | 상단 토글식 2단 메뉴(`감지·ROI ▸` / `화면 ▸` / `경보·설정 ▸`, 최소폭 980px 안 잘림), `■ ROI 박스` + `✎ 자유 ROI`(연필 다각형), `Ctrl+휠` 최대 16배 확대·축소, 실시간 영상 반영 6배 돋보기 + 빨간 중앙 십자, **ROI 이진화 상태 모니터 별도 창**(`binary_monitor.py`: 원본·이진화·15초 그래프·전환 로그), **ROI 및 학습 복사·붙여넣기**(`Ctrl+C`/`Ctrl+V`, 우클릭 메뉴, `cx/cy` 자동 평행이동), 파일 재생 막대(`playbar.py`), 이벤트 영상 즉시 재생 창(`player.py`) | `ui/app.py`, `ui/dialogs.py`, `ui/binary_monitor.py`, `ui/playbar.py`, `ui/player.py` |
| **경보·녹화·텔레그램·개인정보** | 경보음(`assets/alarm.wav`) + Windows 한국어 음성(TTS), 사건 전 10초 메모리 버퍼 + 전후 20초 MP4 이벤트 녹화 + 5분 단위 상시 녹화 + 자동 용량 관리(상시 10GB / 이벤트 3GB / 디스크 여유 5GB), CSV/앱 로그, 텔레그램 사진·영상 전송 + **전송 직전 사람 얼굴 자동 마스킹**(`facemask.py`, `models/face_detection_yunet_2023mar.onnx` 227KB 번들 + Haar 자동 폴백, **PC 원본 녹화는 유지**, 전송용 임시본만 타원 모자이크+블러, 3프레임당 1회 감지로 고속 처리) | `alarm.py`, `recorder.py`, `notifier.py`, `facemask.py`, `eventlog.py`, `ui/telegram_dialog.py` |
| **검증·빌드·자동배포** | 화면 없는 **9종 셀프테스트**(`selftest.py`, 9종 전원 통과: 기본 색 / 큰 박스 학습 / 점등·점멸 / AND·OR / 연속 입장 양방향 / 구간 점멸 학습 / 영상 확대 / 흰색 면적 / 물체 가림 예외), L540 20초 상주 자동 빌드(`tools/auto_build.py`) → Google Drive → Victus 30초 자동 감지·업데이트(`updates.py`, `tools/update.ps1`, 설정·학습·녹화 보존) | `selftest.py`, `demo.py`, `updates.py`, `build.bat`, `make_zip.bat`, `tools/*` |

---

## 2. 핵심 내부 구조 & 설정 키 레퍼런스

### 상단 메뉴 구성 (`gateguard/ui/app.py`)
- **1행(항상 표시)**: `영상 소스` · `▶ 감시 시작` · `⏸ 화면 정지` | `감지·ROI ▸` · `화면 ▸` · `경보·설정 ▸` | (오른쪽 끝) `⟳ 업데이트`
- **2행 펼침(`sub_wrap`)**:
  - `감지·ROI`: **`✨ 자동 설정`** · `■ ROI 박스` · `✎ 자유 ROI` · `◎ 켜짐 학습` · `○ 정상 학습` · `□ 흰색 면적` · `▣ 연속 입장` · `전체 삭제` (최소 창 폭 980px 기준 활성 시 877px, 안 잘림)
  - `화면`: `4점 화면 보정` · `보정 해제` · `⤢ 영상 확대` · `확대 초기화` · `📊 이진화 모니터`
  - `경보·설정`: `시험 경보` · `경보 조건` · `휴대폰 알림` · `설정` · `녹화 폴더`
- **우클릭 메뉴**: ROI 복사/붙여넣기, 켜짐 학습만 붙여넣기, 이진화 모니터 창 열기, 구간 점멸 학습(`color`·`bright` 모두), 방식 전환(색상 ↔ 흰색 면적 ↔ 움직임).

### 주요 설정 키 (`gateguard/config.py` 및 `zone` dict)
- 전역 설정 추가·핵심 키:
  - `ui.ctrl_slow_pct`: `50` (`75` / `50` / `25` 중 선택 — 그리기 중 `Ctrl` 키 누르면 커서 이동 감속)
  - `color.occlude_pct`: `50` (`0`~`100`, `0`=끔 — ROI 물체 가림 오탐 예외 비율)
  - `notify.mask_faces`: `True` (텔레그램 전송 사진·영상만 얼굴 자동 마스킹)
  - `crop`: `None` 또는 `[x1, y1, x2, y2]` (보정 화면 비율)
  - `features.lines`: `False` (A-B 통과선 기본 비활성)
- 이진화 ROI (`zone["mode"] == "bright"`):
  - `bright_thr`(120~245, Otsu 또는 `learn_bright_on` 계산), `bright_ratio`(기본 1.5), `bright_add`(기본 3), `bright_base_frac`(평소 흰 면적 ÷ ROI 면적), `bright_on_frac`(켜짐 학습 흰 면적 비율), `bright_off_p95`(평소 배경 밝기 95% 분위수), `hold_sec`(기본 0.3), `occlude_pct`(선택, 없으면 전역값 사용).
  - `learn_bright_on` 은 연필/자동 마스크 내부 상위 50% 밝은 핵심부(`on_core`)와 배경(`bg_hi`) 사이 `0.35 * bg_hi + 0.65 * on_core` (120~245 클램프)로 `bright_thr` 를 계산해 테두리 여유를 조금 넓게 그려도 기준값이 무너지지 않도록 설계.
  - `BrightRule.measure` 와 `ColorRule.measure` 모두 ROI 바깥 링까지 이어지는 큰 물체(움직임 `fg` 또는 정지한 흰/동일색 물체)가 `occlude_pct` 이상 덮으면 `occluded=True` 반환, 경보 및 평소 면적 누적에서 제외.

### 주요 구현 메모
- **돋보기 (`ui/app.py`)**: `self.view = (s, ox, oy, w, h)` (`캔버스 x = ox + 영상 x × s`), `_show_frame` 에서 새 프레임마다 `_update_loupe()` 호출해 재생 중 영상이 실시간 반영됨. 캔버스 이탈(`_on_leave`) 시 `self.mouse = None` 처리. 돋보기 중앙 십자 색상은 빨간색 `(0, 0, 255)`. `Ctrl+휠` 은 `root` 바인딩(최대 16배).
- **무거운 영상 재생 (`capture.py`, `pipeline.py`, `geometry.py`)**: `_loop_file` 이 벽시계로 목표 프레임을 계산해 사이 프레임은 `grab()` 스킵, 표시 프레임만 `retrieve()`. 초당 최대 30장(`MAX_OUT_FPS`), 판정용 축소는 `geo.shrink`(1/2 정수배 선축소).
- **얼굴 마스킹 (`facemask.py`)**: OpenCV C++ 로더의 Windows 한글 경로 실패를 피하기 위해 모델·입력 영상을 `ascii_work_dir` 로 임시 복사(`_ascii_copy`). `build.bat` 이 `models/face_detection_yunet_2023mar.onnx` 를 `dist/GateGuard/models/` 로 복사.

---

## 3. 최근 커밋 히스토리 (새 것이 위)

| 커밋 | 내용 |
|---|---|
| *(이 커밋)* | Claude Code 인수인계 종합 정리 (`CLAUDE.md` 신규 추가, `HANDOFF.md`·`AGENTS.md` 최신화 — 문서만 변경, L540 빌드 생략) |
| `6b6f71b` (`v1.0`) | ROI·이진화 학습 자동화 2종(`learn.py`, `segment_learn.py`, `app.py`): ① `✨ 자동 설정`(전구 1클릭 윤곽선 분할·맞춤 다각형 ROI·이진화 켜짐 학습·영상 꺼짐 장면 자동 탐색) ② `◎ 구간으로 점멸 학습` 이진화 업그레이드(`lampness` 개선, `learn_lamp_bright`, `BrightRule` 검증). **`main` 병합 및 Release `v1.0` 기준 커밋** |
| `0a3abaa` | `◎ 켜짐 학습`·`○ 정상 상태 학습` 이진화 기법 기준으로 통합(`learn_bright_on`/`learn_bright_off`, ON→OFF / OFF→ON 어느 순서든 수렴, 이진화 학습값 붙여넣기 지원) |
| `97d1628` | ROI 물체 가림 오탐 방지 예외 처리(`detector.py`, `config.py`, `overlay.py`, `dialogs.py`, `binary_monitor.py`, `selftest.py` 9번 테스트): 옷·신체 등이 `occlude_pct`(기본 50%) 이상 덮고 바깥 링까지 이어지면 `[가림 예외 ○○%]` 로 제외 |
| `e52a40f` | 현장 요청 4종: ① 텔레그램 얼굴 자동 마스킹(`facemask.py`, YuNet ONNX 227KB 번들 + Haar 폴백, 원본 유지) ② 켜짐 학습 연필 자유 그리기 + `Ctrl` 정밀 감속(75/50/25%) ③ ROI 이진화 모니터 별도 창(`binary_monitor.py`) ④ ROI·학습 복사/붙여넣기(`Ctrl+C`/`V`, `cx/cy` 평행이동) |
| `a8f2708` | 돋보기 창 실시간 영상 반영(`_show_frame` → `_update_loupe()`, `_on_leave` 정리) |
| `17a7a98` | `■ ROI 박스` 이름 변경, `✎ 자유 ROI`(연필 다각형) 추가, `Ctrl+휠` `root` 바인딩(최대 16배), 돋보기 중앙 십자 빨간색 변경 |
| `cc6c75d` | 상단 가로 메뉴 토글식 2단 정리(`감지·ROI ▸` / `화면 ▸` / `경보·설정 ▸`, 최소폭 980px 안 잘림) |
| `419c796` | `HANDOFF.md` 대회 당일용 정리 |
| `be084d8` | `□ 흰색 면적` 박스(`BrightRule`, `BrightDialog` 실시간 이진화 미리보기, 셀프테스트 8번) |
| `bea4f5b` | `⤢ 영상 확대`(게이트 구역 크롭·확대, `geo.crop_remap`, 셀프테스트 7번) |
| `545ef92` | `◎ 구간으로 점멸 학습`(`segment_learn.py`, `entry_preview.py`, 셀프테스트 6번) |
| `5793465` | 휠 확대·이동 + 6배 돋보기 창 |
| `47daa24` | 일시정지 중 ROI 즉시 표시·신호 끊김 오경보 수정 |
| `c0f0f33` | L540 자동 빌드: 문서(`.md`)만 바뀐 커밋 빌드 생략 |
| `c90e7ac` | 무거운 영상 파일 실속 재생(`grab`/`retrieve`, GPU 디코딩) + `AGENTS.md`/`HANDOFF.md` 도입 |
| `93e8903`~`d97bc4d` | 1차 코어 구현(경광등 색+형태 학습, 연속 입장 양방향, AND/OR 규칙, 전후 10초 녹화·상시 녹화·용량 관리, 이벤트 재생 창, 텔레그램 알림, L540↔Victus 자동 업데이트) |

---

## 4. 미확인 사항 & 다음 개발 과제 (Claude Code 권장 우선순위)

### P0 — 즉시 확인·처리 권장
1. **로컬 미커밋 버그 수정 반영 (`gateguard/ui/app.py:1113`)**:
   - `src.pos_sec` → `src.position` 1줄 수정 확인 → `python main.py --selftest` 통과 → 커밋·푸시(`feature/gateguard-app`) → 필요 시 `main` 도 Fast-Forward 동기화.
   - 주의: 푸시하면 L540이 새 EXE를 자동 빌드하므로(약 10분), 사용자가 원할 때 진행.

### P1 — 단기 완성도·문서 정비
2. **12-07 추가 기능 Victus 실기 점검**:
   - `✨ 자동 설정`(실제 태평역 게이트 영상 & 실시간 카메라), `✎ 자유 ROI`, `Ctrl` 정밀 감속, `📊 이진화 모니터` 창, ROI 복사·붙여넣기, `occlude_pct` 물체 가림 예외, 텔레그램 YuNet 얼굴 마스킹 실제 전송 속도·화질 확인.
   - `capture.py` GPU 디코딩(D3D11) 실제 Windows 동작 여부 확인(안 되면 자동 폴백이라 기능 영향은 없음).
3. **`README.md` 최신화**:
   - 현재 `README.md` 는 2026-12-07 09:25 기준이라 그 이후 추가된 토글 메뉴, `✨ 자동 설정`, `✎ 자유 ROI`, `Ctrl` 감속, 이진화 학습 통합, 물체 가림 예외, `📊 이진화 모니터`, ROI 복사·붙여넣기, 텔레그램 얼굴 자동 마스킹 설명이 아직 반영되지 않음.
4. **포터블 설치기(`install.bat` / `uninstall.bat`) 저장소 정식 편입 검토**:
   - 12-07 제출용 `dist\GateGuard_submit.zip` 제작 시 넣은 비관리자 설치 스크립트(`C:\GateGuard` 또는 `%LOCALAPPDATA%\GateGuard`, `Unblock-File`, 바탕화면/시작메뉴 바로가기, 기존 설정 보존)를 `tools/` 와 `build.bat` 에 정식 포함할지 사용자와 결정.

### P2 — 향후 고도화 후보 (사용자 요청 시 착수)
5. **양쪽 동시 진입 경보**: 한 번에 한 방향 통과 규칙 위반 감지.
6. **실제 CCTV 기반 연속 입장 튜닝 & 사람 AI(YOLO) 보완**: `models/yolov8n.onnx` 를 활용한 겹친 승객 인원 세기 정밀도 향상.
7. **경량(차분) 업데이트**: 전체 70MB ZIP 대신 변경 파일만 전송해 Victus 업데이트 속도 단축.
8. **운영 확장**: 다중 카메라 동시 감시, 시간대별 부정승차 통계·대시보드, 게이트 태그 신호 연동.

---

## 5. 현장 증상별 빠른 대처표 (앱 화면 기준 — 코드 수정 전 먼저 확인)

| 증상 | 먼저 해 볼 것 |
|---|---|
| `□ 흰색 면적` / 이진화 ROI **오경보** | 박스 우클릭 → 흰색 면적 설정: 배수 1.5→**2**, 유지 시간 0.3→**0.5초**, 밝기 기준값↑. 옷·사람이 덮을 때 오경보면 `물체 가림 예외` 를 50%→**35~40%** 로 낮춤. 불 꺼진 장면에서 `○ 정상 학습` 다시 실행 |
| 이진화 ROI **경보 안 남** | `화면 ▸ 📊 이진화 모니터` 또는 박스 설정 창에서 불 켜질 때 흰 면적이 기준선을 넘는지 확인. 안 넘으면 기준값↓ / 배수 1.3. **`▶ 감시 시작`** 이 켜져 있는지 확인(시작 후 3초 `warmup_sec` 및 처음부터 켜진 불 `ignore_initial` 은 무시됨) |
| ROI·학습 설정이 번거로움 | 불 켜진 장면에서 `⏸ 화면 정지` → `감지·ROI ▸ ✨ 자동 설정` → 전구 한가운데 1클릭 → `[예]`. 영상 파일 깜빡임은 타임라인 우클릭 구간 드래그 → `◎ 구간으로 점멸 학습` |
| 영상이 느림 | 상태 줄 배속 표시 확인(0.9배 미만이면 무거운 영상). `화면 ▸ ⤢ 영상 확대` 로 게이트 구역만 잘라 감시 |
| 텔레그램이 안 감 | 인터넷(와이파이·핫스팟) 확인 → `경보·설정 ▸ 휴대폰 알림` → `테스트 전송 (사진 포함)` |
| 원인 모를 오류 | Victus `C:\GateGuard\GateGuard\logs\app_YYYYMMDD.log`, `events_YYYYMMDD.csv`, `crash_*.log`. L540 빌드는 `C:\GateGuard\auto_build.log` |

---

## 6. 사용자 요청 누적 기록 (요약)
- 초기~12-06: 경광등 빨간불 감지(색+형태 학습·점등/점멸), 연속 입장 박스(양방향), A-B 통과선 비활성화, AND/OR 경보 조건, 사건 전후 10초 녹화·상시 녹화·용량 관리, 이벤트 영상 즉시 재생, 텔레그램 전송, L540↔Victus 자동 업데이트, 무거운 영상 실속 재생, `⤢ 영상 확대`, `◎ 구간으로 점멸 학습`, `□ 흰색 면적` 박스.
- 12-07 오전 (Antigravity 작업):
  - 09:31 상단 가로 메뉴 토글식 2단 정리 (`cc6c75d`)
  - 09:58 `■ ROI 박스` 개명, `✎ 자유 ROI`(연필), `Ctrl+휠` 확대·축소, 돋보기 빨간 십자 (`17a7a98`)
  - 10:03 돋보기 창 실시간 영상 반영 (`a8f2708`)
  - 10:40 텔레그램 얼굴 자동 마스킹(YuNet+Haar, 원본 유지), 켜짐 학습 연필 + `Ctrl` 감속(75/50/25%), ROI 이진화 모니터 별도 창, ROI·학습 복사/붙여넣기 (`e52a40f`)
  - 11:05 ROI 물체 가림(기본 50%, 조정 가능) 오탐 방지 예외 처리 (`97d1628`)
  - 11:21 `◎ 켜짐 학습`·`○ 정상 상태 학습` 이진화 기법 기준 통합 (`0a3abaa`)
  - 11:55 `✨ 자동 설정`(전구 1클릭) + `◎ 구간으로 점멸 학습` 이진화 업그레이드 (`6b6f71b`)
- 12-07 오후 (제출·배포):
  - 타 PC 포터블·간편설치 제출 패키지(`GateGuard_submit.zip` 73.2 MB / `GateGuard_source.zip` 0.72 MB) 제작 및 실기·한글경로·DLL 검증 완료.
  - `feature/gateguard-app` → `main` 병합(`6b6f71b`), Public 전환, GitHub Release `v1.0` 게시.
- 12-12 05:42: 로컬 `gateguard/ui/app.py:1113` (`pos_sec` → `position`) 1줄 수정(미커밋 상태).
- 12-13: 전체 개발 결과 종합 및 Claude Code 인수인계 준비 (`CLAUDE.md` 신규 생성, `HANDOFF.md`·`AGENTS.md` 갱신).

---

## 7. Claude Code 인수인계 시작 프롬프트 (그대로 복사해서 붙여넣기)

```
너는 이제 GateGuard 프로젝트를 Antigravity 로부터 다시 인수인계받아 이어서 개발·유지보수한다.

[프로젝트 위치 및 저장소]
- 로컬 개발 폴더: C:\dev\GateGuard_src  (가상환경: .venv\Scripts\python.exe)
- GitHub 저장소: https://github.com/john-you-156/20261205_hackerton_project (Public)
- 작업 브랜치: feature/gateguard-app (main 및 Release v1.0 도 6b6f71b 기준 동기화됨)
- 주의: C:\GateGuard\GateGuard 는 실제 사용하는 Victus 앱 폴더라 절대 건드리지 마.

[처음 할 일]
1. C:\dev\GateGuard_src 에서 CLAUDE.md → AGENTS.md → HANDOFF.md 순서로 읽어.
2. git status 와 git diff 를 확인해. (HANDOFF.md 0번 절에 적힌 gateguard/ui/app.py:1113 의 로컬 미커밋 1줄 수정이 아직 남아 있는지 먼저 확인해.)
3. .venv\Scripts\python.exe main.py --selftest 를 실행해 9가지 자동 점검이 "결과: 통과 ✅" 인지 확인해.
4. 현재 상태와 HANDOFF.md 4번 절(P0/P1/P2 과제)을 5줄 이내로 요약하고, 어떤 작업부터 진행할지 나에게 물어봐.

[작업 규칙]
- 나는 개발자가 아니야. 한국어로 짧고 쉽게, 내가 할 일은 클릭 순서대로 알려 줘.
- 코드 수정·브랜치 병합·설치 구조 변경은 하기 전에 먼저 물어봐.
- feature/gateguard-app 에 코드 커밋을 푸시하면 L540 이 자동 빌드해 Victus 에 배포하므로, 반드시 셀프테스트 통과 후 푸시하고 HANDOFF.md 도 함께 갱신해.
- config.json(텔레그램 봇 토큰), learn/, records/, logs/, 실제 CCTV 영상·사진은 절대 커밋하거나 출력하지 마.
```
