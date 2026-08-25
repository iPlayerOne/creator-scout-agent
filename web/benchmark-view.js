(function registerBenchmarkView(global) {
  "use strict";
  const {state, $, $$, escapeHtml, compactNumber, platformLabel, toast} = global.CreatorScoutRuntime;
  const api = global.CreatorScoutApi;

  function benchmarkScoreOptions(field, max, selected) {
    return Array.from({length: max + 1}, (_, value) => `<button class="score-option ${Number(selected) === value ? "active" : ""}" type="button" data-score-field="${field}" data-score="${value}">${value}</button>`).join("");
  }
  
  function benchmarkVerdict(label) {
    if (!Number.isInteger(Number(label?.relevance))) return "";
    if (Number(label.relevance) >= 2) return "yes";
    if (Number(label.relevance) === 1) return "unsure";
    return "no";
  }
  
  const quickVerdicts = {
    yes: {relevance: 3, visual_fit: 3, content_fit: 3, audience_fit: 3, product_fit: "yes", reject_reason: "none"},
    no: {relevance: 0, visual_fit: 0, content_fit: 0, audience_fit: 0, product_fit: "no", reject_reason: "insufficient_evidence"},
    unsure: {relevance: 1, visual_fit: 1, content_fit: 1, audience_fit: 1, product_fit: "unknown", reject_reason: "insufficient_evidence"},
  };
  
  function renderBenchmarkReport(payload) {
    const report = $("#benchmark-report");
    if (payload.kind === "model_comparison") {
      if (!payload.progress?.complete || !payload.summary?.arms) { report.hidden = true; return; }
      const armCard = (key, title) => {
        const metrics = payload.summary.arms[key] || {};
        const model = modelName(payload.arm_models?.[key]);
        return `<section class="ab-metric-card"><div class="ab-metric-heading"><span>${escapeHtml(title)}</span><small>${escapeHtml(model)}</small></div>
          <div class="benchmark-metrics">
            <div><span>Precision@5</span><strong>${Math.round(Number(metrics.precision_at_5 || 0) * 100)}%</strong></div>
            <div><span>NDCG@5</span><strong>${Math.round(Number(metrics.ndcg_at_5 || 0) * 100)}%</strong></div>
            <div><span>Точность шорт-листа</span><strong>${Math.round(Number(metrics.shortlist_precision || 0) * 100)}%</strong></div>
            <div><span>Найдено подходящих</span><strong>${Math.round(Number(metrics.shortlist_pool_recall || 0) * 100)}%</strong></div>
            <div><span>Пропущено подходящих</span><strong>${Math.round(Number(metrics.false_negative_rate || 0) * 100)}%</strong></div>
            <div><span>Потеряно до оценки</span><strong>${Math.round(Number(metrics.prefilter_false_negative_rate || 0) * 100)}%</strong></div>
          </div></section>`;
      };
      report.hidden = false;
      report.innerHTML = `<h3>Слепое сравнение завершено</h3><p class="benchmark-report-note">По вашей разметке в общем наборе: подходящих — ${escapeHtml(payload.summary.relevant_total || 0)}, спорных — ${escapeHtml(payload.summary.uncertain_total || 0)}.</p>
        <div class="ab-metric-grid">${armCard("baseline", "Текущая связка")}${armCard("challenger", "Challenger")}</div>`;
      return;
    }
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
  
  function modelName(models) {
    const values = [...new Set(Object.values(models || {}))];
    return values.length === 1 ? values[0] : values.join(" + ");
  }
  
  function renderModelComparison(payload) {
    const node = $("#model-comparison");
    const baseline = payload.baseline || {};
    const challenger = payload.challenger || {};
    const baselineCost = Number(baseline.usage?.estimated_usd || 0);
    const challengerCost = Number(challenger.usage?.estimated_usd || 0);
    const reduction = Number(payload.cost_reduction);
    node.hidden = false;
    node.innerHTML = `<div class="comparison-title"><div><span class="eyebrow">Model A/B</span><h2>Один набор, две конфигурации</h2></div><span>${payload.same_input_pool ? "Вход совпадает" : "Вход не совпадает"}</span></div>
      <div class="comparison-grid">
        <div><small>Текущая связка</small><strong>${escapeHtml(modelName(baseline.models))}</strong><em>${escapeHtml(baseline.counts?.finalists || 0)} финалистов · $${baselineCost.toFixed(3)}</em></div>
        <div><small>Challenger</small><strong>${escapeHtml(modelName(challenger.models))}</strong><em>${escapeHtml(challenger.counts?.finalists || 0)} финалистов · $${challengerCost.toFixed(3)}</em></div>
        <div><small>Совпадение top-5</small><strong>${escapeHtml(payload.top_k_overlap)}/${escapeHtml(payload.top_k)}</strong><em>${Number.isFinite(reduction) ? `−${Math.round(reduction * 100)}% стоимости` : "Стоимость н/д"}</em></div>
      </div><div class="comparison-footer"><p>Это сравнивает стабильность и цену, но не объявляет победителя до слепой разметки.</p>
        <button class="button button-secondary" id="comparison-benchmark-load" type="button">Разметить общий набор</button></div>`;
    $("#comparison-benchmark-load").addEventListener("click", loadComparisonBenchmark);
  }
  
  async function loadModelComparison() {
    const code = $("#access-code").value.trim();
    try {
      renderModelComparison(await api.request("/api/model-comparison/latest", {code}));
    } catch (error) {
      if (![401, 403, 404].includes(error.status)) throw error;
    }
  }
  
  function renderBenchmarkCard() {
    const payload = state.benchmark;
    const item = payload?.items?.[state.benchmarkIndex];
    if (!item) return;
    const label = item.label || {};
    const image = item.image_url ? `<img src="${escapeHtml(item.image_url)}" alt="" onerror="this.onerror=null;this.hidden=true;this.parentElement.classList.add('empty')">` : "";
    const verdict = benchmarkVerdict(label);
    const posts = (item.posts || []).map((post, index) => post.url
      ? `<a class="benchmark-post" href="${escapeHtml(post.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(post.caption || `Публикация ${index + 1}`)} ↗</a>`
      : `<div class="benchmark-post">${escapeHtml(post.caption || `Публикация ${index + 1}`)}</div>`).join("");
    $("#benchmark-card").innerHTML = `<div class="benchmark-profile">
        <div class="benchmark-image ${item.image_url ? "" : "empty"}">${image}</div>
        <h2>${escapeHtml(item.handle)}</h2><div class="profile-meta">${escapeHtml(item.full_name || "Без подписи")} · ${escapeHtml(platformLabel(item.platform))} · ${escapeHtml(compactNumber(item.followers))}</div>
        <p class="profile-bio">${escapeHtml(item.bio || "Bio отсутствует")}</p>
        <a href="${escapeHtml(item.profile_url)}" target="_blank" rel="noopener noreferrer">Открыть профиль ↗</a>
        <div class="benchmark-posts">${posts || "<span class='profile-meta'>Публикации недоступны</span>"}</div>
      </div><div class="benchmark-form">
        <h3>Вы бы написали этому автору?</h3><p>Оценивайте как маркетолог бренда женской одежды. Балл и решение модели скрыты.</p>
        <div class="quick-verdicts">
          <button class="quick-verdict yes ${verdict === "yes" ? "active" : ""}" type="button" data-verdict="yes" aria-label="Подходит" title="Подходит">✓</button>
          <button class="quick-verdict no ${verdict === "no" ? "active" : ""}" type="button" data-verdict="no" aria-label="Не подходит" title="Не подходит">×</button>
          <button class="quick-verdict unsure ${verdict === "unsure" ? "active" : ""}" type="button" data-verdict="unsure" aria-label="Не уверен" title="Не уверен">?</button>
        </div>
        <div class="benchmark-selects"><label><span>Product fit</span><select id="benchmark-product-fit"><option value="unknown">Недостаточно данных</option><option value="yes">Да</option><option value="no">Нет</option></select></label>
        <label><span>Причина отклонения</span><select id="benchmark-reject-reason"><option value="none">Нет</option><option value="wrong_aesthetic">Визуал</option><option value="wrong_content">Контент</option><option value="wrong_audience">Аудитория</option><option value="wrong_product_fit">Продукт</option><option value="corporate_or_shop">Бренд/магазин</option><option value="insufficient_evidence">Мало данных</option><option value="other">Другое</option></select></label></div>
        <details class="benchmark-advanced"><summary>Детальная оценка, необязательно</summary>
          <div class="score-field"><span>Общая релевантность <small>0 — нет, 3 — идеально</small></span><div class="score-options relevance">${benchmarkScoreOptions("relevance", 3, label.relevance)}</div></div>
          <div class="score-field"><span>Визуальное соответствие <small>0–4</small></span><div class="score-options">${benchmarkScoreOptions("visual_fit", 4, label.visual_fit)}</div></div>
          <div class="score-field"><span>Контент и подача <small>0–4</small></span><div class="score-options">${benchmarkScoreOptions("content_fit", 4, label.content_fit)}</div></div>
          <div class="score-field"><span>Соответствие аудитории <small>0–4</small></span><div class="score-options">${benchmarkScoreOptions("audience_fit", 4, label.audience_fit)}</div></div>
        </details>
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
    $$(".quick-verdict", $("#benchmark-card")).forEach(button => button.addEventListener("click", () => {
      $$(".quick-verdict", $("#benchmark-card")).forEach(node => node.classList.remove("active"));
      button.classList.add("active");
      const defaults = quickVerdicts[button.dataset.verdict];
      Object.entries(defaults).forEach(([field, value]) => {
        if (field === "product_fit") $("#benchmark-product-fit").value = value;
        else if (field === "reject_reason") $("#benchmark-reject-reason").value = value;
        else {
          $$(`[data-score-field="${field}"]`, $("#benchmark-card")).forEach(node => node.classList.toggle("active", Number(node.dataset.score) === value));
        }
      });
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
      const payload = await api.request(`/api/benchmark/${state.result.run_id}?annotator_id=${encodeURIComponent(annotator)}`, {
        code, fallbackMessage: "Не удалось открыть разметку",
      });
      renderBenchmark(payload);
    } catch (error) { toast(error.message); }
  }
  
  async function loadComparisonBenchmark() {
    const annotator = $("#benchmark-annotator").value.trim();
    if (!annotator) { toast("Укажите имя оценщика"); return; }
    const code = $("#access-code").value.trim();
    try {
      const payload = await api.request(`/api/model-comparison/latest/benchmark?annotator_id=${encodeURIComponent(annotator)}`, {
        code, fallbackMessage: "Не удалось открыть общий A/B-набор",
      });
      renderBenchmark(payload);
    } catch (error) { toast(error.message); }
  }
  
  async function saveBenchmarkLabel() {
    const verdict = $(".quick-verdict.active", $("#benchmark-card"));
    if (!verdict) { toast("Выберите: подходит, не подходит или не уверен"); return; }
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
      const endpoint = state.benchmark.kind === "model_comparison" ? "/api/model-comparison/labels" : "/api/benchmark/labels";
      const payload = await api.request(endpoint, {
        method: "POST", code, body, fallbackMessage: "Не удалось сохранить оценку",
      });
      renderBenchmark(payload); toast("Оценка сохранена");
    } catch (error) { toast(error.message); }
  }

  global.CreatorScoutBenchmark = Object.freeze({
    load: loadBenchmark,
    loadModelComparison,
    previous() {
      state.benchmarkIndex = Math.max(0, state.benchmarkIndex - 1);
      renderBenchmarkCard();
    },
    next() {
      const last = Math.max(0, (state.benchmark?.items?.length || 1) - 1);
      state.benchmarkIndex = Math.min(last, state.benchmarkIndex + 1);
      renderBenchmarkCard();
    },
  });
})(globalThis);
