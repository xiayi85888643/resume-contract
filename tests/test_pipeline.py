"""Automated tests for chronological fact merge, self-healing QA loop, secondary revision, and 3-stage workflow."""
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / 'src' / 'profiler'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'matcher'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'intel'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'workflow'))

from extract_facts import deterministic_merge  # noqa: E402
from interview import enrich_fact_bank, generate_questions  # noqa: E402
from tailor import revise_and_heal, tailor_and_heal  # noqa: E402
from jd_parser import heuristic_parse_jd_meta, windows_native_ocr  # noqa: E402
import session_store  # noqa: E402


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


def test_secondary_revision_and_3_stage_gated_funnel():
    demo_dir = REPO_ROOT / 'examples' / 'demo-supply-chain-ops'
    valid_md = (demo_dir / 'resume.md').read_text(encoding='utf-8')

    sample_jd = (
        '岗位：供应链计划与产销协同经理\n'
        '公司：追觅科技\n'
        '地点：苏州\n'
        '职责：\n'
        '1. 负责核心产品线月度 S&OP 滚动需求评审与安全库存策略优化；\n'
        '2. 搭建 SQL / Power BI 齐套预警看板推进跨部门降本增效。\n'
    )
    meta = heuristic_parse_jd_meta(sample_jd)
    assert meta['company'] == '追觅科技'
    assert '供应链计划' in meta['role']
    assert meta['city'] == '苏州'

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_apps = Path(tmpdir) / 'applications'
        with mock.patch.object(session_store, 'APPLICATIONS_ROOT', tmp_apps):
            # Stage 0: Create application -> MUST NOT run Stage 1 intel or Stage 2 kit yet!
            app0 = session_store.create_application_stage0(
                jd_text=sample_jd,
                profile_id='demo-supply-chain-ops',
                llm_config=None,
                use_auto_llm=False,
            )
            assert app0['stage'] == 'resume_ready'
            assert app0['qa']['passed'] is True
            assert app0['intel'] is None, 'Stage 1 intel must NOT run automatically during Stage 0!'
            assert app0['emergency_kit'] is None, 'Stage 2 kit must NOT run automatically during Stage 0!'
            assert app0['current_version'] == 1

            # Stage 0 Secondary Revision WITHOUT any API key using plain-Chinese instruction!
            app_rev = session_store.revise_application_stage0(
                app_id=app0['id'],
                instruction='把意向地改成上海；突出看板搭建',
                auto_heal=False,
                llm_config=None,
                use_auto_llm=False,
            )
            assert app_rev['current_version'] == 2
            assert app_rev['qa']['passed'] is True
            assert '上海' in app_rev['resume_markdown']
            assert app_rev['stage'] == 'resume_ready'
            assert app_rev['intel'] is None

            # Stage 1: Triggered explicitly when user decides to pursue / enter interview talks
            fake_evidence = {
                'opencli_detected': True,
                'chrome_bridge_connected': True,
                'channels_used': ['opencli:36kr', 'opencli:xiaohongshu', 'opencli:duckduckgo'],
                'raw_company_items': [
                    {'title': '追觅科技清洁电器全球出货持续增长', 'snippet': '扫地机与洗地机多品类扩张', 'url': 'https://36kr.com/p/1', 'source': 'opencli:36kr'}
                ],
                'raw_jd_items': [
                    {'title': '追觅科技 - 高级S&OP供应链计划专员', 'snippet': '额外强调海外仓备货协同与周度滚动预测准确率考核', 'url': 'https://example.com/jd2', 'source': 'opencli:duckduckgo'}
                ],
                'raw_review_items': [
                    {'title': '追觅供应链一面二面面经分享', 'snippet': '业务主管问得非常细，重点追问库存周转天数怎么算的以及S&OP冲突怎么拍板', 'url': 'https://xiaohongshu.com/explore/1', 'source': 'opencli:xiaohongshu'}
                ],
            }
            app1 = session_store.trigger_application_stage1_intel(
                app_id=app0['id'],
                llm_config=None,
                evidence_override=fake_evidence,
                use_auto_llm=False,
            )
            assert app1['stage'] == 'intel_ready'
            assert app1['intel'] is not None
            assert app1['intel']['interview_reviews']['has_public_reviews'] is True
            assert app1['intel']['variant_jds']['has_more_jds'] is True
            assert app1['emergency_kit'] is None, 'Stage 2 emergency kit must wait until interview intent!'

            # Stage 2: Triggered explicitly when user receives interview intent
            app2 = session_store.trigger_application_stage2_kit(
                app_id=app0['id'],
                llm_config=None,
                use_auto_llm=False,
            )
            assert app2['stage'] == 'kit_ready'
            assert app2['emergency_kit'] is not None
            kit = app2['emergency_kit']
            assert kit['opening_and_motivation']['elevator_pitch_60s']
            assert len(kit['round_by_round_playbook']) >= 2
            assert len(kit['resume_deep_dive_defense']['item_by_item_defense']) >= 3
            assert '精通' in kit['resume_deep_dive_defense']['banned_terms_redlines']
            assert len(kit['pre_interview_checklist']) >= 3
            assert len(kit['questions_to_ask_interviewer']['to_hiring_manager']) >= 2

            # Also verify OCR works on the rendered PNG resume image (Windows native OCR check)
            png_path = tmp_apps / app0['id'] / 'qa' / 'render-1.png'
            ocr_out = windows_native_ocr(png_path)
            if ocr_out:
                assert '陈思远' in ocr_out or '供应链' in ocr_out
                print('[PASS] windows_native_ocr verified on rendered PNG')

    print('[PASS] test_secondary_revision_and_3_stage_gated_funnel')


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
    test_secondary_revision_and_3_stage_gated_funnel()
    test_10_question_interview_enriches_fact_bank()
