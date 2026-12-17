(function installCreditShieldHistory(global) {
  'use strict';

  const STATUS_META = {
    'Готово': { className: 'ready', keys: ['COMPLETED', 'SUCCESS', 'READY', 'DONE'] },
    'В обработке': { className: 'processing', keys: ['PROCESSING', 'PENDING', 'IN_PROGRESS', 'QUEUED'] },
    'Ограниченный ответ': { className: 'limited', keys: ['LIMITED', 'PARTIAL', 'LIMITED_RESPONSE'] },
    'Ошибка': { className: 'error', keys: ['ERROR', 'FAILED', 'FAILURE'] }
  };
  const STATUS_BY_KEY = new Map(
    Object.entries(STATUS_META).flatMap(([label, meta]) => [[label.toUpperCase(), label], ...meta.keys.map((key) => [key, label])])
  );
  const PAGE_SIZES = new Set([10, 25, 50, 100]);
  const STORAGE_PREFIX = 'cs-history-state:';
  const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

  const asElement = (root) => {
    if (root instanceof global.Element && root.matches('.cs-page--history')) return root;
    return root?.querySelector?.('.cs-page--history') || null;
  };
  const isValidDateOnly = (value) => {
    if (typeof value !== 'string' || !DATE_ONLY.test(value)) return false;
    const parsed = new Date(`${value}T00:00:00.000Z`);
    return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
  };
  const normalizePeriod = (period) => {
    if (!period || typeof period !== 'object') return null;
    const from = String(period.from || '');
    const to = String(period.to || '');
    if (!isValidDateOnly(from) || !isValidDateOnly(to) || from > to) return null;
    return { from, to };
  };
  const normalizeStatus = (value) => {
    if (value == null || value === '') return { label: 'Неизвестен', className: 'unknown', key: '' };
    const raw = String(value).trim();
    const key = raw.toUpperCase().replace(/[\s-]+/g, '_');
    const label = STATUS_BY_KEY.get(key) || STATUS_BY_KEY.get(raw.toUpperCase()) || raw;
    return {
      label,
      className: STATUS_META[label]?.className || 'unknown',
      key: STATUS_META[label] ? label : ''
    };
  };
  const parseTimestamp = (value) => {
    if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value.getTime();
    if (typeof value === 'number' && Number.isFinite(value)) return value;
    if (typeof value !== 'string' || !value.trim()) return null;
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? null : parsed;
  };
  const normalizeRecord = (record) => {
    if (!record || typeof record !== 'object') return null;
    const sourceId = record.id ?? record.requestId;
    if (sourceId == null || String(sourceId).trim() === '') return null;
    const rawId = String(sourceId).trim();
    const id = /^\d+$/.test(rawId) ? `CS-${rawId}` : rawId;
    const time = record.createdAt ?? record.created_at ?? record.requestedAt ?? null;
    const duration = record.responseTimeSeconds ?? record.response_time_seconds ?? null;
    const clarifications = record.clarificationsCount ?? record.clarifications_count ?? null;
    const parsedDuration = duration == null || duration === '' ? null : Number(duration);
    const parsedClarifications = clarifications == null || clarifications === '' ? null : Number(clarifications);
    return {
      id,
      createdAt: time,
      timestamp: parseTimestamp(time),
      status: normalizeStatus(record.status),
      clarificationsCount: Number.isFinite(parsedClarifications) && parsedClarifications >= 0 ? parsedClarifications : null,
      responseTimeSeconds: Number.isFinite(parsedDuration) && parsedDuration >= 0 ? parsedDuration : null
    };
  };
  const naturalIdCompare = (left, right) => String(left).localeCompare(String(right), 'ru', { numeric: true, sensitivity: 'base' });
  const getParts = (timestamp, timeZone) => {
    if (timestamp == null) return null;
    try {
      const date = new Date(timestamp);
      const parts = new Intl.DateTimeFormat('ru-RU', {
        timeZone,
        day: '2-digit', month: 'short', year: 'numeric',
        hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
      }).formatToParts(date);
      const numericMonth = new Intl.DateTimeFormat('ru-RU', {
        timeZone, month: '2-digit'
      }).format(date);
      return { ...Object.fromEntries(parts.map((part) => [part.type, part.value])), monthNumber: numericMonth };
    } catch {
      return null;
    }
  };
  const formatDate = (timestamp, timeZone, includeYear = false) => {
    const parts = getParts(timestamp, timeZone);
    if (!parts) return '—';
    const month = (parts.month || '').replace(/\.$/, '');
    const year = includeYear || Number(parts.year) !== new Date().getFullYear() ? ` ${parts.year}` : '';
    return `${Number(parts.day)} ${month}${year}, ${parts.hour}:${parts.minute}`;
  };
  const formatCsvDate = (timestamp, timeZone) => {
    const parts = getParts(timestamp, timeZone);
    if (!parts) return '';
    return `${parts.day}.${parts.monthNumber}.${parts.year} ${parts.hour}:${parts.minute}`;
  };
  const formatDuration = (value) => {
    if (value == null || !Number.isFinite(value) || value < 0) return '—';
    const decimal = (seconds) => seconds.toFixed(2).replace('.', ',');
    if (value >= 3600) {
      const hours = Math.floor(value / 3600);
      const minutes = Math.floor((value % 3600) / 60);
      return `${hours} ч ${minutes} мин ${decimal(value % 60)} с`;
    }
    if (value >= 60) return `${Math.floor(value / 60)} мин ${decimal(value % 60)} с`;
    return `${decimal(value)} с`;
  };
  const formatInteger = (value) => new Intl.NumberFormat('ru-RU').format(value);
  const safeCsvCell = (value) => {
    let text = value == null ? '' : String(value);
    // Prefix risky values before quoting: spreadsheet programs can evaluate formulas after import.
    if (/^[\u0000-\u0020]*[=+\-@]/.test(text)) text = `'${text}`;
    return /[;"\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const buildCsv = (records, timeZone) => {
    const header = ['ID запроса', 'Дата и время', 'Статус', 'Уточнения', 'Время обработки (с)'];
    const lines = [header, ...records.map((record) => [
      record.id,
      formatCsvDate(record.timestamp, timeZone),
      record.status.label,
      record.clarificationsCount == null ? '' : String(record.clarificationsCount),
      record.responseTimeSeconds == null ? '' : record.responseTimeSeconds.toFixed(2).replace('.', ',')
    ])];
    return `\uFEFF${lines.map((line) => line.map(safeCsvCell).join(';')).join('\r\n')}`;
  };

  function mount(root, services = {}) {
    const page = asElement(root);
    if (!page) throw new Error('CreditShield history: root должен содержать .cs-page--history.');
    if (page.__csHistoryDestroy) page.__csHistoryDestroy();

    const $ = (selector) => page.querySelector(selector);
    const elements = {
      apiState: $('[data-api-state]'), apiLabel: $('[data-api-label]'),
      periodLabel: $('[data-period-label]'), periodOpen: $('[data-period-open]'),
      periodDialog: $('[data-period-dialog]'), periodForm: $('[data-period-form]'),
      periodFrom: $('[data-period-from]'), periodTo: $('[data-period-to]'),
      periodError: $('[data-period-error]'),
      search: $('[data-search]'), status: $('[data-status]'), reset: $('[data-reset]'),
      exportButton: $('[data-export]'), sortButtons: [...page.querySelectorAll('[data-sort]')],
      rows: $('[data-rows]'), tableWrap: $('[data-table-wrap]'),
      empty: $('[data-empty]'), emptyMessage: $('[data-empty-message]'), emptyReset: $('[data-empty-reset]'),
      error: $('[data-error]'), errorMessage: $('[data-error-message]'), retry: $('[data-retry]'),
      feedback: $('[data-feedback]'), footer: $('[data-footer]'), count: $('[data-count]'),
      pageSize: $('[data-page-size]'), pagination: $('[data-pagination]')
    };
    const listenerController = new AbortController();
    let requestController = null;
    let searchTimer = 0;
    let generation = 0;
    let unsubscribeOrganization = null;
    let destroyed = false;
    let organizationId = getOrganizationId();
    let initialPeriod = normalizePeriod(services.initialPeriod ?? services.period ?? null);
    let state = {
      period: initialPeriod,
      search: '', status: '', sort: 'date', direction: -1,
      page: 1, pageSize: 10, records: [], loading: true,
      readAllowed: false, exportAllowed: false, error: null
    };

    function getOrganizationId() {
      try {
        return typeof services.getOrganizationId === 'function'
          ? services.getOrganizationId()
          : (services.organizationId ?? services.organization?.id ?? null);
      } catch { return null; }
    }
    function getStorageKey() { return `${STORAGE_PREFIX}${String(organizationId ?? 'unassigned')}`; }
    function readSavedState() {
      try {
        const raw = global.sessionStorage?.getItem(getStorageKey());
        return raw ? JSON.parse(raw) : null;
      } catch { return null; }
    }
    function saveViewState() {
      const active = page.contains(document.activeElement) ? document.activeElement : null;
      const activeType = active?.dataset?.csFocus || (active === elements.search ? 'search' : '');
      const payload = {
        period: state.period, search: state.search, status: state.status,
        sort: state.sort, direction: state.direction,
        page: state.page, pageSize: state.pageSize,
        scrollY: global.scrollY || 0, focus: activeType,
        focusRequestId: active?.closest?.('tr[data-request-id]')?.dataset.requestId
          || active?.closest?.('a[data-request-link]')?.textContent || null
      };
      try { global.sessionStorage?.setItem(getStorageKey(), JSON.stringify(payload)); } catch { /* Storage may be disabled. */ }
    }
    function restoreSavedState(saved) {
      if (!saved || typeof saved !== 'object') return;
      state.period = Object.prototype.hasOwnProperty.call(saved, 'period') ? normalizePeriod(saved.period) : initialPeriod;
      state.search = typeof saved.search === 'string' ? saved.search : '';
      state.status = ['', ...Object.keys(STATUS_META)].includes(saved.status) ? saved.status : '';
      state.sort = saved.sort === 'duration' ? 'duration' : 'date';
      state.direction = saved.direction === 1 ? 1 : -1;
      state.page = Number.isInteger(saved.page) && saved.page > 0 ? saved.page : 1;
      state.pageSize = PAGE_SIZES.has(Number(saved.pageSize)) ? Number(saved.pageSize) : 10;
      elements.search.value = state.search;
      elements.status.value = state.status;
      elements.pageSize.value = String(state.pageSize);
    }
    function applyApiStatus() {
      let value;
      try { value = typeof services.getApiStatus === 'function' ? services.getApiStatus() : services.apiStatus; }
      catch { value = null; }
      const status = typeof value === 'string' ? value : value?.state;
      const label = typeof value === 'object' && value?.label ? value.label
        : status === 'online' ? 'API работает'
          : status === 'offline' ? 'API недоступен' : 'Статус API неизвестен';
      elements.apiState.dataset.state = status === 'online' || status === 'offline' ? status : 'unknown';
      elements.apiLabel.textContent = label;
    }
    async function checkPermission(kind) {
      const direct = kind === 'read' ? services.canReadHistory : services.canExportHistory;
      if (typeof direct === 'function') return (await direct.call(services, { organizationId })) === true;
      if (typeof services.hasPermission === 'function') {
        const key = kind === 'read' ? 'requests.read' : 'requests.export';
        return (await services.hasPermission(key, { organizationId })) === true;
      }
      const permissions = services.permissions || {};
      const key = kind === 'read' ? 'readHistory' : 'exportHistory';
      return permissions[key] === true;
    }
    function setBusy(isBusy) {
      page.classList.toggle('cs-history-is-loading', isBusy);
      elements.exportButton.disabled = isBusy || !state.records.length;
      elements.search.disabled = isBusy && !state.records.length;
      elements.status.disabled = isBusy && !state.records.length;
      elements.pageSize.disabled = isBusy && !state.records.length;
      elements.reset.disabled = isBusy && !state.records.length;
    }
    function renderLoading() {
      elements.tableWrap.hidden = false;
      elements.empty.hidden = true;
      elements.error.hidden = true;
      elements.footer.hidden = true;
      elements.feedback.hidden = true;
      elements.rows.innerHTML = `
        <tr class="cs-history-skeleton-row" aria-hidden="true"><td><span></span></td><td><span></span></td><td><span></span></td><td><span></span></td><td><span></span></td><td></td></tr>
        <tr class="cs-history-skeleton-row" aria-hidden="true"><td><span></span></td><td><span></span></td><td><span></span></td><td><span></span></td><td><span></span></td><td></td></tr>
        <tr class="cs-history-skeleton-row" aria-hidden="true"><td><span></span></td><td><span></span></td><td><span></span></td><td><span></span></td><td><span></span></td><td></td></tr>`;
      setBusy(true);
    }
    function renderFailure(message, { retry = true } = {}) {
      state.loading = false;
      elements.tableWrap.hidden = true;
      elements.empty.hidden = true;
      elements.footer.hidden = true;
      elements.error.hidden = false;
      elements.errorMessage.textContent = message;
      elements.retry.hidden = !retry;
      elements.feedback.hidden = true;
      elements.exportButton.disabled = true;
      setBusy(false);
    }
    function updatePeriodLabel() {
      const period = state.period;
      if (!period) {
        elements.periodLabel.textContent = 'Весь период';
        return;
      }
      const from = new Date(`${period.from}T12:00:00.000Z`);
      const to = new Date(`${period.to}T12:00:00.000Z`);
      const sameMonth = period.from.slice(0, 7) === period.to.slice(0, 7);
      const dateFormat = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
      if (period.from === period.to) {
        elements.periodLabel.textContent = dateFormat.format(from);
      } else if (sameMonth) {
        const monthYear = new Intl.DateTimeFormat('ru-RU', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(to);
        elements.periodLabel.textContent = `${from.getUTCDate()}–${to.getUTCDate()} ${monthYear}`;
      } else {
        elements.periodLabel.textContent = `${dateFormat.format(from)} – ${dateFormat.format(to)}`;
      }
    }
    function compareNullable(left, right, direction) {
      if (left == null && right == null) return 0;
      if (left == null) return 1;
      if (right == null) return -1;
      return direction * (left - right);
    }
    function getFilteredRecords() {
      const term = state.search.trim().toLocaleLowerCase('ru-RU');
      return state.records.filter((record) => {
        if (term && !record.id.toLocaleLowerCase('ru-RU').includes(term)) return false;
        if (state.status && record.status.label !== state.status) return false;
        return true;
      }).sort((left, right) => {
        const compared = state.sort === 'date'
          ? compareNullable(left.timestamp, right.timestamp, state.direction)
          : compareNullable(left.responseTimeSeconds, right.responseTimeSeconds, state.direction);
        return compared || naturalIdCompare(right.id, left.id);
      });
    }
    function createCell(label, value, className = '') {
      const cell = document.createElement('td');
      cell.dataset.label = label;
      if (className) cell.className = className;
      if (value instanceof global.Node) cell.append(value);
      else cell.textContent = value == null ? '' : String(value);
      return cell;
    }
    function openRequest(id) {
      saveViewState();
      const path = `/requests/${encodeURIComponent(id)}`;
      if (typeof services.navigate === 'function') {
        services.navigate(path, { state: { from: '/requests', historyStateKey: getStorageKey() } });
      } else {
        global.location.assign(path);
      }
    }
    function createRecordRow(record) {
      const row = document.createElement('tr');
      row.dataset.requestId = record.id;
      row.dataset.csFocus = 'request';
      row.tabIndex = 0;
      row.setAttribute('aria-label', `Открыть запрос ${record.id}`);
      const link = document.createElement('a');
      link.href = `/requests/${encodeURIComponent(record.id)}`;
      link.textContent = record.id;
      link.dataset.requestLink = 'true';
      link.dataset.csFocus = 'request';
      row.append(createCell('ID запроса', link));
      row.append(createCell('Дата и время', formatDate(record.timestamp, timeZone)));
      const badge = document.createElement('span');
      badge.className = `cs-history-status cs-history-status--${record.status.className}`;
      badge.textContent = record.status.label;
      row.append(createCell('Статус', badge));
      row.append(createCell('Уточнения', record.clarificationsCount == null ? '—' : formatInteger(record.clarificationsCount)));
      row.append(createCell('Время обработки', formatDuration(record.responseTimeSeconds)));
      const action = document.createElement('span');
      action.className = 'cs-history-open-icon';
      action.setAttribute('aria-hidden', 'true');
      row.append(createCell('', action, 'cs-history-row-action'));
      return row;
    }
    function pageSequence(current, total) {
      if (total <= 7) return Array.from({ length: total }, (_, index) => index + 1);
      const values = new Set([1, total, current - 1, current, current + 1]);
      if (current <= 3) [2, 3, 4].forEach((value) => values.add(value));
      if (current >= total - 2) [total - 3, total - 2, total - 1].forEach((value) => values.add(value));
      const sorted = [...values].filter((value) => value >= 1 && value <= total).sort((a, b) => a - b);
      const result = [];
      sorted.forEach((value, index) => {
        if (index && value - sorted[index - 1] > 1) result.push('…');
        result.push(value);
      });
      return result;
    }
    function createPageButton(label, pageNumber, ariaLabel, current = false, disabled = false) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = String(label);
      button.setAttribute('aria-label', ariaLabel);
      button.disabled = disabled;
      if (current) button.setAttribute('aria-current', 'page');
      if (!disabled && pageNumber != null) {
        button.addEventListener('click', () => {
          state.page = pageNumber;
          renderResults({ focusPage: true });
        }, { signal: listenerController.signal });
      }
      return button;
    }
    function renderPagination(totalPages) {
      const fragment = document.createDocumentFragment();
      if (totalPages > 1) {
        fragment.append(createPageButton('‹', state.page - 1, 'Предыдущая страница', false, state.page <= 1));
        pageSequence(state.page, totalPages).forEach((item) => {
          if (item === '…') {
            const ellipsis = document.createElement('span');
            ellipsis.className = 'cs-history-page-ellipsis';
            ellipsis.textContent = '…';
            ellipsis.setAttribute('aria-hidden', 'true');
            fragment.append(ellipsis);
          } else {
            fragment.append(createPageButton(item, item, `Страница ${item}`, item === state.page));
          }
        });
        fragment.append(createPageButton('›', state.page + 1, 'Следующая страница', false, state.page >= totalPages));
      }
      elements.pagination.replaceChildren(fragment);
    }
    function renderSortIndicators() {
      elements.sortButtons.forEach((button) => {
        const key = button.dataset.sort;
        const active = key === state.sort;
        const header = button.closest('th');
        header?.setAttribute('aria-sort', active ? (state.direction === 1 ? 'ascending' : 'descending') : 'none');
        const indicator = button.querySelector('.cs-history-sort-indicator');
        if (indicator) indicator.textContent = active ? (state.direction === 1 ? '↑' : '↓') : '';
      });
    }
    function renderResults({ focusPage = false } = {}) {
      if (destroyed || state.loading || state.error) return;
      updatePeriodLabel();
      const filtered = getFilteredRecords();
      const total = filtered.length;
      const totalPages = Math.ceil(total / state.pageSize);
      state.page = totalPages ? Math.min(Math.max(1, state.page), totalPages) : 1;
      const start = (state.page - 1) * state.pageSize;
      const visible = filtered.slice(start, start + state.pageSize);
      elements.rows.replaceChildren(...visible.map(createRecordRow));
      elements.tableWrap.hidden = total === 0;
      elements.empty.hidden = total !== 0;
      elements.error.hidden = true;
      elements.footer.hidden = total === 0;
      elements.emptyMessage.textContent = total === 0
        ? (state.search.trim() || state.status ? 'По вашему запросу ничего не найдено.' : 'За выбранный период запросов нет.')
        : '';
      elements.count.textContent = `${formatInteger(start + 1)}–${formatInteger(Math.min(start + state.pageSize, total))} из ${formatInteger(total)}`;
      elements.feedback.hidden = false;
      elements.feedback.textContent = `Найдено запросов: ${formatInteger(total)}`;
      elements.exportButton.disabled = !state.exportAllowed || total === 0;
      renderPagination(totalPages);
      renderSortIndicators();
      setBusy(false);
      if (focusPage) {
        const current = elements.pagination.querySelector('[aria-current="page"]');
        current?.focus();
        elements.tableWrap.scrollIntoView({ block: 'nearest' });
      }
    }
    function renderEmptyPermission() {
      elements.rows.replaceChildren();
      elements.tableWrap.hidden = true;
      elements.footer.hidden = true;
      elements.empty.hidden = true;
      const permissionServiceAvailable = typeof services.canReadHistory === 'function'
        || typeof services.hasPermission === 'function'
        || services.permissions?.readHistory === true
        || services.permissions?.readHistory === false;
      renderFailure(permissionServiceAvailable
        ? 'Нет доступа к истории запросов для текущей организации.'
        : 'Проверка доступа и сервис истории запросов пока не подключены.', { retry: false });
    }
    function getTimeZone() {
      return services.timeZone || services.organization?.timeZone || 'UTC';
    }
    const timeZone = getTimeZone();

    async function loadRecords({ preservePage = true } = {}) {
      if (destroyed) return;
      const currentGeneration = ++generation;
      requestController?.abort();
      requestController = new AbortController();
      state.loading = true;
      state.error = null;
      if (!preservePage) state.page = 1;
      renderLoading();
      try {
        state.readAllowed = await checkPermission('read');
        if (destroyed || currentGeneration !== generation) return;
        if (!state.readAllowed) {
          state.loading = false;
          renderEmptyPermission();
          return;
        }
        if (typeof services.listRequests !== 'function') {
          throw new Error('Сервис истории запросов не подключён (services.listRequests).');
        }
        state.exportAllowed = await checkPermission('export');
        if (destroyed || currentGeneration !== generation) return;
        elements.exportButton.hidden = !state.exportAllowed;
        const response = await services.listRequests({
          organizationId,
          period: state.period ? { ...state.period } : null,
          signal: requestController.signal
        });
        if (destroyed || currentGeneration !== generation) return;
        const records = Array.isArray(response) ? response : response?.items;
        if (!Array.isArray(records)) {
          throw new TypeError('services.listRequests должен вернуть массив всех доступных записей или объект с полем items.');
        }
        state.records = records.map(normalizeRecord).filter(Boolean);
        state.loading = false;
        state.error = null;
        renderResults();
      } catch (error) {
        if (destroyed || currentGeneration !== generation || error?.name === 'AbortError') return;
        state.loading = false;
        state.error = error;
        state.records = [];
        state.exportAllowed = false;
        elements.exportButton.hidden = true;
        renderFailure(error?.message === 'Сервис истории запросов не подключён (services.listRequests).'
          ? 'Сервис истории запросов не подключён.'
          : 'Не удалось загрузить историю запросов. Проверьте соединение и повторите попытку.');
        if (typeof services.onError === 'function') services.onError(error, { scope: 'request-history', organizationId });
      }
    }

    function resetFilters() {
      global.clearTimeout(searchTimer);
      state.search = '';
      state.status = '';
      state.sort = 'date';
      state.direction = -1;
      state.page = 1;
      elements.search.value = '';
      elements.status.value = '';
      // The selected period is an independent scope, not part of this reset.
      renderResults();
    }
    function openPeriodDialog() {
      elements.periodFrom.value = state.period?.from || '';
      elements.periodTo.value = state.period?.to || '';
      elements.periodError.textContent = '';
      if (typeof elements.periodDialog.showModal === 'function') elements.periodDialog.showModal();
    }
    function closePeriodDialog() {
      if (elements.periodDialog.open) elements.periodDialog.close();
      elements.periodOpen.focus();
    }
    function applyPeriod(event) {
      event.preventDefault();
      const from = elements.periodFrom.value;
      const to = elements.periodTo.value;
      if (!from && !to) {
        state.period = null;
      } else if (!isValidDateOnly(from) || !isValidDateOnly(to)) {
        elements.periodError.textContent = 'Укажите обе даты периода.';
        return;
      } else if (from > to) {
        elements.periodError.textContent = 'Начало периода не может быть позже окончания.';
        return;
      } else {
        state.period = { from, to };
      }
      elements.periodDialog.close();
      elements.periodOpen.focus();
      loadRecords({ preservePage: false });
    }
    function clearPeriod() {
      elements.periodFrom.value = '';
      elements.periodTo.value = '';
      elements.periodError.textContent = '';
      state.period = null;
      elements.periodDialog.close();
      elements.periodOpen.focus();
      loadRecords({ preservePage: false });
    }
    async function exportCsv() {
      if (!state.exportAllowed || !state.records.length || state.loading) return;
      const exportOrganizationId = organizationId;
      try {
        const allowed = await checkPermission('export');
        if (!allowed || destroyed || exportOrganizationId !== organizationId) {
          elements.exportButton.hidden = true;
          state.exportAllowed = false;
          return;
        }
        const records = getFilteredRecords();
        if (!records.length) return;
        const csv = buildCsv(records, timeZone);
        const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
        const objectUrl = URL.createObjectURL(blob);
        const anchor = document.createElement('a');
        const from = state.period?.from || 'all';
        const to = state.period?.to || 'all';
        anchor.href = objectUrl;
        anchor.download = `CreditShield-requests-${from}-${to}.csv`;
        anchor.hidden = true;
        page.append(anchor);
        anchor.click();
        anchor.remove();
        global.setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
      } catch (error) {
        if (typeof services.onError === 'function') services.onError(error, { scope: 'request-history-export', organizationId });
        elements.feedback.hidden = false;
        elements.feedback.textContent = 'Не удалось подготовить CSV-файл. Повторите попытку.';
      }
    }

    elements.search.dataset.csFocus = 'search';
    elements.status.dataset.csFocus = 'status';
    elements.sortButtons.forEach((button) => button.dataset.csFocus = `sort-${button.dataset.sort}`);
    elements.reset.addEventListener('click', resetFilters, { signal: listenerController.signal });
    elements.emptyReset.addEventListener('click', () => { resetFilters(); elements.search.focus(); }, { signal: listenerController.signal });
    elements.retry.addEventListener('click', () => loadRecords({ preservePage: true }), { signal: listenerController.signal });
    elements.status.addEventListener('change', () => {
      state.status = elements.status.value;
      state.page = 1;
      renderResults();
    }, { signal: listenerController.signal });
    elements.search.addEventListener('input', () => {
      state.search = elements.search.value;
      global.clearTimeout(searchTimer);
      searchTimer = global.setTimeout(() => {
        state.page = 1;
        renderResults();
      }, 300);
    }, { signal: listenerController.signal });
    elements.pageSize.addEventListener('change', () => {
      const size = Number(elements.pageSize.value);
      if (!PAGE_SIZES.has(size)) return;
      state.pageSize = size;
      state.page = 1;
      renderResults();
    }, { signal: listenerController.signal });
    elements.sortButtons.forEach((button) => button.addEventListener('click', () => {
      const selected = button.dataset.sort;
      if (state.sort === selected) state.direction *= -1;
      else { state.sort = selected; state.direction = -1; }
      state.page = 1;
      renderResults();
    }, { signal: listenerController.signal }));
    elements.exportButton.addEventListener('click', exportCsv, { signal: listenerController.signal });
    elements.periodOpen.addEventListener('click', openPeriodDialog, { signal: listenerController.signal });
    page.querySelectorAll('[data-period-close]').forEach((button) => button.addEventListener('click', closePeriodDialog, { signal: listenerController.signal }));
    elements.periodForm.addEventListener('submit', applyPeriod, { signal: listenerController.signal });
    page.querySelector('[data-period-clear]').addEventListener('click', clearPeriod, { signal: listenerController.signal });
    elements.periodDialog.addEventListener('click', (event) => {
      if (event.target === elements.periodDialog) closePeriodDialog();
    }, { signal: listenerController.signal });
    elements.periodDialog.addEventListener('close', () => elements.periodOpen.focus(), { signal: listenerController.signal });
    elements.rows.addEventListener('click', (event) => {
      const row = event.target.closest('tr[data-request-id]');
      if (!row) return;
      const id = row.dataset.requestId;
      if (event.target.closest('a[data-request-link]')) {
        if (typeof services.navigate === 'function') {
          event.preventDefault();
          openRequest(id);
        } else saveViewState();
        return;
      }
      openRequest(id);
    }, { signal: listenerController.signal });
    elements.rows.addEventListener('keydown', (event) => {
      if ((event.key === 'Enter' || event.key === ' ') && event.target.matches('tr[data-request-id]')) {
        event.preventDefault();
        openRequest(event.target.dataset.requestId);
      }
    }, { signal: listenerController.signal });

    async function initialize() {
      try {
        const suppliedPeriod = typeof services.getInitialPeriod === 'function'
          ? await services.getInitialPeriod({ organizationId })
          : (services.initialPeriod ?? services.period ?? null);
        initialPeriod = normalizePeriod(suppliedPeriod);
      } catch {
        initialPeriod = null;
      }
      const saved = readSavedState();
      if (saved) restoreSavedState(saved);
      else {
        state.period = initialPeriod;
        updatePeriodLabel();
      }
      try { global.sessionStorage?.removeItem(getStorageKey()); } catch { /* Storage may be disabled. */ }
      applyApiStatus();
      await loadRecords({ preservePage: true });
      if (saved && !destroyed) {
        if (Number.isFinite(saved.scrollY)) global.scrollTo({ top: saved.scrollY, behavior: 'auto' });
        global.requestAnimationFrame(() => {
          const focusSelector = saved.focus === 'search' ? '[data-search]' : saved.focus === 'status' ? '[data-status]' : '';
          const focusTarget = focusSelector ? $(focusSelector) : (saved.focus === 'request' && saved.focusRequestId
            ? [...page.querySelectorAll('a[data-request-link]')].find((link) => link.textContent === saved.focusRequestId)
            : null);
          focusTarget?.focus({ preventScroll: true });
        });
      }
    }

    if (typeof services.onOrganizationChange === 'function') {
      unsubscribeOrganization = services.onOrganizationChange((change) => {
        const nextId = typeof change === 'string' ? change : (change?.organizationId ?? getOrganizationId());
        if (nextId === organizationId) return;
        const changeGeneration = ++generation;
        requestController?.abort();
        organizationId = nextId;
        state.records = [];
        state.search = '';
        state.status = '';
        state.sort = 'date';
        state.direction = -1;
        state.page = 1;
        state.period = null;
        initialPeriod = null;
        state.loading = true;
        state.error = null;
        state.exportAllowed = false;
        elements.search.value = '';
        elements.status.value = '';
        elements.exportButton.hidden = true;
        renderLoading();
        (async () => {
          try {
            const suppliedPeriod = typeof services.getInitialPeriod === 'function'
              ? await services.getInitialPeriod({ organizationId: nextId })
              : (services.initialPeriod ?? services.period ?? null);
            if (destroyed || changeGeneration !== generation || nextId !== organizationId) return;
            initialPeriod = normalizePeriod(suppliedPeriod);
            state.period = initialPeriod ? { ...initialPeriod } : null;
          } catch {
            if (destroyed || changeGeneration !== generation || nextId !== organizationId) return;
            initialPeriod = null;
            state.period = null;
          }
          if (!destroyed && changeGeneration === generation && nextId === organizationId) {
            loadRecords({ preservePage: false });
          }
        })();
      });
    }

    page.__csHistoryDestroy = () => {
      destroyed = true;
      generation += 1;
      global.clearTimeout(searchTimer);
      requestController?.abort();
      listenerController.abort();
      if (typeof unsubscribeOrganization === 'function') unsubscribeOrganization();
      delete page.__csHistoryDestroy;
    };

    initialize();
    return {
      reload: () => loadRecords({ preservePage: true }),
      destroy: () => page.__csHistoryDestroy?.(),
      getState: () => ({
        period: state.period ? { ...state.period } : null,
        search: state.search, status: state.status,
        sort: state.sort, direction: state.direction,
        page: state.page, pageSize: state.pageSize,
        totalRecords: state.records.length,
        canExport: state.exportAllowed
      })
    };
  }

  global.CreditShieldPages = global.CreditShieldPages || {};
  global.CreditShieldPages.history = { mount };
})(window);
