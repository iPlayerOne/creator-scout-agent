(function registerCandidateView(global) {
  "use strict";
  const {state, $, $$, escapeHtml, compactNumber, platformLabel, toast, switchView, renderFeedbackSummary} = global.CreatorScoutRuntime;
  const api = global.CreatorScoutApi;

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
      const payload = await api.request("/api/feedback", {
        method: "POST",
        code,
        body: {run_id: state.result.run_id, profile_url: candidate.profile_url, decision, reason_code: reason, note: ""},
        fallbackMessage: "Не удалось сохранить решение",
      });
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

  function closeCandidateDetail() {
    const detail = $("#candidate-detail");
    detail.classList.remove("open");
    detail.hidden = true;
    $("#candidate-workspace").classList.add("detail-closed");
    state.selectedCandidate = null;
    $$(".candidate-row").forEach(item => item.classList.remove("active"));
  }
  
  function renderCandidateDetail(candidate, reveal = false) {
    const detail = $("#candidate-detail");
    detail.hidden = false;
    $("#candidate-workspace").classList.remove("detail-closed");
    const platform = String(candidate.platform || "instagram").toLowerCase();
    const engagementLabel = platform === "instagram" ? "ER" : "Реакции / просмотры";
    const image = candidate.image_url ? `<img src="${escapeHtml(candidate.image_url)}" alt="Публикации ${escapeHtml(candidate.handle)}" onerror="this.onerror=null;this.hidden=true;this.parentElement.classList.add('empty')">` : "";
    const confidence = Math.round(Number(candidate.confidence || 0) * 100);
    const componentLabels = {visual: "Визуал", content: "Контент", tone: "Подача", audience: "Аудитория"};
    const componentScores = candidate.score_breakdown?.component_scores || {};
    const completenessLabels = {
      missing_reference: "нет референса",
      missing_fit_explanation: "нет объяснения Fit",
      missing_evidence: "нет доказательств",
      missing_score_breakdown: "нет расчёта Fit",
      missing_offer: "нет готового оффера",
    };
    const completenessIssues = candidate.completeness?.issues || [];
    const completenessWarning = completenessIssues.length
      ? `<div class="completeness-warning">Карточка неполна: ${completenessIssues.map(issue => escapeHtml(completenessLabels[issue] || issue)).join(", ")}</div>`
      : "";
    const scoreBars = Object.entries(componentLabels).map(([key, label]) => {
      const value = Math.max(0, Math.min(100, Number(componentScores[key] || 0)));
      return `<div class="score-component"><span>${label}</span><i><b style="width:${value}%"></b></i><strong>${Math.round(value)}</strong></div>`;
    }).join("");
    detail.innerHTML = `
      <div class="detail-visual ${candidate.image_url ? "" : "empty"}">${image}<span class="detail-score">${escapeHtml(candidate.fit_score)}</span><button class="detail-close" id="detail-close" type="button" aria-label="Закрыть карточку">×</button></div>
      <div class="detail-body">
        <div class="detail-title"><div><h2>${escapeHtml(candidate.handle)}</h2><p>${escapeHtml(candidate.full_name || "")} · ${escapeHtml(platformLabel(platform))}</p></div><a class="detail-link" href="${escapeHtml(candidate.profile_url)}" target="_blank" rel="noopener noreferrer">Профиль ↗</a></div>
        ${completenessWarning}
        <div class="detail-metrics"><div><span>Аудитория</span><strong>${escapeHtml(compactNumber(candidate.followers))}</strong></div><div><span>${escapeHtml(engagementLabel)}</span><strong>${escapeHtml(candidate.median_engagement_pct)}%</strong></div><div><span>Уверенность</span><strong>${confidence}%</strong></div><div><span>Fit Score</span><strong>${escapeHtml(candidate.fit_score)}</strong></div></div>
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
    $("#detail-close")?.addEventListener("click", closeCandidateDetail);
    detail.classList.toggle("open", reveal);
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
    workspace.classList.add("detail-closed");
    $("#candidate-detail").hidden = true;
    $("#candidate-list").innerHTML = candidates.map((candidate, index) => {
      const platform = String(candidate.platform || "instagram").toLowerCase();
      const mediaHint = candidate.media?.status === "available"
        ? "сохранённое медиа"
        : candidate.media?.status === "remote_only" ? "внешний preview" : "медиа недоступно";
      const image = candidate.image_url ? `<img src="${escapeHtml(candidate.image_url)}" alt="" title="${escapeHtml(mediaHint)}" loading="${index > 2 ? "lazy" : "eager"}" onerror="this.onerror=null;this.hidden=true;this.parentElement.classList.add('image-missing');this.parentElement.title='Медиа не загрузилось'">` : `<span class="author-placeholder" title="${escapeHtml(mediaHint)}">нет медиа</span>`;
      const incomplete = candidate.completeness?.status === "incomplete";
      return `<button class="candidate-row ${index === state.selectedCandidate ? "active" : ""} ${incomplete ? "incomplete" : ""}" type="button" data-index="${index}">
        <span class="author-cell">${image}<span><strong>${escapeHtml(candidate.handle)}</strong><small>${escapeHtml(candidate.full_name || "Без подписи")}</small></span></span>
        <span class="platform-cell"><i class="platform-dot"></i>${escapeHtml(platformLabel(platform))}</span>
        <span class="number-cell">${escapeHtml(compactNumber(candidate.followers))}</span>
        <span class="number-cell">${escapeHtml(candidate.median_engagement_pct)}%</span>
        <span class="confidence-cell">${Math.round(Number(candidate.confidence || 0) * 100)}%</span>
        <span class="fit-cell">${escapeHtml(candidate.fit_score)}</span>
      </button>`;
    }).join("");
    $$(".candidate-row").forEach(row => row.addEventListener("click", () => openCandidate(Number(row.dataset.index))));
  }

  function openCandidate(index) {
    const candidates = state.result?.candidates || [];
    if (!candidates[index]) return;
    state.selectedCandidate = index;
    $$(".candidate-row").forEach(item => item.classList.toggle("active", Number(item.dataset.index) === index));
    renderCandidateDetail(candidates[index], true);
  }

  global.CreatorScoutCandidates = Object.freeze({render: renderCandidateRows, open: openCandidate});
})(globalThis);
