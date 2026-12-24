/* Beginner-friendly frontend controller for 一岗一简历 · 求职小助手 */
const state = {
  profiles: [],
  applications: [],
  currentApp: null,
  activeTab: 0,
  uploadedImageDataUrl: null,
  uploadedImageMime: 'image/png',
};

const DEMO_JD = `岗位：供应链计划与产销协同经理
公司：追觅科技
地点：苏州 / 上海

岗位职责：
1. 负责核心清洁电器产品线的月度产销协同计划评审，拉通销售预测、采购物料与工厂排产计划，降低旺季大促缺货率；
2. 搭建并持续优化多级仓库安全库存策略与分级补货机制，加快成品库存周转并做好呆滞物料预警；
3. 联动区域仓与干线物流承运商优化装车路线与准点考核，持续降低单吨运输成本与货损率；
4. 使用 SAP、SQL 与数据看板整理周度经营数据，提升团队开会复盘与决策效率。

任职要求：
1. 工业工程、机械制造、物流管理相关专业本科及以上学历，1-3 年制造业或消费品供应链计划经验；
2. 熟悉 SAP、SQL、Power BI 或 Excel 数据分析，能把复杂数据做成清晰好懂的业务看板；
3. 跨部门沟通推进能力强，做事踏实有条理。`;

function $(id) {
  return document.getElementById(id);
}

function showLoading(title, desc) {
  $('loadingTitle').textContent = title || '正在帮你处理…';
  $('loadingDesc').textContent = desc || '马上就好，请稍等几秒钟';
  $('loadingOverlay').classList.remove('hidden');
}

function hideLoading() {
  $('loadingOverlay').classList.add('hidden');
}

let toastTimer = null;
function showToast(msg) {
  const bar = $('toastBar');
  bar.textContent = msg;
  bar.classList.remove('hidden');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => bar.classList.add('hidden'), 3600);
}

async function apiFetch(url, options = {}) {
  const opts = { ...options };
  if (opts.body && typeof opts.body === 'object') {
    opts.headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(url, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || '操作没成功，请稍后再试一下');
  }
  return data;
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('读取文件失败'));
    reader.readAsDataURL(file);
  });
}

function stageBadgeLabel(stage) {
  if (stage === 'kit_ready') return '急救包已备好';
  if (stage === 'intel_ready') return '已查公司面评';
  return '简历已做好';
}

function escapeHtml(s) {
  return String(s || '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function translateQaErrorsToHuman(qa) {
  const rawList = [...(qa.errors || [])];
  const tips = [];
  for (const err of rawList) {
    if (err.includes('overflowPx') || err.includes('Expected at most')) {
      tips.push('内容稍微超出一页纸了，建议在下面输入“帮我精简两句话”或者删掉一两句次要描述。');
    } else if (err.includes('body line(s) <')) {
      tips.push('有几行结尾只剩两三个字显得有点空，可以让小助手帮你润色顺平，或者稍微加几个字、删几个字。');
    } else if (err.includes('Hit banned term:')) {
      const term = err.split('Hit banned term:')[1] || '';
      tips.push(`简历里出现了容易被面试官挑刺或已作废的词（${term.trim()}），建议换个实在的说法。`);
    } else if (err.includes('Label')) {
      tips.push('每条经历开头的小标题建议保持在 4~6 个字以内、以中文冒号结尾，版面最整齐。');
    }
  }
  for (const sl of qa.short_body_lines || []) {
    tips.push(`这一行末尾字数偏少：「${sl.text}」，稍微增减几个字就能排得更饱满。`);
  }
  return [...new Set(tips)];
}

function renderSidebar() {
  const sel = $('profileSelect');
  const prevVal = sel.value;
  sel.innerHTML = '';
  for (const p of state.profiles) {
    const opt = document.createElement('option');
    opt.value = p.id;
    opt.textContent = p.name;
    sel.appendChild(opt);
  }
  if (prevVal && state.profiles.some(p => p.id === prevVal)) {
    sel.value = prevVal;
  }

  $('appCountBadge').textContent = String(state.applications.length);
  const listEl = $('appList');
  listEl.innerHTML = '';
  if (state.applications.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'muted-sm';
    empty.style.padding = '12px 6px';
    empty.textContent = '还没有记录，在右边放张岗位截图或粘贴岗位文字就能生成第一份简历啦。';
    listEl.appendChild(empty);
    return;
  }

  for (const app of state.applications) {
    const card = document.createElement('div');
    card.className = 'app-item' + (state.currentApp && state.currentApp.id === app.id ? ' active' : '');
    card.innerHTML = `
      <div class="app-item-top">
        <div class="app-item-title">${escapeHtml(app.company)} · ${escapeHtml(app.role)}</div>
        <span class="stage-badge stage-${app.stage}">${stageBadgeLabel(app.stage)}</span>
      </div>
      <div class="app-item-meta">
        <span>第 ${app.current_version} 版 ${app.qa_passed ? '· 版面整齐' : '· 可微调'}</span>
        <span>${(app.updated_at || '').slice(5, 16).replace('T', ' ')}</span>
      </div>
    `;
    card.addEventListener('click', () => openApplication(app.id));
    listEl.appendChild(card);
  }
}

async function refreshStatus() {
  const data = await apiFetch('/api/status');
  state.profiles = data.profiles || [];
  state.applications = data.applications || [];
  renderSidebar();
}

function showComposerView() {
  state.currentApp = null;
  $('viewWorkspace').classList.add('hidden');
  $('viewComposer').classList.remove('hidden');
  renderSidebar();
}

function switchTab(tabIdx) {
  state.activeTab = tabIdx;
  for (const idx of [0, 1, 2]) {
    $(`stepBtn${idx}`).classList.toggle('active', idx === tabIdx);
    $(`tabPanel${idx}`).classList.toggle('hidden', idx !== tabIdx);
  }
}

async function openApplication(appId, targetTab = null, silent = false) {
  if (!silent) showLoading('正在打开你的岗位简历…', '');
  try {
    const app = await apiFetch(`/api/applications/${encodeURIComponent(appId)}`);
    state.currentApp = app;
    $('viewComposer').classList.add('hidden');
    $('viewWorkspace').classList.remove('hidden');
    renderWorkspace(app);
    if (targetTab !== null) {
      switchTab(targetTab);
    } else if (!silent) {
      switchTab(0);
    }
    renderSidebar();
  } catch (err) {
    if (!silent) showToast(err.message);
  } finally {
    if (!silent) hideLoading();
  }
}

function renderWorkspace(app) {
  $('wsTitle').textContent = `${app.company} · ${app.role}`;
  $('wsVersionBadge').textContent = `第 ${app.current_version} 版`;
  $('wsMetaLine').textContent = `${app.city ? '工作城市：' + app.city + ' ｜ ' : ''}简历底稿：${app.profile_name || '我的简历底稿'} ｜ 最近更新：${(app.updated_at || '').replace('T', ' ')}`;

  const hasIntel = Boolean(app.intel);
  const hasKit = Boolean(app.emergency_kit);

  $('stepBtn0').classList.add('unlocked');
  $('stepSub0').textContent = app.qa && app.qa.passed ? `第 ${app.current_version} 版 · 版面已调好` : `第 ${app.current_version} 版 · 可顺手微调`;

  $('stepBtn1').classList.toggle('unlocked', hasIntel);
  $('stepSub1').textContent = hasIntel ? '✅ 公司情况与面评已查好' : '等你想去面试时再点开';

  $('stepBtn2').classList.toggle('unlocked', hasKit);
  $('stepSub2').textContent = hasKit ? '✅ 面试急救包已备好' : '拿到面试机会后再点开';

  // --- STEP 1: Resume + Plain Layout Check + Easy Revision ---
  const qa = app.qa || {};
  const passed = Boolean(qa.passed);
  const passBadge = $('qaPassBadge');
  if (passed) {
    passBadge.textContent = '✅ 版面很漂亮，可以直接下载去投';
    passBadge.className = 'status-pill status-ok';
    $('qaHumanSummary').textContent = '刚好一页 A4 纸 · 每行字数匀称没有难看的短尾巴 · 纯净黑白排版，HR 打开绝不乱码';
    $('qaErrorList').classList.add('hidden');
  } else {
    passBadge.textContent = '💡 版面还有小地方可以顺手调得更好看';
    passBadge.className = 'status-pill status-warn';
    $('qaHumanSummary').textContent = '简历已经生成好了，不过下面这处细节微调一下视觉效果会更完美：';
    const humanTips = translateQaErrorsToHuman(qa);
    const errBox = $('qaErrorList');
    errBox.innerHTML = humanTips.map(e => `<div>• ${escapeHtml(e)}</div>`).join('');
    errBox.classList.toggle('hidden', humanTips.length === 0);
  }

  // Only overwrite manual editor if user isn't actively typing inside it
  if (document.activeElement !== $('revMarkdownEditor')) {
    $('revMarkdownEditor').value = app.resume_markdown || '';
  }
  $('a4PreviewImg').src = `${app.urls.render_png}&t=${encodeURIComponent(app.updated_at || Date.now())}`;
  $('linkDownloadPdf').href = `${app.urls.pdf}&download=1`;
  $('rawJdPre').textContent = app.jd_text || '';

  // Match Highlights
  const mapEl = $('jdMappingList');
  mapEl.innerHTML = '';
  for (const m of app.jd_evidence_mapping || []) {
    const div = document.createElement('div');
    div.className = 'mapping-item';
    div.innerHTML = `
      <div class="mapping-req">🎯 岗位看重：${escapeHtml(m.jd_requirement)}</div>
      <div class="mapping-ev">帮你挑出的经历：${escapeHtml(m.matched_evidence)} ${m.metric_or_deliverable ? '（<strong>' + escapeHtml(m.metric_or_deliverable) + '</strong>）' : ''}</div>
    `;
    mapEl.appendChild(div);
  }

  // Version history
  const verEl = $('versionHistoryList');
  verEl.innerHTML = '';
  for (const v of [...(app.versions || [])].reverse()) {
    const row = document.createElement('div');
    row.className = 'version-row';
    row.innerHTML = `
      <span><strong>第 ${v.version} 版</strong> · ${escapeHtml(v.summary || '生成简历')}</span>
      <span>${(v.created_at || '').slice(11, 16)}</span>
    `;
    verEl.appendChild(row);
  }

  // --- STEP 2: Company & Interview Reviews ---
  $('stage1LockedBox').classList.toggle('hidden', hasIntel);
  $('stage1ContentBox').classList.toggle('hidden', !hasIntel);
  if (hasIntel) {
    renderStage1Intel(app);
  }

  // --- STEP 3: First Interview Emergency Kit ---
  $('stage2LockedBox').classList.toggle('hidden', hasKit);
  $('stage2ContentBox').classList.toggle('hidden', !hasKit);
  if (hasKit) {
    renderStage2Kit(app);
  }
}

function renderSourceItems(container, items) {
  container.innerHTML = '';
  if (!items || items.length === 0) {
    container.innerHTML = '<div class="muted-sm">暂时没有更多外部链接</div>';
    return;
  }
  for (const it of items) {
    const div = document.createElement('div');
    div.className = 'source-item';
    const srcLabel = escapeHtml(it.source || '参考网页');
    const titleHtml = it.url
      ? `<a href="${escapeHtml(it.url)}" target="_blank" rel="noopener noreferrer">【${srcLabel}】${escapeHtml(it.title)} ↗</a>`
      : `<strong>【${srcLabel}】${escapeHtml(it.title)}</strong>`;
    div.innerHTML = `${titleHtml}<div class="source-snip">${escapeHtml((it.snippet || '').slice(0, 150))}</div>`;
    container.appendChild(div);
  }
}

function renderStage1Intel(app) {
  const intel = app.intel;
  const cb = intel.company_business || {};
  const vj = intel.variant_jds || {};
  const ir = intel.interview_reviews || {};

  $('linkDownloadIntelMd').href = `${app.urls.intel_md}?download=1`;

  const chBox = $('intelChannelBadges');
  chBox.innerHTML = '';
  const chs = intel.channels_used && intel.channels_used.length ? intel.channels_used : ['公开网络'];
  for (const c of chs) {
    const sp = document.createElement('span');
    sp.className = 'tag';
    sp.textContent = `已查：${c}`;
    chBox.appendChild(sp);
  }

  $('jdVariantCountBadge').textContent = `找到 ${vj.found_count || 0} 条相关招聘`;
  $('vjSummary').textContent = vj.comparison_summary || '';
  $('vjExtraReqs').innerHTML = (vj.extra_requirements || []).map(x => `<li>${escapeHtml(x)}</li>`).join('');
  $('vjPatchText').textContent = vj.resume_patch_suggestion || '你目前的简历已经覆盖得很全面啦。';
  renderSourceItems($('vjSources'), vj.discovered_posts || []);

  $('cbSummary').textContent = cb.summary || '';
  $('cbProducts').innerHTML = (cb.core_products_and_focus || [])
    .map(p => `<span class="tag">${escapeHtml(p)}</span>`)
    .join('');
  $('cbJudgment').textContent = cb.business_stage_judgment || '';
  renderSourceItems($('cbSources'), cb.recent_signals || []);

  const irBadge = $('irStatusBadge');
  if (ir.has_public_reviews) {
    irBadge.textContent = `搜到了 ${ir.review_count || 1} 条网友面经`;
    irBadge.className = 'status-pill status-ok';
  } else {
    irBadge.textContent = '暂无网友原题 · 已按同类岗位整理常问题';
    irBadge.className = 'status-pill status-neutral';
  }
  $('irCredibilityBanner').textContent = ir.credibility_note || '';
  $('irRounds').textContent = ir.estimated_rounds || '';
  $('irStyle').textContent = ir.interview_style || '';
  $('irPitfalls').innerHTML = (ir.pitfalls_to_avoid || []).map(x => `<li>${escapeHtml(x)}</li>`).join('');
  $('irQuestions').innerHTML = (ir.high_freq_questions || []).map(x => `<li>${escapeHtml(x)}</li>`).join('');
  renderSourceItems($('irSources'), ir.review_sources || []);
}

function renderStage2Kit(app) {
  const kit = app.emergency_kit;
  const om = kit.opening_and_motivation || {};
  const defense = kit.resume_deep_dive_defense || {};
  const askBack = kit.questions_to_ask_interviewer || {};

  $('kitGeneratedAt').textContent = `整理时间：${(kit.generated_at || '').replace('T', ' ')}`;
  $('linkDownloadKitMd').href = `${app.urls.kit_md}?download=1`;

  $('kitPitch60s').textContent = om.elevator_pitch_60s || '';
  $('kitWhyCompany').textContent = om.why_this_company || '';
  $('kitWhyNow').textContent = om.why_looking_now || '';
  $('kitSalaryScript').textContent = om.salary_expectation_script || '';

  const roundsEl = $('kitRoundsContainer');
  roundsEl.innerHTML = '';
  for (const r of kit.round_by_round_playbook || []) {
    const block = document.createElement('div');
    block.className = 'round-block';
    const cardsHtml = (r.qa_cards || [])
      .map(
        (c, i) => `
      <div class="qa-card-item">
        <div class="qa-q">问题 ${i + 1}：${escapeHtml(c.question)}</div>
        <div class="qa-story">📌 用哪段经历答：${escapeHtml(c.matched_story)}</div>
        <div class="qa-a">${escapeHtml(c.star_script)}</div>
      </div>`
      )
      .join('');
    block.innerHTML = `
      <div class="round-head">
        <h4>${escapeHtml(r.round)}</h4>
        <span class="tag">${escapeHtml(r.focus || '')}</span>
      </div>
      ${cardsHtml}
    `;
    roundsEl.appendChild(block);
  }

  $('kitRedlineBanner').textContent = `⚠️ ${defense.redline_warning || '面试聊天时数字和细节请和发给对方的这份简历保持一致，别顺嘴说出旧版简历里的作废数字。'}`;
  const defEl = $('kitDefenseList');
  defEl.innerHTML = '';
  for (const item of defense.item_by_item_defense || []) {
    const d = document.createElement('div');
    d.className = 'defense-card';
    d.innerHTML = `
      <h4>🔍 ${escapeHtml(item.bullet_title)}</h4>
      <div class="defense-row"><strong>你简历上写的：</strong>${escapeHtml(item.resume_claim)}</div>
      <div class="defense-row"><strong>对方可能追问：</strong>${escapeHtml(item.likely_challenge)}</div>
      <div class="defense-row"><strong>怎么稳妥回答：</strong>${escapeHtml(item.defense_talking_points)}</div>
    `;
    defEl.appendChild(d);
  }

  const storageKey = `kit_chk_${app.id}`;
  const savedChecks = JSON.parse(localStorage.getItem(storageKey) || '{}');
  const chkEl = $('kitChecklist');
  chkEl.innerHTML = '';
  (kit.pre_interview_checklist || []).forEach((txt, idx) => {
    const label = document.createElement('label');
    label.className = 'check-item' + (savedChecks[idx] ? ' done' : '');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = Boolean(savedChecks[idx]);
    cb.addEventListener('change', () => {
      savedChecks[idx] = cb.checked;
      localStorage.setItem(storageKey, JSON.stringify(savedChecks));
      label.classList.toggle('done', cb.checked);
    });
    const span = document.createElement('span');
    span.textContent = txt;
    label.appendChild(cb);
    label.appendChild(span);
    chkEl.appendChild(label);
  });

  $('kitAskHr').innerHTML = (askBack.to_hr || []).map(q => `<li>${escapeHtml(q)}</li>`).join('');
  $('kitAskHm').innerHTML = (askBack.to_hiring_manager || []).map(q => `<li>${escapeHtml(q)}</li>`).join('');
}

// --- Screenshot Upload / Paste ---
async function handleJdImageFile(file) {
  if (!file || !file.type.startsWith('image/')) {
    showToast('请放一张图片格式的截图（比如 PNG 或 JPG）');
    return;
  }
  const dataUrl = await readFileAsDataUrl(file);
  state.uploadedImageDataUrl = dataUrl;
  state.uploadedImageMime = file.type;
  $('jdPreviewImg').src = dataUrl;
  $('dropzoneEmpty').classList.add('hidden');
  $('dropzonePreview').classList.remove('hidden');
  await runImageOcr();
}

async function runImageOcr() {
  if (!state.uploadedImageDataUrl) return;
  showLoading('正在读取截图里的岗位要求…', '读完会自动帮你填到右边的输入框里');
  try {
    const res = await apiFetch('/api/jd/ocr', {
      method: 'POST',
      body: {
        image_base64: state.uploadedImageDataUrl,
        mime_type: state.uploadedImageMime,
      },
    });
    $('inputJdText').value = res.jd_text || '';
    if (res.company && !$('inputCompany').value.trim()) $('inputCompany').value = res.company;
    if (res.role && !$('inputRole').value.trim()) $('inputRole').value = res.role;
    $('ocrMethodBadge').classList.remove('hidden');
    showToast('截图文字已帮你提取好啦，点右下角按钮就能生成简历！');
  } catch (err) {
    showToast(err.message);
  } finally {
    hideLoading();
  }
}

// --- Live Co-Pilot Sync (auto-detects updates made via WorkBuddy / local AI assistant!) ---
function startLiveSyncLoop() {
  setInterval(async () => {
    if (!$('loadingOverlay').classList.contains('hidden')) return;
    try {
      const data = await apiFetch('/api/applications');
      const newApps = data.applications || [];
      const changedList = JSON.stringify(newApps) !== JSON.stringify(state.applications);
      if (changedList) {
        state.applications = newApps;
        renderSidebar();
        if (state.currentApp) {
          const match = newApps.find(a => a.id === state.currentApp.id);
          if (match && match.updated_at !== state.currentApp.updated_at) {
            await openApplication(state.currentApp.id, state.activeTab, true);
            showToast('已同步你刚刚更新的最新内容');
          }
        }
      }
    } catch {
      // Quietly ignore transient background poll errors
    }
  }, 4500);
}

// --- Event Wiring ---
function bindEvents() {
  $('btnNewApp').addEventListener('click', showComposerView);

  $('btnFillDemoJd').addEventListener('click', () => {
    $('inputCompany').value = '追觅科技';
    $('inputRole').value = '供应链计划与产销协同经理';
    $('inputJdText').value = DEMO_JD;
    showToast('已帮你填好示例岗位，直接点右下角「帮我生成这份简历」试试看！');
  });

  const dz = $('jdDropzone');
  dz.addEventListener('click', e => {
    if (e.target.closest('button')) return;
    $('jdImageInput').click();
  });
  $('jdImageInput').addEventListener('change', e => {
    if (e.target.files && e.target.files[0]) handleJdImageFile(e.target.files[0]);
  });
  dz.addEventListener('dragover', e => {
    e.preventDefault();
    dz.classList.add('dragover');
  });
  dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
  dz.addEventListener('drop', e => {
    e.preventDefault();
    dz.classList.remove('dragover');
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleJdImageFile(e.dataTransfer.files[0]);
    }
  });
  document.addEventListener('paste', e => {
    if ($('viewComposer').classList.contains('hidden')) return;
    const items = (e.clipboardData && e.clipboardData.items) || [];
    for (const item of items) {
      if (item.type.startsWith('image/')) {
        e.preventDefault();
        handleJdImageFile(item.getAsFile());
        break;
      }
    }
  });

  $('btnRunOcr').addEventListener('click', runImageOcr);
  $('btnClearImage').addEventListener('click', () => {
    state.uploadedImageDataUrl = null;
    $('jdImageInput').value = '';
    $('dropzonePreview').classList.add('hidden');
    $('dropzoneEmpty').classList.remove('hidden');
    $('ocrMethodBadge').classList.add('hidden');
  });

  // Step 1: Generate Tailored Resume
  $('btnSubmitStage0').addEventListener('click', async () => {
    const jdText = $('inputJdText').value.trim();
    if (!jdText && !state.uploadedImageDataUrl) {
      showToast('请先传一张岗位截图，或者把岗位要求粘贴进来哦');
      return;
    }
    showLoading('正在为你挑选最匹配的经历并排版简历…', '正在生成干净利落的一页 A4 简历，马上就好');
    try {
      const app = await apiFetch('/api/applications', {
        method: 'POST',
        body: {
          profile_id: $('profileSelect').value,
          company: $('inputCompany').value.trim(),
          role: $('inputRole').value.trim(),
          jd_text: jdText,
          image_base64: state.uploadedImageDataUrl,
          mime_type: state.uploadedImageMime,
        },
      });
      await refreshStatus();
      state.currentApp = app;
      $('viewComposer').classList.add('hidden');
      $('viewWorkspace').classList.remove('hidden');
      renderWorkspace(app);
      switchTab(0);
      renderSidebar();
      showToast('简历生成好啦！看看右边预览，满意可以直接下载 PDF');
    } catch (err) {
      showToast(err.message);
    } finally {
      hideLoading();
    }
  });

  for (const idx of [0, 1, 2]) {
    $(`stepBtn${idx}`).addEventListener('click', () => switchTab(idx));
  }

  document.querySelectorAll('.chip').forEach(chip => {
    chip.addEventListener('click', () => {
      const cur = $('revInstruction').value.trim();
      const add = chip.getAttribute('data-prompt');
      $('revInstruction').value = cur ? `${cur}；${add}` : add;
      $('revInstruction').focus();
    });
  });

  // Easy Plain-Language Revision
  $('btnAiRevise').addEventListener('click', async () => {
    if (!state.currentApp) return;
    const inst = $('revInstruction').value.trim();
    if (!inst) {
      showToast('请先写一句你想怎么改，或者点下面的“我想自己动手改几个字”');
      return;
    }
    showLoading('正在按你的想法修改简历…', '改完会自动帮你重新排好一页 A4 版面');
    try {
      const updated = await apiFetch(`/api/applications/${encodeURIComponent(state.currentApp.id)}/revise`, {
        method: 'POST',
        body: { instruction: inst },
      });
      state.currentApp = updated;
      $('revInstruction').value = '';
      await refreshStatus();
      renderWorkspace(updated);
      showToast(`已帮你改好第 ${updated.current_version} 版简历！`);
    } catch (err) {
      showToast(err.message);
    } finally {
      hideLoading();
    }
  });

  // Direct Text Edit
  $('btnSaveMdRevise').addEventListener('click', async () => {
    if (!state.currentApp) return;
    const md = $('revMarkdownEditor').value.trim();
    if (!md) {
      showToast('简历内容不能为空哦');
      return;
    }
    showLoading('正在保存修改并重新生成 PDF…', '');
    try {
      const updated = await apiFetch(`/api/applications/${encodeURIComponent(state.currentApp.id)}/revise`, {
        method: 'POST',
        body: { edited_markdown: md },
      });
      state.currentApp = updated;
      await refreshStatus();
      renderWorkspace(updated);
      showToast(`已保存并生成第 ${updated.current_version} 版 PDF 简历`);
    } catch (err) {
      showToast(err.message);
    } finally {
      hideLoading();
    }
  });

  // Step 2 Trigger: Company Status + Other JDs + Interview Reviews
  async function triggerStage1() {
    if (!state.currentApp) return;
    showLoading(
      `正在帮你查「${state.currentApp.company}」的近期业务和面试评价…`,
      '正在去招聘平台、新闻资讯与社交社区收集资料，大约需要 15~30 秒'
    );
    try {
      const updated = await apiFetch(`/api/applications/${encodeURIComponent(state.currentApp.id)}/stage1-intel`, {
        method: 'POST',
        body: {},
      });
      state.currentApp = updated;
      await refreshStatus();
      renderWorkspace(updated);
      switchTab(1);
      showToast('公司近况、同岗其他招聘要求和面试评价都查好啦！');
    } catch (err) {
      showToast(err.message);
    } finally {
      hideLoading();
    }
  }

  $('btnTriggerStage1From0').addEventListener('click', triggerStage1);
  $('btnTriggerStage1Main').addEventListener('click', triggerStage1);
  $('btnRerunStage1').addEventListener('click', triggerStage1);

  $('btnApplyPatchToResume').addEventListener('click', () => {
    if (!state.currentApp || !state.currentApp.intel) return;
    const patch = (state.currentApp.intel.variant_jds || {}).resume_patch_suggestion || '';
    switchTab(0);
    $('revInstruction').value = patch;
    $('revInstruction').focus();
    showToast('已帮你填进修改框，点「按我的想法改一版」就能更新简历');
  });

  // Step 3 Trigger: First Interview Emergency Kit
  async function triggerStage2() {
    if (!state.currentApp) return;
    showLoading(
      '正在为你定制《第一次面试急救包》…',
      '正在结合你刚做好的这份简历和公司情况，整理自我介绍、常问问题和防追问提醒'
    );
    try {
      const updated = await apiFetch(`/api/applications/${encodeURIComponent(state.currentApp.id)}/stage2-kit`, {
        method: 'POST',
        body: {},
      });
      state.currentApp = updated;
      await refreshStatus();
      renderWorkspace(updated);
      switchTab(2);
      showToast('《第一次面试急救包》准备好啦，祝你面试顺利！');
    } catch (err) {
      showToast(err.message);
    } finally {
      hideLoading();
    }
  }

  $('btnTriggerStage2From1').addEventListener('click', triggerStage2);
  $('btnTriggerStage2Main').addEventListener('click', triggerStage2);
  $('btnRerunStage2').addEventListener('click', triggerStage2);

  $('btnCopyPitch').addEventListener('click', async () => {
    const txt = $('kitPitch60s').textContent || '';
    await navigator.clipboard.writeText(txt);
    showToast('已复制 1 分钟自我介绍');
  });
  $('btnCopyKitMd').addEventListener('click', async () => {
    if (!state.currentApp) return;
    await navigator.clipboard.writeText(state.currentApp.emergency_kit_markdown || '');
    showToast('已复制整份《第一次面试急救包》，可以粘贴到微信或备忘录随时看');
  });

  $('btnOpenOnboard').addEventListener('click', () => $('modalOnboard').classList.remove('hidden'));
  $('btnViewRawJd').addEventListener('click', () => $('modalRawJd').classList.remove('hidden'));

  document.querySelectorAll('[data-close]').forEach(btn => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-close');
      $(id).classList.add('hidden');
    });
  });

  $('btnRunOnboard').addEventListener('click', async () => {
    const files = $('onboardFilesInput').files;
    if (!files || files.length === 0) {
      showToast('请先选一下你电脑里的旧简历文件哦');
      return;
    }
    showLoading('正在读取你的旧简历并整理成个人简历底稿…', '会自动记住你的经历和排版风格，稍等几秒钟');
    try {
      const payloadFiles = [];
      for (const f of files) {
        const b64 = await readFileAsDataUrl(f);
        payloadFiles.push({ name: f.name, data_base64: b64 });
      }
      const res = await apiFetch('/api/profiles/onboard', {
        method: 'POST',
        body: { files: payloadFiles },
      });
      $('modalOnboard').classList.add('hidden');
      await refreshStatus();
      $('profileSelect').value = res.result.profile_id;
      showToast(`太好了！已导入 ${res.result.uploaded_count} 份旧简历，现在可以开始投新岗位啦`);
    } catch (err) {
      showToast(err.message);
    } finally {
      hideLoading();
    }
  });
}

(async function init() {
  bindEvents();
  await refreshStatus().catch(err => showToast(err.message));
  startLiveSyncLoop();
})();
