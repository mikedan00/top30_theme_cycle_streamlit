"""Hugging Face Router client for final report summarization.

The app uses the OpenAI-compatible Hugging Face Router endpoint:
https://router.huggingface.co/v1/chat/completions

Keep tokens in Streamlit Secrets or environment variables. Do not hard-code them.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Tuple

import requests

DEFAULT_ROUTER_URL = "https://router.huggingface.co/v1/chat/completions"
DEFAULT_MODEL = "google/gemma-4-26B-A4B-it:deepinfra"
DEFAULT_CANDIDATES = (
    "google/gemma-4-26B-A4B-it:deepinfra,"
    "google/gemma-4-26B-A4B-it:novita,"
    "google/gemma-4-31B-it:deepinfra,"
    "google/gemma-4-31B-it:together,"
    "Qwen/Qwen3.5-9B:together,"
    "Qwen/Qwen2.5-7B-Instruct:together"
)


@dataclass
class LLMSettings:
    engine: str = "hf_api"
    token: str = ""
    router_url: str = DEFAULT_ROUTER_URL
    router_model: str = DEFAULT_MODEL
    model_candidates: str = DEFAULT_CANDIDATES
    timeout_sec: int = 90


def _get_secret_value(secrets: Any, key: str, default: str = "") -> str:
    """Read both flat secrets and [llm] nested secrets without binding to Streamlit.

    Streamlit raises an exception when st.secrets is accessed before a secrets
    file exists. Every access is therefore guarded so the app still runs without
    LLM settings.
    """
    if secrets is None:
        return default
    try:
        if key in secrets:
            return str(secrets[key])
    except Exception:
        pass
    try:
        llm = secrets.get("llm", {})
        if key in llm:
            return str(llm[key])
    except Exception:
        pass
    return default


def settings_from_env_and_secrets(secrets: Any = None, session_token: str = "") -> LLMSettings:
    token = (
        session_token.strip()
        or _get_secret_value(secrets, "HF_TOKEN")
        or os.getenv("HF_TOKEN", "")
    )
    return LLMSettings(
        engine=(
            _get_secret_value(secrets, "LLM_ENGINE")
            or os.getenv("LLM_ENGINE", "hf_api")
        ),
        token=token,
        router_url=(
            _get_secret_value(secrets, "HF_ROUTER_URL")
            or os.getenv("HF_ROUTER_URL", DEFAULT_ROUTER_URL)
        ),
        router_model=(
            _get_secret_value(secrets, "HF_ROUTER_MODEL")
            or os.getenv("HF_ROUTER_MODEL", DEFAULT_MODEL)
        ),
        model_candidates=(
            _get_secret_value(secrets, "HF_MODEL_CANDIDATES")
            or os.getenv("HF_MODEL_CANDIDATES", DEFAULT_CANDIDATES)
        ),
    )


def parse_candidate_models(primary_model: str, candidates_csv: str) -> List[str]:
    models: List[str] = []
    for item in [primary_model, *(candidates_csv or "").split(",")]:
        model = item.strip()
        if model and model not in models:
            models.append(model)
    return models


def build_summary_prompt(report_md: str, extra_context: str = "") -> List[dict[str, str]]:
    trimmed_report = report_md[:18000]
    trimmed_context = extra_context[:7000]
    system = (
        "너는 한국 주식 테마 순환매 분석 리포트를 작성하는 퀀트/시장 분석 보조자다. "
        "업로드 파일에서 계산된 결과만 근거로 삼고, 매수/매도 추천이나 수익 보장 표현은 금지한다. "
        "대장주, 후발주, 순환매 간격, 주도 테마 변화를 간결하지만 실전적으로 정리한다."
    )
    user = f"""
아래는 상승률 TOP30 파일에서 자동 계산한 테마 순환매 리포트다.

요구 출력:
1. 핵심 결론 5줄
2. 현재 가장 강한 주도 테마와 근거
3. 테마별 대장주 후보 요약
4. 순환매 간격이 짧은 테마와 긴 테마 비교
5. 다음 파일을 볼 때 체크해야 할 신호
6. 투자 유의사항

[자동 계산 리포트]
{trimmed_report}

[추가 테이블 요약]
{trimmed_context}
""".strip()
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def call_hf_router(
    settings: LLMSettings,
    messages: List[dict[str, str]],
    temperature: float = 0.25,
    max_tokens: int = 1800,
) -> Tuple[str, str]:
    """Call HF Router with candidate fallback.

    Returns (content, model_used). Raises RuntimeError with compact diagnostics when all
    candidates fail.
    """
    if settings.engine != "hf_api":
        raise RuntimeError(f"지원하지 않는 LLM_ENGINE입니다: {settings.engine}")
    if not settings.token:
        raise RuntimeError("HF_TOKEN이 없습니다. Streamlit Secrets 또는 환경변수에 HF_TOKEN을 설정하세요.")

    headers = {
        "Authorization": f"Bearer {settings.token}",
        "Content-Type": "application/json",
    }
    errors: List[str] = []
    for model in parse_candidate_models(settings.router_model, settings.model_candidates):
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        try:
            resp = requests.post(settings.router_url, headers=headers, json=payload, timeout=settings.timeout_sec)
            if resp.status_code >= 400:
                text = resp.text[:500].replace("\n", " ")
                errors.append(f"{model}: HTTP {resp.status_code} {text}")
                continue
            data = resp.json()
            content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            if content.strip():
                return content.strip(), model
            errors.append(f"{model}: empty response")
        except requests.RequestException as exc:
            errors.append(f"{model}: {type(exc).__name__} {exc}")
        except Exception as exc:  # JSON/schema surprises
            errors.append(f"{model}: {type(exc).__name__} {exc}")
    raise RuntimeError("HF Router 호출이 모두 실패했습니다. " + " | ".join(errors[:6]))
