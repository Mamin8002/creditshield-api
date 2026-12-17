(function installCreditShieldApiClient(window, document) {
  'use strict';

  // Private same-origin website services. The public decision engine has a
  // separate /api/v1 namespace and is never called by cabinet UI endpoints.
  const API_BASE = '/_site';
  const CSRF_COOKIE = 'creditshield_csrf';
  let csrfToken = '';
  let currentUser = null;
  let organization = null;
  let permissions = {};

  // Altare Edge can briefly return 502/503/504 while the tunnel reconnects.
  // Retry only idempotent reads; never replay a POST/PATCH/DELETE mutation.
  async function fetchReadWithRetry(url, init = {}, attempts = 8) {
    const method = String(init.method || 'GET').toUpperCase();
    if (!['GET', 'HEAD'].includes(method)) return fetch(url, init);

    let lastError = null;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      if (init.signal && init.signal.aborted) {
        throw new DOMException('The operation was aborted.', 'AbortError');
      }
      try {
        const response = await fetch(url, init);
        if (![502, 503, 504].includes(response.status) || attempt === attempts - 1) {
          return response;
        }
      } catch (error) {
        if ((init.signal && init.signal.aborted) || attempt === attempts - 1) throw error;
        lastError = error;
      }
      await new Promise((resolve) => setTimeout(resolve, Math.min(250 * (2 ** attempt), 2000)));
    }
    if (lastError) throw lastError;
    throw new Error('Временная ошибка сети.');
  }

  function readCookie(name) {
    const prefix = `${name}=`;
    const part = document.cookie.split(';').map((item) => item.trim()).find((item) => item.startsWith(prefix));
    if (!part) return '';
    try { return decodeURIComponent(part.slice(prefix.length)); } catch (_) { return part.slice(prefix.length); }
  }

  function applySession(data) {
    currentUser = data && data.user ? data.user : null;
    organization = data && data.organization ? data.organization : null;
    const rawPermissions = data && data.permissions && typeof data.permissions === 'object' ? data.permissions : {};
    permissions = {
      ...rawPermissions,
      canViewHistory: rawPermissions.readHistory === true,
      canViewRequestDetails: rawPermissions.readHistory === true,
      canViewFinancials: rawPermissions.viewBilling === true,
      canViewAccrualDetails: rawPermissions.viewBilling === true,
      canViewContract: false,
      canDownloadDocuments: rawPermissions.downloadDocuments === true,
      apiKeys: {
        view: rawPermissions.viewApiKeys === true,
        create: rawPermissions.manageApiKeys === true,
        update: rawPermissions.manageApiKeys === true,
        rotate: rawPermissions.manageApiKeys === true,
        revoke: rawPermissions.manageApiKeys === true,
        stats: rawPermissions.viewApiKeys === true,
        audit: rawPermissions.viewApiKeys === true
      },
      billing: {
        canViewFinancials: rawPermissions.viewBilling === true,
        canViewAccrualDetails: rawPermissions.viewBilling === true,
        canViewContract: false,
        canDownloadDocuments: rawPermissions.downloadDocuments === true
      }
    };
    services.currentUser = currentUser;
    services.organization = organization;
    services.organizationId = organization && organization.id || null;
    services.timeZone = organization && organization.timeZone || 'UTC';
    services.timezone = services.timeZone;
    services.permissions = { ...permissions };
  }

  function emitSessionExpired() {
    if (typeof window.CustomEvent === 'function') {
      window.dispatchEvent(new CustomEvent('creditshield:session-expired'));
    }
  }

  function createApiError(status, data) {
    const detail = data && (data.detail || data.message);
    const error = new Error(typeof detail === 'string' ? detail : 'Не удалось выполнить запрос.');
    error.status = status;
    error.statusCode = status;
    error.code = data && data.code || (status === 404 ? 'NOT_FOUND' : status === 401 ? 'SESSION_EXPIRED' : 'API_ERROR');
    error.payload = data;
    return error;
  }

  async function ensureCsrf(signal) {
    const cookieToken = readCookie(CSRF_COOKIE);
    if (csrfToken && csrfToken === cookieToken) return csrfToken;
    const response = await fetchReadWithRetry(`${API_BASE}/auth/csrf`, {
      method: 'GET', credentials: 'same-origin', cache: 'no-store', signal,
      headers: { Accept: 'application/json' }
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || typeof data.csrfToken !== 'string') {
      throw createApiError(response.status || 503, data);
    }
    csrfToken = data.csrfToken;
    return csrfToken;
  }

  async function apiRequest(path, options = {}) {
    const method = String(options.method || 'GET').toUpperCase();
    const headers = { Accept: 'application/json', ...(options.headers || {}) };
    const init = {
      method,
      headers,
      credentials: 'same-origin',
      cache: 'no-store',
      signal: options.signal
    };
    if (options.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(options.body);
    }
    if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && options.csrf !== false) {
      const token = await ensureCsrf(options.signal);
      headers['X-CSRF-Token'] = token;
    }

    const response = await fetchReadWithRetry(`${API_BASE}${path}`, init);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      // An unauthenticated public page may legitimately probe a protected
      // widget (e.g. the notification bell). Only a previously authenticated
      // session becoming invalid should trigger the global login redirect.
      if (response.status === 401 && currentUser && !path.startsWith('/auth/login')) {
        emitSessionExpired();
      }
      throw createApiError(response.status, data);
    }
    return data;
  }

  function queryString(values) {
    const query = new URLSearchParams();
    Object.entries(values || {}).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') query.set(key, String(value));
    });
    const result = query.toString();
    return result ? `?${result}` : '';
  }

  const services = {
    environment: 'production',
    organizations: {
      get currentId() { return organization && organization.id || null; },
      subscribe(callback) {
        const listener = () => { if (typeof callback === 'function') callback(organization); };
        window.addEventListener('creditshield:organization-changed', listener);
        return () => window.removeEventListener('creditshield:organization-changed', listener);
      },
      updateCurrent(next) {
        if (!organization || !next || String(next.id) !== String(organization.id)) return;
        organization = { ...organization, ...next };
        services.organization = organization;
        services.organizationName = organization.displayName || organization.name;
        window.dispatchEvent(new CustomEvent('creditshield:organization-changed'));
      }
    },
    getOrganizationId() { return organization && organization.id || null; },
    onOrganizationDisplayNameChange(name) {
      if (organization) {
        organization = { ...organization, displayName: name, name };
        services.organization = organization;
        services.organizationName = name;
      }
    },
    auth: {
      async login(credentials, options = {}) {
        await ensureCsrf(options.signal);
        const result = await apiRequest('/auth/login', {
          method: 'POST', body: credentials, signal: options.signal
        });
        if (result.status === 'authenticated') applySession(result);
        return result;
      },
      async getCurrent(options = {}) {
        const result = await apiRequest('/auth/session', { signal: options.signal });
        if (result.authenticated !== true) {
          applySession(null);
          return null;
        }
        applySession(result);
        return result;
      },
      async logout(options = {}) {
        const result = await apiRequest('/auth/logout', { method: 'POST', body: {}, signal: options.signal });
        csrfToken = '';
        applySession(null);
        return result;
      },
      clearCabinetData() {
        applySession(null);
      },
      onSessionExpired: emitSessionExpired,
      redirectToLogin: emitSessionExpired
    },
    dashboard: {
      getOverview({ from, to, signal, granularity = 'day' } = {}) {
        return apiRequest(`/dashboard/overview${queryString({ from, to, granularity })}`, { signal });
      }
    },
    listRequests({ period, signal } = {}) {
      return apiRequest(`/requests${queryString({ from: period && period.from, to: period && period.to })}`, { signal });
    },
    requests: {
      getDetails(id, options = {}) {
        return apiRequest(`/requests/${encodeURIComponent(String(id))}`, options);
      }
    },
    apiKeys: {
      list({ environment, status, signal } = {}) {
        return apiRequest(`/api-keys${queryString({ environment, status })}`, { signal });
      },
      getOptions() { return apiRequest('/api-keys/options'); },
      create(payload, options = {}) {
        return apiRequest('/api-keys', { method: 'POST', body: payload, signal: options.signal });
      },
      update(payload, options = {}) {
        return apiRequest(`/api-keys/${encodeURIComponent(payload.keyId)}`, {
          method: 'PATCH', body: {
            name: payload.name,
            requestsPerMinute: payload.requestsPerMinute,
            allowedIps: payload.allowedIps || []
          }, signal: options.signal
        });
      },
      rotate(payload, options = {}) {
        return apiRequest(`/api-keys/${encodeURIComponent(payload.keyId)}/rotate`, {
          method: 'POST', body: { disableOldAfter: payload.disableOldAfter }, signal: options.signal
        });
      },
      revoke(payload, options = {}) {
        return apiRequest(`/api-keys/${encodeURIComponent(payload.keyId)}/revoke`, {
          method: 'POST', body: { confirmationId: payload.confirmationId }, signal: options.signal
        });
      },
      usage(payload, options = {}) {
        const period = typeof payload.period === 'string'
          ? { period: payload.period }
          : payload.period && typeof payload.period === 'object' ? payload.period : {};
        return apiRequest(`/api-keys/${encodeURIComponent(payload.keyId)}/usage${queryString({
          period: period.period, from: period.from, to: period.to
        })}`, { signal: options.signal });
      },
      listEvents({ limit = 100, signal } = {}) {
        return apiRequest(`/api-keys/events${queryString({ limit })}`, { signal });
      }
    },
    billing: {
      canViewFinancials: () => permissions.viewBilling === true,
      canViewAccrualDetails: () => permissions.viewBilling === true,
      canViewContract: () => false,
      canDownloadDocuments: () => permissions.downloadDocuments === true,
      getApiStatus: () => services.apiStatus || { state: 'unknown', label: 'Статус API неизвестен' },
      getAvailablePeriods(options = {}) { return apiRequest('/billing/periods', options); },
      listInvoices(options = {}) { return apiRequest('/billing/invoices', options); },
      getMonthSummary({ month, signal } = {}) {
        return apiRequest(`/billing/periods/${encodeURIComponent(month)}`, { signal });
      },
      getAccrualDetails({ month, signal } = {}) {
        return apiRequest(`/billing/periods/${encodeURIComponent(month)}/details`, { signal });
      },
      async exportAccruals({ month, signal } = {}) {
        const response = await fetchReadWithRetry(`${API_BASE}/billing/periods/${encodeURIComponent(month)}/details.csv`, {
          method: 'GET', credentials: 'same-origin', cache: 'no-store', signal,
          headers: { Accept: 'text/csv' }
        });
        if (response.status === 401 && currentUser) emitSessionExpired();
        return response;
      },
      getContract({ month, signal } = {}) {
        return apiRequest(`/billing/contract${queryString({ month })}`, { signal });
      }
    },
    organizationSettings: {
      get(options = {}) { return apiRequest('/organizations/current/settings', options); },
      updateOrganization({ organization, expectedRevision }, options = {}) {
        return apiRequest('/organizations/current/settings', {
          method: 'PATCH', body: { organization, expectedRevision }, signal: options.signal
        });
      },
      requestLegalDetailsChange({ description }, options = {}) {
        return apiRequest('/organizations/current/legal-change', {
          method: 'POST', body: { description }, signal: options.signal
        });
      },
      updateEmployee({ employeeId, action, roleId, expectedRevision }, options = {}) {
        return apiRequest(`/organizations/current/employees/${encodeURIComponent(employeeId)}`, {
          method: 'PATCH', body: { action, roleId, expectedRevision }, signal: options.signal
        });
      },
      listAudit({ limit = 100, signal } = {}) {
        return apiRequest(`/organizations/current/audit${queryString({ limit })}`, { signal });
      },
      terminateSession({ sessionId }, options = {}) {
        return apiRequest(`/organizations/current/sessions/${encodeURIComponent(sessionId)}/terminate`, {
          method: 'POST', body: {}, signal: options.signal
        });
      },
    },
    profile: {
      getCurrent(options = {}) { return apiRequest('/profile', options); },
      updatePersonal(payload, options = {}) {
        if (payload.avatarFile || payload.removeAvatar) {
          return Promise.reject(new Error('Загрузка и удаление фотографии профиля пока не подключены. Личные поля не отправлены.'));
        }
        return apiRequest('/profile', {
          method: 'PATCH', body: {
            firstName: payload.firstName,
            lastName: payload.lastName,
            timezone: payload.timezone,
            expectedVersion: payload.expectedVersion
          }, signal: options.signal
        });
      }
    },
    security: {
      getOverview(options = {}) { return apiRequest('/security/overview', options); },
      changePassword(payload, options = {}) {
        return apiRequest('/security/password', { method: 'POST', body: payload, signal: options.signal });
      },
      setNewDeviceAlerts(payload, options = {}) {
        return apiRequest('/security/new-device-alerts', { method: 'POST', body: payload, signal: options.signal });
      }
    },
    sessions: {
      list(options = {}) { return apiRequest('/sessions', options); },
      revoke({ sessionId }, options = {}) {
        return apiRequest(`/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE', signal: options.signal });
      },
      revokeOthers(options = {}) {
        return apiRequest('/sessions/revoke-others', { method: 'POST', body: {}, signal: options.signal });
      }
    },
    notifications: {
      list({ cursor, limit = 25, signal } = {}) {
        return apiRequest(`/notifications${queryString({ cursor, limit })}`, { signal });
      },
      getUnreadCount(options = {}) { return apiRequest('/notifications/unread-count', options); },
      markRead({ id }, options = {}) {
        return apiRequest(`/notifications/${encodeURIComponent(id)}/read`, {
          method: 'POST', body: {}, signal: options.signal
        });
      },
      markAllRead(options = {}) {
        return apiRequest('/notifications/read-all', { method: 'POST', body: {}, signal: options.signal });
      },
      subscribe({ onEvent, onError } = {}) {
        if (typeof window.EventSource !== 'function') {
          if (typeof onError === 'function') onError(new Error('SSE is unavailable in this browser.'));
          return () => {};
        }
        const source = new window.EventSource(`${API_BASE}/notifications/stream`, { withCredentials: true });
        const handler = (event) => {
          let data;
          try { data = JSON.parse(event.data); } catch (_) { return; }
          if (typeof onEvent === 'function') onEvent({ type: event.type, data });
        };
        source.addEventListener('notification.created', handler);
        source.onerror = (error) => { if (typeof onError === 'function') onError(error); };
        return () => { source.removeEventListener('notification.created', handler); source.close(); };
      }
    },
    support: {
      attachmentPolicy: { mimeTypes: [], maxBytes: 0, maxFiles: 0 },
      list({ query, status, signal } = {}) {
        return apiRequest(`/support${queryString({ query, status })}`, { signal });
      },
      get(id, options = {}) { return apiRequest(`/support/${encodeURIComponent(id)}`, options); },
      create(payload, options = {}) {
        return apiRequest('/support', {
          method: 'POST', body: payload,
          headers: { 'Idempotency-Key': options.idempotencyKey || '' }, signal: options.signal
        });
      },
      messages: {
        list(id, options = {}) {
          return apiRequest(`/support/${encodeURIComponent(id)}/messages`, options);
        },
        send(id, payload, options = {}) {
          return apiRequest(`/support/${encodeURIComponent(id)}/messages`, {
            method: 'POST', body: payload,
            headers: { 'Idempotency-Key': options.idempotencyKey || '' }, signal: options.signal
          });
        }
      },
      resolve(id, _payload, options = {}) {
        return apiRequest(`/support/${encodeURIComponent(id)}/resolve`, {
          method: 'POST', body: {}, headers: { 'Idempotency-Key': options.idempotencyKey || '' },
          signal: options.signal
        });
      },
      rate(id, payload, options = {}) {
        return apiRequest(`/support/${encodeURIComponent(id)}/rate`, {
          method: 'POST', body: payload,
          headers: { 'Idempotency-Key': options.idempotencyKey || '' }, signal: options.signal
        });
      },
      reopen(id, payload, options = {}) {
        return apiRequest(`/support/${encodeURIComponent(id)}/reopen`, {
          method: 'POST', body: payload,
          headers: { 'Idempotency-Key': options.idempotencyKey || '' }, signal: options.signal
        });
      }
    },
    async hasPermission(key) {
      const map = {
        'requests.read': 'readHistory', 'requests.export': 'exportHistory',
        'billing.financials.read': 'viewBilling', 'billing.details.read': 'viewBilling',
        'billing.contract.read': 'viewContract', 'billing.documents.download': 'downloadDocuments',
        'support.read': 'readSupport', 'support.manage': 'manageSupport',
        'apiKeys.view': 'viewApiKeys', 'apiKeys.manage': 'manageApiKeys'
      };
      const permission = map[key] || key;
      if (!currentUser) {
        try { await services.auth.getCurrent(); } catch (_) { return false; }
      }
      return permissions[permission] === true;
    },
    async canReadHistory() { return services.hasPermission('requests.read'); },
    async canExportHistory() { return services.hasPermission('requests.export'); },
    async canViewFinancials() { return services.hasPermission('billing.financials.read'); },
    getPermissions() { return { apiKeys: { ...services.permissions.apiKeys } }; },
    getApiStatus() { return services.apiStatus || { state: 'unknown', label: 'Статус API неизвестен' }; },
    async onError(error) {
      if (error && error.status === 401) emitSessionExpired();
    }
  };

  services.apiStatus = { state: 'unknown', label: 'Проверяем API…' };
  services.sessionReady = services.auth.getCurrent().catch(() => null);
  services.ready = services.sessionReady.then(async (session) => {
    try {
      await apiRequest('/health/ready');
      services.apiStatus = { state: 'online', label: 'API работает' };
    } catch (_) {
      services.apiStatus = { state: 'offline', label: 'API недоступен' };
    }
    return session;
  });
  window.CreditShieldServices = services;
  window.CreditShieldApi = { request: apiRequest, refreshSession: services.auth.getCurrent };
})(window, document);
