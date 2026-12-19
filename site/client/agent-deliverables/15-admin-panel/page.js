(function installCreditShieldAdmin(window, document) {
  'use strict';

  const NAV = [
    ['overview', 'Обзор'], ['applications', 'Заявки'], ['organizations', 'Организации'],
    ['tariffs', 'Тарифы'], ['finance', 'Финансы'], ['monitor', 'Мониторинг API'],
    ['support', 'Поддержка'], ['staff', 'Сотрудники'], ['keys', 'API-ключи'], ['audit', 'Журнал аудита']
  ];
  const esc = (value) => String(value == null ? '' : value).replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[char]);
  const date = (value) => {
    if (!value) return '—';
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? '—' : new Intl.DateTimeFormat('ru-RU', {
      dateStyle: 'medium', timeStyle: 'short'
    }).format(parsed);
  };
  const money = (value, currency = 'RUB') => {
    if (value == null || value === '') return '—';
    const number = Number(value);
    if (!Number.isFinite(number)) return '—';
    return new Intl.NumberFormat('ru-RU', { style: 'currency', currency, maximumFractionDigits: 2 }).format(number);
  };
  const badge = (value, type = '') => `<span class="ca-badge ${esc(type)}">${esc(value)}</span>`;
  const statusMeta = (status) => ({
    new: ['Новая', 'warning'], awaiting_info: ['Ожидает сведений', 'warning'],
    approved: ['Одобрена', 'success'], rejected: ['Отклонена', 'danger'],
    active: ['Активна', 'success'], suspended: ['Приостановлена', 'danger'],
    draft: ['Черновик', 'muted'], archived: ['Архив', 'muted'],
    issued: ['К оплате', 'warning'], overdue: ['Просрочен', 'danger'],
    paid: ['Оплачен', 'success'], void: ['Аннулирован', 'muted'],
    in_progress: ['В работе', 'warning'], waiting_for_user: ['Ожидает клиента', 'warning'],
    answered: ['Есть ответ', 'success'], resolved: ['Решено', 'success'], closed: ['Закрыто', 'muted'],
    ok: ['Норма', 'success'], degraded: ['Ошибки', 'warning'], revoked: ['Отозван', 'danger'],
    expiring: ['Истекает', 'warning'], expired: ['Истёк', 'danger']
  }[status] || [status || '—', 'muted']);
  const statusBadge = (status) => { const [label, tone] = statusMeta(status); return badge(label, tone); };
  const orgType = (type) => type === 'mfo' ? 'МФО' : 'Банк';

  function mount(host) {
    if (!host) throw new Error('Не найден контейнер административной панели.');
    let destroyed = false;
    let admin = null;
    let csrfToken = '';
    let activeSection = 'overview';
    let period = '30d';
    let query = '';
    let statusFilter = '';
    let selectedId = null;
    let currentRows = [];
    let modalState = null;
    let toastTimer = 0;
    let loadingGeneration = 0;
    const root = document.createElement('div');
    root.className = 'ca-root';
    host.replaceChildren(root);

    async function request(path, options = {}) {
      const method = String(options.method || 'GET').toUpperCase();
      const headers = { Accept: 'application/json', ...(options.headers || {}) };
      const init = { method, headers, credentials: 'same-origin', cache: 'no-store', signal: options.signal };
      if (options.body !== undefined) {
        headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(options.body);
      }
      if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
        if (!csrfToken) await getCsrf();
        headers['X-CSRF-Token'] = csrfToken;
      }
      const response = await fetch(`/_admin${path}`, init);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const error = new Error(data.detail || data.message || `Ошибка сервера (${response.status}).`);
        error.status = response.status;
        if (response.status === 401 && admin) {
          admin = null;
          renderLogin('Сессия завершена. Войдите снова.');
        }
        throw error;
      }
      return data;
    }

    async function getCsrf() {
      let lastError = null;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          const response = await fetch('/_admin/auth/csrf', {
            credentials: 'same-origin', cache: 'no-store'
          });
          const data = await response.json().catch(() => ({}));
          if (response.ok && data.csrfToken) {
            csrfToken = data.csrfToken;
            return;
          }
          const error = new Error(response.ok
            ? 'Сервер не выдал токен безопасной сессии.'
            : `Сервис подготовки сессии временно недоступен (HTTP ${response.status}).`);
          error.status = response.status;
          throw error;
        } catch (error) {
          lastError = error;
          const retryable = !error.status || [502, 503, 504].includes(error.status);
          if (!retryable || attempt === 2) throw error;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 350 * (attempt + 1)));
      }
      throw lastError || new Error('Не удалось подготовить безопасную сессию.');
    }

    function toast(message, error = false) {
      const node = root.querySelector('[data-toast]');
      if (!node) return;
      node.textContent = message;
      node.className = `ca-toast${error ? ' is-error' : ''}`;
      node.hidden = false;
      window.clearTimeout(toastTimer);
      toastTimer = window.setTimeout(() => { if (node) node.hidden = true; }, 4200);
    }

    function frame(content) {
      root.innerHTML = `<div class="ca-app">
        <aside class="ca-sidebar" data-sidebar>
          <a class="ca-brand" href="/admin" aria-label="CreditShield — администрирование"><span class="ca-mark">◆</span><span>CreditShield<small>Администрирование</small></span></a>
          <nav class="ca-nav" aria-label="Разделы платформы">${NAV.map(([id, label]) => `<button type="button" class="ca-nav-item ${activeSection === id ? 'is-active' : ''}" data-section="${id}"><span class="ca-nav-dot"></span><span>${label}</span>${id === 'applications' && root.dataset.pending ? `<i>${esc(root.dataset.pending)}</i>` : ''}</button>`).join('')}</nav>
          <div class="ca-sidebar-footer"><div class="ca-avatar">${esc((admin?.fullName || 'А').slice(0, 1).toUpperCase())}</div><div class="ca-user"><strong>${esc(admin?.fullName || 'Администратор')}</strong><span>${esc(admin?.email || '')}</span></div><button type="button" class="ca-logout" data-action="logout" title="Выйти" aria-label="Выйти">↗</button></div>
        </aside>
        <div class="ca-sidebar-shade" data-action="close-menu"></div>
        <main class="ca-main"><header class="ca-topbar"><button class="ca-mobile-menu" data-action="toggle-menu" aria-label="Открыть меню">☰</button><div><span class="ca-overline">ПЛАТФОРМА CREDITSHIELD</span><strong>${esc(NAV.find(([id]) => id === activeSection)?.[1] || 'Администрирование')}</strong></div><div class="ca-top-actions">${badge('Панель администратора', 'info')}<button class="ca-icon-button" data-action="refresh" title="Обновить">↻</button></div></header>
        <section class="ca-content" data-content>${content}</section></main>
        <div class="ca-overlay" data-overlay hidden></div><div class="ca-modal-host" data-modal-host></div>
        <div class="ca-toast" data-toast role="status" aria-live="polite" hidden></div>
      </div>`;
    }

    function renderLogin(error = '') {
      root.innerHTML = `<section class="ca-login-wrap"><div class="ca-login-card"><div class="ca-login-brand"><span class="ca-mark">◆</span><div><strong>CreditShield</strong><small>Панель администрирования</small></div></div><span class="ca-overline">ЗАЩИЩЁННЫЙ ДОСТУП</span><h1>Вход администратора</h1><p class="ca-muted">Используйте отдельную учётную запись администратора платформы.</p>
        ${error ? `<div class="ca-inline-error" role="alert">${esc(error)}</div>` : ''}
        <form data-form="login"><label>Рабочая почта<input type="email" name="email" autocomplete="username" required maxlength="320"></label><label>Пароль<input type="password" name="password" autocomplete="current-password" required maxlength="256"></label><button class="ca-primary" type="submit">Войти в панель <span>→</span></button><p class="ca-login-note">Доступ создаётся серверным администратором. Учётные записи организаций сюда не подходят.</p></form></div><a class="ca-login-back" href="/">← Вернуться на сайт</a></section>`;
    }

    function heading(title, description = '', action = '') {
      return `<div class="ca-page-heading"><div><span class="ca-overline">УПРАВЛЕНИЕ ПЛАТФОРМОЙ</span><h1>${esc(title)}</h1>${description ? `<p>${esc(description)}</p>` : ''}</div>${action}</div>`;
    }

    function table(headers, rows, empty = 'Записей пока нет.') {
      return `<div class="ca-table-wrap"><table class="ca-table"><thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows || `<tr><td colspan="${headers.length}" class="ca-empty">${esc(empty)}</td></tr>`}</tbody></table></div>`;
    }

    function filters(statusOptions = []) {
      return `<div class="ca-toolbar"><label class="ca-search"><span>⌕</span><input type="search" data-filter-query placeholder="Поиск по списку" value="${esc(query)}"></label>${statusOptions.length ? `<select data-filter-status aria-label="Фильтр по статусу"><option value="">Все статусы</option>${statusOptions.map(([value, label]) => `<option value="${esc(value)}" ${statusFilter === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}</select>` : ''}<span class="ca-toolbar-spacer"></span><button class="ca-secondary" data-action="refresh">↻ Обновить</button></div>`;
    }

    function metric(label, value, note, icon, tone = '') {
      return `<article class="ca-metric"><div class="ca-metric-top"><span>${esc(label)}</span><i class="${tone}">${icon}</i></div><strong>${esc(value)}</strong><small>${esc(note)}</small></article>`;
    }

    function barChart(points) {
      const max = Math.max(1, ...points.map((point) => point.requests || 0));
      return `<div class="ca-chart">${points.map((point) => {
        const n = point.requests || 0;
        const height = n ? Math.max(3, Math.round(n / max * 100)) : 2;
        return `<div class="ca-chart-column" title="${esc(point.date)} · ${n} запросов"><span style="height:${height}%"></span><small>${esc(point.date.slice(8))}</small></div>`;
      }).join('')}</div>`;
    }

    async function loadOverview() {
      const data = await request(`/overview?period=${period}`);
      root.dataset.pending = String(data.pendingApplications || 0);
      const errorRate = data.errorRate == null ? 'Нет данных' : `${String(data.errorRate).replace('.', ',')} %`;
      const events = (data.recentEvents || []).map((item) => `<tr><td>${date(item.createdAt)}</td><td><code>${esc(item.method)} ${esc(item.path)}</code></td><td>${item.statusCode}</td><td>${item.durationMs} мс</td><td>${statusBadge(item.statusCode >= 400 ? 'degraded' : 'ok')}</td></tr>`).join('');
      const apps = (data.applications || []).map((item) => `<tr data-open-application="${esc(item.id)}"><td>${esc(item.number)}</td><td>${esc(item.organization)}</td><td>${orgType(item.organizationType)}</td><td>${date(item.createdAt)}</td><td>${statusBadge(item.status)}</td><td><button class="ca-link-button" data-open-application="${esc(item.id)}">Открыть →</button></td></tr>`).join('');
      return `${heading('Обзор платформы', 'Операционная сводка, активность организаций и работа API.', `<select class="ca-period" data-period><option value="7d" ${period === '7d' ? 'selected' : ''}>7 дней</option><option value="30d" ${period === '30d' ? 'selected' : ''}>30 дней</option><option value="90d" ${period === '90d' ? 'selected' : ''}>90 дней</option></select>`)}
        <div class="ca-metrics-grid">${metric('Активные организации', data.activeOrganizations, 'С действующим статусом', '▦')}${metric('Заявки на подключение', data.pendingApplications, 'Ожидают решения', '✉', 'tone-blue')}${metric('Объяснения', data.explanations, `За выбранный период`, '↗')}${metric('Ошибки API', errorRate, `${data.apiErrors} из ${data.apiRequests} вызовов`, '!', 'tone-red')}</div>
        <div class="ca-overview-grid"><section class="ca-panel"><div class="ca-panel-heading"><div><h2>Запросы к API</h2><p>Фактические запросы основного API по дням</p></div><span class="ca-legend"><i></i>Запросы</span></div>${data.chart?.length ? barChart(data.chart) : '<div class="ca-empty ca-chart-empty">Событий пока нет.</div>'}</section><section class="ca-panel"><div class="ca-panel-heading"><div><h2>Состояние API</h2><p>По времени последнего зафиксированного вызова</p></div></div><div class="ca-api-state">${badge(data.apiState === 'active' ? 'Есть активность' : 'Нет недавних вызовов', data.apiState === 'active' ? 'success' : 'warning')}<strong>${date(data.lastApiEventAt)}</strong><small>Последнее событие</small></div><div class="ca-panel-foot"><span>Вызовов за период</span><b>${data.apiRequests}</b></div><div class="ca-panel-foot"><span>Зафиксировано платежей</span><b>${money(data.recordedPayments)}</b></div><div class="ca-panel-foot"><span>Счетов к оплате</span><b>${money(data.outstandingInvoices)}</b></div></section></div>
        <section class="ca-panel ca-section-panel"><div class="ca-panel-heading"><div><h2>Очередь заявок</h2><p>Новые заявки и запросы дополнительных сведений</p></div><button class="ca-secondary" data-section="applications">Все заявки →</button></div>${table(['Номер','Организация','Тип','Получена','Статус',''], apps, 'Очередь заявок пуста.')}</section>
        <section class="ca-panel ca-section-panel"><div class="ca-panel-heading"><div><h2>Последние события API</h2><p>Результаты запросов к публичным методам</p></div><button class="ca-secondary" data-section="monitor">Мониторинг →</button></div>${table(['Время','Метод','Код','Время ответа','Состояние'], events, 'Пока нет зарегистрированных API-вызовов.')}</section>`;
    }

    async function loadApplications() {
      const data = await request(`/applications${filtersQuery()}`);
      currentRows = data.items || [];
      const rows = currentRows.map((item) => `<tr data-open-application="${esc(item.id)}"><td><strong>${esc(item.number)}</strong></td><td><strong>${esc(item.organization)}</strong><small>${esc(item.email)}</small></td><td>${orgType(item.organizationType)}</td><td>${date(item.createdAt)}</td><td>${statusBadge(item.status)}</td><td><button class="ca-icon-button" data-open-application="${esc(item.id)}">→</button></td></tr>`).join('');
      return `${heading('Заявки на подключение', 'Проверяйте сведения заявителя и создавайте доступ организации после одобрения.', `<span class="ca-count-pill">${data.items.filter((item) => ['new','awaiting_info'].includes(item.status)).length} в работе</span>`)}${filters([['new','Новые'],['awaiting_info','Ожидают сведений'],['approved','Одобрены'],['rejected','Отклонены']])}<section class="ca-panel">${table(['Номер','Организация / контакт','Тип','Дата','Статус',''], rows, 'Заявок пока нет.')}</section>`;
    }

    async function loadOrganizations() {
      const data = await request(`/organizations${filtersQuery()}`);
      currentRows = data.items || [];
      const rows = currentRows.map((item) => `<tr data-open-organization="${esc(item.id)}"><td><code>${esc(item.slug)}</code></td><td><strong>${esc(item.name)}</strong><small>${esc(item.contactEmail || 'Контакт не указан')}</small></td><td>${orgType(item.type)}</td><td>${esc(item.plan?.name || 'Не назначен')}</td><td>${Number(item.requests).toLocaleString('ru-RU')}</td><td>${item.activeApiKeys}</td><td>${statusBadge(item.status)}</td><td><button class="ca-icon-button" data-open-organization="${esc(item.id)}">→</button></td></tr>`).join('');
      return `${heading('Организации', 'Единый список подключённых банков и МФО.', '<button class="ca-primary ca-small" data-action="create-organization">+ Добавить организацию</button>')}${filters([['active','Активные'],['suspended','Приостановленные']])}<section class="ca-panel">${table(['Slug','Организация','Тип','Тариф','Объяснения','API-ключи','Статус',''], rows, 'Организации ещё не созданы.')}</section>`;
    }

    async function loadTariffs() {
      const data = await request('/plans');
      currentRows = data.items || [];
      const rows = currentRows.map((item) => `<tr data-open-plan="${esc(item.id)}"><td><code>${esc(item.code)}</code></td><td><strong>${esc(item.name)}</strong><small>${esc(item.description || 'Описание не добавлено')}</small></td><td>${money(item.pricePerRequest, item.currency)}</td><td>${Number(item.includedRequests).toLocaleString('ru-RU')}</td><td>${statusBadge(item.status)}</td><td><button class="ca-icon-button" data-open-plan="${esc(item.id)}">→</button></td></tr>`).join('');
      return `${heading('Тарифы', 'Условия расчёта стоимости обращения и назначение тарифов организациям.', '<button class="ca-primary ca-small" data-action="create-plan">+ Новый тариф</button>')}<section class="ca-panel">${table(['Код','Тариф','Цена за обращение','Включено','Статус',''], rows, 'Тарифы пока не заведены.')}</section><p class="ca-callout">Цена используется при создании счёта. Изменение тарифа не пересчитывает уже выпущенные счета.</p>`;
    }

    async function loadFinance() {
      const data = await request('/finance/invoices');
      currentRows = data.items || [];
      const rows = currentRows.map((item) => `<tr data-open-invoice="${esc(item.id)}"><td><strong>${esc(item.number)}</strong><small>${esc(item.billingPeriod)}</small></td><td>${esc(item.organization)}</td><td>${Number(item.billableRequests).toLocaleString('ru-RU')}</td><td>${money(item.amount, item.currency)}</td><td>${money(item.paidAmount, item.currency)}</td><td>${date(item.dueAt)}</td><td>${statusBadge(item.status)}</td><td><button class="ca-icon-button" data-open-invoice="${esc(item.id)}">→</button></td></tr>`).join('');
      const outstanding = currentRows.filter((item) => ['issued','overdue'].includes(item.status)).reduce((sum, item) => sum + Number(item.amount) - Number(item.paidAmount), 0);
      const paid = currentRows.reduce((sum, item) => sum + Number(item.paidAmount), 0);
      return `${heading('Финансы', 'Счета рассчитываются по выбранному тарифу и фактическим объяснениям в базе.', '<button class="ca-primary ca-small" data-action="generate-invoice">+ Выставить счёт</button>')}<div class="ca-metrics-grid ca-metrics-2">${metric('Остаток к оплате', money(outstanding), 'По открытым счетам', '₽')}${metric('Получено платежей', money(paid), 'Зарегистрированные поступления', '✓')}</div><section class="ca-panel">${table(['Счёт / период','Организация','Единиц','Сумма','Оплачено','Срок','Статус',''], rows, 'Счета пока не выставлены.')}</section><p class="ca-callout">Платёжные поступления вносятся вручную с указанием банковского референса. Интеграции с банком или платёжным провайдером пока нет.</p>`;
    }

    async function loadMonitor() {
      const data = await request(`/api-monitor?period=${encodeURIComponent(period)}${statusFilter ? '&status=errors' : ''}`);
      const metrics = (data.methods || []).map((item) => `<tr><td><code>${esc(item.method)} ${esc(item.path)}</code></td><td>${item.requests}</td><td>${item.errors}</td><td>${String(item.errorRate).replace('.', ',')} %</td><td>${item.averageDurationMs} мс</td><td>${statusBadge(item.state)}</td></tr>`).join('');
      const events = (data.events || []).filter((item) => !query || `${item.organization} ${item.path} ${item.statusCode}`.toLowerCase().includes(query.toLowerCase())).map((item) => `<tr><td>${date(item.createdAt)}</td><td>${esc(item.organization)}</td><td><code>${esc(item.method)} ${esc(item.path)}</code></td><td>${item.statusCode}</td><td>${item.durationMs} мс</td></tr>`).join('');
      return `${heading('Мониторинг API', 'События фиксируются backend middleware для трёх бизнес-методов CreditShield.', `<select class="ca-period" data-period><option value="1h" ${period === '1h' ? 'selected' : ''}>1 час</option><option value="24h" ${period === '24h' ? 'selected' : ''}>24 часа</option><option value="7d" ${period === '7d' ? 'selected' : ''}>7 дней</option><option value="30d" ${period === '30d' ? 'selected' : ''}>30 дней</option></select>`)}<div class="ca-metrics-grid ca-metrics-2">${metric('Всего вызовов', data.totalRequests, 'За выбранный период', '↗')}${metric('Ошибки', data.totalErrors, 'HTTP 4xx и 5xx', '!', 'tone-red')}</div><section class="ca-panel"><div class="ca-panel-heading"><div><h2>Сводка по методам</h2><p>Группировка по HTTP-методу и пути</p></div></div>${table(['Метод','Вызовы','Ошибки','Доля ошибок','Среднее время','Состояние'], metrics, 'За выбранный период API-событий нет.')}</section><section class="ca-panel ca-section-panel"><div class="ca-panel-heading"><div><h2>Последние события</h2><p>До 200 последних запросов; тела и секреты запросов не сохраняются</p></div></div>${filters([['errors','Только ошибки']])}${table(['Время','Организация','Метод','HTTP','Время ответа'], events, 'События не найдены.')}</section>`;
    }

    async function loadSupport() {
      const data = await request(`/support${filtersQuery()}`);
      currentRows = data.items || [];
      const rows = currentRows.map((item) => `<tr data-open-support="${esc(item.id)}"><td><strong>${esc(item.number)}</strong></td><td><strong>${esc(item.subject)}</strong><small>${esc(item.category)}</small></td><td>${esc(item.organization)}</td><td>${esc(item.priority)}</td><td>${date(item.updatedAt)}</td><td>${statusBadge(item.status)}</td><td><button class="ca-icon-button" data-open-support="${esc(item.id)}">→</button></td></tr>`).join('');
      return `${heading('Поддержка', 'Обращения клиентов организаций. Можно отправить публичный ответ или внутреннюю заметку.')}${filters([['new','Новые'],['in_progress','В работе'],['waiting_for_user','Ожидают клиента'],['answered','Есть ответ'],['resolved','Решены'],['closed','Закрыты']])}<section class="ca-panel">${table(['№','Тема','Организация','Приоритет','Обновлено','Статус',''], rows, 'Обращений пока нет.')}</section>`;
    }

    async function loadStaff() {
      const data = await request(`/staff${filtersQuery()}`);
      currentRows = data.items || [];
      const rows = currentRows.map((item) => `<tr><td><strong>${esc(item.fullName)}</strong><small>${esc(item.email)}</small></td><td>${esc(item.organization)}</td><td>${esc(item.role)}</td><td>${date(item.lastLoginAt)}</td><td>${statusBadge(item.status)}</td><td><button class="ca-secondary ca-table-action" data-action="edit-staff" data-id="${esc(item.membershipId)}">Изменить</button><button class="ca-link-button" data-action="reset-password" data-id="${esc(item.userId)}">Сбросить пароль</button></td></tr>`).join('');
      return `${heading('Сотрудники', 'Управление пользователями, ролями и доступом к кабинетам организаций.', '<button class="ca-primary ca-small" data-action="create-staff">+ Добавить сотрудника</button>')}${filters([['active','Активные'],['suspended','Отключённые']])}<section class="ca-panel">${table(['Пользователь','Организация','Роль','Последний вход','Статус','Действия'], rows, 'Сотрудников ещё нет.')}</section>`;
    }

    async function loadKeys() {
      const data = await request(`/api-keys${filtersQuery()}`);
      currentRows = data.items || [];
      const rows = currentRows.map((item) => `<tr><td><strong>${esc(item.name)}</strong><small><code>${esc(item.publicId)}</code></small></td><td>${esc(item.organization)}</td><td>${esc(item.environment)}</td><td>${esc(item.scope)}</td><td>${Number(item.requestsPerMinute).toLocaleString('ru-RU')}</td><td>${date(item.expiresAt)}</td><td>${statusBadge(item.status)}</td><td>${item.status === 'active' ? `<button class="ca-link-button danger" data-action="revoke-key" data-id="${esc(item.id)}">Отозвать</button>` : '—'}</td></tr>`).join('');
      return `${heading('API-ключи', 'Глобальный список ключей интеграций по всем организациям.')}${filters([['active','Активные'],['revoked','Отозванные']])}<section class="ca-panel">${table(['Ключ','Организация','Среда','Scope','Лимит / мин','Истекает','Статус',''], rows, 'API-ключей пока нет.')}</section><p class="ca-callout">Секретные значения ключей здесь не отображаются и не хранятся в открытом виде.</p>`;
    }

    async function loadAudit() {
      const data = await request(`/audit${query ? `?q=${encodeURIComponent(query)}` : ''}`);
      const rows = (data.items || []).map((item) => `<tr><td>${date(item.createdAt)}</td><td><strong>${esc(item.actor)}</strong><small>${esc(item.email || '')}</small></td><td>${esc(item.organization || 'Платформа')}</td><td><code>${esc(item.targetType || '—')} ${esc(item.targetId || '')}</code></td><td>${esc(item.action)}</td><td><button class="ca-link-button" data-audit-detail="${esc(item.id)}">Детали</button></td></tr>`).join('');
      currentRows = data.items || [];
      return `${heading('Журнал аудита', 'История действий администраторов платформы. Секреты и пароли в журнал не записываются.')}${filters([])}<section class="ca-panel">${table(['Время','Исполнитель','Организация','Объект','Событие',''], rows, 'Событий аудита пока нет.')}</section>`;
    }

    function filtersQuery() {
      const params = new URLSearchParams();
      if (query.trim()) params.set('q', query.trim());
      if (statusFilter) params.set('status', statusFilter);
      const suffix = params.toString();
      return suffix ? `?${suffix}` : '';
    }

    async function renderSection({ preserveDrawer = false } = {}) {
      if (!admin || destroyed) return;
      const generation = ++loadingGeneration;
      try {
        let content;
        if (activeSection === 'overview') content = await loadOverview();
        else if (activeSection === 'applications') content = await loadApplications();
        else if (activeSection === 'organizations') content = await loadOrganizations();
        else if (activeSection === 'tariffs') content = await loadTariffs();
        else if (activeSection === 'finance') content = await loadFinance();
        else if (activeSection === 'monitor') content = await loadMonitor();
        else if (activeSection === 'support') content = await loadSupport();
        else if (activeSection === 'staff') content = await loadStaff();
        else if (activeSection === 'keys') content = await loadKeys();
        else content = await loadAudit();
        if (destroyed || generation !== loadingGeneration) return;
        const panel = root.querySelector('[data-content]');
        if (panel) panel.innerHTML = content;
        root.querySelectorAll('[data-section]').forEach((button) => button.classList.toggle('is-active', button.dataset.section === activeSection));
        if (!preserveDrawer) closeDrawer();
      } catch (error) {
        if (destroyed || generation !== loadingGeneration) return;
        const panel = root.querySelector('[data-content]');
        if (panel) panel.innerHTML = `${heading('Не удалось загрузить данные')}<div class="ca-panel ca-error-panel"><strong>${esc(error.message)}</strong><button class="ca-secondary" data-action="refresh">Повторить</button></div>`;
      }
    }

    function closeDrawer() {
      const overlay = root.querySelector('[data-overlay]');
      if (overlay) { overlay.hidden = true; overlay.innerHTML = ''; }
      root.querySelector('.ca-app')?.classList.remove('has-drawer');
    }

    function showDrawer(title, content) {
      const overlay = root.querySelector('[data-overlay]');
      if (!overlay) return;
      overlay.hidden = false;
      overlay.innerHTML = `<aside class="ca-drawer" role="dialog" aria-modal="true"><div class="ca-drawer-head"><div><span class="ca-overline">КАРТОЧКА ОБЪЕКТА</span><h2>${esc(title)}</h2></div><button class="ca-icon-button" data-action="close-drawer" aria-label="Закрыть">×</button></div><div class="ca-drawer-content">${content}</div></aside>`;
      root.querySelector('.ca-app')?.classList.add('has-drawer');
      overlay.querySelector('[data-action="close-drawer"]')?.focus();
    }

    function showModal(title, body, submitLabel = 'Сохранить') {
      modalState = { title, body, submitLabel };
      const hostNode = root.querySelector('[data-modal-host]');
      if (!hostNode) return;
      hostNode.innerHTML = `<div class="ca-modal-backdrop" data-action="close-modal"><section class="ca-modal" role="dialog" aria-modal="true" aria-label="${esc(title)}" data-modal><div class="ca-drawer-head"><h2>${esc(title)}</h2><button class="ca-icon-button" data-action="close-modal" aria-label="Закрыть">×</button></div><form data-form="modal">${body}<div class="ca-form-actions"><button type="button" class="ca-secondary" data-action="close-modal">Отмена</button><button class="ca-primary" type="submit">${esc(submitLabel)}</button></div><p class="ca-form-error" data-form-error role="alert"></p></form></section></div>`;
      hostNode.querySelector('input,select,textarea')?.focus();
    }

    function showCredentials(title, credentials) {
      const hostNode = root.querySelector('[data-modal-host]');
      if (!hostNode) return;
      hostNode.innerHTML = `<div class="ca-modal-backdrop"><section class="ca-modal" role="dialog" aria-modal="true"><div class="ca-drawer-head"><h2>${esc(title)}</h2></div><div class="ca-one-time-secret"><span>Логин</span><code>${esc(credentials.email)}</code><button class="ca-secondary" data-copy="${esc(credentials.email)}">Копировать</button><span>Первоначальный пароль</span><code>${esc(credentials.temporaryPassword)}</code><button class="ca-secondary" data-copy="${esc(credentials.temporaryPassword)}">Копировать</button></div><p class="ca-callout">${esc(credentials.notice || 'Скопируйте пароль сейчас: повторно получить его из системы нельзя.')}</p><div class="ca-form-actions"><button class="ca-primary" data-action="close-modal">Сохранить данные и закрыть</button></div></section></div>`;
    }

    function field(label, name, value = '', type = 'text', required = false, hint = '', constraints = {}) {
      const inputAttrs = ['min', 'max', 'step', 'pattern', 'minlength', 'maxlength', 'placeholder', 'title']
        .filter((key) => constraints[key] !== undefined)
        .map((key) => `${key}="${esc(constraints[key])}"`).join(' ');
      return `<label class="ca-field">${esc(label)}<input name="${esc(name)}" type="${esc(type)}" value="${esc(value)}" ${required ? 'required' : ''} ${inputAttrs}>${hint ? `<small>${esc(hint)}</small>` : ''}</label>`;
    }

    function selectField(label, name, options, value = '') {
      return `<label class="ca-field">${esc(label)}<select name="${esc(name)}">${options.map(([key, text]) => `<option value="${esc(key)}" ${key === value ? 'selected' : ''}>${esc(text)}</option>`).join('')}</select></label>`;
    }

    function showApplication(item) {
      showDrawer(`Заявка ${item.number}`, `<dl class="ca-kv"><dt>Организация</dt><dd>${esc(item.organization)}</dd><dt>Тип</dt><dd>${orgType(item.organizationType)}</dd><dt>Контакт</dt><dd>${esc(item.contactName)}</dd><dt>Почта</dt><dd>${esc(item.email)}</dd><dt>Телефон</dt><dd>${esc(item.phone || '—')}</dd><dt>Получена</dt><dd>${date(item.createdAt)}</dd><dt>Статус</dt><dd>${statusBadge(item.status)}</dd><dt>Сообщение</dt><dd>${esc(item.message || '—')}</dd><dt>Примечание</dt><dd>${esc(item.adminNote || '—')}</dd></dl><div class="ca-drawer-actions">${item.status !== 'approved' && item.status !== 'rejected' ? `<button class="ca-primary" data-action="approve-application" data-id="${esc(item.id)}">Одобрить и выдать доступ</button><button class="ca-secondary" data-action="request-info" data-id="${esc(item.id)}">Зафиксировать запрос сведений</button><button class="ca-danger" data-action="reject-application" data-id="${esc(item.id)}">Отклонить</button>` : ''}${item.organizationId ? `<button class="ca-secondary" data-action="open-org" data-id="${esc(item.organizationId)}">Открыть организацию</button>` : ''}</div>`);
    }

    async function openApplication(id) {
      const data = await request(`/applications/${encodeURIComponent(id)}`);
      showApplication(data.application);
    }

    async function openOrganization(id) {
      const data = await request(`/organizations/${encodeURIComponent(id)}`);
      const org = data.organization;
      const members = data.members.map((member) => `<div class="ca-member-row"><div><strong>${esc(member.fullName)}</strong><small>${esc(member.email)} · ${esc(member.role)}</small></div>${statusBadge(member.status)}</div>`).join('');
      const keys = data.apiKeys.map((key) => `<div class="ca-member-row"><div><strong>${esc(key.name)}</strong><small>${esc(key.publicId)} · ${esc(key.environment)}</small></div>${statusBadge(key.status)}</div>`).join('');
      showDrawer(org.name, `<dl class="ca-kv"><dt>ID</dt><dd><code>${esc(org.id)}</code></dd><dt>Тип</dt><dd>${orgType(org.type)}</dd><dt>Статус</dt><dd>${statusBadge(org.status)}</dd><dt>Slug</dt><dd><code>${esc(org.slug)}</code></dd><dt>Юр. название</dt><dd>${esc(org.legalName || '—')}</dd><dt>ИНН</dt><dd>${esc(org.taxId || '—')}</dd><dt>Контакт</dt><dd>${esc(org.contactEmail || '—')}</dd><dt>Тариф</dt><dd>${esc(org.plan?.name || 'Не назначен')}</dd><dt>Объяснений</dt><dd>${org.requests}</dd></dl><h3>Сотрудники</h3>${members || '<p class="ca-muted">Пользователей пока нет.</p>'}<h3>API-ключи</h3>${keys || '<p class="ca-muted">Ключей пока нет.</p>'}<div class="ca-drawer-actions"><button class="${org.status === 'active' ? 'ca-danger' : 'ca-primary'}" data-action="toggle-organization" data-id="${esc(org.id)}" data-status="${org.status}">${org.status === 'active' ? 'Приостановить организацию' : 'Возобновить организацию'}</button><button class="ca-secondary" data-action="assign-plan" data-id="${esc(org.id)}">Назначить тариф</button></div>`);
    }

    async function openInvoice(id) {
      const item = currentRows.find((row) => row.id === id);
      if (!item) return;
      showDrawer(`Счёт ${item.number}`, `<dl class="ca-kv"><dt>Организация</dt><dd>${esc(item.organization)}</dd><dt>Период</dt><dd>${esc(item.billingPeriod)}</dd><dt>Обращений</dt><dd>${item.billableRequests}</dd><dt>Ставка</dt><dd>${money(item.pricePerRequest, item.currency)}</dd><dt>Сумма</dt><dd>${money(item.amount, item.currency)}</dd><dt>Оплачено</dt><dd>${money(item.paidAmount, item.currency)}</dd><dt>Срок оплаты</dt><dd>${date(item.dueAt)}</dd><dt>Статус</dt><dd>${statusBadge(item.status)}</dd></dl><div class="ca-drawer-actions">${['issued','overdue'].includes(item.status) ? `<button class="ca-primary" data-action="record-payment" data-id="${esc(id)}">Зарегистрировать платёж</button>` : ''}</div>`);
    }

    function openPlan(id) {
      const item = currentRows.find((row) => row.id === id);
      if (!item) return;
      showDrawer(item.name, `<dl class="ca-kv"><dt>Код</dt><dd><code>${esc(item.code)}</code></dd><dt>Цена</dt><dd>${money(item.pricePerRequest, item.currency)}</dd><dt>Включено обращений</dt><dd>${item.includedRequests}</dd><dt>Статус</dt><dd>${statusBadge(item.status)}</dd><dt>Действует с</dt><dd>${date(item.effectiveFrom)}</dd><dt>Описание</dt><dd>${esc(item.description || '—')}</dd></dl><div class="ca-drawer-actions"><button class="ca-primary" data-action="edit-plan" data-id="${esc(id)}">Изменить тариф</button></div>`);
    }

    async function openSupport(id) {
      const data = await request(`/support/${encodeURIComponent(id)}`);
      const ticket = data.ticket;
      const messages = (data.messages || []).map((message) => `<article class="ca-message ${message.userVisible ? '' : 'is-internal'}"><div><strong>${esc(message.authorName)}</strong>${badge(message.userVisible ? 'Клиенту' : 'Внутренняя заметка', message.userVisible ? 'info' : 'muted')}<time>${date(message.createdAt)}</time></div><p>${esc(message.text)}</p></article>`).join('');
      showDrawer(`Обращение ${ticket.number}`, `<dl class="ca-kv"><dt>Организация</dt><dd>${esc(ticket.organization)}</dd><dt>Тема</dt><dd>${esc(ticket.subject)}</dd><dt>Приоритет</dt><dd>${esc(ticket.priority)}</dd><dt>Статус</dt><dd>${statusBadge(ticket.status)}</dd><dt>Описание</dt><dd>${esc(ticket.description)}</dd></dl><h3>Переписка</h3><div class="ca-message-list">${messages || '<p class="ca-muted">Сообщений пока нет.</p>'}</div><form data-form="support-reply" data-id="${esc(id)}" class="ca-drawer-form"><label class="ca-field">Ответ / заметка<textarea name="text" rows="4" required maxlength="5000"></textarea></label><label class="ca-checkbox"><input type="checkbox" name="userVisible" checked> Видно клиенту организации</label><button class="ca-primary" type="submit">Отправить</button></form><div class="ca-drawer-actions"><label class="ca-field">Статус<select data-support-status="${esc(id)}">${[['new','Новое'],['in_progress','В работе'],['waiting_for_user','Ожидает клиента'],['answered','Есть ответ'],['resolved','Решено'],['closed','Закрыто']].map(([value,label]) => `<option value="${value}" ${ticket.status === value ? 'selected' : ''}>${label}</option>`).join('')}</select></label></div>`);
    }

    function modalBody(kind) {
      if (kind === 'create-organization') return `<div class="ca-form-grid">${field('Название организации', 'name', '', 'text', true)}${selectField('Тип', 'organizationType', [['bank','Банк'],['mfo','МФО']], 'bank')}${field('Slug (необязательно)', 'slug')}${field('Часовой пояс', 'timeZone', 'Europe/Vienna', 'text', true)}${field('Контактная почта / логин', 'contactEmail', '', 'email', true)}${field('Имя владельца', 'ownerName', '', 'text', true)}${field('Юридическое название', 'legalName')}${field('ИНН', 'taxId')}</div>${selectField('Тариф', 'planId', [['','Без тарифа'], ...currentPlanOptions()], '')}`;
      if (kind === 'create-plan') return `<div class="ca-form-grid">${field('Код тарифа', 'code', '', 'text', true, '2–48 символов: латинские строчные буквы, цифры, дефис или подчёркивание.', { pattern: '[a-z0-9][a-z0-9_-]{1,47}', minlength: '2', maxlength: '48', placeholder: 'standard' })}${field('Название', 'name', '', 'text', true)}${field('Цена за обращение', 'pricePerRequest', '5.00', 'number', true, '', { min: '0', max: '1000000', step: '0.0001' })}${field('Включено обращений', 'includedRequests', '0', 'number', true, '', { min: '0', max: '100000000', step: '1' })}${selectField('Валюта', 'currency', [['RUB','RUB'],['EUR','EUR'],['USD','USD']], 'RUB')}${selectField('Статус', 'status', [['active','Действует'],['draft','Черновик']], 'active')}</div>${field('Описание', 'description')}`;
      if (kind === 'generate-invoice') return `<div class="ca-form-grid">${selectField('Организация', 'organizationId', currentOrgOptions(), '')}${field('Расчётный период', 'billingPeriod', new Date().toISOString().slice(0,7), 'month', true)}${field('Срок оплаты (дней)', 'dueInDays', '14', 'number', true)}</div>`;
      if (kind === 'record-payment') return `<div class="ca-form-grid">${field('Сумма платежа', 'amount', '', 'number', true)}${field('Банковский референс', 'paymentReference', '', 'text', true)}${selectField('Способ', 'paymentMethod', [['bank_transfer','Банковский перевод'],['card','Карта'],['other','Другое']], 'bank_transfer')}</div>${field('Примечание', 'note')}`;
      if (kind === 'create-staff') return `<div class="ca-form-grid">${selectField('Организация', 'organizationId', currentOrgOptions(), '')}${field('Имя сотрудника', 'fullName', '', 'text', true)}${field('Рабочая почта / логин', 'email', '', 'email', true)}${selectField('Роль', 'role', [['admin','Администратор организации'],['analyst','Аналитик'],['viewer','Наблюдатель']], 'analyst')}</div><p class="ca-callout">Будет создан отдельный пользователь и активное членство в выбранной организации. Временный пароль появится один раз после сохранения.</p>`;
      if (kind === 'request-info' || kind === 'reject-application') return `<label class="ca-field">${kind === 'request-info' ? 'Какие сведения запросить (внутренняя заметка)' : 'Причина отклонения'}<textarea name="note" rows="4" required maxlength="3000"></textarea></label>${kind === 'request-info' ? '<p class="ca-callout">Заметка будет сохранена в карточке. Автоматическая отправка письма заявителю пока не подключена.</p>' : ''}`;
      if (kind === 'approve-application') return `<div class="ca-form-grid">${field('Slug (необязательно)', 'slug')}${field('Часовой пояс', 'timeZone', 'Europe/Vienna', 'text', true)}${selectField('Тариф', 'planId', [['','Назначить позже'], ...currentPlanOptions()], '')}</div><p class="ca-callout">Будет создана организация и пользователь-владелец. Первоначальный пароль будет показан один раз после одобрения.</p>`;
      if (kind === 'assign-plan') return selectField('Тариф', 'planId', currentPlanOptions(), '');
      return '';
    }

    function currentPlanOptions() {
      return currentRows.filter((item) => item.status === 'active' && item.name).map((item) => [item.id, `${item.name} · ${money(item.pricePerRequest, item.currency)}`]);
    }
    function currentOrgOptions() {
      return currentRows.filter((item) => item.id && item.name).map((item) => [item.id, item.name]);
    }

    async function openModal(kind, id = null) {
      if (kind === 'generate-invoice') {
        const organizations = await request('/organizations');
        const previous = currentRows;
        currentRows = organizations.items || [];
        showModal('Выставить счёт', `<div class="ca-form-grid">${selectField('Организация', 'organizationId', currentOrgOptions(), '')}${field('Период', 'billingPeriod', new Date().toISOString().slice(0,7), 'month', true)}${field('Срок оплаты (дней)', 'dueInDays', '14', 'number', true)}</div>`, 'Рассчитать и выставить');
        modalState = { kind, actionId: id };
        currentRows = previous;
        return;
      }
      if (['assign-plan', 'create-organization', 'approve-application', 'edit-plan', 'create-staff'].includes(kind)) {
        const data = await request('/plans');
        const previous = currentRows;
        currentRows = data.items || [];
        if (kind === 'create-staff') {
          const organizations = await request('/organizations');
          currentRows = organizations.items || [];
          showModal('Добавить сотрудника', modalBody(kind), 'Создать доступ');
          modalState = { kind, actionId: id };
          currentRows = previous;
          return;
        }
        if (kind === 'assign-plan') {
          showModal('Назначить тариф', selectField('Тариф', 'planId', currentPlanOptions(), ''), 'Назначить');
        } else if (kind === 'edit-plan') {
          const item = currentRows.find((row) => row.id === id);
          if (!item) { currentRows = previous; return; }
          const body = `<div class="ca-form-grid">${field('Код тарифа', 'code', item.code, 'text', true, '2–48 символов: латинские строчные буквы, цифры, дефис или подчёркивание.', { pattern: '[a-z0-9][a-z0-9_-]{1,47}', minlength: '2', maxlength: '48' })}${field('Название', 'name', item.name, 'text', true)}${field('Цена за обращение', 'pricePerRequest', item.pricePerRequest, 'number', true, '', { min: '0', max: '1000000', step: '0.0001' })}${field('Включено обращений', 'includedRequests', item.includedRequests, 'number', true, '', { min: '0', max: '100000000', step: '1' })}${selectField('Валюта', 'currency', [['RUB','RUB'],['EUR','EUR'],['USD','USD']], item.currency)}${selectField('Статус', 'status', [['active','Действует'],['draft','Черновик'],['archived','Архив']], item.status)}</div>${field('Описание', 'description', item.description || '')}`;
          showModal('Изменить тариф', body, 'Сохранить тариф');
        } else {
          showModal(kind === 'create-organization' ? 'Новая организация' : 'Одобрить заявку', modalBody(kind),
            kind === 'approve-application' ? 'Одобрить и создать доступ' : 'Создать организацию');
        }
        modalState = { kind, actionId: id };
        currentRows = previous;
        return;
      }
      modalState = { kind, actionId: id };
      showModal(({ 'create-organization':'Новая организация', 'create-plan':'Новый тариф', 'record-payment':'Зарегистрировать платёж', 'request-info':'Зафиксировать запрос сведений', 'reject-application':'Отклонить заявку', 'approve-application':'Одобрить заявку' })[kind] || 'Изменить', modalBody(kind), kind === 'approve-application' ? 'Одобрить и создать доступ' : 'Подтвердить');
      modalState.kind = kind;
      modalState.actionId = id;
    }

    async function submitModal(form) {
      const kind = modalState?.kind;
      const id = modalState?.actionId;
      const values = Object.fromEntries(new FormData(form).entries());
      const body = form.querySelector('[data-form-error]');
      const btn = form.querySelector('[type="submit"]');
      btn.disabled = true;
      try {
        let result;
        if (kind === 'create-organization') {
          result = await request('/organizations', { method: 'POST', body: {
            name: values.name, slug: values.slug || null, organizationType: values.organizationType,
            timeZone: values.timeZone, contactEmail: values.contactEmail, ownerName: values.ownerName,
            legalName: values.legalName || null, taxId: values.taxId || null, planId: values.planId || null
          }});
          closeModal(); await renderSection(); showCredentials('Организация создана', result.credentials);
          toast('Организация и владелец созданы. Сохраните первоначальный пароль.');
        } else if (kind === 'create-staff') {
          result = await request('/staff', { method: 'POST', body: {
            organizationId: values.organizationId, fullName: values.fullName,
            email: values.email, role: values.role
          }});
          closeModal(); showCredentials('Сотрудник добавлен', result.credentials);
          toast('Доступ сотрудника создан. Сохраните первоначальный пароль.');
          await renderSection();
        } else if (kind === 'create-plan') {
          await request('/plans', { method: 'POST', body: {
            code: values.code, name: values.name, pricePerRequest: values.pricePerRequest,
            includedRequests: Number(values.includedRequests), currency: values.currency,
            status: values.status, description: values.description || null
          }});
          closeModal(); toast('Тариф сохранён.'); await renderSection();
        } else if (kind === 'edit-plan') {
          await request(`/plans/${encodeURIComponent(id)}`, { method: 'PATCH', body: {
            code: values.code, name: values.name, pricePerRequest: values.pricePerRequest,
            includedRequests: Number(values.includedRequests), currency: values.currency,
            status: values.status, description: values.description || null
          }});
          closeModal(); toast('Тариф обновлён.'); await renderSection();
        } else if (kind === 'generate-invoice') {
          await request('/finance/invoices/generate', { method: 'POST', body: {
            organizationId: values.organizationId, billingPeriod: values.billingPeriod, dueInDays: Number(values.dueInDays)
          }});
          closeModal(); toast('Счёт рассчитан и создан.'); await renderSection();
        } else if (kind === 'record-payment') {
          await request(`/finance/invoices/${encodeURIComponent(id)}/payments`, { method: 'POST', body: {
            amount: values.amount, paymentReference: values.paymentReference,
            paymentMethod: values.paymentMethod, note: values.note || null
          }});
          closeModal(); toast('Платёж зарегистрирован.'); await renderSection();
        } else if (kind === 'request-info') {
          await request(`/applications/${encodeURIComponent(id)}/request-info`, { method: 'POST', body: { note: values.note } });
          closeModal(); toast('Заявка переведена в статус ожидания сведений.'); closeDrawer(); await renderSection();
        } else if (kind === 'reject-application') {
          await request(`/applications/${encodeURIComponent(id)}/reject`, { method: 'POST', body: { note: values.note } });
          closeModal(); toast('Заявка отклонена.'); closeDrawer(); await renderSection();
        } else if (kind === 'approve-application') {
          result = await request(`/applications/${encodeURIComponent(id)}/approve`, { method: 'POST', body: {
            slug: values.slug || null, timeZone: values.timeZone, planId: values.planId || null
          }});
          closeModal(); closeDrawer(); await renderSection(); showCredentials('Доступ организации создан', result.credentials);
        } else if (kind === 'assign-plan') {
          await request(`/organizations/${encodeURIComponent(id)}/plan`, { method: 'PUT', body: { planId: values.planId } });
          closeModal(); toast('Тариф организации обновлён.'); await openOrganization(id);
        } else if (kind === 'edit-staff') {
          await request(`/staff/${encodeURIComponent(id)}`, { method: 'PATCH', body: {
            role: values.role, status: values.status
          }});
          closeModal(); toast('Доступ сотрудника обновлён.'); await renderSection();
        }
      } catch (error) {
        if (body) body.textContent = error.message;
        btn.disabled = false;
      }
    }

    function closeModal() {
      root.querySelector('[data-modal-host]')?.replaceChildren();
      modalState = null;
    }

    async function handleClick(event) {
      const button = event.target.closest('button,[data-open-application],[data-open-organization],[data-open-invoice],[data-open-support],[data-open-plan],[data-audit-detail]');
      if (!button) return;
      if (button.dataset.section) {
        activeSection = button.dataset.section;
        query = ''; statusFilter = ''; selectedId = null;
        history.replaceState(history.state, '', `${location.pathname}#/${activeSection}`);
        root.querySelector('.ca-app')?.classList.remove('is-menu-open');
        await renderSection(); return;
      }
      const action = button.dataset.action;
      if (action === 'toggle-menu') { root.querySelector('.ca-app')?.classList.toggle('is-menu-open'); return; }
      if (action === 'close-menu') { root.querySelector('.ca-app')?.classList.remove('is-menu-open'); return; }
      if (action === 'refresh') { await renderSection(); return; }
      if (action === 'logout') {
        try { await request('/auth/logout', { method: 'POST', body: {} }); } catch (_) { /* Session may already be expired. */ }
        admin = null; csrfToken = ''; renderLogin('Вы вышли из панели.'); return;
      }
      if (action === 'close-drawer') { closeDrawer(); return; }
      if (action === 'close-modal') { closeModal(); return; }
      if (button.dataset.openApplication) { await openApplication(button.dataset.openApplication); return; }
      if (button.dataset.openOrganization) { await openOrganization(button.dataset.openOrganization); return; }
      if (button.dataset.openInvoice) { await openInvoice(button.dataset.openInvoice); return; }
      if (button.dataset.openSupport) { await openSupport(button.dataset.openSupport); return; }
      if (button.dataset.openPlan) { openPlan(button.dataset.openPlan); return; }
      if (button.dataset.auditDetail) {
        const row = currentRows.find((item) => item.id === button.dataset.auditDetail);
        showDrawer('Событие аудита', `<pre class="ca-json">${esc(JSON.stringify(row || {}, null, 2))}</pre>`); return;
      }
      if (action === 'create-organization' || action === 'create-plan' || action === 'generate-invoice' || action === 'create-staff') { await openModal(action); return; }
      if (action === 'request-info' || action === 'reject-application' || action === 'approve-application') { await openModal(action, button.dataset.id); return; }
      if (action === 'toggle-organization') {
        const next = button.dataset.status === 'active' ? 'suspended' : 'active';
        if (!window.confirm(next === 'suspended' ? 'Приостановить доступ этой организации и её API-ключей?' : 'Возобновить организацию?')) return;
        try { await request(`/organizations/${encodeURIComponent(button.dataset.id)}`, { method: 'PATCH', body: { status: next } });
          toast(next === 'suspended' ? 'Организация приостановлена.' : 'Организация активирована.'); await renderSection();
        } catch (error) { toast(error.message, true); }
        return;
      }
      if (action === 'assign-plan' || action === 'record-payment') { await openModal(action, button.dataset.id); return; }
      if (action === 'edit-plan') { await openModal(action, button.dataset.id); return; }
      if (action === 'open-org') { await openOrganization(button.dataset.id); return; }
      if (action === 'edit-staff') {
        const row = currentRows.find((item) => item.membershipId === button.dataset.id);
        if (!row) return;
        showModal(`Доступ: ${row.fullName}`, `${selectField('Роль', 'role', [['owner','Владелец'],['admin','Администратор организации'],['analyst','Аналитик'],['viewer','Наблюдатель']], row.role)}${selectField('Статус', 'status', [['active','Активен'],['suspended','Отключён']], row.status)}`, 'Сохранить');
        modalState = { kind: 'edit-staff', actionId: button.dataset.id };
        return;
      }
      if (action === 'reset-password') {
        if (!window.confirm('Сбросить пароль сотрудника и завершить все его активные сессии?')) return;
        try { const result = await request(`/staff/${encodeURIComponent(button.dataset.id)}/reset-password`, { method: 'POST', body: {} });
          showCredentials('Новый пароль сотрудника', result); toast('Пароль сброшен, прежние сессии завершены.');
        } catch (error) { toast(error.message, true); }
        return;
      }
      if (action === 'revoke-key') {
        if (!window.confirm('Отозвать API-ключ? Интеграция этой организации перестанет его принимать.')) return;
        try { await request(`/api-keys/${encodeURIComponent(button.dataset.id)}/revoke`, { method: 'POST', body: {} });
          toast('API-ключ отозван.'); await renderSection();
        } catch (error) { toast(error.message, true); }
        return;
      }
      if (button.dataset.copy) {
        try { await navigator.clipboard.writeText(button.dataset.copy); toast('Скопировано в буфер обмена.'); }
        catch (_) { toast('Буфер обмена недоступен. Выделите значение вручную.', true); }
      }
    }

    async function handleSubmit(event) {
      const form = event.target.closest('form[data-form]');
      if (!form) return;
      event.preventDefault();
      if (form.dataset.form === 'login') {
        const data = Object.fromEntries(new FormData(form).entries());
        const button = form.querySelector('button[type="submit"]');
        button.disabled = true;
        try {
          await getCsrf();
          const result = await request('/auth/login', { method: 'POST', body: data });
          admin = result.admin;
          activeSection = 'overview';
          history.replaceState(history.state, '', `${location.pathname}#/overview`);
          frame('');
          await renderSection();
        } catch (error) { renderLogin(error.message); }
        return;
      }
      if (form.dataset.form === 'modal') { await submitModal(form); return; }
      if (form.dataset.form === 'support-reply') {
        const data = Object.fromEntries(new FormData(form).entries());
        try {
          await request(`/support/${encodeURIComponent(form.dataset.id)}/reply`, { method: 'POST', body: {
            text: data.text, userVisible: data.userVisible === 'on'
          }});
          toast(data.userVisible === 'on' ? 'Ответ отправлен организации.' : 'Внутренняя заметка сохранена.');
          await openSupport(form.dataset.id);
        } catch (error) { toast(error.message, true); }
        return;
      }
    }

    async function handleChange(event) {
      if (event.target.matches('[data-period]')) { period = event.target.value; await renderSection(); return; }
      if (event.target.matches('[data-filter-status]')) { statusFilter = event.target.value; await renderSection(); return; }
      if (event.target.matches('[data-support-status]')) {
        try { await request(`/support/${encodeURIComponent(event.target.dataset.supportStatus)}`, { method: 'PATCH', body: { status: event.target.value } });
          toast('Статус обращения изменён.'); await openSupport(event.target.dataset.supportStatus);
        } catch (error) { toast(error.message, true); }
      }
    }

    let searchTimer = 0;
    async function handleInput(event) {
      if (!event.target.matches('[data-filter-query]')) return;
      query = event.target.value;
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(() => { void renderSection(); }, 280);
    }

    function handleKey(event) {
      if (event.key === 'Escape') { closeDrawer(); closeModal(); root.querySelector('.ca-app')?.classList.remove('is-menu-open'); }
    }

    async function boot() {
      renderLogin();
      try {
        const response = await fetch('/_admin/auth/session', { credentials: 'same-origin', cache: 'no-store' });
        const data = await response.json().catch(() => ({}));
        if (response.ok && data.authenticated) {
          admin = data.admin;
          await getCsrf();
          const hash = location.hash.replace(/^#\/?/, '');
          activeSection = NAV.some(([id]) => id === hash) ? hash : 'overview';
          frame('');
          await renderSection();
        } else {
          await getCsrf();
          renderLogin();
        }
      } catch (error) { renderLogin(error.message); }
    }

    root.addEventListener('click', handleClick);
    root.addEventListener('submit', handleSubmit);
    root.addEventListener('change', handleChange);
    root.addEventListener('input', handleInput);
    root.addEventListener('keydown', handleKey);
    const handleHash = () => {
      const value = location.hash.replace(/^#\/?/, '');
      if (NAV.some(([id]) => id === value) && value !== activeSection) {
        activeSection = value; query = ''; statusFilter = ''; void renderSection();
      }
    };
    window.addEventListener('hashchange', handleHash);
    void boot();

    return function unmount() {
      destroyed = true;
      loadingGeneration += 1;
      window.clearTimeout(toastTimer);
      window.clearTimeout(searchTimer);
      window.removeEventListener('hashchange', handleHash);
      root.removeEventListener('click', handleClick);
      root.removeEventListener('submit', handleSubmit);
      root.removeEventListener('change', handleChange);
      root.removeEventListener('input', handleInput);
      root.removeEventListener('keydown', handleKey);
      host.replaceChildren();
    };
  }

  window.CreditShieldPages = window.CreditShieldPages || {};
  window.CreditShieldPages.admin = { mount };
})(window, document);
