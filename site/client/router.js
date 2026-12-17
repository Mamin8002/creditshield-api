(function installCreditShieldRouter(window, document) {
  'use strict';

  const homePage = document.getElementById('home-page');
  const standalonePage = document.getElementById('standalone-page');
  const cabinetApp = document.getElementById('cabinet-app');
  const routeContent = document.getElementById('cs-route-content');
  const menuButton = document.getElementById('cs-mobile-menu');
  const backdrop = document.getElementById('cs-sidebar-backdrop');
  const notificationDesktop = document.getElementById('cs-notifications-desktop');
  const notificationMobile = document.getElementById('cs-notifications-mobile');
  const profileMenuHost = document.getElementById('cs-profile-menu-host');

  let activeCleanup = null;
  let renderGeneration = 0;
  let globalMenu = null;
  let globalDesktopBell = null;
  let globalMobileBell = null;
  let globalComponentsMounted = false;
  const emptyNotificationsApi = {};

  // Retry transient tunnel failures for page fragments (GET only).
  async function fetchPageWithRetry(url, init = {}, attempts = 8) {
    let lastError = null;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      try {
        const response = await fetch(url, init);
        if (![502, 503, 504].includes(response.status) || attempt === attempts - 1) {
          return response;
        }
      } catch (error) {
        if (attempt === attempts - 1) throw error;
        lastError = error;
      }
      await new Promise((resolve) => setTimeout(resolve, Math.min(250 * (2 ** attempt), 2000)));
    }
    if (lastError) throw lastError;
    throw new Error('Временная ошибка сети.');
  }

  const routeTitles = {
    '/': 'CreditShield — объясняйте отказ в кредите простым языком',
    '/login': 'Вход в кабинет · CreditShield',
    '/forgot-password': 'Восстановление пароля · CreditShield',
    '/dashboard': 'Обзор организации · CreditShield',
    '/requests': 'История запросов · CreditShield',
    '/api-keys': 'API-ключи · CreditShield',
    '/docs': 'Документация API · CreditShield',
    '/admin': 'Администрирование · CreditShield',
    '/billing': 'Тариф и платежи · CreditShield',
    '/settings': 'Настройки организации · CreditShield',
    '/profile': 'Мой профиль · CreditShield',
    '/notifications': 'Центр уведомлений · CreditShield',
    '/support': 'Техническая поддержка · CreditShield'
  };

  function canonicalize(url) {
    const next = new URL(url, window.location.origin);
    if (next.origin !== window.location.origin) return null;
    if (next.pathname === '/history') next.pathname = '/requests';
    else if (next.pathname.startsWith('/history/')) next.pathname = next.pathname.replace(/^\/history\//, '/requests/');
    if (next.pathname.length > 1) next.pathname = next.pathname.replace(/\/+$/, '');
    return next;
  }

  function validIsoDate(value) {
    if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const date = new Date(value + 'T00:00:00.000Z');
    return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (char) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[char]);
  }

  function setTitle(path) {
    if (routeTitles[path]) document.title = routeTitles[path];
    else if (path.startsWith('/requests/')) document.title = 'Детали запроса · CreditShield';
    else if (path.startsWith('/support/')) document.title = path === '/support/new' ? 'Новое обращение · CreditShield' : 'Обращение в поддержку · CreditShield';
    else if (path.startsWith('/_system/')) document.title = 'Состояние сервиса · CreditShield';
    else document.title = 'CreditShield';
  }

  function closeSidebar(returnFocus = false) {
    cabinetApp.classList.remove('is-nav-open');
    menuButton.setAttribute('aria-expanded', 'false');
    menuButton.setAttribute('aria-label', 'Открыть меню');
    if (returnFocus) menuButton.focus();
  }

  function destroyActive() {
    if (typeof activeCleanup === 'function') {
      try { activeCleanup(); } catch (error) { console.error('CreditShield route cleanup:', error); }
    }
    activeCleanup = null;
  }

  function makeServices() {
    const supplied = window.CreditShieldServices && typeof window.CreditShieldServices === 'object'
      ? window.CreditShieldServices
      : {};
    const services = { ...supplied };
    // Keep session data live while the asynchronous auth bootstrap is resolving.
    for (const property of ['currentUser', 'organization', 'organizationId', 'timeZone', 'timezone', 'permissions']) {
      Object.defineProperty(services, property, {
        configurable: true,
        enumerable: true,
        get() {
          return supplied[property] ?? (property === 'permissions' ? {} : null);
        }
      });
    }
    // Both notification surfaces and all pages share the exact same API object/store.
    services.notifications = supplied.notifications && typeof supplied.notifications === 'object'
      ? supplied.notifications : emptyNotificationsApi;
    const baseNavigation = supplied.navigation && typeof supplied.navigation === 'object' ? supplied.navigation : {};

    services.navigation = {
      ...baseNavigation,
      navigate(path, options) { navigate(path, options); },
      getRequestHistoryContext() {
        const state = window.history.state;
        return state && (state.creditShieldRequestHistory || state.requestHistoryContext) || null;
      },
      returnToHistory(context) {
        const href = context && (context.href || context.url);
        navigate(href || '/requests', { replace: true });
      }
    };
    services.navigate = (path, options) => navigate(path, options);

    services.auth = {
      ...(supplied.auth && typeof supplied.auth === 'object' ? supplied.auth : {}),
      onSessionExpired() {
        if (supplied.currentUser) navigate('/login', { replace: true });
      },
      redirectToLogin() {
        if (supplied.currentUser) navigate('/login', { replace: true });
      }
    };
    services.onAuthenticated = async () => {
      navigate('/dashboard', { replace: true });
    };

    const params = new URLSearchParams(window.location.search);
    const from = params.get('from');
    const to = params.get('to');
    if (validIsoDate(from) && validIsoDate(to) && from <= to) {
      services.initialPeriod = { from, to };
      services.period = { from, to };
    }
    return services;
  }

  function updateNavigation(path) {
    document.querySelectorAll('[data-app-nav]').forEach((link) => {
      const target = link.getAttribute('data-app-nav');
      let current = target === path;
      if (target === '/requests') current = path === '/requests' || path.startsWith('/requests/');
      if (target === '/support') current = path === '/support' || path.startsWith('/support/');
      if (current) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    [notificationDesktop, notificationMobile].forEach((host) => {
      const bell = host && host.querySelector('[data-bell]');
      if (!bell) return;
      if (path === '/notifications') bell.setAttribute('aria-current', 'page');
      else bell.removeAttribute('aria-current');
    });
  }

  function mountGlobalComponents() {
    if (globalComponentsMounted) return;
    globalComponentsMounted = true;
    const services = makeServices();
    if (window.CreditShieldPages && window.CreditShieldPages.profile && profileMenuHost) {
      globalMenu = window.CreditShieldPages.profile.mountMenu(profileMenuHost, services);
    }
    if (window.CreditShieldPages && window.CreditShieldPages.notifications) {
      if (notificationDesktop) globalDesktopBell = window.CreditShieldPages.notifications.mountBell(notificationDesktop, services);
      if (notificationMobile) globalMobileBell = window.CreditShieldPages.notifications.mountBell(notificationMobile, services);
    }
  }

  function showHome(url) {
    homePage.hidden = false;
    standalonePage.hidden = true;
    cabinetApp.hidden = true;
    document.body.classList.remove('cs-cabinet-mode');
    closeSidebar();
    setTitle('/');
    if (url.hash) {
      let id = '';
      try { id = decodeURIComponent(url.hash.slice(1)); } catch (_) { id = url.hash.slice(1); }
      const target = document.getElementById(id);
      if (target) requestAnimationFrame(() => target.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }));
    }
  }

  async function showLogin(services, generation) {
    standalonePage.hidden = false;
    standalonePage.replaceChildren();
    const response = await fetchPageWithRetry('/agent-deliverables/02-login/page.html', { cache: 'no-cache' });
    if (!response.ok) throw new Error('Не удалось загрузить страницу входа.');
    const html = await response.text();
    if (generation !== renderGeneration) return;
    const source = new DOMParser().parseFromString(html, 'text/html');
    const page = source.querySelector('.cs-page--login');
    if (!page) throw new Error('В модуле входа не найдена корневая разметка.');
    page.removeAttribute('data-cs-login-auto-mount');
    standalonePage.appendChild(document.importNode(page, true));
    const unmount = window.CreditShieldPages.login.mount(standalonePage.querySelector('.cs-page--login'), services);
    activeCleanup = typeof unmount === 'function' ? unmount : null;
  }

  function mountRecovery(services) {
    standalonePage.hidden = false;
    const instance = window.CreditShieldPages.recovery.mount(standalonePage, services);
    activeCleanup = instance && typeof instance.unmount === 'function' ? () => instance.unmount() : null;
  }

  async function mountHistory(services, generation) {
    const response = await fetchPageWithRetry('/agent-deliverables/05-request-history/page.html', { cache: 'no-cache' });
    if (!response.ok) throw new Error('Не удалось загрузить интерфейс истории запросов.');
    const html = await response.text();
    if (generation !== renderGeneration) return;
    const source = new DOMParser().parseFromString(html, 'text/html');
    const page = source.querySelector('.cs-page--history');
    if (!page) throw new Error('В модуле истории не найдена корневая разметка.');
    routeContent.replaceChildren(document.importNode(page, true));
    const instance = window.CreditShieldPages.history.mount(routeContent, services);
    activeCleanup = instance && typeof instance.destroy === 'function' ? () => instance.destroy() : null;
  }

  function mountSystem(state, context, inline) {
    const system = window.CreditShieldPages && window.CreditShieldPages.system;
    if (!system) throw new Error('Модуль системных страниц не загружен.');
    const target = inline ? routeContent : standalonePage;
    if (inline) {
      homePage.hidden = true;
      standalonePage.hidden = true;
      cabinetApp.hidden = false;
      closeSidebar();
      target.replaceChildren();
    } else {
      homePage.hidden = true;
      cabinetApp.hidden = true;
      standalonePage.hidden = false;
      document.body.classList.remove('cs-cabinet-mode');
      closeSidebar();
      target.replaceChildren();
    }
    activeCleanup = system.mount(target, makeServices(), {
      state,
      context: { ...(context || {}), presentation: inline ? 'inline' : 'page' }
    });
  }

  function showSystemError(error, context = {}, options = {}) {
    const system = window.CreditShieldPages && window.CreditShieldPages.system;
    if (!system) {
      standalonePage.hidden = false;
      cabinetApp.hidden = true;
      standalonePage.textContent = 'Не удалось открыть страницу CreditShield.';
      return;
    }
    const state = system.selectStateForError(error, context);
    const inline = context.accessScope === 'section' || context.accessScope === 'action' || context.presentation === 'inline';
    if (options.updateUrl !== false && !inline) {
      const next = '/_system/' + state;
      window.history.replaceState({ ...(window.history.state || {}), creditShieldSystemContext: context }, '', next);
    }
    destroyActive();
    standalonePage.replaceChildren();
    routeContent.replaceChildren();
    mountSystem(state, context, inline);
  }

  async function mountCabinet(path, services, generation) {
    const pages = window.CreditShieldPages || {};
    let instance;
    if (path === '/dashboard') {
      instance = pages.dashboard.mount(routeContent, services);
      activeCleanup = instance && typeof instance.destroy === 'function' ? () => instance.destroy() : null;
      return;
    }
    if (path === '/requests') {
      await mountHistory(services, generation);
      return;
    }
    if (path.startsWith('/requests/')) {
      let id;
      try { id = decodeURIComponent(path.slice('/requests/'.length)); } catch (_) { id = ''; }
      if (!id || id.includes('/')) return showSystemError({ status: 404 }, {}, { updateUrl: false });
      routeContent.dataset.requestId = id;
      const unmount = pages.details.mount(routeContent, services);
      activeCleanup = typeof unmount === 'function' ? unmount : null;
      return;
    }
    if (path === '/api-keys') {
      instance = pages.keys.mount(routeContent, services);
      activeCleanup = instance && typeof instance.destroy === 'function' ? () => instance.destroy() : null;
      return;
    }
    if (path === '/docs') {
      const unmount = pages.docs.mount(routeContent, services);
      activeCleanup = typeof unmount === 'function' ? unmount : null;
      return;
    }

    if (path === '/billing') {
      instance = pages.billing.mount(routeContent, services);
      activeCleanup = instance && typeof instance.destroy === 'function' ? () => instance.destroy() : null;
      return;
    }
    if (path === '/settings') {
      instance = pages.settings.mount(routeContent, services);
      activeCleanup = instance && typeof instance.destroy === 'function' ? () => instance.destroy() : null;
      return;
    }
    if (path === '/profile') {
      instance = pages.profile.mount(routeContent, services);
      activeCleanup = instance && typeof instance.destroy === 'function' ? () => instance.destroy() : null;
      return;
    }
    if (path === '/notifications') {
      instance = pages.notifications.mount(routeContent, services);
      activeCleanup = instance && typeof instance.destroy === 'function' ? () => instance.destroy() : null;
      if (globalDesktopBell) globalDesktopBell.refresh();
      return;
    }
    if (path === '/support' || path === '/support/new' || path.startsWith('/support/')) {
      instance = pages.support.mount(routeContent, services);
      activeCleanup = instance && typeof instance.destroy === 'function' ? () => instance.destroy() : null;
      return;
    }
    throw new Error('Неизвестный раздел кабинета.');
  }

  async function renderRoute() {
    const generation = ++renderGeneration;
    const url = canonicalize(window.location.href);
    if (!url) return;
    const canonicalHref = url.pathname + url.search + url.hash;
    if (canonicalHref !== window.location.pathname + window.location.search + window.location.hash) {
      window.history.replaceState(window.history.state, '', canonicalHref);
    }
    const path = url.pathname;
    destroyActive();
    standalonePage.replaceChildren();
    standalonePage.className = 'cs-standalone-host';
    routeContent.replaceChildren();
    routeContent.className = 'cs-route-content';
    delete routeContent.dataset.requestId;

    if (path === '/') {
      showHome(url);
      return;
    }

    homePage.hidden = true;
    document.body.classList.remove('cs-cabinet-mode');

    if (path === '/login' || path === '/forgot-password') {
      standalonePage.hidden = false;
      cabinetApp.hidden = true;
      closeSidebar();
      setTitle(path);
      window.scrollTo(0, 0);
      try {
        const services = makeServices();
        if (path === '/login') {
          if (services.sessionReady && typeof services.sessionReady.then === 'function') {
            await services.sessionReady;
          } else if (services.auth && typeof services.auth.getCurrent === 'function') {
            await services.auth.getCurrent();
          }
          if (generation !== renderGeneration) return;
          if (services.currentUser) {
            navigate('/dashboard', { replace: true });
            return;
          }
          await showLogin(services, generation);
        } else {
          mountRecovery(services);
        }
      } catch (error) {
        if (generation !== renderGeneration) return;
        showSystemError({ status: 500, code: 'PAGE_MOUNT_FAILED' }, {}, { updateUrl: true });
      }
      return;
    }

    if (path === '/docs') {
      standalonePage.hidden = false;
      cabinetApp.hidden = true;
      closeSidebar();
      setTitle(path);
      window.scrollTo(0, 0);
      try {
        const instance = window.CreditShieldPages.docs.mount(standalonePage, makeServices());
        activeCleanup = typeof instance === 'function'
          ? instance
          : instance && typeof instance.unmount === 'function'
            ? () => instance.unmount()
            : null;
      } catch (error) {
        if (generation !== renderGeneration) return;
        showSystemError({ status: 500, code: 'PAGE_MOUNT_FAILED' }, {}, { updateUrl: true });
      }
      return;
    }

    if (path === '/admin') {
      standalonePage.hidden = false;
      cabinetApp.hidden = true;
      closeSidebar();
      setTitle(path);
      window.scrollTo(0, 0);
      try {
        const page = window.CreditShieldPages && window.CreditShieldPages.admin;
        if (!page) throw new Error('Модуль администрирования не загружен.');
        const unmount = page.mount(standalonePage);
        activeCleanup = typeof unmount === 'function' ? unmount : null;
      } catch (error) {
        if (generation !== renderGeneration) return;
        showSystemError({ status: 500, code: 'PAGE_MOUNT_FAILED' }, {}, { updateUrl: true });
      }
      return;
    }

    if (path === '/_system' || path.startsWith('/_system/')) {
      const requested = path.slice('/_system/'.length);
      const known = window.CreditShieldPages && window.CreditShieldPages.system && window.CreditShieldPages.system.states;
      const state = known && Object.prototype.hasOwnProperty.call(known, requested) ? requested : '404';
      const context = window.history.state && window.history.state.creditShieldSystemContext || {};
      mountSystem(state, context, false);
      window.scrollTo(0, 0);
      return;
    }

    const cabinetPaths = path === '/dashboard' || path === '/requests' || path.startsWith('/requests/')
      || path === '/api-keys' || path === '/billing' || path === '/settings'
      || path === '/profile' || path === '/notifications' || path === '/support' || path === '/support/new'
      || path.startsWith('/support/');
    if (!cabinetPaths) {
      mountSystem('404', {}, false);
      window.history.replaceState({}, '', '/_system/404');
      return;
    }

    standalonePage.hidden = true;
    cabinetApp.hidden = false;
    document.body.classList.add('cs-cabinet-mode');
    closeSidebar();
    updateNavigation(path);
    setTitle(path);
    window.scrollTo(0, 0);

    try {
      const services = makeServices();
      if (services.ready && typeof services.ready.then === 'function') {
        await services.ready;
      } else if (services.auth && typeof services.auth.getCurrent === 'function') {
        await services.auth.getCurrent();
      }
      if (generation !== renderGeneration) return;
      if (!services.currentUser) {
        navigate('/login', { replace: true });
        return;
      }
      mountGlobalComponents();
      await mountCabinet(path, services, generation);
    } catch (error) {
      if (generation !== renderGeneration) return;
      showSystemError({ status: 500, code: 'PAGE_MOUNT_FAILED' }, { presentation: 'page' }, { updateUrl: true });
    }
  }

  function navigate(target, options = {}) {
    const url = canonicalize(target);
    if (!url) return false;
    const nextHref = url.pathname + url.search + url.hash;
    const currentPath = window.location.pathname.replace(/\/+$/, '') || '/';
    const targetPath = url.pathname;
    const state = { ...(window.history.state && typeof window.history.state === 'object' ? window.history.state : {}), ...(options.state || {}) };

    if (currentPath === '/requests' && targetPath.startsWith('/requests/')) {
      state.creditShieldRequestHistory = {
        href: window.location.pathname + window.location.search,
        ...(options.state || {})
      };
    }
    if (options.replace) window.history.replaceState(state, '', nextHref);
    else window.history.pushState(state, '', nextHref);
    void renderRoute();
    return true;
  }

  document.addEventListener('click', (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest('a[href]');
    if (!link || link.hasAttribute('download') || link.target === '_blank') return;
    let url;
    try { url = new URL(link.href, window.location.href); } catch { return; }
    if (url.origin !== window.location.origin) return;
    if (url.pathname === window.location.pathname && url.search === window.location.search && url.hash === window.location.hash) return;

    const supported = url.pathname === '/' || url.pathname === '/login' || url.pathname === '/forgot-password'
      || url.pathname === '/dashboard' || url.pathname === '/requests' || url.pathname.startsWith('/requests/')
      || url.pathname === '/history' || url.pathname.startsWith('/history/') || url.pathname === '/api-keys' || url.pathname === '/docs' || url.pathname === '/admin'
      || url.pathname === '/billing' || url.pathname === '/settings' || url.pathname === '/profile'
      || url.pathname === '/notifications' || url.pathname === '/support' || url.pathname === '/support/new'
      || url.pathname.startsWith('/support/') || url.pathname.startsWith('/_system/');
    if (!supported) return;
    event.preventDefault();
    navigate(url.pathname + url.search + url.hash);
  });

  menuButton.addEventListener('click', () => {
    const open = menuButton.getAttribute('aria-expanded') !== 'true';
    cabinetApp.classList.toggle('is-nav-open', open);
    menuButton.setAttribute('aria-expanded', String(open));
    menuButton.setAttribute('aria-label', open ? 'Закрыть меню' : 'Открыть меню');
  });
  backdrop.addEventListener('click', () => closeSidebar());
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && cabinetApp.classList.contains('is-nav-open')) closeSidebar(true);
  });

  window.addEventListener('popstate', () => { void renderRoute(); });
  window.addEventListener('creditshield:session-expired', () => {
    const path = window.location.pathname;
    if (path !== '/' && path !== '/login' && path !== '/forgot-password') {
      navigate('/login', { replace: true });
    }
  });
  window.addEventListener('DOMContentLoaded', () => {
    void renderRoute();
  }, { once: true });

  window.CreditShieldRouter = {
    navigate,
    render: renderRoute,
    showError(error, context) {
      const system = window.CreditShieldPages && window.CreditShieldPages.system;
      if (!system) return false;
      const safeContext = context && typeof context === 'object' ? context : {};
      const state = system.selectStateForError(error, safeContext);
      const inline = safeContext.accessScope === 'section' || safeContext.accessScope === 'action' || safeContext.presentation === 'inline';
      if (inline) {
        showSystemError(error, safeContext, { updateUrl: false });
      } else {
        navigate('/_system/' + state, { state: { creditShieldSystemContext: safeContext } });
      }
      return true;
    }
  };
})(window, document);
