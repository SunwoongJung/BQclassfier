// 배치 하나를 통째로 받아 필터·정렬은 브라우저에서 한다. 신호 칩 전환에
// 서버 왕복이 없어야 30건을 연속으로 훑는 흐름이 끊기지 않는다.

let batchId = null;
let items = [];
let status = "suspect";
let signal = null;
const openRows = new Map();

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const score = (v) => (v === null || v === undefined ? "—" : Number(v).toFixed(2));
const norm = (s) => String(s ?? "").replace(/\s+/g, " ").trim();

async function api(path, options) {
  const res = await fetch(path, options);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function loadBatches() {
  const rows = await api("/api/batches");
  $("batch").innerHTML = rows
    .map((b) => `<option value="${esc(b.BATCH_ID)}">${esc(b.BATCH_ID)} · ${esc(b.CHUNK_CNT)}건</option>`)
    .join("");
  if (rows.length) {
    const b = rows[0];
    $("batch-meta").textContent =
      `tagged ${b.TAGGED_CNT} · untagged ${b.UNTAGGED_CNT} · failed ${b.FAILED_CNT}`;
    batchId = b.BATCH_ID;
    await loadSuspects();
  }
}

async function loadSuspects() {
  const data = await api(`/api/suspects?batch_id=${encodeURIComponent(batchId)}`);
  items = data.items;
  $("n-suspect").textContent = data.suspect_count;
  $("n-wrong").textContent = data.wrong_count;
  $("signals").innerHTML = Object.entries(data.signal_counts)
    .sort((a, b) => b[1] - a[1])
    .map(([name, n]) =>
      `<span class="chip ${signal && signal !== name ? "off" : ""}" data-signal="${esc(name)}">${esc(name)} ${n}</span>`)
    .join("");
  openRows.clear();
  render();
}

function visible() {
  return items.filter((it) => {
    if (status === "suspect" && !it.signals.length) return false;
    if (status === "wrong" && it.verdict !== "WRONG") return false;
    if (signal && !it.signals.includes(signal)) return false;
    return true;
  });
}

function rowClass(it) {
  if (it.verdict === "WRONG") return "wrong";
  if (it.verdict === "CORRECT") return "clean";
  return it.signals.length ? "suspect" : "";
}

function render() {
  const rows = visible();
  $("empty").hidden = rows.length > 0;
  $("list").innerHTML = rows.map((it) => {
    const id = `${it.chunk_id}|${it.bqdomain_key}`;
    const tags = it.signals.map((s) => `<span class="tag">${esc(s)}</span>`).join("");
    const verdict = it.verdict
      ? `<span class="tag ${it.verdict === "WRONG" ? "bad" : "ok"}">${it.verdict === "WRONG" ? "틀림" : "맞음"}</span>`
      : "";
    const name = it.accepted ? esc(it.bqdomain_nm) : `${esc(it.bqdomain_nm)} (탈락)`;
    return `<div class="row ${rowClass(it)}" data-id="${esc(id)}">
      <div class="head">
        <span class="key">${esc(it.chunk_id)}</span>
        <span class="bq">${name}</span>
        <span class="score">${esc(it.bqdomain_key)} · 선별 ${score(it.select_score)} → 확정 ${score(it.confirm_score)}</span>
      </div>
      <p class="preview">${esc(it.text_preview)}</p>
      <div class="tags">${tags}${verdict}
        <span class="spacer"></span>
        <button class="act ${it.verdict === "CORRECT" ? "on" : ""}" data-verdict="CORRECT" data-id="${esc(id)}">맞음</button>
        <button class="act ${it.verdict === "WRONG" ? "on" : ""}" data-verdict="WRONG" data-id="${esc(id)}">틀림</button>
      </div>
      ${openRows.has(id) ? openRows.get(id) : ""}
    </div>`;
  }).join("");
}

function highlight(text, candidates) {
  let html = esc(text);
  const quotes = [];
  for (const c of candidates) {
    for (const q of c.evidence || []) {
      if (norm(q)) quotes.push({ q: norm(q), verified: c.evidence_verified });
    }
  }
  quotes.sort((a, b) => b.q.length - a.q.length);
  for (const { q, verified } of quotes) {
    const needle = esc(q);
    const at = html.indexOf(needle);
    if (at === -1) continue;
    const cls = verified ? "" : ' class="unverified"';
    html = html.slice(0, at) + `<mark${cls}>` + needle + "</mark>" + html.slice(at + needle.length);
  }
  return html;
}

function detailHtml(data) {
  const rows = data.candidates.map((c) => `<tr class="${c.accepted ? "" : "rejected"}">
    <td>${c.rank_no}</td>
    <td>${esc(c.bqdomain_nm)}<div class="reason">${esc(c.name_path)}</div></td>
    <td>${score(c.select_score)}</td>
    <td>${score(c.confirm_score)}</td>
    <td>${c.accepted ? "채택" : `<span class="reason">${esc(c.reject_reason || "-")}</span>`}</td>
    <td>${esc(c.rationale || "-")}${c.evidence.length && !c.evidence_verified ? '<div class="reason">근거 미검증</div>' : ""}</td>
  </tr>`).join("");
  return `<div class="detail">
    <p class="text">${highlight(data.chunk_text, data.candidates)}</p>
    <table>
      <thead><tr><th>#</th><th>BQ</th><th>선별</th><th>확정</th><th>결과</th><th>근거</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
  </div>`;
}

async function toggle(id) {
  if (openRows.has(id)) { openRows.delete(id); render(); return; }
  const chunkId = id.split("|")[0];
  const data = await api(`/api/chunk?batch_id=${encodeURIComponent(batchId)}&chunk_id=${encodeURIComponent(chunkId)}`);
  openRows.set(id, detailHtml(data));
  render();
}

async function saveVerdict(id, verdict) {
  const [chunkId, key] = id.split("|");
  const it = items.find((x) => x.chunk_id === chunkId && x.bqdomain_key === key);
  const next = it.verdict === verdict ? null : verdict;
  if (next === null) return;
  await api("/api/review", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ batch_id: batchId, chunk_id: chunkId, bqdomain_key: key, verdict: next }),
  });
  it.verdict = next;
  $("n-wrong").textContent = items.filter((x) => x.verdict === "WRONG").length;
  render();
}

document.addEventListener("click", (e) => {
  const verdictBtn = e.target.closest("[data-verdict]");
  if (verdictBtn) {
    e.stopPropagation();
    saveVerdict(verdictBtn.dataset.id, verdictBtn.dataset.verdict);
    return;
  }
  const chip = e.target.closest("[data-signal]");
  if (chip) {
    signal = signal === chip.dataset.signal ? null : chip.dataset.signal;
    document.querySelectorAll("[data-signal]").forEach((el) =>
      el.classList.toggle("off", signal !== null && el.dataset.signal !== signal));
    render();
    return;
  }
  const tab = e.target.closest("#tabs button");
  if (tab) {
    status = tab.dataset.status;
    document.querySelectorAll("#tabs button").forEach((el) => el.classList.toggle("on", el === tab));
    render();
    return;
  }
  const row = e.target.closest(".row");
  if (row) toggle(row.dataset.id);
});

$("batch").addEventListener("change", (e) => {
  batchId = e.target.value;
  loadSuspects();
});

loadBatches().catch((err) => {
  $("list").innerHTML = `<div class="row"><span class="muted">${esc(err.message)}</span></div>`;
});
