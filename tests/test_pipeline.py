"""Automated tests for chronological fact merge (latest overrides older) and self-healing QA loop."""
import json
import sys
import tempfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / 'src' / 'profiler'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'matcher'))

from extract_facts import deterministic_merge  # noqa: E402
from interview import generate_questions, enrich_fact_bank  # noqa: E402
from tailor import tailor_and_heal  # noqa: E402


def test_latest_overrides_older_merge():
    older = {'name': 'resume-2025-06.md', 'text': '累计招募 1,200+ 合作伙伴，引导营收 3,200 万，ROI 45:1。'}
    newer = {'name': 'resume-2026-11.md', 'text': '累计招募 3,800+ 合作伙伴，引导营收 6,400 万，ROI 72:1。'}
    md, report = deterministic_merge([older, newer])
    assert report['authoritative_latest'] == 'resume-2026-11.md'
    assert '3,800+' in md
    superseded = {x['token'] for x in report['superseded_tokens']}
    assert '1,200+' in superseded
    assert '45:1' in superseded
    print('[PASS] test_latest_overrides_older_merge')


def test_self_healing_loop_repairs_qa_failures():
    demo_dir = REPO_ROOT / 'examples' / 'demo-supply-chain-ops'
    valid_md = (demo_dir / 'resume.md').read_text(encoding='utf-8')
    # Deliberately inject a banned term ("精通") and a short orphan line ("复盘。") on attempt 0
    broken_md = valid_md.replace(
        '熟练运用 **SAP（MM/PP）、SQL',
        '精通 **SAP（MM/PP）、SQL',
    ).replace(
        '呆滞料预警治理、承运商准点考核、供应商交付绩效管理与异常复盘。',
        '复盘。',
    )

    calls = []

    def stub_llm(messages: list[dict], response_format: dict | None) -> str:
        calls.append(messages)
        if len(calls) == 1:
            return json.dumps({
                'jd_evidence_mapping': [{'jd_requirement': 'S&OP', 'matched_evidence': '产销协同', 'metric_or_deliverable': '9pp'}],
                'resume_markdown': broken_md,
            }, ensure_ascii=False)
        # Verify the repair prompt received exact QA failures from verify_pdf.py
        user_msg = messages[-1]['content']
        assert 'Hit banned term: 精通' in user_msg, f'Expected banned term error in prompt: {user_msg}'
        assert 'short_body_lines_below_threshold' in user_msg
        return json.dumps({
            'changes_summary': 'Replaced banned term and expanded short tail line.',
            'resume_markdown': valid_md,
        }, ensure_ascii=False)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        fact_bank = tmp / 'fact-bank.md'
        fact_bank.write_text(valid_md, encoding='utf-8')
        out_pdf = tmp / 'healed.pdf'

        result = tailor_and_heal(
            fact_bank_path=fact_bank,
            jd_text='Seeking Supply Chain Planner for manufacturing S&OP and inventory optimization.',
            style_path=REPO_ROOT / 'templates' / 'strict-bw-single-page' / 'style-contract.yaml',
            rules_path=demo_dir / 'rules.yaml',
            out_pdf=out_pdf,
            llm_call=stub_llm,
            max_retries=2,
        )
        assert result['passed'] is True
        assert len(result['attempts']) == 2
        assert len(result['attempts'][0]['errors']) >= 2
        assert result['attempts'][1]['errors'] == []
        assert out_pdf.exists()
        print('[PASS] test_self_healing_loop_repairs_qa_failures')


def test_10_question_interview_enriches_fact_bank():
    base_fact = '# 事实库\n- 参与工厂仓储改善项目。\n'
    qs = generate_questions(base_fact, target_role='供应链计划')
    assert len(qs) == 10
    qa_pairs = [
        {**qs[0], 'answer': '主导华东两座工厂 S&OP 滚动评审，主计划达成率提升 9 个百分点。'},
        {**qs[1], 'answer': 'SKU 周转天数由 54 天降至 41 天（统计口径：24 个月出货均值）。'},
        *[{**q, 'answer': ''} for q in qs[2:]],
    ]
    enriched = enrich_fact_bank(base_fact, qa_pairs)
    assert '补充经历细节（10 问访谈确认）' in enriched
    assert '54 天降至 41 天' in enriched
    assert '主计划达成率提升 9 个百分点' in enriched
    print('[PASS] test_10_question_interview_enriches_fact_bank')


if __name__ == '__main__':
    test_latest_overrides_older_merge()
    test_self_healing_loop_repairs_qa_failures()
    test_10_question_interview_enriches_fact_bank()
