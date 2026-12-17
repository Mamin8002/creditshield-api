(function (global) {
  'use strict';

  const namespace = global.CreditShieldPages = global.CreditShieldPages || {};

  const ENVIRONMENTS = {
    production: 'Рабочая',
    prod: 'Рабочая',
    working: 'Рабочая',
    'Рабочая': 'Рабочая',
    test: 'Тестовая',
    testing: 'Тестовая',
    'Тестовая': 'Тестовая'
  };

  const STATUSES = {
    active: { label: 'Активен', key: 'active' },
    'активен': { label: 'Активен', key: 'active' },
    expiring: { label: 'Истекает', key: 'expiring' },
    'истекает': { label: 'Истекает', key: 'expiring' },
    expired: { label: 'Истёк', key: 'expired' },
    'истёк': { label: 'Истёк', key: 'expired' },
    'истек': { label: 'Истёк', key: 'expired' },
    revoked: { label: 'Отозван', key: 'revoked' },
    'отозван': { label: 'Отозван', key: 'revoked' }
  };

  const AUDIT_LABELS = {
    created: 'Создан ключ',
    issued: 'Выпущен ключ',
    updated: 'Изменён ключ',
    rotated: 'Выполнена ротация ключа',
    revoked: 'Отозван ключ',
    key_created: 'Создан ключ',
    key_updated: 'Изменён ключ',
    key_rotated: 'Выполнена ротация ключа',
    key_revoked: 'Отозван ключ'
  };

  function mount(root, services) {
    if (!root || typeof root.replaceChildren !== 'function') {
      throw new TypeError('Для API-ключей нужен DOM-элемент root.');
    }

    services = services && typeof services === 'object' ? services : {};
    const api = services.apiKeys && typeof services.apiKeys === 'object' ? services.apiKeys : null;

    root.classList.add('cs-page--keys');
    root.innerHTML = `
      <div class="cs-keys-shell">
        <div class="cs-keys-topbar">
          <a class="cs-keys-brand" href="#" aria-label="CreditShield">
            <img src="/agent-deliverables/07-api-keys/assets/logo.svg" alt="CreditShield">
          </a>
          <span class="cs-keys-connection" data-connection data-state="disconnected" role="status">Сервис не подключён</span>
        </div>

        <div class="cs-keys-heading">
          <div>
            <h1>API-ключи</h1>
            <p>Управление доступом интеграций к API организации</p>
          </div>
          <div class="cs-keys-org" data-organization hidden></div>
        </div>

        <div class="cs-keys-notice" data-global-notice role="status" aria-live="polite" hidden></div>

        <section class="cs-keys-card" aria-labelledby="cs-keys-list-title">
          <div class="cs-keys-card-head">
            <h2 id="cs-keys-list-title">Ключи организации <span class="cs-keys-count" data-count>—</span></h2>
            <button type="button" class="cs-keys-primary" data-create>＋ Создать ключ</button>
          </div>

          <div class="cs-keys-filterbar">
            <div class="cs-keys-filter-group">
              <div class="cs-keys-segments" role="group" aria-label="Среда API">
                <button type="button" data-env-filter="" aria-pressed="true">Все</button>
                <button type="button" data-env-filter="production" aria-pressed="false">Рабочие</button>
                <button type="button" data-env-filter="test" aria-pressed="false">Тестовые</button>
              </div>
            </div>
            <label>
              <span class="cs-keys-sr-only">Фильтр по статусу</span>
              <select class="cs-keys-select" data-status-filter aria-label="Фильтр по статусу">
                <option value="">Все статусы</option>
                <option value="active">Активен</option>
                <option value="expiring">Истекает</option>
                <option value="expired">Истёк</option>
                <option value="revoked">Отозван</option>
              </select>
            </label>
          </div>

          <div class="cs-keys-table-wrap" data-table-wrap>
            <table class="cs-keys-table">
              <thead>
                <tr>
                  <th scope="col">Название и ID</th>
                  <th scope="col">Среда</th>
                  <th scope="col">Права</th>
                  <th scope="col">Последнее использование</th>
                  <th scope="col">Действует до</th>
                  <th scope="col">Статус</th>
                  <th scope="col"><span class="cs-keys-sr-only">Действия</span></th>
                </tr>
              </thead>
              <tbody data-rows></tbody>
            </table>
          </div>

          <div class="cs-keys-loading" data-loading hidden aria-live="polite">Загружаем ключи организации…</div>
          <div class="cs-keys-empty" data-empty hidden>
            <strong>Ключей с такими параметрами нет</strong>
            <p>Смените фильтры, чтобы увидеть другие ключи организации.</p>
            <button type="button" data-reset-filters>Сбросить фильтры</button>
          </div>
          <div class="cs-keys-unavailable" data-unavailable>
            <strong data-unavailable-title>Сервис управления ключами не подключён</strong>
            <p data-unavailable-copy>Данные не запрашивались. Подключите серверный сервис API-ключей и полномочия текущего пользователя.</p>
            <button type="button" data-retry hidden>Повторить загрузку</button>
          </div>
        </section>

        <section class="cs-keys-card" aria-labelledby="cs-keys-history-title" data-history-card>
          <div class="cs-keys-history-head">
            <h2 id="cs-keys-history-title">Последние действия</h2>
            <button type="button" class="cs-keys-history-link" data-all-events>Весь журнал →</button>
          </div>
          <div data-events>
            <p class="cs-keys-empty">Журнал будет показан после подключения сервиса аудита.</p>
          </div>
        </section>
      </div>

      <dialog class="cs-keys-dialog" data-dialog aria-labelledby="cs-keys-dialog-title">
        <div class="cs-keys-dialog-inner">
          <div class="cs-keys-dialog-head">
            <h2 class="cs-keys-dialog-title" data-dialog-title id="cs-keys-dialog-title">API-ключ</h2>
            <button type="button" class="cs-keys-dialog-close" data-dialog-close aria-label="Закрыть диалог">×</button>
          </div>
          <div class="cs-keys-dialog-body" data-dialog-body></div>
        </div>
      </dialog>
    `;

    const $ = (selector, scope) => (scope || root).querySelector(selector);
    const $$ = (selector, scope) => Array.from((scope || root).querySelectorAll(selector));
    const dialog = $('[data-dialog]');
    const dialogTitle = $('[data-dialog-title]');
    const dialogBody = $('[data-dialog-body]');
    const rows = $('[data-rows]');
    const listCount = $('[data-count]');
    const notice = $('[data-global-notice]');
    const connection = $('[data-connection]');
    const unavailable = $('[data-unavailable]');
    const empty = $('[data-empty]');
    const loading = $('[data-loading]');
    const createButton = $('[data-create]');
    const allEventsButton = $('[data-all-events]');

    let organization = normalizeOrganization(services.organization);
    let permissions = Object.create(null);
    let currentKeys = [];
    let currentEvents = [];
    let environmentFilter = '';
    let statusFilter = '';
    let listRequest = 0;
    let eventRequest = 0;
    let organizationVersion = 0;
    let listController = null;
    let eventController = null;
    let organizationUnsubscribe = null;
    let dialogReturnFocus = null;
    let dialogMode = null;
    let operationBusy = false;
    let permissionStateKnown = false;
    let secretValue = '';
    let secretSaved = false;
    let afterDialogClose = null;
    let destroyed = false;
    let optionsCache = null;
    let optionsOrganizationId = null;

    const safeText = (value, fallback) => {
      if (value === null || value === undefined || value === '') return fallback || '—';
      return String(value);
    };

    function normalizeOrganization(value) {
      const source = value && typeof value === 'object' ? value : {};
      return {
        id: source.id || source.organizationId || null,
        name: source.name || source.displayName || '',
        timezone: source.timezone || source.timeZone || 'UTC'
      };
    }

    function currentOrganizationId() {
      return organization && organization.id ? organization.id : null;
    }

    function setConnection(state, label) {
      connection.dataset.state = state;
      connection.textContent = label;
    }

    function showNotice(message, kind) {
      notice.textContent = message;
      notice.dataset.kind = kind || 'info';
      notice.hidden = !message;
    }

    function clearNotice() {
      notice.textContent = '';
      notice.hidden = true;
      delete notice.dataset.kind;
    }

    function setPermissionBlock(title, description) {
      $('[data-unavailable-title]').textContent = title;
      $('[data-unavailable-copy]').textContent = description;
      unavailable.hidden = false;
      empty.hidden = true;
      loading.hidden = true;
      $('[data-table-wrap]').hidden = true;
    }

    function clearPermissionBlock() {
      unavailable.hidden = true;
      $('[data-table-wrap]').hidden = false;
    }

    function can(permission) {
      return permissions[permission] === true;
    }

    function updatePermissionUI() {
      createButton.hidden = !can('create');
      createButton.disabled = !hasApiMethod('create') || !hasApiMethod('getOptions') || !currentOrganizationId();
      createButton.title = createButton.disabled ? 'Подключите сервис выпуска и параметры ключей организации.' : '';
      allEventsButton.hidden = !can('audit');
      $('[data-history-card]').hidden = !can('audit');
      if (!can('view')) {
        if (!permissionStateKnown) {
          setPermissionBlock(
            'Проверка полномочий не подключена',
            'Список скрыт, пока кабинет не передаст серверную проверку доступа и текущую организацию.'
          );
          setConnection('disconnected', 'Сервис не подключён');
          return;
        }
        setPermissionBlock(
          'Недостаточно полномочий',
          'У вашей учётной записи нет права просматривать API-ключи этой организации. Доступ определяется сервером.'
        );
        setConnection('error', 'Нет доступа');
      }
    }

    function normalizePermissionSet(value) {
      if (!value || typeof value !== 'object') return Object.create(null);
      const source = value.apiKeys && typeof value.apiKeys === 'object' ? value.apiKeys : value;
      const result = Object.create(null);
      ['view', 'create', 'update', 'rotate', 'revoke', 'stats', 'audit'].forEach((name) => {
        result[name] = source[name] === true;
      });
      return result;
    }

    async function loadPermissions(expectedVersion) {
      const orgId = currentOrganizationId();
      if (!orgId) {
        permissions = Object.create(null);
        permissionStateKnown = false;
        updatePermissionUI();
        return;
      }
      try {
        const hasProvider = typeof services.getPermissions === 'function' || services.permissions !== undefined;
        const response = typeof services.getPermissions === 'function'
          ? await services.getPermissions({ organizationId: orgId })
          : (services.permissions || {});
        if (destroyed || expectedVersion !== organizationVersion || orgId !== currentOrganizationId()) return;
        permissions = normalizePermissionSet(response);
        permissionStateKnown = hasProvider;
        updatePermissionUI();
      } catch (_error) {
        if (destroyed || expectedVersion !== organizationVersion) return;
        permissions = Object.create(null);
        permissionStateKnown = false;
        updatePermissionUI();
        setPermissionBlock(
          'Не удалось проверить полномочия',
          'Список ключей скрыт до успешной проверки прав пользователя на сервере.'
        );
        setConnection('error', 'Проверка доступа недоступна');
      }
    }

    function element(tag, className, text) {
      const node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined && text !== null) node.textContent = String(text);
      return node;
    }

    function actionButton(label, className, handler, disabled) {
      const button = element('button', className || '', label);
      button.type = 'button';
      button.disabled = Boolean(disabled);
      if (typeof handler === 'function') button.addEventListener('click', handler);
      return button;
    }

    function formatDate(value, includeTime) {
      if (!value) return '—';
      const date = value instanceof Date ? value : new Date(value);
      if (!Number.isFinite(date.getTime())) return '—';
      const options = includeTime
        ? { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: organization.timezone }
        : { day: '2-digit', month: 'short', year: 'numeric', timeZone: organization.timezone };
      try {
        return new Intl.DateTimeFormat('ru-RU', options).format(date).replace(' г.', '');
      } catch (_error) {
        return new Intl.DateTimeFormat('ru-RU', { day: '2-digit', month: 'short', year: 'numeric' }).format(date).replace(' г.', '');
      }
    }

    function environmentLabel(value) {
      return ENVIRONMENTS[value] || safeText(value, 'Не указана');
    }

    function statusMeta(value) {
      const key = String(value || '').toLowerCase();
      return STATUSES[key] || { label: safeText(value, 'Неизвестен'), key: 'unknown' };
    }

    function keyInternalId(key) {
      return key && (key.id || key.keyId || key.resourceId) ? (key.id || key.keyId || key.resourceId) : null;
    }

    function keyPublicId(key) {
      return key && (key.publicId || key.keyPublicId || key.id) ? (key.publicId || key.keyPublicId || key.id) : '—';
    }

    function isOperational(key) {
      const status = statusMeta(key && key.status).key;
      return status === 'active' || status === 'expiring';
    }

    function rotationPending(key) {
      return Boolean(key && (
        key.scheduledDisableAt || key.oldKeyDisableAt || key.disableOldAt ||
        key.rotationScheduledAt || (key.rotation && ['scheduled', 'pending'].includes(String(key.rotation.status).toLowerCase()))
      ));
    }

    function hasApiMethod(name) {
      return Boolean(api && typeof api[name] === 'function');
    }

    function isCurrentVersion(version, orgId) {
      return !destroyed && version === organizationVersion && orgId === currentOrganizationId();
    }

    function responseItems(response) {
      if (Array.isArray(response)) return response;
      if (response && Array.isArray(response.items)) return response.items;
      if (response && Array.isArray(response.keys)) return response.keys;
      return null;
    }

    function renderKeyRow(key) {
      const row = document.createElement('tr');
      const nameCell = element('td');
      nameCell.dataset.label = 'Название и ID';
      nameCell.append(
        element('span', 'cs-keys-key-name', safeText(key.name, 'Без названия')),
        element('span', 'cs-keys-key-id', 'ID • ' + safeText(keyPublicId(key), '—'))
      );

      const environmentCell = element('td', '', environmentLabel(key.environment || key.env));
      environmentCell.dataset.label = 'Среда';
      const scopeCell = element('td', '', safeText(key.scopeLabel || key.scope, '—'));
      scopeCell.dataset.label = 'Права';
      const lastUsedCell = element('td', '', key.lastUsedAt ? formatDate(key.lastUsedAt, true) : 'Не использован');
      lastUsedCell.dataset.label = 'Последнее использование';
      const expiry = key.expiresAt || key.expiryAt || key.endAt;
      const meta = statusMeta(key.status);
      const expiryCell = element('td', '', meta.key === 'revoked' || !expiry ? '—' : formatDate(expiry, false));
      expiryCell.dataset.label = 'Действует до';

      const statusCell = element('td');
      statusCell.dataset.label = 'Статус';
      const tag = element('span', 'cs-keys-tag', meta.label);
      tag.dataset.status = meta.key;
      statusCell.append(tag);

      const actionsCell = element('td');
      const id = keyInternalId(key);
      const menu = actionButton('•••', 'cs-keys-row-menu', (event) => {
        void event;
        openKeyDetails(key, menu);
      }, !id);
      menu.setAttribute('aria-label', 'Действия для ключа ' + safeText(keyPublicId(key), ''));
      actionsCell.append(menu);
      actionsCell.dataset.label = 'Действия';
      row.append(nameCell, environmentCell, scopeCell, lastUsedCell, expiryCell, statusCell, actionsCell);
      return row;
    }

    function renderRows(items, total) {
      rows.replaceChildren();
      currentKeys = items.map(sanitizeKey);
      listCount.textContent = Number.isFinite(Number(total)) ? String(total) : String(items.length);
      if (items.length) {
        rows.append(...currentKeys.map(renderKeyRow));
        empty.hidden = true;
        $('[data-table-wrap]').hidden = false;
      } else {
        $('[data-table-wrap]').hidden = true;
        empty.hidden = false;
        const filtered = Boolean(environmentFilter || statusFilter);
        $('strong', empty).textContent = filtered ? 'Нет ключей с такими параметрами' : 'В этой организации пока нет API-ключей';
        $('p', empty).textContent = filtered
          ? 'Снимите один или оба фильтра, чтобы посмотреть другие ключи.'
          : (can('create') ? 'Создайте первый ключ, когда серверный сервис будет доступен.' : 'Обратитесь к администратору организации, чтобы запросить доступ на выпуск ключей.');
        $('[data-reset-filters]', empty).hidden = !filtered;
      }
    }

    function setFilterState() {
      $$('[data-env-filter]').forEach((button) => {
        button.setAttribute('aria-pressed', String(button.dataset.envFilter === environmentFilter));
      });
      $('[data-status-filter]').value = statusFilter;
    }

    async function loadKeys() {
      const version = organizationVersion;
      const orgId = currentOrganizationId();
      if (!can('view')) {
        setPermissionBlock('Недостаточно полномочий', 'У вашей учётной записи нет права просматривать API-ключи этой организации. Доступ определяется сервером.');
        return;
      }
      if (!orgId) {
        setPermissionBlock('Организация не определена', 'Сначала подключите текущую организацию пользователя. Сервер должен самостоятельно проверить принадлежность ключей.');
        setConnection('disconnected', 'Организация не выбрана');
        return;
      }
      if (!hasApiMethod('list')) {
        setPermissionBlock('Сервис управления ключами не подключён', 'Список не загружен. Тестовые ключи и записи не подставляются.');
        setConnection('disconnected', 'Сервис не подключён');
        return;
      }

      if (listController) listController.abort();
      listController = new AbortController();
      const requestNumber = ++listRequest;
      loading.hidden = false;
      empty.hidden = true;
      unavailable.hidden = true;
      $('[data-table-wrap]').hidden = true;
      setConnection('connecting', 'Загрузка данных');

      try {
        const response = await api.list({
          organizationId: orgId,
          environment: environmentFilter || null,
          status: statusFilter || null,
          signal: listController.signal
        });
        if (!isCurrentVersion(version, orgId) || requestNumber !== listRequest) return;
        if (response && response.ok === false) throw new Error('SERVICE_REJECTED');
        const items = responseItems(response);
        if (!items) throw new Error('INVALID_RESPONSE');
        const total = response && (response.totalCount ?? response.total ?? response.count);
        renderRows(items, total);
        loading.hidden = true;
        unavailable.hidden = true;
        setConnection('connected', 'Данные сервера обновлены');
      } catch (error) {
        if (!isCurrentVersion(version, orgId) || requestNumber !== listRequest || (error && error.name === 'AbortError')) return;
        loading.hidden = true;
        rows.replaceChildren();
        listCount.textContent = '—';
        setPermissionBlock(
          'Не удалось загрузить API-ключи',
          isUncertainError(error)
            ? 'Соединение прервано. Список не обновлён; повторите только чтение после восстановления подключения.'
            : 'Сервер не вернул список ключей. Изменения не выполнялись. Проверьте подключение и полномочия.'
        );
        $('[data-retry]').hidden = false;
        setConnection('error', 'Ошибка подключения');
      }
    }

    function sanitizeKey(value) {
      const source = value && typeof value === 'object' ? value : {};
      const copyWithoutSecrets = (item) => {
        if (Array.isArray(item)) return item.map(copyWithoutSecrets);
        if (!item || typeof item !== 'object') return item;
        const safe = {};
        Object.keys(item).forEach((name) => {
          if (!/(secret|token|credential|private.?key|authorization|access.?key)/i.test(name)) {
            safe[name] = copyWithoutSecrets(item[name]);
          }
        });
        return safe;
      };
      return copyWithoutSecrets(source);
    }

    function isUncertainError(error) {
      const code = error && String(error.code || error.name || '').toUpperCase();
      return Boolean(error && (error.outcomeUnknown === true || error.unknownOutcome === true)) ||
        ['TIMEOUT', 'ETIMEDOUT', 'NETWORK_ERROR', 'FETCHERROR', 'TYPEERROR', 'ABORTERROR'].includes(code);
    }

    function errorMessage(error, action) {
      const code = error && (error.code || error.status);
      if (code === 401 || code === 403 || code === 'FORBIDDEN' || code === 'UNAUTHORIZED') {
        return 'Сервер отклонил действие: недостаточно полномочий. Данные не изменены.';
      }
      if (code === 409 || code === 'CONFLICT') {
        return 'Состояние ключа изменилось. Обновите список и проверьте его перед следующим действием.';
      }
      if (isUncertainError(error)) {
        return 'Сервер не подтвердил результат операции. Запрос не отправляется повторно. Обновите список и журнал, прежде чем предпринимать следующие действия.';
      }
      return 'Не удалось выполнить действие «' + action + '». Сервер не подтвердил изменение. Проверьте состояние ключа и повторите только после проверки.';
    }

    function renderAuditEvent(event) {
      const item = element('div', 'cs-keys-event');
      const main = element('div', 'cs-keys-event-name');
      const icon = element('span', 'cs-keys-event-icon', auditIcon(event.action));
      icon.setAttribute('aria-hidden', 'true');
      const label = AUDIT_LABELS[String(event.action || '').toLowerCase()] || safeText(event.actionLabel || event.action, 'Действие с API-ключом');
      let subject = event.keyName || event.resourceName || '';
      if (subject) subject = ' «' + subject + '»';
      const publicId = event.publicId || event.keyPublicId || '';
      if (publicId) subject += ' · ' + publicId;
      main.append(icon, element('span', '', label + subject));
      item.append(
        main,
        element('span', 'cs-keys-event-actor', safeText(event.actorName || event.actor || event.userName, 'Сотрудник организации')),
        element('time', 'cs-keys-event-time', formatDate(event.occurredAt || event.createdAt || event.timestamp, true))
      );
      return item;
    }

    function auditIcon(action) {
      const key = String(action || '').toLowerCase();
      if (key.includes('revoke')) return '⊘';
      if (key.includes('rotat')) return '↻';
      if (key.includes('updat')) return '✎';
      return '⚿';
    }

    function renderEvents(items, all) {
      const target = $('[data-events]');
      target.replaceChildren();
      const view = all ? items : items.slice(0, 2);
      if (!view.length) {
        target.append(element('p', 'cs-keys-empty', 'Событий за доступный период нет.'));
        return;
      }
      view.forEach((event) => target.append(renderAuditEvent(event)));
    }

    async function loadAudit(all) {
      if (!can('audit')) return;
      const orgId = currentOrganizationId();
      if (!orgId) return;
      const eventSource = api && (api.listEvents || api.audit) ? api : services.audit;
      const method = api && (api.listEvents || api.audit) || (services.audit && services.audit.list);
      if (typeof method !== 'function') {
        $('[data-events]').replaceChildren(element('p', 'cs-keys-empty', 'Сервис журнала действий не подключён.'));
        return;
      }
      if (eventController) eventController.abort();
      eventController = new AbortController();
      const version = organizationVersion;
      const requestNumber = ++eventRequest;
      try {
        const response = await method.call(eventSource, {
          organizationId: orgId,
          limit: all ? 100 : 2,
          signal: eventController.signal
        });
        if (!isCurrentVersion(version, orgId) || requestNumber !== eventRequest) return;
        if (response && response.ok === false) throw new Error('AUDIT_REJECTED');
        const items = responseItems(response);
        if (!items) throw new Error('INVALID_AUDIT_RESPONSE');
        currentEvents = items.map((event) => ({
          action: event.action,
          actionLabel: event.actionLabel,
          keyName: event.keyName,
          resourceName: event.resourceName,
          publicId: event.publicId,
          keyPublicId: event.keyPublicId,
          actorName: event.actorName,
          actor: event.actor,
          userName: event.userName,
          occurredAt: event.occurredAt,
          createdAt: event.createdAt,
          timestamp: event.timestamp
        }));
        renderEvents(currentEvents, Boolean(all));
      } catch (error) {
        if (!isCurrentVersion(version, orgId) || requestNumber !== eventRequest || (error && error.name === 'AbortError')) return;
        $('[data-events]').replaceChildren(element('p', 'cs-keys-empty', 'Не удалось получить журнал. Проверьте подключение сервиса аудита.'));
        if (all && dialogMode && dialogMode.kind === 'audit') {
          dialogBody.replaceChildren(element('p', 'cs-keys-note cs-keys-note--danger', 'Журнал не загружен. Данные не подставлялись.'));
        }
      }
    }

    function setDialog(title, mode, builder, trigger) {
      if (destroyed) return;
      if (!dialog.open) {
        dialogReturnFocus = trigger || document.activeElement;
        dialog.showModal();
      }
      dialogTitle.textContent = title;
      dialogMode = mode || { kind: 'generic' };
      dialogBody.replaceChildren();
      if (typeof builder === 'function') builder(dialogBody);
      const focusTarget = dialogBody.querySelector('[autofocus], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])');
      if (focusTarget) requestAnimationFrame(() => { if (dialog.open && focusTarget.isConnected) focusTarget.focus(); });
    }

    function clearSecret() {
      const visibleSecret = $('[data-secret-value]', dialogBody);
      if (visibleSecret) visibleSecret.value = '';
      secretValue = '';
      secretSaved = false;
    }

    function closeDialog(force) {
      if (!dialog.open || (operationBusy && !force)) return false;
      if (dialogMode && dialogMode.kind === 'secret' && !secretSaved && !force) {
        showSecretCloseWarning();
        return false;
      }
      const callback = afterDialogClose;
      afterDialogClose = null;
      clearSecret();
      dialogBody.replaceChildren();
      dialog.close();
      dialogMode = null;
      const target = dialogReturnFocus;
      dialogReturnFocus = null;
      if (target && target.isConnected && typeof target.focus === 'function') {
        requestAnimationFrame(() => target.focus());
      }
      if (typeof callback === 'function') void callback();
      return true;
    }

    function showSecretCloseWarning() {
      if (!dialogMode || dialogMode.kind !== 'secret') return;
      let warning = $('[data-secret-close-warning]', dialogBody);
      if (warning) {
        const back = $('[data-secret-back]', warning);
        if (back) back.focus();
        return;
      }
      warning = element('div', 'cs-keys-close-warning');
      warning.dataset.secretCloseWarning = 'true';
      warning.append(element('p', '', 'После закрытия секрет будет удалён с этой страницы и повторно показан не будет. Вы ещё не отметили, что сохранили его.'));
      const actions = element('div', 'cs-keys-dialog-actions');
      const back = actionButton('Вернуться к ключу', 'cs-keys-secondary', () => warning.remove());
      back.dataset.secretBack = 'true';
      actions.append(back, actionButton('Закрыть без сохранения', 'cs-keys-danger', () => closeDialog(true)));
      warning.append(actions);
      dialogBody.append(warning);
      const focus = $('[data-secret-back]', warning) || warning.querySelector('button');
      if (focus) focus.focus();
    }

    function openKeyDetails(key, trigger) {
      if (!can('view')) return;
      const id = keyInternalId(key);
      const meta = statusMeta(key.status);
      const expiry = key.expiresAt || key.expiryAt || key.endAt;
      const lastUse = key.lastUsedAt ? formatDate(key.lastUsedAt, true) : 'Не использован';
      setDialog(safeText(key.name, 'API-ключ'), { kind: 'details', keyId: id }, (body) => {
        body.append(element('p', 'cs-keys-dialog-subtitle', 'ID ' + safeText(keyPublicId(key), '—') + ' · ' + environmentLabel(key.environment || key.env) + ' среда'));
        const grid = element('div', 'cs-keys-detail-grid');
        const addDetail = (label, value) => {
          const item = element('div', 'cs-keys-detail-item');
          item.append(element('span', '', label), element('strong', '', value));
          grid.append(item);
        };
        addDetail('Статус', meta.label);
        addDetail('Права', safeText(key.scopeLabel || key.scope, '—'));
        addDetail('Последнее использование', lastUse);
        addDetail('Действует до', expiry ? formatDate(expiry, true) : '—');
        addDetail('Запросов в минуту', key.requestsPerMinute ?? key.rpm ?? '—');
        addDetail('Разрешённые IP', Array.isArray(key.allowedIps) ? (key.allowedIps.length ? key.allowedIps.join(', ') : 'Все IP-адреса') : safeText(key.allowedIps || key.ip, 'Все IP-адреса'));
        body.append(grid);
        const scheduled = key.scheduledDisableAt || key.oldKeyDisableAt || key.disableOldAt || key.rotationScheduledAt;
        if (scheduled) {
          body.append(element('p', 'cs-keys-note cs-keys-note--warning', 'Отключение старого ключа запланировано на ' + formatDate(scheduled, true) + (key.replacementPublicId ? '. Новый ключ: ' + key.replacementPublicId : '') + '.'));
        }
        const actions = element('div', 'cs-keys-action-list');
        if (can('stats')) actions.append(actionButton('Статистика использования', '', () => openUsage(key, trigger), !hasApiMethod('usage')));
        if (can('update') && isOperational(key) && hasApiMethod('update')) actions.append(actionButton('Изменить название и ограничения', '', () => openEditForm(key, trigger)));
        if (can('rotate') && isOperational(key) && !rotationPending(key) && hasApiMethod('rotate')) actions.append(actionButton('Ротация ключа', '', () => openRotationForm(key, trigger)));
        if (can('revoke') && isOperational(key) && hasApiMethod('revoke')) actions.append(actionButton('Отозвать ключ', 'cs-keys-danger', () => openRevokeForm(key, trigger)));
        if (actions.childElementCount) body.append(actions);
        if (!isOperational(key)) {
          body.append(element('p', 'cs-keys-note', 'Для завершённого ключа доступен только просмотр сведений.'));
        }
      }, trigger);
    }

    function openAuditDialog(trigger) {
      if (!can('audit')) return;
      setDialog('Журнал действий', { kind: 'audit' }, (body) => {
        body.append(element('p', 'cs-keys-dialog-subtitle', 'События организации. Секреты и коды подтверждения не отображаются.'));
        const target = element('div');
        target.dataset.auditDialogList = 'true';
        target.append(element('p', 'cs-keys-loading', 'Загружаем журнал…'));
        body.append(target);
      }, trigger);
      const orgId = currentOrganizationId();
      const version = organizationVersion;
      const eventSource = api && (api.listEvents || api.audit) ? api : services.audit;
      const method = api && (api.listEvents || api.audit) || (services.audit && services.audit.list);
      if (typeof method !== 'function') {
        $('[data-audit-dialog-list]', dialogBody).replaceChildren(element('p', 'cs-keys-note', 'Сервис журнала действий не подключён.'));
        return;
      }
      void method.call(eventSource, { organizationId: orgId, limit: 100 }).then((response) => {
        if (!isCurrentVersion(version, orgId) || !dialog.open || !dialogMode || dialogMode.kind !== 'audit') return;
        const items = responseItems(response);
        const target = $('[data-audit-dialog-list]', dialogBody);
        if (!items || response.ok === false) {
          target.replaceChildren(element('p', 'cs-keys-note cs-keys-note--danger', 'Не удалось загрузить журнал.'));
          return;
        }
        target.replaceChildren();
        if (!items.length) target.append(element('p', 'cs-keys-empty', 'Событий за доступный период нет.'));
        else items.forEach((item) => target.append(renderAuditEvent(item)));
      }).catch(() => {
        if (isCurrentVersion(version, orgId) && dialog.open && dialogMode && dialogMode.kind === 'audit') {
          const target = $('[data-audit-dialog-list]', dialogBody);
          if (target) target.replaceChildren(element('p', 'cs-keys-note cs-keys-note--danger', 'Журнал не загружен. Проверьте подключение сервиса аудита.'));
        }
      });
    }

    function openUsage(key, trigger) {
      if (!can('stats')) return;
      if (!hasApiMethod('usage')) {
        setDialog('Статистика использования', { kind: 'usage', keyId: keyInternalId(key) }, (body) => {
          body.append(element('p', 'cs-keys-note', 'Сервис статистики использования не подключён. Данные не заменяются фиктивными нулями.'));
        }, trigger);
        return;
      }
      let period = '30d';
      const title = 'Статистика использования';
      const renderUsageFrame = () => setDialog(title, { kind: 'usage', keyId: keyInternalId(key), period }, (body) => {
        body.append(element('p', 'cs-keys-dialog-subtitle', safeText(key.name, 'API-ключ') + ' · ID ' + safeText(keyPublicId(key), '—')));
        const periodRow = element('div', 'cs-keys-period-row');
        periodRow.append(element('span', '', 'Период'));
        const select = element('select');
        select.setAttribute('aria-label', 'Период статистики');
        [['24h', '24 часа'], ['7d', '7 дней'], ['30d', '30 дней'], ['90d', '90 дней']].forEach(([value, label]) => {
          const option = element('option', '', label);
          option.value = value;
          option.selected = value === period;
          select.append(option);
        });
        select.addEventListener('change', () => {
          period = select.value;
          if (dialogMode && dialogMode.kind === 'usage') dialogMode.period = period;
          void loadUsageValues(key, period, renderUsageFrame);
        });
        periodRow.append(select);
        body.append(periodRow);
        const stats = element('div', 'cs-keys-stats-grid');
        stats.dataset.usageValues = 'true';
        stats.append(element('div', 'cs-keys-stat', 'Загружаем данные…'));
        body.append(stats);
      }, trigger);
      renderUsageFrame();
      void loadUsageValues(key, period, renderUsageFrame);
    }

    async function loadUsageValues(key, period, rerender) {
      const orgId = currentOrganizationId();
      const version = organizationVersion;
      const requestPeriod = period;
      const requestKeyId = keyInternalId(key);
      try {
        const response = await api.usage({ organizationId: orgId, keyId: requestKeyId, period: requestPeriod });
        if (!isCurrentVersion(version, orgId) || !dialog.open || !dialogMode || dialogMode.kind !== 'usage' || dialogMode.keyId !== requestKeyId || dialogMode.period !== requestPeriod) return;
        if (response && response.ok === false) throw new Error('USAGE_REJECTED');
        const stats = $('[data-usage-values]', dialogBody);
        if (!stats) return;
        stats.replaceChildren();
        const addStat = (label, value) => {
          const item = element('div', 'cs-keys-stat');
          item.append(element('span', '', label), element('strong', '', value === null || value === undefined ? '—' : String(value)));
          stats.append(item);
        };
        addStat('Количество обращений', response && (response.requests ?? response.requestCount));
        addStat('Ошибки', response && (response.errors ?? response.errorCount));
        if (response && response.periodLabel) bodyAppendPeriodLabel(stats, response.periodLabel);
      } catch (_error) {
        if (!isCurrentVersion(version, orgId) || !dialog.open || !dialogMode || dialogMode.kind !== 'usage' ||
            dialogMode.keyId !== requestKeyId || dialogMode.period !== requestPeriod) return;
        const stats = $('[data-usage-values]', dialogBody);
        if (stats) stats.replaceChildren(element('p', 'cs-keys-note cs-keys-note--danger', 'Не удалось загрузить статистику. Данные не подставлялись.'));
      }
      void rerender;
    }

    function bodyAppendPeriodLabel(target, label) {
      target.append(element('p', 'cs-keys-field-hint', 'Период: ' + label));
    }

    function createFormField(labelText, name, value, options) {
      options = options || {};
      const wrapper = element('label', 'cs-keys-field' + (options.full ? ' cs-keys-field--full' : ''));
      const control = element(options.select ? 'select' : (options.textarea ? 'textarea' : 'input'));
      control.name = name;
      control.id = 'cs-key-field-' + name;
      if (!options.select && !options.textarea) control.type = options.type || 'text';
      if (options.required) control.required = true;
      if (options.maxLength) control.maxLength = options.maxLength;
      if (options.min !== undefined) control.min = String(options.min);
      if (options.max !== undefined) control.max = String(options.max);
      if (options.step) control.step = options.step;
      if (options.placeholder) control.placeholder = options.placeholder;
      if (options.autocomplete) control.autocomplete = options.autocomplete;
      if (options.inputMode) control.inputMode = options.inputMode;
      if (options.readOnly) control.readOnly = true;
      if (options.select && Array.isArray(options.choices)) {
        options.choices.forEach((choice) => {
          const option = element('option', '', choice.label);
          option.value = String(choice.value);
          control.append(option);
        });
      }
      if (!options.select && !options.textarea) control.value = value === undefined || value === null ? '' : String(value);
      if (options.select && value !== undefined) control.value = String(value);
      if (options.textarea && value !== undefined) control.value = String(value);
      const error = element('span', 'cs-keys-field-error');
      error.id = control.id + '-error';
      control.setAttribute('aria-describedby', error.id);
      wrapper.append(element('span', '', labelText), control, error);
      if (options.hint) wrapper.append(element('span', 'cs-keys-field-hint', options.hint));
      return { wrapper, control, error };
    }

    function validIPv4(value) {
      const pieces = value.split('.');
      return pieces.length === 4 && pieces.every((piece) => /^(0|[1-9]\d{0,2})$/.test(piece) && Number(piece) <= 255);
    }

    function validateIpList(value) {
      if (!value.trim()) return true;
      const parts = value.split(',').map((item) => item.trim());
      return parts.every((part) => part.length > 0 && validIPv4(part)) && new Set(parts).size === parts.length;
    }

    function validateForm(fields, constraints) {
      let firstInvalid = null;
      const errors = Object.create(null);
      const name = fields.name && fields.name.control.value.trim();
      if (fields.name && !name) errors.name = 'Укажите название ключа.';
      if (fields.name && name && name.length > 80) errors.name = 'Название должно содержать не более 80 символов.';

      if (fields.rpm) {
        const raw = fields.rpm.control.value.trim();
        const value = Number(raw);
        if (!raw || !Number.isInteger(value) || value < 1) errors.rpm = 'Укажите положительное целое число.';
        else if (constraints && Number.isFinite(constraints.maxRpm) && value > constraints.maxRpm) errors.rpm = 'Максимум для организации: ' + constraints.maxRpm + ' запросов в минуту.';
      }

      if (fields.ips) {
        const value = fields.ips.control.value.trim();
        if (value && !validateIpList(value)) errors.ips = 'Проверьте IPv4-адреса: формат 192.0.2.10, адреса через запятую, без диапазонов.';
      }

      Object.entries(fields).forEach(([key, field]) => {
        field.error.textContent = errors[key] || '';
        field.control.setAttribute('aria-invalid', String(Boolean(errors[key])));
        if (errors[key] && !firstInvalid) firstInvalid = field.control;
      });
      if (firstInvalid) firstInvalid.focus();
      return Object.keys(errors).length === 0;
    }

    function setFormMessage(form, message) {
      const target = $('[data-form-message]', form);
      if (target) target.textContent = message || '';
    }

    function addFormActions(form, cancelLabel, submitLabel, danger) {
      const actions = element('div', 'cs-keys-dialog-actions');
      const cancel = actionButton(cancelLabel || 'Отмена', 'cs-keys-secondary', () => closeDialog());
      const submit = element('button', danger ? 'cs-keys-danger' : 'cs-keys-primary', submitLabel);
      submit.type = 'submit';
      actions.append(cancel, submit);
      const message = element('p', 'cs-keys-form-message');
      message.dataset.formMessage = 'true';
      form.append(message);
      form.append(actions);
      return { cancel, submit };
    }

    async function getCreationOptions() {
      if (!hasApiMethod('getOptions')) throw new Error('OPTIONS_NOT_CONNECTED');
      const orgId = currentOrganizationId();
      if (optionsCache && optionsOrganizationId === orgId) return optionsCache;
      const response = await api.getOptions({ organizationId: orgId });
      if (!response || response.ok === false) throw new Error('OPTIONS_REJECTED');
      const normalized = {
        environments: normalizeChoices(response.environments),
        scopes: normalizeChoices(response.scopes),
        expiryDays: normalizeChoices(response.expiryDays || response.expiries, true),
        defaultRequestsPerMinute: Number(response.defaultRequestsPerMinute || response.defaultRpm || 600),
        maxRequestsPerMinute: Number(response.maxRequestsPerMinute || response.maxRpm || 0)
      };
      if (!normalized.environments.length || !normalized.scopes.length || !normalized.expiryDays.length) {
        throw new Error('OPTIONS_INCOMPLETE');
      }
      optionsCache = normalized;
      optionsOrganizationId = orgId;
      return normalized;
    }

    function normalizeChoices(list, numeric) {
      if (!Array.isArray(list)) return [];
      return list.map((item) => {
        if (item && typeof item === 'object') {
          return { value: numeric ? Number(item.value ?? item.days) : item.value, label: String(item.label ?? item.name ?? item.value) };
        }
        return { value: numeric ? Number(item) : item, label: numeric ? String(item) + ' дней' : String(item) };
      }).filter((item) => item.value !== undefined && item.value !== null && String(item.value) !== '');
    }

    async function openCreateForm(trigger) {
      if (!can('create') || !hasApiMethod('create')) return;
      setDialog('Создать API-ключ', { kind: 'create-loading' }, (body) => {
        body.append(element('p', 'cs-keys-loading', 'Загружаем параметры, доступные для этой организации…'));
      }, trigger);
      const orgId = currentOrganizationId();
      const version = organizationVersion;
      try {
        const options = await getCreationOptions();
        if (!isCurrentVersion(version, orgId) || !dialog.open || !dialogMode || dialogMode.kind !== 'create-loading') return;
        buildCreateForm(options);
      } catch (_error) {
        if (!isCurrentVersion(version, orgId) || !dialog.open || !dialogMode || dialogMode.kind !== 'create-loading') return;
        dialogTitle.textContent = 'Создать API-ключ';
        dialogBody.replaceChildren(
          element('p', 'cs-keys-note cs-keys-note--danger', 'Сервер не предоставил параметры выпуска для этой организации. Ключ не создавался. Проверьте подключение справочника сред, прав и сроков действия.'),
          element('div', 'cs-keys-dialog-actions')
        );
        const actions = $('.cs-keys-dialog-actions', dialogBody);
        actions.append(actionButton('Закрыть', 'cs-keys-secondary', () => closeDialog()));
      }
    }

    function buildCreateForm(options) {
      setDialog('Создать API-ключ', { kind: 'create' }, (body) => {
        const form = element('form', 'cs-keys-form');
        const fields = Object.create(null);
        fields.name = createFormField('Название', 'name', '', { required: true, maxLength: 80, placeholder: 'Например, Мобильный банк', autocomplete: 'off', full: true });
        fields.environment = createFormField('Среда', 'environment', options.environments[0].value, { select: true, choices: options.environments });
        fields.scope = createFormField('Права', 'scope', options.scopes[0].value, { select: true, choices: options.scopes });
        fields.expiry = createFormField('Срок действия', 'expiryDays', options.expiryDays[0].value, { select: true, choices: options.expiryDays });
        fields.rpm = createFormField('Запросов в минуту', 'rpm', options.defaultRequestsPerMinute > 0 ? options.defaultRequestsPerMinute : 600, {
          type: 'number', required: true, min: 1, max: options.maxRequestsPerMinute > 0 ? options.maxRequestsPerMinute : undefined, step: '1', inputMode: 'numeric'
        });
        fields.ips = createFormField('Разрешённые IP-адреса', 'ips', '', {
          full: true, placeholder: '192.0.2.10, 198.51.100.8',
          hint: 'Только IPv4 через запятую. Оставьте поле пустым, чтобы разрешить запросы с любых IP-адресов.'
        });
        Object.values(fields).forEach((field) => form.append(field.wrapper));
        addFormActions(form, 'Отмена', 'Создать ключ', false);
        body.append(form);
        Object.values(fields).forEach((field) => field.control.addEventListener('input', () => {
          field.error.textContent = '';
          field.control.setAttribute('aria-invalid', 'false');
        }));
        form.addEventListener('submit', (event) => {
          event.preventDefault();
          if (operationBusy || !validateForm(fields, options)) return;
          void submitCreate(form, fields, options);
        });
      });
    }

    async function runStepUp(action, environment, keyId) {
      const context = { action, environment: environment || null, keyId: keyId || null, organizationId: currentOrganizationId() };
      if (!services.security || typeof services.security.requiresStepUp !== 'function') return null;
      const required = await services.security.requiresStepUp(context);
      if (!required) return null;
      if (typeof services.security.confirmStepUp !== 'function') {
        throw new Error('STEP_UP_NOT_CONNECTED');
      }
      const proof = await services.security.confirmStepUp(context);
      if (!proof) throw new Error('STEP_UP_CANCELLED');
      return proof;
    }

    function ensurePermission(permission) {
      if (can(permission)) return true;
      showNotice('У вашей учётной записи нет полномочия «' + permissionLabel(permission) + '». Серверная операция не отправлена.', 'error');
      return false;
    }

    function permissionLabel(permission) {
      const labels = { view: 'просмотр', create: 'выпуск', update: 'изменение', rotate: 'ротация', revoke: 'отзыв', stats: 'статистика', audit: 'журнал действий' };
      return labels[permission] || permission;
    }

    async function performMutation(config) {
      if (operationBusy || !ensurePermission(config.permission)) return null;
      if (!currentOrganizationId() || typeof config.call !== 'function') {
        showFormMessage(config.form, 'Не подключён серверный метод операции. Данные не изменены.');
        return null;
      }
      const orgId = currentOrganizationId();
      const version = organizationVersion;
      operationBusy = true;
      config.submit.disabled = true;
      const originalLabel = config.submit.textContent;
      config.submit.textContent = 'Обработка…';
      const formControls = config.form ? $$('input, select, textarea', config.form) : [];
      formControls.forEach((control) => { control.disabled = true; });
      try {
        const proof = await runStepUp(config.action, config.environment, config.keyId);
        if (!isCurrentVersion(version, orgId)) return null;
        const result = await config.call(orgId, proof);
        if (!isCurrentVersion(version, orgId)) return null;
        if (result && (result.ok === false || result.success === false)) throw new Error('SERVICE_REJECTED');
        await config.success(result);
        return result;
      } catch (error) {
        if (isCurrentVersion(version, orgId)) {
          const message = error && error.message === 'STEP_UP_CANCELLED'
            ? 'Подтверждение отменено. Операция не отправлена.'
            : (error && error.message === 'STEP_UP_NOT_CONNECTED'
              ? 'Для этой операции требуется второй фактор, но процесс подтверждения не подключён. Операция не отправлена.'
              : errorMessage(error, config.actionLabel));
          if (config.form) setFormMessage(config.form, message);
          else showNotice(message, 'error');
        }
        return null;
      } finally {
        operationBusy = false;
        if (config.submit && config.submit.isConnected) {
          config.submit.disabled = false;
          config.submit.textContent = originalLabel;
        }
        formControls.forEach((control) => { if (control.isConnected) control.disabled = false; });
      }
    }

    async function submitCreate(form, fields, options) {
      const payload = {
        name: fields.name.control.value.trim(),
        environment: fields.environment.control.value,
        scope: fields.scope.control.value,
        expiresInDays: Number(fields.expiry.control.value),
        requestsPerMinute: Number(fields.rpm.control.value),
        allowedIps: fields.ips.control.value.split(',').map((item) => item.trim()).filter(Boolean)
      };
      if (!options.environments.some((choice) => String(choice.value) === String(payload.environment)) ||
          !options.scopes.some((choice) => String(choice.value) === String(payload.scope)) ||
          !options.expiryDays.some((choice) => Number(choice.value) === payload.expiresInDays)) {
        setFormMessage(form, 'Выберите значения из доступных сервером параметров.');
        return;
      }
      const submit = $('button[type="submit"]', form);
      await performMutation({
        permission: 'create', action: 'create', actionLabel: 'создание ключа', environment: payload.environment,
        form, submit,
        // The API resolves the tenant from the authenticated portal session.
        // Do not accept or send a client-controlled organizationId in the body.
        call: (_organizationId, stepUp) => api.create(payload, { stepUp }),
        success: (result) => {
          const key = sanitizeKey(result && (result.key || result.apiKey || result));
          const secret = result && typeof result.secret === 'string' ? result.secret : '';
          if (!secret) {
            closeDialog(true);
            showNotice('Сервер вернул запись ключа, но не вернул одноразовый секрет. Повторный выпуск не выполнялся. Проверьте ключ и при необходимости выполните ротацию по регламенту.', 'warning');
            afterDialogClose = null;
            void Promise.all([loadKeys(), loadAudit(false)]);
            return;
          }
          afterDialogClose = () => Promise.all([loadKeys(), loadAudit(false)]);
          showSecretDialog(key, secret, 'Ключ создан');
        }
      });
    }

    function showSecretDialog(key, secret, title) {
      clearSecret();
      secretValue = secret;
      secretSaved = false;
      const environment = environmentLabel(key.environment || key.env);
      setDialog(title || 'Ключ создан', { kind: 'secret', publicId: keyPublicId(key) }, (body) => {
        body.append(element('p', 'cs-keys-dialog-subtitle', safeText(key.name, 'API-ключ') + ' · ' + environment + ' среда · ID ' + safeText(keyPublicId(key), '—')));
        body.append(element('div', 'cs-keys-note cs-keys-note--warning', 'Сохраните ключ сейчас. Повторно посмотреть его не получится. Значение будет удалено после закрытия этого окна.'));
        const secret = createFormField('Секретный ключ', 'secret', '', { full: true, textarea: true, readOnly: true });
        secret.control.classList.add('cs-keys-secret-value');
        secret.control.dataset.secretValue = 'true';
        secret.control.value = secretValue;
        secret.control.setAttribute('aria-label', 'Однократно показанный секретный ключ');
        body.append(secret.wrapper);
        const copyMessage = element('p', 'cs-keys-field-hint');
        copyMessage.dataset.copyMessage = 'true';
        const copy = actionButton('Скопировать ключ', 'cs-keys-secret-copy', async () => {
          if (!secretValue) return;
          try {
            if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') throw new Error('CLIPBOARD_UNAVAILABLE');
            await navigator.clipboard.writeText(secretValue);
            if (dialogMode && dialogMode.kind === 'secret') copyMessage.textContent = 'Ключ скопирован в буфер обмена.';
          } catch (_error) {
            secret.control.focus();
            secret.control.select();
            copyMessage.textContent = 'Автокопирование недоступно. Значение выделено: скопируйте его вручную.';
          }
        });
        body.append(copy, copyMessage);
        const savedLabel = element('label', 'cs-keys-checkline');
        const saved = element('input');
        saved.type = 'checkbox';
        saved.addEventListener('change', () => {
          secretSaved = saved.checked;
          done.disabled = !secretSaved;
        });
        savedLabel.append(saved, element('span', '', 'Я сохранил ключ'));
        body.append(savedLabel);
        const actions = element('div', 'cs-keys-dialog-actions');
        const done = actionButton('Готово', 'cs-keys-primary', () => closeDialog(), true);
        done.disabled = true;
        actions.append(done);
        body.append(actions);
      });
    }

    function openEditForm(key, trigger) {
      if (!can('update') || !isOperational(key) || !hasApiMethod('update')) return;
      const form = element('form', 'cs-keys-form');
      const fields = Object.create(null);
      fields.name = createFormField('Название', 'name', key.name || '', { required: true, maxLength: 80, full: true });
      fields.rpm = createFormField('Запросов в минуту', 'rpm', key.requestsPerMinute ?? key.rpm ?? '', { type: 'number', required: true, min: 1, step: '1', inputMode: 'numeric' });
      const ips = Array.isArray(key.allowedIps) ? key.allowedIps.join(', ') : (key.allowedIps || key.ip || '');
      fields.ips = createFormField('Разрешённые IP-адреса', 'ips', ips, { full: true, hint: 'Только IPv4 через запятую. Оставьте поле пустым, чтобы разрешить запросы с любых IP-адресов.' });
      Object.values(fields).forEach((field) => form.append(field.wrapper));
      addFormActions(form, 'Отмена', 'Сохранить', false);
      setDialog('Изменить ключ', { kind: 'edit', keyId: keyInternalId(key) }, (body) => body.append(form), trigger);
      Object.values(fields).forEach((field) => field.control.addEventListener('input', () => {
        field.error.textContent = '';
        field.control.setAttribute('aria-invalid', 'false');
      }));
      form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (operationBusy || !validateForm(fields)) return;
        const submit = $('button[type="submit"]', form);
        const payload = {
          organizationId: currentOrganizationId(),
          keyId: keyInternalId(key),
          name: fields.name.control.value.trim(),
          requestsPerMinute: Number(fields.rpm.control.value),
          allowedIps: fields.ips.control.value.split(',').map((item) => item.trim()).filter(Boolean)
        };
        void performMutation({
          permission: 'update', action: 'update', actionLabel: 'изменение ключа', keyId: payload.keyId,
          form, submit,
          call: (organizationId) => api.update({ ...payload, organizationId }),
          success: async () => {
            closeDialog(true);
            showNotice('Изменения подтверждены сервером.', 'info');
            await Promise.all([loadKeys(), loadAudit(false)]);
          }
        });
      });
    }

    function openRotationForm(key, trigger) {
      if (!can('rotate') || !isOperational(key) || rotationPending(key) || !hasApiMethod('rotate')) return;
      const form = element('form', 'cs-keys-form');
      const intro = element('div', 'cs-keys-field cs-keys-field--full');
      intro.append(element('p', 'cs-keys-dialog-subtitle', safeText(key.name, 'API-ключ') + ' · ID ' + safeText(keyPublicId(key), '—') + ' · ' + environmentLabel(key.environment || key.env) + ' среда'));
      intro.append(element('p', '', 'Создайте новый ключ и обновите его в интеграции. Срок и права нового ключа определяет текущая политика сервера.'));
      form.append(intro);

      const choiceGroup = element('fieldset', 'cs-keys-field cs-keys-field--full');
      choiceGroup.style.border = '0';
      choiceGroup.style.padding = '0';
      choiceGroup.style.margin = '0';
      choiceGroup.append(element('legend', '', 'Когда отключить старый ключ?'));
      const choices = [
        { value: '24h', label: 'Через 24 часа' },
        { value: 'immediately', label: 'Сразу после создания нового' }
      ];
      let selectedDelay = '24h';
      choices.forEach((choice) => {
        const label = element('label', 'cs-keys-radio-line');
        const radio = element('input');
        radio.type = 'radio';
        radio.name = 'disableOldAfter';
        radio.value = choice.value;
        radio.checked = choice.value === selectedDelay;
        radio.addEventListener('change', () => {
          if (radio.checked) {
            selectedDelay = radio.value;
            explain.textContent = selectedDelay === '24h'
              ? 'Оба ключа будут работать до 24 часов или до более раннего истечения срока старого ключа. Точный момент подтвердит сервер.'
              : 'Старый ключ перестанет работать сразу после создания нового. Интеграцию нужно обновить без задержки.';
          }
        });
        label.append(radio, element('span', '', choice.label));
        choiceGroup.append(label);
      });
      form.append(choiceGroup);
      const explain = element('div', 'cs-keys-note');
      explain.textContent = 'Оба ключа будут работать до 24 часов или до более раннего истечения срока старого ключа. Точный момент подтвердит сервер.';
      form.append(explain);
      addFormActions(form, 'Отмена', 'Создать новый ключ', false);
      setDialog('Ротация ключа', { kind: 'rotate', keyId: keyInternalId(key) }, (body) => body.append(form), trigger);
      form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (operationBusy) return;
        const submit = $('button[type="submit"]', form);
        const payload = { organizationId: currentOrganizationId(), keyId: keyInternalId(key), disableOldAfter: selectedDelay };
        void performMutation({
          permission: 'rotate', action: 'rotate', actionLabel: 'ротация ключа', environment: key.environment || key.env, keyId: payload.keyId,
          form, submit,
          call: (organizationId, stepUp) => api.rotate({ ...payload, organizationId }, { stepUp }),
          success: (result) => {
            const newKey = sanitizeKey(result && (result.key || result.newKey || result.apiKey || result));
            const secret = result && typeof result.secret === 'string' ? result.secret : '';
            if (!secret) {
              closeDialog(true);
              showNotice('Сервер обработал запрос ротации, но не вернул одноразовый секрет нового ключа. Повторная ротация не запускалась. Проверьте состояние старого и нового ключей.', 'warning');
              void Promise.all([loadKeys(), loadAudit(false)]);
              return;
            }
            afterDialogClose = () => Promise.all([loadKeys(), loadAudit(false)]);
            showSecretDialog(newKey, secret, 'Новый ключ создан');
          }
        });
      });
    }

    function openRevokeForm(key, trigger) {
      if (!can('revoke') || !isOperational(key) || !hasApiMethod('revoke')) return;
      const publicId = String(keyPublicId(key));
      const form = element('form', 'cs-keys-form');
      const subtitle = element('p', 'cs-keys-dialog-subtitle', safeText(key.name, 'API-ключ') + ' · ID ' + publicId + ' · ' + environmentLabel(key.environment || key.env) + ' среда');
      form.append(subtitle);
      const warning = element('div', 'cs-keys-note cs-keys-note--danger', 'Запросы с этим ключом перестанут работать сразу. Отменить отзыв нельзя. Перед подтверждением убедитесь, что все интеграции переведены на другой ключ.');
      warning.classList.add('cs-keys-field--full');
      form.append(warning);
      const fields = createFormField('Для подтверждения введите ' + publicId, 'confirmationId', '', { required: true, full: true, autocomplete: 'off', placeholder: 'Введите ID без изменений' });
      form.append(fields.wrapper);
      addFormActions(form, 'Отмена', 'Отозвать ключ', true);
      setDialog('Отозвать ключ?', { kind: 'revoke', keyId: keyInternalId(key) }, (body) => body.append(form), trigger);
      const submit = $('button[type="submit"]', form);
      submit.disabled = true;
      fields.control.addEventListener('input', () => {
        fields.error.textContent = '';
        fields.control.setAttribute('aria-invalid', 'false');
        submit.disabled = fields.control.value !== publicId;
      });
      form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (operationBusy || fields.control.value !== publicId) {
          fields.error.textContent = 'ID не совпадает. Проверьте символы и регистр.';
          fields.control.setAttribute('aria-invalid', 'true');
          fields.control.focus();
          return;
        }
        const payload = { organizationId: currentOrganizationId(), keyId: keyInternalId(key), confirmationId: fields.control.value };
        void performMutation({
          permission: 'revoke', action: 'revoke', actionLabel: 'отзыв ключа', environment: key.environment || key.env, keyId: payload.keyId,
          form, submit,
          call: (organizationId, stepUp) => api.revoke({ ...payload, organizationId }, { stepUp }),
          success: async () => {
            closeDialog(true);
            showNotice('Отзыв подтверждён сервером. Ключ нельзя восстановить.', 'warning');
            await Promise.all([loadKeys(), loadAudit(false)]);
          }
        });
      });
    }

    function resetFilters() {
      environmentFilter = '';
      statusFilter = '';
      setFilterState();
      void loadKeys();
    }

    async function reload() {
      clearNotice();
      await loadPermissions(organizationVersion);
      if (!can('view')) return;
      await loadKeys();
      if (can('audit')) await loadAudit(false);
    }

    function handleOrganizationChange(nextOrganization) {
      const next = normalizeOrganization(nextOrganization);
      if (next.id === currentOrganizationId()) return;
      organizationVersion += 1;
      if (listController) listController.abort();
      if (eventController) eventController.abort();
      if (dialog.open) closeDialog(true);
      clearSecret();
      afterDialogClose = null;
      organization = next;
      permissions = Object.create(null);
      permissionStateKnown = false;
      currentKeys = [];
      currentEvents = [];
      rows.replaceChildren();
      listCount.textContent = '—';
      $('[data-events]').replaceChildren(element('p', 'cs-keys-empty', 'Загружаем журнал новой организации…'));
      $('[data-organization]').hidden = !organization.name;
      $('[data-organization]').textContent = organization.name;
      environmentFilter = '';
      statusFilter = '';
      setFilterState();
      optionsCache = null;
      optionsOrganizationId = null;
      clearNotice();
      setConnection('connecting', 'Смена организации');
      void reload();
    }

    createButton.addEventListener('click', (event) => { void openCreateForm(event.currentTarget); });
    $('[data-env-filter]').parentElement.addEventListener('click', (event) => {
      const button = event.target.closest('[data-env-filter]');
      if (!button) return;
      environmentFilter = button.dataset.envFilter || '';
      setFilterState();
      void loadKeys();
    });
    $('[data-status-filter]').addEventListener('change', (event) => {
      statusFilter = event.target.value;
      void loadKeys();
    });
    $('[data-reset-filters]').addEventListener('click', resetFilters);
    $('[data-retry]').addEventListener('click', () => { void reload(); });
    allEventsButton.addEventListener('click', (event) => openAuditDialog(event.currentTarget));
    $('[data-dialog-close]').addEventListener('click', () => closeDialog());
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      closeDialog();
    });
    dialog.addEventListener('click', (event) => {
      // Нажатие на фон намеренно не закрывает диалог.
      if (event.target === dialog) event.preventDefault();
    });
    $('.cs-keys-brand').addEventListener('click', (event) => event.preventDefault());

    if (typeof services.subscribeOrganization === 'function') {
      const unsubscribe = services.subscribeOrganization(handleOrganizationChange);
      if (typeof unsubscribe === 'function') organizationUnsubscribe = unsubscribe;
    }

    $('[data-organization]').hidden = !organization.name;
    $('[data-organization]').textContent = organization.name;
    updatePermissionUI();
    void reload();

    return {
      refresh: reload,
      destroy() {
        if (destroyed) return;
        destroyed = true;
        organizationVersion += 1;
        if (listController) listController.abort();
        if (eventController) eventController.abort();
        if (typeof organizationUnsubscribe === 'function') organizationUnsubscribe();
        if (dialog.open) dialog.close();
        clearSecret();
        afterDialogClose = null;
        root.replaceChildren();
        root.classList.remove('cs-page--keys');
      }
    };
  }

  namespace.keys = { mount };
})(window);
