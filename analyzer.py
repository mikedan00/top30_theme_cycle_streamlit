"""TOP30 HWPX theme-cycle analyzer.

This module parses Korean daily highest-gainer TOP30 documents, extracts
trading-day sections, theme headers, stock rows, and computes theme rotation
and leader-stock scores.
"""
from __future__ import annotations

import io
import re
import zipfile
import statistics
from dataclasses import dataclass
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET

import pandas as pd


DATE_RE = re.compile(r"(20\d{2})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
ENTRY_RE = re.compile(
    r"^\s*(\d{1,3})\s*[\.．]\s*(.+?)\s*\(\s*([-+]?\d+(?:\.\d+)?)\s*%\s*\)\s*[:：]\s*(.*)\s*$"
)
THEME_LINE_RE = re.compile(r"^\s*\[([^\]]+)\]\s*[-–—:：]?\s*(.*)$")

# keyword groups are deliberately broad because user files often mix labels such as
# "로봇 관련주", "AI", "피지컬AI", "지능형로봇" for the same money-flow theme.
THEME_RULES: Sequence[Tuple[str, Sequence[str]]] = (
    ("로봇/AI", ("로봇", "피지컬AI", "AI로봇", "인공지능", "지능형로봇", "스마트팩토리", "휴머노이드", "AMR", "자율이동로봇")),
    ("우주항공/스페이스X", ("우주항공", "스페이스X", "SPACEX", "SpaceX", "항공우주", "위성", "누리호", "인공위성", "UAM")),
    ("반도체", ("반도체", "HBM", "SSD", "D램", "디램", "낸드", "파운드리", "유리기판", "후공정", "팹리스", "EUV")),
    ("통신/5G", ("통신", "5G", "6G", "통신장비", "광통신", "광트랜시버", "저궤도", "TFLN", "광변조기")),
    ("제약/바이오/의료", ("제약", "바이오", "의료AI", "비만", "탈모", "보톡스", "의료기기", "의료장비", "헬스", "임상", "CDMO", "신약", "항암", "진단", "줄기세포", "마이크로니들")),
    ("2차전지/리튬", ("2차전지", "이차전지", "리튬", "전고체", "배터리", "ESS", "전력저장장치", "양극재", "음극재")),
    ("자동차부품/자율주행", ("자동차부품", "자율주행", "전기차", "모빌리티", "차량", "로보택시", "현대차", "모셔널", "라이다")),
    ("원전", ("원전", "원자력", "SMR", "한전", "신규 원전", "원자력발전")),
    ("전력설비", ("전력", "변압", "전선", "전력설비", "전력기기", "개폐기", "송전", "전력망")),
    ("태양광/신재생", ("태양광", "신재생", "재생에너지", "수소", "풍력", "에너지솔루션", "폴리실리콘")),
    ("방산", ("방산", "전쟁", "국방", "방위산업", "테러", "함정", "잠수함", "미사일")),
    ("조선/기자재", ("조선", "조선기자재", "LNG", "선박", "해양플랜트")),
    ("부동산/자산주", ("자산", "부동산", "토지", "재개발", "서울재개발", "저평가자산", "그린벨트", "저PBR", "PBR")),
    ("금융/STO/코인", ("STO", "스테이블코인", "토큰증권", "가상화폐", "비트코인", "코인", "금융", "핀테크", "증권", "은행", "전자결제", "NFT")),
    ("희토류/광물", ("희토류", "희귀금속", "페라이트", "광물", "핵심광물", "영구자석", "네오디뮴", "니켈", "구리", "흑연")),
    ("중국소비/방중", ("중국소비", "방중", "한한령", "화장품", "여행", "관광", "면세", "호텔", "엔터", "K뷰티", "중국")),
    ("콘텐츠/게임/엔터", ("게임", "엔터", "미디어", "콘텐츠", "영상", "드라마", "OTT", "음원", "웹툰")),
    ("재건", ("재건", "우크라", "건설기계", "우크라이나")),
    ("디스플레이", ("디스플레이", "OLED", "마이크로OLED", "FMM", "증착", "LED")),
    ("정치/인맥", ("정원오", "김문수", "조국", "정치", "인맥", "대선", "서울시장", "도지사")),
)


@dataclass
class AnalysisResult:
    text: str
    lines: List[str]
    dates: List[date]
    entries: pd.DataFrame
    theme_headers: pd.DataFrame
    observations: pd.DataFrame
    theme_daily: pd.DataFrame
    theme_summary: pd.DataFrame
    leaders: pd.DataFrame
    warnings: List[str]


def clean_line(line: str) -> str:
    line = line.replace("\u200b", "").replace("\ufeff", "").replace("\xa0", " ")
    line = re.sub(r"[ \t]+", " ", line)
    return line.strip()


def normalize_stock_name(name: str) -> str:
    """Normalize stock strings only for matching, not for display."""
    name = clean_line(name)
    name = re.sub(r"\s+", "", name)
    name = name.replace("㈜", "").replace("(주)", "")
    name = re.sub(r"[,'\"`‘’“”·ㆍ]", "", name)
    return name.upper()


def parse_date_from_line(line: str) -> Optional[date]:
    m = DATE_RE.search(line)
    if not m:
        return None
    y, mo, d = map(int, m.groups())
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def extract_text_from_hwpx_bytes(data: bytes) -> str:
    """Extract paragraph-oriented text from a HWPX file.

    HWPX is a ZIP package. Most body text resides in Contents/section*.xml.
    Paragraph-level extraction preserves the daily-list structure better than
    plain XML itertext over the full document.
    """
    out_lines: List[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml_names = [
            n for n in zf.namelist()
            if n.lower().endswith(".xml") and n.startswith("Contents/section")
        ]
        xml_names.sort(key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", n)])
        if not xml_names:
            # Some HWPX files include a preview text file. Use it as fallback.
            preview = [n for n in zf.namelist() if n.lower().endswith("prvtext.txt")]
            if preview:
                return zf.read(preview[0]).decode("utf-8", errors="ignore")
            raise ValueError("HWPX 내부에서 Contents/section*.xml 또는 Preview/PrvText.txt를 찾지 못했습니다.")

        for xml_name in xml_names:
            raw = zf.read(xml_name)
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                continue
            for el in root.iter():
                if el.tag.endswith("}p") or el.tag == "p":
                    txt = clean_line("".join(el.itertext()))
                    if txt:
                        out_lines.append(txt)
    return "\n".join(out_lines)


def read_uploaded_file(filename: str, data: bytes) -> str:
    lower = filename.lower()
    if lower.endswith(".hwpx"):
        return extract_text_from_hwpx_bytes(data)
    if lower.endswith(".txt"):
        for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="ignore")
    raise ValueError("현재 버전은 .hwpx 또는 .txt 파일을 지원합니다.")


def split_stock_list(text: str) -> List[str]:
    text = clean_line(text)
    if not text:
        return []
    text = text.replace("，", ",").replace("、", ",").replace(";", ",").replace("；", ",")
    if "," in text:
        parts = re.split(r",+", text)
    else:
        # HWPX theme headers often use spaces instead of commas.
        parts = re.split(r"\s+", text)
    stocks: List[str] = []
    for part in parts:
        part = clean_line(part).strip(" ,，、[]-—:：")
        part = re.sub(r"\s*등\s*$", "", part).strip()
        if not part:
            continue
        if part in {"등", "관련주", "및", "테마"}:
            continue
        if len(part) <= 40:
            stocks.append(part)
    return stocks


def infer_theme_from_text(text: str) -> Optional[str]:
    compact = clean_line(text).replace(" ", "")
    upper = compact.upper()
    for canonical, keywords in THEME_RULES:
        for kw in keywords:
            if kw.upper().replace(" ", "") in upper:
                return canonical
    return None


def canonicalize_theme(raw: str) -> str:
    raw_clean = clean_line(raw)
    n = raw_clean.replace("관련주", "").replace("테마", "").replace(" ", "").strip("-–—:：")
    inferred = infer_theme_from_text(n)
    if inferred:
        return inferred
    n = re.sub(r"[/&·ㆍ]+", "/", raw_clean)
    n = n.replace(" 관련주", "").replace(" 테마", "").strip()
    return n or "기타"


def find_top30_sections(lines: Sequence[str]) -> List[Tuple[int, date, str]]:
    sections: List[Tuple[int, date, str]] = []
    for idx, line in enumerate(lines):
        if "상승률" in line and "TOP" in line.upper():
            dt = parse_date_from_line(line)
            if dt is not None:
                sections.append((idx, dt, line))
    return sections


def parse_theme_headers_for_section(dt: date, body: Sequence[str]) -> List[Dict[str, object]]:
    records: List[Dict[str, object]] = []
    i = 0
    # Theme headers are normally located before the ranked rows. Stop when rows begin.
    while i < len(body):
        line = body[i]
        if ENTRY_RE.match(line):
            break
        m = THEME_LINE_RE.match(line)
        if not m:
            i += 1
            continue
        raw_theme = clean_line(m.group(1))
        stock_text = clean_line(m.group(2))
        j = i + 1
        if not stock_text:
            continuation: List[str] = []
            while j < len(body):
                nxt = body[j]
                if THEME_LINE_RE.match(nxt) or ENTRY_RE.match(nxt) or ("상승률" in nxt and "TOP" in nxt.upper()):
                    break
                if nxt:
                    continuation.append(nxt)
                j += 1
            stock_text = clean_line(" ".join(continuation))
        stocks = split_stock_list(stock_text)
        records.append({
            "date": dt,
            "raw_theme": raw_theme,
            "theme": canonicalize_theme(raw_theme),
            "stock_text": stock_text,
            "stocks": stocks,
            "stock_count_in_header": len(stocks),
            "source": "header",
        })
        i = j if not clean_line(m.group(2)) else i + 1
    return records


def parse_entries_for_section(dt: date, body: Sequence[str]) -> List[Dict[str, object]]:
    entries: List[Dict[str, object]] = []
    for line in body:
        m = ENTRY_RE.match(line)
        if not m:
            continue
        rank = int(m.group(1))
        stock = clean_line(m.group(2))
        pct = float(m.group(3))
        reason = clean_line(m.group(4))
        entries.append({
            "date": dt,
            "rank": rank,
            "stock": stock,
            "stock_norm": normalize_stock_name(stock),
            "pct": pct,
            "reason": reason,
            "line": line,
        })
    return entries


def trading_gap(date_index: Dict[date, int], a: date, b: date) -> int:
    return date_index[b] - date_index[a]


def consecutive_blocks(dates: Sequence[date], date_index: Dict[date, int]) -> List[List[date]]:
    unique_dates = sorted(set(dates))
    if not unique_dates:
        return []
    blocks: List[List[date]] = [[unique_dates[0]]]
    for dt in unique_dates[1:]:
        prev = blocks[-1][-1]
        if date_index.get(dt, 10**9) - date_index.get(prev, -10**9) == 1:
            blocks[-1].append(dt)
        else:
            blocks.append([dt])
    return blocks


def safe_median(values: Sequence[float]) -> Optional[float]:
    return float(statistics.median(values)) if values else None


def safe_mean(values: Sequence[float]) -> Optional[float]:
    return float(statistics.mean(values)) if values else None


def build_theme_observations(
    entries_df: pd.DataFrame,
    theme_headers_df: pd.DataFrame,
    infer_from_reason: bool,
    cap_pct: float,
) -> pd.DataFrame:
    if entries_df.empty:
        return pd.DataFrame(columns=[
            "date", "theme", "stock", "rank", "pct", "pct_capped", "top10", "limitup", "reason", "source"
        ])

    entry_lookup: Dict[Tuple[date, str], Dict[str, object]] = {}
    for row in entries_df.to_dict("records"):
        entry_lookup[(row["date"], row["stock_norm"])] = row

    obs: List[Dict[str, object]] = []
    used_keys: set[Tuple[date, str, str]] = set()

    if not theme_headers_df.empty:
        for rec in theme_headers_df.to_dict("records"):
            dt = rec["date"]
            theme = rec["theme"]
            for stock in rec.get("stocks", []) or []:
                norm = normalize_stock_name(str(stock))
                entry = entry_lookup.get((dt, norm))
                if not entry:
                    continue
                key = (dt, theme, entry["stock_norm"])
                if key in used_keys:
                    continue
                used_keys.add(key)
                pct = float(entry["pct"])
                obs.append({
                    "date": dt,
                    "theme": theme,
                    "stock": entry["stock"],
                    "rank": int(entry["rank"]),
                    "pct": pct,
                    "pct_capped": min(pct, cap_pct),
                    "top10": int(entry["rank"] <= 10),
                    "limitup": int(min(pct, cap_pct) >= 29.7),
                    "reason": entry["reason"],
                    "source": "header_match",
                })

    if infer_from_reason:
        for entry in entries_df.to_dict("records"):
            theme = infer_theme_from_text(str(entry.get("reason", "")) + " " + str(entry.get("line", "")))
            if not theme:
                continue
            key = (entry["date"], theme, entry["stock_norm"])
            if key in used_keys:
                continue
            used_keys.add(key)
            pct = float(entry["pct"])
            obs.append({
                "date": entry["date"],
                "theme": theme,
                "stock": entry["stock"],
                "rank": int(entry["rank"]),
                "pct": pct,
                "pct_capped": min(pct, cap_pct),
                "top10": int(entry["rank"] <= 10),
                "limitup": int(min(pct, cap_pct) >= 29.7),
                "reason": entry["reason"],
                "source": "reason_infer",
            })

    return pd.DataFrame(obs)


def build_theme_daily(observations: pd.DataFrame, theme_headers_df: pd.DataFrame) -> pd.DataFrame:
    daily_records: List[Dict[str, object]] = []
    if not observations.empty:
        for (dt, theme), g in observations.groupby(["date", "theme"]):
            g2 = g.sort_values(["rank", "pct_capped"], ascending=[True, False])
            top = g2.iloc[0]
            daily_records.append({
                "date": dt,
                "theme": theme,
                "observed_stocks": int(g["stock"].nunique()),
                "avg_pct_capped": float(g["pct_capped"].mean()),
                "max_pct_capped": float(g["pct_capped"].max()),
                "top_stock": top["stock"],
                "top_rank": int(top["rank"]),
                "limitup_count": int(g["limitup"].sum()),
                "top10_count": int(g["top10"].sum()),
                "source": "+".join(sorted(set(g["source"].astype(str))))[:80],
            })
    # Keep header-only theme appearances even if the stock list did not match TOP30 rows.
    if not theme_headers_df.empty:
        existing = {(r["date"], r["theme"]) for r in daily_records}
        for (dt, theme), h in theme_headers_df.groupby(["date", "theme"]):
            if (dt, theme) in existing:
                continue
            daily_records.append({
                "date": dt,
                "theme": theme,
                "observed_stocks": 0,
                "avg_pct_capped": None,
                "max_pct_capped": None,
                "top_stock": "",
                "top_rank": None,
                "limitup_count": 0,
                "top10_count": 0,
                "source": "header_only",
            })
    df = pd.DataFrame(daily_records)
    if not df.empty:
        df = df.sort_values(["date", "theme"]).reset_index(drop=True)
    return df


def build_theme_summary(theme_daily: pd.DataFrame, trading_dates: Sequence[date]) -> pd.DataFrame:
    if theme_daily.empty:
        return pd.DataFrame()
    date_index = {d: i for i, d in enumerate(sorted(set(trading_dates)))}
    records: List[Dict[str, object]] = []
    for theme, g in theme_daily.groupby("theme"):
        ds = sorted(set(g["date"]))
        gaps_trading = [trading_gap(date_index, ds[i - 1], ds[i]) for i in range(1, len(ds))]
        gaps_calendar = [(ds[i] - ds[i - 1]).days for i in range(1, len(ds))]
        blocks = consecutive_blocks(ds, date_index)
        reentry_trading = [trading_gap(date_index, blocks[i - 1][-1], blocks[i][0]) for i in range(1, len(blocks))]
        reentry_calendar = [(blocks[i][0] - blocks[i - 1][-1]).days for i in range(1, len(blocks))]
        block_lengths = [len(b) for b in blocks] or [0]
        obs_stocks = int(g["observed_stocks"].fillna(0).sum()) if "observed_stocks" in g else 0
        max_pct = pd.to_numeric(g.get("max_pct_capped"), errors="coerce").max()
        avg_pct = pd.to_numeric(g.get("avg_pct_capped"), errors="coerce").mean()
        top_day = ""
        if "max_pct_capped" in g and pd.to_numeric(g["max_pct_capped"], errors="coerce").notna().any():
            idx = pd.to_numeric(g["max_pct_capped"], errors="coerce").idxmax()
            top_day = str(theme_daily.loc[idx, "date"])
        records.append({
            "theme": theme,
            "theme_days": len(ds),
            "first_date": ds[0],
            "last_date": ds[-1],
            "median_gap_trading_days": safe_median(gaps_trading),
            "avg_gap_trading_days": safe_mean(gaps_trading),
            "median_gap_calendar_days": safe_median(gaps_calendar),
            "median_reentry_trading_days": safe_median(reentry_trading),
            "avg_reentry_trading_days": safe_mean(reentry_trading),
            "median_reentry_calendar_days": safe_median(reentry_calendar),
            "cycle_blocks": len(blocks),
            "avg_block_length_days": safe_mean(block_lengths),
            "max_streak_trading_days": max(block_lengths),
            "observed_stock_rows": obs_stocks,
            "avg_theme_pct_capped": float(avg_pct) if pd.notna(avg_pct) else None,
            "max_theme_pct_capped": float(max_pct) if pd.notna(max_pct) else None,
            "strongest_date": top_day,
            "block_ranges": ", ".join(
                f"{b[0].isoformat()}~{b[-1].isoformat()}" if b[0] != b[-1] else b[0].isoformat()
                for b in blocks[:12]
            ) + (" ..." if len(blocks) > 12 else ""),
        })
    return pd.DataFrame(records).sort_values(
        ["theme_days", "observed_stock_rows", "max_theme_pct_capped"],
        ascending=[False, False, False],
        na_position="last",
    ).reset_index(drop=True)


def build_leaders(observations: pd.DataFrame) -> pd.DataFrame:
    if observations.empty:
        return pd.DataFrame()
    records: List[Dict[str, object]] = []
    for (theme, stock), g in observations.groupby(["theme", "stock"]):
        cnt = int(g["date"].nunique())
        avg_pct = float(g["pct_capped"].mean())
        avg_rank = float(g["rank"].mean())
        best_rank = int(g["rank"].min())
        top10 = int((g["rank"] <= 10).sum())
        limitup = int((g["pct_capped"] >= 29.7).sum())
        score = cnt * 4.0 + limitup * 2.5 + top10 * 1.5 + avg_pct / 8.0 + (35 - avg_rank) / 10.0 + max(0, 10 - best_rank) / 3.0
        unique_dates = sorted(set(g["date"]))
        records.append({
            "theme": theme,
            "stock": stock,
            "appear_days": cnt,
            "avg_pct_capped": avg_pct,
            "avg_rank": avg_rank,
            "best_rank": best_rank,
            "top10_count": top10,
            "limitup_count": limitup,
            "leader_score": score,
            "dates": ", ".join(d.isoformat() for d in unique_dates[:20]) + (" ..." if len(unique_dates) > 20 else ""),
            "sample_reason": str(g.sort_values(["rank", "pct_capped"], ascending=[True, False]).iloc[0]["reason"])[:220],
        })
    return pd.DataFrame(records).sort_values(
        ["theme", "leader_score", "appear_days", "best_rank"],
        ascending=[True, False, False, True],
    ).reset_index(drop=True)


def parse_and_analyze_text(text: str, infer_from_reason: bool = True, cap_pct: float = 30.0) -> AnalysisResult:
    warnings: List[str] = []
    raw_lines = text.splitlines()
    lines = [clean_line(x) for x in raw_lines]
    lines = [x for x in lines if x]

    section_heads = find_top30_sections(lines)
    if not section_heads:
        warnings.append("'상승률 TOP30'이 포함된 날짜 섹션을 찾지 못했습니다.")
    entries: List[Dict[str, object]] = []
    headers: List[Dict[str, object]] = []
    trading_dates: List[date] = []

    for pos, (start_idx, dt, title) in enumerate(section_heads):
        end_idx = section_heads[pos + 1][0] if pos + 1 < len(section_heads) else len(lines)
        body = lines[start_idx + 1:end_idx]
        trading_dates.append(dt)
        headers.extend(parse_theme_headers_for_section(dt, body))
        entries.extend(parse_entries_for_section(dt, body))

    entries_df = pd.DataFrame(entries)
    headers_df = pd.DataFrame(headers)

    observations_df = build_theme_observations(entries_df, headers_df, infer_from_reason, cap_pct=cap_pct)
    theme_daily_df = build_theme_daily(observations_df, headers_df)
    theme_summary_df = build_theme_summary(theme_daily_df, trading_dates)
    leaders_df = build_leaders(observations_df)

    if entries_df.empty:
        warnings.append("랭킹 행을 파싱하지 못했습니다. '1. 종목명(30%) : 이유' 형식인지 확인하세요.")
    if headers_df.empty:
        warnings.append("테마 헤더를 찾지 못했습니다. '[반도체] 종목A,종목B' 형식인지 확인하세요.")
    if observations_df.empty:
        warnings.append("테마 헤더 종목과 TOP30 종목을 연결하지 못했습니다. 본문 추론 옵션을 켜거나 종목명 표기를 확인하세요.")

    # Date columns remain Python date objects inside Streamlit; CSV conversion functions below handle string formatting.
    return AnalysisResult(
        text="\n".join(lines),
        lines=lines,
        dates=sorted(set(trading_dates)),
        entries=entries_df,
        theme_headers=headers_df,
        observations=observations_df,
        theme_daily=theme_daily_df,
        theme_summary=theme_summary_df,
        leaders=leaders_df,
        warnings=warnings,
    )


def dataframe_to_csv_bytes(df: pd.DataFrame) -> bytes:
    if df is None or df.empty:
        return b""
    out = df.copy()
    for col in out.columns:
        if out[col].map(lambda x: isinstance(x, date)).any():
            out[col] = out[col].astype(str)
    return out.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")


def all_results_to_excel_bytes(result: AnalysisResult) -> bytes:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        sheets = {
            "entries_top30": result.entries,
            "theme_headers": result.theme_headers,
            "theme_observations": result.observations,
            "theme_daily": result.theme_daily,
            "theme_summary": result.theme_summary,
            "leader_scores": result.leaders,
        }
        for name, df in sheets.items():
            if df is None or df.empty:
                pd.DataFrame({"message": ["no data"]}).to_excel(writer, index=False, sheet_name=name[:31])
            else:
                out = df.copy()
                for col in out.columns:
                    if out[col].map(lambda x: isinstance(x, date)).any():
                        out[col] = out[col].astype(str)
                    # Avoid storing Python lists as Excel objects.
                    if out[col].map(lambda x: isinstance(x, list)).any():
                        out[col] = out[col].map(lambda x: ", ".join(map(str, x)) if isinstance(x, list) else x)
                out.to_excel(writer, index=False, sheet_name=name[:31])
    return output.getvalue()


def make_markdown_report(result: AnalysisResult, top_n: int = 10) -> str:
    lines: List[str] = []
    lines.append("# 상승률 TOP30 테마 순환매 분석 리포트")
    lines.append("")
    lines.append("## 1. 데이터 개요")
    if result.dates:
        lines.append(f"- 분석 기간: {result.dates[0].isoformat()} ~ {result.dates[-1].isoformat()}")
    lines.append(f"- 거래일 수: {len(result.dates):,}일")
    lines.append(f"- TOP 종목 행 수: {len(result.entries):,}개")
    lines.append(f"- 테마 헤더 수: {len(result.theme_headers):,}개")
    lines.append(f"- 테마-종목 관측치 수: {len(result.observations):,}개")
    lines.append("")

    lines.append("## 2. 주요 순환 테마")
    if not result.theme_summary.empty:
        cols = ["theme", "theme_days", "median_reentry_trading_days", "max_streak_trading_days", "observed_stock_rows"]
        top = result.theme_summary.head(top_n)
        for _, r in top.iterrows():
            reentry = r.get("median_reentry_trading_days")
            reentry_text = "-" if pd.isna(reentry) else f"{reentry:.1f} 거래일"
            lines.append(f"- **{r['theme']}**: 출현 {int(r['theme_days'])}일, 재점화 중간값 {reentry_text}, 최장 연속 {int(r['max_streak_trading_days'])}일")
    else:
        lines.append("- 분석 가능한 테마 요약이 없습니다.")
    lines.append("")

    lines.append("## 3. 테마별 대장주 후보")
    if not result.leaders.empty:
        for theme, g in result.leaders.groupby("theme", sort=False):
            top3 = g.head(3)
            leaders = ", ".join(f"{row.stock}(점수 {row.leader_score:.1f})" for row in top3.itertuples())
            lines.append(f"- **{theme}**: {leaders}")
    else:
        lines.append("- 분석 가능한 대장주 후보가 없습니다.")
    lines.append("")

    lines.append("## 4. 해석 기준")
    lines.append("- 재점화 간격은 같은 테마가 연속 출현한 구간을 하나의 블록으로 보고, 다음 블록까지 걸린 거래일 수입니다.")
    lines.append("- 대장주 점수는 반복 출현일수, 상한가 여부, TOP10 진입, 평균 상승률, 평균 순위를 종합한 상대 점수입니다.")
    lines.append("- 이 결과는 업로드한 파일 내부 패턴을 정량화한 것이며 투자 수익을 보장하지 않습니다.")
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Analyze Korean TOP30 HWPX/TXT theme rotation.")
    parser.add_argument("file", help="Path to .hwpx or .txt file")
    parser.add_argument("--no-infer", action="store_true", help="Disable theme inference from row reasons")
    parser.add_argument("--cap", type=float, default=30.0, help="Cap unusually high IPO/cleanup pct at this value for scoring")
    args = parser.parse_args()

    with open(args.file, "rb") as f:
        raw = f.read()
    text = read_uploaded_file(args.file, raw)
    res = parse_and_analyze_text(text, infer_from_reason=not args.no_infer, cap_pct=args.cap)
    print("dates", len(res.dates), "entries", len(res.entries), "themes", len(res.theme_summary), "leaders", len(res.leaders))
    print(res.theme_summary.head(20).to_string(index=False))
