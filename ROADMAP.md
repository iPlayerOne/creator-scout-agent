# Creator Scout roadmap

## Запомненная гипотеза: selective model routing

Проверить не просто «Luna + Terra», а каскад:

1. `gpt-5.6-luna` строит карточки, портрет, оценивает очевидных
   кандидатов и пишет офферы.
2. Детерминированный router отправляет в `gpt-5.6-terra` только пограничные
   случаи: низкая confidence, противоречивые evidence, Fit около порога
   или неуверенный product fit.
3. Сравнить каскад с текущей связкой и all-Luna на одних человеческих
   метках: Precision@5, NDCG@5, false-negative rate, стоимость и latency.

Простая связка Luna-profile + Terra-judge не решает всю проблему: Luna может
отклонить профиль на pre-filter до вызова Terra. Поэтому router должен уметь
эскалировать и пограничные отклонения.

## Что осталось

- [ ] Разметить один общий blind benchmark и получить реальные quality-метрики.
- [ ] Реализовать selective routing Luna → Terra и добавить его третьей A/B-веткой.
- [ ] После восстановления Apify проверить fresh media download и сохранение
  contact sheets в persistent Docker volume.
- [ ] Провести live smoke-test YouTube Shorts. Telegram оставить optional.
- [ ] Обновить README/EVALUATION по результатам benchmark и model routing.
- [ ] Очистить worktree, сформировать понятные коммиты, выложить в новый
  нейтральный GitHub-репозиторий и подтвердить GitHub Actions.
- [ ] После этого обновить VPS-демо. Поток на VPS не должен расходовать API
  без access code.

## Сделано офлайн 24 августа

- [x] `run()` сокращён: анализ референсной базы вынесен в отдельный use case.
- [x] Нулевая/неполная выдача больше не получает ложный `quality_gate: passed`.
- [x] Артефакты и изображения записываются атомарно.
- [x] Ошибки Apify сохраняют безопасное объяснение без URL с токеном.
- [x] Добавлена защита LLM-этапов от инструкций внутри bio/caption и fail-closed
  валидация оффера.
- [x] Полный offline demo: 3 финалиста, evaluator 100/100; 97 тестов и Ruff проходят.
- [x] Cached live Luna-run без Apify: 33 референса, 3 финалиста,
  quality gate и evaluator 100/100; 46 OpenAI-запросов, оценочная стоимость $0.052702.
- [x] Discovery разделён на source strategies и тонкий coordinator; semantic
  matching отделён от deterministic fallback.
- [x] Evaluation, shortlist policy и batch state разделены; сбой одного профиля
  больше не обрушает всю пачку.
- [x] HTTP-клиент dashboard вынесен из DOM-кода без добавления frontend build step.
- [x] Кандидаты и benchmark вынесены из 635-строчного `app.js` в отдельные
  zero-build feature views; `app.js` сокращён примерно вдвое.
- [x] Docker COPY-пути покрыты тестом; удалена ссылка на отсутствующий файл.
- [x] YouTube и Telegram разнесены по независимым infrastructure adapters;
  старый импорт сохранён через тонкий compatibility-фасад.

## Осознанно отложено, а не забыто

- Отдельная worker queue + PostgreSQL нужны только при параллельных запусках.
- Автоотправка офферов не входит в безопасную границу текущего продукта.
- MCP, skills и multi-agent orchestration не добавляем без реальной внешней границы.
