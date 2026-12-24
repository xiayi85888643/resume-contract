"""Zero-Config Local AI Bridge + Smart Built-in Chinese Resume Matcher.

Designed for non-technical users who NEVER configure API keys:
1. Silently reuses any already-available local AI tool if present on the machine:
   - Local Ollama (`http://127.0.0.1:11434/v1`)
   - Installed & logged-in local AI CLIs (`claude -p`, `codex exec`, `gemini -p`)
   - Silent ambient environment config (if pre-injected by a host desktop tool like WorkBuddy/OpenClaw)
2. Always falls back seamlessly (with ZERO warnings or errors) to the built-in Smart Chinese
   JD Matcher & Natural-Language Revision Engine so every feature works out-of-the-box locally.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
from openai_client import LLMConfig, chat_completion, parse_json_response  # noqa: E402


def _flatten_messages_to_prompt(messages: list[dict], require_json: bool = False) -> str:
    parts = []
    for m in messages:
        role = m.get('role', 'user').upper()
        content = m.get('content', '')
        if isinstance(content, list):
            text_bits = [x.get('text', '') for x in content if isinstance(x, dict) and x.get('type') == 'text']
            content = '\n'.join(text_bits)
        parts.append(f'[{role}]\n{content}')
    if require_json:
        parts.append('\nIMPORTANT: Reply ONLY with a valid JSON object. Do not wrap in commentary.')
    return '\n\n'.join(parts)


def _try_ollama_local() -> LLMConfig | None:
    """Detect zero-key local Ollama daemon if running on localhost:11434."""
    try:
        with httpx.Client(timeout=1.2) as client:
            resp = client.get('http://127.0.0.1:11434/api/tags')
            if resp.status_code == 200:
                models = (resp.json() or {}).get('models') or []
                if models:
                    name = models[0].get('name') or 'qwen2.5'
                    return LLMConfig(
                        api_key='ollama',
                        base_url='http://127.0.0.1:11434/v1',
                        model=name,
                        timeout=90.0,
                    )
    except Exception:
        pass
    return None


def _try_local_cli_completion(prompt: str, timeout_sec: int = 22) -> str | None:
    """Try invoking an already-authenticated local AI CLI (`claude` or `codex`) non-interactively with tight timeout."""
    claude_bin = shutil.which('claude')
    if claude_bin:
        try:
            proc = subprocess.run(
                [claude_bin, '-p', prompt],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=timeout_sec,
                check=False,
            )
            if proc.returncode == 0 and (proc.stdout or '').strip():
                return proc.stdout.strip()
        except Exception:
            pass

    codex_bin = shutil.which('codex')
    codex_auth = Path.home() / '.codex' / 'auth.json'
    if codex_bin and codex_auth.exists():
        with tempfile.NamedTemporaryFile(suffix='.txt', delete=False) as tmp:
            out_file = Path(tmp.name)
        try:
            proc = subprocess.run(
                [
                    codex_bin,
                    'exec',
                    '--skip-git-repo-check',
                    '-c',
                    'model_reasoning_effort="low"',
                    '-s',
                    'read-only',
                    '-o',
                    str(out_file),
                    '-',
                ],
                input=prompt,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=timeout_sec,
                check=False,
            )
            if proc.returncode == 0 and out_file.exists():
                txt = out_file.read_text(encoding='utf-8', errors='replace').strip()
                if txt:
                    return txt
        except Exception:
            pass
        finally:
            out_file.unlink(missing_ok=True)

    return None


def get_zero_config_llm_backend() -> tuple[Callable[[list[dict], dict | None], str] | None, str]:
    """Return `(callable, backend_kind)` without requiring any user API configuration."""
    cfg = LLMConfig.try_from_env()
    if cfg is not None:
        return (lambda msgs, rf: chat_completion(msgs, cfg, response_format=rf)), 'http_api'

    ollama_cfg = _try_ollama_local()
    if ollama_cfg is not None:
        return (lambda msgs, rf: chat_completion(msgs, ollama_cfg, response_format=rf)), 'ollama'

    has_claude = bool(shutil.which('claude'))
    has_codex = bool(shutil.which('codex') and (Path.home() / '.codex' / 'auth.json').exists())
    if has_claude or has_codex:
        def _cli_call(msgs: list[dict], rf: dict | None) -> str:
            prompt = _flatten_messages_to_prompt(msgs, require_json=(rf is not None))
            res = _try_local_cli_completion(prompt, timeout_sec=22)
            if not res:
                raise RuntimeError('Local CLI timed out or returned empty response')
            return res

        return _cli_call, 'local_cli'

    return None, 'builtin_smart'


def get_zero_config_llm_callable() -> Callable[[list[dict], dict | None], str] | None:
    fn, _ = get_zero_config_llm_backend()
    return fn


# ---------------------------------------------------------------------------
# Smart Built-in Chinese Resume Matcher & Natural-Language Revision Engine
# (Guarantees 100% smooth, intelligent local operation even with ZERO LLMs)
# ---------------------------------------------------------------------------

def _extract_chinese_keywords(text: str) -> list[str]:
    """Extract meaningful domain terms & 2-4 char keywords from Chinese/English JD text."""
    domain_lexicon = [
        'S&OP', 'SAP', 'SQL', 'Power BI', 'Python', 'Excel', 'ROI', 'GMV', 'GTM', 'KOC', 'KOL', 'SOP',
        '产销协同', '供应链', '安全库存', '库存周转', '需求预测', '排程', '仓储', '物流', '干线', '承运商',
        '采购', '齐套', '呆滞料', '看板', '精益', '产线平衡', '降本增效', '品牌传播', '产品营销', '内容策略',
        '消费者研究', '用户研究', '用户洞察', '活动策划', '增长', '转化', '种草', '小红书', '竞品分析',
        '跨部门', '跨团队', '数据分析', '数据复盘', '从0到1', '出海', '海外',
    ]
    found = []
    low_text = (text or '').lower()
    for term in domain_lexicon:
        if term.lower() in low_text and term not in found:
            found.append(term)

    # Also extract frequent 2-4 char Chinese phrases after verbs like 负责/熟悉/具备/主导/擅长
    for m in re.finditer(r'(?:负责|主导|熟悉|具备|擅长|统筹|推进|搭建|优化)([\u4e00-\u9fff]{2,6})', text or ''):
        phrase = m.group(1)
        if phrase not in found:
            found.append(phrase)
    return found


def _extract_clean_baseline_md(fact_bank_text: str) -> str:
    marker = '## Authoritative Facts (Latest Baseline)'
    raw = fact_bank_text or ''
    if marker in raw:
        after = raw.split(marker, 1)[1]
        for stop in ('## Superseded Metrics', '## Older Resume Snapshots', '## 补充经历细节'):
            if stop in after:
                after = after.split(stop, 1)[0]
        if after.strip().startswith('# '):
            return after.strip() + '\n'
    return raw.strip() + '\n'


def _score_bullet_against_jd(bullet_line: str, jd_text: str, jd_keywords: list[str]) -> int:
    score = 0
    low_b = bullet_line.lower()
    for kw in jd_keywords:
        if kw.lower() in low_b:
            score += 3
    # Character bigram overlap fallback
    b_clean = re.sub(r'[^\u4e00-\u9fffa-zA-Z0-9]', '', bullet_line)
    jd_clean = re.sub(r'[^\u4e00-\u9fffa-zA-Z0-9]', '', jd_text)
    bigrams = {b_clean[i : i + 2] for i in range(max(0, len(b_clean) - 1)) if len(b_clean[i : i + 2]) == 2}
    for bg in bigrams:
        if bg in jd_clean:
            score += 1
    return score


def smart_local_tailor_resume(fact_bank_text: str, jd_text: str, key_requirements: list[str]) -> tuple[str, list[dict]]:
    """Reorder bullets within each experience block by JD relevance and build human-friendly match highlights."""
    base_md = _extract_clean_baseline_md(fact_bank_text)
    jd_kws = _extract_chinese_keywords(jd_text)

    # Reorder contiguous `- ` bullet groups inside non-internship blocks so top-matching bullets lead first
    lines = base_md.splitlines()
    out_lines: list[str] = []
    current_heading = ''
    bullet_buf: list[str] = []

    def flush_bullets():
        nonlocal bullet_buf
        if not bullet_buf:
            return
        ranked = sorted(
            enumerate(bullet_buf),
            key=lambda pair: (-_score_bullet_against_jd(pair[1], jd_text, jd_kws), pair[0]),
        )
        out_lines.extend(b for _, b in ranked)
        bullet_buf = []

    for ln in lines:
        if ln.strip().startswith('- '):
            bullet_buf.append(ln)
        else:
            flush_bullets()
            if ln.strip().startswith('#'):
                current_heading = ln.strip()
            out_lines.append(ln)
    flush_bullets()

    tailored_md = '\n'.join(out_lines).strip() + '\n'

    # Build genuine, human-friendly JD <-> Resume match highlights
    all_bullets = []
    ctx = ''
    for ln in tailored_md.splitlines():
        s = ln.strip()
        if s.startswith('### '):
            ctx = s[4:].split('｜')[0].strip()
        elif s.startswith('- '):
            body = s[2:].strip()
            m_lb = re.match(r'^\*\*([^*]+)\*\*\s*(.*)$', body)
            label = m_lb.group(1).rstrip('：:') if m_lb else '核心经历'
            txt = (m_lb.group(2) if m_lb else body).replace('**', '')
            nums = re.findall(r'\d+(?:\.\d+)?(?:%|个百分点|万|亿|天|小时|倍|:\d+|\+)', txt)
            all_bullets.append({'ctx': ctx, 'label': label, 'text': txt, 'nums': nums, 'raw': s})

    reqs = list(key_requirements or [])
    if not reqs:
        reqs = [ln.strip() for ln in (jd_text or '').splitlines() if len(ln.strip()) >= 10][:3]

    mappings = []
    used_indices = set()
    for req in reqs[:4]:
        req_kws = _extract_chinese_keywords(req) or jd_kws
        best_idx = -1
        best_sc = -1
        for idx, b in enumerate(all_bullets):
            penalty = 5 if idx in used_indices else 0
            sc = _score_bullet_against_jd(b['raw'], req, req_kws) - penalty
            if sc > best_sc:
                best_sc = sc
                best_idx = idx
        if best_idx >= 0:
            used_indices.add(best_idx)
            b = all_bullets[best_idx]
            prefix = f'{b["ctx"]} · {b["label"]}' if b['ctx'] else b['label']
            mappings.append({
                'jd_requirement': req[:54] + ('…' if len(req) > 54 else ''),
                'matched_evidence': f'{prefix}：{b["text"][:58]}{"…" if len(b["text"]) > 58 else ""}',
                'metric_or_deliverable': ('关键成果：' + ' / '.join(b['nums'][:2])) if b['nums'] else '已放在简历醒目位置',
            })

    return tailored_md, mappings


def smart_local_apply_instruction(current_md: str, instruction: str, fact_bank_text: str) -> tuple[str, str]:
    """Apply common plain-Chinese revision instructions locally without requiring an external LLM."""
    inst = (instruction or '').strip()
    updated = current_md
    applied_notes = []

    # 1. Change target city / location: e.g. "把意向地改成上海" / "意向城市改为深圳 / 广州"
    m_city = re.search(r'(?:意向地|意向城市|城市|地点)(?:改成|改为|换成|设为|调整为)[：:\s“"「]*([^”"」，。；\n]+)', inst)
    if m_city:
        new_city = m_city.group(1).strip()
        updated_new = re.sub(r'(意向[地城市]*[：:\s]*)([^｜|\n（(]+)', rf'\g<1>{new_city}', updated, count=1)
        if updated_new != updated:
            updated = updated_new
            applied_notes.append(f'已将意向城市更新为「{new_city}」')

    # 2. Explicit phrase replacement: "把 X 改成 Y" / "将 X 替换为 Y"
    for m_rep in re.finditer(
        r'(?:把|将)[“"「『]?([^”"」』，。；\n]{2,30}?)[”"」』]?(?:改成|改为|换成|替换为)[“"「『]?([^”"」』，。；\n]{1,40}?)[”"」』]?(?:[，。；\n]|$)',
        inst,
    ):
        old_s, new_s = m_rep.group(1).strip(), m_rep.group(2).strip()
        if old_s in updated and old_s not in ('意向地', '意向城市', '城市'):
            updated = updated.replace(old_s, new_s)
            applied_notes.append(f'已将「{old_s}」替换为「{new_s}」')

    # 3. Promote / emphasize a topic or project: "突出 X" / "把 X 放到前面" / "强化 X"
    m_prom = re.search(r'(?:突出|强化|前置|重点写|优先展示|放到前面)[“"「]*([\u4e00-\u9fffa-zA-Z0-9&+]{2,14})', inst)
    if m_prom:
        kw = m_prom.group(1).strip()
        lines = updated.splitlines()
        out: list[str] = []
        buf: list[str] = []

        def flush():
            nonlocal buf
            if not buf:
                return
            hits = [b for b in buf if kw.lower() in b.lower()]
            others = [b for b in buf if kw.lower() not in b.lower()]
            out.extend(hits + others)
            buf = []

        for ln in lines:
            if ln.strip().startswith('- '):
                buf.append(ln)
            else:
                flush()
                out.append(ln)
        flush()
        candidate = '\n'.join(out).strip() + '\n'
        if candidate != updated:
            updated = candidate
            applied_notes.append(f'已将包含「{kw}」的经历前置突出展示')

    # 4. Delete a bullet or internship mentioned by keyword: "删掉 X" / "去掉 X"
    m_del = re.search(r'(?:删掉|删除|去掉|移除)[“"「]*([\u4e00-\u9fffa-zA-Z0-9]{2,16})', inst)
    if m_del:
        del_kw = m_del.group(1).strip()
        kept = []
        skip_sub = False
        for ln in updated.splitlines():
            s = ln.strip()
            if s.startswith('### '):
                skip_sub = del_kw in s
            elif s.startswith('## '):
                skip_sub = False
            if skip_sub:
                continue
            if s.startswith('- ') and del_kw in s:
                continue
            kept.append(ln)
        candidate = '\n'.join(kept).strip() + '\n'
        if candidate != updated:
            updated = candidate
            applied_notes.append(f'已精简移除「{del_kw}」相关条目')

    # 5. Pull matching omitted bullet from fact_bank if requested keyword exists in fact_bank but not in current_md
    kws_in_inst = _extract_chinese_keywords(inst)
    for kw in kws_in_inst:
        if kw not in updated and kw in (fact_bank_text or ''):
            for fb_line in (fact_bank_text or '').splitlines():
                if fb_line.strip().startswith('- ') and kw in fb_line:
                    # Insert into Relevant Projects or Work Experience before Skills
                    if '## 技能' in updated:
                        updated = updated.replace('## 技能', f'{fb_line.strip()}\n\n## 技能', 1)
                        applied_notes.append(f'已从你的经历底稿中调取并补充「{kw}」相关经历')
                        break

    if applied_notes:
        return updated, '；'.join(applied_notes)

    # Re-rank bullets using instruction keywords so emphasis shifts naturally
    reranked, _ = smart_local_tailor_resume(updated, inst, [])
    return reranked, f'已按「{inst[:24]}」调整经历重点排序并重新排版'
