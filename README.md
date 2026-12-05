# Lyra (Musea) — Apple Music-Style Lyrics, Korean Pronunciation & Game Overlay Studio

<p align="center">
  <img src="assets/lyra_icon.png" width="112" alt="Lyra App Icon" />
</p>

Windows용 **Apple Music 감성 가사 리서치 · 한국어 발음 자동 생성 · YouTube 음원 싱크 재생 · 게임 오버레이 HUD** 데스크톱 애플리케이션입니다.

---

## 주요 기능

### 1. YouTube Content-ID + 공신력 음원 DB 통합 리서치
- **NAVER VIBE 공식 음원 DB** + **LRCLIB 글로벌 싱크 가사 DB** + **YouTube Content-ID 음원 인식** 실시간 병렬 검색
- **iTunes / Deezer** 고해상도 앨범 아트 자동 보강
- 애니 OST나 모호한 한글 검색어·오타(예: `나루토 go`, `나루토 위아 파이팅 빌리버`, `진격의 거인 심장을 바쳐라`, `요아소비 아이돌`)도 YouTube Content-ID로 원곡(`FLOW - Go!!!`, `Linked Horizon - 心臓を捧げよ!`)을 정확히 식별해 공식 싱크 가사와 앨범 커버를 바로 조회

### 2. 다국어 한국어 발음 가사 & 번역 엔진
- **일본어**: MeCab `UniDic-lite` 형태소 분석 + 구자체 정규화 + 조사(`は→와`, `へ→에`)·촉음(`っ`)·발음(`ん`) 반영
- **영어**: 팝/가사 슬랭 사전 + 13만 단어 `CMUDict` ARPAbet 음소 변환
- **중국어 / 혼합 언어**: `PyPinyin` 한어병음 → 한글 발음 변환 및 한·영 혼합 가사 구간 처리
- `[ 원문 + 발음 | 발음만 | 원문 + 발음 + 번역 | 원문만 ]` 원클릭 표시 전환

### 3. YouTube 공식 마스터 음원 정밀 매칭 · 싱크 & 볼륨 제어
- **5중 정밀 스코어링(`Provided to YouTube` Studio Art Track 우선 매칭)**: 아티스트·곡명·언어 버전(예: 윤하 일본어판 `ほうき星` vs 한국어판 `혜성`)·곡 길이를 교차 검증하여 가사 타임라인과 정확히 일치하는 공식 마스터 음원을 자동 연동
- **다른 영상 선택기(`다른 영상`)**: 공식 마스터 / MV / 다른 언어·버전 상위 6개 후보를 클릭 한 번으로 즉시 교체
- **원클릭 싱크 자동 보정**: 어떤 가사 줄이든 **우클릭 → `지금 재생 위치에 이 줄 싱크 맞추기`**로 커스텀 MV/커버 영상도 한 번에 싱크 고정 (`±0.5s` 미세 보정 및 로컬 영구 저장 지원)
- 스튜디오 상단 바 · 스테이지 · 게임 오버레이 · 글로벌 단축키(`Alt + - / =`)로 부드러운 로그 볼륨 제어 및 음소거 지원

### 4. Apple Music 스타일 UI/UX & 유려한 애니메이션
- 앨범 커버 색상을 실시간 추출해 부드럽게 흐르는 **동적 그라데이션 가사 스테이지**
- 재생 시 커버 스케일 업, 실시간 3바 이퀄라이저, 원근 투명도(Depth-of-Field) 가사 스크롤, 크로스페이드 화면 전환

### 5. 로블록스 및 PC 게임 오버레이 HUD
- Windows 공식 `RegisterHotKey` API 사용 (관리자 권한 불필요 · 안티치트 안전)
- `WS_EX_TOPMOST` + `WS_EX_TRANSPARENT` 클릭 통과 고스트 모드로 알트탭 없이 게임 위에서 바로 검색·재생·열람

| 단축키 | 동작 |
| :--- | :--- |
| **`Alt + L`** | 게임 위에서 오버레이 열기 & 즉시 검색창 포커스 |
| **`Alt + K`** | 클릭 통과(고스트) 모드 ON / OFF (게임 조작 유지) |
| **`Alt + B`** | 미니멀 가사 전용 HUD ON / OFF |
| **`Alt + Space`** | YouTube 음악 & 싱크 가사 재생 / 일시정지 |
| **`Alt + ↑ / ↓`** | 클릭 통과 중 오버레이 가사 스크롤 |
| **`Alt + - / =`** | 게임 중 음악 볼륨 조절 (±8%) |

### 6. 로컬 라이브러리 영구 보관
- 저장한 곡(제목, 아티스트, 앨범 아트, 원문/발음/번역/싱크 가사, 연동된 YouTube 링크, 싱크 오프셋)을 `%USERPROFILE%\Documents\LyraLibrary\lyra_library.json`에 영구 저장
- 오프라인 열람, 가사·발음 직접 편집, `.txt` / `.lrc` / `.json` 내보내기 및 백업·가져오기 지원

---

## 실행 및 빌드 방법

```bash
pip install -r requirements.txt
python main.py
```

단일 Windows 실행 파일(`Lyra.exe`) 빌드 및 바탕화면 배포:

```bash
python build_exe.py
```
