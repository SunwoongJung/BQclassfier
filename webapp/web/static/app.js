const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const num = (v, d = 2) => (v === null || v === undefined ? "—" : Number(v).toFixed(d));
const int = (v) => (v === null || v === undefined ? "—" : Number(v).toLocaleString());

let poll = null;
let currentRun = null;
let chunks = [];

async function api(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || res.statusText);
  return body;
}

function banner(id, kind, text) {
  const el = $(id);
  el.className = `banner ${kind}`;
  el.textContent = text;
}

function stamp() {
  $("updated").textContent = "최근 갱신 : " + new Date().toLocaleTimeString("ko-KR");
}

/* ---------------------------------------------------------------- 탭 */

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
    document.querySelectorAll(".tab-panel").forEach((p) =>
      p.classList.toggle("hidden", p.id !== `panel-${tab.dataset.tab}`));
    if (tab.dataset.tab === "hier") loadHierarchy();
    if (tab.dataset.tab === "prompt") loadPrompt();
    if (tab.dataset.tab === "schema") loadSchema();
    if (tab.dataset.tab === "result") loadRuns();
    if (tab.dataset.tab === "compare") loadCompareRuns();
  });
});

/* ---------------------------------------------------------------- 계층 */

async function loadHierarchy() {
  const data = await api("/api/hierarchy");
  if (!data.exists) {
    $("hier-table").innerHTML = '<div class="empty">캐시가 없습니다. 재생성을 눌러 만드세요.</div>';
    $("hier-summary").innerHTML = "";
    return;
  }
  $("h-nodes").textContent = int(data.nodes.length);
  $("h-maxlvl").textContent = data.max_level;
  $("h-when").textContent = (data.generated_at || "").slice(0, 16).replace("T", " ");
  $("hier-summary").innerHTML = Object.entries(data.level_counts)
    .map(([lvl, n]) => `<span class="lvbadge">L${esc(lvl)} · ${int(n)}</span>`).join("")
    + `<span class="lvbadge">${esc(data.source_table)}</span>`;
  $("hier-table").innerHTML = `<table><thead><tr>
      <th>레벨</th><th>KEY</th><th>이름</th><th>경로</th><th>종단</th></tr></thead><tbody>
    ${data.nodes.map((n) => `<tr>
      <td class="num">${n.level}</td>
      <td class="mono">${esc(n.key)}</td>
      <td>${esc(n.nm)}</td>
      <td style="color:var(--ink-sub)">${esc(n.name_path)}</td>
      <td>${n.terminal ? "●" : ""}</td></tr>`).join("")}
  </tbody></table>`;
  stamp();
}

$("regen-now").addEventListener("click", async () => {
  $("regen-now").disabled = true;
  try {
    const r = await api("/api/hierarchy/regenerate", { method: "POST" });
    alert(`재생성 완료 — 노드 ${r.node_count}건, 최대 레벨 ${r.max_level}`);
    await loadHierarchy();
  } catch (e) { alert("재생성 실패: " + e.message); }
  $("regen-now").disabled = false;
});

/* ---------------------------------------------------------------- 프롬프트 */

async function loadPrompt() {
  const data = await api("/api/prompt");
  $("prompt-text").value = data.template;
}

$("prompt-save").addEventListener("click", async () => {
  try {
    await api("/api/prompt", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ template: $("prompt-text").value }),
    });
    banner("prompt-banner", "ok", "저장했습니다. 다음 실행부터 적용됩니다.");
  } catch (e) { banner("prompt-banner", "err", e.message); }
});

$("prompt-check").addEventListener("click", async () => {
  const r = await api("/api/prompt/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ template: $("prompt-text").value }),
  });
  banner("prompt-banner", r.valid ? "ok" : "err", r.message);
});

$("prompt-reset").addEventListener("click", async () => {
  const r = await api("/api/prompt/reset", { method: "POST" });
  $("prompt-text").value = r.template;
  banner("prompt-banner", "ok", "기본값으로 되돌렸습니다.");
});

/* ---------------------------------------------------------------- 스키마 */

async function loadSchema() {
  try {
    const data = await api("/api/schema");
    $("schema-path").textContent = data.path;
    $("chunk-sql").textContent = data.chunk_sql;
    $("bq-sql").textContent = data.bq_sql;
    $("schema-json").textContent = JSON.stringify(data.config.sources, null, 2);
  } catch (e) { banner("schema-banner", "err", e.message); }
}

$("schema-test").addEventListener("click", async () => {
  try {
    const r = await api("/api/schema/test", { method: "POST" });
    banner("schema-banner", "ok", `Oracle 연결 정상 — ${r.latency_ms}ms`);
  } catch (e) { banner("schema-banner", "err", e.message); }
});

/* ---------------------------------------------------------------- 실행 */

/* 폼은 저장된 설정의 편집기다. 실행은 저장된 값만 읽으므로
   시작 전에 항상 현재 폼을 저장해 화면과 실제 실행이 어긋나지 않게 한다. */

function formValues() {
  return {
    direction: $("direction").value,
    score_threshold: Number($("threshold").value),
    top_n: Number($("topn").value),
    max_candidates_per_call: Number($("batch").value),
    regenerate_hierarchy: $("regen").checked,
    limit: $("limit").value ? Number($("limit").value) : null,
    chunk_id: $("chunkid").value.trim() || null,
  };
}

function fillForm(s) {
  $("direction").value = s.direction;
  $("threshold").value = s.score_threshold;
  $("topn").value = s.top_n;
  $("batch").value = s.max_candidates_per_call;
  $("regen").checked = Boolean(s.regenerate_hierarchy);
  $("limit").value = s.limit ?? "";
  $("chunkid").value = s.chunk_id ?? "";
}

async function loadSettings() {
  fillForm(await api("/api/settings"));
}

async function saveSettings() {
  await api("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(formValues()),
  });
}

$("save-settings").addEventListener("click", async () => {
  try {
    await saveSettings();
    banner("run-banner", "ok", "설정을 저장했습니다. CLI 실행도 이 값을 사용합니다.");
  } catch (e) { banner("run-banner", "err", e.message); }
});

$("start").addEventListener("click", async () => {
  try {
    await saveSettings();
    await api("/api/run", { method: "POST" });
    banner("run-banner", "info", "실행 중입니다...");
    $("start").disabled = true;
    if (!poll) poll = setInterval(pollStatus, 1200);
  } catch (e) { banner("run-banner", "err", e.message); }
});

async function pollStatus() {
  const s = await api("/api/run/status");
  const sum = s.summary || {};
  $("s-status").textContent = s.running ? "실행 중" : (s.error ? "실패" : "대기");
  $("s-chunks").textContent = int(sum.chunk_cnt || 0);
  $("s-tagged").textContent = int(sum.tagged_cnt || 0);
  $("s-failed").textContent = int((sum.failed_cnt || 0) + (sum.save_failed_cnt || 0));
  $("s-calls").textContent = int(sum.total_llm_call_cnt || 0);

  $("progress").className = "";
  $("progress").innerHTML = `<table><tbody>
    ${[["처리 청크", int(sum.chunk_cnt || 0)],
       ["tagged", int(sum.tagged_cnt || 0)],
       ["untagged", int(sum.untagged_cnt || 0)],
       ["failed", int(sum.failed_cnt || 0)],
       ["pending", int(sum.pending_cnt || 0)],
       ["저장 실패", int(sum.save_failed_cnt || 0)],
       ["LLM 호출", int(sum.total_llm_call_cnt || 0)],
       ["소요(초)", num(sum.total_seconds || 0, 1)]]
      .map(([k, v]) => `<tr><td style="color:var(--ink-sub)">${k}</td><td class="num">${v}</td></tr>`).join("")}
  </tbody></table>`;

  if (!s.running) {
    clearInterval(poll); poll = null;
    $("start").disabled = false;
    if (s.error) banner("run-banner", "err", s.error);
    else if (s.run_id) banner("run-banner", "ok", `완료 — run ${s.run_id}`);
  }
  stamp();
}

/* ---------------------------------------------------------------- 결과 */

async function loadRuns() {
  const rows = await api("/api/runs");
  if (!rows.length) {
    $("chunk-list").innerHTML = '<div class="empty">실행 기록이 없습니다.</div>';
    return;
  }
  $("run-select").innerHTML = rows.map((r) =>
    `<option value="${esc(r.RUN_ID)}">${esc(r.RUN_ID)} · ${esc(r.DIRECTION)} · ${esc(String(r.STARTED_TM || "").slice(0, 19))}</option>`).join("");
  currentRun = rows[0];
  renderRunMeta(rows[0]);
  await loadChunks();
  $("run-select").onchange = async () => {
    currentRun = rows.find((r) => r.RUN_ID === $("run-select").value);
    renderRunMeta(currentRun);
    await loadChunks();
  };
}

function renderRunMeta(r) {
  $("run-meta").innerHTML = `<table><tbody>
    <tr><td style="color:var(--ink-sub)">방향</td><td>${esc(r.DIRECTION)}</td>
        <td style="color:var(--ink-sub)">기준 점수</td><td class="num">${num(r.SCORE_THRESHOLD)}</td>
        <td style="color:var(--ink-sub)">상위 N</td><td class="num">${int(r.TOP_N)}</td></tr>
    <tr><td style="color:var(--ink-sub)">모델</td><td>${esc(r.LLM_MODEL)}</td>
        <td style="color:var(--ink-sub)">계층 노드</td><td class="num">${int(r.HIERARCHY_NODE_CNT)}</td>
        <td style="color:var(--ink-sub)">최대 레벨</td><td class="num">${int(r.HIERARCHY_MAX_LVL)}</td></tr>
    <tr><td style="color:var(--ink-sub)">청크</td><td class="num">${int(r.CHUNK_CNT)}</td>
        <td style="color:var(--ink-sub)">tagged</td><td class="num">${int(r.TAGGED_CNT)}</td>
        <td style="color:var(--ink-sub)">LLM 호출</td><td class="num">${int(r.TOTAL_LLM_CALL_CNT)}</td></tr>
  </tbody></table>
  <details style="margin-top:10px"><summary style="cursor:pointer;font-size:12px;color:var(--ink-sub)">이 실행에 쓰인 프롬프트</summary>
  <pre class="sql" style="margin-top:8px">${esc(r.PROMPT_TEXT || "")}</pre></details>`;
}

async function loadChunks() {
  if (!currentRun) return;
  const status = $("status-filter").value;
  chunks = await api(`/api/runs/${encodeURIComponent(currentRun.RUN_ID)}/chunks${status ? `?status=${status}` : ""}`);
  $("chunk-detail").innerHTML = "";
  if (!chunks.length) {
    $("chunk-list").innerHTML = '<div class="empty">해당 조건의 청크가 없습니다.</div>';
    return;
  }
  $("chunk-list").className = "";
  $("chunk-list").innerHTML = `<table><thead><tr>
      <th>청크</th><th>상태</th><th>최종 BQ</th><th>원문</th>
      <th class="num">호출</th><th class="num">ms</th></tr></thead><tbody>
    ${chunks.map((c) => `<tr class="clickable" data-chunk="${esc(c.CHUNK_ID)}">
      <td class="mono">${esc(c.CHUNK_ID)}</td>
      <td><span class="pill ${String(c.STATUS).toLowerCase()}">${esc(c.STATUS)}</span></td>
      <td class="mono">${esc(c.FINAL_KEYS || "-")}</td>
      <td style="color:var(--ink-sub);max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.TEXT_PREVIEW || "")}</td>
      <td class="num">${int(c.LLM_CALL_CNT)}</td>
      <td class="num">${int(c.ELAPSED_MS)}</td></tr>`).join("")}
  </tbody></table>`;
  document.querySelectorAll("[data-chunk]").forEach((tr) =>
    tr.addEventListener("click", () => showChunk(tr.dataset.chunk)));
  stamp();
}

$("status-filter").addEventListener("change", loadChunks);

async function showChunk(chunkId) {
  const data = await api(`/api/runs/${encodeURIComponent(currentRun.RUN_ID)}/chunks/${encodeURIComponent(chunkId)}`);
  const row = chunks.find((c) => c.CHUNK_ID === chunkId) || {};
  const final = JSON.parse(row.FINAL_JSON || "[]");

  const steps = data.steps.map((s) => `<div class="step">
      <div class="step-head">
        <span class="step-lvl">L${s.LVL}</span>
        <span class="step-meta">step ${s.STEP_NO} · 후보 ${int(s.CANDIDATE_CNT)}</span>
      </div>
      ${(s.candidates || []).map((c) => `<div class="cand ${c.SURVIVED_YN === "Y" ? "" : "out"}">
        <span class="nm">${esc(c.BQDOMAIN_NM)}</span>
        ${c.IS_FINAL_YN === "Y" ? '<span class="pill final">최종</span>' : ""}
        <span class="sc">${num(c.SCORE)}</span></div>`).join("") || '<div class="cand out">반환 없음</div>'}
      <div class="step-meta" style="margin-top:6px">생존 ${int(s.SURVIVED_CNT)} · ${int(s.LATENCY_MS)}ms</div>
    </div>`).join("");

  const rationale = data.steps.flatMap((s) => (s.candidates || [])
    .filter((c) => c.RATIONALE)
    .map((c) => `<tr class="${c.SURVIVED_YN === "Y" ? "" : "dropped"}">
      <td class="num">L${c.LVL}</td>
      <td class="mono">${esc(c.BQDOMAIN_KEY)}</td>
      <td>${esc(c.BQDOMAIN_NM)}</td>
      <td class="num">${num(c.SCORE)}</td>
      <td>${c.SURVIVED_YN === "Y" ? '<span class="pill survived">생존</span>' : '<span class="pill out">탈락</span>'}</td>
      <td>${esc(c.RATIONALE)}</td></tr>`)).join("");

  $("chunk-detail").innerHTML = `
    <p class="section-label">원문 — ${esc(chunkId)}</p>
    <div class="card"><p class="chunk-text">${esc(row.TEXT_PREVIEW || "")}</p></div>
    <p class="section-label">최종 결과</p>
    <div class="card">${final.length ? `<table><thead><tr>
        <th>KEY</th><th>이름</th><th>경로</th><th class="num">점수</th><th>근거</th></tr></thead><tbody>
      ${final.map((f) => `<tr><td class="mono">${esc(f.bqdomain_key)}</td><td>${esc(f.bqdomain_nm)}</td>
        <td style="color:var(--ink-sub)">${esc(f.name_path)}</td>
        <td class="num">${num(f.relevance_score)}</td><td>${esc(f.rationale || "")}</td></tr>`).join("")}
      </tbody></table>` : '<div class="empty">최종 결과가 없습니다.</div>'}</div>
    <p class="section-label">레벨별 진행</p>
    <div class="card"><div class="steps">${steps}</div></div>
    <p class="section-label">판단 근거</p>
    <div class="card">${rationale ? `<table><thead><tr>
      <th>레벨</th><th>KEY</th><th>이름</th><th class="num">점수</th><th>결과</th><th>근거</th></tr></thead>
      <tbody>${rationale}</tbody></table>` : '<div class="empty">근거가 없습니다.</div>'}</div>`;
  $("chunk-detail").scrollIntoView({ behavior: "smooth", block: "start" });
}

/* ---------------------------------------------------------------- 비교 */

let cmpData = null;

async function loadCompareRuns() {
  const rows = await api("/api/runs");
  if (rows.length < 2) {
    banner("cmp-banner", "warn", "비교하려면 실행이 두 개 이상 필요합니다.");
    return;
  }
  const options = rows.map((r) =>
    `<option value="${esc(r.RUN_ID)}">${esc(r.DIRECTION)} · ${esc(String(r.STARTED_TM || "").slice(0, 19))} · ${esc(r.RUN_ID)}</option>`).join("");
  $("cmp-a").innerHTML = options;
  $("cmp-b").innerHTML = options;
  $("cmp-b").selectedIndex = 1;
}

$("cmp-run").addEventListener("click", async () => {
  try {
    cmpData = await api(`/api/compare?a=${encodeURIComponent($("cmp-a").value)}&b=${encodeURIComponent($("cmp-b").value)}`);
    renderCompare();
  } catch (e) { banner("cmp-banner", "err", e.message); }
});

$("cmp-filter").addEventListener("change", () => { if (cmpData) renderCompareRows(); });

function renderCompare() {
  const d = cmpData;
  /* 모수가 다르면 일치율 자체가 의미를 잃는다. 숫자보다 먼저 알린다. */
  if (d.same_population) {
    banner("cmp-banner", "ok", `공통 청크 ${int(d.common)}건 · 일치율 ${(d.agreement_rate * 100).toFixed(1)}%`);
  } else {
    banner("cmp-banner", "warn",
      `대상 청크가 다릅니다 — A에만 ${int(d.only_a)}건, B에만 ${int(d.only_b)}건. 공통 ${int(d.common)}건에 대해서만 비교됩니다.`);
  }

  $("cmp-summary").innerHTML = `<div class="card"><table><thead><tr>
      <th></th><th class="num">공통</th><th class="num">일치</th><th class="num">불일치</th>
      <th class="num">tagged</th><th class="num">untagged</th><th class="num">failed</th><th class="num">LLM 호출</th>
    </tr></thead><tbody>
      <tr><td>A</td><td class="num" rowspan="2">${int(d.common)}</td>
          <td class="num" rowspan="2">${int(d.agreed)}</td>
          <td class="num" rowspan="2">${int(d.disagreed)}</td>
          <td class="num">${int(d.totals.a.TAGGED_CNT)}</td><td class="num">${int(d.totals.a.UNTAGGED_CNT)}</td>
          <td class="num">${int(d.totals.a.FAILED_CNT)}</td><td class="num">${int(d.totals.a.TOTAL_LLM_CALL_CNT)}</td></tr>
      <tr><td>B</td>
          <td class="num">${int(d.totals.b.TAGGED_CNT)}</td><td class="num">${int(d.totals.b.UNTAGGED_CNT)}</td>
          <td class="num">${int(d.totals.b.FAILED_CNT)}</td><td class="num">${int(d.totals.b.TOTAL_LLM_CALL_CNT)}</td></tr>
    </tbody></table></div>`;

  $("cmp-settings").innerHTML = `<p class="section-label">설정 차이</p><div class="card"><table><thead><tr>
      <th>항목</th><th>A</th><th>B</th></tr></thead><tbody>
    ${d.settings.map((s) => {
      const fmt = (v) => s.truncate ? esc(String(v || "").slice(0, 120)) + "..." : esc(v);
      return `<tr${s.same ? '' : ' style="background:#fdf1dc"'}>
        <td style="color:var(--ink-sub)">${esc(s.label)}${s.same ? "" : " ●"}</td>
        <td>${fmt(s.a)}</td><td>${fmt(s.b)}</td></tr>`;
    }).join("")}
  </tbody></table></div>`;

  renderCompareRows();
}

function renderCompareRows() {
  const want = $("cmp-filter").value;
  const rows = cmpData.rows.filter((r) =>
    !want || r.verdict === want || (want === "한쪽" && (r.verdict === "A만" || r.verdict === "B만")));
  $("cmp-detail").innerHTML = "";
  if (!rows.length) {
    $("cmp-rows").innerHTML = '<p class="section-label">청크</p><div class="card"><div class="empty">해당 청크가 없습니다.</div></div>';
    return;
  }
  const pill = (v) => v === "일치" ? '<span class="pill survived">일치</span>'
    : v === "불일치" ? '<span class="pill failed">불일치</span>'
    : `<span class="pill out">${esc(v)}</span>`;
  $("cmp-rows").innerHTML = `<p class="section-label">청크 ${int(rows.length)}건</p>
    <div class="card"><table><thead><tr>
      <th>청크</th><th>판정</th><th>A 결과</th><th>B 결과</th><th>원문</th>
      <th class="num">A 호출</th><th class="num">B 호출</th></tr></thead><tbody>
    ${rows.map((r) => `<tr class="clickable" data-cmp="${esc(r.chunk_id)}">
      <td class="mono">${esc(r.chunk_id)}</td>
      <td>${pill(r.verdict)}</td>
      <td class="mono">${esc(r.a_keys || "-")}</td>
      <td class="mono">${esc(r.b_keys || "-")}</td>
      <td style="color:var(--ink-sub);max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.text_preview)}</td>
      <td class="num">${int(r.a_calls)}</td><td class="num">${int(r.b_calls)}</td></tr>`).join("")}
  </tbody></table></div>`;
  document.querySelectorAll("[data-cmp]").forEach((tr) =>
    tr.addEventListener("click", () => showCompareDetail(tr.dataset.cmp)));
}

async function showCompareDetail(chunkId) {
  const side = async (runId) => {
    try { return await api(`/api/runs/${encodeURIComponent(runId)}/chunks/${encodeURIComponent(chunkId)}`); }
    catch { return null; }
  };
  const [a, b] = await Promise.all([side(cmpData.a), side(cmpData.b)]);
  const column = (label, data) => `<div style="flex:1;min-width:0">
      <p class="section-label">${label}</p>
      ${data ? `<div class="steps">${data.steps.map((s) => `<div class="step">
        <div class="step-head"><span class="step-lvl">L${s.LVL}</span>
          <span class="step-meta">후보 ${int(s.CANDIDATE_CNT)}</span></div>
        ${(s.candidates || []).map((c) => `<div class="cand ${c.SURVIVED_YN === "Y" ? "" : "out"}">
          <span class="nm">${esc(c.BQDOMAIN_NM)}</span>
          ${c.IS_FINAL_YN === "Y" ? '<span class="pill final">최종</span>' : ""}
          <span class="sc">${num(c.SCORE)}</span></div>`).join("") || '<div class="cand out">반환 없음</div>'}
      </div>`).join("")}</div>` : '<div class="empty">이 실행에 없습니다.</div>'}
    </div>`;
  $("cmp-detail").innerHTML = `<p class="section-label">레벨별 진행 — ${esc(chunkId)}</p>
    <div class="card" style="display:flex;gap:18px;flex-wrap:wrap">
      ${column("A", a)}${column("B", b)}
    </div>`;
  $("cmp-detail").scrollIntoView({ behavior: "smooth", block: "start" });
}

$("refresh").addEventListener("click", () => {
  const active = document.querySelector(".tab.active").dataset.tab;
  if (active === "hier") loadHierarchy();
  else if (active === "result") loadRuns();
  else if (active === "prompt") loadPrompt();
  else if (active === "schema") loadSchema();
  else if (active === "compare") loadCompareRuns();
  else pollStatus();
});

loadSettings().catch(() => {});
loadHierarchy().catch(() => { $("conn").textContent = "● 계층 캐시 없음"; });
pollStatus().catch(() => {});
