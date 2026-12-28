#!/usr/bin/env python3
"""
OpenAI-compatible chat client (Agnes / SiliconFlow / etc.).
Uses POST {base}/chat/completions.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

import requests

DEFAULT_TIMEOUT = 60
RETRY_STATUS = {429, 500, 502, 503, 504}


def _normalize_chat_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    return f"{base}/v1/chat/completions"


def _extract_chat_text(data: Dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: List[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
            elif isinstance(block, str):
                parts.append(block)
        return "".join(parts).strip()
    return ""


def messages_create(
    *,
    api_key: Optional[str],
    base_url: str,
    model: str,
    system: Optional[str],
    messages: List[Dict[str, str]],
    max_tokens: int,
    temperature: Optional[float] = None,
    top_p: Optional[float] = None,
    top_k: Optional[int] = None,
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = 2,
    return_raw: bool = False,
) -> Any:
    if not api_key:
        raise ValueError("Missing API key. Set ANTHROPIC_API_KEY.")

    chat_messages: List[Dict[str, str]] = []
    if system:
        chat_messages.append({"role": "system", "content": system})
    chat_messages.extend(messages)

    url = _normalize_chat_url(base_url)
    payload: Dict[str, Any] = {
        "model": model,
        "messages": chat_messages,
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if top_p is not None:
        payload["top_p"] = top_p
    # top_k is ignored on OpenAI-compatible endpoints

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    # Network/SSL flaps on agnes hub are common — retry more aggressively than HTTP codes.
    net_retries = max(retries, 5)
    last_error: Optional[Exception] = None
    for attempt in range(net_retries + 1):
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as exc:
            last_error = exc
            if attempt >= net_retries:
                raise
            # SSL EOF / DNS / reset: wait longer before next try
            wait = min(30.0, 2.0 * (2**attempt))
            print(
                f"警告: Chat API 网络异常 (尝试 {attempt + 1}/{net_retries + 1})，"
                f"{wait:.0f}s 后重试: {type(exc).__name__}"
            )
            time.sleep(wait)
            continue

        if response.status_code in RETRY_STATUS and attempt < net_retries:
            wait = min(20.0, 1.5 * (attempt + 1))
            print(
                f"警告: Chat API HTTP {response.status_code} "
                f"(尝试 {attempt + 1}/{net_retries + 1})，{wait:.0f}s 后重试"
            )
            time.sleep(wait)
            continue

        if not response.ok:
            raise RuntimeError(
                f"Chat API error {response.status_code}: {response.text}"
            )

        data = response.json()
        text = _extract_chat_text(data)
        if not text:
            raise RuntimeError(
                f"Chat response has no text: {json.dumps(data)[:800]}"
            )
        return (text, data) if return_raw else text

    if last_error:
        raise last_error
    raise RuntimeError("Chat request failed unexpectedly.")
