# 상승률 TOP30 테마 순환매 분석기

매일 저장한 한글 HWPX 형식의 `상승률 TOP30` 파일을 업로드하면, 날짜별 테마 반복성, 월별 테마 달력, 테마별 대장주 후보, 순환매 재점화 간격을 자동 계산하는 Streamlit 앱입니다. Hugging Face Router API를 연결하면 최종 분석 리포트를 LLM이 요약합니다.

## 주요 기능

- HWPX 문서 직접 업로드 및 문단 단위 텍스트 추출
- 날짜별 TOP30 랭킹 행 자동 파싱
- `[반도체]`, `[로봇 관련주]` 같은 테마 헤더 자동 인식
- 표기 차이 통합: 예) `로봇`, `AI`, `피지컬AI`, `지능형로봇` → `로봇/AI`
- 월별 달력 형식 테마 조회
  - 월 선택
  - 날짜별 주도 테마 카드 표시
  - 선택일 테마 강도 및 TOP30 상세 조회
  - 월간 주도 테마/대표 종목/월간 대장주 후보 표시
- 테마별 순환매 간격 계산
  - 출현 거래일 수
  - 일반 재등장 간격
  - 연속 출현 블록
  - 블록 이후 재점화 간격
- 테마별 대장주 후보 산출
  - 반복 출현일수
  - 평균 상승률
  - 평균 순위
  - TOP10 진입 횟수
  - 상한가 횟수
  - 종합 대장주 점수
- HF Router 기반 LLM 최종 요약
  - `google/gemma-4-26B-A4B-it:deepinfra` 기본 모델
  - 후보 모델 자동 fallback
  - Streamlit Secrets, 환경변수, 세션 전용 입력 지원
- CSV, Excel, Markdown 리포트 다운로드

## 폴더 구조

```text
top30_theme_cycle_streamlit/
├─ app.py                         # Streamlit UI
├─ analyzer.py                    # HWPX 파서 + 분석 엔진
├─ llm_client.py                  # Hugging Face Router LLM 클라이언트
├─ requirements.txt               # 의존성
├─ runtime.txt                    # Streamlit Cloud Python 버전
├─ .streamlit/
│  ├─ config.toml
│  └─ secrets.toml.example
└─ sample/
   └─ README.md
```

## 로컬 실행 방법: Windows PowerShell

Python 3.11 설치 후 아래 순서로 실행합니다.

```powershell
cd D:\0MyWork\top30_theme_cycle_streamlit

Remove-Item -Recurse -Force .venv -ErrorAction SilentlyContinue
py -3.11 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

브라우저가 자동으로 열리지 않으면 터미널에 표시되는 주소, 보통 `http://localhost:8501`로 접속하세요.

## 로컬 실행 방법: macOS/Linux

```bash
cd ~/ai-projects/top30_theme_cycle_streamlit
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

## HF Router LLM 요약 설정

실제 토큰은 코드에 직접 저장하지 마세요. 다음 세 가지 방식 중 하나를 사용합니다.

### 방식 1. Streamlit Secrets: 로컬

`.streamlit/secrets.toml.example`을 복사합니다.

```powershell
copy .streamlit\secrets.toml.example .streamlit\secrets.toml
notepad .streamlit\secrets.toml
```

`HF_TOKEN` 값을 본인의 Hugging Face 토큰으로 바꿉니다.

```toml
LLM_ENGINE = "hf_api"
HF_TOKEN = "hf_your_token_here"
HF_ROUTER_MODEL = "google/gemma-4-26B-A4B-it:deepinfra"
HF_MODEL_CANDIDATES = "google/gemma-4-26B-A4B-it:deepinfra,google/gemma-4-26B-A4B-it:novita,google/gemma-4-31B-it:deepinfra,google/gemma-4-31B-it:together,Qwen/Qwen3.5-9B:together,Qwen/Qwen2.5-7B-Instruct:together"
HF_ROUTER_URL = "https://router.huggingface.co/v1/chat/completions"
```

`.gitignore`에 `.streamlit/secrets.toml`이 포함되어 있으므로 GitHub에 실수로 올라가는 것을 방지합니다.

### 방식 2. Streamlit Community Cloud Secrets

배포된 앱의 **Settings → Secrets**에 아래 값을 붙여넣습니다.

```toml
LLM_ENGINE = "hf_api"
HF_TOKEN = "hf_your_token_here"
HF_ROUTER_MODEL = "google/gemma-4-26B-A4B-it:deepinfra"
HF_MODEL_CANDIDATES = "google/gemma-4-26B-A4B-it:deepinfra,google/gemma-4-26B-A4B-it:novita,google/gemma-4-31B-it:deepinfra,google/gemma-4-31B-it:together,Qwen/Qwen3.5-9B:together,Qwen/Qwen2.5-7B-Instruct:together"
HF_ROUTER_URL = "https://router.huggingface.co/v1/chat/completions"
```

### 방식 3. 세션 전용 입력

앱 사이드바의 **HF_TOKEN 직접 입력**에 토큰을 넣으면 현재 세션에서만 사용됩니다. 배포 테스트에는 편하지만 운영용으로는 Secrets 방식이 더 좋습니다.

## Streamlit Community Cloud 배포

1. GitHub에 새 저장소를 만듭니다.
2. 이 폴더 안의 파일들을 저장소 루트에 업로드합니다.
3. Streamlit Community Cloud에서 **New app**을 선택합니다.
4. Repository, Branch, Main file path를 지정합니다.
   - Main file path: `app.py`
5. LLM 요약 기능을 쓸 경우 **Settings → Secrets**에 HF 설정을 입력합니다.
6. Deploy를 누릅니다.

## 입력 문서 권장 형식

```text
2026년 1월 2일 상승률 TOP30
[반도체] 테라뷰,원익,노타,원익IPS
[로봇 관련주] LS티라유텍,협진,현대무벡스
1. 테라뷰(29.88%) : 반도체 관련주 상승 속 급등
2. 협진(29.95%) : 로봇 테마 상승 속 상한가
```

## 분석 기준

### 테마 순환매 간격

- `theme_days`: 해당 테마가 출현한 거래일 수
- `median_gap_trading_days`: 테마가 등장한 날짜 간 거래일 기준 중간 간격
- `cycle_blocks`: 연속 출현 구간 수
- `median_reentry_trading_days`: 연속 출현 구간이 끝난 뒤 다음 구간까지 걸린 거래일 중간값
- `max_streak_trading_days`: 최장 연속 출현 거래일

### 대장주 점수

대장주 점수는 다음 요소를 합산한 상대 점수입니다.

- 같은 테마 내 반복 출현일수
- 상한가 또는 29.7% 이상 상승 횟수
- TOP10 진입 횟수
- 평균 상승률
- 평균 순위
- 최고 순위

신규상장 또는 정리매매 종목처럼 100% 이상 상승률이 점수를 왜곡할 수 있으므로, 기본적으로 상승률 점수는 30%로 캡핑합니다. 이 값은 앱 사이드바에서 바꿀 수 있습니다.

## 주의

이 앱은 업로드한 파일 내부의 패턴을 정량화하는 도구입니다. 특정 종목의 매수·매도 추천이나 수익 보장을 의미하지 않습니다.
