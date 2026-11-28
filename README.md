# 왕초보 일본어 쇼츠 자동 생성 · 예약 업로드 (1채널 · 쿨 슬레이트 미니멀)

매일 오전 **06:00~08:00(KST) 사이의 랜덤한 시각**에 **쿨 슬레이트 미니멀** 디자인의 10단어 일본어 쇼츠를 자동 렌더링·예약 업로드하는 월 0원 파이프라인입니다.

## 폴더 구조

- `config/settings.json` — 디자인 컬러(`#F1F5F9` / `#2563EB` / `#0F172A`), CTA 문구(`구독하고 매일 함께 일본어 공부해요!`), TTS 음성, 캐릭터 위치 설정
- `data/words.csv` — Day 01~07(70단어) 왕초보 일본어 초기 데이터
- `data/CURRICULUM_GUIDE.md` — 왕초보 단어 선별 5대 기준 + 30일 로드맵 + 주간 단어 생성 프롬프트
- `src/render.py` — 1080×1920 프레임 카드 코랄 이미지 + `edge-tts` + 타이머 효과음 → MP4 자동 생성
- `src/fetch_sheet.py` — Google Sheets CSV 연동 (선택)
- `src/auth_once.py` — YouTube OAuth 최초 1회 로그인 토큰 발급기
- `src/upload.py` — YouTube Data API v3 예약 업로드 (`07:00 KST`)
- `src/run_daily.py` — 다음 미업로드 Day 자동 탐색 → 렌더 → 업로드 → `state/uploaded.json` 기록
- `.github/workflows/daily.yml` — 매일 05:30 KST 자동 실행 + 수동 테스트 렌더(`dry_run`)

---

## 0단계: 내 PC에 설치 없이 Day 01 영상부터 테스트 뽑기 (5분)

1. GitHub에서 새 **public 저장소** 생성 (예: `jp-shorts-auto`) 후 이 폴더 파일들을 업로드합니다.
2. 저장소 상단 **Actions** 탭 → **Daily Japanese Shorts Auto Upload** → **Run workflow** 클릭.
3. `day`: `1`, `dry_run`: **체크(true)** 상태로 실행합니다.
4. 약 40초 뒤 완료되면 하단 **Artifacts → `rendered-short-mp4`**에서 `day_01.mp4`를 내려받아 폰에서 재생해 봅니다.

---

## 1단계: YouTube 자동 업로드 연결 (딱 1회 · 약 20분)

1. [Google Cloud Console](https://console.cloud.google.com/) → 새 프로젝트 생성 (결제수단 불필요).
2. **API 및 서비스 → 라이브러리**에서 **YouTube Data API v3** 사용 설정.
3. **OAuth 동의 화면** 설정:
   - User Type: **외부(External)**
   - 앱 이름 입력 후 저장 → **프로덕션으로 게시(Publish App)** 클릭  
     *(중요: '테스트' 상태 그대로 두면 토큰이 7일마다 만료됩니다)*
4. **사용자 인증 정보 → 사용자 인증 정보 만들기 → OAuth 클라이언트 ID → 데스크톱 앱** 선택 후 JSON 파일 다운로드 → `secrets/client_secret.json`으로 저장.
5. PC에 Python 설치 후 최초 1회 로그인:
   ```powershell
   pip install -r requirements.txt
   python src/auth_once.py
   ```
   *(브라우저에서 '확인되지 않은 앱' 경고가 뜨면 `고급 → 안전하지 않음(이동)`을 눌러 본인 채널로 승인합니다.)*
6. 생성된 `secrets/token.json`의 전체 텍스트를 복사해 GitHub 저장소 **Settings → Secrets and variables → Actions → New repository secret**에 아래 이름으로 등록:
   - Name: `YOUTUBE_TOKEN_JSON`
   - Secret: (`token.json` 내용 전체 붙여넣기)

이제부터 매일 새벽 05:30에 자동 렌더되어 **07:00 KST에 예약 공개**됩니다.

---

## 2단계: 완전 무인 단어 자동 보충 (`GEMINI_API_KEY`, 무료)

초기 14일치(Day 01~14, 140단어)가 이미 들어 있고, 남은 미업로드 Day가 3일 미만이 되면 `src/auto_words.py`가 **무료 Gemini API**로 중복 없는 다음 3일치(30단어+예문+해석)를 자동 생성해 `data/words.csv`에 이어 붙이고 커밋합니다.

1. [Google AI Studio](https://aistudio.google.com/apikey)에서 무료 API 키 생성 (카드 등록 불필요).
2. GitHub Secrets에 `GEMINI_API_KEY` 이름으로 등록하면 단어 보충까지 완전 무인으로 굴러갑니다.

## 3단계: 7일 토큰 만료 없애기 (GitHub Pages → Google Cloud '앱 게시')

1. GitHub 저장소 **Settings → Pages → Source: Deploy from a branch (`main` / `/docs`)** 저장.
2. 생성된 무료 주소(`https://<깃허브아이디>.github.io/jp-shorts-auto/` 및 `.../privacy.html`)를 Google Cloud Console **Google 인증 플랫폼 → 브랜딩**에 입력.
3. **대상 → 앱 게시(Publish App)** 클릭 → 이제 OAuth 토큰이 7일마다 만료되지 않고 계속 유지됩니다.

## 4단계: 직접 만든 애니 캐릭터 넣기

배경이 투명한 PNG 캐릭터 이미지를 **`assets/character.png`** 위치에 넣으면, 커버·퀴즈·정답 카드 좌측 하단에 자동으로 합성됩니다. 크기와 여백은 `config/settings.json`의 `"character"` 항목에서 바로 조절할 수 있습니다.
