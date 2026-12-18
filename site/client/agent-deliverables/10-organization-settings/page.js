(function (global) {
  'use strict';

  const namespace = global.CreditShieldPages = global.CreditShieldPages || {};
  const TABS = ['Организация', 'Сотрудники', 'Роли и права', 'Безопасность', 'Уведомления'];
  const TAB_PERMISSIONS = ['viewOrganization', 'viewEmployees', 'viewRoles', 'viewSecurity', 'viewNotifications'];
  const SECTIONS = [
    { key: 'overview', label: 'Обзор' },
    { key: 'requestHistory', label: 'История запросов' },
    { key: 'apiKeys', label: 'API-ключи' },
    { key: 'documentation', label: 'Документация' },
    { key: 'billing', label: 'Тариф и платежи' },
    { key: 'settings', label: 'Настройки' }
  ];
  const EXTRAS = [
    { code: 'data.export', label: 'Экспорт данных' },
    { code: 'messages.view', label: 'Просмотр переписки' },
    { code: 'finance.view', label: 'Просмотр финансов' },
    { code: 'apiKeys.manage', label: 'Управление API-ключами' }
  ];
  const STATUS = {
    active: ['Активен', 'active'], invited: ['Приглашён', 'invited'],
    blocked: ['Заблокирован', 'blocked'], revoked: ['Доступ отозван', 'revoked']
  };
  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (char) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char];
    });
  }

  function plainObject(value) {
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  }

  function responseData(response) {
    if (response && response.data && !response.organization) return response.data;
    return response;
  }

  function isOwnerRole(role) {
    if (!role) return false;
    return role.isOwner === true || role.code === 'owner' || role.key === 'owner' || role.name === 'Владелец';
  }

  function normalizeStatus(value) {
    const key = String(value || '').toLowerCase();
    if (['active', 'активен'].includes(key)) return 'active';
    if (['invited', 'invitation', 'приглашён', 'приглашен'].includes(key)) return 'invited';
    if (['blocked', 'заблокирован'].includes(key)) return 'blocked';
    if (['revoked', 'доступ отозван', 'отозван'].includes(key)) return 'revoked';
    return key || 'unknown';
  }

  function formatDate(value, timezone) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    try {
      return new Intl.DateTimeFormat('ru-RU', {
        dateStyle: 'medium', timeStyle: 'short', timeZone: timezone || undefined
      }).format(date);
    } catch (_) {
      return new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'short' }).format(date);
    }
  }

  function validateIpv4List(value) {
    const entries = String(value || '').split(',').map(function (item) { return item.trim(); }).filter(Boolean);
    if (!entries.length) throw new Error('Укажите хотя бы один разрешённый IPv4-адрес.');
    const seen = new Set();
    entries.forEach(function (ip) {
      const parts = ip.split('.');
      if (parts.length !== 4 || !parts.every(function (part) {
        return /^(0|[1-9]\d{0,2})$/.test(part) && Number(part) <= 255;
      })) throw new Error('Проверьте IPv4-адреса. Используйте адреса через запятую, без диапазонов и CIDR.');
      seen.add(parts.map(Number).join('.'));
    });
    return Array.from(seen);
  }

  function mount(root, suppliedServices) {
    if (!root || typeof root.querySelector !== 'function') {
      throw new TypeError('CreditShield settings: root должен быть DOM-элементом.');
    }

    const services = plainObject(suppliedServices);
    const api = services.organizationSettings && typeof services.organizationSettings === 'object'
      ? services.organizationSettings : null;
    const page = root;
    const previous = page._csSettingsInstance;
    if (previous && typeof previous.destroy === 'function') previous.destroy();
    const hadPageClass = page.classList.contains('cs-page--settings');
    page.classList.add('cs-page--settings');

    let organizationId = services.organization && services.organization.id || services.organizationId || null;
    let snapshot = null;
    let activeTab = 0;
    let selectedRoleId = null;
    let dirty = false;
    let destroyed = false;
    let requestSequence = 0;
    let organizationGeneration = 0;
    let controller = null;
    let unsubscribeOrganization = null;
    let submitHandler = null;
    let dialogCloseHandler = null;
    let dialogCloseHandled = true;
    let noticeTimer = null;
    let notificationDraft = null;
    let busyAction = false;
    let restoreFocus = null;
    let dialogVersion = 0;
    const htmlElement = document.documentElement;
    const bodyElement = document.body;
    const hadHtmlClass = htmlElement.classList.contains('cs-settings-active');
    const hadBodyClass = Boolean(bodyElement && bodyElement.classList.contains('cs-settings-active'));
    htmlElement.classList.add('cs-settings-active');
    if (bodyElement) bodyElement.classList.add('cs-settings-active');

    page.innerHTML = `
      <div class="cs-settings-topline">
        <div class="cs-settings-breadcrumb">Настройки организации</div>
        <div class="cs-settings-connection" data-connection role="status" aria-live="polite">
          <span class="cs-settings-connection-dot" aria-hidden="true"></span><span data-connection-label>Проверяем подключение</span>
        </div>
      </div>
      <header class="cs-settings-heading">
        <div><h1>Настройки организации</h1><p>Управление доступом, политиками и параметрами рабочего пространства</p></div>
        <div class="cs-settings-org-badge" data-org-badge hidden></div>
      </header>
      <div class="cs-settings-notice" data-notice role="status" aria-live="polite" hidden></div>
      <nav class="cs-settings-tabs" data-tabs role="tablist" aria-label="Разделы настроек">
        ${TABS.map(function (label, index) { return '<button type="button" role="tab" id="cs-settings-tab-' + index + '" data-tab="' + index + '" aria-controls="cs-settings-panel" aria-selected="' + (index === 0) + '" tabindex="' + (index === 0 ? '0' : '-1') + '">' + label + '</button>'; }).join('')}
      </nav>
      <section class="cs-settings-panel" id="cs-settings-panel" role="tabpanel" aria-labelledby="cs-settings-tab-0" data-view aria-live="polite"></section>
      <dialog class="cs-settings-dialog" data-dialog aria-labelledby="cs-settings-dialog-title">
        <form class="cs-settings-dialog-inner" data-dialog-form>
          <header class="cs-settings-dialog-head"><h2 id="cs-settings-dialog-title" data-dialog-title></h2><button class="cs-settings-icon-button" type="button" data-dialog-close aria-label="Закрыть окно">×</button></header>
          <div class="cs-settings-dialog-body" data-dialog-body></div>
          <p class="cs-settings-dialog-error" data-dialog-error role="alert"></p>
          <footer class="cs-settings-dialog-actions" data-dialog-actions></footer>
        </form>
      </dialog>`;

    const tabsNode = page.querySelector('[data-tabs]');
    const viewNode = page.querySelector('[data-view]');
    const dialog = page.querySelector('[data-dialog]');
    const dialogForm = page.querySelector('[data-dialog-form]');
    const dialogTitle = page.querySelector('[data-dialog-title]');
    const dialogBody = page.querySelector('[data-dialog-body]');
    const dialogError = page.querySelector('[data-dialog-error]');
    const dialogActions = page.querySelector('[data-dialog-actions]');
    const noticeNode = page.querySelector('[data-notice]');
    const connectionNode = page.querySelector('[data-connection]');
    const connectionLabel = page.querySelector('[data-connection-label]');
    const orgBadge = page.querySelector('[data-org-badge]');

    function setNotice(message, type) {
      noticeNode.textContent = message || '';
      noticeNode.hidden = !message;
      noticeNode.dataset.type = type || 'info';
      if (noticeTimer) global.clearTimeout(noticeTimer);
      if (message) noticeTimer = global.setTimeout(function () { noticeNode.hidden = true; }, 7000);
    }

    function setConnection(state, label) {
      connectionNode.dataset.state = state;
      connectionLabel.textContent = label;
    }

    function syncShellOrganizationName(name) {
      if (!name) return;
      const shellLabel = document.querySelector('[data-shell-organization]');
      if (shellLabel) shellLabel.textContent = name;
    }

    function permission(code) {
      return Boolean(snapshot && snapshot.permissions && snapshot.permissions[code] === true);
    }

    function actionAvailable(method, permissionCode) {
      return Boolean(api && typeof api[method] === 'function' && (!permissionCode || permission(permissionCode)));
    }

    function roleById(id) {
      return (snapshot && Array.isArray(snapshot.roles) ? snapshot.roles : []).find(function (role) {
        return String(role.id) === String(id);
      }) || null;
    }

    function employeeRole(employee) {
      return roleById(employee.roleId != null ? employee.roleId : employee.role && employee.role.id) ||
        (employee.role && typeof employee.role === 'object' ? employee.role : null);
    }

    function assignableRoles() {
      if (!snapshot || !snapshot.delegation || !Array.isArray(snapshot.delegation.roleIds)) return [];
      return snapshot.roles.filter(function (role) {
        return snapshot.delegation.roleIds.some(function (id) { return String(id) === String(role.id); }) && !isOwnerRole(role);
      });
    }

    function displayValue(value) {
      return value == null || value === '' ? '—' : String(value);
    }

    function button(label, action, className, disabled, extra) {
      return '<button type="button" class="' + (className || 'cs-settings-button') + '" data-action="' + escapeHtml(action) + '"' +
        (disabled ? ' disabled' : '') + (extra ? ' ' + extra : '') + '>' + label + '</button>';
    }

    function field(label, name, value, type, options) {
      const config = options || {};
      const id = 'cs-settings-field-' + name;
      return '<label class="cs-settings-field' + (config.full ? ' cs-settings-field--full' : '') + '" for="' + id + '">' +
        '<span>' + escapeHtml(label) + '</span>' +
        (type === 'select'
          ? '<select id="' + id + '" name="' + name + '" ' + (config.disabled ? 'disabled' : '') + '>' + (config.options || []).map(function (option) {
            return '<option value="' + escapeHtml(option.value) + '" ' + (String(option.value) === String(value) ? 'selected' : '') + '>' + escapeHtml(option.label) + '</option>';
          }).join('') + '</select>'
          : type === 'textarea'
            ? '<textarea id="' + id + '" name="' + name + '" rows="3" ' + (config.disabled ? 'disabled' : '') + '>' + escapeHtml(value || '') + '</textarea>'
            : '<input id="' + id + '" name="' + name + '" type="' + (type || 'text') + '" value="' + escapeHtml(value || '') + '" ' +
              (config.required ? 'required ' : '') + (config.maxlength ? 'maxlength="' + config.maxlength + '" ' : '') + (config.disabled ? 'disabled ' : '') + 'autocomplete="off">') +
        (config.hint ? '<small>' + escapeHtml(config.hint) + '</small>' : '') + '</label>';
    }

    function openDialog(title, body, confirmLabel, onConfirm, options) {
      if (destroyed) return;
      const config = options || {};
      const currentDialogVersion = ++dialogVersion;
      if (!dialog.open) restoreFocus = page.contains(document.activeElement) ? document.activeElement : null;
      dialog.dataset.dialogVersion = String(currentDialogVersion);
      dialogTitle.textContent = title;
      dialogBody.innerHTML = body;
      dialogError.textContent = '';
      dialogActions.innerHTML = '<button type="button" class="cs-settings-button cs-settings-button--secondary" data-dialog-cancel>Отмена</button>' +
        '<button type="submit" class="' + (config.danger ? 'cs-settings-button cs-settings-button--danger' : 'cs-settings-button cs-settings-button--primary') + '" data-dialog-confirm>' + escapeHtml(confirmLabel || 'Подтвердить') + '</button>';
      submitHandler = onConfirm;
      dialogCloseHandler = typeof config.onClose === 'function' ? config.onClose : null;
      dialogForm.onsubmit = async function (event) {
        event.preventDefault();
        if (busyAction || typeof submitHandler !== 'function') return;
        busyAction = true;
        const submit = dialog.querySelector('[data-dialog-confirm]');
        const closeButton = dialog.querySelector('[data-dialog-close]');
        const cancelButton = dialog.querySelector('[data-dialog-cancel]');
        submit.disabled = true;
        if (closeButton) closeButton.disabled = true;
        if (cancelButton) cancelButton.disabled = true;
        submit.textContent = 'Отправляем…';
        dialogError.textContent = '';
        try {
          const currentHandler = submitHandler;
          await currentHandler(dialog);
          if (dialog.open && dialogVersion === currentDialogVersion) closeDialog();
        } catch (error) {
          if (dialogVersion === currentDialogVersion && dialog.open) {
            dialogError.textContent = error && error.message ? error.message : 'Операция не подтверждена сервером. Проверьте состояние и повторите позже.';
            submit.disabled = false;
            if (closeButton) closeButton.disabled = false;
            if (cancelButton) cancelButton.disabled = false;
            submit.textContent = confirmLabel || 'Подтвердить';
          }
        } finally {
          busyAction = false;
        }
      };
      dialog.querySelector('[data-dialog-close]').onclick = closeDialog;
      dialog.querySelector('[data-dialog-cancel]').onclick = closeDialog;
      if (!dialog.open) {
        dialogCloseHandled = false;
        if (typeof dialog.showModal === 'function') dialog.showModal(); else dialog.setAttribute('open', '');
      }
      const focusTarget = dialog.querySelector('input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])');
      if (focusTarget) focusTarget.focus();
    }

    function finalizeDialogClose() {
      if (dialogCloseHandled) return;
      dialogCloseHandled = true;
      submitHandler = null;
      const afterClose = dialogCloseHandler;
      dialogCloseHandler = null;
      if (typeof afterClose === 'function') {
        try { afterClose(); } catch (_) { /* Closing a confirmation must not leave the dialog trapped. */ }
      }
      if (!destroyed && restoreFocus && restoreFocus.isConnected) restoreFocus.focus();
      restoreFocus = null;
    }

    function closeDialog() {
      if (dialog.open && typeof dialog.close === 'function') dialog.close();
      else dialog.removeAttribute('open');
      finalizeDialogClose();
    }

    dialog.addEventListener('close', finalizeDialogClose);
    dialog.addEventListener('cancel', function () {
      global.setTimeout(finalizeDialogClose, 0);
    });

    function confirmed(response, property) {
      if (!response || response.ok !== true) throw new Error(response && response.message || 'Сервер не подтвердил операцию. Изменения не применены.');
      if (property && !response[property]) throw new Error('Сервер не вернул подтверждённую запись. Обратитесь к администратору.');
      return response;
    }

    function captureOrganization() {
      return { id: organizationId, generation: organizationGeneration };
    }

    function isCurrentOrganization(token) {
      return !destroyed && token && token.generation === organizationGeneration &&
        String(token.id || '') === String(organizationId || '');
    }

    async function mutate(method, args, property, token) {
      let response;
      try {
        response = await api[method](args);
      } catch (error) {
        if (!isCurrentOrganization(token)) return null;
        throw error;
      }
      if (!isCurrentOrganization(token)) return null;
      return confirmed(response, property);
    }

    async function reloadAfterMutation(message, token) {
      if (!isCurrentOrganization(token)) return false;
      await load({ preserveNotice: true });
      if (!isCurrentOrganization(token)) return false;
      if (snapshot) setNotice(message + ' Сервер подтвердил операцию.', 'success');
      else setNotice(message + ' Сервер подтвердил операцию, но обновить отображаемые данные не удалось. Повторите загрузку.', 'info');
      return true;
    }

    function getRoleName(roleId) {
      const role = roleById(roleId);
      return role ? role.name : 'Роль не определена';
    }

    function currentOwnerCount() {
      if (!snapshot) return 0;
      return snapshot.employees.filter(function (employee) {
        return normalizeStatus(employee.status) === 'active' && isOwnerRole(employeeRole(employee));
      }).length;
    }

    function isLastOwner(employee) {
      return isOwnerRole(employeeRole(employee)) && currentOwnerCount() <= 1;
    }

    function formatLegalStatus(org) {
      const request = org.legalChangeRequest || snapshot.legalChangeRequest || null;
      if (!request) return '';
      const labels = {
        pending: 'На рассмотрении', review: 'На рассмотрении', approved: 'Одобрено',
        rejected: 'Возвращено на доработку', returned: 'Возвращено на доработку'
      };
      const state = String(request.status || '').toLowerCase();
      return '<div class="cs-settings-request-status"><span>Последний запрос: <strong>' + escapeHtml(labels[state] || request.status || 'Статус не определён') + '</strong></span>' +
        (request.updatedAt ? '<small>Обновлён ' + escapeHtml(formatDate(request.updatedAt, org.timezone)) + '</small>' : '') +
        (request.reason ? '<p>' + escapeHtml(request.reason) + '</p>' : '') + '</div>';
    }

    function renderLoading() {
      viewNode.innerHTML = '<div class="cs-settings-card cs-settings-state"><span class="cs-settings-spinner" aria-hidden="true"></span><h2>Загружаем настройки</h2><p>Получаем данные текущей организации и проверяем полномочия.</p></div>';
    }

    function renderUnavailable(error) {
      const message = error ? error.message : 'Сервис настроек организации не подключён. Данные не запрашиваются и изменения недоступны.';
      viewNode.innerHTML = '<div class="cs-settings-card cs-settings-state"><div class="cs-settings-state-icon" aria-hidden="true">!</div><h2>' +
        (error ? 'Не удалось загрузить настройки' : 'Сервис не подключён') + '</h2><p>' + escapeHtml(message) + '</p>' +
        (api && typeof api.get === 'function' ? button('Повторить загрузку', 'retry', 'cs-settings-button cs-settings-button--secondary') : '') + '</div>';
    }

    function renderDenied() {
      viewNode.innerHTML = '<div class="cs-settings-card cs-settings-state"><h2>Нет доступа к разделу</h2><p>Для просмотра этой вкладки требуется отдельное разрешение организации. Запросите доступ у владельца.</p></div>';
    }

    function render() {
      if (destroyed) return;
      const org = snapshot && snapshot.organization;
      if (org && org.displayName) {
        orgBadge.hidden = false;
        orgBadge.textContent = org.displayName;
        syncShellOrganizationName(org.displayName);
      } else {
        orgBadge.hidden = true;
        orgBadge.textContent = '';
      }
      tabsNode.querySelectorAll('[data-tab]').forEach(function (tab, index) {
        const active = index === activeTab;
        tab.setAttribute('aria-selected', String(active));
        tab.tabIndex = active ? 0 : -1;
      });
      viewNode.setAttribute('aria-labelledby', 'cs-settings-tab-' + activeTab);
      if (!snapshot) {
        if (loading) renderLoading();
        else renderUnavailable(loadError);
        return;
      }
      if (!permission(TAB_PERMISSIONS[activeTab])) {
        renderDenied();
        return;
      }
      const renderers = [renderOrganization, renderEmployees, renderRoles, renderSecurity, renderNotifications];
      renderers[activeTab]();
    }

    let loading = false;
    let loadError = null;

    async function load(options) {
      const config = options || {};
      if (destroyed) return;
      if (!api || typeof api.get !== 'function') {
        snapshot = null;
        loading = false;
        loadError = null;
        setConnection('disconnected', 'Сервис не подключён');
        render();
        return;
      }
      if (controller) controller.abort();
      controller = typeof AbortController === 'function' ? new AbortController() : null;
      const sequence = ++requestSequence;
      loading = true;
      loadError = null;
      if (!config.preserveNotice) setNotice('', 'info');
      setConnection('loading', 'Загружаем данные');
      render();
      try {
        const response = await api.get({ organizationId: organizationId, signal: controller ? controller.signal : undefined });
        if (destroyed || sequence !== requestSequence) return;
        const data = responseData(response);
        if (!data || !data.organization || typeof data.organization !== 'object') {
          throw new Error('Ответ сервера не содержит объект организации.');
        }
        if (organizationId && data.organization.id && String(data.organization.id) !== String(organizationId)) {
          throw new Error('Ответ относится к другой организации. Данные не отображены.');
        }
        snapshot = {
          organization: plainObject(data.organization),
          permissions: plainObject(data.permissions),
          delegation: plainObject(data.delegation),
          employees: Array.isArray(data.employees) ? data.employees : [],
          roles: Array.isArray(data.roles) ? data.roles : [],
          security: plainObject(data.security),
          notifications: plainObject(data.notifications),
          legalChangeRequest: data.legalChangeRequest || null,
          timezones: Array.isArray(data.timezones) ? data.timezones : [],
          revision: data.revision || null
        };
        organizationId = snapshot.organization.id || organizationId;
        if (!roleById(selectedRoleId)) selectedRoleId = snapshot.roles[0] ? snapshot.roles[0].id : null;
        notificationDraft = null;
        dirty = false;
        loading = false;
        loadError = null;
        setConnection('connected', 'Данные получены от сервера');
        render();
      } catch (error) {
        if (destroyed || sequence !== requestSequence || error && error.name === 'AbortError') return;
        loading = false;
        loadError = error instanceof Error ? error : new Error('Не удалось получить настройки.');
        snapshot = null;
        setConnection('error', 'Не удалось загрузить');
        render();
      }
    }

    function renderOrganization() {
      const org = snapshot.organization;
      const fields = [
        ['Юридическое наименование', org.legalName], ['ИНН', org.taxId], ['КПП', org.kpp],
        ['ОГРН', org.ogrn], ['Юридический адрес', org.legalAddress]
      ];
      const verified = org.legalVerified === true
        ? '<span class="cs-settings-pill cs-settings-pill--success">✓ Проверены</span>'
        : '<span class="cs-settings-pill cs-settings-pill--muted">Статус не подтверждён</span>';
      const request = org.legalChangeRequest || snapshot.legalChangeRequest;
      const requestDisabled = !actionAvailable('requestLegalDetailsChange', 'requestLegalChange') || request && ['pending', 'review'].includes(String(request.status).toLowerCase());
      const timezoneOptions = Array.isArray(snapshot.timezones) ? snapshot.timezones.map(function (zone) {
        return { value: zone.id || zone.value, label: zone.label || zone.name || zone.id || zone.value };
      }) : [];
      const currentTimezone = org.timezone || '';
      const timezoneLabel = timezoneOptions.find(function (zone) { return zone.value === currentTimezone; });
      const canEdit = actionAvailable('updateOrganization', 'updateOrganization');
      viewNode.innerHTML = `
        <section class="cs-settings-card" aria-labelledby="cs-settings-legal-title">
          <div class="cs-settings-card-head"><div><h2 id="cs-settings-legal-title">Реквизиты</h2>${verified}</div>
            ${button('Запросить изменение ↗', 'legal-request', 'cs-settings-text-button', requestDisabled)}
          </div>
          <dl class="cs-settings-facts">${fields.map(function (item, index) {
            return '<div class="cs-settings-fact cs-settings-fact--' + index + '"><dt>' + item[0] + '</dt><dd>' + escapeHtml(displayValue(item[1])) + '</dd></div>';
          }).join('')}</dl>
          ${formatLegalStatus(org)}
          <p class="cs-settings-helper">Действующие юридические реквизиты доступны только для просмотра. Изменения вступят в силу после одобрения администрацией CreditShield.</p>
        </section>
        <section class="cs-settings-card" aria-labelledby="cs-settings-orgform-title">
          <div class="cs-settings-card-head"><h2 id="cs-settings-orgform-title">Настройки кабинета</h2><span class="cs-settings-card-caption">Не меняют юридическое наименование</span></div>
          <form data-form="organization" novalidate>
            <div class="cs-settings-fields-grid">
              ${field('Название в кабинете', 'displayName', org.displayName, 'text', { required: true, maxlength: 120, disabled: !canEdit })}
              ${field('Часовой пояс', 'timezone', currentTimezone, 'select', { disabled: !canEdit, options: timezoneOptions.length ? timezoneOptions : [{ value: currentTimezone, label: timezoneLabel ? timezoneLabel.label : (currentTimezone || 'Не задан') }] })}
              ${field('Почта для связи', 'contactEmail', org.contactEmail, 'email', { required: true, maxlength: 254, disabled: !canEdit })}
              ${field('Почта для счетов', 'billingEmail', org.billingEmail, 'email', { required: true, maxlength: 254, disabled: !canEdit })}
            </div>
            <div class="cs-settings-form-footer"><span class="cs-settings-form-hint">${canEdit ? 'Новые значения применяются после подтверждения сервера.' : 'У вас нет права изменять настройки кабинета.'}</span>
              <div class="cs-settings-form-actions"><button type="button" class="cs-settings-button cs-settings-button--secondary" data-action="undo-organization" ${!canEdit ? 'disabled' : ''}>Отменить</button>
                <button type="submit" class="cs-settings-button cs-settings-button--primary" ${!canEdit ? 'disabled' : ''}>Сохранить изменения</button></div>
            </div>
          </form>
        </section>`;
    }

    function renderEmployeeRows() {
      const target = viewNode.querySelector('[data-employee-table]');
      if (!target) return;
      const search = (viewNode.querySelector('[data-employee-search]')?.value || '').trim().toLocaleLowerCase('ru');
      const roleFilter = viewNode.querySelector('[data-employee-role]')?.value || '';
      const list = snapshot.employees.filter(function (employee) {
        const match = (String(employee.name || '') + ' ' + String(employee.email || '')).toLocaleLowerCase('ru').includes(search);
        const employeeRoleId = employee.roleId != null ? employee.roleId : employee.role && employee.role.id;
        const roleMatch = !roleFilter || String(employeeRoleId) === String(roleFilter);
        return match && roleMatch;
      });
      if (!list.length) {
        target.innerHTML = '<div class="cs-settings-empty"><strong>Сотрудники не найдены</strong><span>Измените поисковый запрос или пригласите сотрудника.</span></div>';
        return;
      }
      target.innerHTML = '<div class="cs-settings-table-wrap"><table class="cs-settings-table cs-settings-table--employees"><thead><tr><th>Сотрудник</th><th>Роль</th><th>Последний вход</th><th>Статус</th><th><span class="cs-settings-sr-only">Действия</span></th></tr></thead><tbody>' +
        list.map(function (employee) {
          const state = normalizeStatus(employee.status);
          const status = STATUS[state] || [employee.status || 'Неизвестно', 'unknown'];
          const initials = String(employee.name || employee.email || '?').trim().split(/[\s@]+/).slice(0, 2).map(function (part) { return part.charAt(0); }).join('').toLocaleUpperCase('ru');
          const last = employee.lastLoginAt ? formatDate(employee.lastLoginAt, snapshot.organization.timezone) : (employee.lastLogin || (state === 'invited' ? 'Не входил' : '—'));
          const canManage = permission('manageEmployees');
          const options = [];
          if (canManage && state !== 'revoked') {
            if (!(isOwnerRole(employeeRole(employee)) && currentOwnerCount() <= 1)) options.push('<button type="button" data-employee-action="change-role" data-employee-id="' + escapeHtml(employee.id) + '">Сменить роль</button>');
            if (state === 'active' && !(isOwnerRole(employeeRole(employee)) && currentOwnerCount() <= 1)) options.push('<button type="button" data-employee-action="block" data-employee-id="' + escapeHtml(employee.id) + '">Заблокировать</button>');
            if (state === 'blocked') options.push('<button type="button" data-employee-action="restore" data-employee-id="' + escapeHtml(employee.id) + '">Восстановить доступ</button>');
            if (state === 'invited') options.push('<button type="button" data-employee-action="cancel-invitation" data-employee-id="' + escapeHtml(employee.id) + '">Отменить приглашение</button>');
            if (state !== 'revoked' && !(isOwnerRole(employeeRole(employee)) && currentOwnerCount() <= 1)) options.push('<button type="button" class="is-danger" data-employee-action="revoke" data-employee-id="' + escapeHtml(employee.id) + '">Отозвать доступ</button>');
          }
          return '<tr><td data-label="Сотрудник"><div class="cs-settings-person"><span class="cs-settings-person-avatar">' + escapeHtml(initials) + '</span><span><strong>' + escapeHtml(employee.name || 'Имя не задано') + '</strong><small>' + escapeHtml(employee.email || '—') + '</small></span></div></td>' +
            '<td data-label="Роль">' + escapeHtml(getRoleName(employee.roleId != null ? employee.roleId : employee.role && employee.role.id)) + '</td><td data-label="Последний вход">' + escapeHtml(last) + '</td>' +
            '<td data-label="Статус"><span class="cs-settings-status" data-status="' + escapeHtml(status[1]) + '">' + escapeHtml(status[0]) + '</span></td>' +
            '<td class="cs-settings-row-actions" data-label="Действия">' + (options.length ? '<details class="cs-settings-row-menu"><summary aria-label="Действия для ' + escapeHtml(employee.name || employee.email) + '">•••</summary><div>' + options.join('') + '</div></details>' : '<span class="cs-settings-muted">—</span>') + '</td></tr>';
        }).join('') + '</tbody></table></div>';
    }

    function renderEmployees() {
      const canInvite = actionAvailable('inviteEmployee', 'inviteEmployee') && assignableRoles().length > 0;
      viewNode.innerHTML = `<section class="cs-settings-card">
        <div class="cs-settings-card-head"><h2>Сотрудники <span class="cs-settings-count">${snapshot.employees.length}</span></h2>${button('＋ Пригласить сотрудника', 'invite-employee', 'cs-settings-button cs-settings-button--primary', !canInvite)}</div>
        <div class="cs-settings-filterbar">
          <label class="cs-settings-search"><span class="cs-settings-sr-only">Поиск по имени или почте</span><input type="search" data-employee-search placeholder="Поиск по имени или почте" autocomplete="off"></label>
          <label class="cs-settings-filter"><span class="cs-settings-sr-only">Фильтр по роли</span><select data-employee-role><option value="">Все роли</option>${snapshot.roles.map(function (role) { return '<option value="' + escapeHtml(role.id) + '">' + escapeHtml(role.name) + '</option>'; }).join('')}</select></label>
        </div>
        <div data-employee-table>${snapshot.employees.length ? '' : '<div class="cs-settings-empty"><strong>Сотрудников пока нет</strong><span>Добавьте сотрудника после подключения приглашений.</span></div>'}</div>
        ${!canInvite ? '<p class="cs-settings-helper">Приглашение доступно только с разрешением сервера и хотя бы одной делегируемой ролью.</p>' : ''}
      </section>`;
      renderEmployeeRows();
    }

    function permissionValue(role, code) {
      return Boolean(role && role.permissions && role.permissions[code] === true);
    }

    function delegable(code) {
      return Boolean(snapshot.delegation && Array.isArray(snapshot.delegation.permissions) && snapshot.delegation.permissions.includes(code));
    }

    function renderRoleMatrix(role, editable) {
      const canGrant = editable && permission('editRoles');
      const rows = SECTIONS.map(function (section) {
        const viewCode = section.key + '.view';
        const manageCode = section.key + '.manage';
        return '<tr><th scope="row">' + escapeHtml(section.label) + '</th>' +
          '<td><label class="cs-settings-permission-check"><input type="checkbox" data-role-permission="' + viewCode + '" ' + (permissionValue(role, viewCode) ? 'checked' : '') + ' ' + (!canGrant || !delegable(viewCode) ? 'disabled' : '') + '><span class="cs-settings-sr-only">Просмотр: ' + escapeHtml(section.label) + '</span></label></td>' +
          '<td><label class="cs-settings-permission-check"><input type="checkbox" data-role-permission="' + manageCode + '" ' + (permissionValue(role, manageCode) ? 'checked' : '') + ' ' + (!canGrant || !delegable(manageCode) ? 'disabled' : '') + '><span class="cs-settings-sr-only">Управление: ' + escapeHtml(section.label) + '</span></label></td></tr>';
      }).join('');
      const extraRows = EXTRAS.filter(function (extra) { return extra.code !== 'apiKeys.manage'; }).map(function (extra) {
        const checked = permissionValue(role, extra.code);
        return '<label class="cs-settings-extra"><input type="checkbox" data-role-permission="' + extra.code + '" ' + (checked ? 'checked' : '') + ' ' + (!canGrant || !delegable(extra.code) ? 'disabled' : '') + '><span>' + escapeHtml(extra.label) + '</span>' +
          (!delegable(extra.code) ? '<small>Недоступно для делегирования</small>' : '') + '</label>';
      }).join('');
      return '<div class="cs-settings-table-wrap"><table class="cs-settings-table cs-settings-table--permissions"><thead><tr><th>Раздел</th><th>Просмотр</th><th>Управление</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
        '<div class="cs-settings-extra-list"><h3>Дополнительные разрешения</h3>' + extraRows + '</div>';
    }

    function renderRoles() {
      const role = roleById(selectedRoleId) || snapshot.roles[0] || null;
      const canPreviewImpact = api && typeof api.previewRoleChange === 'function';
      const canCopy = actionAvailable('createRole', 'createRoles') && canPreviewImpact;
      const canEdit = role && !role.system && role.editable !== false && actionAvailable('updateRole', 'editRoles') && canPreviewImpact;
      if (!role) {
        viewNode.innerHTML = '<div class="cs-settings-card cs-settings-empty"><strong>Роли не получены</strong><span>Сервер не вернул доступные роли.</span></div>';
        return;
      }
      viewNode.innerHTML = `<section class="cs-settings-card cs-settings-roles">
        <aside class="cs-settings-role-list"><h2>Роли</h2><div class="cs-settings-role-options">${snapshot.roles.map(function (item) {
          return '<button type="button" data-role-select="' + escapeHtml(item.id) + '" class="' + (String(item.id) === String(role.id) ? 'is-selected' : '') + '" aria-pressed="' + (String(item.id) === String(role.id)) + '">' + escapeHtml(item.name) + (item.system ? '<small>Системная</small>' : '') + '</button>';
        }).join('')}</div>${button('＋ Создать роль', 'create-role', 'cs-settings-button cs-settings-button--outline', !canCopy)}</aside>
        <div class="cs-settings-role-detail">
          <div class="cs-settings-card-head"><div><h2>${escapeHtml(role.name)}</h2><span class="cs-settings-pill cs-settings-pill--muted">${role.system ? 'Системная роль' : 'Пользовательская роль'}</span></div>
            ${button('▢ Создать копию', 'copy-role', 'cs-settings-button cs-settings-button--outline', !canCopy)}</div>
          ${renderRoleMatrix(role, false)}
          ${canEdit ? button('Изменить роль', 'edit-role', 'cs-settings-button cs-settings-button--primary') : '<p class="cs-settings-helper">Системные роли доступны только для просмотра. Копия получает независимые настройки.</p>'}
          ${!Array.isArray(snapshot.delegation.permissions) ? '<p class="cs-settings-helper">Сервер не предоставил список делегируемых разрешений. Создание и редактирование ролей закрыто.</p>' : ''}
        </div>
      </section>`;
    }

    function rolePermissionDraft(source, copy) {
      const result = {};
      const existing = plainObject(source && source.permissions);
      SECTIONS.forEach(function (section) {
        ['view', 'manage'].forEach(function (verb) {
          const code = section.key + '.' + verb;
          result[code] = Boolean(existing[code] === true && (!copy || delegable(code)));
        });
      });
      EXTRAS.forEach(function (extra) {
        result[extra.code] = Boolean(existing[extra.code] === true && (!copy || delegable(extra.code)));
      });
      return result;
    }

    function validateRolePermissions(values) {
      SECTIONS.forEach(function (section) {
        if (values[section.key + '.manage'] && !values[section.key + '.view']) {
          throw new Error('Для управления разделом «' + section.label + '» требуется разрешить просмотр.');
        }
      });
      if (values['messages.view'] && !values['requestHistory.view']) throw new Error('Просмотр переписки требует отдельного права просмотра истории запросов.');
      if (values['finance.view'] && !values['billing.view']) throw new Error('Просмотр финансов требует права просмотра раздела «Тариф и платежи».');
      if (values['data.export'] && !['overview.view', 'requestHistory.view', 'apiKeys.view'].some(function (code) { return values[code]; })) {
        throw new Error('Экспорт данных требует хотя бы одного разрешённого к просмотру источника.');
      }
      Object.keys(values).forEach(function (code) {
        if (values[code] && !delegable(code)) throw new Error('Разрешение «' + code + '» не входит в делегируемый набор.');
      });
    }

    function openRoleEditor(source, existingRole) {
      if (!actionAvailable(existingRole ? 'updateRole' : 'createRole', existingRole ? 'editRoles' : 'createRoles')) return;
      if (!api || typeof api.previewRoleChange !== 'function') {
        setNotice('Сервис предварительной оценки влияния изменений роли не подключён. Изменение недоступно.', 'error');
        return;
      }
      if (!snapshot.delegation || !Array.isArray(snapshot.delegation.permissions)) {
        setNotice('Сервер не предоставил делегируемые разрешения. Редактирование закрыто.', 'error');
        return;
      }
      const values = rolePermissionDraft(source, !existingRole);
      const proposedName = existingRole ? source.name : (source ? source.name + ' — копия' : '');
      const markup = field('Название роли', 'role-name', proposedName, 'text', { required: true, maxlength: 60 }) +
        '<p class="cs-settings-helper">Можно включать только права из набора, делегированного текущему пользователю.</p>' +
        '<div class="cs-settings-table-wrap"><table class="cs-settings-table cs-settings-table--permissions"><thead><tr><th>Раздел</th><th>Просмотр</th><th>Управление</th></tr></thead><tbody>' +
        SECTIONS.map(function (section) {
          return '<tr><th scope="row">' + escapeHtml(section.label) + '</th>' + ['view', 'manage'].map(function (verb) {
            const code = section.key + '.' + verb;
            return '<td><label class="cs-settings-permission-check"><input type="checkbox" data-editor-permission="' + code + '" ' + (values[code] ? 'checked' : '') + ' ' + (!delegable(code) ? 'disabled' : '') + '><span class="cs-settings-sr-only">' + (verb === 'view' ? 'Просмотр' : 'Управление') + ': ' + escapeHtml(section.label) + '</span></label></td>';
          }).join('') + '</tr>';
        }).join('') + '</tbody></table></div><div class="cs-settings-extra-list"><h3>Дополнительные разрешения</h3>' +
        EXTRAS.filter(function (extra) { return extra.code !== 'apiKeys.manage'; }).map(function (extra) {
          return '<label class="cs-settings-extra"><input type="checkbox" data-editor-permission="' + extra.code + '" ' + (values[extra.code] ? 'checked' : '') + ' ' + (!delegable(extra.code) ? 'disabled' : '') + '><span>' + escapeHtml(extra.label) + '</span></label>';
        }).join('') + '</div>';
      openDialog(existingRole ? 'Изменить роль' : (source ? 'Создать копию роли' : 'Создать роль'), markup, 'Проверить изменения', async function (dialogRoot) {
        const name = dialogRoot.querySelector('[name="role-name"]').value.trim();
        if (!name) throw new Error('Укажите название роли.');
        if (snapshot.roles.some(function (role) { return String(role.id) !== String(existingRole && existingRole.id) && role.name.trim().toLocaleLowerCase('ru') === name.toLocaleLowerCase('ru'); })) {
          throw new Error('Роль с таким названием уже существует.');
        }
        const rights = {};
        dialogRoot.querySelectorAll('[data-editor-permission]').forEach(function (input) {
          const code = input.getAttribute('data-editor-permission');
          rights[code] = input.disabled ? Boolean(values[code]) : input.checked;
        });
        validateRolePermissions(rights);
        if (Object.keys(rights).some(function (code) { return rights[code] && !delegable(code); })) throw new Error('В роли присутствуют неделегируемые полномочия.');
        const payload = { name: name, permissions: rights, expectedRevision: snapshot.revision || null };
        if (typeof api.previewRoleChange !== 'function') throw new Error('Сервис предварительной проверки влияния роли не подключён. Сохранение недоступно.');
        const token = captureOrganization();
        const dialogVersionAtRequest = dialogRoot.dataset.dialogVersion;
        const previewResponse = await api.previewRoleChange({ organizationId: token.id, roleId: existingRole ? existingRole.id : null, role: payload });
        if (!isCurrentOrganization(token) || !dialogRoot.open || dialogRoot.dataset.dialogVersion !== dialogVersionAtRequest) return;
        const preview = confirmed(previewResponse, 'impact');
        if (!preview.impact.token) throw new Error('Сервер не вернул токен предварительной проверки. Сохранение отменено.');
        if (preview.impact.allowed === false) throw new Error(preview.impact.reason || 'Сервер запретил эту комбинацию разрешений.');
        const affected = Array.isArray(preview.impact.affectedEmployees) ? preview.impact.affectedEmployees : [];
        const summary = '<div class="cs-settings-note cs-settings-note--warning"><strong>Изменения затронут назначенных сотрудников.</strong><p>Сервер предварительно оценил последствия. После подтверждения права роли будут обновлены для всех её назначений.</p></div>' +
          '<p class="cs-settings-impact-count">Сотрудников под влиянием: <strong>' + Number(preview.impact.affectedCount == null ? affected.length : preview.impact.affectedCount) + '</strong></p>' +
          (affected.length ? '<ul class="cs-settings-impact-list">' + affected.slice(0, 8).map(function (employee) { return '<li>' + escapeHtml(employee.name || employee.email || employee.id) + '</li>'; }).join('') + '</ul>' : '<p class="cs-settings-helper">Нет назначенных сотрудников или сервер не вернул список.</p>') +
          '<p class="cs-settings-helper">Проверка полномочий будет повторена сервером при окончательном сохранении.</p>';
        openDialog('Подтвердите влияние роли', summary, existingRole ? 'Сохранить роль' : 'Создать роль', async function () {
          const saveToken = captureOrganization();
          const method = existingRole ? 'updateRole' : 'createRole';
          const result = await mutate(method, { organizationId: saveToken.id, roleId: existingRole ? existingRole.id : undefined, role: payload, impactToken: preview.impact.token }, 'role', saveToken);
          if (!result || !isCurrentOrganization(saveToken)) return;
          selectedRoleId = result.role.id;
          await reloadAfterMutation(existingRole ? 'Роль обновлена.' : 'Роль создана.', saveToken);
        });
      });
    }

    function renderSecurity() {
      const security = snapshot.security;
      const mfaRequired = security.mfaRequired === true || Boolean(security.mfa && security.mfa.required === true);
      const mfaKnown = typeof security.mfaRequired === 'boolean' || Boolean(security.mfa && typeof security.mfa.required === 'boolean');
      const ip = plainObject(security.ipRestriction);
      const ipEnabled = ip.enabled === true;
      const ipRequired = ip.required === true || security.ipRestrictionRequired === true;
      const canPolicy = actionAvailable('updateSecurityPolicy', 'manageSecurityPolicies');
      const sessions = Array.isArray(security.sessions) ? security.sessions : [];
      viewNode.innerHTML = `<section class="cs-settings-card">
        <h2>Политики доступа</h2>
        <div class="cs-settings-policy-row"><div><strong>Обязательная двухфакторная аутентификация</strong><small>${mfaRequired ? 'Требование подтверждено серверной политикой и не может быть отключено здесь.' : mfaKnown ? 'Обязательное требование не включено. Администратор может сделать 2FA обязательной для сотрудников.' : 'Статус политики не подтверждён; изменение заблокировано до ответа сервера.'}</small></div>
          <label class="cs-settings-switch"><input type="checkbox" data-mfa-state ${mfaRequired ? 'checked' : ''} ${mfaRequired || !mfaKnown || !canPolicy ? 'disabled' : ''} aria-label="Обязательная двухфакторная аутентификация"><span></span></label>
        </div>
        <div class="cs-settings-policy-row"><div><strong>Ограничение входа по IP-адресам</strong><small>${ipRequired ? 'Обязательная политика организации.' : ipEnabled ? 'Вход разрешён только с адресов из списка.' : 'Ограничение по IP не включено.'}</small></div>
          <label class="cs-settings-switch"><input type="checkbox" data-ip-state ${ipEnabled ? 'checked' : ''} disabled aria-label="Ограничение входа по IP"><span></span></label>
          ${button('Настроить', 'configure-ip', 'cs-settings-text-button', !canPolicy)}
        </div>
        ${Array.isArray(ip.allowlist) && ip.allowlist.length ? '<div class="cs-settings-ip-list"><span>Разрешённые адреса</span>' + ip.allowlist.map(function (address) { return '<code>' + escapeHtml(address) + '</code>'; }).join('') + '</div>' : ''}
      </section>
      <section class="cs-settings-card">
        <div class="cs-settings-card-head"><h2>Активные сессии <span class="cs-settings-count">${sessions.length}</span></h2>${button('Журнал действий ↗', 'audit-log', 'cs-settings-text-button', !actionAvailable('listAudit', 'viewAudit'))}</div>
        ${sessions.length ? '<div class="cs-settings-table-wrap"><table class="cs-settings-table cs-settings-table--sessions"><thead><tr><th>Сотрудник</th><th>Устройство</th><th>Активность</th><th></th></tr></thead><tbody>' + sessions.map(function (session) {
          const person = session.employeeName || getEmployeeName(session.employeeId) || 'Сотрудник';
          return '<tr><td data-label="Сотрудник"><strong>' + escapeHtml(person) + '</strong></td><td data-label="Устройство">' + escapeHtml(session.device || '—') + '</td><td data-label="Активность">' + (session.current ? '<strong>Текущая сессия</strong>' : escapeHtml(formatDate(session.lastActiveAt, snapshot.organization.timezone))) + '</td><td>' +
            (session.current ? '<span class="cs-settings-pill cs-settings-pill--muted">Текущая</span>' : button('Завершить', 'terminate-session', 'cs-settings-text-button', !actionAvailable('terminateSession', 'terminateSessions'), 'data-session-id="' + escapeHtml(session.id) + '"')) + '</td></tr>';
        }).join('') + '</tbody></table></div>' : '<div class="cs-settings-empty"><strong>Активных сессий нет</strong><span>Список предоставляется сервером управления сессиями.</span></div>'}
      </section>`;
    }

    function getEmployeeName(id) {
      const employee = snapshot.employees.find(function (item) { return String(item.id) === String(id); });
      return employee && employee.name;
    }

    function renderAudit(events) {
      const list = Array.isArray(events) ? events : [];
      const content = list.length ? '<div class="cs-settings-audit-list">' + list.map(function (item) {
        return '<article><div><strong>' + escapeHtml(item.actionLabel || item.action || 'Действие') + '</strong><small>' + escapeHtml(item.actorName || item.actor || 'Исполнитель не указан') + '</small></div><time>' + escapeHtml(formatDate(item.createdAt || item.timestamp, snapshot.organization.timezone)) + '</time><span class="cs-settings-status" data-status="' + (item.result === 'success' ? 'active' : item.result === 'failure' ? 'revoked' : 'unknown') + '">' + escapeHtml(item.resultLabel || item.result || '—') + '</span></article>';
      }).join('') + '</div>' : '<div class="cs-settings-empty"><strong>Записей нет</strong><span>Журнал не содержит доступных событий.</span></div>';
      openDialog('Журнал действий', '<p class="cs-settings-helper">Секреты, значения ключей и закрытые данные здесь не отображаются.</p>' + content, 'Закрыть', async function () {}, { danger: false });
      const submit = dialog.querySelector('[data-dialog-confirm]');
      if (submit) { submit.type = 'button'; submit.onclick = closeDialog; }
      const cancel = dialog.querySelector('[data-dialog-cancel]');
      if (cancel) cancel.textContent = 'Готово';
    }

    function renderNotifications() {
      const source = snapshot.notifications;
      if (!notificationDraft) {
        notificationDraft = {
          events: (Array.isArray(source.events) ? source.events : []).map(function (event) {
            return { code: event.code, label: event.label, inApp: event.inApp === true, email: event.email === true,
              inAppRequired: event.inAppRequired === true, emailRequired: event.emailRequired === true,
              roleId: event.roleId == null ? '' : String(event.roleId) };
          }),
          additionalRecipients: (Array.isArray(source.additionalRecipients) ? source.additionalRecipients : []).map(function (item) {
            return { email: item.email, events: Array.isArray(item.events) ? item.events.slice() : [] };
          })
        };
      }
      const canEdit = permission('manageNotifications') && typeof api.updateNotifications === 'function';
      viewNode.innerHTML = `<section class="cs-settings-card">
        <div class="cs-settings-card-head"><h2>Настройки уведомлений</h2><span class="cs-settings-card-caption">Для каждого события можно выбрать канал и роль-получателя</span></div>
        ${notificationDraft.events.length ? '<div class="cs-settings-table-wrap"><table class="cs-settings-table cs-settings-table--notifications"><thead><tr><th>Событие</th><th>В кабинете</th><th>По почте</th><th>Получатели</th></tr></thead><tbody>' + notificationDraft.events.map(function (event) {
          return '<tr><th scope="row">' + escapeHtml(event.label || event.code) + '</th>' +
            ['inApp', 'email'].map(function (channel) {
              const required = channel === 'inApp' ? event.inAppRequired : event.emailRequired;
              return '<td><label class="cs-settings-switch"><input type="checkbox" data-notification-channel="' + escapeHtml(event.code) + '" data-channel="' + channel + '" ' + (event[channel] || required ? 'checked' : '') + ' ' + (!canEdit || required ? 'disabled' : '') + ' aria-label="' + escapeHtml(event.label || event.code) + ': ' + (channel === 'inApp' ? 'в кабинете' : 'по почте') + '"><span></span></label>' + (required ? '<small class="cs-settings-lock">Обязательный канал</small>' : '') + '</td>';
            }).join('') +
            '<td><select data-notification-role="' + escapeHtml(event.code) + '" ' + (!canEdit ? 'disabled' : '') + ' aria-label="Получатель: ' + escapeHtml(event.label || event.code) + '"><option value="">Не назначен</option>' + snapshot.roles.map(function (role) {
              return '<option value="' + escapeHtml(role.id) + '" ' + (String(role.id) === String(event.roleId) ? 'selected' : '') + '>' + escapeHtml(role.name) + '</option>';
            }).join('') + '</select></td></tr>';
        }).join('') + '</tbody></table></div>' : '<div class="cs-settings-empty"><strong>События уведомлений не получены</strong><span>Сервер должен вернуть доступные события и их обязательные каналы.</span></div>'}
        <div class="cs-settings-recipient-section"><div class="cs-settings-recipient-head"><h3>Дополнительные получатели</h3>${button('＋ Добавить адрес', 'add-recipient', 'cs-settings-button cs-settings-button--outline', !canEdit)}</div>
          <p class="cs-settings-helper">Для каждого адреса укажите события. Сервер должен проверить, что получатель вправе получать такие уведомления.</p>
          ${notificationDraft.additionalRecipients.length ? '<ul class="cs-settings-recipient-list">' + notificationDraft.additionalRecipients.map(function (recipient, index) {
            const labels = notificationDraft.events.filter(function (event) { return recipient.events.includes(event.code); }).map(function (event) { return event.label || event.code; });
            return '<li><div><strong>' + escapeHtml(recipient.email) + '</strong><small>' + escapeHtml(labels.join(', ') || 'События не выбраны') + '</small></div>' + button('Удалить', 'remove-recipient', 'cs-settings-text-button cs-settings-text-button--danger', !canEdit, 'data-recipient-index="' + index + '"') + '</li>';
          }).join('') + '</ul>' : '<div class="cs-settings-empty cs-settings-empty--compact">Дополнительные адреса не добавлены.</div>'}
        </div>
        <div class="cs-settings-form-footer"><span class="cs-settings-form-hint">${canEdit ? 'Настройки вступят в силу после ответа сервера.' : 'У вас нет права изменять уведомления.'}</span><div class="cs-settings-form-actions"><button type="button" class="cs-settings-button cs-settings-button--secondary" data-action="undo-notifications" ${!canEdit ? 'disabled' : ''}>Отменить</button><button type="button" class="cs-settings-button cs-settings-button--primary" data-action="save-notifications" ${!canEdit ? 'disabled' : ''}>Сохранить изменения</button></div></div>
      </section>`;
    }

    function markDirty() {
      dirty = true;
      setNotice('Есть несохранённые изменения.', 'info');
    }

    async function saveOrganization(formElement) {
      if (!actionAvailable('updateOrganization', 'updateOrganization')) throw new Error('Изменение настроек не разрешено.');
      const formData = new FormData(formElement);
      const payload = {
        displayName: String(formData.get('displayName') || '').trim(),
        timezone: String(formData.get('timezone') || ''),
        contactEmail: String(formData.get('contactEmail') || '').trim(),
        billingEmail: String(formData.get('billingEmail') || '').trim()
      };
      if (!payload.displayName) throw new Error('Введите название организации в кабинете.');
      if (!EMAIL_RE.test(payload.contactEmail) || !EMAIL_RE.test(payload.billingEmail)) throw new Error('Проверьте адреса почты для связи и счетов.');
      if (!payload.timezone) throw new Error('Выберите часовой пояс.');
      const token = captureOrganization();
      const result = await mutate('updateOrganization', { organizationId: token.id, organization: payload, expectedRevision: snapshot.revision || null }, 'organization', token);
      if (!result || !isCurrentOrganization(token)) return;
      await reloadAfterMutation('Настройки кабинета обновлены.', token);
      if (!isCurrentOrganization(token)) return;
      syncShellOrganizationName(result.organization.displayName);
      if (services.onOrganizationDisplayNameChange) services.onOrganizationDisplayNameChange(result.organization.displayName);
      if (services.organizations && typeof services.organizations.updateCurrent === 'function') {
        services.organizations.updateCurrent({ id: token.id, displayName: result.organization.displayName });
      }
    }

    function openLegalRequest() {
      if (!actionAvailable('requestLegalDetailsChange', 'requestLegalChange')) return;
      const org = snapshot.organization;
      const body = field('Что требуется изменить', 'legal-description', '', 'textarea', { required: true, full: true, maxlength: 2000, hint: 'Укажите суть изменения. Действующие реквизиты останутся прежними до одобрения.' }) +
        '<label class="cs-settings-checkline"><input type="checkbox" name="legal-confirm" required><span>Подтверждаю, что запрос будет передан на проверку и не изменит текущие реквизиты автоматически.</span></label>' +
        '<div class="cs-settings-note">Текущие реквизиты: ' + escapeHtml(org.legalName || '—') + ', ИНН ' + escapeHtml(org.taxId || '—') + '.</div>';
      openDialog('Запрос на изменение реквизитов', body, 'Отправить запрос', async function (dialogRoot) {
        const description = dialogRoot.querySelector('[name="legal-description"]').value.trim();
        if (!description) throw new Error('Опишите, какие реквизиты требуется изменить.');
        if (!dialogRoot.querySelector('[name="legal-confirm"]').checked) throw new Error('Подтвердите отправку запроса на проверку.');
        const token = captureOrganization();
        const result = await mutate('requestLegalDetailsChange', { organizationId: token.id, description: description }, 'request', token);
        if (!result || !isCurrentOrganization(token)) return;
        await reloadAfterMutation('Запрос на изменение юридических реквизитов отправлен на рассмотрение.', token);
        if (isCurrentOrganization(token) && result.request && result.request.status) setNotice('Запрос зарегистрирован сервером. Статус: ' + result.request.status + '.', 'success');
      });
    }

    function openInviteDialog() {
      if (!actionAvailable('inviteEmployee', 'inviteEmployee')) return;
      const available = assignableRoles();
      if (!available.length) { setNotice('Сервер не делегировал ни одной роли для приглашения.', 'error'); return; }
      const body = field('Рабочая почта', 'invite-email', '', 'email', { required: true, maxlength: 254, full: true }) +
        field('Роль', 'invite-role', available[0].id, 'select', { options: available.map(function (role) { return { value: role.id, label: role.name }; }) });
      openDialog('Пригласить сотрудника', body, 'Отправить приглашение', async function (dialogRoot) {
        const email = dialogRoot.querySelector('[name="invite-email"]').value.trim().toLowerCase();
        const roleId = dialogRoot.querySelector('[name="invite-role"]').value;
        if (!EMAIL_RE.test(email)) throw new Error('Введите рабочую почту в корректном формате.');
        if (snapshot.employees.some(function (employee) { return String(employee.email || '').trim().toLowerCase() === email && normalizeStatus(employee.status) !== 'revoked'; })) {
          throw new Error('Сотрудник с такой почтой уже есть в организации.');
        }
        if (!available.some(function (role) { return String(role.id) === String(roleId); })) throw new Error('Выбранная роль больше не доступна для делегирования.');
        const token = captureOrganization();
        const result = await mutate('inviteEmployee', { organizationId: token.id, email: email, roleId: roleId }, 'invitation', token);
        if (!result || !isCurrentOrganization(token)) return;
        await reloadAfterMutation('Приглашение зарегистрировано сервером.', token);
      });
    }

    function openEmployeeAction(employee, action) {
      if (!employee || !actionAvailable('updateEmployee', 'manageEmployees')) return;
      const role = employeeRole(employee);
      const state = normalizeStatus(employee.status);
      const ownerCount = currentOwnerCount();
      const isOwner = isOwnerRole(role);
      if (isOwner && ownerCount <= 1 && action !== 'change-role') {
        if (action !== 'change-role') {
          setNotice('Нельзя блокировать или отзывать доступ у последнего владельца организации.', 'error');
          return;
        }
      }
      if (state === 'revoked') { setNotice('После отзыва доступ восстанавливается только через штатную процедуру подключения.', 'info'); return; }
      const assignable = assignableRoles();
      const requestedRole = action === 'change-role' ? '<label class="cs-settings-field"><span>Новая роль</span><select name="employee-role">' + assignable.map(function (item) {
        return '<option value="' + escapeHtml(item.id) + '" ' + (String(item.id) === String(employee.roleId != null ? employee.roleId : employee.role && employee.role.id) ? 'selected' : '') + '>' + escapeHtml(item.name) + '</option>';
      }).join('') + '</select></label>' : '';
      let title = 'Подтвердите действие';
      let description = '';
      let danger = false;
      let actionCode = action;
      if (action === 'change-role') {
        if (!assignable.length) { setNotice('Нет делегируемых ролей.', 'error'); return; }
        title = 'Сменить роль сотрудника';
        description = 'Новая роль повлияет на доступ сотрудника к разделам кабинета.';
      } else if (action === 'block') {
        title = 'Заблокировать сотрудника'; description = 'Сотрудник потеряет доступ к кабинету. Активные сессии будут обработаны сервером.'; danger = true;
      } else if (action === 'restore') {
        title = 'Восстановить доступ'; description = 'Сервер восстановит доступ заблокированному сотруднику.';
      } else if (action === 'revoke') {
        title = 'Отозвать доступ'; description = 'Действие завершит доступ сотрудника и потребует штатного повторного подключения. Отмена отзыва недоступна.'; danger = true;
      } else if (action === 'cancel-invitation') {
        title = 'Отменить приглашение'; description = 'Приглашение будет аннулировано на сервере.'; danger = true;
        actionCode = 'cancelInvitation';
      }
      if (isOwner && ownerCount <= 1 && action === 'change-role') {
        if (assignable.every(function (item) { return !isOwnerRole(item); })) {
          // A last owner may receive another role only after another owner exists.
          setNotice('Сначала назначьте другого владельца штатным процессом. Последнего владельца нельзя понизить.', 'error');
          return;
        }
      }
      const body = '<p class="cs-settings-dialog-copy">' + escapeHtml(employee.name || employee.email) + ' · ' + escapeHtml(employee.email || '') + '</p><p>' + escapeHtml(description) + '</p>' + requestedRole;
      openDialog(title, body, action === 'change-role' ? 'Проверить и сменить' : 'Подтвердить', async function (dialogRoot) {
        const token = captureOrganization();
        const payload = { organizationId: token.id, employeeId: employee.id, action: actionCode, expectedRevision: snapshot.revision || null };
        if (action === 'change-role') {
          payload.roleId = dialogRoot.querySelector('[name="employee-role"]').value;
          if (!assignable.some(function (item) { return String(item.id) === String(payload.roleId); })) throw new Error('Роль больше не доступна для делегирования.');
          if (isOwner && ownerCount <= 1) throw new Error('Нельзя изменить роль последнего владельца.');
        }
        if (isOwner && ownerCount <= 1 && ['block', 'revoke'].includes(action)) throw new Error('Нельзя лишить доступа последнего владельца.');
        const result = await mutate('updateEmployee', payload, 'employee', token);
        if (!result || !isCurrentOrganization(token)) return;
        await reloadAfterMutation(action === 'change-role' ? 'Роль сотрудника обновлена.' : 'Доступ сотрудника обновлён.', token);
      }, { danger: danger });
    }

    function openIpDialog() {
      const ip = plainObject(snapshot.security.ipRestriction);
      const mandatory = ip.required === true || snapshot.security.ipRestrictionRequired === true;
      if (!actionAvailable('updateSecurityPolicy', 'manageSecurityPolicies')) return;
      const currentList = Array.isArray(ip.allowlist) ? ip.allowlist.join(', ') : '';
      const body = '<p>Ограничение применяется ко входу сотрудников в кабинет. Оно не изменяет ограничения отдельных API-ключей.</p>' +
        field('Разрешённые IPv4-адреса', 'ip-addresses', currentList, 'textarea', { full: true, hint: 'Если ограничение включено, список должен содержать один или несколько IPv4-адресов через запятую. Диапазоны и CIDR не допускаются.' }) +
        '<label class="cs-settings-checkline"><input type="checkbox" name="ip-enabled" ' + (ip.enabled || mandatory ? 'checked' : '') + ' ' + (mandatory ? 'disabled' : '') + '><span>' + (mandatory ? 'Политика обязательна для организации' : 'Включить ограничение входа по IP') + '</span></label>' +
        '<div class="cs-settings-note cs-settings-note--warning">Перед применением сервер должен проверить, что сохраняется предусмотренный организацией доступ, в том числе для текущей административной сессии.</div>';
      openDialog('Ограничение входа по IP', body, 'Сохранить политику', async function (dialogRoot) {
        const enabled = mandatory || dialogRoot.querySelector('[name="ip-enabled"]').checked;
        if (mandatory && !enabled) throw new Error('Обязательную IP-политику нельзя отключить.');
        const allowlist = enabled ? validateIpv4List(dialogRoot.querySelector('[name="ip-addresses"]').value) : (Array.isArray(ip.allowlist) ? ip.allowlist : []);
        const token = captureOrganization();
        const result = await mutate('updateSecurityPolicy', { organizationId: token.id, policy: { ipRestriction: { enabled: enabled, allowlist: allowlist } } }, 'security', token);
        if (!result || !isCurrentOrganization(token)) return;
        await reloadAfterMutation('Политика IP-доступа обновлена.', token);
      });
    }

    function openSessionTermination(sessionId) {
      if (!actionAvailable('terminateSession', 'terminateSessions')) return;
      const session = (snapshot.security.sessions || []).find(function (item) { return String(item.id) === String(sessionId); });
      if (!session || session.current) { setNotice('Текущую сессию нельзя завершить из этого списка.', 'error'); return; }
      const person = session.employeeName || getEmployeeName(session.employeeId) || 'Сотрудник';
      const body = '<p class="cs-settings-dialog-copy">' + escapeHtml(person) + '</p><p>' + escapeHtml(session.device || 'Устройство не определено') + '</p><p>Последняя активность: ' + escapeHtml(formatDate(session.lastActiveAt, snapshot.organization.timezone)) + '.</p><div class="cs-settings-note cs-settings-note--warning">Будет завершена только выбранная сессия. Сотрудник сможет войти снова, если его доступ не заблокирован.</div>';
      openDialog('Завершить сессию?', body, 'Завершить сессию', async function () {
        const token = captureOrganization();
        const result = await mutate('terminateSession', { organizationId: token.id, sessionId: session.id }, 'session', token);
        if (!result || !isCurrentOrganization(token)) return;
        await reloadAfterMutation('Сессия завершена.', token);
      }, { danger: true });
    }

    async function openAuditLog() {
      if (!actionAvailable('listAudit', 'viewAudit')) return;
      let token = null;
      try {
        token = captureOrganization();
        const response = await api.listAudit({ organizationId: token.id, limit: 100 });
        if (!isCurrentOrganization(token)) return;
        const data = responseData(response);
        if (!data || !Array.isArray(data.items)) throw new Error('Сервер не вернул список событий журнала.');
        renderAudit(data.items);
      } catch (error) {
        if (isCurrentOrganization(token)) setNotice(error.message || 'Журнал действий временно недоступен.', 'error');
      }
    }

    function addRecipient() {
      if (!permission('manageNotifications') || typeof api.updateNotifications !== 'function') return;
      if (!notificationDraft) renderNotifications();
      const events = notificationDraft.events;
      const body = field('Дополнительный адрес', 'recipient-email', '', 'email', { required: true, maxlength: 254, full: true }) +
        '<fieldset class="cs-settings-event-picker"><legend>События для этого адреса</legend>' + events.map(function (event) {
          return '<label><input type="checkbox" name="recipient-event" value="' + escapeHtml(event.code) + '"> ' + escapeHtml(event.label || event.code) + '</label>';
        }).join('') + '</fieldset>';
      openDialog('Добавить получателя', body, 'Добавить адрес', async function (dialogRoot) {
        const email = dialogRoot.querySelector('[name="recipient-email"]').value.trim().toLowerCase();
        if (!EMAIL_RE.test(email)) throw new Error('Введите корректный адрес почты.');
        if (notificationDraft.additionalRecipients.some(function (item) { return item.email.toLowerCase() === email; })) throw new Error('Этот адрес уже добавлен.');
        const selected = Array.from(dialogRoot.querySelectorAll('[name="recipient-event"]:checked')).map(function (input) { return input.value; });
        if (!selected.length) throw new Error('Выберите хотя бы одно событие.');
        notificationDraft.additionalRecipients.push({ email: email, events: selected });
        markDirty();
        closeDialog();
        renderNotifications();
      });
    }

    function saveNotifications() {
      if (!actionAvailable('updateNotifications', 'manageNotifications')) return;
      if (!notificationDraft) return;
      const events = notificationDraft.events.map(function (event) {
        const view = viewNode.querySelector('[data-notification-channel="' + CSS.escape(event.code) + '"][data-channel="inApp"]');
        const email = viewNode.querySelector('[data-notification-channel="' + CSS.escape(event.code) + '"][data-channel="email"]');
        const role = viewNode.querySelector('[data-notification-role="' + CSS.escape(event.code) + '"]');
        return { code: event.code, inApp: event.inAppRequired || (view ? view.checked : event.inApp), email: event.emailRequired || (email ? email.checked : event.email), roleId: role ? role.value || null : event.roleId };
      });
      const payload = { events: events, additionalRecipients: notificationDraft.additionalRecipients.map(function (item) { return { email: item.email, events: item.events.slice() }; }) };
      const body = '<p>Настройки уведомлений будут обновлены только после подтверждения сервера.</p><p>Событий: <strong>' + events.length + '</strong>, дополнительных адресов: <strong>' + payload.additionalRecipients.length + '</strong>.</p>';
      openDialog('Сохранить уведомления?', body, 'Сохранить', async function () {
        const token = captureOrganization();
        const result = await mutate('updateNotifications', { organizationId: token.id, notifications: payload, expectedRevision: snapshot.revision || null }, 'notifications', token);
        if (!result || !isCurrentOrganization(token)) return;
        await reloadAfterMutation('Настройки уведомлений сохранены.', token);
      });
    }

    function discardDraft() {
      dirty = false;
      notificationDraft = null;
      setNotice('', 'info');
      render();
    }

    async function switchTab(index) {
      if (index === activeTab || index < 0 || index >= TABS.length) return;
      if (dirty && !global.confirm('Отменить несохранённые изменения и перейти на другую вкладку?')) return;
      dirty = false;
      notificationDraft = null;
      activeTab = index;
      render();
    }

    function onClick(event) {
      const tab = event.target.closest('[data-tab]');
      if (tab && tabsNode.contains(tab)) { void switchTab(Number(tab.dataset.tab)); return; }
      const roleChoice = event.target.closest('[data-role-select]');
      if (roleChoice) { selectedRoleId = roleChoice.dataset.roleSelect; render(); return; }
      const employeeAction = event.target.closest('[data-employee-action]');
      if (employeeAction) {
        const employee = snapshot && snapshot.employees.find(function (item) { return String(item.id) === String(employeeAction.dataset.employeeId); });
        if (employee) openEmployeeAction(employee, employeeAction.dataset.employeeAction);
        return;
      }
      const sessionButton = event.target.closest('[data-session-id]');
      if (sessionButton) { openSessionTermination(sessionButton.dataset.sessionId); return; }
      const removeAddress = event.target.closest('[data-recipient-index]');
      if (removeAddress) {
        const index = Number(removeAddress.dataset.recipientIndex);
        if (notificationDraft && Number.isInteger(index) && notificationDraft.additionalRecipients[index]) {
          notificationDraft.additionalRecipients.splice(index, 1);
          markDirty(); renderNotifications();
        }
        return;
      }
      const actionButton = event.target.closest('[data-action]');
      if (!actionButton) return;
      const action = actionButton.dataset.action;
      if (action === 'retry') void load();
      else if (action === 'legal-request') openLegalRequest();
      else if (action === 'invite-employee') openInviteDialog();
      else if (action === 'create-role') openRoleEditor(null, null);
      else if (action === 'copy-role') openRoleEditor(roleById(selectedRoleId), null);
      else if (action === 'edit-role') openRoleEditor(roleById(selectedRoleId), roleById(selectedRoleId));
      else if (action === 'configure-ip') openIpDialog();
      else if (action === 'audit-log') void openAuditLog();
      else if (action === 'add-recipient') addRecipient();
      else if (action === 'save-notifications') saveNotifications();
      else if (action === 'undo-notifications') { notificationDraft = null; dirty = false; setNotice('', 'info'); renderNotifications(); }
      else if (action === 'undo-organization') { dirty = false; setNotice('', 'info'); renderOrganization(); }
    }

    function onSubmit(event) {
      const formElement = event.target.closest('form[data-form]');
      if (!formElement) return;
      event.preventDefault();
      if (formElement.dataset.form === 'organization') {
        if (busyAction) return;
        busyAction = true;
        const submit = formElement.querySelector('[type="submit"]');
        const originalLabel = submit ? submit.textContent : '';
        if (submit) { submit.disabled = true; submit.textContent = 'Сохраняем…'; }
        void saveOrganization(formElement).catch(function (error) {
          setNotice(error.message || 'Не удалось сохранить настройки.', 'error');
        }).finally(function () {
          busyAction = false;
          if (submit && submit.isConnected) { submit.disabled = false; submit.textContent = originalLabel; }
        });
      }
    }

    function onInput(event) {
      if (event.target.matches('[data-employee-search]')) { renderEmployeeRows(); return; }
      if (event.target.matches('[data-notification-channel]')) {
        const item = notificationDraft && notificationDraft.events.find(function (entry) { return entry.code === event.target.dataset.notificationChannel; });
        const channel = event.target.dataset.channel;
        if (item && ['inApp', 'email'].includes(channel)) item[channel] = event.target.checked;
        markDirty();
        return;
      }
      if (event.target.matches('[data-notification-role]')) {
        const item = notificationDraft && notificationDraft.events.find(function (entry) { return entry.code === event.target.dataset.notificationRole; });
        if (item) item.roleId = event.target.value;
        markDirty();
        return;
      }
      if (event.target.closest('form[data-form]')) markDirty();
    }

    function onChange(event) {
      if (event.target.matches('[data-employee-role]')) renderEmployeeRows();
      else if (event.target.matches('[data-mfa-state]')) {
        const enabled = event.target.checked;
        if (!actionAvailable('updateSecurityPolicy', 'manageSecurityPolicies')) { renderSecurity(); return; }
        if (!enabled) {
          renderSecurity();
          setNotice('Обязательное требование двухфакторной аутентификации нельзя отключить из настроек организации.', 'error');
          return;
        }
        const body = '<p>' + (enabled ? 'Сделать двухфакторную аутентификацию обязательной для всех сотрудников организации?' : 'Отключить обязательное требование двухфакторной аутентификации?') + '</p>' +
          '<div class="cs-settings-note cs-settings-note--warning">Сервер проверит полномочия и ограничения организации. Настройка изменится только после подтверждения.</div>';
        openDialog('Двухфакторная аутентификация', body, 'Подтвердить', async function () {
          const token = captureOrganization();
          const result = await mutate('updateSecurityPolicy', { organizationId: token.id, policy: { mfaRequired: true } }, 'security', token);
          if (!result || !isCurrentOrganization(token)) return;
          await reloadAfterMutation('Обязательная двухфакторная аутентификация включена.', token);
        }, { onClose: function () { if (!destroyed) { if (snapshot) renderSecurity(); else render(); } } });
      }
      else if (event.target.matches('[data-notification-channel]')) {
        const item = notificationDraft && notificationDraft.events.find(function (entry) { return entry.code === event.target.dataset.notificationChannel; });
        const channel = event.target.dataset.channel;
        if (item && ['inApp', 'email'].includes(channel)) item[channel] = event.target.checked;
        markDirty();
      } else if (event.target.matches('[data-notification-role]')) {
        const item = notificationDraft && notificationDraft.events.find(function (entry) { return entry.code === event.target.dataset.notificationRole; });
        if (item) item.roleId = event.target.value;
        markDirty();
      } else if (event.target.closest('form[data-form]')) {
        markDirty();
      }
    }

    function onKeydown(event) {
      if (event.target.matches('[data-tab]') && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) {
        event.preventDefault();
        const target = event.key === 'Home' ? 0 : event.key === 'End' ? TABS.length - 1 : (activeTab + (event.key === 'ArrowRight' ? 1 : -1) + TABS.length) % TABS.length;
        void switchTab(target).then(function () { tabsNode.querySelector('[data-tab="' + activeTab + '"]').focus(); });
      }
    }

    function onOrganizationChange(next) {
      const nextId = next && typeof next === 'object' ? (next.id || next.organizationId || null) : next;
      if (String(nextId || '') === String(organizationId || '')) return;
      organizationId = nextId || null;
      organizationGeneration += 1;
      const shellLabel = document.querySelector('[data-shell-organization]');
      if (shellLabel) shellLabel.textContent = next && typeof next === 'object' && next.displayName ? next.displayName : 'Организация';
      requestSequence += 1;
      if (controller) controller.abort();
      closeDialog();
      snapshot = null;
      notificationDraft = null;
      dirty = false;
      activeTab = 0;
      selectedRoleId = null;
      loadError = null;
      setNotice('', 'info');
      setConnection('loading', 'Сменена организация');
      render();
      void load();
    }

    function onBeforeUnload(event) {
      if (!dirty) return;
      event.preventDefault();
      event.returnValue = '';
    }

    page.addEventListener('click', onClick);
    page.addEventListener('submit', onSubmit);
    page.addEventListener('input', onInput);
    page.addEventListener('change', onChange);
    page.addEventListener('keydown', onKeydown);
    global.addEventListener('beforeunload', onBeforeUnload);

    if (services.organizations && typeof services.organizations.subscribe === 'function') {
      unsubscribeOrganization = services.organizations.subscribe(onOrganizationChange);
    } else if (typeof services.subscribeOrganization === 'function') {
      unsubscribeOrganization = services.subscribeOrganization(onOrganizationChange);
    }

    setConnection('disconnected', api ? 'Ожидаем данные сервера' : 'Сервис не подключён');
    void load();

    const instance = {
      refresh: load,
      setActiveTab: function (index) { return switchTab(index); },
      destroy: function () {
        if (destroyed) return;
        destroyed = true;
        requestSequence += 1;
        if (controller) controller.abort();
        closeDialog();
        if (typeof unsubscribeOrganization === 'function') unsubscribeOrganization();
        if (noticeTimer) global.clearTimeout(noticeTimer);
        page.removeEventListener('click', onClick);
        page.removeEventListener('submit', onSubmit);
        page.removeEventListener('input', onInput);
        page.removeEventListener('change', onChange);
        page.removeEventListener('keydown', onKeydown);
        global.removeEventListener('beforeunload', onBeforeUnload);
        if (!hadHtmlClass) htmlElement.classList.remove('cs-settings-active');
        if (bodyElement && !hadBodyClass) bodyElement.classList.remove('cs-settings-active');
        if (!hadPageClass) page.classList.remove('cs-page--settings');
        delete page._csSettingsInstance;
      }
    };
    page._csSettingsInstance = instance;
    return instance;
  }

  namespace.settings = { mount: mount };
}(window));
