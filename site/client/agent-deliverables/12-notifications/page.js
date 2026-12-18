(function installCreditShieldNotifications(window, document) {
  'use strict';

  var PAGE_SIZE = 20;
  var INSTANCE_SEQUENCE = 0;
  var CATEGORIES = [
    { id: 'api', label: 'API', icon: 'api' },
    { id: 'api-keys', label: 'API-ключи', icon: 'key' },
    { id: 'finance', label: 'Финансы', icon: 'document' },
    { id: 'security', label: 'Безопасность', icon: 'shield' },
    { id: 'organization', label: 'Организация', icon: 'building' },
    { id: 'support', label: 'Поддержка', icon: 'chat' },
    { id: 'system', label: 'Системные события', icon: 'bell' }
  ];
  var CATEGORY_BY_ID = Object.create(null);
  CATEGORIES.forEach(function (item) { CATEGORY_BY_ID[item.id] = item; });
  var CATEGORY_ALIASES = {
    API: 'api', api_incident: 'api', incident: 'api',
    'API-ключи': 'api-keys', api_key: 'api-keys', api_keys: 'api-keys',
    'Финансы': 'finance', billing: 'finance', invoice: 'finance', finance: 'finance',
    'Безопасность': 'security', security: 'security', auth: 'security',
    'Организация': 'organization', organisation: 'organization', organization: 'organization',
    'Поддержка': 'support', support: 'support', ticket: 'support',
    'Системные': 'system', 'Системные события': 'system', system: 'system', announcement: 'system'
  };

  var ICONS = {
    bell: '<path d="M18 9a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/>',
    api: '<path d="M8 5 2 12l6 7M16 5l6 7-6 7M14 3l-4 18"/>',
    key: '<circle cx="16" cy="8" r="5"/><path d="m12.5 11.5-9 9V17h3v-3h3l3.5-3.5M16 8h.01"/>',
    document: '<path d="M6 3h9l4 4v14H6zM15 3v5h5M9 12h7M9 16h7"/>',
    shield: '<path d="M12 2 20 5v6c0 5-3.4 8.8-8 11-4.6-2.2-8-6-8-11V5zM8.5 12l2.2 2.2 4.8-5"/>',
    building: '<path d="M3 21h18M5 21V7l7-4 7 4v14M9 10h.01M15 10h.01M9 14h.01M15 14h.01M10 21v-4h4v4"/>',
    chat: '<path d="M4 4h16v13H9l-5 4zM8 9h8M8 13h5"/>',
    check: '<circle cx="12" cy="12" r="9"/><path d="m7.5 12 3 3 6-7"/>',
    arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    chevron: '<path d="m9 6 6 6-6 6"/>'
  };

  function icon(name, className) {
    return '<svg class="' + (className || '') + '" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' + (ICONS[name] || ICONS.bell) + '</svg>';
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (char) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char];
    });
  }

  function categoryId(value) {
    if (value == null) return '';
    var raw = String(value).trim();
    var lower = raw.toLowerCase();
    if (Object.prototype.hasOwnProperty.call(CATEGORY_ALIASES, raw)) return CATEGORY_ALIASES[raw];
    if (Object.prototype.hasOwnProperty.call(CATEGORY_ALIASES, lower)) return CATEGORY_ALIASES[lower];
    return Object.prototype.hasOwnProperty.call(CATEGORY_BY_ID, lower) ? lower : '';
  }

  function normalizeNotification(source) {
    if (!source || typeof source !== 'object' || source.id == null) return null;
    var category = categoryId(source.category || source.categoryId || source.type || source.kind);
    var createdAt = source.createdAt || source.created_at || source.timestamp;
    var time = createdAt ? new Date(createdAt).getTime() : NaN;
    if (!category || !Number.isFinite(time) || source.allowed === false || source.visible === false || source.suppressed === true) return null;
    var announcement = source.announcement && typeof source.announcement === 'object' ? source.announcement : {};
    return {
      id: String(source.id),
      category: category,
      title: String(source.title || source.subject || 'Уведомление'),
      description: String(source.description || source.summary || ''),
      createdAt: new Date(time).toISOString(),
      createdAtMs: time,
      sequence: Number.isSafeInteger(Number(source.sequence != null ? source.sequence : source.eventSequence))
        ? Number(source.sequence != null ? source.sequence : source.eventSequence) : null,
      isRead: source.isRead === true || source.read === true || Boolean(source.readAt || source.read_at),
      readAt: source.readAt || source.read_at || null,
      resourceId: source.resourceId || source.resource_id || source.objectId || source.object_id || null,
      publicId: source.publicId || source.public_id || source.keyId || source.key_id || null,
      invoiceId: source.invoiceId || source.invoice_id || null,
      ticketId: source.ticketId || source.ticket_id || source.caseId || source.case_id || null,
      incidentId: source.incidentId || source.incident_id || null,
      href: source.href || source.url || null,
      announcementTitle: String(announcement.title || source.announcementTitle || source.title || ''),
      announcementBody: String(announcement.body || source.announcementBody || source.description || '')
    };
  }

  function validInternalHref(value) {
    if (typeof value !== 'string' || !value.trim()) return null;
    try {
      var parsed = new URL(value, window.location.origin);
      if (parsed.origin !== window.location.origin || !/^\/(?!\/)/.test(parsed.pathname)) return null;
      return parsed.pathname + parsed.search + parsed.hash;
    } catch (error) {
      return null;
    }
  }

  function organizationIdFrom(services) {
    return normalizeOrganization(services && (services.organizationId || services.organizations && services.organizations.currentId));
  }

  function normalizeOrganization(value) {
    if (value && typeof value === 'object') return value.id || value.organizationId || value.organization_id || null;
    return value == null ? null : value;
  }

  function responseCount(response) {
    if (typeof response === 'number' && Number.isFinite(response)) return Math.max(0, Math.floor(response));
    if (!response || typeof response !== 'object') return null;
    var value = response.unreadCount;
    if (value == null) value = response.count;
    if (value == null) value = response.unread;
    return typeof value === 'number' && Number.isFinite(value) ? Math.max(0, Math.floor(value)) : null;
  }

  function makeAbortController() {
    return typeof window.AbortController === 'function' ? new window.AbortController() : null;
  }

  function createStore(services) {
    var api = services && services.notifications;
    var state = {
      organizationId: organizationIdFrom(services),
      items: [],
      byId: new Map(),
      unreadCount: null,
      countKnown: false,
      timezone: null,
      cursor: null,
      hasMore: false,
      listLoading: false,
      loadingMore: false,
      listLoaded: false,
      listError: null,
      countError: null,
      writeError: null,
      markingAll: false,
      latestCreated: null,
      readThroughSequence: null
    };
    var listeners = new Set();
    var referenceCount = 0;
    var disposed = false;
    var listSequence = 0;
    var countSequence = 0;
    var listController = null;
    var countController = null;
    var unsubscribeEvents = null;
    var unsubscribeOrganization = null;
    var pendingReads = new Map();
    var lastServices = services || {};

    function emit() {
      listeners.forEach(function (listener) {
        try { listener(state); } catch (error) { window.setTimeout(function () { throw error; }, 0); }
      });
    }

    function sortItems() {
      state.items.sort(function (a, b) { return b.createdAtMs - a.createdAtMs || b.id.localeCompare(a.id); });
    }

    function addOrUpdate(item) {
      if (!item) return false;
      var existing = state.byId.get(item.id);
      if (existing) {
        var wasRead = existing.isRead;
        Object.assign(existing, item);
        existing.isRead = wasRead || item.isRead;
        return false;
      }
      if (state.readThroughSequence != null && item.sequence != null && item.sequence <= state.readThroughSequence) item.isRead = true;
      state.byId.set(item.id, item);
      state.items.push(item);
      sortItems();
      return true;
    }

    function stopEventSubscription() {
      if (typeof unsubscribeEvents === 'function') {
        try { unsubscribeEvents(); } catch (error) { /* adapter cleanup is best effort */ }
      } else if (unsubscribeEvents && typeof unsubscribeEvents.unsubscribe === 'function') {
        try { unsubscribeEvents.unsubscribe(); } catch (error) { /* adapter cleanup is best effort */ }
      }
      unsubscribeEvents = null;
    }

    function abortRequests() {
      listSequence += 1;
      countSequence += 1;
      if (listController) listController.abort();
      if (countController) countController.abort();
      listController = null;
      countController = null;
    }

    function refreshCount() {
      var getCount = api && api.getUnreadCount;
      if (typeof getCount !== 'function') {
        state.countKnown = false;
        return Promise.resolve(null);
      }
      if (countController) countController.abort();
      countController = makeAbortController();
      var controller = countController;
      var sequence = ++countSequence;
      var organizationId = state.organizationId;
      state.countError = null;
      return Promise.resolve().then(function () {
        return getCount.call(api, {
          organizationId: organizationId,
          signal: controller ? controller.signal : undefined
        });
      }).then(function (response) {
        if (disposed || sequence !== countSequence || organizationId !== state.organizationId) return null;
        var count = responseCount(response);
        if (count == null) throw new Error('Сервис счётчика вернул данные в неизвестном формате.');
        state.unreadCount = count;
        state.countKnown = true;
        state.countError = null;
        emit();
        return count;
      }).catch(function (error) {
        if (disposed || sequence !== countSequence || error && error.name === 'AbortError') return null;
        state.countError = new Error('Не удалось получить счётчик уведомлений.');
        emit();
        return null;
      });
    }

    function loadPage(cursor, isMore) {
      if (!api || typeof api.list !== 'function') {
        state.listLoading = false;
        state.loadingMore = false;
        state.listLoaded = false;
        state.listError = new Error('Сервис уведомлений не подключён.');
        emit();
        return Promise.resolve(false);
      }
      if (listController) listController.abort();
      listController = makeAbortController();
      var controller = listController;
      var sequence = ++listSequence;
      var organizationId = state.organizationId;
      state.listError = null;
      if (isMore) state.loadingMore = true;
      else state.listLoading = state.items.length === 0;
      emit();

      return Promise.resolve().then(function () {
        return api.list.call(api, {
          cursor: cursor == null ? null : cursor,
          limit: PAGE_SIZE,
          organizationId: organizationId,
          signal: controller ? controller.signal : undefined
        });
      }).then(function (response) {
        if (disposed || sequence !== listSequence || organizationId !== state.organizationId) return false;
        var payload = response && response.data && !Array.isArray(response.items) ? response.data : response;
        var records = payload && Array.isArray(payload.items) ? payload.items : Array.isArray(payload) ? payload : null;
        if (!records) throw new Error('Сервис списка уведомлений вернул данные в неизвестном формате.');
        records.forEach(function (record) { addOrUpdate(normalizeNotification(record)); });
        sortItems();
        state.cursor = payload.nextCursor == null ? null : payload.nextCursor;
        state.hasMore = payload.hasMore === true || payload.nextCursor != null;
        if (typeof payload.timezone === 'string') state.timezone = payload.timezone;
        var returnedCount = responseCount(payload);
        if (returnedCount != null && typeof api.getUnreadCount !== 'function') {
          state.unreadCount = returnedCount;
          state.countKnown = true;
        }
        state.listLoaded = true;
        state.listLoading = false;
        state.loadingMore = false;
        state.listError = null;
        emit();
        return true;
      }).catch(function (error) {
        if (disposed || sequence !== listSequence || error && error.name === 'AbortError') return false;
        state.listLoading = false;
        state.loadingMore = false;
        state.listError = new Error('Не удалось загрузить уведомления. Проверьте соединение и повторите попытку.');
        emit();
        return false;
      });
    }

    function refresh() {
      var listPromise = loadPage(null, false);
      var countPromise = refreshCount();
      return Promise.all([listPromise, countPromise]);
    }

    function loadMore() {
      if (state.loadingMore || !state.hasMore) return Promise.resolve(false);
      return loadPage(state.cursor, true);
    }

    function onStreamMessage(message) {
      if (!message || typeof message !== 'object') return;
      var type = String(message.type || message.event || '').toLowerCase();
      var source = message.notification || message.data && message.data.notification || message.data || message;
      if (type.indexOf('deleted') !== -1) {
        var deletedId = message.id || source && source.id;
        if (deletedId != null && state.byId.has(String(deletedId))) {
          state.byId.delete(String(deletedId));
          state.items = state.items.filter(function (item) { return item.id !== String(deletedId); });
        }
        if (responseCount(message) != null) {
          state.unreadCount = responseCount(message);
          state.countKnown = true;
        } else refreshCount();
        emit();
        return;
      }
      if (type.indexOf('invalid') !== -1 || type.indexOf('refresh') !== -1 || type.indexOf('changed') !== -1) {
        void refresh();
        return;
      }
      if (type.indexOf('created') !== -1 || type.indexOf('new') !== -1 || message.notification) {
        var item = normalizeNotification(source);
        if (!item) return;
        item.isRead = false;
        item.readAt = null;
        var inserted = addOrUpdate(item);
        if (!inserted) return;
        state.latestCreated = { id: item.id, title: item.title };
        sortItems();
        var count = responseCount(message);
        if (count != null) {
          state.unreadCount = count;
          state.countKnown = true;
        } else if (!item.isRead) {
          void refreshCount();
        }
        emit();
        return;
      }
      if (type.indexOf('updated') !== -1) {
        var updated = normalizeNotification(source);
        if (updated && state.byId.has(updated.id)) {
          addOrUpdate(updated);
          sortItems();
          if (responseCount(message) != null) {
            state.unreadCount = responseCount(message);
            state.countKnown = true;
          } else void refreshCount();
          emit();
        }
      }
    }

    function startEventSubscription() {
      stopEventSubscription();
      if (!api || typeof api.subscribe !== 'function') return;
      var subscribedOrganization = state.organizationId;
      try {
        var subscription = api.subscribe.call(api, {
          organizationId: subscribedOrganization,
          onEvent: function (message) {
            if (!disposed && subscribedOrganization === state.organizationId) onStreamMessage(message);
          },
          onError: function () {
            if (disposed || subscribedOrganization !== state.organizationId) return;
            state.listError = state.items.length ? state.listError : new Error('Нет соединения с потоком уведомлений.');
            emit();
            void refresh();
          }
        });
        unsubscribeEvents = subscription || null;
      } catch (error) {
        state.listError = state.items.length ? state.listError : new Error('Не удалось подключить поток уведомлений.');
        emit();
      }
    }

    function changeOrganization(nextOrganization) {
      var nextId = normalizeOrganization(nextOrganization);
      if (nextId === state.organizationId) return;
      state.organizationId = nextId;
      abortRequests();
      stopEventSubscription();
      state.items = [];
      state.byId.clear();
      state.unreadCount = null;
      state.countKnown = false;
      state.timezone = null;
      state.cursor = null;
      state.hasMore = false;
      state.listLoading = false;
      state.loadingMore = false;
      state.listLoaded = false;
      state.listError = null;
      state.countError = null;
      state.writeError = null;
      state.readThroughSequence = null;
      state.markingAll = false;
      state.latestCreated = null;
      pendingReads.clear();
      startEventSubscription();
      emit();
      if (referenceCount) void refresh();
    }

    function attachOrganizationObserver() {
      var organizationService = lastServices.organizations;
      var subscribe = organizationService && organizationService.subscribe;
      if (typeof subscribe === 'function') {
        unsubscribeOrganization = subscribe.call(organizationService, changeOrganization);
      } else if (typeof lastServices.onOrganizationChange === 'function') {
        unsubscribeOrganization = lastServices.onOrganizationChange(changeOrganization);
      }
    }

    function markRead(id) {
      id = String(id);
      var item = state.byId.get(id);
      if (!item || item.isRead) return Promise.resolve(true);
      if (pendingReads.has(id)) return pendingReads.get(id);
      if (!api || typeof api.markRead !== 'function') {
        state.writeError = { type: 'read', id: id, message: 'Отметка прочтения не подключена.' };
        emit();
        return Promise.resolve(false);
      }
      var organizationId = state.organizationId;
      state.writeError = null;
      var task = Promise.resolve().then(function () {
        return api.markRead.call(api, { id: id, organizationId: organizationId });
      }).then(function (response) {
        if (disposed || organizationId !== state.organizationId) return false;
        if (response && (response.ok === false || response.success === false)) throw new Error('Сервис не подтвердил прочтение.');
        var current = state.byId.get(id);
        if (current) {
          current.isRead = true;
          current.readAt = response && response.readAt || new Date().toISOString();
        }
        var count = responseCount(response);
        if (count != null) {
          state.unreadCount = count;
          state.countKnown = true;
        } else void refreshCount();
        state.writeError = null;
        emit();
        return true;
      }).catch(function (error) {
        if (!disposed && organizationId === state.organizationId) {
          state.writeError = { type: 'read', id: id, message: 'Не удалось сохранить отметку прочтения. Попробуйте ещё раз.' };
          emit();
        }
        return false;
      }).then(function (result) {
        if (pendingReads.get(id) === task) pendingReads.delete(id);
        return result;
      });
      pendingReads.set(id, task);
      return task;
    }

    function markAllRead() {
      if (state.markingAll || (state.countKnown && state.unreadCount === 0)) return Promise.resolve(false);
      if (!api || typeof api.markAllRead !== 'function') {
        state.writeError = { type: 'all', message: 'Массовая отметка прочтения не подключена.' };
        emit();
        return Promise.resolve(false);
      }
      var organizationId = state.organizationId;
      var startedAt = Date.now();
      var requestedAt = new Date(startedAt).toISOString();
      var idsAtStart = new Set(state.items.map(function (item) { return item.id; }));
      state.markingAll = true;
      state.writeError = null;
      emit();
      return Promise.resolve().then(function () {
        return api.markAllRead.call(api, { organizationId: organizationId, requestedAt: requestedAt });
      }).then(function (response) {
        if (disposed || organizationId !== state.organizationId) return false;
        if (response && (response.ok === false || response.success === false)) throw new Error('Сервис не подтвердил массовое прочтение.');
        var readThroughSequence = response && response.readThroughSequence != null ? Number(response.readThroughSequence) : NaN;
        var hasSequenceBoundary = Number.isSafeInteger(readThroughSequence) && readThroughSequence >= 0;
        if (hasSequenceBoundary) {
          state.readThroughSequence = state.readThroughSequence == null
            ? readThroughSequence : Math.max(state.readThroughSequence, readThroughSequence);
        }
        state.items.forEach(function (item) {
          if (hasSequenceBoundary ? item.sequence != null && item.sequence <= readThroughSequence : idsAtStart.has(item.id)) {
            item.isRead = true;
            item.readAt = response && response.readAt || new Date().toISOString();
          }
        });
        var count = responseCount(response);
        if (count != null) {
          state.unreadCount = count;
          state.countKnown = true;
        } else void refreshCount();
        state.writeError = null;
        return true;
      }).catch(function (error) {
        if (!disposed && organizationId === state.organizationId) {
          state.writeError = { type: 'all', message: 'Не удалось прочитать все уведомления. Попробуйте ещё раз.' };
        }
        return false;
      }).then(function (result) {
        if (!disposed && organizationId === state.organizationId) {
          state.markingAll = false;
          emit();
        }
        return result;
      });
    }

    function retryWrite() {
      if (!state.writeError) return Promise.resolve(false);
      var error = state.writeError;
      state.writeError = null;
      emit();
      return error.type === 'read' ? markRead(error.id) : markAllRead();
    }

    function retain(listener) {
      if (disposed) return function () {};
      listeners.add(listener);
      referenceCount += 1;
      listener(state);
      if (referenceCount === 1) {
        attachOrganizationObserver();
        startEventSubscription();
        void refresh();
      }
      var released = false;
      return function release() {
        if (released) return;
        released = true;
        listeners.delete(listener);
        referenceCount = Math.max(0, referenceCount - 1);
        if (referenceCount === 0) {
          abortRequests();
          stopEventSubscription();
          if (typeof unsubscribeOrganization === 'function') {
            try { unsubscribeOrganization(); } catch (error) { /* best effort */ }
          } else if (unsubscribeOrganization && typeof unsubscribeOrganization.unsubscribe === 'function') {
            try { unsubscribeOrganization.unsubscribe(); } catch (error) { /* best effort */ }
          }
          unsubscribeOrganization = null;
        }
      };
    }

    function dispose() {
      disposed = true;
      abortRequests();
      stopEventSubscription();
      if (typeof unsubscribeOrganization === 'function') {
        try { unsubscribeOrganization(); } catch (error) { /* best effort */ }
      } else if (unsubscribeOrganization && typeof unsubscribeOrganization.unsubscribe === 'function') {
        try { unsubscribeOrganization.unsubscribe(); } catch (error) { /* best effort */ }
      }
      listeners.clear();
      pendingReads.clear();
    }

    return {
      api: api,
      state: state,
      retain: retain,
      refresh: refresh,
      loadMore: loadMore,
      markRead: markRead,
      markAllRead: markAllRead,
      retryWrite: retryWrite,
      changeOrganization: changeOrganization,
      setServices: function (nextServices) { lastServices = nextServices || {}; },
      dispose: dispose
    };
  }

  var sharedStore = null;

  function getSharedStore(services) {
    services = services || {};
    var api = services.notifications;
    var orgId = organizationIdFrom(services);
    if (!sharedStore || sharedStore.api !== api) {
      if (sharedStore) sharedStore.dispose();
      sharedStore = createStore(services);
    } else {
      sharedStore.setServices(services);
      if (orgId !== sharedStore.state.organizationId) sharedStore.changeOrganization(orgId);
    }
    return sharedStore;
  }

  function profileTimezone(services, store) {
    var profile = services && (services.profile || services.user) || {};
    var timezone = profile.timezone || services && services.timezone || store.state.timezone;
    if (timezone) {
      try { new Intl.DateTimeFormat('ru-RU', { timeZone: timezone }); return timezone; } catch (error) { /* invalid zone: use browser */ }
    }
    return undefined;
  }

  function dateKey(date, timezone) {
    var parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: timezone,
      year: 'numeric', month: '2-digit', day: '2-digit'
    }).formatToParts(date);
    var values = {};
    parts.forEach(function (part) { values[part.type] = part.value; });
    return values.year + '-' + values.month + '-' + values.day;
  }

  function shiftIsoDate(value, offset) {
    var date = new Date(value + 'T12:00:00.000Z');
    date.setUTCDate(date.getUTCDate() + offset);
    return date.toISOString().slice(0, 10);
  }

  function formatTime(value, timezone) {
    return new Intl.DateTimeFormat('ru-RU', {
      timeZone: timezone,
      hour: '2-digit', minute: '2-digit'
    }).format(new Date(value));
  }

  function formatCalendarDate(value, timezone) {
    return new Intl.DateTimeFormat('ru-RU', {
      timeZone: timezone,
      day: 'numeric', month: 'long', year: 'numeric'
    }).format(new Date(value));
  }

  function dateGroup(item, timezone, today, yesterday) {
    var key = dateKey(new Date(item.createdAtMs), timezone);
    if (key === today) return 'Сегодня';
    if (key === yesterday) return 'Вчера';
    return formatCalendarDate(item.createdAt, timezone);
  }

  function visibleItems(state, filter) {
    return state.items.filter(function (item) {
      return (!filter.category || item.category === filter.category) && (!filter.unreadOnly || !item.isRead);
    });
  }

  function itemNode(item, options) {
    options = options || {};
    var category = CATEGORY_BY_ID[item.category];
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'cs-notifications__item' + (options.compact ? ' is-compact' : '') + (item.isRead ? ' is-read' : ' is-unread');
    button.setAttribute('data-notification-id', item.id);
    button.setAttribute('aria-label', (item.isRead ? 'Прочитано. ' : 'Непрочитано. ') + item.title + (item.description ? '. ' + item.description : '') + '. ' + formatTime(item.createdAt, options.timezone));

    var unread = document.createElement('span');
    unread.className = 'cs-notifications__unread-dot';
    unread.setAttribute('aria-hidden', 'true');
    var tile = document.createElement('span');
    tile.className = 'cs-notifications__icon-tile cs-notifications__icon-tile--' + item.category;
    tile.innerHTML = icon(category ? category.icon : 'bell');
    var copy = document.createElement('span');
    copy.className = 'cs-notifications__copy';
    var title = document.createElement('strong');
    title.className = 'cs-notifications__item-title';
    title.textContent = item.title;
    var description = document.createElement('span');
    description.className = 'cs-notifications__item-description';
    description.textContent = item.description;
    var stateLabel = document.createElement('span');
    stateLabel.className = 'cs-notifications__sr-only';
    stateLabel.textContent = item.isRead ? 'Прочитано' : 'Непрочитано';
    copy.append(title, description, stateLabel);
    var time = document.createElement('time');
    time.className = 'cs-notifications__time';
    time.dateTime = item.createdAt;
    time.textContent = formatTime(item.createdAt, options.timezone);
    var arrow = document.createElement('span');
    arrow.className = 'cs-notifications__arrow';
    arrow.setAttribute('aria-hidden', 'true');
    arrow.innerHTML = icon('chevron');
    button.append(unread, tile, copy, time);
    if (!options.compact) button.append(arrow);
    button.addEventListener('click', function () { options.onOpen(item, button); });
    return button;
  }

  function announcementDialog(markupRoot, item, trigger) {
    var dialog = markupRoot.querySelector('[data-announcement-dialog]');
    var title = markupRoot.querySelector('[data-announcement-title]');
    var body = markupRoot.querySelector('[data-announcement-body]');
    var close = markupRoot.querySelector('[data-announcement-close]');
    if (!dialog || !title || !body) return;
    title.textContent = item.announcementTitle || item.title;
    body.textContent = item.announcementBody || item.description || 'Подробности события недоступны.';
    dialog._returnFocus = trigger || document.activeElement;
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    if (close) close.focus();
  }

  function bindAnnouncementDialog(markupRoot, fallbackSelector) {
    var dialog = markupRoot.querySelector('[data-announcement-dialog]');
    var close = markupRoot.querySelector('[data-announcement-close]');
    if (!dialog || !close) return;
    close.addEventListener('click', function () {
      if (typeof dialog.close === 'function') dialog.close();
      else dialog.removeAttribute('open');
    });
    dialog.addEventListener('close', function () {
      var target = dialog._returnFocus;
      dialog._returnFocus = null;
      if (target && target.isConnected && target.getClientRects().length && typeof target.focus === 'function') target.focus();
      else {
        var fallback = fallbackSelector && markupRoot.querySelector(fallbackSelector);
        if (fallback && typeof fallback.focus === 'function') fallback.focus();
      }
    });
  }

  function destinationFor(item) {
    var custom = validInternalHref(item.href);
    if (custom) return custom;
    var id;
    if (item.category === 'api') {
      id = item.incidentId || item.resourceId;
      return id ? '/status/incidents/' + encodeURIComponent(String(id)) : '/status/incidents';
    }
    if (item.category === 'api-keys') {
      id = item.publicId || item.resourceId;
      return '/api-keys' + (id ? '?key=' + encodeURIComponent(String(id)) : '');
    }
    if (item.category === 'finance') {
      id = item.invoiceId || item.resourceId;
      return '/billing' + (id ? '?invoice=' + encodeURIComponent(String(id)) : '');
    }
    if (item.category === 'security') return '/profile';
    if (item.category === 'organization') return '/settings';
    if (item.category === 'support') {
      id = item.ticketId || item.resourceId;
      return '/support' + (id ? '?ticket=' + encodeURIComponent(String(id)) : '');
    }
    return null;
  }

  function navigateTo(services, href) {
    if (!href) return false;
    var navigation = services && services.navigation;
    if (navigation && typeof navigation.navigate === 'function') {
      navigation.navigate(href);
      return true;
    }
    if (services && typeof services.navigate === 'function') {
      services.navigate(href);
      return true;
    }
    window.location.assign(href);
    return true;
  }

  function commonMarkup() {
    var titleId = 'cs-notifications-announcement-title-' + (++INSTANCE_SEQUENCE);
    return '<dialog class="cs-notifications__dialog" data-announcement-dialog aria-labelledby="' + titleId + '">' +
      '<div class="cs-notifications__dialog-heading"><h2 id="' + titleId + '" data-announcement-title></h2>' +
      '<button class="cs-notifications__dialog-close" type="button" data-announcement-close aria-label="Закрыть">×</button></div>' +
      '<p data-announcement-body></p></dialog>';
  }

  function writeErrorMarkup(state, compact) {
    if (!state.writeError) return null;
    var box = document.createElement('div');
    box.className = 'cs-notifications__write-error';
    box.setAttribute('role', 'alert');
    var message = document.createElement('span');
    message.textContent = state.writeError.message || 'Не удалось сохранить отметку прочтения.';
    var retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'cs-notifications__retry-link';
    retry.textContent = 'Повторить';
    retry.addEventListener('click', function () {
      var store = compact.store;
      void store.retryWrite();
    });
    box.append(message, retry);
    return box;
  }

  function mountPage(root, services) {
    if (!root || !root.appendChild) throw new TypeError('Для notifications.mount нужен DOM-контейнер.');
    services = services || {};
    var store = getSharedStore(services);
    var page = document.createElement('section');
    page.className = 'cs-page--notifications';
    page.setAttribute('aria-labelledby', 'cs-notifications-title');
    page.innerHTML = [
      '<header class="cs-notifications__page-header">',
      '  <div><p class="cs-notifications__eyebrow">РАБОЧЕЕ ПРОСТРАНСТВО</p><h1 id="cs-notifications-title" tabindex="-1">Центр уведомлений</h1></div>',
      '  <p class="cs-notifications__header-count" data-header-count hidden></p>',
      '</header>',
      '<section class="cs-notifications__surface" aria-label="Список уведомлений">',
      '  <div class="cs-notifications__toolbar">',
      '    <div class="cs-notifications__tabs" role="group" aria-label="Фильтр прочтения">',
      '      <button type="button" class="cs-notifications__tab" data-tab="all" aria-pressed="true">Все</button>',
      '      <button type="button" class="cs-notifications__tab" data-tab="unread" aria-pressed="false">Непрочитанные <span class="cs-notifications__tab-count" data-unread-count hidden></span></button>',
      '    </div>',
      '    <div class="cs-notifications__tools">',
      '      <label class="cs-notifications__select-wrap"><span class="cs-notifications__sr-only">Категория уведомлений</span><select data-category><option value="">Все категории</option></select></label>',
      '      <button class="cs-notifications__mark-all" type="button" data-mark-all>Прочитать все</button>',
      '    </div>',
      '  </div>',
      '  <div class="cs-notifications__feedback" data-feedback hidden></div>',
      '  <div class="cs-notifications__feed" data-feed aria-live="off"></div>',
      '  <div class="cs-notifications__feed-footer"><button type="button" data-more hidden>Показать ещё</button></div>',
      '</section>',
      '<p class="cs-notifications__sr-only" data-live role="status" aria-live="polite" aria-atomic="true"></p>',
      commonMarkup()
    ].join('');
    root.replaceChildren(page);

    var filter = { category: '', unreadOnly: false, limit: PAGE_SIZE };
    var release;
    var disposed = false;
    var midnightTimer = 0;
    var lastAnnouncedEventId = null;
    var feedback = page.querySelector('[data-feedback]');
    var feed = page.querySelector('[data-feed]');
    var moreButton = page.querySelector('[data-more]');
    var markAllButton = page.querySelector('[data-mark-all]');
    var categorySelect = page.querySelector('[data-category]');
    var live = page.querySelector('[data-live]');
    var timezone = profileTimezone(services, store);
    bindAnnouncementDialog(page, '#cs-notifications-title');

    CATEGORIES.forEach(function (category) {
      categorySelect.add(new Option(category.label, category.id));
    });
    release = store.retain(render);

    function openItem(item, trigger) {
      void store.markRead(item.id);
      if (item.category === 'system' || item.category === 'api' && !destinationFor(item)) {
        announcementDialog(page, item, trigger);
        return;
      }
      var destination = destinationFor(item);
      if (destination) navigateTo(services, destination);
      else announcementDialog(page, item, trigger);
    }

    function renderLoading() {
      var skeleton = document.createElement('div');
      skeleton.className = 'cs-notifications__skeleton';
      for (var index = 0; index < 4; index += 1) {
        var row = document.createElement('div');
        row.className = 'cs-notifications__skeleton-row';
        row.innerHTML = '<span></span><i></i><div><b></b><small></small></div><em></em>';
        skeleton.append(row);
      }
      feed.replaceChildren(skeleton);
    }

    function renderFeedback(state) {
      feedback.replaceChildren();
      feedback.hidden = true;
      if (state.writeError) {
        var writeError = writeErrorMarkup(state, { store: store });
        if (writeError) {
          feedback.append(writeError);
          feedback.hidden = false;
        }
      }
      if (state.listError) {
        var errorWrap = document.createElement('div');
        errorWrap.className = 'cs-notifications__error';
        errorWrap.setAttribute('role', 'alert');
        var errorText = document.createElement('p');
        errorText.textContent = state.listError.message || 'Не удалось загрузить уведомления.';
        var retry = document.createElement('button');
        retry.type = 'button';
        retry.textContent = 'Повторить загрузку';
        retry.addEventListener('click', function () { void store.refresh(); });
        errorWrap.append(errorText, retry);
        feedback.append(errorWrap);
        feedback.hidden = false;
      }
      if (state.countError && !state.listError) {
        var countError = document.createElement('p');
        countError.className = 'cs-notifications__count-error';
        countError.textContent = 'Счётчик временно недоступен. Список уведомлений не затронут.';
        feedback.append(countError);
        feedback.hidden = false;
      }
    }

    function render(state) {
      if (disposed) return;
      timezone = profileTimezone(services, store);
      var count = state.countKnown ? state.unreadCount : null;
      var headerCount = page.querySelector('[data-header-count]');
      headerCount.hidden = count == null || count === 0;
      headerCount.textContent = count == null ? '' : count + ' ' + plural(count, ['непрочитанное уведомление', 'непрочитанных уведомления', 'непрочитанных уведомлений']);
      var unreadCount = page.querySelector('[data-unread-count]');
      unreadCount.hidden = count == null || count === 0;
      unreadCount.textContent = count == null || count === 0 ? '' : String(count);
      markAllButton.disabled = state.markingAll || count === 0 || !store.api || typeof store.api.markAllRead !== 'function';
      markAllButton.setAttribute('aria-busy', String(state.markingAll));
      page.querySelectorAll('[data-tab]').forEach(function (button) {
        button.setAttribute('aria-pressed', String((button.dataset.tab === 'unread') === filter.unreadOnly));
      });
      page.setAttribute('aria-busy', String(state.listLoading || state.loadingMore));
      renderFeedback(state);

      if (state.listLoading && !state.items.length) {
        renderLoading();
        moreButton.hidden = true;
        return;
      }
      var matches = visibleItems(state, filter);
      var shown = matches.slice(0, filter.limit);
      if (!shown.length) {
        if (state.listError && !state.listLoaded) {
          feed.replaceChildren();
        } else if (!state.listLoaded && !state.listError) {
          renderLoading();
        } else {
          var empty = document.createElement('div');
          empty.className = 'cs-notifications__empty';
          empty.innerHTML = '<span class="cs-notifications__empty-icon" aria-hidden="true">' + icon('bell') + '</span>';
          var title = document.createElement('strong');
          var detail = document.createElement('p');
          var reset = document.createElement('button');
          reset.type = 'button';
          reset.className = 'cs-notifications__reset';
          if (state.hasMore) {
            title.textContent = 'Совпадений пока нет';
            detail.textContent = 'Продолжите загрузку следующих уведомлений, чтобы проверить весь список.';
            reset.hidden = true;
          } else if (state.items.length === 0 && !filter.category && !filter.unreadOnly) {
            title.textContent = 'Пока нет уведомлений';
            detail.textContent = 'Новые события появятся здесь.';
            reset.hidden = true;
          } else if (filter.unreadOnly && !filter.category) {
            title.textContent = 'Непрочитанных уведомлений нет';
            detail.textContent = 'Все доступные уведомления уже прочитаны.';
            reset.hidden = true;
          } else {
            title.textContent = 'По выбранным условиям ничего нет';
            detail.textContent = 'Измените категорию или посмотрите все уведомления.';
            reset.textContent = 'Сбросить фильтры';
            reset.hidden = false;
            reset.addEventListener('click', function () {
              filter.category = '';
              filter.unreadOnly = false;
              filter.limit = PAGE_SIZE;
              categorySelect.value = '';
              render(store.state);
            });
          }
          empty.append(title, detail, reset);
          feed.replaceChildren(empty);
        }
      } else {
        var fragment = document.createDocumentFragment();
        var currentGroup = '';
        var today = dateKey(new Date(), timezone);
        var yesterday = shiftIsoDate(today, -1);
        shown.forEach(function (item) {
          var group = dateGroup(item, timezone, today, yesterday);
          if (group !== currentGroup) {
            currentGroup = group;
            var heading = document.createElement('h2');
            heading.className = 'cs-notifications__date-heading';
            heading.textContent = group;
            fragment.append(heading);
          }
          fragment.append(itemNode(item, { onOpen: openItem, timezone: timezone }));
        });
        feed.replaceChildren(fragment);
      }
      moreButton.hidden = !state.hasMore && matches.length <= filter.limit;
      moreButton.disabled = state.loadingMore;
      moreButton.textContent = state.loadingMore ? 'Загрузка…' : 'Показать ещё';
      if (state.latestCreated && state.latestCreated.id !== lastAnnouncedEventId) {
        lastAnnouncedEventId = state.latestCreated.id;
        live.textContent = 'Новое уведомление: ' + state.latestCreated.title + '.';
      } else {
        live.textContent = count == null ? 'Счётчик уведомлений недоступен.' : 'Непрочитанных уведомлений: ' + count + '.';
      }
    }

    page.addEventListener('click', function (event) {
      var tab = event.target.closest('[data-tab]');
      if (tab && page.contains(tab)) {
        filter.unreadOnly = tab.dataset.tab === 'unread';
        filter.limit = PAGE_SIZE;
        render(store.state);
        return;
      }
      if (event.target.closest('[data-more]')) {
        filter.limit += PAGE_SIZE;
        if (store.state.hasMore) void store.loadMore();
        else render(store.state);
        return;
      }
    });
    categorySelect.addEventListener('change', function () {
      filter.category = categorySelect.value;
      filter.limit = PAGE_SIZE;
      render(store.state);
    });
    markAllButton.addEventListener('click', function () { void store.markAllRead(); });

    function scheduleMidnightRefresh() {
      window.clearTimeout(midnightTimer);
      var currentKey = dateKey(new Date(), timezone);
      midnightTimer = window.setTimeout(function checkDay() {
        if (disposed) return;
        var nextKey = dateKey(new Date(), timezone);
        if (nextKey !== currentKey) render(store.state);
        scheduleMidnightRefresh();
      }, 60000);
    }
    scheduleMidnightRefresh();
    var onVisibility = function () { if (!document.hidden) void store.refresh(); };
    document.addEventListener('visibilitychange', onVisibility);

    return {
      refresh: store.refresh,
      destroy: function () {
        if (disposed) return;
        disposed = true;
        window.clearTimeout(midnightTimer);
        document.removeEventListener('visibilitychange', onVisibility);
        release();
        page.remove();
      }
    };
  }

  function plural(value, forms) {
    var n = Math.abs(value) % 100;
    var last = n % 10;
    if (n > 10 && n < 20) return forms[2];
    if (last > 1 && last < 5) return forms[1];
    return last === 1 ? forms[0] : forms[2];
  }

  function mountBell(root, services) {
    if (!root || !root.appendChild) throw new TypeError('Для notifications.mountBell нужен DOM-контейнер.');
    services = services || {};
    var store = getSharedStore(services);
    var host = document.createElement('div');
    var popoverId = 'cs-notifications-popover-' + (++INSTANCE_SEQUENCE);
    host.className = 'cs-notifications-bell-host';
    host.innerHTML = [
      '<button class="cs-notifications-bell" type="button" data-bell aria-expanded="false" aria-controls="' + popoverId + '" aria-label="Уведомления">',
      icon('bell'), '<span class="cs-notifications-bell__badge" data-bell-badge hidden></span></button>',
      '<section class="cs-notifications-popover" id="' + popoverId + '" data-popover role="region" aria-label="Последние уведомления" hidden>',
      '  <header class="cs-notifications-popover__header"><h2>Уведомления <span data-panel-count hidden></span></h2><button type="button" class="cs-notifications-popover__mark-all" data-panel-mark-all>Прочитать все</button></header>',
      '  <div class="cs-notifications-popover__error" data-panel-error role="alert" hidden></div>',
      '  <div class="cs-notifications-popover__list" data-panel-list></div>',
      '  <a class="cs-notifications-popover__all" href="/notifications" data-all-link>Все уведомления ' + icon('arrow') + '</a>',
      '</section>',
      commonMarkup()
    ].join('');
    root.appendChild(host);

    var bell = host.querySelector('[data-bell]');
    var popover = host.querySelector('[data-popover]');
    var panelList = host.querySelector('[data-panel-list]');
    var panelError = host.querySelector('[data-panel-error]');
    var panelMarkAll = host.querySelector('[data-panel-mark-all]');
    var isOpen = false;
    var disposed = false;
    var release = store.retain(render);
    bindAnnouncementDialog(host, '[data-bell]');

    function close(options) {
      options = options || {};
      if (!isOpen) return;
      isOpen = false;
      popover.hidden = true;
      bell.setAttribute('aria-expanded', 'false');
      if (options.returnFocus) bell.focus();
    }

    function open() {
      isOpen = true;
      popover.hidden = false;
      bell.setAttribute('aria-expanded', 'true');
      var focusTarget = panelMarkAll.disabled ? host.querySelector('[data-all-link]') : panelMarkAll;
      if (focusTarget) focusTarget.focus();
    }

    function toggle() {
      if (isOpen) close();
      else open();
    }

    function openItem(item, trigger) {
      void store.markRead(item.id);
      close();
      if (item.category === 'system' || item.category === 'api' && !destinationFor(item)) {
        announcementDialog(host, item, trigger || bell);
        return;
      }
      var destination = destinationFor(item);
      if (destination) navigateTo(services, destination);
      else announcementDialog(host, item, trigger || bell);
    }

    function render(state) {
      if (disposed) return;
      var count = state.countKnown ? state.unreadCount : null;
      var badge = host.querySelector('[data-bell-badge]');
      var panelCount = host.querySelector('[data-panel-count]');
      badge.hidden = count == null || count === 0;
      badge.textContent = badge.hidden ? '' : count > 99 ? '99+' : String(count);
      panelCount.hidden = count == null || count === 0;
      panelCount.textContent = panelCount.hidden ? '' : String(count);
      bell.setAttribute('aria-label', count == null ? 'Уведомления. Счётчик недоступен' : 'Уведомления. Непрочитанных: ' + count);
      panelMarkAll.disabled = state.markingAll || count === 0 || !store.api || typeof store.api.markAllRead !== 'function';
      panelMarkAll.setAttribute('aria-busy', String(state.markingAll));
      panelError.replaceChildren();
      panelError.hidden = true;
      if (state.writeError) {
        var error = writeErrorMarkup(state, { store: store });
        if (error) {
          panelError.append(error);
          panelError.hidden = false;
        }
      } else if (state.listError && !state.items.length) {
        var label = document.createElement('span');
        label.textContent = state.listError.message || 'Не удалось загрузить уведомления.';
        var retry = document.createElement('button');
        retry.type = 'button';
        retry.textContent = 'Повторить';
        retry.addEventListener('click', function () { void store.refresh(); });
        panelError.append(label, retry);
        panelError.hidden = false;
      }
      var recent = state.items.slice(0, 3);
      if (!recent.length) {
        var empty = document.createElement('p');
        empty.className = 'cs-notifications-popover__empty';
        empty.textContent = state.listLoading ? 'Загружаем уведомления…' : state.listLoaded ? 'Пока нет уведомлений.' : 'Уведомления будут доступны после подключения сервиса.';
        panelList.replaceChildren(empty);
      } else {
        panelList.replaceChildren.apply(panelList, recent.map(function (item) {
          return itemNode(item, { compact: true, onOpen: openItem, timezone: profileTimezone(services, store) });
        }));
      }
    }

    bell.addEventListener('click', toggle);
    panelMarkAll.addEventListener('click', function () { void store.markAllRead(); });
    host.addEventListener('click', function (event) {
      if (event.target.closest('[data-all-link]')) {
        close();
        return;
      }
      if (!event.target.closest('[data-bell]') && !event.target.closest('[data-popover]')) return;
    });
    var onDocumentClick = function (event) {
      if (isOpen && !host.contains(event.target)) close();
    };
    var onKeydown = function (event) {
      if (event.key === 'Escape' && isOpen) {
        event.preventDefault();
        close({ returnFocus: true });
      }
    };
    document.addEventListener('click', onDocumentClick);
    document.addEventListener('keydown', onKeydown);

    return {
      refresh: store.refresh,
      open: open,
      close: close,
      destroy: function () {
        if (disposed) return;
        disposed = true;
        close();
        document.removeEventListener('click', onDocumentClick);
        document.removeEventListener('keydown', onKeydown);
        release();
        host.remove();
      }
    };
  }

  window.CreditShieldPages = window.CreditShieldPages || {};
  window.CreditShieldPages.notifications = {
    mount: mountPage,
    mountBell: mountBell
  };
})(window, document);
