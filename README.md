# 상승률 TOP30 테마 순환매 분석기

매일 저장한 한글 HWPX 형식의 `상승률 TOP30` 파일을 업로드하면, 날짜별 테마 반복성, 테마별 대장주 후보, 순환매 재점화 간격을 자동 계산하는 Streamlit 앱입니다.

## 주요 기능

- HWPX 문서 직접 업로드 및 문단 단위 텍스트 추출
- 날짜별 TOP30 랭킹 행 자동 파싱
- `[반도체]`, `[로봇 관련주]` 같은 테마 헤더 자동 인식
- 표기 차이 통합: 예) `로봇`, `AI`, `피지컬AI`, `지능형로봇` → `로봇/AI`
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
- CSV, Excel, Markdown 리포트 다운로드

## 폴더 구조

```text
top30_theme_cycle_streamlit/
├─ app.py                         # Streamlit UI
├─ analyzer.py                    # HWPX 파서 + 분석 엔진
├─ requirements.txt               # 의존성
├─ runtime.txt                    # Streamlit Cloud Python 버전
├─ .streamlit/
│  ├─ config.toml
│  └─ secrets.toml.example
└─ sample/
   └─ README.md
```

## 로컬 실행 방법: Windows PowerShell

```powershell
cd C:\ai-projects
# ZIP을 풀었다면 해당 폴더로 이동
cd top30_theme_cycle_streamlit

python -m venv .venv
.\.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

브라우저가 자동으로 열리지 않으면 터미널에 표시되는 주소, 보통 `http://localhost:8501`로 접속하세요.

## 로컬 실행 방법: macOS/Linux

```bash
cd ~/ai-projects/top30_theme_cycle_streamlit
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

## Streamlit Community Cloud 배포

1. GitHub에 새 저장소를 만듭니다.
2. 이 폴더 안의 파일들을 저장소 루트에 업로드합니다.
3. Streamlit Community Cloud에서 **New app**을 선택합니다.
4. Repository, Branch, Main file path를 다음처럼 지정합니다.
   - Main file path: `app.py`
5. Deploy를 누릅니다.

현재 버전은 외부 API를 사용하지 않으므로 Streamlit Secrets 설정이 필요 없습니다.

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
