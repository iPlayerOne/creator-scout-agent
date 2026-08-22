const state = {
  sourceType: "sheet",
  jobId: null,
  pollTimer: null,
  clockTimer: null,
  startedAt: null,
  config: null,
  result: null,
  selectedCandidate: 0,
  pendingRequestKey: null,
  benchmark: null,
  benchmarkIndex: 0,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const stages = ["input", "enrichment", "curation", "portrait", "discovery", "matching", "offers"];
const stageProgress = {queued: 2, input: 8, enrichment: 28, curation: 44, portrait: 57, discovery: 69, matching: 82, offers: 93, export: 98, completed: 100, failed: 100, interrupted: 100};

const escapeHtml = value => String(value ?? "")
  .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
  .replaceAll('"', "&quot;").replaceAll("'", "&#039;");

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.add("show");
  setTimeout(() => node.classList.remove("show"), 1800);
}

function switchView(name) {
  $$(".view-tab").forEach(button => button.classList.toggle("active", button.dataset.view === name));
  $$(".view").forEach(view => {
    const active = view.id === `view-${name}`;
    view.classList.toggle("active", active);
    view.hidden = !active;
  });
}

function setSystemStatus(kind, text) {
  const status = $("#topbar-run");
  status.classList.toggle("running", kind === "running");
  status.classList.toggle("failed", kind === "failed");
  $("span", status).textContent = text;
}

function formatTime(seconds) {
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function startClock() {
  state.startedAt = Date.now();
  clearInterval(state.clockTimer);
  state.clockTimer = setInterval(() => {
    $("#elapsed-time").textContent = formatTime(Math.floor((Date.now() - state.startedAt) / 1000));
  }, 1000);
}

function stopClock() {
  clearInterval(state.clockTimer);
  state.clockTimer = null;
}

function resetProgress() {
  $("#progress-title").textContent = "Запуск начинается";
  $("#progress-message").textContent = "Передаём задачу агенту.";
  $("#progress-bar").style.width = "2%";
  $("#elapsed-time").textContent = "00:00";
  $("#run-log-wrap").hidden = true;
  $("#run-log").textContent = "";
  $("#retry-run").hidden = true;
  $$("#steps li").forEach(item => {
    item.classList.remove("active", "done", "failed");
    $("em", item).textContent = "ожидает";
  });
  setSystemStatus("running", "Анализ выполняется");
  switchView("progress");
}

function updateSteps(currentStage, status) {
  const currentIndex = stages.indexOf(currentStage);
  $$("#steps li").forEach((item, index) => {
    item.classList.remove("active", "done", "failed");
    const label = $("em", item);
    if (["failed", "interrupted"].includes(status) && index === Math.max(currentIndex, 0)) {
      item.classList.add("failed"); label.textContent = "ошибка";
    } else if (status === "completed" || index < currentIndex) {
      item.classList.add("done"); label.textContent = "готово";
    } else if (index === currentIndex) {
      item.classList.add("active"); label.textContent = "в работе";
    } else label.textContent = "ожидает";
  });
}

function showRunError(message) {
  stopClock();
  finishRunControls();
  setSystemStatus("failed", "Ошибка запуска");
  $("#progress-title").textContent = "Не удалось завершить анализ";
  $("#progress-message").textContent = message;
  $("#retry-run").hidden = !state.jobId;
  switchView("progress");
}

function updateJob(job) {
  $("#progress-title").textContent = job.status === "completed" ? "Обработка завершена" : ["failed", "interrupted"].includes(job.status) ? "Запуск завершился с ошибкой" : "Агент работает";
  $("#progress-message").textContent = job.message || "Выполняем этап";
  $("#progress-bar").style.width = `${stageProgress[job.stage] || 3}%`;
  updateSteps(job.stage, job.status);
  if (job.log?.length) {
    $("#run-log-wrap").hidden = false;
    $("#run-log").textContent = job.log.join("\n");
  }
  if (job.status === "completed") {
    stopClock(); finishRunControls(); setSystemStatus("ready", "Анализ завершён"); renderResult(job.result);
  } else if (["failed", "interrupted"].includes(job.status)) showRunError(job.message || "Неизвестная ошибка");
}

function finishRunControls() {
  clearInterval(state.pollTimer);
  state.pollTimer = null;
  $("#run-default").disabled = false;
  $("#alternate-form button[type=submit]").disabled = false;
}

function compactNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "н/д";
  if (number >= 1_000_000) return `${(number / 1_000_000).toFixed(1)} млн`;
  if (number >= 1_000) return `${(number / 1_000).toFixed(number >= 10_000 ? 0 : 1)} тыс.`;
  return String(number);
}

function platformLabel(value) {
  return {instagram: "Instagram", youtube: "YouTube Shorts", telegram: "Telegram"}[String(value || "instagram").toLowerCase()] || value;
}

function renderSidebarStats(stats) {
  const items = [[stats.input, "исходных"], [stats.included, "в портрете"], [stats.discovered, "проверено"], [stats.finalists, "финалистов"]];
  $("#sidebar-stats").hidden = false;
  $("#sidebar-stats-grid").innerHTML = items.map(([value, label]) => `<div class="side-stat"><strong>${escapeHtml(value)}</strong><span>${escapeHtml(label)}</span></div>`).join("");
}

function renderFeedbackSummary(summary) {
  const node = $("#review-metric");
  if (!summary || !summary.reviewed) { node.hidden = true; return; }
  node.hidden = false;
  node.classList.toggle("complete", Boolean(summary.complete));
  if (summary.complete) {
    node.innerHTML = `Размечено ${escapeHtml(summary.reviewed)}/${escapeHtml(summary.k)}<strong>Precision ${escapeHtml(Math.round(Number(summary.precision_at_k || 0) * 100))}% · NDCG ${escapeHtml(Math.round(Number(summary.ndcg_at_k || 0) * 100))}%</strong>`;
  } else {
    node.textContent = `Размечено ${summary.reviewed}/${summary.k} · метрики после полной проверки`;
  }
}

function benchmarkScoreOptions(field, max, selected) {
  return Array.from({length: max + 1}, (_, value) => `<button class="score-option ${Number(selected) === value ? "active" : ""}" type="button" data-score-field="${field}" data-score="${value}">${value}</button>`).join("");
}

function renderBenchmarkReport(payload) {
  const report = $("#benchmark-report");
  const own = payload.summary?.annotators?.[payload.annotator_id];
  if (!own?.complete) { report.hidden = true; return; }
  report.hidden = false;
  report.innerHTML = `<h3>Разметка завершена</h3><div class="benchmark-metrics">
    <div><span>Precision@5</span><strong>${Math.round(Number(own.precision_at_5 || 0) * 100)}%</strong></div>
    <div><span>NDCG@5</span><strong>${Math.round(Number(own.ndcg_at_5 || 0) * 100)}%</strong></div>
    <div><span>Pool Recall@20</span><strong>${Math.round(Number(own.pool_recall_at_20 || 0) * 100)}%</strong></div>
    <div><span>Релевантных</span><strong>${escapeHtml(own.relevant_total || 0)}</strong></div>
  </div>`;
}

function renderBenchmarkCard() {
  const payload = state.benchmark;
  const item = payload?.items?.[state.benchmarkIndex];
  if (!item) return;
  const label = item.label || {};
  const image = item.image_url ? `<img src="${escapeHtml(item.image_url)}" alt="">` : "Изображения нет";
  const posts = (item.posts || []).map((post, index) => post.url
    ? `<a class="benchmark-post" href="${escapeHtml(post.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(post.caption || `Публикация ${index + 1}`)} ↗</a>`
    : `<div class="benchmark-post">${escapeHtml(post.caption || `Публикация ${index + 1}`)}</div>`).join("");
  $("#benchmark-card").innerHTML = `<div class="benchmark-profile">
      <div class="benchmark-image">${image}</div>
      <h2>${escapeHtml(item.handle)}</h2><div class="profile-meta">${escapeHtml(item.full_name || "Без подписи")} · ${escapeHtml(platformLabel(item.platform))} · ${escapeHtml(compactNumber(item.followers))}</div>
      <p class="profile-bio">${escapeHtml(item.bio || "Bio отсутствует")}</p>
      <a href="${escapeHtml(item.profile_url)}" target="_blank" rel="noopener noreferrer">Открыть профиль ↗</a>
      <div class="benchmark-posts">${posts || "<span class='profile-meta'>Публикации недоступны</span>"}</div>
    </div><div class="benchmark-form">
      <h3>Независимая оценка</h3><p>Оценивайте только доступные данные. Балл модели и её решение сейчас скрыты.</p>
      <div class="score-field"><span>Общая релевантность <small>0 — нет, 3 — идеально</small></span><div class="score-options relevance">${benchmarkScoreOptions("relevance", 3, label.relevance)}</div></div>
      <div class="score-field"><span>Визуальное соответствие <small>0–4</small></span><div class="score-options">${benchmarkScoreOptions("visual_fit", 4, label.visual_fit)}</div></div>
      <div class="score-field"><span>Контент и подача <small>0–4</small></span><div class="score-options">${benchmarkScoreOptions("content_fit", 4, label.content_fit)}</div></div>
      <div class="score-field"><span>Соответствие аудитории <small>0–4</small></span><div class="score-options">${benchmarkScoreOptions("audience_fit", 4, label.audience_fit)}</div></div>
      <div class="benchmark-selects"><label><span>Product fit</span><select id="benchmark-product-fit"><option value="unknown">Недостаточно данных</option><option value="yes">Да</option><option value="no">Нет</option></select></label>
      <label><span>Причина отклонения</span><select id="benchmark-reject-reason"><option value="none">Нет</option><option value="wrong_aesthetic">Визуал</option><option value="wrong_content">Контент</option><option value="wrong_audience">Аудитория</option><option value="wrong_product_fit">Продукт</option><option value="corporate_or_shop">Бренд/магазин</option><option value="insufficient_evidence">Мало данных</option><option value="other">Другое</option></select></label></div>
      <label class="benchmark-note"><span>Комментарий, необязательно</span><textarea id="benchmark-note" rows="2"></textarea></label>
      <button class="button button-primary benchmark-save" id="benchmark-save" type="button">Сохранить оценку</button>
    </div>`;
  $("#benchmark-product-fit").value = label.product_fit || "unknown";
  $("#benchmark-reject-reason").value = label.reject_reason || "none";
  $("#benchmark-note").value = label.note || "";
  $("#benchmark-position").textContent = `${state.benchmarkIndex + 1} / ${payload.items.length}`;
  $("#benchmark-prev").disabled = state.benchmarkIndex === 0;
  $("#benchmark-next").disabled = state.benchmarkIndex >= payload.items.length - 1;
  $$(".score-option", $("#benchmark-card")).forEach(button => button.addEventListener("click", () => {
    $$(`[data-score-field="${button.dataset.scoreField}"]`, $("#benchmark-card")).forEach(node => node.classList.remove("active"));
    button.classList.add("active");
  }));
  $("#benchmark-save").addEventListener("click", saveBenchmarkLabel);
}

function renderBenchmark(payload) {
  state.benchmark = payload;
  const labelled = Number(payload.progress?.labelled || 0);
  const total = Number(payload.progress?.total || payload.items.length);
  $("#benchmark-empty").hidden = Boolean(payload.items.length);
  $("#benchmark-workspace").hidden = !payload.items.length;
  $("#benchmark-labelled").textContent = labelled;
  $("#benchmark-total").textContent = total;
  $("#benchmark-progress-bar").style.width = `${total ? labelled / total * 100 : 0}%`;
  const firstUnlabelled = payload.items.findIndex(item => !item.label);
  state.benchmarkIndex = firstUnlabelled >= 0 ? firstUnlabelled : Math.min(state.benchmarkIndex, payload.items.length - 1);
  renderBenchmarkCard(); renderBenchmarkReport(payload);
}

async function loadBenchmark() {
  if (!state.result?.run_id) { toast("Сначала загрузите результат запуска"); return; }
  const annotator = $("#benchmark-annotator").value.trim();
  const code = $("#access-code").value.trim();
  try {
    const response = await fetch(`/api/benchmark/${state.result.run_id}?annotator_id=${encodeURIComponent(annotator)}`, {headers: {"X-Access-Code": code}});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "Не удалось открыть разметку");
    renderBenchmark(payload);
  } catch (error) { toast(error.message); }
}

async function saveBenchmarkLabel() {
  const activeScores = Object.fromEntries($$(".score-option.active", $("#benchmark-card")).map(button => [button.dataset.scoreField, Number(button.dataset.score)]));
  if (["relevance", "visual_fit", "content_fit", "audience_fit"].some(key => !Number.isInteger(activeScores[key]))) {
    toast("Поставьте все четыре оценки"); return;
  }
  const item = state.benchmark.items[state.benchmarkIndex];
  const code = $("#access-code").value.trim();
  const body = {
    run_id: state.benchmark.run_id, dataset_version: state.benchmark.dataset_version,
    item_id: item.item_id, annotator_id: state.benchmark.annotator_id,
    ...activeScores, product_fit: $("#benchmark-product-fit").value,
    reject_reason: $("#benchmark-reject-reason").value, note: $("#benchmark-note").value,
  };
  try {
    const response = await fetch("/api/benchmark/labels", {method: "POST", headers: {"Content-Type": "application/json", "X-Access-Code": code}, body: JSON.stringify(body)});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "Не удалось сохранить оценку");
    renderBenchmark(payload); toast("Оценка сохранена");
  } catch (error) { toast(error.message); }
}

function renderPortrait(data) {
  const portrait = data.portrait || {};
  $("#portrait-summary").textContent = portrait.summary || "Портрет не сформирован";
  $("#portrait-confidence").textContent = `${Math.round(Number(portrait.confidence || 0) * 100)}%`;
  $("#core-signals").innerHTML = (portrait.core_signals || []).map(value => `<div class="signal">${escapeHtml(value)}</div>`).join("") || "<span class='eyebrow'>Нет данных</span>";
  $("#anti-signals").innerHTML = (portrait.anti_signals || []).map(value => `<div class="signal">${escapeHtml(value)}</div>`).join("") || "<span class='eyebrow'>Нет данных</span>";
  $("#engagement-median").textContent = data.engagement?.median === "UNKNOWN" ? "н/д" : `${data.engagement?.median ?? "—"}%`;
  $("#engagement-sample").textContent = `${data.engagement?.sample_size ?? 0} профилей · ${data.engagement?.range || "н/д"}`;
  $("#target-language").textContent = portrait.target_languages || "ru";
  $("#target-geography").textContent = portrait.target_geography || "не определена";
}

function evidenceMarkup(candidate) {
  const items = (Array.isArray(candidate.evidence_items) ? candidate.evidence_items : []).filter(item => item && /^https:\/\//.test(String(item.source_url || "")));
  if (items.length) return items.slice(0, 5).map(item => `<div class="evidence-item"><span>${escapeHtml(item.fact)}</span><a href="${escapeHtml(item.source_url)}" target="_blank" rel="noopener noreferrer">Проверить источник ↗</a><small>${escapeHtml(String(item.observed_at || "").slice(0, 10))} · уверенность ${escapeHtml(Math.round(Number(item.confidence || 0) * 100))}%</small></div>`).join("");
  const urls = (Array.isArray(candidate.personalization_post_urls) ? candidate.personalization_post_urls : []).filter(url => /^https:\/\//.test(String(url)));
  if (urls.length) return urls.slice(0, 4).map((url, index) => `<div class="evidence-item"><a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">Публикация ${index + 1} ↗</a></div>`).join("");
  return "<div class='evidence-item'><span>Проверяемое основание не зафиксировано — нужна ручная проверка.</span></div>";
}

const feedbackReasons = [
  ["wrong_aesthetic", "Не подходит визуально"],
  ["wrong_audience", "Не подходит аудитория"],
  ["wrong_product_fit", "Не подходит продукт"],
  ["corporate_or_shop", "Бренд или магазин"],
  ["insufficient_evidence", "Недостаточно данных"],
  ["other", "Другая причина"],
];

function feedbackMarkup(candidate) {
  const saved = candidate.feedback || {};
  const verdict = saved.decision === "approved" ? "Одобрен" : saved.decision === "rejected" ? "Отклонён" : "Не проверен";
  const options = feedbackReasons.map(([value, label]) => `<option value="${value}" ${saved.reason_code === value ? "selected" : ""}>${label}</option>`).join("");
  return `<section class="detail-section feedback-section">
    <div class="feedback-heading"><h3>Решение маркетолога</h3><span class="feedback-status ${escapeHtml(saved.decision || "pending")}">${verdict}</span></div>
    <select id="feedback-reason" aria-label="Причина отклонения">${options}</select>
    <div class="feedback-actions">
      <button class="button feedback-approve" id="feedback-approve" type="button">Одобрить</button>
      <button class="button feedback-reject" id="feedback-reject" type="button">Отклонить</button>
    </div>
    <small>Решение сохраняется и используется для оценки Precision@5.</small>
  </section>`;
}

async function submitFeedback(candidate, decision) {
  const code = $("#access-code").value.trim();
  if (!code && !state.config?.allow_unprotected) { toast("Введите код доступа слева"); return; }
  const reason = decision === "approved" ? "good_fit" : $("#feedback-reason").value;
  const buttons = [$("#feedback-approve"), $("#feedback-reject")].filter(Boolean);
  buttons.forEach(button => button.disabled = true);
  try {
    const response = await fetch("/api/feedback", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Access-Code": code},
      body: JSON.stringify({run_id: state.result.run_id, profile_url: candidate.profile_url, decision, reason_code: reason, note: ""}),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "Не удалось сохранить решение");
    candidate.feedback = payload.feedback;
    state.result.feedback_summary = payload.summary;
    renderFeedbackSummary(payload.summary);
    renderCandidateDetail(candidate, $("#candidate-detail").classList.contains("open"));
    toast(decision === "approved" ? "Кандидат одобрен" : "Кандидат отклонён");
  } catch (error) {
    toast(error.message);
    buttons.forEach(button => button.disabled = false);
  }
}

function renderCandidateDetail(candidate, reveal = false) {
  const platform = String(candidate.platform || "instagram").toLowerCase();
  const engagementLabel = platform === "instagram" ? "ER" : "Реакции / просмотры";
  const image = candidate.image_url ? `<img src="${escapeHtml(candidate.image_url)}" alt="Публикации ${escapeHtml(candidate.handle)}">` : "Нет публичного изображения";
  const confidence = Math.round(Number(candidate.confidence || 0) * 100);
  const componentLabels = {visual: "Визуал", content: "Контент", tone: "Подача", audience: "Аудитория"};
  const componentScores = candidate.score_breakdown?.component_scores || {};
  const scoreBars = Object.entries(componentLabels).map(([key, label]) => {
    const value = Math.max(0, Math.min(100, Number(componentScores[key] || 0)));
    return `<div class="score-component"><span>${label}</span><i><b style="width:${value}%"></b></i><strong>${Math.round(value)}</strong></div>`;
  }).join("");
  $("#candidate-detail").innerHTML = `
    <div class="detail-visual ${candidate.image_url ? "" : "empty"}">${image}<span class="detail-score">${escapeHtml(candidate.fit_score)}</span><button class="detail-close" id="detail-close" type="button" aria-label="Закрыть карточку">×</button></div>
    <div class="detail-body">
      <div class="detail-title"><div><h2>${escapeHtml(candidate.handle)}</h2><p>${escapeHtml(candidate.full_name || "")} · ${escapeHtml(platformLabel(platform))}</p></div><a class="detail-link" href="${escapeHtml(candidate.profile_url)}" target="_blank" rel="noopener noreferrer">Профиль ↗</a></div>
      <div class="detail-metrics"><div><span>${escapeHtml(engagementLabel)}</span><strong>${escapeHtml(candidate.median_engagement_pct)}%</strong></div><div><span>Уверенность</span><strong>${confidence}%</strong></div><div><span>Fit Score</span><strong>${escapeHtml(candidate.fit_score)}</strong></div></div>
      <section class="detail-section"><h3>Из чего складывается Fit</h3><div class="score-components">${scoreBars}</div><small class="metric-note">Детерминированный расчёт: визуал 35%, контент 30%, аудитория 20%, подача 15%. Товарная совместимость — обязательный фильтр.</small></section>
      <section class="detail-section"><h3>Ближайший референс</h3><div class="reference-box"><strong>${escapeHtml(candidate.nearest_reference)}</strong><span>сравнение модели</span></div></section>
      <section class="detail-section"><h3>Почему подходит</h3><p>${escapeHtml(candidate.why_fits)}</p></section>
      <section class="detail-section"><h3>Совместимость с продуктом</h3><p>${escapeHtml(candidate.product_fit_reason || "Требует ручной проверки")}</p></section>
      <section class="detail-section"><h3>Проверяемые доказательства</h3><div class="evidence-list">${evidenceMarkup(candidate)}</div></section>
      ${feedbackMarkup(candidate)}
      <section class="detail-section"><h3>Черновик оффера</h3><div class="offer-box"><p>${escapeHtml(candidate.offer_draft || "Оффер не сформирован")}</p><div class="offer-actions"><button class="button button-primary" id="detail-copy" type="button">Копировать</button><a href="${escapeHtml(candidate.profile_url)}" target="_blank" rel="noopener noreferrer">Открыть профиль</a></div></div></section>
    </div>`;
  $("#detail-copy")?.addEventListener("click", async () => {
    await navigator.clipboard.writeText(candidate.offer_draft || ""); toast("Оффер скопирован");
  });
  $("#feedback-approve")?.addEventListener("click", () => submitFeedback(candidate, "approved"));
  $("#feedback-reject")?.addEventListener("click", () => submitFeedback(candidate, "rejected"));
  $("#detail-close")?.addEventListener("click", () => $("#candidate-detail").classList.remove("open"));
  $("#candidate-detail").classList.toggle("open", reveal);
}

function renderCandidateRows(candidates) {
  const empty = $("#candidate-empty");
  const workspace = $("#candidate-workspace");
  $("#tab-candidate-count").textContent = candidates.length;
  if (!candidates.length) {
    workspace.hidden = true; empty.hidden = false; empty.classList.remove("error");
    empty.innerHTML = `<div class="empty-mark">0</div><h2>Подходящих авторов не найдено</h2><p>Проверено ${escapeHtml(state.result?.stats?.discovered || 0)} кандидатов. Посмотрите причины исключения или расширьте параметры поиска.</p><button class="button button-quiet" id="empty-audit" type="button">Посмотреть исключённых</button>`;
    $("#empty-audit").addEventListener("click", () => switchView("audit"));
    return;
  }
  empty.hidden = true; workspace.hidden = false;
  $("#candidate-list").innerHTML = candidates.map((candidate, index) => {
    const platform = String(candidate.platform || "instagram").toLowerCase();
    const image = candidate.image_url ? `<img src="${escapeHtml(candidate.image_url)}" alt="" loading="${index > 2 ? "lazy" : "eager"}">` : `<span class="author-placeholder">нет фото</span>`;
    return `<button class="candidate-row ${index === state.selectedCandidate ? "active" : ""}" type="button" data-index="${index}">
      <span class="author-cell">${image}<span><strong>${escapeHtml(candidate.handle)}</strong><small>${escapeHtml(candidate.full_name || "Без подписи")}</small></span></span>
      <span class="platform-cell"><i class="platform-dot"></i>${escapeHtml(platformLabel(platform))}</span>
      <span class="number-cell">${escapeHtml(compactNumber(candidate.followers))}</span>
      <span class="number-cell">${escapeHtml(candidate.median_engagement_pct)}%</span>
      <span class="confidence-cell">${Math.round(Number(candidate.confidence || 0) * 100)}%</span>
      <span class="fit-cell">${escapeHtml(candidate.fit_score)}</span>
    </button>`;
  }).join("");
  $$(".candidate-row").forEach(row => row.addEventListener("click", () => {
    state.selectedCandidate = Number(row.dataset.index);
    $$(".candidate-row").forEach(item => item.classList.toggle("active", item === row));
    renderCandidateDetail(candidates[state.selectedCandidate], true);
  }));
  renderCandidateDetail(candidates[state.selectedCandidate] || candidates[0]);
}

function renderAudit(data) {
  $("#discovery-list").innerHTML = (data.discovery || []).map(row => `<div class="audit-row"><strong>${escapeHtml(row.handle || "без имени")}</strong><span>${escapeHtml(row.platform || "instagram")} · ${escapeHtml(row.search_query || "без запроса")} · ${escapeHtml(row.status || "неизвестно")}${row.rejection_reason ? ` · ${escapeHtml(row.rejection_reason)}` : ""}</span></div>`).join("") || "<span class='eyebrow'>Нет записей</span>";
  $("#excluded-list").innerHTML = (data.excluded || []).map(row => `<div class="audit-row"><strong>${escapeHtml(row.value || "строка")}</strong><span>${escapeHtml(row.reason)}</span></div>`).join("") || "<span class='eyebrow'>Нет записей</span>";
}

function renderResult(data) {
  state.result = data; state.selectedCandidate = 0;
  if (data.source_label) $("#source-label").textContent = data.source_label;
  $("#result-kind").textContent = data.run_kind === "showcase" ? "сохранённый запуск" : "live";
  renderSidebarStats(data.stats || {}); renderFeedbackSummary(data.feedback_summary); renderPortrait(data); renderAudit(data); renderCandidateRows(data.candidates || []);
  setSystemStatus("ready", `Готово · ${data.stats?.finalists || 0} финалистов`);
  switchView("candidates");
}

async function pollJob(code) {
  const response = await fetch(`/api/runs/${state.jobId}`, {headers: {"X-Access-Code": code}});
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.detail || "Не удалось получить статус.");
  updateJob(payload);
}

async function createRun(payload) {
  const code = $("#access-code").value.trim();
  if (!code && !state.config?.allow_unprotected) { toast("Введите код доступа"); $("#access-code").focus(); return; }
  state.pendingRequestKey ||= (globalThis.crypto?.randomUUID?.() || `run-${Date.now()}-${Math.random().toString(16).slice(2)}`);
  resetProgress(); startClock(); $("#run-default").disabled = true; $("#alternate-form button[type=submit]").disabled = true;
  try {
    const response = await fetch("/api/runs", {method: "POST", headers: {"Content-Type": "application/json", "X-Access-Code": code, "Idempotency-Key": state.pendingRequestKey}, body: JSON.stringify(payload)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Не удалось запустить агента.");
    state.jobId = result.job_id; state.pendingRequestKey = null; await pollJob(code);
    state.pollTimer = setInterval(() => pollJob(code).catch(error => showRunError(error.message)), 2500);
  } catch (error) { showRunError(error.message); }
}

async function retryRun() {
  const code = $("#access-code").value.trim();
  if (!state.jobId) return;
  const previousJobId = state.jobId;
  const retryKey = globalThis.crypto?.randomUUID?.() || `retry-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  resetProgress(); startClock();
  try {
    const response = await fetch(`/api/runs/${previousJobId}/retry`, {
      method: "POST",
      headers: {"X-Access-Code": code, "Idempotency-Key": retryKey},
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Не удалось повторить запуск.");
    state.jobId = result.job_id; await pollJob(code);
    state.pollTimer = setInterval(() => pollJob(code).catch(error => showRunError(error.message)), 2500);
  } catch (error) { showRunError(error.message); }
}

async function loadSaved() {
  $("#show-saved").disabled = true;
  try {
    const code = $("#access-code").value.trim();
    let response = await fetch("/api/runs/latest", {headers: {"X-Access-Code": code}});
    let payload = await response.json();
    if (response.status === 404) {
      response = await fetch("/api/showcase");
      payload = await response.json();
    }
    if (!response.ok) throw new Error(payload.detail || "Сохранённый результат недоступен.");
    state.jobId = payload.id || null;
    renderResult(payload.result || payload);
  } catch (error) { toast(error.message); }
  finally { $("#show-saved").disabled = false; }
}

function setSource(type) {
  state.sourceType = type;
  $$(".switch").forEach(button => button.classList.toggle("active", button.dataset.source === type));
  $("#sheet-field").hidden = type !== "sheet"; $("#handles-field").hidden = type !== "handles";
}

async function loadConfig() {
  const response = await fetch("/api/config"); const config = await response.json(); state.config = config;
  if (config.default_source_label) $("#source-label").textContent = config.default_source_label;
  const platforms = (config.enabled_platforms || ["instagram"]).map(platformLabel).join(" · ");
  $("#platforms-label").textContent = platforms;
  $("#run-availability").textContent = !config.custom_runs_enabled
    ? "Новые запуски включатся после настройки кода на сервере."
    : !config.default_source_configured
      ? "Источник по умолчанию не задан — используйте другую базу"
      : config.cached_test_mode
        ? "Тестовый режим: публичные данные берутся из локального кэша"
        : `До ${config.max_seeds} профилей для другой базы`;
  $("#run-default").disabled = !config.custom_runs_enabled || !config.default_source_configured;
}

document.addEventListener("DOMContentLoaded", () => {
  loadConfig().catch(() => { $("#run-availability").textContent = "Сервер недоступен"; setSystemStatus("failed", "Сервер недоступен"); });
  const defaultPayload = () => ({source_type: "default", sheet_url: "", handles: [], target_languages: "ru", target_geography: "Russia, Kazakhstan, Belarus", benchmark_mode: false});
  $("#run-default").addEventListener("click", () => createRun(defaultPayload()));
  $("#topbar-new-run").addEventListener("click", event => {
    const sidebar = $(".control-sidebar");
    if (window.matchMedia("(max-width: 680px)").matches) {
      const expanded = sidebar.classList.toggle("expanded");
      event.currentTarget.textContent = expanded ? "Закрыть" : "Новый анализ";
      if (expanded) setTimeout(() => $("#access-code").focus(), 50);
    } else {
      $("#access-code").focus();
    }
    window.scrollTo({top: 0, behavior: "smooth"});
  });
  $("#show-saved").addEventListener("click", loadSaved);
  $("#retry-run").addEventListener("click", retryRun);
  $("#benchmark-load").addEventListener("click", loadBenchmark);
  $("#benchmark-prev").addEventListener("click", () => { state.benchmarkIndex -= 1; renderBenchmarkCard(); });
  $("#benchmark-next").addEventListener("click", () => { state.benchmarkIndex += 1; renderBenchmarkCard(); });
  $("#empty-show-saved").addEventListener("click", loadSaved);
  $$(".view-tab").forEach(button => button.addEventListener("click", () => switchView(button.dataset.view)));
  $$(".switch").forEach(button => button.addEventListener("click", () => setSource(button.dataset.source)));
  $("#alternate-form").addEventListener("submit", event => {
    event.preventDefault();
    createRun({source_type: state.sourceType, sheet_url: $("#sheet-url").value.trim(), handles: $("#handles").value.split(/\n|,/).map(value => value.trim()).filter(Boolean), target_languages: $("#languages").value.trim() || "ru", target_geography: $("#geography").value.trim() || "Russia, Kazakhstan, Belarus", benchmark_mode: $("#benchmark-mode").checked});
  });
});
