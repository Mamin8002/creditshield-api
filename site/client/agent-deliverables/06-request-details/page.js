(function (window, document) {
  'use strict';

  const namespace = window.CreditShieldPages = window.CreditShieldPages || {};
  const DETAILS_CLASS = 'cs-page--details';
  const ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
  const BANK_FIELDS = [
    { key: 'monthlyIncome', label: 'Доход в месяц', format: 'currency' },
    { key: 'monthlyPayments', label: 'Платежи в месяц', format: 'currency' },
    { key: 'debtBurdenPercent', label: 'Долговая нагрузка', format: 'percent' }
  ];
  const AUTHOR_LABELS = Object.freeze({
    client: 'Клиент',
    creditshield: 'CreditShield',
    employee: 'Сотрудник организации'
  });
  const STATUS_LABELS = Object.freeze({
    ready: 'Готово',
    pending: 'В обработке',
    limited: 'Ограниченный ответ',
    error: 'Ошибка'
  });
  const STATUS_ALIASES = Object.freeze({
    completed: 'ready', success: 'ready', done: 'ready',
    processing: 'pending', in_progress: 'pending', queued: 'pending',
    partial: 'limited', limited_response: 'limited',
    failed: 'error', failure: 'error'
  });
  const EXPLANATION_SOURCES = Object.freeze({
    bank_confirmed: 'Решение банка',
    model_factor: 'Фактор модели'
  });
  const TECH_FIELDS = Object.freeze({
    request: new Set(['operation', 'schemaVersion', 'requestType', 'locale']),
    response: new Set(['status', 'source', 'factor', 'modelVersion', 'resultType'])
  });
  const SAFE_TECH_ENUMS = Object.freeze({
    operation: new Set(['explain', 'customer_explanation', 'read_details']),
    schemaVersion: new Set(['v1', '1.0', '1.1']),
    requestType: new Set(['initial', 'clarification']),
    locale: new Set(['ru-RU', 'en-US']),
    status: new Set(['ready', 'pending', 'limited', 'error']),
    source: new Set(['model_factor', 'saved_explanation']),
    factor: new Set(['debt_burden', 'payment_history', 'income_stability']),
    resultType: new Set(['customer_explanation', 'partial_explanation'])
  });

  const TEMPLATE = `
    <div class="cs-details__toolbar">
      <button class="cs-details__back" type="button" data-action="back">
        <span aria-hidden="true">←</span><span>История запросов</span>
      </button>
      <div class="cs-details__toolbar-meta" aria-label="Состояние сервиса">
        <span>Детали запроса</span>
      </div>
    </div>

    <div class="cs-details__state" data-role="state" role="status" aria-live="polite">
      <span class="cs-details__spinner" aria-hidden="true"></span>
      <span data-role="state-text">Загружаем запрос…</span>
      <button class="cs-details__button cs-details__button--secondary" type="button" data-action="retry" hidden>Повторить чтение</button>
      <button class="cs-details__button cs-details__button--secondary" type="button" data-action="state-back" hidden>Вернуться в историю</button>
    </div>

    <div class="cs-details__content" data-role="content" hidden>
      <div class="cs-details__title-row">
        <div class="cs-details__title-group">
          <h1>Запрос <span data-role="request-id"></span></h1>
          <button class="cs-details__icon-button" type="button" data-action="copy" aria-label="Скопировать ID запроса" title="Скопировать ID">
            <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="8" y="3" width="13" height="14" rx="3"></rect><path d="M6 8H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-2"></path></svg>
          </button>
          <span class="cs-details__status" data-role="request-status"><span class="cs-details__status-dot" aria-hidden="true"></span><span data-role="status-label"></span></span>
          <span class="cs-details__demo" data-role="demo-badge" hidden>Демо</span>
        </div>
      </div>

      <section class="cs-details__summary" aria-label="Сводка запроса">
        <div class="cs-details__facts" data-role="facts"></div>
      </section>

      <div class="cs-details__layout">
        <section class="cs-details__panel cs-details__conversation" data-role="conversation-section" aria-labelledby="cs-details-conversation-title">
          <div class="cs-details__panel-heading">
            <h2 id="cs-details-conversation-title">Диалог с клиентом</h2>
            <span class="cs-details__readonly">Только просмотр</span>
          </div>
          <div class="cs-details__thread" data-role="thread"></div>
        </section>

        <div class="cs-details__side">
          <section class="cs-details__panel cs-details__explanation" data-role="explanation-section" aria-labelledby="cs-details-explanation-title" hidden>
            <h2 id="cs-details-explanation-title">
              <svg class="cs-details__document-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M6 2.8h8l5 5V21H6z"></path><path d="M14 3v5h5M9 12h7M9 16h7"></path></svg>
              Объяснение для клиента
            </h2>
            <p class="cs-details__saved-explanation" data-role="explanation-text"></p>
            <div class="cs-details__source" data-role="explanation-source" hidden>
              <span>Источник</span>
              <strong data-role="source-label"></strong>
            </div>
          </section>

          <section class="cs-details__panel cs-details__bank" data-role="bank-section" aria-labelledby="cs-details-bank-title" hidden>
            <h2 id="cs-details-bank-title">Данные банка</h2>
            <dl class="cs-details__bank-values" data-role="bank-values"></dl>
          </section>
        </div>
      </div>

      <section class="cs-details__technical" data-role="technical-section" hidden>
        <details>
          <summary>Технические данные</summary>
          <p class="cs-details__model-version" data-role="model-version"></p>
          <div class="cs-details__technical-grid">
            <div>
              <h3>Запрос</h3>
              <pre data-role="technical-request">{}</pre>
            </div>
            <div>
              <h3>Ответ</h3>
              <pre data-role="technical-response">{}</pre>
            </div>
          </div>
        </details>
      </section>

      <div class="cs-details__actions" data-role="actions" hidden>
        <button class="cs-details__button cs-details__button--primary" type="button" data-action="print">Экспорт PDF</button>
        <span>В окне печати выберите «Сохранить как PDF».</span>
      </div>

      <p class="cs-details__notice" data-role="notice" role="status" aria-live="polite"></p>
    </div>
  `;

  function isPlainObject(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
    const prototype = Object.getPrototypeOf(value);
    return prototype === Object.prototype || prototype === null;
  }

  function safeId(value) {
    return typeof value === 'string' && ID_PATTERN.test(value) ? value : '';
  }

  function requestIdFromLocation(root) {
    const fromRoot = safeId(root && root.getAttribute('data-request-id'));
    if (fromRoot) return fromRoot;
    const match = window.location.pathname.match(/\/requests\/([^/]+)\/?$/);
    if (!match) return '';
    try {
      return safeId(decodeURIComponent(match[1]));
    } catch (error) {
      return '';
    }
  }

  function element(root, selector) {
    return root.querySelector(selector);
  }

  function setText(root, selector, value) {
    const node = element(root, selector);
    if (node) node.textContent = value == null ? '' : String(value);
    return node;
  }

  function formatCurrency(amount, currency, withCents) {
    if (typeof amount !== 'number' || !Number.isFinite(amount)) return '—';
    const code = typeof currency === 'string' && /^[A-Z]{3}$/.test(currency) ? currency : 'RUB';
    try {
      return new Intl.NumberFormat('ru-RU', {
        style: 'currency', currency: code,
        minimumFractionDigits: withCents === false ? 0 : 2,
        maximumFractionDigits: withCents === false ? 0 : 2
      }).format(amount);
    } catch (error) {
      return '—';
    }
  }

  function formatDuration(seconds) {
    if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '—';
    const decimal = (value) => value.toFixed(2).replace('.', ',');
    if (seconds >= 3600) {
      const hours = Math.floor(seconds / 3600);
      const minutes = Math.floor((seconds % 3600) / 60);
      return `${hours} ч ${minutes} мин ${decimal(seconds % 60)} с`;
    }
    if (seconds >= 60) return `${Math.floor(seconds / 60)} мин ${decimal(seconds % 60)} с`;
    return `${decimal(seconds)} с`;
  }

  function validDate(value) {
    if (typeof value !== 'string' && typeof value !== 'number') return null;
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function formatter(options, timeZone) {
    if (typeof timeZone !== 'string' || !timeZone) return null;
    try {
      return new Intl.DateTimeFormat('ru-RU', Object.assign({}, options, { timeZone }));
    } catch (error) {
      return null;
    }
  }

  function formatCreatedAt(value, timeZone) {
    const date = validDate(value);
    const fmt = formatter({ day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }, timeZone);
    if (!date || !fmt) return '—';
    const parts = fmt.formatToParts(date).reduce((result, part) => {
      result[part.type] = part.value;
      return result;
    }, {});
    const monthNames = {
      'янв.': 'янв', 'февр.': 'фев', 'март': 'мар', 'апр.': 'апр', 'май': 'май',
      'июнь': 'июн', 'июль': 'июл', 'авг.': 'авг', 'сент.': 'сен', 'окт.': 'окт',
      'нояб.': 'ноя', 'дек.': 'дек'
    };
    const month = monthNames[parts.month] || (parts.month || '').replace(/\.$/, '');
    return `${parts.day} ${month} ${parts.year}, ${parts.hour}:${parts.minute}`;
  }

  function formatMessageTime(value, timeZone) {
    const date = validDate(value);
    const fmt = formatter({ hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }, timeZone);
    return date && fmt ? fmt.format(date) : '';
  }

  function messageDayKey(value, timeZone) {
    const date = validDate(value);
    const fmt = formatter({ year: 'numeric', month: '2-digit', day: '2-digit' }, timeZone);
    return date && fmt ? fmt.format(date) : '';
  }

  function formatMessageDay(value, timeZone) {
    const date = validDate(value);
    const fmt = formatter({ weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }, timeZone);
    return date && fmt ? fmt.format(date) : '';
  }

  function addFact(root, label, value, isCost) {
    const item = document.createElement('div');
    item.className = 'cs-details__fact';
    if (isCost) item.classList.add('cs-details__fact--cost');
    const caption = document.createElement('span');
    caption.className = 'cs-details__fact-label';
    caption.textContent = label;
    const strong = document.createElement('strong');
    strong.className = 'cs-details__fact-value';
    strong.textContent = value;
    item.append(caption, strong);
    root.append(item);
  }

  function renderFacts(root, record, permissions) {
    const factsRoot = element(root, '[data-role="facts"]');
    factsRoot.replaceChildren();
    addFact(factsRoot, 'Дата и время', formatCreatedAt(record.createdAt, record.organizationTimeZone));
    addFact(factsRoot, 'Время обработки', formatDuration(record.responseDurationSeconds));
    addFact(factsRoot, 'Уточнения', Number.isInteger(record.clarificationCount) && record.clarificationCount >= 0
      ? String(record.clarificationCount) : '—');

    if (permissions.viewBilling === true) {
      const billing = isPlainObject(record.billing) ? record.billing : null;
      addFact(factsRoot, 'Стоимость', billing
        ? formatCurrency(billing.amount, billing.currency)
        : '—', true);
    }
  }

  function safeBankValue(value, format) {
    if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '';
    if (format === 'currency') return formatCurrency(value, 'RUB', false);
    if (format === 'percent') return `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(value)} %`;
    return '';
  }

  function renderBankData(root, record, permissions) {
    const section = element(root, '[data-role="bank-section"]');
    const valuesRoot = element(root, '[data-role="bank-values"]');
    valuesRoot.replaceChildren();
    if (permissions.viewBankData !== true || !isPlainObject(record.bankData)) {
      section.hidden = true;
      return;
    }

    let rows = 0;
    BANK_FIELDS.forEach((field) => {
      const formatted = safeBankValue(record.bankData[field.key], field.format);
      if (!formatted) return;
      const row = document.createElement('div');
      row.className = 'cs-details__bank-row';
      const label = document.createElement('dt');
      label.textContent = field.label;
      const value = document.createElement('dd');
      value.textContent = formatted;
      row.append(label, value);
      valuesRoot.append(row);
      rows += 1;
    });
    section.hidden = rows === 0;
  }

  function renderExplanation(root, record, permissions) {
    const section = element(root, '[data-role="explanation-section"]');
    const source = element(root, '[data-role="explanation-source"]');
    const saved = isPlainObject(record.savedExplanation) ? record.savedExplanation : null;
    if (permissions.viewExplanation !== true) {
      section.hidden = true;
      return;
    }

    section.hidden = false;
    const message = saved && typeof saved.text === 'string' ? saved.text.trim() : '';
    const fallback = record.status === 'pending'
      ? 'Ответ ещё формируется.'
      : record.status === 'error'
        ? 'Объяснение не сформировано.'
        : 'Сохранённое объяснение для этого запроса недоступно.';
    setText(root, '[data-role="explanation-text"]', message || fallback);
    const sourceLabel = saved && EXPLANATION_SOURCES[saved.source] ? EXPLANATION_SOURCES[saved.source] : '';
    source.hidden = !sourceLabel;
    if (sourceLabel) setText(root, '[data-role="source-label"]', sourceLabel);
  }

  function normalizedMessages(record) {
    if (!Array.isArray(record.messages)) return [];
    const seen = new Set();
    return record.messages
      .filter((message) => isPlainObject(message)
        && Object.prototype.hasOwnProperty.call(AUTHOR_LABELS, message.authorType)
        && typeof message.text === 'string'
        && message.text.trim()
        && validDate(message.createdAt))
      .map((message) => ({
        id: typeof message.id === 'string' && message.id.length <= 120 ? message.id : '',
        authorType: message.authorType,
        text: message.text,
        createdAt: message.createdAt
      }))
      .filter((message) => {
        const key = message.id || `${message.authorType}|${message.createdAt}|${message.text}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      })
      .sort((left, right) => new Date(left.createdAt).getTime() - new Date(right.createdAt).getTime());
  }

  function renderMessages(root, record, permissions) {
    const thread = element(root, '[data-role="thread"]');
    thread.replaceChildren();
    if (permissions.viewMessages !== true) {
      const unavailable = document.createElement('p');
      unavailable.className = 'cs-details__empty';
      unavailable.textContent = 'Просмотр диалога недоступен для вашей роли.';
      thread.append(unavailable);
      return;
    }

    const messages = normalizedMessages(record);
    if (!messages.length) {
      const empty = document.createElement('p');
      empty.className = 'cs-details__empty';
      empty.textContent = record.clarificationCount === 0
        ? 'Уточняющих сообщений нет.'
        : 'Сообщения диалога недоступны.';
      thread.append(empty);
      return;
    }

    let lastDay = '';
    messages.forEach((message) => {
      const day = messageDayKey(message.createdAt, record.organizationTimeZone);
      if (day && day !== lastDay) {
        const separator = document.createElement('div');
        separator.className = 'cs-details__day-separator';
        separator.textContent = formatMessageDay(message.createdAt, record.organizationTimeZone);
        thread.append(separator);
        lastDay = day;
      }

      const item = document.createElement('article');
      item.className = `cs-details__message cs-details__message--${message.authorType}`;
      const bubble = document.createElement('p');
      bubble.className = 'cs-details__bubble';
      bubble.textContent = message.text;
      const meta = document.createElement('div');
      meta.className = 'cs-details__message-meta';
      const author = document.createElement('span');
      author.textContent = AUTHOR_LABELS[message.authorType];
      const time = document.createElement('time');
      time.dateTime = new Date(message.createdAt).toISOString();
      time.textContent = formatMessageTime(message.createdAt, record.organizationTimeZone) || 'Время не указано';
      meta.append(author, time);
      item.append(bubble, meta);
      thread.append(item);
    });
  }

  function isSafeTechnicalString(value, key) {
    if (typeof value !== 'string' || value.length > 80 || !value.trim()) return false;
    if (/@|bearer\s|eyJ[a-zA-Z0-9_-]{10,}|(?:api[_-]?key|token|secret|password)/i.test(value)) return false;
    if (/(?:\+?\d[\d\s().-]{8,}\d)/.test(value)) return false;
    if (/[a-f0-9]{32,}/i.test(value)) return false;
    const allowed = SAFE_TECH_ENUMS[key];
    return allowed instanceof Set && allowed.has(value);
  }

  function safeTechnicalObject(value, section) {
    const result = {};
    if (!isPlainObject(value)) return result;
    const fields = TECH_FIELDS[section];
    Object.keys(value).forEach((key) => {
      if (!fields.has(key)) return;
      const fieldValue = value[key];
      if (typeof fieldValue === 'boolean' || (typeof fieldValue === 'number' && Number.isFinite(fieldValue))) {
        if (key === 'schemaVersion' || key === 'operation' || key === 'status' || key === 'source' || key === 'factor' || key === 'resultType' || key === 'locale' || key === 'requestType' || key === 'modelVersion') return;
      }
      if (isSafeTechnicalString(fieldValue, key)) result[key] = fieldValue;
    });
    return result;
  }

  function safeModelVersion(value) {
    return typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9._+-]{0,47}$/.test(value) ? value : 'Не указана';
  }

  function renderTechnical(root, record, permissions) {
    const section = element(root, '[data-role="technical-section"]');
    const technical = isPlainObject(record.technicalData) ? record.technicalData : null;
    if (permissions.viewTechnicalData !== true || !technical) {
      section.hidden = true;
      return;
    }
    section.hidden = false;
    setText(root, '[data-role="model-version"]', `Версия модели на момент ответа · ${safeModelVersion(technical.modelVersion)}`);
    const request = safeTechnicalObject(technical.request, 'request');
    const response = safeTechnicalObject(technical.response, 'response');
    setText(root, '[data-role="technical-request"]', JSON.stringify(request, null, 2));
    setText(root, '[data-role="technical-response"]', JSON.stringify(response, null, 2));
  }

  function statusClass(status) {
    const key = String(status == null ? '' : status).trim().toLowerCase().replace(/[\s-]+/g, '_');
    const normalized = STATUS_ALIASES[key] || key;
    return Object.prototype.hasOwnProperty.call(STATUS_LABELS, normalized) ? normalized : 'unknown';
  }

  function renderRecord(root, record, requestId) {
    const permissions = isPlainObject(record.permissions) ? record.permissions : {};
    const status = statusClass(record.status);
    const normalizedRecord = { ...record, status };
    setText(root, '[data-role="request-id"]', requestId);
    setText(root, '[data-role="status-label"]', STATUS_LABELS[status] || 'Статус не определён');
    const statusNode = element(root, '[data-role="request-status"]');
    statusNode.dataset.status = status;
    element(root, '[data-role="demo-badge"]').hidden = record.isDemo !== true;

    renderFacts(root, normalizedRecord, permissions);
    renderExplanation(root, normalizedRecord, permissions);
    renderMessages(root, normalizedRecord, permissions);
    renderBankData(root, normalizedRecord, permissions);
    renderTechnical(root, normalizedRecord, permissions);

    const printAllowed = permissions.exportPdf === true && status !== 'pending';
    element(root, '[data-action="back"]').disabled = false;
    element(root, '[data-role="actions"]').hidden = !printAllowed;
    element(root, '[data-role="content"]').hidden = false;
    element(root, '[data-role="state"]').hidden = true;
  }

  function safeHistoryHref(value) {
    if (typeof value !== 'string' || !value) return '';
    try {
      const url = new URL(value, window.location.origin);
      if (url.origin !== window.location.origin || !/^\/requests\/?$/.test(url.pathname)) return '';
      const allowed = new Set(['from', 'to', 'q', 'status', 'sort', 'dir', 'size', 'page', 'period', 'scrollY', 'focusId']);
      const params = new URLSearchParams();
      url.searchParams.forEach((item, key) => {
        if (allowed.has(key) && item.length <= 300) params.set(key, item);
      });
      return `/requests${params.toString() ? `?${params.toString()}` : ''}`;
    } catch (error) {
      return '';
    }
  }

  function historyContextFromLocation(search) {
    const input = new URLSearchParams(search);
    const output = new URLSearchParams();
    ['from', 'to', 'q', 'status', 'sort', 'dir', 'size', 'page', 'period', 'scrollY', 'focusId'].forEach((key) => {
      const value = input.get(key);
      if (value !== null && value.length <= 300) output.set(key, value);
    });
    output.set('focusId', requestIdFromLocation({ getAttribute: () => '' }) || input.get('focusId') || '');
    return output.toString();
  }

  function getHistoryContext(services) {
    try {
      if (services.navigation && typeof services.navigation.getRequestHistoryContext === 'function') {
        const supplied = services.navigation.getRequestHistoryContext();
        if (supplied) return supplied;
      }
    } catch (error) {
      // Navigation context is optional; the safe /requests fallback remains available.
    }
    const state = window.history && window.history.state;
    if (state && isPlainObject(state)) {
      if (isPlainObject(state.creditShieldRequestHistory)) return state.creditShieldRequestHistory;
      if (isPlainObject(state.requestHistoryContext)) return state.requestHistoryContext;
    }
    return null;
  }

  function returnToHistory(services, requestId) {
    const context = getHistoryContext(services);
    if (services.navigation && typeof services.navigation.returnToHistory === 'function') {
      try {
        services.navigation.returnToHistory(context || { requestId });
        return;
      } catch (error) {
        // Continue through the validated fallback paths.
      }
    }

    const contextHref = context && safeHistoryHref(context.href || context.url);
    if (contextHref) {
      window.location.assign(contextHref);
      return;
    }

    const state = window.history && window.history.state;
    const cameFromHistory = state && (state.creditShieldRequestHistory || state.requestHistoryContext);
    let referrerIsHistory = false;
    try {
      const referrer = new URL(document.referrer);
      referrerIsHistory = referrer.origin === window.location.origin && /^\/requests\/?$/.test(referrer.pathname);
    } catch (error) {
      referrerIsHistory = false;
    }
    if ((cameFromHistory || referrerIsHistory) && window.history.length > 1) {
      window.history.back();
      return;
    }

    const query = historyContextFromLocation(window.location.search);
    const params = new URLSearchParams(query);
    params.set('focusId', requestId);
    window.location.assign(`/requests${params.toString() ? `?${params.toString()}` : ''}`);
  }

  function getDetailsService(services) {
    if (services && services.requests && typeof services.requests.getDetails === 'function') {
      return services.requests.getDetails.bind(services.requests);
    }
    if (services && typeof services.getRequestDetails === 'function') {
      return services.getRequestDetails.bind(services);
    }
    return null;
  }

  function isNotFoundOrForbidden(error) {
    return Boolean(error && (error.status === 403 || error.status === 404
      || error.code === 'FORBIDDEN' || error.code === 'NOT_FOUND' || error.code === 'REQUEST_UNAVAILABLE'));
  }

  function mount(root, services) {
    if (!root || typeof root.querySelector !== 'function') {
      throw new TypeError('CreditShield details.mount expects a root DOM element.');
    }

    if (typeof root.__csDetailsUnmount === 'function') root.__csDetailsUnmount();
    const serviceBag = services && typeof services === 'object' ? services : {};
    let disposed = false;
    let requestSequence = 0;
    let controller = null;
    let exportAllowed = false;
    const requestId = requestIdFromLocation(root);

    root.classList.add(DETAILS_CLASS);
    root.innerHTML = TEMPLATE;

    const backButtons = [
      element(root, '[data-action="back"]'),
      element(root, '[data-action="state-back"]')
    ];
    const retryButton = element(root, '[data-action="retry"]');
    const copyButton = element(root, '[data-action="copy"]');
    const printButton = element(root, '[data-action="print"]');
    const notice = element(root, '[data-role="notice"]');

    function showState(message, mode) {
      const state = element(root, '[data-role="state"]');
      const content = element(root, '[data-role="content"]');
      state.hidden = false;
      content.hidden = true;
      state.dataset.state = mode;
      setText(root, '[data-role="state-text"]', message);
      element(root, '[data-role="state-text"]').hidden = false;
      state.querySelector('.cs-details__spinner').hidden = mode !== 'loading';
      retryButton.hidden = mode !== 'network-error';
      element(root, '[data-action="state-back"]').hidden = mode === 'loading';
      if (mode === 'loading') {
        element(root, '[data-action="back"]').disabled = true;
      } else {
        element(root, '[data-action="back"]').disabled = false;
      }
    }

    function back() {
      returnToHistory(serviceBag, requestId);
    }

    const onBack = () => back();
    backButtons.forEach((button) => button.addEventListener('click', onBack));
    retryButton.addEventListener('click', () => load());
    copyButton.addEventListener('click', async () => {
      if (!requestId) return;
      try {
        if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') throw new Error('Clipboard unavailable');
        await navigator.clipboard.writeText(requestId);
        notice.textContent = 'ID запроса скопирован.';
      } catch (error) {
        notice.textContent = `Не удалось скопировать автоматически. Скопируйте ID вручную: ${requestId}`;
      }
    });
    printButton.addEventListener('click', () => {
      if (exportAllowed) window.print();
    });

    async function load() {
      const sequence = ++requestSequence;
      if (controller) controller.abort();
      controller = typeof AbortController === 'function' ? new AbortController() : { signal: undefined, abort() {} };
      notice.textContent = '';

      if (!requestId) {
        showState('Не удалось определить ID запроса. Вернитесь в историю и откройте запись ещё раз.', 'unavailable');
        return;
      }

      const getter = getDetailsService(serviceBag);
      if (!getter) {
        showState('Данные запроса недоступны: сервис чтения не подключён.', 'unavailable');
        return;
      }

      exportAllowed = false;
      showState('Загружаем запрос…', 'loading');
      try {
        const record = await getter(requestId, { signal: controller.signal });
        if (disposed || sequence !== requestSequence) return;
        if (!isPlainObject(record) || safeId(record.id) !== requestId) {
          showState('Запрос недоступен или у вас нет прав на его просмотр.', 'unavailable');
          return;
        }
        const permissions = isPlainObject(record.permissions) ? record.permissions : {};
        exportAllowed = permissions.exportPdf === true && record.status !== 'pending';
        renderRecord(root, record, requestId);
      } catch (error) {
        if (disposed || sequence !== requestSequence || (error && error.name === 'AbortError')) return;
        if (isNotFoundOrForbidden(error)) {
          showState('Запрос недоступен или у вас нет прав на его просмотр.', 'unavailable');
        } else {
          showState('Не удалось загрузить данные запроса. Можно безопасно повторить чтение.', 'network-error');
        }
      }
    }

    const unmount = () => {
      if (disposed) return;
      disposed = true;
      requestSequence += 1;
      if (controller) controller.abort();
      backButtons.forEach((button) => button.removeEventListener('click', onBack));
      root.replaceChildren();
      root.classList.remove(DETAILS_CLASS);
      delete root.__csDetailsUnmount;
    };
    root.__csDetailsUnmount = unmount;
    load();
    return unmount;
  }

  namespace.details = Object.assign(namespace.details || {}, { mount });
})(window, document);
