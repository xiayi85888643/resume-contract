"""10-question structured interview to enrich fact-bank.md with user-confirmed details."""
import argparse
import json
import sys
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
from openai_client import LLMConfig, chat_completion  # noqa: E402

DEFAULT_10_QUESTIONS = [
    {
        'id': 'q1_highlight',
        'topic': '高光战绩',
        'question': '在过往所有经历里，你最想在面试官前 30 秒被记住的 1–2 个核心项目是什么？当时面临的最大业务难点是什么？',
    },
    {
        'id': 'q2_metrics',
        'topic': '量化成果与分母',
        'question': '目前简历里有哪些经历还缺少数字？请补充你能确认的量化结果（如 GMV、ROI、转化率提升、节省工时、服务人数或内容阅读量）以及统计周期/分母口径。',
    },
    {
        'id': 'q3_ownership',
        'topic': '个人主导动作',
        'question': '在团队合作项目中，哪些环节是你独立拍板、搭建机制或亲手交付的（区别于“协助/参与”）？',
    },
    {
        'id': 'q4_deliverables',
        'topic': '代表性交付物',
        'question': '你亲手产出过哪些可复用的文档、SOP、看板、研究报告、作品集链接或原型？它们后来被谁采纳或复用了？',
    },
    {
        'id': 'q5_collaboration',
        'topic': '跨团队协作',
        'question': '日常需要和哪些外部或内部角色配合（如研发、设计、采销、达人、供应商、客户或管理层）？遇到分歧时你是怎么推进落地的？',
    },
    {
        'id': 'q6_tools_ai',
        'topic': '工具与 AI 工作流',
        'question': '除了常见办公软件，你实际用过哪些专业工具或 AI 工作流（如 SQL、Python、ComfyUI、自动化脚本、Prompt 工程）来提效或控质？具体省了多少时间或解决了什么问题？',
    },
    {
        'id': 'q7_research_method',
        'topic': '方法论与洞察',
        'question': '你在做调研、分析或策划时用过什么具体方法（如深访样本量、问卷规模、A/B 测试、JTBD、漏斗拆解）？得出了什么反常识或关键的判断？',
    },
    {
        'id': 'q8_omitted_exp',
        'topic': '被精简掉的经历',
        'question': '有没有因为以前排版一页纸塞不下，而被你删掉的实习、校园项目、竞赛获奖、开源作品或兼职经历？简述时间、角色和成果。',
    },
    {
        'id': 'q9_boundaries',
        'topic': '保密与禁用边界',
        'question': '有哪些数字、项目名称、内部系统或过时说法是新简历里【绝对不能写】或已经作废的？（将自动记入 banned_terms）',
    },
    {
        'id': 'q10_target_focus',
        'topic': '目标岗位倾斜',
        'question': '你接下来主要想投什么岗位方向和城市？希望简历开头的职业概述重点放大哪两项核心能力？',
    },
]


def generate_questions(
    fact_bank: str,
    target_role: str = '',
    llm_call: Callable[[list[dict], dict | None], str] | None = None,
) -> list[dict]:
    """Generate 10 tailored interview questions based on fact-bank.md (LLM or deterministic fallback)."""
    if llm_call is None:
        return list(DEFAULT_10_QUESTIONS)

    system_prompt = (
        'You are a sharp career coach interviewing a candidate to enrich their sparse resume fact bank.\n'
        'Read their current `fact-bank.md` (and optional target role) and generate EXACTLY 10 specific, '
        'practical questions in Simplified Chinese.\n'
        'Focus on uncovering missing metrics (numerator + denominator), personal ownership, concrete deliverables, '
        'tools/AI workflows, omitted experiences, and confidential/banned boundaries.\n'
        'Output strictly valid JSON: {"questions": [{"id": "q1", "topic": "...", "question": "..."}, ...]} with 10 items.'
    )
    user_prompt = (
        (f'Target Role / Direction: {target_role}\n\n' if target_role else '')
        + f'Current fact-bank.md:\n{fact_bank[:8000]}'
    )
    raw = llm_call(
        [{'role': 'system', 'content': system_prompt}, {'role': 'user', 'content': user_prompt}],
        {'type': 'json_object'},
    )
    parsed = json.loads(raw)
    qs = parsed.get('questions', [])
    if len(qs) != 10:
        raise ValueError(f'Expected 10 questions from LLM, got {len(qs)}')
    return qs


def enrich_fact_bank(
    fact_bank: str,
    qa_pairs: list[dict],
    llm_call: Callable[[list[dict], dict | None], str] | None = None,
) -> str:
    """Merge answered 10-question interview results into fact-bank.md without fabricating claims."""
    answered = [item for item in qa_pairs if (item.get('answer') or '').strip()]
    if not answered:
        return fact_bank

    if llm_call is not None:
        system_prompt = (
            'You are updating a candidate\'s `fact-bank.md` with new facts they just confirmed in a 10-question interview.\n'
            'STRICT RULES:\n'
            '1. Integrate every confirmed detail, metric, tool, and omitted experience into the right section (or add new subsections).\n'
            '2. Preserve all existing verified facts in `fact-bank.md` unless the user explicitly corrected/banned them in their answers.\n'
            '3. ZERO FABRICATION: only use numbers and facts explicitly stated in the original `fact-bank.md` or the user\'s answers.\n'
            '4. Output strictly valid JSON: {"enriched_fact_bank_markdown": "..."}'
        )
        qa_text = '\n'.join(
            f'- [{x.get("topic", x.get("id", "Q"))}] {x["question"]}\n  回答：{x["answer"].strip()}'
            for x in answered
        )
        user_prompt = (
            f'### EXISTING FACT BANK\n{fact_bank}\n\n'
            f'### USER INTERVIEW ANSWERS ({len(answered)} answered)\n{qa_text}'
        )
        raw = llm_call(
            [{'role': 'system', 'content': system_prompt}, {'role': 'user', 'content': user_prompt}],
            {'type': 'json_object'},
        )
        parsed = json.loads(raw)
        return parsed['enriched_fact_bank_markdown'].rstrip() + '\n'

    # Deterministic append mode
    section_header = '## 补充经历细节（10 问访谈确认）'
    lines = [fact_bank.rstrip(), '', section_header, '']
    for item in answered:
        topic = item.get('topic') or item.get('id') or '补充信息'
        lines.append(f'### {topic}')
        lines.append(f'- **问题：** {item["question"]}')
        lines.append(f'- **用户确认事实：** {item["answer"].strip()}')
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def run_interactive_interview(questions: list[dict]) -> list[dict]:
    print(f'\n=== 一岗一简历-个人经验库 · 10 问经历丰富访谈（共 {len(questions)} 题，直接回车可跳过） ===\n')
    results = []
    for idx, q in enumerate(questions, start=1):
        print(f'[{idx}/{len(questions)}] 【{q.get("topic", "")}】{q["question"]}')
        ans = input('你的回答 > ').strip()
        results.append({**q, 'answer': ans})
        print()
    return results


def main():
    parser = argparse.ArgumentParser(description='Ask 10 structured questions to enrich fact-bank.md.')
    parser.add_argument('--fact-bank', required=True, type=Path, help='Path to fact-bank.md')
    parser.add_argument('--target-role', type=str, default='', help='Optional target role or JD summary')
    parser.add_argument('--use-llm', action='store_true', help='Use OpenAI-compatible API to tailor questions and merge answers')
    parser.add_argument('--export-questions', type=Path, default=None, help='Export 10 questions JSON without interactive input')
    parser.add_argument('--answers', type=Path, default=None, help='JSON file with answered questions to merge non-interactively')
    parser.add_argument('--out', type=Path, default=None, help='Output Markdown path (defaults to overwriting --fact-bank)')
    parser.add_argument('--model', type=str, default=None)
    parser.add_argument('--base-url', type=str, default=None)
    parser.add_argument('--api-key', type=str, default=None)
    args = parser.parse_args()

    fact_text = args.fact_bank.read_text(encoding='utf-8') if args.fact_bank.exists() else ''
    llm_fn = None
    if args.use_llm:
        cfg = LLMConfig.from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)
        llm_fn = lambda msgs, rf: chat_completion(msgs, cfg, response_format=rf)

    if args.answers:
        qa_pairs = json.loads(args.answers.read_text(encoding='utf-8'))
        if isinstance(qa_pairs, dict) and 'questions' in qa_pairs:
            qa_pairs = qa_pairs['questions']
    else:
        questions = generate_questions(fact_text, target_role=args.target_role, llm_call=llm_fn)
        if args.export_questions:
            args.export_questions.parent.mkdir(parents=True, exist_ok=True)
            args.export_questions.write_text(
                json.dumps({'questions': questions}, ensure_ascii=False, indent=2), encoding='utf-8'
            )
            print(json.dumps({'exported_questions': str(args.export_questions), 'count': len(questions)}, ensure_ascii=False))
            return
        qa_pairs = run_interactive_interview(questions)

    enriched = enrich_fact_bank(fact_text, qa_pairs, llm_call=llm_fn)
    out_path = args.out or args.fact_bank
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(enriched, encoding='utf-8')

    qa_log_path = out_path.parent / 'interview-qa.json'
    qa_log_path.write_text(json.dumps(qa_pairs, ensure_ascii=False, indent=2), encoding='utf-8')
    answered_count = sum(1 for x in qa_pairs if (x.get('answer') or '').strip())
    print(json.dumps({
        'fact_bank': str(out_path),
        'qa_log': str(qa_log_path),
        'answered_count': answered_count,
        'total_questions': len(qa_pairs),
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
