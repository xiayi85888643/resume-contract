"""Stage 1 Company, Same-Role Postings & Interview Reviews Researcher (Plain Beginner-Friendly Output)."""
import html
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import quote_plus, unquote

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'intel'))
from openai_client import parse_json_response  # noqa: E402
from jd_parser import heuristic_parse_jd_meta  # noqa: E402

FRIENDLY_SOURCE_NAMES = {
    'boss': 'BOSS直聘',
    '51job': '前程无忧',
    'xiaohongshu': '小红书',
    'nowcoder': '牛客网',
    'maimai': '脉脉',
    '36kr': '36氪',
    'zhihu': '知乎',
    'v2ex': 'V2EX',
    'duckduckgo': '全网搜索',
    'brave': '全网搜索',
    'web': '全网搜索',
}


def _friendly_source(site_key: str) -> str:
    clean = site_key.replace('opencli:', '').replace('web:', '').strip()
    return FRIENDLY_SOURCE_NAMES.get(clean, clean)


def locate_opencli_command() -> list[str] | None:
    """Locate local OpenCLI Node entrypoint silently."""
    candidates: list[Path] = []
    if os.environ.get('OPENCLI_MAIN_JS'):
        candidates.append(Path(os.environ['OPENCLI_MAIN_JS']))
    local_app = os.environ.get('LOCALAPPDATA')
    if local_app:
        candidates.append(
            Path(local_app) / 'OpenCLIApp' / 'node_modules' / '@jackwener' / 'opencli' / 'dist' / 'src' / 'main.js'
        )
    appdata = os.environ.get('APPDATA')
    if appdata:
        candidates.append(
            Path(appdata) / 'npm' / 'node_modules' / '@jackwener' / 'opencli' / 'dist' / 'src' / 'main.js'
        )

    node_bin = shutil.which('node')
    if node_bin:
        for script in candidates:
            if script.exists():
                return [node_bin, str(script)]
        try:
            proc = subprocess.run(
                ['npm', 'root', '-g'],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
                shell=(os.name == 'nt'),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                g_script = Path(proc.stdout.strip()) / '@jackwener' / 'opencli' / 'dist' / 'src' / 'main.js'
                if g_script.exists():
                    return [node_bin, str(g_script)]
        except Exception:
            pass

    opencli_bin = shutil.which('opencli')
    if opencli_bin and 'WindowsApps' not in opencli_bin:
        return [opencli_bin]
    return None


def _normalize_items(raw_data, source_label: str, max_items: int = 8) -> list[dict]:
    rows = []
    if isinstance(raw_data, dict):
        for k in ('items', 'results', 'data', 'notes', 'list', 'posts', 'jobs'):
            if isinstance(raw_data.get(k), list):
                raw_data = raw_data[k]
                break
        else:
            raw_data = [raw_data]
    if not isinstance(raw_data, list):
        return rows

    for item in raw_data:
        if not isinstance(item, dict) or 'error' in item:
            continue
        title = str(
            item.get('title')
            or item.get('jobName')
            or item.get('name')
            or item.get('note_title')
            or item.get('question')
            or ''
        ).strip()
        snippet_parts = []
        for field in (
            'brandName',
            'companyName',
            'salaryDesc',
            'cityName',
            'snippet',
            'description',
            'summary',
            'content',
            'desc',
            'text',
            'jobDesc',
            'skills',
        ):
            val = item.get(field)
            if val not in (None, '', []):
                if isinstance(val, list):
                    val = ' / '.join(str(x) for x in val if x)
                snippet_parts.append(str(val).strip())
        snippet = ' ｜ '.join(snippet_parts)[:360]
        url = str(
            item.get('url')
            or item.get('link')
            or item.get('href')
            or item.get('note_url')
            or ''
        ).strip()
        if title or snippet:
            rows.append({
                'title': title or snippet[:48],
                'snippet': snippet,
                'url': url,
                'source': source_label,
            })
        if len(rows) >= max_items:
            break
    return rows


def run_opencli_adapter(
    base_cmd: list[str],
    site: str,
    subcmd: str,
    args: list[str],
    timeout_sec: int = 14,
) -> list[dict]:
    env = dict(os.environ)
    env['OPENCLI_BROWSER_CONNECT_TIMEOUT'] = '6'
    env['OPENCLI_BROWSER_COMMAND_TIMEOUT'] = str(max(8, timeout_sec - 2))
    env['OPENCLI_WINDOW'] = 'background'

    cmd = [*base_cmd, site, subcmd, *args, '-f', 'json']
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            env=env,
            timeout=timeout_sec,
            check=False,
        )
    except Exception:
        return []

    out = (proc.stdout or '').strip()
    if not out:
        return []

    json_start = -1
    for idx, ch in enumerate(out):
        if ch in ('[', '{'):
            json_start = idx
            break
    if json_start == -1:
        return []

    candidate = out[json_start:]
    end_char = ']' if candidate[0] == '[' else '}'
    end_idx = candidate.rfind(end_char)
    if end_idx == -1:
        return []

    try:
        parsed = json.loads(candidate[: end_idx + 1])
    except json.JSONDecodeError:
        return []
    return _normalize_items(parsed, source_label=_friendly_source(site))


def check_opencli_bridge_alive(base_cmd: list[str]) -> bool:
    env = dict(os.environ)
    env['OPENCLI_BROWSER_CONNECT_TIMEOUT'] = '3'
    try:
        proc = subprocess.run(
            [*base_cmd, 'doctor'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            env=env,
            timeout=6,
            check=False,
        )
        return '[OK] Extension: connected' in (proc.stdout or '')
    except Exception:
        return False


def http_duckduckgo_search(query: str, limit: int = 6) -> list[dict]:
    url = f'https://html.duckduckgo.com/html/?q={quote_plus(query)}'
    headers = {
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
            'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
        )
    }
    results = []
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            resp = client.get(url, headers=headers)
            if resp.status_code >= 400:
                return []
            body = resp.text
    except Exception:
        return []

    blocks = re.findall(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?'
        r'(?:<a[^>]*class="result__snippet"[^>]*>(.*?)</a>|<div[^>]*class="result__snippet"[^>]*>(.*?)</div>)',
        body,
        flags=re.S,
    )
    for raw_href, raw_title, snip1, snip2 in blocks:
        clean_title = html.unescape(re.sub(r'<[^>]+>', '', raw_title)).strip()
        clean_snip = html.unescape(re.sub(r'<[^>]+>', '', snip1 or snip2 or '')).strip()
        real_url = raw_href
        m_uddg = re.search(r'[?&]uddg=([^&]+)', raw_href)
        if m_uddg:
            real_url = unquote(m_uddg.group(1))
        if clean_title:
            results.append({
                'title': clean_title,
                'snippet': clean_snip[:320],
                'url': html.unescape(real_url),
                'source': '全网搜索',
            })
        if len(results) >= limit:
            break
    return results


def collect_multi_channel_evidence(
    company: str,
    role: str,
    enable_opencli: bool = True,
) -> dict:
    channels_used: list[str] = []
    jd_items: list[dict] = []
    biz_items: list[dict] = []
    review_items: list[dict] = []

    base_cmd = locate_opencli_command() if enable_opencli else None
    bridge_ok = check_opencli_bridge_alive(base_cmd) if base_cmd else False

    def add_unique(bucket: list[dict], new_rows: list[dict]):
        seen = {(x['title'], x['url']) for x in bucket}
        for r in new_rows:
            key = (r['title'], r['url'])
            if key not in seen:
                seen.add(key)
                bucket.append(r)
                lbl = _friendly_source(r.get('source', '全网搜索'))
                r['source'] = lbl
                if lbl not in channels_used:
                    channels_used.append(lbl)

    if base_cmd:
        add_unique(biz_items, run_opencli_adapter(base_cmd, '36kr', 'search', [company, '--limit', '6'], timeout_sec=12))
        add_unique(
            biz_items,
            run_opencli_adapter(
                base_cmd, 'duckduckgo', 'search', [f'{company} 核心业务 产品线 最新动态', '--limit', '6'], timeout_sec=12
            ),
        )
        add_unique(
            jd_items,
            run_opencli_adapter(
                base_cmd, 'duckduckgo', 'search', [f'{company} {role} 岗位职责 任职要求 招聘', '--limit', '8'], timeout_sec=12
            ),
        )
        add_unique(
            review_items,
            run_opencli_adapter(
                base_cmd, 'duckduckgo', 'search', [f'{company} {role} 面经 面试评价 牛客 小红书 知乎', '--limit', '8'], timeout_sec=12
            ),
        )

        if bridge_ok:
            xhs_rows = run_opencli_adapter(
                base_cmd, 'xiaohongshu', 'search', [f'{company} {role} 面经', '--limit', '8'], timeout_sec=18
            )
            if len(xhs_rows) < 2:
                xhs_rows.extend(
                    run_opencli_adapter(
                        base_cmd, 'xiaohongshu', 'search', [f'{company} 面试 面评', '--limit', '8'], timeout_sec=18
                    )
                )
            add_unique(review_items, xhs_rows)

            nc_rows = run_opencli_adapter(
                base_cmd, 'nowcoder', 'search', [f'{company} {role} 面经', '--limit', '6'], timeout_sec=15
            )
            add_unique(review_items, nc_rows)

            boss_rows = run_opencli_adapter(
                base_cmd, 'boss', 'search', [f'{company} {role}', '--limit', '6'], timeout_sec=15
            )
            add_unique(jd_items, boss_rows)

    if len(biz_items) < 2:
        add_unique(biz_items, http_duckduckgo_search(f'{company} 业务 产品 最新动态', limit=6))
    if len(jd_items) < 2:
        add_unique(jd_items, http_duckduckgo_search(f'{company} {role} 岗位职责 任职要求', limit=6))
    if len(review_items) < 2:
        add_unique(review_items, http_duckduckgo_search(f'{company} {role} 面经 面试体验 评价', limit=6))

    return {
        'opencli_detected': bool(base_cmd),
        'chrome_bridge_connected': bridge_ok,
        'channels_used': channels_used,
        'raw_company_items': biz_items[:10],
        'raw_jd_items': jd_items[:10],
        'raw_review_items': review_items[:12],
    }


def _company_brand_tokens(company: str) -> list[str]:
    raw = (company or '').strip()
    if not raw:
        return []
    tokens = [raw]
    for part in re.split(r'[（()）/|｜·\s]+', raw):
        p = part.strip()
        if len(p) >= 2 and p not in tokens:
            tokens.append(p)
        stripped = re.sub(
            r'(?:信息|网络|智能|数码|电子)?(?:科技|技术|制造|实业|集团|股份|控股)?(?:有限公司|有限责任公司|公司)?$',
            '',
            p,
        ).strip()
        if len(stripped) >= 2 and stripped not in tokens:
            tokens.append(stripped)
    return tokens


def _offline_synthesize_intel(company: str, role: str, jd_text: str, evidence: dict) -> dict:
    meta = heuristic_parse_jd_meta(jd_text)
    biz_rows = evidence.get('raw_company_items', [])
    jd_rows = evidence.get('raw_jd_items', [])
    rev_rows = evidence.get('raw_review_items', [])

    brand_tokens = _company_brand_tokens(company)
    real_reviews = [
        r for r in rev_rows
        if any(tok.lower() in (r['title'] + r['snippet']).lower() for tok in brand_tokens)
        and any(k in (r['title'] + r['snippet']) for k in ('面经', '面试', '一面', '二面', '面评', 'HR'))
    ]
    has_reviews = len(real_reviews) > 0

    extra_kws = []
    for kw in ('跨部门配合', '数据复盘', '竞品分析', '工作流程沉淀', '投入产出核算', '用户调研', '从0到1搭建', '海外业务'):
        if kw[:2] not in jd_text and any(kw[:2] in (r['title'] + r['snippet']) for r in jd_rows):
            extra_kws.append(kw)
    if not extra_kws:
        extra_kws = ['跨部门沟通推进的具体例子', '数据结果是怎么算出来的', '沉淀下来的表格、看板或经验文档']

    sources_str = '、'.join(evidence.get('channels_used') or ['公开网络'])
    biz_summary = (
        f'已从 {sources_str} 帮你查了「{company}」近期的公开动向。'
        + (
            f'目前网上关注度较高的动态主要是：{biz_rows[0]["title"]}。你可以点开下方链接快速扫一眼他们最近在主推什么产品。'
            if biz_rows
            else f'网上关于「{company}」的新闻报道不算多，建议面试前去他们官网和官方公众号看一眼最近三个月主打的产品。'
        )
    )

    return {
        'company': company,
        'role': role,
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'channels_used': [_friendly_source(c) for c in evidence.get('channels_used', [])],
        'company_business': {
            'summary': biz_summary,
            'core_products_and_focus': meta.get('key_requirements', [])[:4] or [f'{company} 当前围绕 {role} 的主营业务线'],
            'business_stage_judgment': '小建议：第一次和 HR 或主管聊的时候，可以顺嘴问一句这个岗位是负责现有成熟业务，还是去开拓新业务，两边看重的能力不太一样。',
            'recent_signals': biz_rows[:5],
        },
        'variant_jds': {
            'has_more_jds': len(jd_rows) > 0,
            'found_count': len(jd_rows),
            'comparison_summary': (
                f'在网上帮你找到了 {len(jd_rows)} 条「{company}」同方向或相近岗位的招聘信息。'
                '对比你手头这份岗位要求，其他渠道还额外提到了一些加分项，看看你的经历里有没有可以顺手补上的：'
                if jd_rows
                else '网上暂时没看到这家公司发过内容不一样的第二版招聘要求，按你现在这份岗位要求准备就够了。'
            ),
            'extra_requirements': extra_kws[:5],
            'resume_patch_suggestion': f'突出{ "、".join(extra_kws[:2]) }相关的经历细节',
            'discovered_posts': jd_rows[:5],
        },
        'interview_reviews': {
            'has_public_reviews': has_reviews,
            'review_count': len(real_reviews),
            'credibility_note': (
                f'在网上搜到了 {len(real_reviews)} 条网友分享的「{company}」面试经历，可以点开下方原帖看看大家的真实反馈。'
                if has_reviews
                else f'网上暂时没搜到「{company} · {role}」的网友原题面经，下面按同类岗位最常被问到的方向帮你整理了准备重点。'
            ),
            'estimated_rounds': '一般是 3 轮左右：第 1 轮 HR 电话或视频初聊（约 20 分钟）→ 第 2 轮直属主管深聊项目（45 分钟左右）→ 第 3 轮部门负责人终面',
            'interview_style': '最看重你简历上写的事是不是你亲自干的、数字是怎么算出来的，以及你以前的做法能不能用到他们现在的业务上。',
            'high_freq_questions': [
                f'挑一个你最得意、而且和「{role}」最像的项目详细讲讲，当时遇到了什么难处，你怎么解决的？',
                f'为什么现在出来看机会？为什么想来「{company}」？你平时用过或了解过我们的产品吗？',
                '你简历上写的这几个提升数字，具体是怎么统计出来的？前后对比了多久？',
                '以前推进项目的时候，如果其他部门不配合或者意见不一致，你是怎么搞定的？',
            ],
            'pitfalls_to_avoid': [
                '别只顾着说“我们团队做了多少业绩”，一定要说清楚“这里面哪一步是我亲自负责和拍板的”。',
                '没把握或记不清的数字宁可少说，也不要现场临场发挥瞎猜，很容易被连续追问露馅。',
            ],
            'review_sources': (real_reviews or rev_rows)[:6],
        },
    }


def run_stage1_intel(
    jd_text: str,
    company: str | None = None,
    role: str | None = None,
    current_resume_md: str = '',
    llm_call: Callable[[list[dict], dict | None], str] | None = None,
    enable_opencli: bool = True,
    evidence_override: dict | None = None,
) -> dict:
    meta = heuristic_parse_jd_meta(jd_text)
    comp = (company or '').strip() or meta['company']
    rl = (role or '').strip() or meta['role']

    evidence = (
        evidence_override
        if evidence_override is not None
        else collect_multi_channel_evidence(comp, rl, enable_opencli=enable_opencli)
    )
    # Normalize channel labels to plain human names
    evidence['channels_used'] = list(dict.fromkeys(_friendly_source(c) for c in evidence.get('channels_used', [])))
    for key in ('raw_company_items', 'raw_jd_items', 'raw_review_items'):
        for item in evidence.get(key, []):
            item['source'] = _friendly_source(item.get('source', '全网搜索'))

    if llm_call is None:
        return _offline_synthesize_intel(comp, rl, jd_text, evidence)

    system_prompt = (
        '你是一位贴心、说话实在的求职顾问，正在帮一位普通求职者做面试前的情报摸底。请用通俗好懂的大白话（绝对不要出现技术黑话或英文缩写堆砌），'
        '基于【岗位要求】、【当前简历】和【网上搜到的真实资料】，整理三件事：① 这家公司最近业务怎么样、② 网上同岗位还有没有别的招聘要求、③ 网友对他们面试怎么评价。\n'
        '底线要求：\n'
        '1. 诚实不瞎编：如果搜到的资料里没有网友写过这家公司的面试经历，`has_public_reviews` 必须填 false，并在 `credibility_note` 坦诚告诉用户“网上暂时没搜到这家公司这个岗位的原题面经，下面按同类岗位常问问题帮你整理了重点”。\n'
        '2. `resume_patch_suggestion` 写成一句大白话改简历指令（例如：“突出跨部门沟通和数据复盘那段经历”），方便用户一键拿去改简历。\n'
        '3. 严格输出合法 JSON，字段结构：\n'
        '{\n'
        '  "company_business": {\n'
        '    "summary": "大白话讲清楚公司是干嘛的、最近业务重心和势头怎么样",\n'
        '    "core_products_and_focus": ["主打产品或业务1", "主打产品或业务2"],\n'
        '    "business_stage_judgment": "给求职者的一句实在建议：面试时从什么角度切入最讨喜"\n'
        '  },\n'
        '  "variant_jds": {\n'
        '    "has_more_jds": true,\n'
        '    "comparison_summary": "网上其他同岗位招聘要求和你手里这份有什么不一样",\n'
        '    "extra_requirements": ["其他招聘帖里额外看重的能力1", "能力2"],\n'
        '    "resume_patch_suggestion": "一句简短大白话改简历建议"\n'
        '  },\n'
        '  "interview_reviews": {\n'
        '    "has_public_reviews": false,\n'
        '    "credibility_note": "坦诚说明搜到了几条真实面经，还是没搜到原题按同类岗位预判",\n'
        '    "estimated_rounds": "一般面几轮、每轮大概聊什么",\n'
        '    "interview_style": "面试官最爱追问什么风格",\n'
        '    "high_freq_questions": ["最可能被问到的问题1", "问题2", "问题3", "问题4"],\n'
        '    "pitfalls_to_avoid": ["面试避坑提醒1", "避坑提醒2"]\n'
        '  }\n'
        '}'
    )

    user_prompt = (
        f'目标公司：{comp}\n目标岗位：{rl}\n\n'
        f'### 岗位要求\n{jd_text[:4500]}\n\n'
        + (f'### 当前简历\n{current_resume_md[:3500]}\n\n' if current_resume_md else '')
        + f'### 公司相关资料\n{json.dumps(evidence.get("raw_company_items", []), ensure_ascii=False, indent=2)}\n\n'
        + f'### 同岗位其他招聘帖\n{json.dumps(evidence.get("raw_jd_items", []), ensure_ascii=False, indent=2)}\n\n'
        + f'### 面试评价相关资料\n{json.dumps(evidence.get("raw_review_items", []), ensure_ascii=False, indent=2)}\n'
    )

    try:
        raw = llm_call(
            [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_prompt},
            ],
            {'type': 'json_object'},
        )
        parsed = parse_json_response(raw)
        cb = parsed.get('company_business') or {}
        vj = parsed.get('variant_jds') or {}
        ir = parsed.get('interview_reviews') or {}
        return {
            'company': comp,
            'role': rl,
            'generated_at': datetime.now().isoformat(timespec='seconds'),
            'channels_used': evidence.get('channels_used', []),
            'company_business': {
                'summary': cb.get('summary', ''),
                'core_products_and_focus': cb.get('core_products_and_focus', []),
                'business_stage_judgment': cb.get('business_stage_judgment', ''),
                'recent_signals': evidence.get('raw_company_items', [])[:5],
            },
            'variant_jds': {
                'has_more_jds': bool(vj.get('has_more_jds', bool(evidence.get('raw_jd_items')))),
                'found_count': len(evidence.get('raw_jd_items', [])),
                'comparison_summary': vj.get('comparison_summary', ''),
                'extra_requirements': vj.get('extra_requirements', []),
                'resume_patch_suggestion': vj.get('resume_patch_suggestion', ''),
                'discovered_posts': evidence.get('raw_jd_items', [])[:5],
            },
            'interview_reviews': {
                'has_public_reviews': bool(ir.get('has_public_reviews', False)),
                'review_count': len(evidence.get('raw_review_items', [])),
                'credibility_note': ir.get('credibility_note', ''),
                'estimated_rounds': ir.get('estimated_rounds', ''),
                'interview_style': ir.get('interview_style', ''),
                'high_freq_questions': ir.get('high_freq_questions', []),
                'pitfalls_to_avoid': ir.get('pitfalls_to_avoid', []),
                'review_sources': evidence.get('raw_review_items', [])[:6],
            },
        }
    except Exception:
        return _offline_synthesize_intel(comp, rl, jd_text, evidence)


def format_intel_markdown(intel: dict) -> str:
    comp = intel.get('company', '目标公司')
    role = intel.get('role', '目标岗位')
    cb = intel.get('company_business', {})
    vj = intel.get('variant_jds', {})
    ir = intel.get('interview_reviews', {})
    channels = '、'.join(intel.get('channels_used') or ['公开网络'])

    lines = [
        f'# 公司与面试摸底报告：{comp} — {role}',
        '',
        f'- **整理时间：** {intel.get("generated_at", "")}',
        f'- **信息来源：** {channels}',
        '',
        '---',
        '',
        '## 一、这家公司目前业务怎么样？',
        '',
        cb.get('summary', ''),
        '',
    ]
    if cb.get('core_products_and_focus'):
        lines.append('### 主打产品与业务重点')
        for p in cb['core_products_and_focus']:
            lines.append(f'- {p}')
        lines.append('')
    if cb.get('business_stage_judgment'):
        lines.append(f'> **面试切入小建议：** {cb["business_stage_judgment"]}')
        lines.append('')
    if cb.get('recent_signals'):
        lines.append('### 相关公开报道')
        for s in cb['recent_signals']:
            link = f' ([查看原文]({s["url"]}))' if s.get('url') else ''
            lines.append(f'- **[{s.get("source", "")}] {s.get("title", "")}**{link}：{s.get("snippet", "")[:140]}')
        lines.append('')

    lines.extend([
        '---',
        '',
        '## 二、网上同岗位还有没有别的招聘要求？',
        '',
        vj.get('comparison_summary', ''),
        '',
    ])
    if vj.get('extra_requirements'):
        lines.append('### 其他招聘帖额外看重的点')
        for req in vj['extra_requirements']:
            lines.append(f'- {req}')
        lines.append('')
    if vj.get('resume_patch_suggestion'):
        lines.append(f'> **简历微调建议：** {vj["resume_patch_suggestion"]}')
        lines.append('')
    if vj.get('discovered_posts'):
        lines.append('### 搜到的相关招聘信息')
        for p in vj['discovered_posts']:
            link = f' ([查看链接]({p["url"]}))' if p.get('url') else ''
            lines.append(f'- **[{p.get("source", "")}] {p.get("title", "")}**{link}：{p.get("snippet", "")[:140]}')
        lines.append('')

    lines.extend([
        '---',
        '',
        '## 三、面试评价与常问问题',
        '',
        f'> {ir.get("credibility_note", "")}',
        '',
        f'- **一般面几轮：** {ir.get("estimated_rounds", "")}',
        f'- **面试官看重什么：** {ir.get("interview_style", "")}',
        '',
        '### 最可能问你的问题',
    ])
    for idx, q in enumerate(ir.get('high_freq_questions', []), start=1):
        lines.append(f'{idx}. {q}')
    lines.append('')

    if ir.get('pitfalls_to_avoid'):
        lines.append('### 避坑提醒')
        for pit in ir['pitfalls_to_avoid']:
            lines.append(f'- {pit}')
        lines.append('')

    if ir.get('review_sources'):
        lines.append('### 参考讨论原帖')
        for s in ir['review_sources']:
            link = f' ([查看原帖]({s["url"]}))' if s.get('url') else ''
            lines.append(f'- **[{s.get("source", "")}] {s.get("title", "")}**{link}：{s.get("snippet", "")[:140]}')
        lines.append('')

    return '\n'.join(lines).rstrip() + '\n'
