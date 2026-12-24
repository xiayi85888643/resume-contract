"""Minimal OpenAI-compatible Chat & Vision client with .env management."""
import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_PATH = REPO_ROOT / '.env'


def load_dotenv_into_environ(env_path: Path = DEFAULT_ENV_PATH, override: bool = False) -> dict[str, str]:
    """Load simple KEY=VALUE pairs from .env without requiring python-dotenv."""
    loaded: dict[str, str] = {}
    if not env_path.exists():
        return loaded
    for raw in env_path.read_text(encoding='utf-8', errors='replace').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if not key:
            continue
        loaded[key] = val
        if override or key not in os.environ:
            os.environ[key] = val
    return loaded


def save_dotenv_settings(
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    vision_model: str | None = None,
    env_path: Path = DEFAULT_ENV_PATH,
) -> dict[str, str]:
    """Persist OpenAI-compatible settings to .env (gitignored) and update os.environ."""
    existing = load_dotenv_into_environ(env_path, override=False)
    for k in ('OPENAI_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_MODEL', 'OPENAI_VISION_MODEL'):
        if k in os.environ and k not in existing:
            existing[k] = os.environ[k]

    if api_key is not None and api_key.strip() and not api_key.strip().startswith('***'):
        existing['OPENAI_API_KEY'] = api_key.strip()
    if base_url is not None and base_url.strip():
        existing['OPENAI_BASE_URL'] = base_url.strip().rstrip('/')
    if model is not None and model.strip():
        existing['OPENAI_MODEL'] = model.strip()
    if vision_model is not None:
        if vision_model.strip():
            existing['OPENAI_VISION_MODEL'] = vision_model.strip()
        else:
            existing.pop('OPENAI_VISION_MODEL', None)

    lines = ['# OpenAI or any OpenAI-compatible endpoint (e.g., DeepSeek, OpenRouter, Qwen, Gemini)']
    for k in ('OPENAI_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_MODEL', 'OPENAI_VISION_MODEL'):
        if k in existing and existing[k]:
            lines.append(f'{k}={existing[k]}')
            os.environ[k] = existing[k]
    for k, v in existing.items():
        if k not in ('OPENAI_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_MODEL', 'OPENAI_VISION_MODEL'):
            lines.append(f'{k}={v}')

    env_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return existing


@dataclass
class LLMConfig:
    api_key: str
    base_url: str = 'https://api.openai.com/v1'
    model: str = 'gpt-4o-mini'
    vision_model: str | None = None
    temperature: float = 0.2
    timeout: float = 120.0

    @classmethod
    def is_configured(cls, api_key: str | None = None) -> bool:
        load_dotenv_into_environ()
        key = (api_key or os.environ.get('OPENAI_API_KEY', '')).strip()
        return bool(key and key != 'sk-your-key-here')

    @classmethod
    def try_from_env(
        cls,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        vision_model: str | None = None,
        temperature: float = 0.2,
    ) -> 'LLMConfig | None':
        if not cls.is_configured(api_key=api_key):
            return None
        return cls.from_env(
            api_key=api_key,
            base_url=base_url,
            model=model,
            vision_model=vision_model,
            temperature=temperature,
        )

    @classmethod
    def from_env(
        cls,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        vision_model: str | None = None,
        temperature: float = 0.2,
    ) -> 'LLMConfig':
        load_dotenv_into_environ()
        key = (api_key or os.environ.get('OPENAI_API_KEY', '')).strip()
        if not key or key == 'sk-your-key-here':
            raise RuntimeError(
                'OPENAI_API_KEY is not set. Configure it in Web UI Settings, .env, or export OPENAI_API_KEY.'
            )
        url = (base_url or os.environ.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1').rstrip('/')
        mdl = model or os.environ.get('OPENAI_MODEL') or 'gpt-4o-mini'
        v_mdl = vision_model or os.environ.get('OPENAI_VISION_MODEL') or None
        return cls(
            api_key=key,
            base_url=url,
            model=mdl,
            vision_model=v_mdl,
            temperature=temperature,
        )


def chat_completion(
    messages: list[dict],
    config: LLMConfig,
    response_format: dict | None = None,
    model_override: str | None = None,
) -> str:
    """Send a chat completion request to any OpenAI-compatible endpoint."""
    endpoint = f'{config.base_url}/chat/completions'
    headers = {
        'Authorization': f'Bearer {config.api_key}',
        'Content-Type': 'application/json',
    }
    payload: dict = {
        'model': model_override or config.model,
        'messages': messages,
        'temperature': config.temperature,
    }
    if response_format is not None:
        payload['response_format'] = response_format

    with httpx.Client(timeout=config.timeout) as client:
        resp = client.post(endpoint, headers=headers, json=payload)
        # Graceful retry without response_format if provider rejects json_object mode
        if resp.status_code == 400 and response_format is not None and 'response_format' in resp.text:
            payload.pop('response_format', None)
            resp = client.post(endpoint, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f'OpenAI-compatible API error {resp.status_code}: {resp.text[:500]}')
        data = resp.json()
    try:
        return data['choices'][0]['message']['content']
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f'Unexpected API response shape: {json.dumps(data)[:500]}') from exc


def parse_json_response(raw: str) -> dict:
    """Robustly parse JSON object from LLM output (handles accidental markdown fences)."""
    s = (raw or '').strip()
    if s.startswith('```'):
        lines = s.splitlines()
        if lines and lines[0].startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip() == '```':
            lines = lines[:-1]
        s = '\n'.join(lines).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        start = s.find('{')
        end = s.rfind('}')
        if start != -1 and end > start:
            return json.loads(s[start : end + 1])
        raise


def vision_chat_completion(
    prompt: str,
    image_bytes: bytes,
    mime_type: str,
    config: LLMConfig,
    response_format: dict | None = None,
) -> str:
    """Send a multimodal image + prompt request to an OpenAI-compatible Vision model."""
    b64 = base64.b64encode(image_bytes).decode('ascii')
    data_uri = f'data:{mime_type};base64,{b64}'
    messages = [
        {
            'role': 'user',
            'content': [
                {'type': 'text', 'text': prompt},
                {'type': 'image_url', 'image_url': {'url': data_uri}},
            ],
        }
    ]
    return chat_completion(
        messages=messages,
        config=config,
        response_format=response_format,
        model_override=config.vision_model or config.model,
    )
