(function registerSystemPages(window, document) {
  'use strict';

  const ROOT_CLASS = 'cs-page--system';
  const instances = new WeakMap();
  const scriptUrl = document.currentScript && document.currentScript.src;
  const MODULE_BASE = scriptUrl ? new URL('.', scriptUrl).href : '/agent-deliverables/14-system-pages/';
  const ASSET_BASE = new URL('assets/', MODULE_BASE).href;

  // User-facing copy is kept in sync with example/states.js.
  const STATES = Object.freeze({
    '403': Object.freeze(['Доступ запрещён', 'Эта страница вам недоступна.', 'Вернуться к обзору', '/dashboard']),
    '404': Object.freeze(['Страница не найдена', 'Проверьте адрес или вернитесь на главную.', 'На главную', '/']),
    '500': Object.freeze(['Ошибка сервера', 'Не удалось загрузить страницу.', 'Повторить попытку', 'retry']),
    '503': Object.freeze(['Технические работы', 'Сервис временно недоступен.', 'Проверить статус', 'status']),
    offline: Object.freeze(['Нет подключения', 'Проверьте интернет-соединение.', 'Проверить снова', 'check']),
    expired: Object.freeze(['Сессия истекла', 'Войдите снова, чтобы продолжить.', 'Войти', '/login']),
    suspended: Object.freeze(['Обслуживание приостановлено', 'Уточните причину в поддержке CreditShield.', 'Связаться с поддержкой', '/support']),
    permissions: Object.freeze(['Недостаточно прав', 'Обратитесь к администратору организации.', 'Вернуться назад', 'back'])
  });

  const SESSION_CODES = new Set(['SESSION_EXPIRED', 'AUTH_SESSION_EXPIRED', 'TOKEN_EXPIRED', 'AUTH_REQUIRED']);
  const SUSPENDED_CODES = new Set(['ORG_SUSPENDED', 'ORGANIZATION_SUSPENDED', 'TENANT_SUSPENDED', 'ACCOUNT_SUSPENDED']);
  const PERMISSION_CODES = new Set(['INSUFFICIENT_PERMISSION', 'PERMISSION_DENIED', 'ROLE_FORBIDDEN', 'SCOPE_FORBIDDEN']);
  const OFFLINE_CODES = new Set(['OFFLINE', 'NETWORK_DISCONNECTED']);

  const MARKUP = `
    <header class="cs-system__header">
      <a class="cs-system__brand" href="/" aria-label="CreditShield — главная">
        <img src="${ASSET_BASE}logo.svg" alt="CreditShield" width="279" height="52">
      </a>
    </header>
    <main class="cs-system__main" aria-labelledby="cs-system-heading">
      <section class="cs-system__content">
        <span class="cs-system__badge" data-system-badge hidden></span>
        <img class="cs-system__art" data-system-art alt="" width="340" height="232">
        <h1 class="cs-system__heading" id="cs-system-heading" data-system-heading tabindex="-1"></h1>
        <p class="cs-system__description" data-system-description></p>
        <p class="cs-system__detail" data-system-detail hidden></p>
        <button class="cs-system__action" data-system-action type="button"></button>
        <p class="cs-system__status" data-system-status role="status" aria-live="polite" aria-atomic="true"></p>
      </section>
    </main>
  `;

  function isPlainObject(value) {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
  }

  function normalizedCode(error) {
    if (!isPlainObject(error)) return '';
    const value = typeof error.code === 'string' ? error.code : error.errorCode;
    return typeof value === 'string' ? value.trim().toUpperCase() : '';
  }

  function getHttpStatus(error, context) {
    const candidates = [
      isPlainObject(error) ? error.status : null,
      isPlainObject(error) ? error.statusCode : null,
      isPlainObject(error) && isPlainObject(error.response) ? error.response.status : null,
      isPlainObject(context) ? context.statusCode : null
    ];
    for (const candidate of candidates) {
      if (candidate === null || candidate === undefined || candidate === '') continue;
      const status = Number(candidate);
      if (Number.isInteger(status) && status >= 0 && status <= 599) return status;
    }
    return 0;
  }

  function isSuspensionConfirmed(error, context) {
    const orgStatus = isPlainObject(context) ? context.organizationStatus : null;
    return (isPlainObject(error) && (error.confirmed === true || error.organizationStatusConfirmed === true))
      || (isPlainObject(context) && context.suspensionConfirmed === true)
      || (isPlainObject(orgStatus) && orgStatus.confirmed === true
        && (orgStatus.status === 'suspended' || orgStatus.state === 'suspended'));
  }

  /**
   * Maps only explicit, typed failures. Generic timeouts and fetch TypeErrors
   * never imply offline status; the caller must provide an offline signal.
   */
  function selectStateForError(error, context) {
    const details = isPlainObject(context) ? context : {};
    const code = normalizedCode(error);
    const status = getHttpStatus(error, details);

    if (SUSPENDED_CODES.has(code) && isSuspensionConfirmed(error, details)) return 'suspended';
    if (isSuspensionConfirmed(null, details)) return 'suspended';
    if (SESSION_CODES.has(code) || status === 401) return 'expired';
    if (PERMISSION_CODES.has(code)) return 'permissions';
    if (details.accessScope === 'action' || details.accessScope === 'section'
      || (isPlainObject(error) && (error.permissionScope || error.deniedAction))) return 'permissions';
    if (OFFLINE_CODES.has(code)
      || (isPlainObject(error) && error.networkConfirmed === true)
      || (details.networkState === 'offline' && details.networkConfirmed === true)
      || (status === 0 && details.networkState === 'offline' && window.navigator && window.navigator.onLine === false)) {
      return 'offline';
    }
    if (status === 403) return '403';
    if (status === 404) return '404';
    if ([502, 503, 504].includes(status)) return '503';
    if (status >= 500 || status === 408
      || (isPlainObject(error) && /^(TimeoutError|AbortError|TypeError)$/.test(error.name || ''))) return '500';
    // Unknown request failures must not be mislabeled as a missing route or as offline.
    return '500';
  }

  function resolveState(value) {
    return Object.prototype.hasOwnProperty.call(STATES, value) ? value : '404';
  }

  function safeInternalPath(value, allowSystemRoutes) {
    if (typeof value !== 'string' || !value || value.length > 1800) return '';
    if (!value.startsWith('/') || value.startsWith('//') || value.includes('\\') || /[\u0000-\u001f]/.test(value)) return '';
    try {
      const parsed = new URL(value, window.location.origin);
      if (parsed.origin !== window.location.origin || parsed.username || parsed.password) return '';
      if (!allowSystemRoutes && (parsed.pathname === '/login' || parsed.pathname === '/forgot-password' || parsed.pathname === '/privacy')) return '';
      return parsed.pathname + parsed.search + parsed.hash;
    } catch {
      return '';
    }
  }

  function supportHref(value) {
    if (typeof value !== 'string' || !value.trim() || value.length > 1200) return '';
    try {
      const parsed = new URL(value, window.location.origin);
      if (parsed.protocol === 'https:' || parsed.protocol === 'mailto:' || parsed.protocol === 'tel:') return parsed.href;
      const isSupportRoute = parsed.pathname === '/support' || parsed.pathname.startsWith('/support/');
      if (parsed.origin === window.location.origin && parsed.protocol === window.location.protocol
        && !isSupportRoute && parsed.pathname !== window.location.pathname) {
        return parsed.pathname + parsed.search + parsed.hash;
      }
    } catch {
      return '';
    }
    return '';
  }

  function allowedResult(value) {
    return value === true || (isPlainObject(value) && value.allowed === true);
  }

  function successResult(value, key) {
    return value === true || (isPlainObject(value) && value[key] === true);
  }

  function formatRecoveryTime(maintenance) {
    if (!isPlainObject(maintenance) || maintenance.confirmed !== true) return '';
    const raw = maintenance.expectedRecoveryAt;
    const timeZone = maintenance.timeZone;
    if (typeof raw !== 'string' || !/[zZ]|[+-]\d{2}:\d{2}$/.test(raw)
      || typeof timeZone !== 'string' || !timeZone.trim()) return '';
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) return '';
    try {
      const dateText = new Intl.DateTimeFormat('ru-RU', {
        dateStyle: 'long',
        timeZone
      }).format(date);
      const timeText = new Intl.DateTimeFormat('ru-RU', {
        hour: '2-digit',
        minute: '2-digit',
        timeZone,
        timeZoneName: 'short'
      }).format(date);
      return `Ожидаемое восстановление: ${dateText}, ${timeText} (${timeZone}).`;
    } catch {
      return '';
    }
  }

  function mount(root, services, options) {
    if (typeof root === 'string') root = document.querySelector(root);
    if (!root || typeof root.replaceChildren !== 'function') {
      throw new TypeError('CreditShield system pages require a DOM root element.');
    }

    const existing = instances.get(root);
    if (existing) existing();

    const serviceSet = isPlainObject(services) ? services : {};
    const settings = isPlainObject(options) ? options : {};
    const context = isPlainObject(settings.context) ? settings.context : {};
    const requestedState = resolveState(settings.state || context.state || '404');
    // A suspended screen is shown only when the server/adapter explicitly confirms it.
    const initialState = requestedState === 'suspended' && !isSuspensionConfirmed(null, context)
      ? '500'
      : requestedState;
    const inlinePresentation = context.presentation === 'inline'
      || (!context.presentation && ['section', 'action'].includes(context.accessScope));

    root.classList.add(ROOT_CLASS);
    root.classList.toggle('cs-page--system--inline', inlinePresentation);
    root.innerHTML = MARKUP;

    // Keep keyboard and screen-reader navigation inside this full-screen state.
    // The host router can render the page over either its public or cabinet shell.
    const inertRecords = [];
    if (!inlinePresentation && !root.closest('.cs-system-preview')) {
      let branch = root;
      while (branch && branch.parentElement) {
        const parent = branch.parentElement;
        Array.from(parent.children).forEach((sibling) => {
          if (sibling === branch || sibling.contains(root)) return;
          inertRecords.push({ element: sibling, wasInert: sibling.inert === true });
          sibling.inert = true;
        });
        if (parent === document.body) break;
        branch = parent;
      }
    }

    const $ = (selector) => root.querySelector(selector);
    const elements = {
      badge: $('[data-system-badge]'),
      art: $('[data-system-art]'),
      heading: $('[data-system-heading]'),
      description: $('[data-system-description]'),
      detail: $('[data-system-detail]'),
      action: $('[data-system-action]'),
      status: $('[data-system-status]')
    };

    let active = true;
    let busy = false;
    let currentState = initialState;
    let statusCheckRunning = false;

    function setStatus(message) {
      if (!active) return;
      elements.status.textContent = message || '';
    }

    function setDetail(message) {
      elements.detail.textContent = message || '';
      elements.detail.hidden = !message;
    }

    function setPageTitle(title) {
      document.title = `${title} · CreditShield`;
    }

    function setBusy(value) {
      busy = Boolean(value);
      elements.action.disabled = busy;
      elements.action.setAttribute('aria-busy', String(busy));
    }

    function render503Maintenance(maintenance) {
      const confirmed = isPlainObject(maintenance) && maintenance.confirmed === true;
      const title = confirmed ? STATES['503'][0] : 'Сервис временно недоступен';
      elements.heading.textContent = title;
      setPageTitle(title);
      const recoveryTime = confirmed ? formatRecoveryTime(maintenance) : '';
      setDetail(recoveryTime);
    }

    function render(nextState) {
      currentState = resolveState(nextState);
      const [copyTitle, description, actionLabel] = STATES[currentState];
      const title = currentState === '503' ? 'Сервис временно недоступен' : copyTitle;
      elements.badge.hidden = !/^\d{3}$/.test(currentState);
      elements.badge.textContent = /^\d{3}$/.test(currentState) ? `Ошибка ${currentState}` : '';
      elements.art.src = `${ASSET_BASE}${encodeURIComponent(currentState)}.png`;
      elements.art.onerror = () => { elements.art.hidden = true; };
      elements.art.onload = () => { elements.art.hidden = false; };
      elements.heading.textContent = title;
      elements.description.textContent = description;
      elements.action.textContent = actionLabel;
      setDetail('');
      setStatus('');
      setPageTitle(title);

      if (currentState === '500') {
        const supportId = typeof context.supportErrorId === 'string'
          && /^[A-Za-z0-9][A-Za-z0-9._:-]{2,63}$/.test(context.supportErrorId)
          ? context.supportErrorId
          : '';
        if (supportId) setDetail(`ID ошибки для поддержки: ${supportId}`);
      }

      if (currentState === '503') {
        const initialStatus = isPlainObject(context.serviceStatus) ? context.serviceStatus : {};
        render503Maintenance(initialStatus.maintenance);
      }
    }

    async function routeAllowed(path) {
      const checker = (serviceSet.permissions && serviceSet.permissions.canAccess)
        || (serviceSet.navigation && serviceSet.navigation.canAccess)
        || serviceSet.canAccessRoute;
      if (typeof checker === 'function') {
        try { return allowedResult(await checker(path)); } catch { return false; }
      }
      if (Array.isArray(context.allowedInternalRoutes) && context.allowedInternalRoutes.includes(path)) return true;
      if (path === '/dashboard' && context.overviewAllowed === true) return true;
      if (path === (context.previousAccessiblePath || context.previousPath) && context.previousPathAllowed === true) return true;
      if (path === context.returnTo && context.returnPathAllowed === true) return true;
      return false;
    }

    async function navigate(path, replace) {
      const safePath = safeInternalPath(path, true);
      if (!safePath) return false;
      const navigation = isPlainObject(serviceSet.navigation) ? serviceSet.navigation : {};
      const go = typeof navigation.navigate === 'function'
        ? navigation.navigate
        : (typeof serviceSet.navigate === 'function' ? serviceSet.navigate : null);
      try {
        if (go) return (await go(safePath, { replace: replace !== false })) !== false;
        if (replace !== false) window.location.replace(safePath);
        else window.location.assign(safePath);
        return true;
      } catch {
        setStatus('Не удалось выполнить переход. Откройте нужный раздел через доступную навигацию.');
        return false;
      }
    }

    async function overviewOrHome() {
      if (await routeAllowed('/dashboard') && window.location.pathname !== '/dashboard') {
        return navigate('/dashboard', true);
      }
      return navigate('/', true);
    }

    async function previousOrOverview() {
      const navigation = isPlainObject(serviceSet.navigation) ? serviceSet.navigation : {};
      let previous = safeInternalPath(context.previousAccessiblePath || context.previousPath || '');
      if (!previous && typeof navigation.getPreviousPath === 'function') {
        try { previous = safeInternalPath(await navigation.getPreviousPath()); } catch { previous = ''; }
      }
      if (previous && previous !== window.location.pathname && await routeAllowed(previous)) {
        return navigate(previous, true);
      }
      if (await routeAllowed('/dashboard') && window.location.pathname !== '/dashboard') {
        return navigate('/dashboard', true);
      }
      return navigate('/', true);
    }

    function getRetryRead() {
      if (isPlainObject(serviceSet.read) && typeof serviceSet.read.retry === 'function') {
        return serviceSet.read.retry.bind(serviceSet.read);
      }
      if (typeof serviceSet.retryRead === 'function') return serviceSet.retryRead;
      return null;
    }

    async function retryRead() {
      const retry = getRetryRead();
      if (!retry) {
        setStatus('Безопасный повтор чтения не подключён. Изменения и отправки автоматически не повторяются.');
        return false;
      }
      setBusy(true);
      try {
        const result = await retry({ purpose: 'system-page-read-retry' });
        if (result === undefined || result === null || result === false
          || (isPlainObject(result) && result.ok === false)) {
          setStatus('Не удалось повторить чтение. Попробуйте позже.');
          return false;
        }
        setStatus('Повтор чтения выполнен.');
        return true;
      } catch {
        setStatus('Не удалось повторить чтение. Попробуйте позже.');
        return false;
      } finally {
        if (active) setBusy(false);
      }
    }

    async function checkServiceStatus(purpose) {
      const statusService = isPlainObject(serviceSet.status) ? serviceSet.status : {};
      const connectivityService = isPlainObject(serviceSet.connectivity) ? serviceSet.connectivity : {};
      const checker = typeof statusService.check === 'function'
        ? statusService.check.bind(statusService)
        : (typeof connectivityService.checkService === 'function'
          ? connectivityService.checkService.bind(connectivityService)
          : null);
      if (!checker) return { configured: false };
      if (statusCheckRunning) return { configured: true, pending: true };

      statusCheckRunning = true;
      try {
        const result = await checker({ purpose });
        return isPlainObject(result) ? { configured: true, ...result } : { configured: true, available: false };
      } catch {
        return { configured: true, available: false };
      } finally {
        statusCheckRunning = false;
      }
    }

    function statusMaintenance(result) {
      return isPlainObject(result) && isPlainObject(result.maintenance)
        && result.maintenance.confirmed === true
        ? result.maintenance
        : null;
    }

    function serviceAvailable(result) {
      return isPlainObject(result) && (result.available === true || result.serviceAvailable === true);
    }

    async function check503() {
      if (busy) return;
      setBusy(true);
      setStatus('Проверяем подтверждённый статус сервиса…');
      try {
        const result = await checkServiceStatus('service-status');
        if (!active) return;
        if (!result.configured) {
          setStatus('Проверка статуса не подключена. Технические работы не подтверждены.');
        } else if (result.pending) {
          setStatus('Проверка статуса уже выполняется.');
        } else if (serviceAvailable(result)) {
          render503Maintenance(null);
          setStatus('Сервис отвечает. Можно безопасно вернуться к чтению страницы.');
        } else {
          const maintenance = statusMaintenance(result);
          render503Maintenance(maintenance);
          setStatus(maintenance
            ? 'Сервис подтвердил технические работы.'
            : 'Сервис пока недоступен. Причина и время восстановления не подтверждены.');
        }
      } finally {
        if (active) setBusy(false);
      }
    }

    async function checkOffline(autoTriggered) {
      if (!active || statusCheckRunning || busy) return;
      if (window.navigator && window.navigator.onLine === false) {
        setStatus('Браузер сообщает, что сеть недоступна. Проверка API пока не выполнялась.');
        return;
      }
      setBusy(true);
      setStatus(autoTriggered
        ? 'Сеть восстановлена по данным браузера. Проверяем доступность сервиса…'
        : 'Проверяем сеть и доступность сервиса…');
      try {
        const result = await checkServiceStatus('offline-recovery');
        if (!active) return;
        if (!result.configured) {
          setStatus('Браузер сообщает о подключении. Доступность API не проверена.');
          return;
        }
        if (result.pending) {
          setStatus('Проверка доступности сервиса уже выполняется.');
          return;
        }
        if (serviceAvailable(result)) {
          if (!autoTriggered) {
            const retry = getRetryRead();
            if (retry) {
              setStatus('Доступность сервиса подтверждена. Повторяем только безопасное чтение…');
              try {
                const retryResult = await retry({ purpose: 'offline-recovery-read-retry' });
                setStatus(retryResult === undefined || retryResult === null || retryResult === false
                  || (isPlainObject(retryResult) && retryResult.ok === false)
                  ? 'Сервис доступен, но повтор чтения не выполнен. Попробуйте позже.'
                  : 'Сервис доступен. Чтение успешно повторено.');
              } catch {
                setStatus('Сервис доступен, но повтор чтения не выполнен. Попробуйте позже.');
              }
            } else {
              setStatus('Доступность сервиса подтверждена. Безопасный повтор чтения не подключён.');
            }
          } else {
            setStatus('Доступность сервиса подтверждена. Повторять чтение автоматически не требуется.');
          }
        } else {
          const maintenance = statusMaintenance(result);
          setStatus(maintenance
            ? 'Сеть доступна, но сервис подтвердил технические работы.'
            : 'Сеть доступна, но ответ сервиса пока не подтверждён.');
        }
      } finally {
        if (active) setBusy(false);
      }
    }

    async function rememberAllowedReturnPath() {
      const candidate = safeInternalPath(context.returnTo || context.requestedPath || window.location.pathname);
      if (!candidate || candidate === '/') return;
      if (!await routeAllowed(candidate)) return;
      const auth = isPlainObject(serviceSet.auth) ? serviceSet.auth : {};
      const remember = typeof auth.setPostLoginReturnPath === 'function'
        ? auth.setPostLoginReturnPath
        : (typeof auth.rememberReturnPath === 'function' ? auth.rememberReturnPath : null);
      if (!remember) return;
      try { await remember.call(auth, candidate, { recheckAuthorizationAfterLogin: true }); } catch { /* No return path is safer than an unchecked one. */ }
    }

    async function expireSession() {
      if (busy) return;
      const session = isPlainObject(serviceSet.session) ? serviceSet.session : {};
      const auth = isPlainObject(serviceSet.auth) ? serviceSet.auth : {};
      const clearPrivateData = typeof session.clearPrivateData === 'function'
        ? session.clearPrivateData.bind(session)
        : (typeof auth.clearPrivateData === 'function'
          ? auth.clearPrivateData.bind(auth)
          : (typeof serviceSet.clearPrivateData === 'function' ? serviceSet.clearPrivateData : null));
      if (!clearPrivateData) {
        setStatus('Безопасная очистка закрытых данных не подключена. Переход ко входу не выполнен.');
        return;
      }

      setBusy(true);
      setStatus('Безопасно завершаем истёкшую сессию…');
      try {
        const result = await clearPrivateData({ reason: 'SESSION_EXPIRED' });
        if (!successResult(result, 'cleared')) {
          setStatus('Не удалось подтвердить очистку закрытых данных. Переход ко входу не выполнен.');
          return;
        }
        await rememberAllowedReturnPath();
        await navigate('/login', true);
      } catch {
        setStatus('Не удалось безопасно завершить сессию. Обратитесь к администратору.');
      } finally {
        if (active) setBusy(false);
      }
    }

    async function openSupport() {
      if (busy) return;
      const support = isPlainObject(serviceSet.support) ? serviceSet.support : {};
      const opener = typeof support.open === 'function' ? support.open : serviceSet.openSupport;
      setBusy(true);
      try {
        if (typeof opener === 'function') {
          const result = await opener.call(support, { reason: 'organization_suspended' });
          if (typeof result === 'string') {
            const href = supportHref(result);
            if (href) window.location.assign(href);
            else setStatus('Канал поддержки не вернул допустимый адрес.');
          } else if (isPlainObject(result) && typeof result.href === 'string') {
            const href = supportHref(result.href);
            if (href) window.location.assign(href);
            else setStatus('Канал поддержки не вернул допустимый адрес.');
          } else if (result === false || (isPlainObject(result) && result.opened === false)) {
            setStatus('Не удалось открыть канал поддержки. Попробуйте обратиться к поддержке другим доступным способом.');
          } else if (result === true || (isPlainObject(result) && result.opened === true)) {
            setStatus('Запрос канала поддержки передан.');
          } else {
            setStatus('Не удалось подтвердить открытие канала поддержки. Перенаправление не выполнялось.');
          }
          return;
        }
        const href = supportHref(context.supportUrl || support.href || '');
        if (href) {
          window.location.assign(href);
          return;
        }
        setStatus('Канал поддержки ещё не подключён. Перенаправление не выполнялось.');
      } catch {
        setStatus('Канал поддержки временно недоступен. Перенаправление не выполнялось.');
      } finally {
        if (active) setBusy(false);
      }
    }

    async function handleAction() {
      if (busy || !active) return;
      switch (currentState) {
        case '403':
          await overviewOrHome();
          break;
        case '404':
          await navigate('/', true);
          break;
        case '500':
          await retryRead();
          break;
        case '503':
          await check503();
          break;
        case 'offline':
          await checkOffline(false);
          break;
        case 'expired':
          await expireSession();
          break;
        case 'suspended':
          await openSupport();
          break;
        case 'permissions':
          await previousOrOverview();
          break;
        default:
          await navigate('/', true);
      }
    }

    function handleOnline() {
      if (currentState === 'offline') void checkOffline(true);
    }

    function handleOffline() {
      if (currentState === 'offline') {
        setStatus('Соединение потеряно. Проверьте сеть и повторите проверку после восстановления.');
      }
    }

    elements.action.addEventListener('click', handleAction);
    if (initialState === 'offline') {
      window.addEventListener('online', handleOnline);
      window.addEventListener('offline', handleOffline);
    }

    render(initialState);
    if (initialState === 'suspended') {
      // Do not probe a protected route or redirect to /support on mount.
      setStatus('Доступ к кабинету ограничен подтверждённым статусом организации.');
    }
    if (initialState === 'expired') {
      // Private-data cleanup and navigation occur only after the user activates the sign-in action.
      setStatus('Для безопасного продолжения требуется завершить истёкшую сессию.');
    }
    if (initialState === 'permissions') {
      setStatus('Ограничение относится к текущему разделу или действию; остальные разделы кабинета не затрагиваются.');
    }
    if (initialState === '403') {
      setStatus('Переход выполняется только в раздел, доступность которого подтверждена приложением.');
    }
    if (initialState === '500') {
      setStatus('Повторяется только явно подключённая операция чтения. Отправки и изменения не повторяются.');
    }
    if (initialState === '503') {
      const initialMaintenance = isPlainObject(context.serviceStatus) ? context.serviceStatus.maintenance : null;
      if (initialMaintenance && initialMaintenance.confirmed === true) {
        setStatus('Недоступность и режим технических работ подтверждены сервисом.');
      }
    }

    if (typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(() => { if (active) elements.heading.focus({ preventScroll: true }); });
    } else {
      elements.heading.focus();
    }

    function unmount() {
      if (!active) return;
      active = false;
      elements.action.removeEventListener('click', handleAction);
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
      inertRecords.forEach(({ element, wasInert }) => {
        if (element.isConnected) element.inert = wasInert;
      });
      instances.delete(root);
      root.replaceChildren();
      root.classList.remove(ROOT_CLASS);
      root.classList.remove('cs-page--system--inline');
    }

    instances.set(root, unmount);
    return unmount;
  }

  window.CreditShieldPages = window.CreditShieldPages || {};
  window.CreditShieldPages.system = Object.freeze({
    mount,
    resolveState,
    selectStateForError,
    states: STATES
  });
})(window, document);
