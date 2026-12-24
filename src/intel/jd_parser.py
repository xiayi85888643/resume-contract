"""Parse JD screenshots (Vision LLM + Windows WinRT OCR fallback) and extract structured JD metadata."""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
from openai_client import LLMConfig, chat_completion, parse_json_response, vision_chat_completion  # noqa: E402


CITY_PATTERNS = (
    '北京|上海|深圳|广州|杭州|苏州|南京|成都|武汉|西安|重庆|长沙|合肥|郑州|青岛|厦门|珠海|东莞|佛山|宁波|无锡'
)


def windows_native_ocr(image_path: Path) -> str:
    """Run zero-dependency Windows 10/11 WinRT OcrEngine via PowerShell as an offline OCR fallback."""
    if os.name != 'nt' or not image_path.exists():
        return ''
    ps_script = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]

function Await-WinRT($op, [Type]$resultType) {
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod
    })[0].MakeGenericMethod($resultType)
    $task = $asTask.Invoke($null, @($op))
    $task.Wait()
    return $task.Result
}

$file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:OCR_IMG_PATH)) ([Windows.Storage.StorageFile])
$stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

$lang = New-Object Windows.Globalization.Language('zh-Hans-CN')
if (-not [Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
} else {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
}
$res = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
foreach ($line in $res.Lines) {
    Write-Output ($line.Text -replace '\s+(?=[\u4e00-\u9fff])', '' -replace '(?<=[\u4e00-\u9fff])\s+', '')
}
"""
    env = dict(os.environ)
    env['OCR_IMG_PATH'] = str(image_path.resolve())
    try:
        proc = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command', ps_script],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            env=env,
            timeout=25,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception:
        pass
    return ''


def heuristic_parse_jd_meta(jd_text: str) -> dict:
    """Extract company, role, city, and core keywords deterministically from JD text."""
    lines = [ln.strip() for ln in (jd_text or '').splitlines() if ln.strip()]
    company = ''
    role = ''
    city = ''

    for ln in lines[:12]:
        m_comp = re.match(r'^(?:公司|企业|招聘方|Company)[：:\s]+(.+)$', ln, re.I)
        if m_comp and not company:
            company = m_comp.group(1).strip()
        m_role = re.match(r'^(?:岗位|职位|招聘岗位|Role|Position|Title)[：:\s]+(.+)$', ln, re.I)
        if m_role and not role:
            role = m_role.group(1).strip()
        m_city = re.match(r'^(?:城市|地点|Base|工作地点|Location)[：:\s]+(.+)$', ln, re.I)
        if m_city and not city:
            city = m_city.group(1).strip()

    # Check common header pattern like "拓竹（Bambu Lab）｜资深传媒策划" or "宏川制造 - 供应链计划专员"
    if (not company or not role) and lines:
        first = re.sub(r'^#+\s*', '', lines[0])
        for sep in ('｜', '|', ' - ', ' — ', '·'):
            if sep in first:
                parts = [p.strip() for p in first.split(sep) if p.strip()]
                if len(parts) >= 2:
                    if not company:
                        company = parts[0][:24]
                    if not role:
                        role = parts[1][:28]
                    break

    if not city:
        m_c = re.search(CITY_PATTERNS, jd_text or '')
        if m_c:
            city = m_c.group(0)

    if not role and lines:
        candidate = re.sub(r'^#+\s*', '', lines[0])
        if len(candidate) <= 32:
            role = candidate

    # Extract top requirement lines
    reqs = []
    for ln in lines:
        cleaned = re.sub(r'^[\d一二三四五六七八九十]+[.、）)\s]+|^[-•*]\s*', '', ln).strip()
        if 8 <= len(cleaned) <= 120 and any(
            kw in cleaned for kw in ('负责', '主导', '熟悉', '具备', '经验', '能力', '统筹', '策划', '分析', '推进', '运营', '研究')
        ):
            reqs.append(cleaned)
        if len(reqs) >= 8:
            break

    return {
        'company': company or '目标公司',
        'role': role or '目标岗位',
        'city': city,
        'key_requirements': reqs[:6],
    }


def extract_jd_metadata(
    jd_text: str,
    llm_call: Callable[[list[dict], dict | None], str] | None = None,
) -> dict:
    """Extract structured {company, role, city, key_requirements} from JD text."""
    fallback = heuristic_parse_jd_meta(jd_text)
    if llm_call is None or not (jd_text or '').strip():
        return fallback

    system_prompt = (
        'Extract structured metadata from the provided Job Description (JD).\n'
        'Output strictly valid JSON with keys:\n'
        '- "company": company or brand short name (e.g. "拓竹", "荣耀", "字节跳动"; use "未知公司" only if truly absent)\n'
        '- "role": clean job title without salary suffix (e.g. "资深传媒策划", "产品营销经理")\n'
        '- "city": work location city if mentioned, else ""\n'
        '- "key_requirements": array of top 5 concrete responsibilities/requirements in Simplified Chinese.'
    )
    try:
        raw = llm_call(
            [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': jd_text[:6000]},
            ],
            {'type': 'json_object'},
        )
        parsed = parse_json_response(raw)
        return {
            'company': (parsed.get('company') or fallback['company']).strip(),
            'role': (parsed.get('role') or fallback['role']).strip(),
            'city': (parsed.get('city') or fallback['city']).strip(),
            'key_requirements': parsed.get('key_requirements') or fallback['key_requirements'],
        }
    except Exception:
        return fallback


def extract_jd_from_image(
    image_bytes: bytes,
    mime_type: str = 'image/png',
    config: LLMConfig | None = None,
) -> dict:
    """Extract JD text + {company, role, city} from an uploaded/pasted JD screenshot."""
    vision_error = None
    if config is not None:
        prompt = (
            '这是一张招聘岗位 JD 截图（可能来自 BOSS直聘、官网、猎聘、拉勾或小红书）。\n'
            '请完整、准确地转录截图中的全部岗位信息（不要遗漏任何岗位职责与任职要求），并提取结构化字段。\n'
            '请严格输出 JSON 对象，包含以下字段：\n'
            '{\n'
            '  "company": "公司简称（若截图中可见）",\n'
            '  "role": "岗位名称（去掉薪资后缀）",\n'
            '  "city": "工作城市（若可见）",\n'
            '  "salary": "薪资范围（若可见）",\n'
            '  "jd_text": "整理后的完整 JD 文本（包含公司、岗位、薪资/城市、岗位职责、任职要求原文）"\n'
            '}'
        )
        try:
            raw = vision_chat_completion(
                prompt=prompt,
                image_bytes=image_bytes,
                mime_type=mime_type,
                config=config,
                response_format={'type': 'json_object'},
            )
            parsed = parse_json_response(raw)
            jd_text = (parsed.get('jd_text') or '').strip()
            if jd_text:
                meta = heuristic_parse_jd_meta(jd_text)
                return {
                    'method': f'vision_llm ({config.vision_model or config.model})',
                    'company': (parsed.get('company') or meta['company']).strip(),
                    'role': (parsed.get('role') or meta['role']).strip(),
                    'city': (parsed.get('city') or meta['city']).strip(),
                    'salary': (parsed.get('salary') or '').strip(),
                    'jd_text': jd_text,
                }
        except Exception as exc:
            vision_error = str(exc)

    # Fallback: Windows native offline WinRT OCR
    suffix = '.png' if 'png' in mime_type.lower() else '.jpg'
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(image_bytes)
        tmp_path = Path(tmp.name)

    try:
        ocr_text = windows_native_ocr(tmp_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    if ocr_text:
        # Optional: if text LLM is configured (e.g. DeepSeek text-only), clean up OCR text into neat JD
        if config is not None:
            try:
                clean_raw = chat_completion(
                    messages=[
                        {
                            'role': 'system',
                            'content': (
                                'Clean up raw OCR text from a job posting screenshot without inventing requirements. '
                                'Remove mobile status bar noise (battery, time, carrier) and output JSON: '
                                '{"company": "...", "role": "...", "city": "...", "salary": "...", "jd_text": "..."}'
                            ),
                        },
                        {'role': 'user', 'content': ocr_text[:6000]},
                    ],
                    config=config,
                    response_format={'type': 'json_object'},
                )
                parsed = parse_json_response(clean_raw)
                if (parsed.get('jd_text') or '').strip():
                    return {
                        'method': 'windows_ocr + llm_cleanup',
                        'company': (parsed.get('company') or '目标公司').strip(),
                        'role': (parsed.get('role') or '目标岗位').strip(),
                        'city': (parsed.get('city') or '').strip(),
                        'salary': (parsed.get('salary') or '').strip(),
                        'jd_text': parsed['jd_text'].strip(),
                    }
            except Exception:
                pass

        meta = heuristic_parse_jd_meta(ocr_text)
        return {
            'method': 'windows_native_ocr',
            'company': meta['company'],
            'role': meta['role'],
            'city': meta['city'],
            'salary': '',
            'jd_text': ocr_text,
        }

    raise RuntimeError(
        '这张截图里的文字有点模糊，没能完整认出来。建议换一张清晰点的截图，或者直接把岗位文字复制粘贴到右边输入框里。'
    )
