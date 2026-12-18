(function installCreditShieldProfile(window, document) {
  'use strict';

  const PAGE_CLASS = 'cs-page--profile';
  const TIMEZONES = [
    'Europe/Vienna', 'Europe/Berlin', 'Europe/London', 'Europe/Moscow',
    'Europe/Istanbul', 'Asia/Yekaterinburg', 'Asia/Novosibirsk', 'Asia/Tokyo',
    'Asia/Dubai', 'America/New_York', 'America/Chicago', 'America/Los_Angeles',
    'UTC'
  ];
  const ICONS = {
    person: '<circle cx="12" cy="8" r="4"/><path d="M4 21c.8-4 3.5-6 8-6s7.2 2 8 6"/>',
    shield: '<path d="M12 2 21 6v6c0 5-3.5 8.5-9 10-5.5-1.5-9-5-9-10V6z"/><path d="m8.5 12 2.2 2.2 4.8-5"/>',
    logout: '<path d="M10 17l5-5-5-5M15 12H3"/><path d="M12 3h7a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-7"/>',
    upload: '<path d="M12 16V3m-5 5 5-5 5 5"/><path d="M4 15v5h16v-5"/>',
    lock: '<rect x="4" y="10" width="16" height="12" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 5v3"/>',
    key: '<circle cx="8" cy="15" r="5"/><path d="m11.5 11.5 8-8 2 2-2 2 2 2-3 3-2-2-3.5 3.5"/>',
    bell: '<path d="M18 9a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/>',
    monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8m-4-4v4"/>',
    phone: '<rect x="6" y="2" width="12" height="20" rx="2"/><path d="M10 18h4"/>',
    laptop: '<rect x="4" y="3" width="16" height="13" rx="1.5"/><path d="M2 20h20l-2-4H4z"/>',
    chevron: '<path d="m6 9 6 6 6-6"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    check: '<path d="m5 12 4 4L19 6"/>',
    refresh: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M5.5 9A7 7 0 0 1 18 6l2 6M4 12l2 6a7 7 0 0 0 12.5-3"/>',
    arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>'
  };

  function icon(name, className) {
    return '<svg' + (className ? ' class="' + className + '"' : '') + ' viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || ICONS.person) + '</svg>';
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (char) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char];
    });
  }

  function unwrap(response) {
    if (response && typeof response === 'object' && response.data && !Array.isArray(response.data)) return response.data;
    return response;
  }

  function serviceError(message) {
    const error = new Error(message);
    error.code = 'SERVICE_NOT_CONNECTED';
    return error;
  }

  function callService(services, groupName, methodName, args) {
    const group = services && services[groupName];
    const method = group && group[methodName];
    if (typeof method !== 'function') {
      return Promise.reject(serviceError('Не подключена серверная операция «' + groupName + '.' + methodName + '».'));
    }
    try {
      return Promise.resolve(method.apply(group, args || []));
    } catch (error) {
      return Promise.reject(error);
    }
  }

  function assertServiceSuccess(response, fallback) {
    const data = unwrap(response);
    const rejected = response === false || data === false ||
      (response && (response.ok === false || response.success === false)) ||
      (data && typeof data === 'object' && (data.ok === false || data.success === false)) ||
      (response && typeof response.status === 'number' && response.status >= 400);
    if (rejected) {
      const message = (data && (data.userMessage || data.message)) || (response && (response.userMessage || response.message));
      throw new Error(typeof message === 'string' && message.trim() ? message : fallback);
    }
    return response;
  }

  function readableError(error, fallback) {
    if (error && error.code === 'SERVICE_NOT_CONNECTED') return error.message;
    if (error && (error.status === 401 || error.statusCode === 401 || error.code === 'SESSION_EXPIRED')) {
      return 'Срок действия сессии истёк. Войдите в кабинет снова.';
    }
    if (error && typeof error.userMessage === 'string' && error.userMessage.trim()) return error.userMessage;
    if (error && typeof error.message === 'string' && error.message.trim() && error.message.length < 240) return error.message;
    return fallback;
  }

  function notifySessionExpired(error, services) {
    const status = error && (error.status || error.statusCode);
    if (status !== 401 && !(error && error.code === 'SESSION_EXPIRED')) return;
    const auth = services && services.auth;
    const callback = auth && (auth.onSessionExpired || auth.redirectToLogin);
    if (typeof callback === 'function') callback.call(auth);
  }

  function initials(first, last) {
    return ((String(first || '').trim().charAt(0)) + (String(last || '').trim().charAt(0))).toLocaleUpperCase('ru-RU') || '—';
  }

  function formatDate(value, timezone) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    try {
      return new Intl.DateTimeFormat('ru-RU', {
        day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: timezone || undefined
      }).format(date);
    } catch (_) {
      return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(date);
    }
  }

  function timezoneOffset(timezone) {
    try {
      const parts = new Intl.DateTimeFormat('en', { timeZone: timezone, timeZoneName: 'shortOffset' }).formatToParts(new Date());
      const label = (parts.find(function (part) { return part.type === 'timeZoneName'; }) || {}).value || 'UTC';
      return label.replace('GMT', 'UTC');
    } catch (_) {
      return timezone === 'UTC' ? 'UTC+0' : '';
    }
  }

  function timezoneLabel(timezone) {
    return timezone + (timezoneOffset(timezone) ? ' (' + timezoneOffset(timezone) + ')' : '');
  }

  function normalizeProfile(source) {
    const data = source && typeof source === 'object' ? source : {};
    const organization = data.organization && typeof data.organization === 'object' ? data.organization : {};
    const zone = data.timezone && typeof data.timezone === 'object' ? data.timezone : {};
    return {
      id: data.id || data.userId || null,
      firstName: data.firstName || data.first_name || '',
      lastName: data.lastName || data.last_name || '',
      email: data.workEmail || data.email || '',
      role: typeof data.role === 'object' && data.role ? (data.role.name || data.role.title || '') : (data.role || ''),
      organizationName: organization.name || data.organizationName || data.organization_name || '',
      avatarUrl: data.avatarUrl || data.avatar_url || data.photoUrl || '',
      timezoneMode: zone.mode === 'personal' || data.timezoneMode === 'personal' ? 'personal' : 'organization',
      timezone: zone.timeZone || zone.timezone || data.personalTimeZone || data.timezoneValue || '',
      organizationTimezone: zone.organizationTimeZone || data.organizationTimeZone || data.organization_timezone || 'UTC',
      version: data.version || data.profileVersion || null
    };
  }

  function normalizeSecurity(source) {
    const data = source && typeof source === 'object' ? source : {};
    const factor = data.twoFactor || data.two_factor || {};
    const audit = Array.isArray(data.auditEvents) ? data.auditEvents : (Array.isArray(data.audit_events) ? data.audit_events : []);
    return {
      required: Boolean(factor.required || data.twoFactorRequired || data.two_factor_required),
      enabled: Boolean(factor.enabled || factor.status === 'enabled' || data.twoFactorEnabled),
      configured: Boolean(factor.configured || factor.status === 'enabled' || data.twoFactorEnabled),
      recoveryCodesRemaining: Number.isFinite(Number(data.recoveryCodesRemaining)) ? Number(data.recoveryCodesRemaining) : (Number.isFinite(Number(data.recovery_codes_remaining)) ? Number(data.recovery_codes_remaining) : null),
      newDeviceAlerts: Boolean(data.newDeviceAlerts !== undefined ? data.newDeviceAlerts : data.new_device_alerts),
      events: audit.map(function (item) {
        return {
          title: item.title || item.description || item.eventLabel || item.event || 'Изменение настроек безопасности',
          occurredAt: item.occurredAt || item.occurred_at || item.createdAt || item.created_at || null
        };
      })
    };
  }

  function normalizeSession(source) {
    const item = source && typeof source === 'object' ? source : {};
    return {
      id: item.id || item.sessionId || item.session_id || null,
      browser: item.browser || '',
      os: item.os || item.operatingSystem || item.operating_system || '',
      device: item.device || item.deviceName || item.device_name || '',
      ip: item.ip || item.ipAddress || item.ip_address || '',
      lastActiveAt: item.lastActiveAt || item.last_active_at || item.lastActivity || item.last_activity || null,
      isCurrent: Boolean(item.isCurrent || item.is_current || item.current),
      label: item.label || ''
    };
  }

  function pageMarkup() {
    return [
      '<div class="csp-topbar"><span class="csp-api-state" data-profile-api-state>Профиль</span></div>',
      '<div class="csp-heading"><h1>Мой профиль</h1></div>',
      '<div class="csp-tabs" role="tablist" aria-label="Разделы профиля">',
      '<button class="csp-tab" type="button" role="tab" id="csp-tab-personal" data-tab="personal" aria-controls="csp-profile-panel">Личные данные</button>',
      '<button class="csp-tab" type="button" role="tab" id="csp-tab-security" data-tab="security" aria-controls="csp-profile-panel">Безопасность</button>',
      '<button class="csp-tab" type="button" role="tab" id="csp-tab-sessions" data-tab="sessions" aria-controls="csp-profile-panel">Мои сессии</button>',
      '</div>',
      '<div class="csp-panel" id="csp-profile-panel" role="tabpanel" aria-labelledby="csp-tab-personal" data-profile-view></div>',
      '<p class="csp-notice" data-profile-notice role="status" aria-live="polite"></p>',
      '<dialog class="csp-modal" data-profile-modal aria-labelledby="csp-modal-title">',
      '<div class="csp-modal-shell"><div class="csp-modal-head"><h2 id="csp-modal-title" data-modal-title></h2>',
      '<button class="csp-modal-close" type="button" data-modal-close aria-label="Закрыть">×</button></div>',
      '<div class="csp-modal-body" data-modal-body></div></div></dialog>'
    ].join('');
  }

  function mount(root, services) {
    if (!root || typeof root.querySelector !== 'function') throw new TypeError('Для профиля нужен DOM-элемент root.');
    services = services && typeof services === 'object' ? services : {};
    let page = root.matches && root.matches('.' + PAGE_CLASS) ? root : root.querySelector('.' + PAGE_CLASS);
    if (!page) {
      if (root.classList) root.classList.add(PAGE_CLASS);
      page = root;
    }
    page.classList.add(PAGE_CLASS);
    page.innerHTML = pageMarkup();
    if (services.environment === 'demo' || services.demo === true) {
      const demoBadge = document.createElement('span');
      demoBadge.className = 'csp-eyebrow';
      demoBadge.textContent = 'Демо';
      page.querySelector('.csp-heading').appendChild(demoBadge);
    }

    const view = page.querySelector('[data-profile-view]');
    const notice = page.querySelector('[data-profile-notice]');
    const apiState = page.querySelector('[data-profile-api-state]');
    const modal = page.querySelector('[data-profile-modal]');
    const modalTitle = page.querySelector('[data-modal-title]');
    const modalBody = page.querySelector('[data-modal-body]');
    const modalClose = page.querySelector('[data-modal-close]');
    const state = {
      destroyed: false,
      activeTab: 'personal',
      profile: null,
      profileLoaded: false,
      profileLoading: false,
      profileError: null,
      security: null,
      securityLoaded: false,
      securityLoading: false,
      securityError: null,
      sessions: [],
      sessionsLoaded: false,
      sessionsLoading: false,
      sessionsError: null,
      photoDraft: null,
      photoObjectUrl: null,
      profileDirty: false,
      busy: false,
      modalBusy: false,
      modalSubmit: null,
      modalTrigger: null,
      protectCodes: false,
      recoveryCodes: null,
      twoFactorChallenge: null,
      menuNavigationGuard: null
    };

    function setNotice(message, isError) {
      notice.textContent = message || '';
      notice.classList.toggle('is-error', Boolean(isError));
    }

    function setBusy(busy) {
      state.busy = Boolean(busy);
      page.querySelectorAll('button[data-action], button[data-tab]').forEach(function (button) {
        if (state.busy) button.setAttribute('aria-disabled', 'true');
        else button.removeAttribute('aria-disabled');
      });
      const form = view.querySelector('[data-profile-form]');
      if (form) {
        form.querySelectorAll('input:not([readonly])').forEach(function (input) { input.disabled = state.busy; });
        const timezone = form.elements.timezone;
        if (timezone) timezone.disabled = state.busy || form.elements.timezoneMode.value !== 'personal';
      }
      page.setAttribute('aria-busy', String(state.busy));
    }

    function updateTabState() {
      page.querySelectorAll('[data-tab]').forEach(function (button) {
        const active = button.getAttribute('data-tab') === state.activeTab;
        button.setAttribute('aria-selected', String(active));
        button.tabIndex = active ? 0 : -1;
      });
      page.querySelector('#csp-profile-panel').setAttribute('aria-labelledby', 'csp-tab-' + state.activeTab);
    }

    function revokePhotoPreview() {
      if (state.photoObjectUrl) {
        try { URL.revokeObjectURL(state.photoObjectUrl); } catch (_) { /* no-op */ }
      }
      state.photoObjectUrl = null;
    }

    function clearEphemeralSecrets() {
      state.recoveryCodes = null;
      state.twoFactorChallenge = null;
      state.protectCodes = false;
      if (modalBody) {
        modalBody.querySelectorAll('input[type="password"], input[autocomplete="one-time-code"]').forEach(function (input) {
          input.value = '';
        });
      }
    }

    function openModal(title, content, submitHandler, options) {
      options = options || {};
      clearEphemeralSecrets();
      state.modalTrigger = document.activeElement;
      state.modalBusy = false;
      state.modalSubmit = typeof submitHandler === 'function' ? submitHandler : null;
      state.protectCodes = Boolean(options.protectCodes);
      modalTitle.textContent = title;
      modalBody.innerHTML = '<form data-modal-form novalidate>' + content + '</form>';
      if (typeof modal.showModal === 'function') modal.showModal();
      else modal.setAttribute('open', '');
      const first = modalBody.querySelector('input:not([type="hidden"]), button, select, textarea');
      if (first) first.focus();
      else modalClose.focus();
    }

    function closeModal(force) {
      if (state.protectCodes && !force) {
        showCodesCloseWarning();
        return;
      }
      if (typeof modal.close === 'function' && modal.open) modal.close();
      else modal.removeAttribute('open');
      clearEphemeralSecrets();
    }

    function showModalError(message) {
      let error = modalBody.querySelector('[data-modal-error]');
      if (!error) {
        error = document.createElement('p');
        error.className = 'csp-modal-error';
        error.setAttribute('role', 'alert');
        error.setAttribute('data-modal-error', '');
        modalBody.querySelector('form')?.appendChild(error);
      }
      if (error) error.textContent = message;
    }

    function showCodesCloseWarning() {
      modalTitle.textContent = 'Коды ещё не сохранены';
      modalBody.innerHTML = '<div><p>Новый набор резервных кодов показывается только один раз. После закрытия повторно открыть его будет нельзя.</p>' +
        '<div class="csp-modal-actions"><button class="csp-button csp-button-quiet" type="button" data-codes-return>Вернуться к кодам</button>' +
        '<button class="csp-button csp-button-danger" type="button" data-codes-close-confirm>Закрыть без сохранения</button></div></div>';
    }

    modal.addEventListener('cancel', function (event) {
      if (state.protectCodes) {
        event.preventDefault();
        showCodesCloseWarning();
      }
    });
    modal.addEventListener('close', function () {
      // A new dialog may have been opened before the previous close event is dispatched.
      if (modal.open) return;
      clearEphemeralSecrets();
      modalBody.replaceChildren();
      state.modalSubmit = null;
      if (state.modalTrigger && typeof state.modalTrigger.focus === 'function' && document.contains(state.modalTrigger)) state.modalTrigger.focus();
      state.modalTrigger = null;
    });
    modalClose.addEventListener('click', function () { closeModal(false); });

    function hasProfileChanges() {
      return Boolean(state.profileDirty || state.photoDraft);
    }

    function confirmDiscard() {
      if (!hasProfileChanges()) return true;
      return window.confirm('Отменить несохранённые изменения личных данных и фотографии?');
    }

    function navigateTab(tab) {
      if (!['personal', 'security', 'sessions'].includes(tab) || tab === state.activeTab) return;
      if (state.photoDraft && !confirmDiscard()) return;
      revokePhotoPreview();
      state.photoDraft = null;
      state.profileDirty = false;
      setNotice('');
      state.activeTab = tab;
      updateTabState();
      if (tab === 'personal') renderPersonal();
      else if (tab === 'security') {
        if (!state.securityLoaded && !state.securityLoading) void loadSecurity();
        renderSecurity();
      } else {
        if (!state.sessionsLoaded && !state.sessionsLoading) void loadSessions();
        renderSessions();
      }
    }

    function avatarMarkup(profile, previewUrl, forceInitials) {
      const url = forceInitials ? null : (previewUrl || (profile && profile.avatarUrl));
      if (url) return '<span class="csp-avatar"><img src="' + escapeHtml(url) + '" alt="Фотография профиля"></span>';
      return '<span class="csp-avatar" aria-label="Инициалы сотрудника">' + escapeHtml(initials(profile && profile.firstName, profile && profile.lastName)) + '</span>';
    }

    function profileUnavailable() {
      view.innerHTML = '<section class="csp-card"><h2>Личные данные недоступны</h2><p class="csp-alert is-error">' +
        escapeHtml(state.profileError || 'Не удалось загрузить профиль.') + '</p><button class="csp-button csp-button-outline" type="button" data-action="retry-profile">' + icon('refresh') + 'Повторить загрузку</button></section>';
    }

    function renderPersonal() {
      if (!state.profile) { profileUnavailable(); return; }
      const previousForm = view.querySelector('[data-profile-form]');
      const draftValues = previousForm && state.profileDirty ? {
        firstName: previousForm.elements.firstName.value,
        lastName: previousForm.elements.lastName.value,
        timezoneMode: previousForm.elements.timezoneMode.value,
        timezone: previousForm.elements.timezone.value
      } : null;
      const p = state.profile;
      const personalZone = p.timezone || p.organizationTimezone || 'UTC';
      const options = Array.from(new Set(TIMEZONES.concat(personalZone, p.organizationTimezone))).filter(Boolean).map(function (zone) {
        return '<option value="' + escapeHtml(zone) + '">' + escapeHtml(timezoneLabel(zone)) + '</option>';
      }).join('');
      const currentPreview = state.photoDraft && state.photoDraft.kind === 'file' ? state.photoDraft.url : null;
      const hasPhoto = currentPreview || (state.photoDraft && state.photoDraft.kind === 'remove' ? false : Boolean(p.avatarUrl));
      const zoneMode = p.timezoneMode === 'personal' ? 'personal' : 'organization';
      view.innerHTML = '<section class="csp-card">' +
        '<div class="csp-person">' + avatarMarkup(p, currentPreview, Boolean(state.photoDraft && state.photoDraft.kind === 'remove')) +
        '<div class="csp-person-copy"><h2 class="csp-person-name">' + escapeHtml([p.firstName, p.lastName].filter(Boolean).join(' ') || 'Сотрудник') + '</h2>' +
        '<p class="csp-person-meta">' + escapeHtml(p.organizationName || 'Организация не указана') + (p.role ? ' · ' + escapeHtml(p.role) : '') + '</p></div>' +
        '<div class="csp-person-actions"><button class="csp-button csp-button-outline" type="button" data-action="choose-photo">' + icon('upload') +
        (hasPhoto ? 'Заменить фото' : 'Загрузить фото') + '</button>' +
        (hasPhoto ? '<button class="csp-button csp-button-quiet" type="button" data-action="remove-photo">Удалить</button>' : '') +
        '<input class="csp-photo-input" type="file" accept="image/png,image/jpeg,image/webp" data-photo-input aria-label="Выбрать фотографию"></div></div>' +
        '<form data-profile-form novalidate><div class="csp-fields">' +
        '<label class="csp-field"><span>Имя</span><input class="csp-input" name="firstName" maxlength="80" autocomplete="given-name" required value="' + escapeHtml(p.firstName) + '"></label>' +
        '<label class="csp-field"><span>Фамилия</span><input class="csp-input" name="lastName" maxlength="80" autocomplete="family-name" required value="' + escapeHtml(p.lastName) + '"></label>' +
        '<label class="csp-field"><span>Рабочая почта</span><span class="csp-readonly-wrap"><input class="csp-input" name="email" type="email" readonly aria-readonly="true" value="' + escapeHtml(p.email) + '">' + icon('lock', 'csp-lock') + '</span><small class="csp-field-hint">Для изменения рабочей почты обратитесь к администратору организации.</small></label>' +
        '<fieldset class="csp-field" style="min-width:0;border:0;padding:0;margin:0"><legend style="padding:0;margin:0 0 7px">Часовой пояс</legend>' +
        '<div class="csp-timezone-mode"><label class="csp-choice"><input type="radio" name="timezoneMode" value="organization" ' + (zoneMode === 'organization' ? 'checked' : '') + '>Как в организации · ' + escapeHtml(timezoneLabel(p.organizationTimezone)) + '</label>' +
        '<label class="csp-choice"><input type="radio" name="timezoneMode" value="personal" ' + (zoneMode === 'personal' ? 'checked' : '') + '>Мой часовой пояс</label></div>' +
        '<select class="csp-select" name="timezone" ' + (zoneMode === 'organization' ? 'disabled' : '') + '>' + options + '</select>' +
        '<small class="csp-field-hint">Личная настройка меняет только отображение времени в вашем кабинете и не влияет на расчётные периоды организации.</small></fieldset>' +
        '</div><div class="csp-actions"><button class="csp-button csp-button-quiet" type="button" data-action="cancel-profile">Отменить</button>' +
        '<button class="csp-button csp-button-primary" type="submit" data-action="save-profile">Сохранить изменения</button></div></form>' +
        '<p class="csp-notice" data-personal-error role="alert"></p></section>' +
        '<section class="csp-security-summary"><span class="csp-security-summary-icon">' + icon('shield') + '</span>' +
        '<div class="csp-security-summary-copy"><strong>Двухфакторная аутентификация</strong><small>' + (state.security && state.security.required ? 'Обязательна по правилам организации' : 'Дополнительная защита аккаунта') + '</small></div>' +
        (state.security ? '<span class="csp-status ' + (state.security.enabled ? '' : 'is-pending') + '">' + (state.security.enabled ? 'Включена' : (state.security.required ? 'Требуется настройка' : 'Не подключена')) + '</span>' : '<span class="csp-status is-off">Статус не загружен</span>') +
        '<button class="csp-button csp-button-link" type="button" data-action="go-security">Настроить ' + icon('arrow') + '</button></section>';
      const select = view.querySelector('[name="timezone"]');
      select.value = draftValues ? draftValues.timezone : (p.timezone || p.organizationTimezone || 'UTC');
      if (draftValues) {
        view.querySelector('[name="firstName"]').value = draftValues.firstName;
        view.querySelector('[name="lastName"]').value = draftValues.lastName;
        view.querySelectorAll('[name="timezoneMode"]').forEach(function (input) {
          input.checked = input.value === draftValues.timezoneMode;
        });
        select.disabled = draftValues.timezoneMode !== 'personal';
      }
      const modeInputs = view.querySelectorAll('[name="timezoneMode"]');
      modeInputs.forEach(function (input) {
        input.addEventListener('change', function () {
          select.disabled = input.value !== 'personal';
          if (input.value === 'personal' && !select.value) select.value = p.organizationTimezone || 'UTC';
        });
      });
    }

    function renderSecurityError() {
      view.innerHTML = '<section class="csp-card"><h2>Защита аккаунта</h2><p class="csp-alert is-error">' +
        escapeHtml(state.securityError || 'Сервис безопасности недоступен.') + '</p><button class="csp-button csp-button-outline" type="button" data-action="retry-security">' + icon('refresh') + 'Повторить загрузку</button></section>';
    }

    function renderSecurity() {
      if (!state.security) { renderSecurityError(); return; }
      const s = state.security;
      const factorStatus = s.enabled ? '<span class="csp-status">Включена</span>' : (s.required ? '<span class="csp-status is-pending">Требуется настройка</span>' : '<span class="csp-status is-off">Не подключена</span>');
      const sortedEvents = s.events.slice().sort(function (a, b) {
        const aTime = a.occurredAt ? new Date(a.occurredAt).getTime() : 0;
        const bTime = b.occurredAt ? new Date(b.occurredAt).getTime() : 0;
        return (Number.isFinite(bTime) ? bTime : 0) - (Number.isFinite(aTime) ? aTime : 0);
      });
      const events = sortedEvents.length ? sortedEvents.map(function (event) {
        return '<div class="csp-history-item"><span class="csp-row-icon">' + icon('lock') + '</span><strong>' + escapeHtml(event.title) + '</strong><time>' + escapeHtml(formatDate(event.occurredAt, state.profile && state.profile.timezoneMode === 'personal' ? state.profile.timezone : state.profile && state.profile.organizationTimezone)) + '</time></div>';
      }).join('') : '<p class="csp-empty">Подтверждённых изменений пока нет.</p>';
      view.innerHTML = '<section class="csp-card"><h2>Защита аккаунта</h2>' +
        '<div class="csp-security-row"><span class="csp-row-icon">' + icon('lock') + '</span><div class="csp-row-copy"><strong>Пароль</strong><small>Обновляйте пароль и не используйте его повторно на других сайтах.</small></div><div class="csp-row-trailing"><button class="csp-button csp-button-outline" type="button" data-action="change-password">Изменить пароль</button></div></div>' +
        '<div class="csp-security-row"><span class="csp-row-icon">' + icon('shield') + '</span><div class="csp-row-copy"><strong>Двухфакторная аутентификация</strong><small>' + (s.required ? 'Обязательна по правилам организации.' : 'Подтверждение входа с дополнительным фактором.') + '</small></div><div class="csp-row-trailing">' + factorStatus + '<button class="csp-button csp-button-link" type="button" data-action="setup-factor">' + (s.enabled ? 'Настроить заново' : 'Настроить') + ' ' + icon('arrow') + '</button>' + (!s.required && s.enabled ? '<button class="csp-button csp-button-link" type="button" data-action="disable-factor">Отключить</button>' : '') + '</div></div>' +
        '<div class="csp-security-row"><span class="csp-row-icon">' + icon('key') + '</span><div class="csp-row-copy"><strong>Резервные коды</strong><small>' + (s.recoveryCodesRemaining == null ? 'Количество не получено от сервера' : 'Осталось ' + escapeHtml(s.recoveryCodesRemaining) + ' кодов') + '</small></div><div class="csp-row-trailing"><button class="csp-button csp-button-link" type="button" data-action="manage-codes">Управлять ' + icon('arrow') + '</button></div></div>' +
        '<div class="csp-security-row"><span class="csp-row-icon">' + icon('bell') + '</span><div class="csp-row-copy"><strong>Уведомлять о входе с нового устройства</strong><small>Настройка применяется после подтверждения сервером.</small></div><div class="csp-row-trailing"><button class="csp-switch" type="button" role="switch" aria-checked="' + String(s.newDeviceAlerts) + '" aria-label="Уведомления о входе с нового устройства" data-action="toggle-alerts"></button></div></div>' +
        '</section><section class="csp-card"><h2>История изменений</h2><div class="csp-history-list">' + events + '</div></section>';
    }

    function deviceIcon(session) {
      const source = (session.device + ' ' + session.os).toLowerCase();
      if (/iphone|ipad|android|mobile/.test(source)) return 'phone';
      if (/macbook|laptop|notebook/.test(source)) return 'laptop';
      return 'monitor';
    }

    function deviceName(session) {
      const parts = [session.browser, session.os].filter(Boolean);
      return session.device || (parts.length ? parts.join(' · ') : 'Неизвестное устройство');
    }

    function sessionDeviceMarkup(session) {
      const details = [session.label, [session.browser, session.os].filter(Boolean).join(' · ')].filter(Boolean).join(' · ');
      return '<div class="csp-session-device"><span class="csp-device-icon">' + icon(deviceIcon(session)) + '</span><span><strong>' + escapeHtml(deviceName(session)) + '</strong>' +
        (details ? '<small>' + escapeHtml(details) + '</small>' : '') + '</span></div>';
    }

    function renderSessionsError() {
      view.innerHTML = '<section class="csp-card"><h2>Мои сессии</h2><p class="csp-alert is-error">' +
        escapeHtml(state.sessionsError || 'Не удалось получить список сессий.') + '</p><button class="csp-button csp-button-outline" type="button" data-action="retry-sessions">' + icon('refresh') + 'Повторить загрузку</button></section>';
    }

    function renderSessions() {
      if (!state.sessionsLoaded && state.sessionsError) { renderSessionsError(); return; }
      if (!state.sessionsLoaded) {
        view.innerHTML = '<section class="csp-card"><p class="csp-empty">Загружаем список сессий…</p></section>';
        return;
      }
      const current = state.sessions.find(function (session) { return session.isCurrent; });
      const others = state.sessions.filter(function (session) { return !session.isCurrent; });
      const timezone = state.profile && state.profile.timezoneMode === 'personal' ? state.profile.timezone : (state.profile && state.profile.organizationTimezone);
      const currentMarkup = current ? '<section class="csp-card"><div class="csp-current-heading"><h2>Текущая сессия</h2><span class="csp-status">Активна</span></div>' +
        '<div class="csp-session-current">' + sessionDeviceMarkup(current) +
        '<div class="csp-session-value"><small>IP-адрес</small>' + escapeHtml(current.ip || 'Недоступен') + '</div>' +
        '<div class="csp-session-value"><small>Последняя активность</small>' + escapeHtml(formatDate(current.lastActiveAt, timezone)) + '</div></div></section>' :
        '<section class="csp-card"><h2>Текущая сессия</h2><p class="csp-alert">Сервис не отметил текущую сессию в ответе. Массовое завершение не будет доступно.</p></section>';
      const othersMarkup = others.length ? '<section class="csp-card"><div class="csp-card-heading"><h2 class="csp-list-heading">Другие сессии</h2><button class="csp-button csp-button-danger" type="button" data-action="revoke-others">Завершить все остальные</button></div>' +
        '<div class="csp-session-list"><div class="csp-session-head"><span>Устройство</span><span>IP-адрес</span><span>Последняя активность</span><span>Действие</span></div>' +
        others.map(function (session) {
          return '<div class="csp-session-row" data-session-row="' + escapeHtml(session.id || '') + '">' + sessionDeviceMarkup(session) +
            '<span class="csp-session-value csp-device-cell" data-label="IP-адрес">' + escapeHtml(session.ip || 'Недоступен') + '</span>' +
            '<span class="csp-session-value csp-device-cell" data-label="Последняя активность">' + escapeHtml(formatDate(session.lastActiveAt, timezone)) + '</span>' +
            '<button class="csp-button csp-button-link" type="button" data-action="revoke-session" data-session-id="' + escapeHtml(session.id || '') + '" ' + (!session.id ? 'disabled' : '') + '>Завершить</button></div>';
        }).join('') + '</div></section>' : '<section class="csp-card"><h2>Другие сессии</h2><p class="csp-empty">Других активных сессий нет.</p></section>';
      view.innerHTML = currentMarkup + othersMarkup;
    }

    async function loadProfile() {
      if (state.destroyed || state.profileLoading) return;
      state.profileLoading = true;
      state.profileError = null;
      apiState.textContent = 'Загрузка профиля…';
      try {
        const response = await callService(services, 'profile', 'getCurrent');
        if (state.destroyed) return;
        state.profile = normalizeProfile(unwrap(response));
        state.profileLoaded = true;
        state.profileError = null;
        apiState.classList.add('is-ready');
        apiState.textContent = 'Профиль загружен';
        if (!hasProfileChanges()) renderCurrentTab();
      } catch (error) {
        notifySessionExpired(error, services);
        if (state.destroyed) return;
        state.profileLoaded = false;
        state.profileError = readableError(error, 'Не удалось загрузить профиль.');
        apiState.classList.remove('is-ready');
        apiState.textContent = 'Профиль недоступен';
        if (state.activeTab === 'personal') profileUnavailable();
        setNotice(state.profileError, true);
      } finally {
        state.profileLoading = false;
      }
    }

    async function loadSecurity(force) {
      if (state.destroyed || state.securityLoading || (state.securityLoaded && !force)) return;
      state.securityLoading = true;
      state.securityError = null;
      if (state.activeTab === 'security') view.innerHTML = '<section class="csp-card"><p class="csp-empty">Загружаем настройки безопасности…</p></section>';
      try {
        const response = await callService(services, 'security', 'getOverview');
        if (state.destroyed) return;
        state.security = normalizeSecurity(unwrap(response));
        state.securityLoaded = true;
        state.securityError = null;
        if (state.activeTab === 'security') renderSecurity();
        if (state.activeTab === 'personal' && !hasProfileChanges()) renderPersonal();
      } catch (error) {
        notifySessionExpired(error, services);
        if (state.destroyed) return;
        state.security = null;
        state.securityLoaded = false;
        state.securityError = readableError(error, 'Не удалось загрузить настройки безопасности.');
        if (state.activeTab === 'security') renderSecurityError();
      } finally {
        state.securityLoading = false;
      }
    }

    async function loadSessions(force) {
      if (state.destroyed || state.sessionsLoading || (state.sessionsLoaded && !force)) return;
      state.sessionsLoading = true;
      state.sessionsError = null;
      state.sessionsLoaded = false;
      if (state.activeTab === 'sessions') renderSessions();
      try {
        const response = await callService(services, 'sessions', 'list');
        if (state.destroyed) return;
        const data = unwrap(response);
        const list = Array.isArray(data) ? data : (data && (data.sessions || data.items));
        if (!Array.isArray(list)) throw new Error('Сервис вернул некорректный список сессий.');
        state.sessions = list.map(normalizeSession);
        state.sessionsLoaded = true;
        state.sessionsError = null;
        if (state.activeTab === 'sessions') renderSessions();
      } catch (error) {
        notifySessionExpired(error, services);
        if (state.destroyed) return;
        state.sessionsLoaded = false;
        state.sessionsError = readableError(error, 'Не удалось загрузить список сессий.');
        if (state.activeTab === 'sessions') renderSessionsError();
      } finally {
        state.sessionsLoading = false;
      }
    }

    function renderCurrentTab() {
      if (state.activeTab === 'personal') renderPersonal();
      else if (state.activeTab === 'security') renderSecurity();
      else renderSessions();
    }

    async function savePersonal(form) {
      if (state.busy || !state.profile) return;
      const firstName = String(form.elements.firstName.value || '').trim();
      const lastName = String(form.elements.lastName.value || '').trim();
      const mode = form.elements.timezoneMode.value === 'personal' ? 'personal' : 'organization';
      const timezone = mode === 'personal' ? form.elements.timezone.value : null;
      const errorNode = view.querySelector('[data-personal-error]');
      if (!firstName || !lastName) {
        errorNode.textContent = 'Введите имя и фамилию.';
        return;
      }
      const payload = {
        firstName: firstName,
        lastName: lastName,
        timezone: { mode: mode, timeZone: timezone },
        avatarFile: state.photoDraft && state.photoDraft.kind === 'file' ? state.photoDraft.file : undefined,
        removeAvatar: Boolean(state.photoDraft && state.photoDraft.kind === 'remove'),
        expectedVersion: state.profile.version || undefined
      };
      setBusy(true);
      errorNode.textContent = '';
      try {
        const response = assertServiceSuccess(await callService(services, 'profile', 'updatePersonal', [payload]), 'Сервис не подтвердил сохранение профиля.');
        if (state.destroyed) return;
        const updated = unwrap(response);
        const photoChanged = Boolean(state.photoDraft);
        const includesAvatar = updated && (
          Object.prototype.hasOwnProperty.call(updated, 'avatarUrl') ||
          Object.prototype.hasOwnProperty.call(updated, 'avatar_url') ||
          Object.prototype.hasOwnProperty.call(updated, 'photoUrl')
        );
        if (updated && (updated.firstName || updated.first_name || updated.id) && (!photoChanged || includesAvatar)) {
          state.profile = normalizeProfile(Object.assign({}, state.profile, updated));
        } else {
          const refreshed = await callService(services, 'profile', 'getCurrent');
          if (state.destroyed) return;
          state.profile = normalizeProfile(unwrap(refreshed));
        }
        revokePhotoPreview();
        state.photoDraft = null;
        state.profileDirty = false;
        setNotice('Личные данные сохранены.', false);
        window.dispatchEvent(new CustomEvent('creditshield:profile-updated', { detail: state.profile }));
        renderPersonal();
        if (services.profile && typeof services.profile.onUpdated === 'function') services.profile.onUpdated(state.profile);
      } catch (error) {
        notifySessionExpired(error, services);
        errorNode.textContent = readableError(error, 'Не удалось сохранить личные данные. Проверьте соединение и повторите попытку.');
      } finally {
        setBusy(false);
      }
    }

    function choosePhoto(file) {
      if (!file) return;
      if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
        setNotice('Поддерживаются изображения PNG, JPEG и WebP.', true);
        return;
      }
      if (file.size > 5 * 1024 * 1024) {
        setNotice('Размер фотографии не должен превышать 5 МБ.', true);
        return;
      }
      revokePhotoPreview();
      const url = URL.createObjectURL(file);
      state.photoObjectUrl = url;
      state.photoDraft = { kind: 'file', file: file, url: url };
      state.profileDirty = true;
      renderPersonal();
      setNotice('Предпросмотр фотографии. Чтобы применить изменения, нажмите «Сохранить изменения».', false);
    }

    function openPasswordDialog() {
      openModal('Изменить пароль', '<p>Введите текущий пароль и задайте новый. Значения будут переданы сервису только при подтверждении.</p>' +
        '<label class="csp-field"><span>Текущий пароль</span><input class="csp-input" type="password" name="currentPassword" autocomplete="current-password" required></label>' +
        '<label class="csp-field"><span>Новый пароль</span><input class="csp-input" type="password" name="newPassword" autocomplete="new-password" minlength="12" required><small class="csp-field-hint">Требования к паролю проверяет сервер.</small></label>' +
        '<label class="csp-field"><span>Повторите новый пароль</span><input class="csp-input" type="password" name="confirmPassword" autocomplete="new-password" required></label>' +
        '<p class="csp-modal-error" data-modal-error role="alert"></p><div class="csp-modal-actions"><button class="csp-button csp-button-quiet" type="button" data-modal-cancel>Отменить</button><button class="csp-button csp-button-primary" type="submit">Сохранить пароль</button></div>', async function (form) {
          const currentPassword = form.elements.currentPassword.value;
          const newPassword = form.elements.newPassword.value;
          const confirmPassword = form.elements.confirmPassword.value;
          if (!currentPassword || !newPassword || !confirmPassword) { showModalError('Заполните все поля.'); return; }
          if (newPassword !== confirmPassword) { showModalError('Новые пароли не совпадают.'); return; }
          if (newPassword.length < 12) { showModalError('Новый пароль не соответствует минимальной длине 12 символов.'); return; }
          try {
            assertServiceSuccess(await callService(services, 'security', 'changePassword', [{ currentPassword: currentPassword, newPassword: newPassword }]), 'Сервис не подтвердил изменение пароля.');
            if (state.destroyed) return;
            closeModal(true);
            setNotice('Пароль изменён.', false);
            await loadSecurity(true);
          } catch (error) {
            notifySessionExpired(error, services);
            showModalError(readableError(error, 'Не удалось изменить пароль. Проверьте текущий пароль и повторите попытку.'));
          }
        });
    }

    async function startTwoFactorSetup() {
      const method = state.security && state.security.enabled ? 'beginTwoFactorReplacement' : 'beginTwoFactorSetup';
      openModal('Настройка двухфакторной аутентификации', '<p>Запросите у сервера одноразовые данные для привязки приложения-аутентификатора. Действующий фактор останется активным до подтверждения нового.</p>' +
        '<p class="csp-modal-error" data-modal-error role="alert"></p><div class="csp-modal-actions"><button class="csp-button csp-button-quiet" type="button" data-modal-cancel>Отменить</button><button class="csp-button csp-button-primary" type="submit">Продолжить</button></div>', async function () {
          try {
            const response = await callService(services, 'security', method);
            const challenge = unwrap(response) || {};
            if (!challenge.challengeId || !challenge.expiresAt || (!challenge.qrCodeDataUrl && !challenge.manualEntryKey)) {
              throw new Error('Сервис не вернул действительные данные настройки второго фактора.');
            }
            state.twoFactorChallenge = { id: challenge.challengeId, expiresAt: challenge.expiresAt };
            const qr = typeof challenge.qrCodeDataUrl === 'string' && /^data:image\/(png|jpeg|webp);base64,/i.test(challenge.qrCodeDataUrl)
              ? '<img class="csp-qr" src="' + escapeHtml(challenge.qrCodeDataUrl) + '" alt="QR-код настройки приложения-аутентификатора">' : '';
            const manual = challenge.manualEntryKey ? '<p>Ключ ручного ввода</p><code class="csp-secret">' + escapeHtml(challenge.manualEntryKey) + '</code>' : '';
            modalTitle.textContent = 'Подтвердите приложение';
            modalBody.innerHTML = '<form data-modal-form novalidate><p>Отсканируйте QR-код приложением-аутентификатором и введите текущий одноразовый код. Данные действуют до ' + escapeHtml(formatDate(challenge.expiresAt)) + '.</p>' + qr + manual +
              '<label class="csp-field"><span>Код подтверждения</span><input class="csp-input" name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6,8}" required></label>' +
              '<p class="csp-modal-error" data-modal-error role="alert"></p><div class="csp-modal-actions"><button class="csp-button csp-button-quiet" type="button" data-modal-cancel>Отменить</button><button class="csp-button csp-button-primary" type="submit">Подтвердить и включить</button></div></form>';
            state.modalSubmit = async function (form) {
              const code = String(form.elements.code.value || '').trim();
              if (!/^\d{6,8}$/.test(code)) { showModalError('Введите одноразовый код из приложения.'); return; }
              try {
                assertServiceSuccess(await callService(services, 'security', 'confirmTwoFactorSetup', [{ challengeId: state.twoFactorChallenge.id, code: code }]), 'Сервис не подтвердил второй фактор.');
                if (state.destroyed) return;
                closeModal(true);
                setNotice('Двухфакторная аутентификация подтверждена сервером.', false);
                await loadSecurity(true);
              } catch (error) {
                notifySessionExpired(error, services);
                showModalError(readableError(error, 'Не удалось подтвердить второй фактор. Запросите новый код и повторите попытку.'));
              }
            };
            const codeInput = modalBody.querySelector('[name="code"]');
            if (codeInput) codeInput.focus();
          } catch (error) {
            notifySessionExpired(error, services);
            showModalError(readableError(error, 'Не удалось начать настройку второго фактора.'));
          }
        });
    }

    function disableTwoFactor() {
      if (!state.security || state.security.required) return;
      openModal('Отключить двухфакторную аутентификацию?', '<p>Для отключения сервис потребует повторное подтверждение личности. Настройка изменится только после ответа сервера.</p>' +
        '<label class="csp-field"><span>Текущий пароль</span><input class="csp-input" type="password" name="password" autocomplete="current-password" required></label>' +
        '<label class="csp-field"><span>Код из приложения</span><input class="csp-input" name="code" inputmode="numeric" autocomplete="one-time-code" required></label>' +
        '<p class="csp-modal-error" data-modal-error role="alert"></p><div class="csp-modal-actions"><button class="csp-button csp-button-quiet" type="button" data-modal-cancel>Отменить</button><button class="csp-button csp-button-danger" type="submit">Отключить</button></div>', async function (form) {
          const password = form.elements.password.value;
          const code = form.elements.code.value;
          if (!password || !code) { showModalError('Заполните оба поля.'); return; }
          try {
            assertServiceSuccess(await callService(services, 'security', 'disableTwoFactor', [{ password: password, code: code }]), 'Сервис не подтвердил отключение второго фактора.');
            if (state.destroyed) return;
            closeModal(true);
            await loadSecurity(true);
          } catch (error) {
            notifySessionExpired(error, services);
            showModalError(readableError(error, 'Не удалось отключить второй фактор.'));
          }
        });
    }

    function manageRecoveryCodes() {
      const remaining = state.security && state.security.recoveryCodesRemaining;
      openModal('Резервные коды', '<p>' + (remaining == null ? 'Количество действующих кодов будет определено сервисом.' : 'Сейчас доступно кодов: ' + escapeHtml(remaining) + '.') + '</p>' +
        '<p class="csp-dialog-warning">Выпуск нового набора сделает предыдущие резервные коды недействительными. Новый набор можно будет посмотреть только один раз после подтверждения сервера.</p>' +
        '<p class="csp-modal-error" data-modal-error role="alert"></p><div class="csp-modal-actions"><button class="csp-button csp-button-quiet" type="button" data-modal-cancel>Отменить</button><button class="csp-button csp-button-primary" type="submit">Выпустить новый набор</button></div>', async function () {
          try {
            const response = assertServiceSuccess(await callService(services, 'security', 'regenerateRecoveryCodes'), 'Сервис не подтвердил выпуск резервных кодов.');
            const result = unwrap(response) || {};
            if (!Array.isArray(result.codes) || result.codes.length === 0 || !result.confirmed) {
              throw new Error('Сервис не подтвердил выпуск нового набора резервных кодов.');
            }
            state.recoveryCodes = result.codes.map(String);
            state.protectCodes = true;
            state.security.recoveryCodesRemaining = result.remaining == null ? state.recoveryCodes.length : Number(result.remaining);
            modalTitle.textContent = 'Новые резервные коды';
            modalBody.innerHTML = '<div><p class="csp-dialog-warning">Сохраните эти коды сейчас. После закрытия окна они больше не будут доступны.</p>' +
              '<div class="csp-code-list">' + state.recoveryCodes.map(function (code) { return '<code>' + escapeHtml(code) + '</code>'; }).join('') + '</div>' +
              '<div class="csp-modal-actions"><button class="csp-button csp-button-outline" type="button" data-copy-codes>Скопировать коды</button><button class="csp-button csp-button-primary" type="button" data-codes-acknowledge>Я сохранил коды</button></div>' +
              '<p class="csp-modal-error" data-modal-error role="status"></p></div>';
            state.modalSubmit = null;
            const copy = modalBody.querySelector('[data-copy-codes]');
            if (copy) copy.focus();
            await loadSecurity(true);
          } catch (error) {
            notifySessionExpired(error, services);
            showModalError(readableError(error, 'Не удалось выпустить резервные коды.'));
          }
        });
    }

    async function toggleDeviceAlerts(button) {
      if (!state.security || state.busy) return;
      const previous = state.security.newDeviceAlerts;
      const next = !previous;
      button.setAttribute('aria-checked', String(next));
      button.disabled = true;
      try {
        assertServiceSuccess(await callService(services, 'security', 'setNewDeviceAlerts', [{ enabled: next }]), 'Сервис не подтвердил настройку уведомлений.');
        if (state.destroyed) return;
        state.security.newDeviceAlerts = next;
        setNotice('Настройка уведомлений сохранена.', false);
      } catch (error) {
        notifySessionExpired(error, services);
        button.setAttribute('aria-checked', String(previous));
        setNotice(readableError(error, 'Не удалось изменить настройку уведомлений.'), true);
      } finally {
        if (button.isConnected) button.disabled = false;
      }
    }

    function confirmRevokeSession(session) {
      openModal('Завершить сеанс?', '<p>Будет завершена сессия на устройстве <strong>' + escapeHtml(deviceName(session)) + '</strong>.</p>' +
        '<p>Текущая сессия сотрудника не затрагивается.</p><p class="csp-modal-error" data-modal-error role="alert"></p>' +
        '<div class="csp-modal-actions"><button class="csp-button csp-button-quiet" type="button" data-modal-cancel>Отменить</button><button class="csp-button csp-button-danger" type="submit">Завершить сеанс</button></div>', async function () {
          try {
            assertServiceSuccess(await callService(services, 'sessions', 'revoke', [{ sessionId: session.id }]), 'Сервис не подтвердил завершение сессии.');
            if (state.destroyed) return;
            closeModal(true);
            await loadSessions(true);
            setNotice('Список сессий обновлён после ответа сервера.', false);
          } catch (error) {
            notifySessionExpired(error, services);
            const message = readableError(error, 'Не удалось завершить сеанс. Список будет обновлён.');
            await loadSessions(true);
            showModalError(message);
          }
        });
    }

    function confirmRevokeOthers() {
      const count = state.sessions.filter(function (session) { return !session.isCurrent; }).length;
      if (!count) return;
      openModal('Завершить все остальные сессии?', '<p>Будут завершены все ' + count + ' ' + (count === 1 ? 'другие сессии' : 'других сессий') + ' этого сотрудника.</p>' +
        '<p class="csp-dialog-warning">Текущая сессия останется активной. Она не входит в эту операцию.</p><p class="csp-modal-error" data-modal-error role="alert"></p>' +
        '<div class="csp-modal-actions"><button class="csp-button csp-button-quiet" type="button" data-modal-cancel>Отменить</button><button class="csp-button csp-button-danger" type="submit">Завершить остальные</button></div>', async function () {
          try {
            assertServiceSuccess(await callService(services, 'sessions', 'revokeOthers'), 'Сервис не подтвердил завершение остальных сессий.');
            if (state.destroyed) return;
            closeModal(true);
            await loadSessions(true);
            setNotice('Список сессий обновлён после ответа сервера.', false);
          } catch (error) {
            notifySessionExpired(error, services);
            const message = readableError(error, 'Не удалось завершить все остальные сессии.');
            await loadSessions(true);
            showModalError(message);
          }
        });
    }

    function onPageClick(event) {
      if (state.busy) return;
      const tab = event.target.closest('[data-tab]');
      if (tab && page.contains(tab)) { navigateTab(tab.getAttribute('data-tab')); return; }
      const action = event.target.closest('[data-action]');
      if (!action || !page.contains(action) || action.disabled || state.busy) return;
      const name = action.getAttribute('data-action');
      if (name === 'retry-profile') void loadProfile();
      else if (name === 'retry-security') void loadSecurity(true);
      else if (name === 'retry-sessions') void loadSessions(true);
      else if (name === 'choose-photo') view.querySelector('[data-photo-input]')?.click();
      else if (name === 'remove-photo') {
        revokePhotoPreview();
        state.photoDraft = { kind: 'remove' };
        renderPersonal();
        setNotice('Фотография будет удалена после сохранения изменений.', false);
      } else if (name === 'cancel-profile') {
        if (!confirmDiscard()) return;
        revokePhotoPreview();
        state.photoDraft = null;
        state.profileDirty = false;
        renderPersonal();
        setNotice('Несохранённые изменения отменены.', false);
      } else if (name === 'go-security') navigateTab('security');
      else if (name === 'change-password') openPasswordDialog();
      else if (name === 'setup-factor') startTwoFactorSetup();
      else if (name === 'disable-factor') disableTwoFactor();
      else if (name === 'manage-codes') manageRecoveryCodes();
      else if (name === 'toggle-alerts') void toggleDeviceAlerts(action);
      else if (name === 'revoke-others') confirmRevokeOthers();
      else if (name === 'revoke-session') {
        const id = action.getAttribute('data-session-id');
        const session = state.sessions.find(function (item) { return item.id === id && !item.isCurrent; });
        if (session) confirmRevokeSession(session);
      }
    }

    function onPageInput(event) {
      if (!state.busy && event.target.closest('[data-profile-form]') && event.target.name !== 'email') {
        state.profileDirty = true;
        const errorNode = view.querySelector('[data-personal-error]');
        if (errorNode) errorNode.textContent = '';
      }
    }

    function onPageChange(event) {
      const input = event.target;
      if (input.matches('[data-photo-input]')) {
        choosePhoto(input.files && input.files[0]);
        input.value = '';
      } else if (!state.busy && input.closest('[data-profile-form]') && input.name !== 'email') {
        state.profileDirty = true;
      }
    }

    function onPageSubmit(event) {
      if (event.target.matches('[data-profile-form]')) {
        event.preventDefault();
        void savePersonal(event.target);
        return;
      }
      if (event.target.matches('[data-modal-form]')) {
        event.preventDefault();
        if (state.modalBusy || typeof state.modalSubmit !== 'function') return;
        state.modalBusy = true;
        const submitButtons = Array.from(event.target.querySelectorAll('button[type="submit"]'));
        submitButtons.forEach(function (button) { button.disabled = true; });
        Promise.resolve(state.modalSubmit(event.target)).catch(function () {
          showModalError('Не удалось выполнить операцию. Повторите попытку.');
        }).finally(function () {
          state.modalBusy = false;
          submitButtons.forEach(function (button) { if (button.isConnected) button.disabled = false; });
        });
      }
    }

    function onPageAuxClick(event) {
      if (event.target.closest('[data-modal-cancel]')) { closeModal(false); return; }
      if (event.target.closest('[data-codes-return]')) {
        modalTitle.textContent = 'Новые резервные коды';
        modalBody.innerHTML = '<div><p class="csp-dialog-warning">Сохраните эти коды сейчас. После закрытия окна они больше не будут доступны.</p>' +
          '<div class="csp-code-list">' + (state.recoveryCodes || []).map(function (code) { return '<code>' + escapeHtml(code) + '</code>'; }).join('') + '</div>' +
          '<div class="csp-modal-actions"><button class="csp-button csp-button-outline" type="button" data-copy-codes>Скопировать коды</button><button class="csp-button csp-button-primary" type="button" data-codes-acknowledge>Я сохранил коды</button></div><p class="csp-modal-error" data-modal-error role="status"></p></div>';
        modalBody.querySelector('[data-copy-codes]')?.focus();
      } else if (event.target.closest('[data-codes-close-confirm]') || event.target.closest('[data-codes-acknowledge]')) {
        closeModal(true);
        setNotice('Новый набор резервных кодов больше не отображается.', false);
      } else if (event.target.closest('[data-copy-codes]')) {
        const codes = state.recoveryCodes;
        if (!Array.isArray(codes) || !codes.length) return;
        if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
          navigator.clipboard.writeText(codes.join('\n')).then(function () {
            showModalError('Коды скопированы в буфер обмена. Сохраните их в надёжном месте.');
          }).catch(function () {
            showModalError('Не удалось скопировать коды. Вы можете выделить их вручную.');
          });
        } else showModalError('Буфер обмена недоступен. Вы можете выделить коды вручную.');
      }
    }

    function onKeydown(event) {
      if (event.key === 'Escape' && hasProfileChanges() && !modal.open) {
        if (!confirmDiscard()) event.preventDefault();
      }
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        const current = event.target.closest('[role="tab"]');
        if (!current || !page.contains(current)) return;
        event.preventDefault();
        const tabs = Array.from(page.querySelectorAll('[role="tab"]'));
        const index = tabs.indexOf(current);
        const next = tabs[(index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length];
        next.focus();
        navigateTab(next.getAttribute('data-tab'));
      }
    }

    page.addEventListener('click', onPageClick);
    page.addEventListener('input', onPageInput);
    page.addEventListener('change', onPageChange);
    page.addEventListener('submit', onPageSubmit);
    page.addEventListener('click', onPageAuxClick, true);
    page.addEventListener('keydown', onKeydown);

    const initialTab = (function () {
      try {
        const query = new URLSearchParams(window.location.search);
        const value = query.get('tab');
        return value === 'security' || value === 'sessions' ? value : 'personal';
      } catch (_) { return 'personal'; }
    }());
    state.activeTab = initialTab;
    updateTabState();
    renderCurrentTab();
    void loadProfile();
    if (initialTab === 'security') void loadSecurity();
    if (initialTab === 'sessions') void loadSessions();
    if (initialTab === 'personal') void loadSecurity();

    window.CreditShieldProfileNavigationGuard = function (target) {
      if (!hasProfileChanges()) return true;
      return window.confirm('Есть несохранённые изменения профиля. Перейти на «' + (target === '/profile?tab=security' ? 'Безопасность' : 'Мой профиль') + '» без сохранения?');
    };

    return {
      refresh: function () { return Promise.all([loadProfile(), loadSecurity(true), loadSessions(true)]); },
      setTab: navigateTab,
      destroy: function () {
        state.destroyed = true;
        revokePhotoPreview();
        clearEphemeralSecrets();
        if (modal.open && typeof modal.close === 'function') modal.close();
        page.removeEventListener('click', onPageClick);
        page.removeEventListener('input', onPageInput);
        page.removeEventListener('change', onPageChange);
        page.removeEventListener('submit', onPageSubmit);
        page.removeEventListener('click', onPageAuxClick, true);
        page.removeEventListener('keydown', onKeydown);
        if (window.CreditShieldProfileNavigationGuard) delete window.CreditShieldProfileNavigationGuard;
      }
    };
  }

  function mountMenu(root, services) {
    if (!root || typeof root.appendChild !== 'function') throw new TypeError('Для меню профиля нужен DOM-элемент root.');
    services = services && typeof services === 'object' ? services : {};
    root.classList.add('csp-menu-mount');
    root.innerHTML = '<button class="csp-menu-trigger" type="button" data-menu-trigger aria-expanded="false" aria-controls="csp-user-menu-popup">' +
      '<span class="csp-menu-avatar" data-menu-avatar>—</span><span class="csp-menu-identity"><strong data-menu-name>Профиль</strong><small data-menu-role>Сотрудник</small></span>' + icon('chevron', 'csp-menu-chevron') + '</button>' +
      '<div class="csp-menu-popup" id="csp-user-menu-popup" data-menu-popup hidden>' +
      '<button class="csp-menu-item" type="button" data-menu-go="/profile">' + icon('person') + 'Мой профиль</button>' +
      '<button class="csp-menu-item" type="button" data-menu-go="/profile?tab=security">' + icon('shield') + 'Безопасность</button>' +
      '<div class="csp-menu-divider" role="separator"></div>' +
      '<button class="csp-menu-item is-danger" type="button" data-menu-logout>' + icon('logout') + 'Выйти</button></div>' +
      '<dialog class="csp-menu-dialog" data-menu-dialog aria-labelledby="csp-menu-dialog-title"><div class="csp-menu-dialog-inner"><h2 id="csp-menu-dialog-title">Выйти из кабинета?</h2>' +
      '<p>Текущая сессия завершится. Другие устройства останутся активными.</p><p class="csp-modal-error" data-menu-error role="alert"></p>' +
      '<div class="csp-menu-dialog-actions"><button class="csp-button csp-button-quiet" type="button" data-menu-cancel>Отменить</button><button class="csp-button csp-button-danger" type="button" data-menu-confirm-logout>Выйти</button></div></div></dialog>';
    const trigger = root.querySelector('[data-menu-trigger]');
    const popup = root.querySelector('[data-menu-popup]');
    const avatar = root.querySelector('[data-menu-avatar]');
    const name = root.querySelector('[data-menu-name]');
    const role = root.querySelector('[data-menu-role]');
    const dialog = root.querySelector('[data-menu-dialog]');
    let destroyed = false;
    let pending = false;

    function closeMenu(returnFocus) {
      popup.hidden = true;
      trigger.setAttribute('aria-expanded', 'false');
      if (returnFocus) trigger.focus();
    }

    function openMenu() {
      popup.hidden = false;
      trigger.setAttribute('aria-expanded', 'true');
      const first = popup.querySelector('button:not(:disabled)');
      if (first) first.focus();
      const rect = popup.getBoundingClientRect();
      const available = trigger.getBoundingClientRect().top;
      if (rect.height > available - 10) popup.style.maxHeight = Math.max(130, available - 18) + 'px';
      else popup.style.maxHeight = '';
      popup.style.overflowY = 'auto';
    }

    function applyMenuProfile(profile) {
      if (destroyed) return;
      const p = normalizeProfile(profile);
      name.textContent = [p.firstName, p.lastName].filter(Boolean).join(' ') || 'Сотрудник';
      role.textContent = p.role || p.organizationName || 'Сотрудник';
      avatar.textContent = initials(p.firstName, p.lastName);
      if (p.avatarUrl) {
        const image = document.createElement('img');
        image.alt = '';
        image.src = p.avatarUrl;
        avatar.replaceChildren(image);
      }
    }

    function onProfileUpdated(event) {
      if (event && event.detail) applyMenuProfile(event.detail);
    }

    async function loadMenuProfile() {
      try {
        const response = await callService(services, 'profile', 'getCurrent');
        if (destroyed) return;
        applyMenuProfile(unwrap(response));
      } catch (error) {
        notifySessionExpired(error, services);
        if (destroyed) return;
        name.textContent = 'Профиль недоступен';
        role.textContent = 'Сервис не подключён';
        avatar.textContent = '—';
      }
    }

    function requestNavigation(path) {
      closeMenu(false);
      const guard = window.CreditShieldProfileNavigationGuard;
      if (typeof guard === 'function' && guard(path) === false) return;
      const navigation = services.navigation && services.navigation.navigate;
      if (typeof navigation === 'function') navigation.call(services.navigation, path);
      else if (typeof services.navigate === 'function') services.navigate(path);
      else window.location.assign(path);
    }

    dialog.addEventListener('close', function () {
      if (!destroyed && typeof trigger.focus === 'function') trigger.focus();
    });

    function showLogoutDialog() {
      closeMenu(false);
      const logout = services.auth && services.auth.logout;
      const clearData = services.auth && services.auth.clearCabinetData;
      if (typeof logout !== 'function' || typeof clearData !== 'function') {
        dialog.querySelector('[data-menu-error]').textContent = 'Выход недоступен: серверная операция или очистка данных кабинета не подключена.';
      } else {
        dialog.querySelector('[data-menu-error]').textContent = '';
      }
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
      dialog.querySelector('[data-menu-cancel]').focus();
    }

    async function performLogout() {
      if (pending) return;
      const auth = services.auth || {};
      if (typeof auth.logout !== 'function' || typeof auth.clearCabinetData !== 'function') {
        dialog.querySelector('[data-menu-error]').textContent = 'Операции выхода и очистки данных кабинета должны быть подключены сервером.';
        return;
      }
      pending = true;
      const button = dialog.querySelector('[data-menu-confirm-logout]');
      button.disabled = true;
      try {
        assertServiceSuccess(await auth.logout.call(auth), 'Сервер не подтвердил завершение текущей сессии.');
        if (destroyed) return;
        assertServiceSuccess(await auth.clearCabinetData.call(auth), 'Не удалось очистить данные кабинета.');
        if (destroyed) return;
        if (typeof dialog.close === 'function') dialog.close();
        const navigate = services.navigation && services.navigation.navigate;
        if (typeof navigate === 'function') navigate.call(services.navigation, '/login', { replace: true });
        else if (typeof services.navigate === 'function') services.navigate('/login', { replace: true });
        else window.location.assign('/login');
      } catch (error) {
        dialog.querySelector('[data-menu-error]').textContent = readableError(error, 'Не удалось завершить текущую сессию или очистить данные кабинета. Повторите попытку.');
      } finally {
        pending = false;
        if (button.isConnected) button.disabled = false;
      }
    }

    function onClick(event) {
      if (event.target.closest('[data-menu-trigger]')) {
        if (popup.hidden) openMenu(); else closeMenu(false);
        return;
      }
      const route = event.target.closest('[data-menu-go]');
      if (route) { requestNavigation(route.getAttribute('data-menu-go')); return; }
      if (event.target.closest('[data-menu-logout]')) { showLogoutDialog(); return; }
      if (event.target.closest('[data-menu-cancel]')) { if (typeof dialog.close === 'function') dialog.close(); trigger.focus(); return; }
      if (event.target.closest('[data-menu-confirm-logout]')) void performLogout();
    }

    function onDocumentClick(event) {
      if (!root.contains(event.target) && !popup.hidden) closeMenu(false);
    }

    function onDocumentKeydown(event) {
      if (event.key === 'Escape' && !popup.hidden) {
        event.preventDefault();
        closeMenu(true);
      }
      if (event.key === 'Tab' && !popup.hidden) {
        const items = Array.from(popup.querySelectorAll('button:not(:disabled)'));
        if (!items.length) return;
        if (event.shiftKey && document.activeElement === items[0]) { event.preventDefault(); trigger.focus(); }
      }
    }

    root.addEventListener('click', onClick);
    window.addEventListener('creditshield:profile-updated', onProfileUpdated);
    document.addEventListener('click', onDocumentClick);
    document.addEventListener('keydown', onDocumentKeydown);
    void loadMenuProfile();

    return {
      refresh: loadMenuProfile,
      close: function () { closeMenu(false); },
      destroy: function () {
        destroyed = true;
        root.removeEventListener('click', onClick);
        window.removeEventListener('creditshield:profile-updated', onProfileUpdated);
        document.removeEventListener('click', onDocumentClick);
        document.removeEventListener('keydown', onDocumentKeydown);
        if (dialog.open && typeof dialog.close === 'function') dialog.close();
        root.replaceChildren();
      }
    };
  }

  window.CreditShieldPages = window.CreditShieldPages || {};
  window.CreditShieldPages.profile = { mount: mount, mountMenu: mountMenu };
}(window, document));
