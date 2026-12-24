"""Stage 2 Generator: First Interview Emergency Kit (第一次面试急救包 — Plain Beginner-Friendly Edition)."""
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
from openai_client import parse_json_response  # noqa: E402


def _extract_resume_bullets_and_metrics(resume_md: str) -> list[dict]:
    items = []
    current_h3 = ''
    for raw in (resume_md or '').splitlines():
        line = raw.strip()
        if line.startswith('### '):
            current_h3 = line[4:].strip()
        elif line.startswith('- '):
            body = line[2:].strip()
            m_label = re.match(r'^\*\*([^*]+)\*\*\s*(.*)$', body)
            label = m_label.group(1).rstrip('：:') if m_label else '重点经历'
            text = m_label.group(2) if m_label else body
            clean_text = text.replace('**', '')
            nums = re.findall(r'\d+(?:\.\d+)?(?:%|个百分点|万|亿|天|小时|倍|:\d+|\+)', clean_text)
            items.append({
                'context': current_h3 or '简历经历',
                'label': label,
                'text': clean_text,
                'metrics': nums,
            })
    return items


def _offline_generate_kit(
    company: str,
    role: str,
    jd_text: str,
    resume_md: str,
    fact_bank: str,
    banned_terms: list[str],
    intel: dict | None,
) -> dict:
    bullets = _extract_resume_bullets_and_metrics(resume_md)
    name_line = next((ln[2:].strip() for ln in resume_md.splitlines() if ln.startswith('# ')), '我')
    summary_line = ''
    seen_h1 = False
    for ln in resume_md.splitlines():
        s = ln.strip()
        if s.startswith('# '):
            seen_h1 = True
            continue
        if s.startswith('## '):
            break
        if seen_h1 and s and not any(k in s for k in ('@', '｜', '|', 'http', '意向')):
            summary_line = s.replace('**', '')
            break

    top_b1 = bullets[0] if len(bullets) > 0 else {'context': '上一段经历', 'label': '核心项目', 'text': '负责核心项目的完整推进与落地', 'metrics': []}
    top_b2 = bullets[1] if len(bullets) > 1 else top_b1
    top_b3 = bullets[2] if len(bullets) > 2 else top_b1

    cb = (intel or {}).get('company_business', {})
    ir = (intel or {}).get('interview_reviews', {})
    vj = (intel or {}).get('variant_jds', {})

    b1_clause = '，'.join(re.split(r'[，。；]', top_b1['text'])[:2]).strip('，。； ')
    pitch_60s = (
        f'面试官您好，我是{name_line}。{summary_line or f"我之前主要做和{role}相关的工作。"}'
        f'比如在{top_b1["context"].split("｜")[0].strip()}的时候，我负责过「{top_b1["label"]}」，当时{b1_clause}；'
        f'另外在「{top_b2["label"]}」上也做出过比较实在的成绩。'
        f'这次投咱们「{company}」的「{role}」，主要是看到你们在{ (cb.get("core_products_and_focus") or ["这块业务"])[0] }上的发展方向，'
        f'和我之前做过的事非常对口，所以很希望能把之前的经验带过来快速上手。'
    )

    why_company = (
        f'可以从这三点自然聊：① 做的事很对口——{company}现在需要的能力和我之前在「{top_b1["label"]}」里干过的活高度一致，来了就能上手；'
        f'② 看好公司的产品和方向——提前了解过你们最近的主打产品和业务动向，觉得团队做事很扎实；'
        f'③ 自己确实喜欢这个方向，希望能稳定做下去做出成绩。'
    )

    defense_items = []
    for b in bullets[:5]:
        metric_hint = f'提前想好 {", ".join(b["metrics"])} 这几个数字是怎么算出来的（比如对比了几个月、基数是多少）' if b['metrics'] else '提前想好当时遇到了什么困难、哪一步是你自己拿主意推进的'
        defense_items.append({
            'bullet_title': f'{b["context"].split("｜")[0].strip()} · {b["label"]}',
            'resume_claim': b['text'],
            'likely_challenge': f'「这件事里，哪些是你自己亲手做的，哪些是别人配合的？{ ("这个 " + b["metrics"][0] + " 具体是怎么算出来的？") if b["metrics"] else "如果让你重新做一次，你会怎么改进？" }」',
            'defense_talking_points': f'{metric_hint}。回答时先大方承认团队配合的部分，再重点讲清楚你自己负责的那一环是怎么一步步做成的。',
        })

    return {
        'company': company,
        'role': role,
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'opening_and_motivation': {
            'elevator_pitch_60s': pitch_60s,
            'why_this_company': why_company,
            'why_looking_now': '之前负责的工作已经跑顺了，现在希望能去一个业务空间更大、能更直接看到业务成果的团队，承担更完整的事情。',
            'salary_expectation_script': '我目前最看重的还是岗位合不合适以及团队氛围，方便先透露一下咱们这个岗位的薪资范围大概是多少吗？（先听对方报范围，别一上来就把底牌说死）',
        },
        'round_by_round_playbook': [
            {
                'round': '第一轮 · HR 初聊（一般 20~30 分钟）',
                'focus': '主要看你沟通顺不顺畅、经历真不真实、为什么换工作、什么时候能到岗',
                'qa_cards': [
                    {
                        'question': '先简单做个自我介绍吧，顺便说说为什么投我们这个岗位？',
                        'matched_story': f'用「{top_b1["context"].split("｜")[0].strip()}」这段主经历来答',
                        'star_script': f'直接用上面的 1 分钟自我介绍就行：一句话说清你之前干什么的 → 举出「{top_b1["label"]}」和「{top_b2["label"]}」两个拿手成绩 → 最后说一句很认可 {company} 现在的业务方向。',
                    },
                    {
                        'question': '为什么考虑换工作 / 看新机会？你现在还在看哪些其他机会？',
                        'matched_story': '聊职业发展，别吐槽老东家',
                        'star_script': '重点往“想做更有挑战、更完整的事情”上聊，千万别抱怨前公司；同时可以顺带说自己目前看的都是同一类岗位，让 HR 觉得你目标很明确、不会乱跳。',
                    },
                ],
            },
            {
                'round': '第二轮 · 业务主管深聊（一般 45~60 分钟）',
                'focus': '主要拆细节：看事是不是你亲自干的、遇到难题怎么解决、来了能不能马上干活',
                'qa_cards': [
                    {
                        'question': f'挑一个你最满意、而且和我们这个「{role}」最相关的项目细讲一下？',
                        'matched_story': f'{top_b1["context"].split("｜")[0].strip()} — {top_b1["label"]}',
                        'star_script': f'按这四步讲最清楚：① 当时遇到了什么麻烦或目标是什么 → ② 你自己出面干了哪三件事（围绕：{top_b1["text"]}）→ ③ 最后拿到了什么结果 → ④ 这套做法如果放到 {company} 可以怎么用。',
                    },
                    {
                        'question': (ir.get('high_freq_questions') or [f'如果让你来「{company}」接手这份工作，你前三个月打算怎么干？'])[0],
                        'matched_story': f'结合「{top_b2["label"]}」和「{top_b3["label"]}」的经验来答',
                        'star_script': '分三步说最稳妥：① 第一个月先把公司现有产品、数据口径和配合的同事摸熟，不盲目乱改；② 第二个月挑一件最容易出效果的小事做出样板；③ 第三个月把跑通的办法整理成固定流程推开。',
                    },
                ],
            },
        ],
        'resume_deep_dive_defense': {
            'item_by_item_defense': defense_items,
            'banned_terms_redlines': banned_terms,
            'redline_warning': (
                '说话小提醒：面试聊天时千万别顺嘴说出以前旧简历里已经作废的老数字，也别用“'
                + ('、'.join(banned_terms[:8]) if banned_terms else '行业第一、精通')
                + '”这种太满的词，所有数字和现在发给对方的这份简历保持一致最安全！'
            ),
        },
        'pre_interview_checklist': [
            f'去「{company}」官网、公众号或小红书翻一下他们最近主推的 1~2 款产品，记住名字和卖点',
            '把今天生成的这份简历从头到尾读两遍，确保上面写的每一个数字被问到时都能答出是怎么来的',
            *(
                [f'针对网上其他同岗招聘帖提到的「{"、".join(vj.get("extra_requirements", [])[:2])}」，提前想 1 个自己做过的例子']
                if vj.get('extra_requirements')
                else []
            ),
            '挑 1 份以前自己做过的代表作品或表格（隐去机密信息），万一面试官想看可以随时拿出来聊',
            '提前 10 分钟试一下耳机、麦克风和摄像头',
        ],
        'questions_to_ask_interviewer': {
            'to_hr': [
                '请问咱们这个岗位后面的面试大概还有几轮？大概多久会有结果呀？',
                '想了解一下这个岗位是团队扩招新加的，还是接替之前同事的工作呢？',
            ],
            'to_hiring_manager': [
                f'如果我有幸进组，咱们团队最近半年最想优先解决的一件大事是什么？',
                f'在您看来，这个岗位招进来的人，前三个月做到什么程度您会觉得“招对人了”？',
                '平时这个岗位和哪几个部门打交道最多？目前大家配合起来最顺畅和最需要磨合的地方是什么？',
            ],
        },
    }


def generate_stage2_emergency_kit(
    company: str,
    role: str,
    jd_text: str,
    resume_md: str,
    fact_bank: str,
    banned_terms: list[str] | None = None,
    intel: dict | None = None,
    llm_call: Callable[[list[dict], dict | None], str] | None = None,
) -> dict:
    banned = list(banned_terms or [])
    if llm_call is None:
        return _offline_generate_kit(company, role, jd_text, resume_md, fact_bank, banned, intel)

    system_prompt = (
        '你是一位温暖、接地气、经验丰富的面试辅导老师，正在帮一位马上要去参加第一次面试的求职者准备《第一次面试急救包》。\n'
        '请全部使用自然、好懂、能直接照着开口说的大白话（不要堆砌 STAR、Granularity、SOP、Band 等生硬黑话），结合：\n'
        '① 用户刚投出去的【这份简历】\n'
        '② 用户的【全部真实经历底稿】（绝不能替用户瞎编底稿里没有的经历或数字！）\n'
        '③ 【千万别说漏嘴的词/旧数字】\n'
        '④ 前面查到的【公司业务与面试评价】\n'
        '严格输出合法 JSON，包含以下结构：\n'
        '{\n'
        '  "opening_and_motivation": {\n'
        '    "elevator_pitch_60s": "1分钟自然口语自我介绍（能直接照着念）",\n'
        '    "why_this_company": "被问到为什么想来我们公司怎么答",\n'
        '    "why_looking_now": "被问到为什么换工作/看机会怎么答",\n'
        '    "salary_expectation_script": "被问到期望薪资怎么稳妥回答"\n'
        '  },\n'
        '  "round_by_round_playbook": [\n'
        '    {\n'
        '      "round": "第一轮 · HR 初聊",\n'
        '      "focus": "这轮主要看什么",\n'
        '      "qa_cards": [\n'
        '        {"question": "常问问题", "matched_story": "用你哪段经历来答", "star_script": "一步步怎么开口回答"}\n'
        '      ]\n'
        '    },\n'
        '    {\n'
        '      "round": "第二轮 · 业务主管深聊",\n'
        '      "focus": "这轮主要看什么",\n'
        '      "qa_cards": [\n'
        '        {"question": "常问问题（3-4道）", "matched_story": "用你哪段经历来答", "star_script": "一步步怎么开口回答"}\n'
        '      ]\n'
        '    }\n'
        '  ],\n'
        '  "resume_deep_dive_defense": {\n'
        '    "item_by_item_defense": [\n'
        '      {\n'
        '        "bullet_title": "简历上的哪段经历",\n'
        '        "resume_claim": "简历上写的原话",\n'
        '        "likely_challenge": "面试官最可能怎么追问细节",\n'
        '        "defense_talking_points": "你怎么稳稳接住"\n'
        '      }\n'
        '    ],\n'
        '    "redline_warning": "提醒用户聊天时别说漏嘴的夸大词或作废旧数字"\n'
        '  },\n'
        '  "pre_interview_checklist": ["面试前10分钟准备事项1", "事项2", "事项3", "事项4"],\n'
        '  "questions_to_ask_interviewer": {\n'
        '    "to_hr": ["最后反问HR的问题1", "问题2"],\n'
        '    "to_hiring_manager": ["最后反问业务主管的好问题1", "问题2", "问题3"]\n'
        '  }\n'
        '}'
    )

    user_prompt = (
        f'目标公司：{company}\n目标岗位：{role}\n\n'
        f'### 投出去的这份简历\n{resume_md}\n\n'
        f'### 岗位要求\n{jd_text[:3500]}\n\n'
        f'### 公司与面试评价信息\n{json.dumps(intel or {}, ensure_ascii=False, indent=2)[:5000]}\n\n'
        f'### 用户全部真实经历底稿\n{fact_bank[:5000]}\n\n'
        f'### 别说漏嘴的禁用词/旧数据\n{json.dumps(banned, ensure_ascii=False)}\n'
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
        defense = parsed.get('resume_deep_dive_defense') or {}
        defense['banned_terms_redlines'] = banned
        return {
            'company': company,
            'role': role,
            'generated_at': datetime.now().isoformat(timespec='seconds'),
            'opening_and_motivation': parsed.get('opening_and_motivation', {}),
            'round_by_round_playbook': parsed.get('round_by_round_playbook', []),
            'resume_deep_dive_defense': defense,
            'pre_interview_checklist': parsed.get('pre_interview_checklist', []),
            'questions_to_ask_interviewer': parsed.get('questions_to_ask_interviewer', {}),
        }
    except Exception:
        return _offline_generate_kit(company, role, jd_text, resume_md, fact_bank, banned, intel)


def format_emergency_kit_markdown(kit: dict) -> str:
    comp = kit.get('company', '目标公司')
    role = kit.get('role', '目标岗位')
    om = kit.get('opening_and_motivation', {})
    rounds = kit.get('round_by_round_playbook', [])
    defense = kit.get('resume_deep_dive_defense', {})
    checklist = kit.get('pre_interview_checklist', [])
    ask_back = kit.get('questions_to_ask_interviewer', {})

    lines = [
        f'# 第一次面试急救包：{comp} — {role}',
        '',
        f'> 整理时间：{kit.get("generated_at", "")} ｜ 按你投出去的这份简历量身准备',
        '',
        '---',
        '',
        '## 一、开场 1 分钟自我介绍 & 必问动机怎么答',
        '',
        '### 1. 1 分钟自我介绍（可直接照着说）',
        f'> {om.get("elevator_pitch_60s", "")}',
        '',
        f'### 2. 为什么想来「{comp}」？',
        f'> {om.get("why_this_company", "")}',
        '',
        '### 3. 为什么现在出来看机会？',
        f'> {om.get("why_looking_now", "")}',
        '',
        '### 4. 被问到期望薪资怎么答？',
        f'> {om.get("salary_expectation_script", "")}',
        '',
        '---',
        '',
        '## 二、HR 和业务主管最可能问你的问题',
        '',
    ]

    for r in rounds:
        lines.append(f'### {r.get("round", "面试轮次")}')
        if r.get('focus'):
            lines.append(f'- **这轮主要看什么：** {r["focus"]}')
            lines.append('')
        for idx, qa in enumerate(r.get('qa_cards', []), start=1):
            lines.append(f'#### 问题 {idx}：{qa.get("question", "")}')
            lines.append(f'- **用哪段经历答：** {qa.get("matched_story", "")}')
            lines.append(f'- **怎么开口说：** {qa.get("star_script", "")}')
            lines.append('')

    lines.extend([
        '---',
        '',
        '## 三、你这份简历容易被追问的细节（提前对好口径）',
        '',
    ])
    if defense.get('redline_warning'):
        lines.append(f'> ⚠️ {defense["redline_warning"]}')
        lines.append('')
    for item in defense.get('item_by_item_defense', []):
        lines.append(f'### 🔍 {item.get("bullet_title", "")}')
        lines.append(f'- **简历上写的：** {item.get("resume_claim", "")}')
        lines.append(f'- **对方可能追问：** {item.get("likely_challenge", "")}')
        lines.append(f'- **怎么稳妥回答：** {item.get("defense_talking_points", "")}')
        lines.append('')

    lines.extend([
        '---',
        '',
        '## 四、面试前花 10 分钟看一眼的准备清单',
        '',
    ])
    for chk in checklist:
        lines.append(f'- [ ] {chk}')
    lines.append('')

    lines.extend([
        '---',
        '',
        '## 五、面试最后你可以反问对方的问题',
        '',
        '### 问 HR',
    ])
    for q in ask_back.get('to_hr', []):
        lines.append(f'- {q}')
    lines.extend(['', '### 问业务主管'])
    for q in ask_back.get('to_hiring_manager', []):
        lines.append(f'- {q}')
    lines.append('')

    return '\n'.join(lines).rstrip() + '\n'
