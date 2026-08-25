const api = globalThis.CreatorScoutApi;

const state = {
  sourceType: "sheet",
  jobId: null,
  pollTimer: null,
  clockTimer: null,
  startedAt: null,
  config: null,
  result: null,
  selectedCandidate: null,
  pendingRequestKey: null,
  benchmark: null,
  benchmarkIndex: 0,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const stages = ["input", "enrichment", "curation", "portrait", "discovery", "matching", "offers"];
const stageProgress = {queued: 2, input: 8, enrichment: 28, curation: 44, portrait: 57, discovery: 69, matching: 82, offers: 93, export: 98, completed: 100, degraded: 100, failed: 100, interrupted: 100};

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

function showFileModeNotice() {
  setSystemStatus("failed", "Нужен локальный сервер");
  $("#run-default").disabled = true;
  $("#show-saved").disabled = true;
  $("#run-availability").textContent = "HTML открыт как файл и не имеет доступа к API";
  $("#candidate-empty").innerHTML = `<div class="empty-mark">API</div>
    <h2>Откройте dashboard через локальный сервер</h2>
    <p>Страница <code>web/index.html</code> не работает напрямую через <code>file://</code>. Запустите <code>uvicorn web_app:app --port 8080</code> и откройте <code>http://127.0.0.1:8080/</code>.</p>`;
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
    } else if (["completed", "degraded"].includes(status) || index < currentIndex) {
      item.classList.add("done"); label.textContent = "готово";
    } else if (index === currentIndex) {
      item.classList.add("active"); label.textContent = "в работе";
    } else label.textContent = "ожидает";
  });
}

function showRunError(message, retryable = true) {
  stopClock();
  finishRunControls();
  setSystemStatus("failed", "Ошибка запуска");
  $("#progress-title").textContent = "Не удалось завершить анализ";
  $("#progress-message").textContent = message;
  $("#retry-run").hidden = !state.jobId || !retryable;
  switchView("progress");
}

function updateJob(job) {
  $("#progress-title").textContent = ["completed", "degraded"].includes(job.status) ? "Обработка завершена" : ["failed", "interrupted"].includes(job.status) ? "Запуск завершился с ошибкой" : "Агент работает";
  $("#progress-message").textContent = job.message || "Выполняем этап";
  $("#progress-bar").style.width = `${stageProgress[job.stage] || 3}%`;
  updateSteps(job.stage, job.status);
  if (job.log?.length) {
    $("#run-log-wrap").hidden = false;
    $("#run-log").textContent = job.log.join("\n");
  }
  if (["completed", "degraded"].includes(job.status)) {
    stopClock(); finishRunControls(); setSystemStatus("ready", job.status === "degraded" ? "Есть ограничения" : "Анализ завершён"); renderResult(job.result);
  } else if (["failed", "interrupted"].includes(job.status)) showRunError(job.message || "Неизвестная ошибка", job.retryable !== false);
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

function renderAudit(data) {
  $("#discovery-list").innerHTML = (data.discovery || []).map(row => `<div class="audit-row"><strong>${escapeHtml(row.handle || "без имени")}</strong><span>${escapeHtml(row.platform || "instagram")} · ${escapeHtml(row.search_query || "без запроса")} · ${escapeHtml(row.status || "неизвестно")}${row.rejection_reason ? ` · ${escapeHtml(row.rejection_reason)}` : ""}</span></div>`).join("") || "<span class='eyebrow'>Нет записей</span>";
  $("#excluded-list").innerHTML = (data.excluded || []).map(row => `<div class="audit-row"><strong>${escapeHtml(row.value || "строка")}</strong><span>${escapeHtml(row.reason)}</span></div>`).join("") || "<span class='eyebrow'>Нет записей</span>";
}

function renderResult(data) {
  state.result = data; state.selectedCandidate = null;
  if (data.source_label) $("#source-label").textContent = data.source_label;
  $("#result-kind").textContent = data.run_kind === "showcase" ? "сохранённый запуск" : "live";
  renderSidebarStats(data.stats || {}); renderFeedbackSummary(data.feedback_summary); renderPortrait(data); renderAudit(data); globalThis.CreatorScoutCandidates.render(data.candidates || []);
  const degraded = data.quality_gate?.status === "degraded";
  setSystemStatus(
    degraded ? "failed" : "ready",
    degraded ? "Готово с ограничениями" : `Готово · ${data.stats?.finalists || 0} финалистов`,
  );
  if (degraded) {
    const labels = {
      insufficient_finalists: "не набрано минимальное число финалистов",
      semantic_evaluation_unavailable: "семантическая оценка была недоступна",
      heuristic_reference_analysis: "портрет построен без LLM",
      vision_disabled: "визуальный анализ был отключён",
    };
    const reasons = (data.quality_gate?.reasons || []).map(reason => labels[reason] || reason);
    toast(reasons.length ? `Ограничения: ${reasons.join("; ")}` : "Результат требует дополнительной проверки");
  }
  switchView("candidates");
}

async function pollJob(code) {
  const payload = await api.request(`/api/runs/${state.jobId}`, {
    code, fallbackMessage: "Не удалось получить статус.",
  });
  updateJob(payload);
  return payload;
}

async function createRun(payload) {
  const code = $("#access-code").value.trim();
  if (!code && !state.config?.allow_unprotected) { toast("Введите код доступа"); $("#access-code").focus(); return; }
  state.pendingRequestKey ||= (globalThis.crypto?.randomUUID?.() || `run-${Date.now()}-${Math.random().toString(16).slice(2)}`);
  resetProgress(); startClock(); $("#run-default").disabled = true; $("#alternate-form button[type=submit]").disabled = true;
  try {
    const result = await api.request("/api/runs", {
      method: "POST", code, idempotencyKey: state.pendingRequestKey, body: payload,
      fallbackMessage: "Не удалось запустить агента.",
    });
    state.jobId = result.job_id; state.pendingRequestKey = null; const job = await pollJob(code);
    if (!["completed", "degraded", "failed", "interrupted"].includes(job.status)) state.pollTimer = setInterval(() => pollJob(code).catch(error => showRunError(error.message)), 2500);
  } catch (error) { showRunError(error.message); }
}

async function retryRun() {
  const code = $("#access-code").value.trim();
  if (!state.jobId) return;
  const previousJobId = state.jobId;
  const retryKey = globalThis.crypto?.randomUUID?.() || `retry-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  resetProgress(); startClock();
  try {
    const result = await api.request(`/api/runs/${previousJobId}/retry`, {
      method: "POST",
      code,
      idempotencyKey: retryKey,
      fallbackMessage: "Не удалось повторить запуск.",
    });
    state.jobId = result.job_id; const job = await pollJob(code);
    if (!["completed", "degraded", "failed", "interrupted"].includes(job.status)) state.pollTimer = setInterval(() => pollJob(code).catch(error => showRunError(error.message)), 2500);
  } catch (error) { showRunError(error.message); }
}

async function loadSaved({openFirst = false} = {}) {
  $("#show-saved").disabled = true;
  try {
    const code = $("#access-code").value.trim();
    let payload;
    try {
      payload = await api.request("/api/runs/latest", {
        code, fallbackMessage: "Сохранённый результат недоступен.",
      });
    } catch (error) {
      if (error.status !== 404) throw error;
      payload = await api.request("/api/showcase", {
        fallbackMessage: "Сохранённый результат недоступен.",
      });
    }
    state.jobId = payload.id || null;
    renderResult(payload.result || payload);
    if (openFirst && state.result?.candidates?.length) {
      globalThis.CreatorScoutCandidates.open(0);
    }
  } catch (error) { toast(error.message); }
  finally { $("#show-saved").disabled = false; }
}

async function loadInitialResult() {
  const isLoopback = location.hostname === "127.0.0.1" || location.hostname === "localhost";
  if (isLoopback) {
    await loadSaved();
    return;
  }
  try {
    renderResult(await api.request("/api/showcase", {
      fallbackMessage: "Сохранённый результат недоступен.",
    }));
  } catch (_error) {
    // Keep the explicit empty state when a deployment has no showcase yet.
  }
}

function setSource(type) {
  state.sourceType = type;
  $$(".switch").forEach(button => button.classList.toggle("active", button.dataset.source === type));
  $("#sheet-field").hidden = type !== "sheet"; $("#handles-field").hidden = type !== "handles";
}

async function loadConfig() {
  const config = await api.request("/api/config", {fallbackMessage: "Сервер недоступен"}); state.config = config;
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
  if (location.hostname === "127.0.0.1" || location.hostname === "localhost") {
    $("#access-code").placeholder = "Нужен только для нового запуска";
  }
}

globalThis.CreatorScoutRuntime = Object.freeze({
  state, $, $$, escapeHtml, compactNumber, platformLabel, toast,
  switchView, renderFeedbackSummary,
});
document.addEventListener("DOMContentLoaded", () => {
  if (location.protocol === "file:") {
    showFileModeNotice();
    return;
  }
  loadConfig()
    .then(loadInitialResult)
    .catch(() => { $("#run-availability").textContent = "Сервер недоступен"; setSystemStatus("failed", "Сервер недоступен"); });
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
  $("#show-saved").addEventListener("click", () => loadSaved({openFirst: true}));
  $("#retry-run").addEventListener("click", retryRun);
  $("#benchmark-load").addEventListener("click", () => globalThis.CreatorScoutBenchmark.load());
  $(`.view-tab[data-view="benchmark"]`).addEventListener("click", () => globalThis.CreatorScoutBenchmark.loadModelComparison().catch(() => {}));
  $("#benchmark-prev").addEventListener("click", () => globalThis.CreatorScoutBenchmark.previous());
  $("#benchmark-next").addEventListener("click", () => globalThis.CreatorScoutBenchmark.next());
  $("#empty-show-saved").addEventListener("click", () => loadSaved({openFirst: true}));
  $$(".view-tab").forEach(button => button.addEventListener("click", () => switchView(button.dataset.view)));
  $$(".switch").forEach(button => button.addEventListener("click", () => setSource(button.dataset.source)));
  $("#alternate-form").addEventListener("submit", event => {
    event.preventDefault();
    createRun({source_type: state.sourceType, sheet_url: $("#sheet-url").value.trim(), handles: $("#handles").value.split(/\n|,/).map(value => value.trim()).filter(Boolean), target_languages: $("#languages").value.trim() || "ru", target_geography: $("#geography").value.trim() || "Russia, Kazakhstan, Belarus", benchmark_mode: $("#benchmark-mode").checked});
  });
});
