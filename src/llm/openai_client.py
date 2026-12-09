"""Minimal OpenAI-compatible Chat Completions client (no mandatory SDK dependency)."""
import json
import os
from dataclasses import dataclass

import httpx


@dataclass
class LLMConfig:
    api_key: str
    base_url: str = 'https://api.openai.com/v1'
    model: str = 'gpt-4o-mini'
    temperature: float = 0.2
    timeout: float = 120.0

    @classmethod
    def from_env(
        cls,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> 'LLMConfig':
        key = api_key or os.environ.get('OPENAI_API_KEY', '').strip()
        if not key:
            raise RuntimeError(
                'OPENAI_API_KEY is not set. Export OPENAI_API_KEY (and optional OPENAI_BASE_URL / OPENAI_MODEL) or pass --api-key.'
            )
        url = (base_url or os.environ.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1').rstrip('/')
        mdl = model or os.environ.get('OPENAI_MODEL') or 'gpt-4o-mini'
        return cls(api_key=key, base_url=url, model=mdl, temperature=temperature)


def chat_completion(
    messages: list[dict],
    config: LLMConfig,
    response_format: dict | None = None,
) -> str:
    """Send a chat completion request to any OpenAI-compatible endpoint."""
    endpoint = f'{config.base_url}/chat/completions'
    headers = {
        'Authorization': f'Bearer {config.api_key}',
        'Content-Type': 'application/json',
    }
    payload: dict = {
        'model': config.model,
        'messages': messages,
        'temperature': config.temperature,
    }
    if response_format is not None:
        payload['response_format'] = response_format

    with httpx.Client(timeout=config.timeout) as client:
        resp = client.post(endpoint, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f'OpenAI-compatible API error {resp.status_code}: {resp.text[:500]}')
        data = resp.json()
    try:
        return data['choices'][0]['message']['content']
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f'Unexpected API response shape: {json.dumps(data)[:500]}') from exc
