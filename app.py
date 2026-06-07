from __future__ import annotations

import calendar
import html
import io
from datetime import date

import pandas as pd
import streamlit as st

from analyzer import (
    AnalysisResult,
    all_results_to_excel_bytes,
    dataframe_to_csv_bytes,
    make_markdown_report,
    parse_and_analyze_text,
    read_uploaded_file,
)
from llm_client import build_summary_prompt, call_hf_router, settings_from_env_and_secrets


st.set_page_config(
    page_title="상승률 TOP30 테마 순환매 분석기",
    page_icon="📈",
    layout="wide",
)


@st.cache_data(show_spinner=False)
def cached_analyze(filename: str, data: bytes, infer_from_reason: bool, cap_pct: float) -> AnalysisResult:
    text = read_uploaded_file(filename, data)
    return parse_and_analyze_text(text, infer_from_reason=infer_from_reason, cap_pct=cap_pct)


def format_numeric_columns(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    out = df.copy()
    for c in out.columns:
        if out[c].map(lambda x: isinstance(x, date)).any():
            out[c] = out[c].astype(str)
    return out


def metric_card(label: str, value: object, help_text: str | None = None) -> None:
    st.metric(label=label, value=value, help=help_text)


def render_overview(result: AnalysisResult) -> None:
    st.subheader("분석 요약")
    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        metric_card("거래일", f"{len(result.dates):,}일")
    with c2:
        metric_card("TOP 종목 행", f"{len(result.entries):,}개")
    with c3:
        metric_card("테마 헤더", f"{len(result.theme_headers):,}개")
    with c4:
        metric_card("테마-종목 관측치", f"{len(result.observations):,}개")
    with c5:
        metric_card("표준화 테마", f"{result.theme_summary['theme'].nunique() if not result.theme_summary.empty else 0:,}개")

    if result.dates:
        st.caption(f"분석 기간: {result.dates[0].isoformat()} ~ {result.dates[-1].isoformat()}")
    if result.warnings:
        for w in result.warnings:
            st.warning(w)

    st.markdown("### 상위 순환 테마")
    if result.theme_summary.empty:
        st.info("테마 요약 데이터가 없습니다.")
    else:
        show = result.theme_summary.head(15)[[
            "theme", "theme_days", "median_reentry_trading_days", "avg_reentry_trading_days",
            "max_streak_trading_days", "observed_stock_rows", "max_theme_pct_capped", "block_ranges"
        ]]
        st.dataframe(format_numeric_columns(show), use_container_width=True, hide_index=True)

        chart = result.theme_summary.head(20).set_index("theme")[["theme_days"]]
        st.bar_chart(chart, height=360)


def render_daily_tab(result: AnalysisResult) -> None:
    st.subheader("날짜별 TOP30 / 테마 관측")
    if result.entries.empty:
        st.info("랭킹 데이터가 없습니다.")
        return

    min_d, max_d = result.dates[0], result.dates[-1]
    c1, c2, c3 = st.columns([1.2, 1.2, 1.6])
    with c1:
        date_range = st.date_input("기간", value=(min_d, max_d), min_value=min_d, max_value=max_d)
    with c2:
        stock_query = st.text_input("종목 검색", placeholder="예: 삼성전자, 뉴로메카")
    with c3:
        theme_options = sorted(result.theme_daily["theme"].dropna().unique()) if not result.theme_daily.empty else []
        selected_themes = st.multiselect("테마 필터", theme_options, default=[])

    start_d, end_d = min_d, max_d
    if isinstance(date_range, tuple) and len(date_range) == 2:
        start_d, end_d = date_range

    entries = result.entries.copy()
    entries = entries[(entries["date"] >= start_d) & (entries["date"] <= end_d)]
    if stock_query:
        entries = entries[entries["stock"].astype(str).str.contains(stock_query, case=False, na=False)]

    st.markdown("#### TOP30 원천 행")
    st.dataframe(
        format_numeric_columns(entries[["date", "rank", "stock", "pct", "reason"]].sort_values(["date", "rank"])),
        use_container_width=True,
        hide_index=True,
        height=420,
    )

    st.markdown("#### 날짜별 테마 강도")
    daily = result.theme_daily.copy()
    if not daily.empty:
        daily = daily[(daily["date"] >= start_d) & (daily["date"] <= end_d)]
        if selected_themes:
            daily = daily[daily["theme"].isin(selected_themes)]
        st.dataframe(format_numeric_columns(daily), use_container_width=True, hide_index=True, height=420)
    else:
        st.info("날짜별 테마 관측 데이터가 없습니다.")


def _month_options(dates: list[date]) -> list[str]:
    return sorted({f"{d.year:04d}-{d.month:02d}" for d in dates})


def _top_theme_badges(day_daily: pd.DataFrame, max_items: int = 4) -> str:
    if day_daily.empty:
        return ""
    sort_cols = ["limitup_count", "top10_count", "observed_stocks", "max_pct_capped"]
    available = [c for c in sort_cols if c in day_daily.columns]
    day_daily = day_daily.sort_values(available, ascending=[False] * len(available)) if available else day_daily
    parts: list[str] = []
    for _, r in day_daily.head(max_items).iterrows():
        theme = html.escape(str(r.get("theme", "")))
        stock = html.escape(str(r.get("top_stock", "")))
        count = int(r.get("observed_stocks", 0) or 0)
        label = f"{theme}"
        if stock:
            label += f" · {stock}"
        if count:
            label += f" · {count}종목"
        parts.append(f'<div class="theme-badge">{label}</div>')
    if len(day_daily) > max_items:
        parts.append(f'<div class="more-badge">+{len(day_daily) - max_items}개 테마</div>')
    return "".join(parts)


def _build_calendar_html(year: int, month: int, daily: pd.DataFrame, selected_themes: list[str]) -> str:
    cal = calendar.Calendar(firstweekday=0)  # Monday
    weeks = cal.monthdatescalendar(year, month)
    by_day = {dt: g.copy() for dt, g in daily.groupby("date")} if not daily.empty else {}
    weekdays = ["월", "화", "수", "목", "금", "토", "일"]

    css = """
    <style>
    .calendar-wrap { width: 100%; overflow-x: auto; }
    .calendar-grid { display: grid; grid-template-columns: repeat(7, minmax(130px, 1fr)); gap: 8px; }
    .weekday { font-weight: 700; text-align: center; padding: 8px; border-bottom: 1px solid #ddd; }
    .day-card { min-height: 132px; border: 1px solid #ddd; border-radius: 12px; padding: 8px; background: rgba(250,250,250,0.65); }
    .day-card.other-month { opacity: 0.35; }
    .day-card.has-data { border-width: 2px; }
    .day-num { font-weight: 800; margin-bottom: 6px; }
    .theme-badge { font-size: 0.78rem; line-height: 1.25; margin: 4px 0; padding: 4px 6px; border: 1px solid #ddd; border-radius: 8px; background: rgba(255,255,255,0.75); }
    .more-badge { font-size: 0.75rem; margin-top: 4px; opacity: 0.75; }
    .no-data { font-size: 0.78rem; opacity: 0.55; margin-top: 12px; }
    </style>
    """
    cells = [css, '<div class="calendar-wrap"><div class="calendar-grid">']
    for w in weekdays:
        cells.append(f'<div class="weekday">{w}</div>')
    for week in weeks:
        for dt in week:
            g = by_day.get(dt, pd.DataFrame())
            if selected_themes and not g.empty:
                g = g[g["theme"].isin(selected_themes)]
            classes = ["day-card"]
            if dt.month != month:
                classes.append("other-month")
            if not g.empty:
                classes.append("has-data")
            badge_html = _top_theme_badges(g) if not g.empty else '<div class="no-data">데이터 없음</div>'
            cells.append(
                f'<div class="{" ".join(classes)}"><div class="day-num">{dt.day}</div>{badge_html}</div>'
            )
    cells.append("</div></div>")
    return "".join(cells)


def _monthly_theme_summary(result: AnalysisResult, year: int, month: int, selected_themes: list[str]) -> pd.DataFrame:
    daily = result.theme_daily.copy()
    if daily.empty:
        return pd.DataFrame()
    daily = daily[(daily["date"].map(lambda d: d.year) == year) & (daily["date"].map(lambda d: d.month) == month)]
    if selected_themes:
        daily = daily[daily["theme"].isin(selected_themes)]
    if daily.empty:
        return pd.DataFrame()

    records: list[dict[str, object]] = []
    for theme, g in daily.groupby("theme"):
        top = g.sort_values(["limitup_count", "top10_count", "observed_stocks", "max_pct_capped"], ascending=[False, False, False, False]).iloc[0]
        month_obs = result.observations.copy()
        if not month_obs.empty:
            month_obs = month_obs[
                (month_obs["theme"] == theme)
                & (month_obs["date"].map(lambda d: d.year) == year)
                & (month_obs["date"].map(lambda d: d.month) == month)
            ]
        leader_text = ""
        if not month_obs.empty:
            leaders = (
                month_obs.groupby("stock")
                .agg(appear_days=("date", "nunique"), avg_pct=("pct_capped", "mean"), best_rank=("rank", "min"))
                .reset_index()
                .sort_values(["appear_days", "avg_pct", "best_rank"], ascending=[False, False, True])
                .head(3)
            )
            leader_text = ", ".join(leaders["stock"].astype(str).tolist())
        records.append({
            "theme": theme,
            "month_theme_days": int(g["date"].nunique()),
            "month_observed_stocks": int(g["observed_stocks"].fillna(0).sum()),
            "month_limitup_count": int(g["limitup_count"].fillna(0).sum()),
            "strongest_date": top["date"],
            "representative_stock": top.get("top_stock", ""),
            "monthly_leader_candidates": leader_text,
        })
    return pd.DataFrame(records).sort_values(
        ["month_theme_days", "month_limitup_count", "month_observed_stocks"],
        ascending=[False, False, False],
    )


def render_calendar_tab(result: AnalysisResult) -> None:
    st.subheader("월별 달력 테마 조회")
    st.caption("월별로 어떤 날짜에 어떤 테마가 강했는지 달력 카드로 확인합니다. 각 날짜에는 강도 기준 상위 테마가 표시됩니다.")

    if result.theme_daily.empty or not result.dates:
        st.info("달력으로 표시할 테마 데이터가 없습니다.")
        return

    months = _month_options(result.dates)
    default_idx = len(months) - 1 if months else 0
    c1, c2, c3 = st.columns([1, 2, 1])
    with c1:
        selected_month = st.selectbox("조회 월", months, index=default_idx)
    with c2:
        theme_options = sorted(result.theme_daily["theme"].dropna().unique())
        selected_themes = st.multiselect("달력에 표시할 테마", theme_options, default=[])
    with c3:
        max_theme_rows = st.number_input("월간 테마 표 표시 수", min_value=5, max_value=50, value=20, step=5)

    year, month = map(int, selected_month.split("-"))
    month_daily = result.theme_daily[
        (result.theme_daily["date"].map(lambda d: d.year) == year)
        & (result.theme_daily["date"].map(lambda d: d.month) == month)
    ].copy()
    if selected_themes:
        month_daily = month_daily[month_daily["theme"].isin(selected_themes)]

    st.markdown(_build_calendar_html(year, month, result.theme_daily, selected_themes), unsafe_allow_html=True)

    st.markdown("#### 월간 주도 테마")
    monthly = _monthly_theme_summary(result, year, month, selected_themes)
    if monthly.empty:
        st.info("선택한 월/테마에 해당하는 데이터가 없습니다.")
    else:
        st.dataframe(format_numeric_columns(monthly.head(int(max_theme_rows))), use_container_width=True, hide_index=True, height=360)

    st.markdown("#### 선택일 상세 조회")
    available_dates = sorted(set(month_daily["date"])) if not month_daily.empty else []
    if not available_dates:
        st.info("선택 가능한 거래일이 없습니다.")
        return
    selected_date = st.selectbox("거래일 선택", available_dates, format_func=lambda d: d.isoformat())

    day_themes = result.theme_daily[result.theme_daily["date"] == selected_date].copy()
    if selected_themes:
        day_themes = day_themes[day_themes["theme"].isin(selected_themes)]
    st.markdown("##### 선택일 테마 강도")
    st.dataframe(format_numeric_columns(day_themes), use_container_width=True, hide_index=True, height=260)

    st.markdown("##### 선택일 TOP30")
    day_entries = result.entries[result.entries["date"] == selected_date].sort_values("rank")
    st.dataframe(format_numeric_columns(day_entries[["rank", "stock", "pct", "reason"]]), use_container_width=True, hide_index=True, height=420)


def render_cycle_tab(result: AnalysisResult) -> None:
    st.subheader("테마 순환매 간격")
    st.caption("재점화 간격은 같은 테마가 연속 출현한 구간을 하나의 블록으로 본 뒤, 다음 블록까지 걸린 거래일 수입니다.")

    if result.theme_summary.empty:
        st.info("테마 순환매 요약이 없습니다.")
        return

    c1, c2 = st.columns([1, 1])
    with c1:
        min_days = st.slider("최소 출현 거래일", 1, int(result.theme_summary["theme_days"].max()), 3)
    with c2:
        sort_col = st.selectbox(
            "정렬 기준",
            ["theme_days", "median_reentry_trading_days", "observed_stock_rows", "max_streak_trading_days", "max_theme_pct_capped"],
            index=0,
        )

    df = result.theme_summary[result.theme_summary["theme_days"] >= min_days].copy()
    ascending = sort_col in {"median_reentry_trading_days"}
    df = df.sort_values(sort_col, ascending=ascending, na_position="last")

    st.dataframe(format_numeric_columns(df), use_container_width=True, hide_index=True, height=520)

    c3, c4 = st.columns(2)
    with c3:
        st.markdown("#### 출현 거래일 TOP20")
        chart_df = df.head(20).set_index("theme")[["theme_days"]]
        st.bar_chart(chart_df, height=360)
    with c4:
        st.markdown("#### 재점화 간격 TOP20")
        gap_df = df.dropna(subset=["median_reentry_trading_days"]).head(20).set_index("theme")[["median_reentry_trading_days"]]
        st.bar_chart(gap_df, height=360)


def render_leader_tab(result: AnalysisResult) -> None:
    st.subheader("테마별 대장주 분석")
    st.caption("대장주 점수 = 반복 출현일수 + 상한가 횟수 + TOP10 진입 + 평균 상승률 + 순위 우위를 합산한 상대 점수입니다.")

    if result.leaders.empty:
        st.info("대장주 후보 데이터가 없습니다.")
        return

    theme_options = sorted(result.leaders["theme"].dropna().unique())
    default_theme = theme_options[0] if theme_options else None
    selected_theme = st.selectbox("테마 선택", theme_options, index=theme_options.index(default_theme) if default_theme else 0)

    leaders = result.leaders[result.leaders["theme"] == selected_theme].sort_values("leader_score", ascending=False)
    c1, c2 = st.columns([1, 2])
    with c1:
        st.markdown("#### TOP 대장주 후보")
        st.dataframe(
            format_numeric_columns(leaders.head(10)[[
                "stock", "leader_score", "appear_days", "avg_pct_capped", "avg_rank", "best_rank", "top10_count", "limitup_count"
            ]]),
            use_container_width=True,
            hide_index=True,
        )
    with c2:
        st.markdown("#### 출현 날짜와 대표 사유")
        st.dataframe(
            format_numeric_columns(leaders.head(20)[["stock", "dates", "sample_reason"]]),
            use_container_width=True,
            hide_index=True,
            height=420,
        )

    st.markdown("#### 전체 대장주 점수표")
    st.dataframe(format_numeric_columns(leaders), use_container_width=True, hide_index=True, height=500)


def _compact_table_context(result: AnalysisResult, top_n: int) -> str:
    parts: list[str] = []
    if not result.theme_summary.empty:
        cols = [
            "theme", "theme_days", "median_reentry_trading_days", "max_streak_trading_days",
            "observed_stock_rows", "block_ranges"
        ]
        parts.append("[테마 순환매 상위]\n" + result.theme_summary.head(top_n)[cols].to_csv(index=False))
    if not result.leaders.empty:
        leader_rows = []
        for theme, g in result.leaders.groupby("theme", sort=False):
            for _, r in g.head(3).iterrows():
                leader_rows.append({
                    "theme": theme,
                    "stock": r["stock"],
                    "leader_score": r["leader_score"],
                    "appear_days": r["appear_days"],
                    "dates": r["dates"],
                })
        if leader_rows:
            parts.append("[테마별 대장주 후보]\n" + pd.DataFrame(leader_rows).head(top_n * 3).to_csv(index=False))
    return "\n\n".join(parts)


def render_report_tab(result: AnalysisResult, session_hf_token: str = "") -> None:
    st.subheader("리포트 / 파일 다운로드 / LLM 요약")
    top_n = st.slider("리포트에 표시할 상위 테마 수", 5, 30, 12)
    report_md = make_markdown_report(result, top_n=top_n)
    st.text_area("자동 생성 리포트", report_md, height=360)

    st.markdown("### HF Router LLM 최종 요약")
    st.caption("Streamlit Secrets 또는 환경변수에 HF_TOKEN을 설정하면, 계산 리포트를 LLM이 최종 요약합니다. 모델 실패 시 후보 모델로 자동 재시도합니다.")
    settings = settings_from_env_and_secrets(st.secrets, session_token=session_hf_token)
    c0, c1, c2 = st.columns([1, 1, 1])
    with c0:
        st.write(f"LLM_ENGINE: `{settings.engine}`")
    with c1:
        st.write(f"기본 모델: `{settings.router_model}`")
    with c2:
        st.write("HF_TOKEN: `설정됨`" if bool(settings.token) else "HF_TOKEN: `미설정`")

    with st.expander("모델 후보 목록 확인"):
        st.code(settings.model_candidates)

    if st.button("LLM으로 최종 분석 리포트 요약", use_container_width=True, disabled=not bool(settings.token)):
        try:
            messages = build_summary_prompt(report_md, _compact_table_context(result, top_n=top_n))
            with st.spinner("HF Router로 LLM 요약 생성 중..."):
                summary, model_used = call_hf_router(settings, messages)
            st.session_state["llm_summary"] = summary
            st.session_state["llm_model_used"] = model_used
        except Exception as exc:
            st.error(str(exc))

    if not settings.token:
        st.warning("HF_TOKEN이 아직 설정되지 않았습니다. 사이드바의 세션 전용 입력칸, `.streamlit/secrets.toml`, 또는 환경변수 중 하나로 설정하세요.")

    if st.session_state.get("llm_summary"):
        st.success(f"LLM 요약 완료 · 사용 모델: {st.session_state.get('llm_model_used', '-')}")
        st.markdown(st.session_state["llm_summary"])
        st.download_button(
            "LLM 요약 리포트 Markdown 다운로드",
            data=st.session_state["llm_summary"].encode("utf-8-sig"),
            file_name="top30_theme_cycle_llm_summary.md",
            mime="text/markdown",
            use_container_width=True,
        )

    st.divider()
    st.download_button(
        "Markdown 리포트 다운로드",
        data=report_md.encode("utf-8-sig"),
        file_name="top30_theme_cycle_report.md",
        mime="text/markdown",
        use_container_width=True,
    )

    excel_bytes = all_results_to_excel_bytes(result)
    st.download_button(
        "전체 분석 결과 Excel 다운로드",
        data=excel_bytes,
        file_name="top30_theme_cycle_analysis.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )

    c1, c2, c3 = st.columns(3)
    with c1:
        st.download_button("테마 순환매 CSV", dataframe_to_csv_bytes(result.theme_summary), "theme_cycle_summary.csv", "text/csv", use_container_width=True)
    with c2:
        st.download_button("대장주 점수 CSV", dataframe_to_csv_bytes(result.leaders), "theme_leader_scores.csv", "text/csv", use_container_width=True)
    with c3:
        st.download_button("날짜별 TOP30 CSV", dataframe_to_csv_bytes(result.entries), "top30_entries.csv", "text/csv", use_container_width=True)


def render_raw_tab(result: AnalysisResult) -> None:
    st.subheader("원문 / 파싱 검증")
    st.markdown("#### 추출 원문 일부")
    st.text_area("HWPX에서 추출한 텍스트", result.text[:50000], height=420)

    st.markdown("#### 테마 헤더 원본")
    st.dataframe(format_numeric_columns(result.theme_headers), use_container_width=True, hide_index=True, height=420)

    st.markdown("#### 테마-종목 연결 관측치")
    st.dataframe(format_numeric_columns(result.observations), use_container_width=True, hide_index=True, height=420)


def main() -> None:
    st.title("📈 상승률 TOP30 테마 순환매 분석기")
    st.markdown(
        "매일 저장한 **한글 HWPX 상승률 TOP30 파일**을 업로드하면, 날짜별 테마 반복성·테마별 대장주·순환매 재점화 간격을 자동 계산합니다."
    )

    with st.sidebar:
        st.header("파일 업로드")
        uploaded = st.file_uploader("HWPX 또는 TXT 파일", type=["hwpx", "txt"])
        st.divider()
        st.header("분석 옵션")
        infer_from_reason = st.checkbox("본문 이유에서도 테마 추론", value=False)
        cap_pct = st.number_input("상승률 점수 캡", min_value=10.0, max_value=300.0, value=30.0, step=1.0)
        st.caption("기본은 테마 헤더 기준 분석입니다. 본문 추론을 켜면 종목별 상승 이유 문장에서도 테마를 추가로 잡아냅니다. 신규상장·정리매매처럼 100% 이상 상승률이 대장주 점수를 왜곡하지 않도록 기본 30%로 캡핑합니다.")
        st.divider()
        st.header("LLM 요약 옵션")
        session_hf_token = st.text_input("HF_TOKEN 직접 입력", type="password", placeholder="세션에서만 사용")
        st.caption("배포 시에는 Streamlit Secrets 사용을 권장합니다. 코드에 토큰을 직접 저장하지 마세요.")

    if uploaded is None:
        st.info("왼쪽 사이드바에서 `2026 오늘의 상승률 TOP30.hwpx` 같은 파일을 업로드하세요.")
        st.markdown(
            """
            ### 지원하는 파일 형식
            - `.hwpx`: 한글 HWPX 문서. `Contents/section*.xml`에서 문단 단위로 텍스트를 추출합니다.
            - `.txt`: HWPX에서 복사한 원문 텍스트.

            ### 입력 문서 권장 형식
            ```text
            2026년 1월 2일 상승률 TOP30
            [반도체] 종목A, 종목B, 종목C
            [로봇 관련주] 종목D 종목E 종목F
            1. 종목A(30%) : 상승 이유
            2. 종목D(29.97%) : 상승 이유
            ```
            """
        )
        return

    try:
        with st.spinner("파일을 분석하는 중입니다..."):
            result = cached_analyze(uploaded.name, uploaded.getvalue(), infer_from_reason, float(cap_pct))
    except Exception as e:
        st.error(f"분석 중 오류가 발생했습니다: {e}")
        return

    render_overview(result)

    tabs = st.tabs(["월별 달력", "날짜별 TOP30", "테마 순환매", "대장주 분석", "리포트/LLM 요약", "원문 검증"])
    with tabs[0]:
        render_calendar_tab(result)
    with tabs[1]:
        render_daily_tab(result)
    with tabs[2]:
        render_cycle_tab(result)
    with tabs[3]:
        render_leader_tab(result)
    with tabs[4]:
        render_report_tab(result, session_hf_token=session_hf_token)
    with tabs[5]:
        render_raw_tab(result)

    st.caption("주의: 이 앱은 업로드 파일 내부의 반복 패턴을 분석하는 도구이며, 매수·매도 권유가 아닙니다.")


if __name__ == "__main__":
    main()
