(function (window, document) {
  'use strict';

  window.CreditShieldPages = window.CreditShieldPages || {};

  var STATUSES = [
    { value: 'new', label: 'Новое' },
    { value: 'in_progress', label: 'В работе' },
    { value: 'waiting_for_user', label: 'Ждём вас' },
    { value: 'answered', label: 'Есть ответ' },
    { value: 'resolved', label: 'Решено' },
    { value: 'closed', label: 'Закрыто' }
  ];
  var CATEGORIES = [
    { value: 'api_integration', label: 'Интеграция API' },
    { value: 'system_error', label: 'Ошибки системы' },
    { value: 'billing', label: 'Финансы и платежи' },
    { value: 'access_management', label: 'Управление доступом' },
    { value: 'profile_details', label: 'Изменение реквизитов' },
    { value: 'feature_request', label: 'Предложения по улучшению' },
    { value: 'other', label: 'Другое' }
  ];
  var PRIORITIES = [
    { value: 'normal', label: 'Обычный' },
    { value: 'high', label: 'Высокий' },
    { value: 'low', label: 'Низкий' }
  ];
  var STATUS_ALIASES = {
    new: 'new', NEW: 'new', Новое: 'new', '0': 'new',
    in_progress: 'in_progress', IN_PROGRESS: 'in_progress', 'В работе': 'in_progress', '1': 'in_progress',
    waiting_for_user: 'waiting_for_user', WAITING_FOR_USER: 'waiting_for_user', 'Ждём вас': 'waiting_for_user', '2': 'waiting_for_user',
    answered: 'answered', ANSWERED: 'answered', 'Есть ответ': 'answered', '3': 'answered',
    resolved: 'resolved', RESOLVED: 'resolved', 'Решено': 'resolved', '4': 'resolved',
    closed: 'closed', CLOSED: 'closed', 'Закрыто': 'closed', '5': 'closed'
  };
  var CATEGORY_LABELS = Object.create(null);
  var PRIORITY_LABELS = Object.create(null);
  var retainedFiles = Object.create(null);
  CATEGORIES.forEach(function (item) { CATEGORY_LABELS[item.value] = item.label; });
  PRIORITIES.forEach(function (item) { PRIORITY_LABELS[item.value] = item.label; });

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (char) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char];
    });
  }

  function normalizeStatus(value) {
    return STATUS_ALIASES[String(value == null ? '' : value)] || STATUS_ALIASES[String(value == null ? '' : value).toLowerCase()] || '';
  }

  function statusLabel(value) {
    var code = normalizeStatus(value);
    var item = STATUSES.find(function (status) { return status.value === code; });
    return item ? item.label : 'Статус не определён';
  }

  function categoryLabel(value) {
    return CATEGORY_LABELS[value] || (typeof value === 'string' && value.trim() ? value : 'Не указана');
  }

  function priorityLabel(value) {
    return PRIORITY_LABELS[value] || (typeof value === 'string' && value.trim() ? value : 'Не указан');
  }

  function makeIdempotencyKey() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') return window.crypto.randomUUID();
    return 'cs-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 14);
  }

  function getErrorMessage(error, fallback) {
    if (error && typeof error.userMessage === 'string' && error.userMessage.trim()) return error.userMessage;
    if (error && typeof error.message === 'string' && error.message.trim()) return error.message;
    return fallback || 'Не удалось выполнить действие. Проверьте соединение и попробуйте ещё раз.';
  }

  function isUnknownOutcome(error) {
    if (!error) return true;
    if (error.outcomeUnknown === true || error.uncertain === true || error.code === 'OUTCOME_UNKNOWN' || error.code === 'NETWORK_OUTCOME_UNKNOWN') return true;
    if (typeof error.status === 'number') return error.status === 0 || error.status >= 500;
    return !error.code;
  }

  function formatDate(value, timeZone) {
    if (!value) return '—';
    var date = new Date(value);
    if (Number.isNaN(date.getTime())) return typeof value === 'string' ? value : '—';
    var options = { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' };
    if (timeZone) options.timeZone = timeZone;
    try { return new Intl.DateTimeFormat('ru-RU', options).format(date).replace(/\s?г\.$/, ''); }
    catch (error) { return new Intl.DateTimeFormat('ru-RU', options).format(date); }
  }

  function valueOf(record, keys, fallback) {
    for (var i = 0; i < keys.length; i += 1) {
      if (record && record[keys[i]] !== undefined && record[keys[i]] !== null) return record[keys[i]];
    }
    return fallback;
  }

  function normalizeTicket(record) {
    var source = record && typeof record === 'object' ? record : {};
    var id = valueOf(source, ['id', 'ticketId', 'supportTicketId'], '');
    var number = valueOf(source, ['number', 'ticketNumber', 'displayNumber'], id);
    return {
      id: String(id),
      number: String(number == null ? '' : number),
      subject: String(valueOf(source, ['subject', 'title'], 'Без темы')),
      priority: valueOf(source, ['priority'], ''),
      status: normalizeStatus(valueOf(source, ['status', 'state'], '')),
      updatedAt: valueOf(source, ['updatedAt', 'updated_at', 'lastMessageAt'], ''),
      unread: source.unread === true || source.hasUnreadReply === true,
      raw: source
    };
  }

  function optionMarkup(items, selected, placeholder) {
    var html = placeholder ? '<option value="">' + escapeHtml(placeholder) + '</option>' : '';
    return html + items.map(function (item) {
      return '<option value="' + escapeHtml(item.value) + '"' + (item.value === selected ? ' selected' : '') + '>' + escapeHtml(item.label) + '</option>';
    }).join('');
  }

  function mount(root, services) {
    if (!root) return { destroy: function () {} };

    services = services && typeof services === 'object' ? services : {};
    var support = services.support && typeof services.support === 'object' ? services.support : {};
    var timeZone = (services.profile && services.profile.timeZone) || (services.context && services.context.timeZone) || '';
    var organizationId = (services.context && (services.context.organizationId || services.context.organization_id)) || services.organizationId || 'current';
    var storagePrefix = 'creditshield:support:' + encodeURIComponent(String(organizationId)) + ':';
    var listStateKey = storagePrefix + 'list-state';
    var returnStateKey = storagePrefix + 'list-return';
    var createDraftKey = storagePrefix + 'draft:new';
    var createAttemptKey = storagePrefix + 'attempt:new';
    var previewMode = root.hasAttribute('data-support-preview');
    var active = true;
    var requestSequence = 0;
    var activeController = null;
    var currentRouteId = '';
    var formPending = false;
    var createLocked = false;
    var replyLocked = false;
    var actionPending = false;
    var formFile = null;
    var replyFile = null;
    var createAttempt = null;
    var replyAttempt = null;
    var reopenAttempt = null;
    var resolveLocked = false;
    var reopenLocked = false;
    var ratingAttempt = null;
    var ratingLocked = false;
    var listLoadState = 'idle';
    var listItems = [];
    var listViewState = readJson(listStateKey, { query: '', status: '' });
    function currentPath() {
      if (previewMode) return new URLSearchParams(window.location.search).get('route') || '/support';
      return window.location.pathname.replace(/\/+$/, '') || '/support';
    }
    var app = document.createElement('div');
    app.className = 'cs-support-app';
    root.classList.add('cs-page--support');
    root.replaceChildren(app);

    function readJson(key, fallback) {
      try {
        var value = window.sessionStorage.getItem(key);
        return value ? JSON.parse(value) : fallback;
      } catch (error) { return fallback; }
    }

    function writeJson(key, value) {
      try { window.sessionStorage.setItem(key, JSON.stringify(value)); } catch (error) { /* Storage may be disabled. */ }
    }

    function removeStorage(key) {
      try { window.sessionStorage.removeItem(key); } catch (error) { /* Storage may be disabled. */ }
    }

    function callService(fn, args) {
      if (typeof fn !== 'function') return Promise.reject(new Error('Серверная операция не подключена.'));
      try { return Promise.resolve(fn.apply(null, args || [])); }
      catch (error) { return Promise.reject(error); }
    }

    function setNotice(message, type) {
      var notice = app.querySelector('[data-support-notice]');
      if (!notice) return;
      notice.hidden = !message;
      notice.className = 'cs-support-notice' + (type ? ' is-' + type : '');
      notice.textContent = message || '';
    }

    function setError(selector, message) {
      var element = app.querySelector(selector);
      if (element) element.textContent = message || '';
    }

    function setBusy(button, busy, busyText) {
      if (!button) return;
      if (busy) {
        button.dataset.originalText = button.textContent;
        button.disabled = true;
        if (busyText) button.textContent = busyText;
      } else {
        button.disabled = false;
        if (button.dataset.originalText) button.textContent = button.dataset.originalText;
        delete button.dataset.originalText;
      }
    }

    function navigate(path, options) {
      if (previewMode) {
        var previewUrl = new URL(window.location.href);
        previewUrl.searchParams.set('route', path);
        window.history.pushState({}, '', previewUrl.href);
        renderRoute();
        return true;
      }
      var navigation = services.navigate || (services.navigation && services.navigation.navigate);
      if (typeof navigation === 'function') {
        try { navigation(path, options || {}); return true; }
        catch (error) { setNotice(getErrorMessage(error, 'Маршрут поддержки пока не подключён в роутере сайта.'), 'error'); return false; }
      }
      if (window.CreditShieldRouter && typeof window.CreditShieldRouter.navigate === 'function') {
        try { window.CreditShieldRouter.navigate(path, options || {}); return true; }
        catch (error) { /* Preview uses the fallback history below. */ }
      }
      window.history.pushState({}, '', path);
      renderRoute();
      return true;
    }

    function saveListState() {
      var query = app.querySelector('[data-list-query]');
      var status = app.querySelector('[data-list-status]');
      listViewState = {
        query: query ? query.value : (listViewState.query || ''),
        status: status ? status.value : (listViewState.status || '')
      };
      writeJson(listStateKey, listViewState);
    }

    function rememberListReturn(focusKey) {
      saveListState();
      writeJson(returnStateKey, {
        state: listViewState,
        scrollY: window.scrollY || 0,
        focusKey: focusKey || 'list-query'
      });
    }

    function restoreListReturn() {
      var saved = readJson(returnStateKey, null);
      if (!saved) return;
      removeStorage(returnStateKey);
      window.requestAnimationFrame(function () {
        if (!active) return;
        window.scrollTo(0, Number(saved.scrollY) || 0);
        var focusTarget = null;
        if (saved.focusKey) {
          var candidates = app.querySelectorAll('[data-focus-key]');
          for (var i = 0; i < candidates.length; i += 1) {
            if (candidates[i].getAttribute('data-focus-key') === saved.focusKey) { focusTarget = candidates[i]; break; }
          }
        }
        if (!focusTarget && saved.focusKey && saved.focusKey.indexOf('ticket-') === 0) {
          focusTarget = app.querySelector('[data-focus-key="list-query"]');
        }
        if (focusTarget && typeof focusTarget.focus === 'function') {
          try { focusTarget.focus({ preventScroll: true }); } catch (error) { focusTarget.focus(); }
        }
      });
    }

    function routeLink(path, label, className, focusKey) {
      return '<a class="' + escapeHtml(className || 'cs-support-link') + '" href="' + escapeHtml(path) + '" data-support-route' +
        (focusKey ? ' data-focus-key="' + escapeHtml(focusKey) + '"' : '') + '>' + label + '</a>';
    }

    function pageHeader(eyebrow, title, action) {
      return '<div class="cs-support-page-header"><div class="cs-support-heading-copy"><p class="cs-support-eyebrow">' + escapeHtml(eyebrow || 'ЦЕНТР ПОМОЩИ') +
        '</p><h1>' + escapeHtml(title) + '</h1></div>' + (action || '') + '</div>';
    }

    function renderList() {
      currentRouteId = '';
      var saved = readJson(listStateKey, { query: '', status: '' });
      var returnState = readJson(returnStateKey, null);
      listViewState = returnState && returnState.state ? returnState.state : saved;
      app.innerHTML = pageHeader('ЦЕНТР ПОМОЩИ', 'Техническая поддержка') +
        '<div class="cs-support-notice" data-support-notice hidden role="status"></div>' +
        '<section class="cs-support-panel cs-support-list-panel" aria-labelledby="cs-support-list-title">' +
          '<div class="cs-support-panel-heading"><div><h2 id="cs-support-list-title">Обращения</h2><p>История ваших обращений в службу поддержки</p></div>' +
            '<a class="cs-support-button cs-support-button-primary" href="/support/new" data-support-route><span aria-hidden="true">＋</span> Создать обращение</a></div>' +
          '<div class="cs-support-filters"><label class="cs-support-search"><span class="cs-support-visually-hidden">Поиск по номеру или теме</span><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.8" cy="10.8" r="6.8"></circle><path d="m16 16 5 5"></path></svg><input data-list-query data-focus-key="list-query" type="search" autocomplete="off" placeholder="Поиск по номеру или теме" value="' + escapeHtml(listViewState.query || '') + '"></label>' +
            '<label class="cs-support-filter"><span class="cs-support-visually-hidden">Фильтр по статусу</span><select data-list-status data-focus-key="list-status" aria-label="Фильтр по статусу"><option value="">Все статусы</option>' + optionMarkup(STATUSES, listViewState.status || '') + '</select></label></div>' +
          '<div class="cs-support-list-feedback" data-list-feedback role="status" aria-live="polite">Загружаем обращения…</div>' +
          '<div class="cs-support-table-wrap" data-list-table hidden><table class="cs-support-table"><thead><tr><th scope="col">Номер</th><th scope="col">Тема</th><th scope="col">Приоритет</th><th scope="col">Статус</th><th scope="col">Обновлено</th><th scope="col"><span class="cs-support-visually-hidden">Открыть</span></th></tr></thead><tbody data-list-rows></tbody></table></div>' +
          '<div class="cs-support-mobile-list" data-list-cards hidden></div>' +
          '<div class="cs-support-panel-footer"><a href="/docs" data-route-link="external-docs">Документация API <span aria-hidden="true">↗</span></a><span class="cs-support-footer-note">Ответы поддержки отображаются в переписке</span></div>' +
        '</section>';

      var queryInput = app.querySelector('[data-list-query]');
      var statusInput = app.querySelector('[data-list-status]');
      var feedback = app.querySelector('[data-list-feedback]');
      var debounceTimer = null;
      function applyFilters() {
        saveListState();
        if (listLoadState === 'ready') drawList(listItems);
      }
      queryInput.addEventListener('input', function () {
        applyFilters();
        window.clearTimeout(debounceTimer);
        debounceTimer = window.setTimeout(loadList, 280);
      });
      statusInput.addEventListener('change', function () { applyFilters(); loadList(); });
      loadList();

      function drawList(items) {
        if (!active || !app.contains(feedback)) return;
        var query = String(queryInput.value || '').trim().replace(/^№\s*/, '').toLocaleLowerCase('ru');
        var status = statusInput.value;
        var filtered = (items || []).filter(function (item) {
          var record = normalizeTicket(item);
          var matchesQuery = !query || (record.number + ' ' + record.id + ' ' + record.subject).toLocaleLowerCase('ru').includes(query);
          return matchesQuery && (!status || record.status === status);
        }).sort(function (a, b) {
          var aa = new Date(valueOf(a, ['updatedAt', 'updated_at', 'lastMessageAt'], 0)).getTime() || 0;
          var bb = new Date(valueOf(b, ['updatedAt', 'updated_at', 'lastMessageAt'], 0)).getTime() || 0;
          return bb - aa;
        });
        var table = app.querySelector('[data-list-table]');
        var cards = app.querySelector('[data-list-cards]');
        if (!filtered.length) {
          table.hidden = true;
          cards.hidden = true;
          feedback.hidden = false;
          feedback.className = 'cs-support-list-feedback is-empty';
          feedback.textContent = listItems.length ? 'По заданным условиям обращений не найдено.' : 'Обращений пока нет.';
          return;
        }
        feedback.hidden = true;
        table.hidden = false;
        cards.hidden = false;
        var rows = filtered.map(function (item) {
          var ticket = normalizeTicket(item);
          var href = '/support/' + encodeURIComponent(ticket.id);
          var unread = ticket.unread ? '<span class="cs-support-unread-dot" aria-label="Есть непрочитанный ответ" title="Есть непрочитанный ответ"></span>' : '';
          return '<tr><td><a class="cs-support-ticket-number" href="' + escapeHtml(href) + '" data-support-route data-focus-key="ticket-' + escapeHtml(ticket.id) + '">' + unread + '<span>№ ' + escapeHtml(ticket.number) + '</span></a></td>' +
            '<td><a class="cs-support-subject" href="' + escapeHtml(href) + '" data-support-route data-focus-key="ticket-' + escapeHtml(ticket.id) + '">' + escapeHtml(ticket.subject) + '</a></td>' +
            '<td>' + priorityPill(ticket.priority) + '</td><td>' + statusPill(ticket.status) + '</td><td class="cs-support-updated">' + escapeHtml(formatDate(ticket.updatedAt, timeZone)) + '</td>' +
            '<td><a class="cs-support-row-arrow" href="' + escapeHtml(href) + '" data-support-route data-focus-key="ticket-' + escapeHtml(ticket.id) + '" aria-label="Открыть обращение № ' + escapeHtml(ticket.number) + '">›</a></td></tr>';
        }).join('');
        app.querySelector('[data-list-rows]').innerHTML = rows;
        cards.innerHTML = filtered.map(function (item) {
          var ticket = normalizeTicket(item);
          var href = '/support/' + encodeURIComponent(ticket.id);
          var unread = ticket.unread ? '<span class="cs-support-unread-label"><span class="cs-support-unread-dot" aria-hidden="true"></span>Новый ответ</span>' : '';
          return '<a class="cs-support-mobile-card" href="' + escapeHtml(href) + '" data-support-route data-focus-key="ticket-' + escapeHtml(ticket.id) + '">' +
            '<span class="cs-support-mobile-card-top"><strong>№ ' + escapeHtml(ticket.number) + '</strong>' + statusPill(ticket.status) + '</span>' +
            '<span class="cs-support-mobile-card-subject">' + escapeHtml(ticket.subject) + '</span>' +
            '<span class="cs-support-mobile-card-meta">' + priorityPill(ticket.priority) + '<span>Обновлено: ' + escapeHtml(formatDate(ticket.updatedAt, timeZone)) + '</span></span>' + unread +
            '<span class="cs-support-mobile-chevron" aria-hidden="true">›</span></a>';
        }).join('');
      }
    }

    function priorityPill(value) {
      var label = priorityLabel(value);
      var key = PRIORITY_LABELS[value] ? value : 'unknown';
      return '<span class="cs-support-priority is-' + escapeHtml(key) + '">' + escapeHtml(label) + '</span>';
    }

    function statusPill(value) {
      var code = normalizeStatus(value);
      return '<span class="cs-support-status is-' + escapeHtml(code || 'unknown') + '">' + escapeHtml(statusLabel(code)) + '</span>';
    }

    function loadList() {
      var feedback = app.querySelector('[data-list-feedback]');
      if (!feedback || !active) return Promise.resolve();
      if (activeController) activeController.abort();
      activeController = typeof AbortController === 'function' ? new AbortController() : null;
      var sequence = ++requestSequence;
      if (typeof support.list !== 'function') {
        listLoadState = 'unavailable';
        listItems = [];
        feedback.hidden = false;
        feedback.className = 'cs-support-list-feedback is-unavailable';
        feedback.textContent = 'Список обращений недоступен: серверная зависимость services.support.list не подключена.';
        var table = app.querySelector('[data-list-table]');
        var cards = app.querySelector('[data-list-cards]');
        if (table) table.hidden = true;
        if (cards) cards.hidden = true;
        if (readJson(returnStateKey, null)) restoreListReturn();
        return Promise.resolve();
      }
      listLoadState = 'loading';
      feedback.hidden = false;
      feedback.className = 'cs-support-list-feedback';
      feedback.textContent = 'Загружаем обращения…';
      var query = app.querySelector('[data-list-query]');
      var status = app.querySelector('[data-list-status]');
      var params = {
        query: query ? query.value.trim() : '',
        status: status && status.value ? status.value : null,
        sort: 'updated_desc',
        signal: activeController ? activeController.signal : undefined
      };
      return callService(support.list, [params]).then(function (response) {
        if (!active || sequence !== requestSequence) return;
        var items = Array.isArray(response) ? response : (response && Array.isArray(response.items) ? response.items : []);
        listLoadState = 'ready';
        listItems = items.filter(function (item) { return item && typeof item === 'object' && item.id != null; });
        var drawer = app.querySelector('[data-list-feedback]');
        if (drawer) drawer.className = 'cs-support-list-feedback';
        var redraw = app.querySelector('[data-list-query]');
        if (redraw) {
          var event = new Event('support:list-loaded');
          app.dispatchEvent(event);
          var normalizedQuery = String(redraw.value || '').trim().replace(/^№\s*/, '').toLocaleLowerCase('ru');
          var selectedStatus = app.querySelector('[data-list-status]').value;
          var visible = listItems.filter(function (item) {
            var ticket = normalizeTicket(item);
            return (!normalizedQuery || (ticket.id + ' ' + ticket.number + ' ' + ticket.subject).toLocaleLowerCase('ru').includes(normalizedQuery)) &&
              (!selectedStatus || ticket.status === selectedStatus);
          });
          // drawList is attached to the current list screen through its controls.
          var fakeInputEvent = new Event('input', { bubbles: true });
          if (visible.length === 0 && listItems.length > 0) {
            app.querySelector('[data-list-feedback]').hidden = false;
            app.querySelector('[data-list-feedback]').className = 'cs-support-list-feedback is-empty';
            app.querySelector('[data-list-feedback]').textContent = 'По заданным условиям обращений не найдено.';
            app.querySelector('[data-list-table]').hidden = true;
            app.querySelector('[data-list-cards]').hidden = true;
          } else if (visible.length === 0) {
            app.querySelector('[data-list-feedback]').hidden = false;
            app.querySelector('[data-list-feedback]').className = 'cs-support-list-feedback is-empty';
            app.querySelector('[data-list-feedback]').textContent = 'Обращений пока нет.';
            app.querySelector('[data-list-table]').hidden = true;
            app.querySelector('[data-list-cards]').hidden = true;
          } else {
            app.querySelector('[data-list-feedback]').hidden = true;
            app.querySelector('[data-list-table]').hidden = false;
            app.querySelector('[data-list-cards]').hidden = false;
            renderRowsFromCurrentList();
          }
          if (readJson(returnStateKey, null)) restoreListReturn();
          void fakeInputEvent;
        }
      }).catch(function (error) {
        if (!active || sequence !== requestSequence || (error && error.name === 'AbortError')) return;
        listLoadState = 'error';
        feedback.hidden = false;
        feedback.className = 'cs-support-list-feedback is-error';
        feedback.textContent = getErrorMessage(error, 'Не удалось загрузить список обращений.');
        var table = app.querySelector('[data-list-table]');
        var cards = app.querySelector('[data-list-cards]');
        if (table) table.hidden = true;
        if (cards) cards.hidden = true;
        if (readJson(returnStateKey, null)) restoreListReturn();
      });
    }

    function renderRowsFromCurrentList() {
      var rowsHost = app.querySelector('[data-list-rows]');
      var cardsHost = app.querySelector('[data-list-cards]');
      if (!rowsHost || !cardsHost) return;
      var queryInput = app.querySelector('[data-list-query]');
      var statusInput = app.querySelector('[data-list-status]');
      var query = String(queryInput.value || '').trim().replace(/^№\s*/, '').toLocaleLowerCase('ru');
      var status = statusInput.value;
      var filtered = listItems.filter(function (item) {
        var ticket = normalizeTicket(item);
        return (!query || (ticket.id + ' ' + ticket.number + ' ' + ticket.subject).toLocaleLowerCase('ru').includes(query)) &&
          (!status || ticket.status === status);
      }).sort(function (a, b) {
        var aa = new Date(valueOf(a, ['updatedAt', 'updated_at', 'lastMessageAt'], 0)).getTime() || 0;
        var bb = new Date(valueOf(b, ['updatedAt', 'updated_at', 'lastMessageAt'], 0)).getTime() || 0;
        return bb - aa;
      });
      rowsHost.innerHTML = filtered.map(function (item) {
        var ticket = normalizeTicket(item);
        var href = '/support/' + encodeURIComponent(ticket.id);
        var unread = ticket.unread ? '<span class="cs-support-unread-dot" aria-label="Есть непрочитанный ответ" title="Есть непрочитанный ответ"></span>' : '';
        return '<tr><td><a class="cs-support-ticket-number" href="' + escapeHtml(href) + '" data-support-route data-focus-key="ticket-' + escapeHtml(ticket.id) + '">' + unread + '<span>№ ' + escapeHtml(ticket.number) + '</span></a></td>' +
          '<td><a class="cs-support-subject" href="' + escapeHtml(href) + '" data-support-route data-focus-key="ticket-' + escapeHtml(ticket.id) + '">' + escapeHtml(ticket.subject) + '</a></td><td>' + priorityPill(ticket.priority) + '</td>' +
          '<td>' + statusPill(ticket.status) + '</td><td class="cs-support-updated">' + escapeHtml(formatDate(ticket.updatedAt, timeZone)) + '</td>' +
          '<td><a class="cs-support-row-arrow" href="' + escapeHtml(href) + '" data-support-route data-focus-key="ticket-' + escapeHtml(ticket.id) + '" aria-label="Открыть обращение № ' + escapeHtml(ticket.number) + '">›</a></td></tr>';
      }).join('');
      cardsHost.innerHTML = filtered.map(function (item) {
        var ticket = normalizeTicket(item);
        var href = '/support/' + encodeURIComponent(ticket.id);
        return '<a class="cs-support-mobile-card" href="' + escapeHtml(href) + '" data-support-route data-focus-key="ticket-' + escapeHtml(ticket.id) + '"><span class="cs-support-mobile-card-top"><strong>№ ' +
          escapeHtml(ticket.number) + '</strong>' + statusPill(ticket.status) + '</span><span class="cs-support-mobile-card-subject">' + escapeHtml(ticket.subject) +
          '</span><span class="cs-support-mobile-card-meta">' + priorityPill(ticket.priority) + '<span>Обновлено: ' + escapeHtml(formatDate(ticket.updatedAt, timeZone)) +
          '</span></span>' + (ticket.unread ? '<span class="cs-support-unread-label"><span class="cs-support-unread-dot" aria-hidden="true"></span>Новый ответ</span>' : '') +
          '<span class="cs-support-mobile-chevron" aria-hidden="true">›</span></a>';
      }).join('');
    }

    function readDraft(key) {
      var draft = readJson(key, null);
      return draft && typeof draft === 'object' ? draft : {};
    }

    function saveDraft(key, fields) {
      writeJson(key, Object.assign({ savedAt: new Date().toISOString() }, fields));
    }

    function isFileAllowed(file) {
      if (!file) return { ok: true };
      var policy = support.attachmentPolicy && typeof support.attachmentPolicy === 'object' ? support.attachmentPolicy : {};
      var mimeTypes = Array.isArray(policy.mimeTypes) ? policy.mimeTypes : ['image/png', 'image/jpeg', 'application/pdf'];
      var maxBytes = policy.maxBytes === undefined ? 5 * 1024 * 1024 : Number(policy.maxBytes);
      var maxFiles = policy.maxFiles === undefined ? 1 : Number(policy.maxFiles);
      if (!mimeTypes.length || !Number.isFinite(maxBytes) || maxBytes < 1 || !Number.isFinite(maxFiles) || maxFiles < 1) {
        return { ok: false, message: 'Прикрепление файлов сейчас недоступно.' };
      }
      if (mimeTypes.indexOf(file.type) === -1) return { ok: false, message: 'Формат файла не поддерживается. Допустимые типы: ' + mimeTypes.join(', ') + '.' };
      if (file.size > maxBytes) return { ok: false, message: 'Файл превышает установленный лимит ' + Math.round(maxBytes / 1024 / 1024 * 10) / 10 + ' МБ.' };
      return { ok: true };
    }

    function fileMeta(file) {
      if (!file) return '';
      var size = file.size < 1024 * 1024 ? Math.max(1, Math.round(file.size / 1024)) + ' КБ' : (file.size / 1024 / 1024).toFixed(1).replace('.', ',') + ' МБ';
      return '<span class="cs-support-file-chip"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3h7l5 5v13H7z"></path><path d="M14 3v6h5"></path></svg><span><strong>' + escapeHtml(file.name) + '</strong><small>' + size + '</small></span><button type="button" data-remove-file aria-label="Удалить файл">×</button></span>';
    }

    function filePickerMarkup(kind) {
      return '<div class="cs-support-attachments"><input class="cs-support-file-input" type="file" accept=".png,.jpg,.jpeg,.pdf,image/png,image/jpeg,application/pdf" data-file-input="' + kind + '">' +
        '<button class="cs-support-attach-button" type="button" data-pick-file="' + kind + '"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m21 11.5-8.8 8.8a5.5 5.5 0 0 1-7.8-7.8l9.1-9.1a3.7 3.7 0 0 1 5.2 5.2l-9.1 9.1a1.9 1.9 0 0 1-2.7-2.7l8.4-8.4"></path></svg>Прикрепить файл</button>' +
        '<div class="cs-support-selected-file" data-selected-file="' + kind + '"></div></div>';
    }

    function bindFilePicker(kind, onFile) {
      var input = app.querySelector('[data-file-input="' + kind + '"]');
      var picker = app.querySelector('[data-pick-file="' + kind + '"]');
      var selected = app.querySelector('[data-selected-file="' + kind + '"]');
      if (!input || !picker || !selected) return;
      picker.addEventListener('click', function () { input.click(); });
      input.addEventListener('change', function () {
        var file = input.files && input.files[0];
        if (!file) return;
        var result = isFileAllowed(file);
        if (!result.ok) {
          input.value = '';
          setError('[data-form-error]', result.message);
          setError('[data-reply-error]', result.message);
          return;
        }
        setError('[data-form-error]', '');
        setError('[data-reply-error]', '');
        onFile(file);
        selected.innerHTML = fileMeta(file);
      });
      selected.addEventListener('click', function (event) {
        if (!event.target.closest('[data-remove-file]')) return;
        input.value = '';
        selected.innerHTML = '';
        onFile(null);
      });
    }

    function renderNewForm() {
      currentRouteId = '';
      formFile = retainedFiles[createDraftKey] || null;
      createAttempt = readJson(createAttemptKey, null);
      createLocked = !!(createAttempt && createAttempt.locked === true);
      var draft = readDraft(createDraftKey);
      app.innerHTML = '<div class="cs-support-backline">' + routeLink('/support', '<span aria-hidden="true">←</span> К обращениям', 'cs-support-back-link') + '</div>' +
        pageHeader('ОБРАЩЕНИЯ', 'Новое обращение') +
        '<div class="cs-support-notice" data-support-notice hidden role="status"></div>' +
        '<section class="cs-support-panel cs-support-form-panel"><form data-create-form novalidate>' +
          '<div class="cs-support-form-grid"><label class="cs-support-field"><span>Категория <i>*</i></span><select name="category" required data-create-category>' + optionMarkup(CATEGORIES, draft.category || '', 'Выберите категорию') + '</select></label>' +
            '<label class="cs-support-field"><span>Приоритет <i>*</i></span><select name="priority" required data-create-priority>' + optionMarkup(PRIORITIES, draft.priority || 'normal') + '</select></label></div>' +
          '<label class="cs-support-field"><span>Тема <i>*</i></span><input name="subject" type="text" maxlength="160" required autocomplete="off" data-create-subject value="' + escapeHtml(draft.subject || '') + '" placeholder="Кратко опишите вопрос"></label>' +
          '<label class="cs-support-field"><span>Подробное описание <i>*</i></span><textarea name="description" rows="6" required maxlength="12000" data-create-description placeholder="Опишите ситуацию и укажите, что уже проверили…">' + escapeHtml(draft.description || '') + '</textarea></label>' +
          filePickerMarkup('create') +
          '<div class="cs-support-security-note"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M12 11v5M12 7.5v.1"></path></svg><span>Не указывайте данные заёмщиков, пароли и API-ключи.</span></div>' +
          '<p class="cs-support-form-error" data-form-error role="alert"></p>' +
          '<div class="cs-support-form-actions"><button class="cs-support-button cs-support-button-secondary" type="button" data-cancel-create>Отмена</button><button class="cs-support-button cs-support-button-primary" type="submit" data-submit-create>Отправить обращение</button></div>' +
        '</form></section>';

      var form = app.querySelector('[data-create-form]');
      var category = app.querySelector('[data-create-category]');
      var priority = app.querySelector('[data-create-priority]');
      var subject = app.querySelector('[data-create-subject]');
      var description = app.querySelector('[data-create-description]');
      function persist() {
        saveDraft(createDraftKey, { category: category.value, priority: priority.value, subject: subject.value, description: description.value });
      }
      form.addEventListener('input', persist);
      form.addEventListener('change', persist);
      bindFilePicker('create', function (file) {
        formFile = file;
        if (file) retainedFiles[createDraftKey] = file;
        else delete retainedFiles[createDraftKey];
        persist();
      });
      if (formFile) app.querySelector('[data-selected-file="create"]').innerHTML = fileMeta(formFile);
      if (createLocked) {
        setError('[data-form-error]', 'Результат предыдущей отправки не подтверждён. Не отправляйте обращение повторно. Сначала обновите список и проверьте, появилось ли оно.');
        app.querySelector('[data-submit-create]').disabled = true;
      }
      app.querySelector('[data-cancel-create]').addEventListener('click', function () {
        var dirty = !!(category.value || subject.value.trim() || description.value.trim() || formFile);
        if (dirty && !window.confirm('В форме есть несохранённый черновик. Отменить создание и удалить его?')) return;
        removeStorage(createDraftKey);
        delete retainedFiles[createDraftKey];
        navigate('/support');
      });
      form.addEventListener('submit', submitCreate);
      window.addEventListener('beforeunload', beforeUnloadHandler);
    }

    function beforeUnloadHandler(event) {
      var createDraft = readDraft(createDraftKey);
      var hasCreateDraft = !!(createDraft.subject || createDraft.description || formFile);
      var replyInput = app.querySelector('[data-reply-text]');
      var hasReplyDraft = !!(replyInput && replyInput.value.trim());
      if (hasCreateDraft || hasReplyDraft) {
        event.preventDefault();
        event.returnValue = '';
      }
    }

    function submitCreate(event) {
      event.preventDefault();
      if (formPending || createLocked) return;
      var category = app.querySelector('[data-create-category]').value;
      var priority = app.querySelector('[data-create-priority]').value;
      var subject = app.querySelector('[data-create-subject]').value;
      var description = app.querySelector('[data-create-description]').value;
      if (!category || !CATEGORIES.some(function (item) { return item.value === category; }) || !priority ||
          !subject.trim() || !description.trim()) {
        setError('[data-form-error]', 'Заполните категорию, приоритет, тему и подробное описание. Поля не могут состоять только из пробелов.');
        return;
      }
      if (typeof support.create !== 'function') {
        setError('[data-form-error]', 'Создание обращений недоступно: серверная зависимость services.support.create не подключена. Черновик сохранён.');
        return;
      }
      if (formFile && (!support.attachments || typeof support.attachments.upload !== 'function')) {
        setError('[data-form-error]', 'Загрузка файлов недоступна: серверная операция services.support.attachments.upload не подключена. Черновик и выбранный файл сохранены в этой вкладке.');
        return;
      }
      var payload = { category: category, priority: priority, subject: subject.trim(), description: description.trim() };
      var fingerprint = JSON.stringify({ payload: payload, file: formFile ? [formFile.name, formFile.size, formFile.type, formFile.lastModified] : null });
      if (!createAttempt || createAttempt.fingerprint !== fingerprint) {
        createAttempt = { fingerprint: fingerprint, key: makeIdempotencyKey(), attachmentId: null, locked: false };
        writeJson(createAttemptKey, createAttempt);
      }
      createAttempt.locked = true;
      writeJson(createAttemptKey, createAttempt);
      formPending = true;
      var submitButton = app.querySelector('[data-submit-create]');
      setBusy(submitButton, true, 'Отправляем…');
      setError('[data-form-error]', '');
      var uploadPromise = formFile && !createAttempt.attachmentId ? callService(support.attachments.upload, [formFile, {
        purpose: 'support_ticket', idempotencyKey: createAttempt.key + ':attachment'
      }]).then(function (result) {
        var attachmentId = result && (result.id || result.attachmentId);
        if (!attachmentId) throw Object.assign(new Error('Сервер не подтвердил загрузку вложения.'), { outcomeUnknown: true });
        createAttempt.attachmentId = String(attachmentId);
        writeJson(createAttemptKey, createAttempt);
      }) : Promise.resolve();
      uploadPromise.then(function () {
        var requestPayload = Object.assign({}, payload);
        if (createAttempt.attachmentId) requestPayload.attachmentIds = [createAttempt.attachmentId];
        return callService(support.create, [requestPayload, { idempotencyKey: createAttempt.key }]);
      }).then(function (result) {
        var created = result && (result.ticket || result.item || result.data || result);
        var id = created && (created.id || created.ticketId || created.supportTicketId);
        if (id == null || String(id).trim() === '') {
          createLocked = true;
          throw Object.assign(new Error('Сервер принял запрос, но не вернул идентификатор обращения. Не отправляйте форму повторно. Обновите список и проверьте, появилось ли обращение.'), { outcomeUnknown: true });
        }
        formPending = false;
        removeStorage(createDraftKey);
        removeStorage(createAttemptKey);
        delete retainedFiles[createDraftKey];
        createAttempt = null;
        window.removeEventListener('beforeunload', beforeUnloadHandler);
        navigate('/support/' + encodeURIComponent(String(id)));
      }).catch(function (error) {
        formPending = false;
        if (isUnknownOutcome(error)) {
          createLocked = true;
          if (createAttempt) { createAttempt.locked = true; writeJson(createAttemptKey, createAttempt); }
        } else if (createAttempt) {
          createAttempt.locked = false;
          writeJson(createAttemptKey, createAttempt);
        }
        setBusy(submitButton, false);
        if (createLocked && submitButton) submitButton.disabled = true;
        setError('[data-form-error]', getErrorMessage(error, 'Не удалось подтвердить отправку. Текст черновика сохранён.') +
          (createLocked ? ' Не повторяйте отправку автоматически. Проверьте список обращений перед следующим действием.' : ' Текст черновика сохранён.'));
      });
    }

    function renderThread(ticketId) {
      currentRouteId = ticketId;
      var draftKey = storagePrefix + 'draft:reply:' + encodeURIComponent(ticketId);
      replyFile = retainedFiles[draftKey] || null;
      var persistedReplyAttempt = readJson(storagePrefix + 'attempt:reply:' + encodeURIComponent(ticketId), null);
      replyAttempt = persistedReplyAttempt;
      replyLocked = !!(persistedReplyAttempt && persistedReplyAttempt.locked === true);
      reopenAttempt = readJson(storagePrefix + 'attempt:reopen:' + encodeURIComponent(ticketId), null);
      reopenLocked = !!(reopenAttempt && reopenAttempt.locked === true);
      ratingAttempt = readJson(storagePrefix + 'attempt:rating:' + encodeURIComponent(ticketId), null);
      ratingLocked = !!(ratingAttempt && ratingAttempt.locked === true);
      actionPending = false;
      app.innerHTML = '<div class="cs-support-backline">' + routeLink('/support', '<span aria-hidden="true">←</span> К обращениям', 'cs-support-back-link') + '</div>' +
        pageHeader('ЦЕНТР ПОМОЩИ', 'Обращение') +
        '<div class="cs-support-notice" data-support-notice hidden role="status"></div>' +
        '<div class="cs-support-thread-loading" data-thread-loading role="status">Загружаем обращение…</div>';
      loadThread(ticketId, draftKey);
    }

    function loadThread(ticketId, draftKey) {
      if (activeController) activeController.abort();
      activeController = typeof AbortController === 'function' ? new AbortController() : null;
      var sequence = ++requestSequence;
      if (typeof support.get !== 'function') {
        showThreadError('Карточка обращения недоступна: серверная зависимость services.support.get не подключена.');
        return;
      }
      callService(support.get, [ticketId, { signal: activeController ? activeController.signal : undefined }]).then(function (response) {
        if (!active || sequence !== requestSequence) return null;
        var ticket = response && (response.ticket || response.item || response.data || response);
        if (!ticket || String(ticket.id || ticket.ticketId || ticket.supportTicketId || '') !== String(ticketId)) {
          throw new Error('Обращение не найдено или недоступно этой организации.');
        }
        markTicketRead(ticketId);
        if (support.messages && typeof support.messages.list === 'function') {
          return callService(support.messages.list, [ticketId, { signal: activeController ? activeController.signal : undefined }]).then(function (messageResponse) {
            return { ticket: ticket, messages: Array.isArray(messageResponse) ? messageResponse : (messageResponse && Array.isArray(messageResponse.items) ? messageResponse.items : []) };
          });
        }
        if (Array.isArray(ticket.messages)) return { ticket: ticket, messages: ticket.messages };
        return { ticket: ticket, messages: null };
      }).then(function (result) {
        if (!result || !active || sequence !== requestSequence) return;
        renderThreadContent(result.ticket, result.messages, draftKey);
      }).catch(function (error) {
        if (!active || sequence !== requestSequence || (error && error.name === 'AbortError')) return;
        showThreadError(getErrorMessage(error, 'Не удалось загрузить обращение.'));
      });
    }

    function markTicketRead(ticketId) {
      var mark = typeof support.markRead === 'function' ? support.markRead :
        (support.messages && typeof support.messages.markRead === 'function' ? support.messages.markRead : null);
      if (!mark) return;
      callService(mark, [ticketId]).catch(function () { /* Reading remains safe if the optional receipt is unavailable. */ });
    }

    function showThreadError(message) {
      app.innerHTML = '<div class="cs-support-backline">' + routeLink('/support', '<span aria-hidden="true">←</span> К обращениям', 'cs-support-back-link') + '</div>' +
        pageHeader('ЦЕНТР ПОМОЩИ', 'Обращение') + '<div class="cs-support-notice is-error" role="alert">' + escapeHtml(message) + '</div>';
    }

    function renderMessage(message, ticketId) {
      if (!message || message.userVisible !== true) return '';
      var author = message.author && typeof message.author === 'object' ? message.author : {};
      var authorName = author.displayName || author.name || message.authorName || (author.type === 'support' ? 'Команда CreditShield' : 'Участник обращения');
      var isTeam = author.type === 'support' || author.role === 'support' || author.role === 'agent' || message.authorType === 'support';
      var body = valueOf(message, ['body', 'text', 'content'], '');
      var messageId = String(message.id || '');
      var attachments = Array.isArray(message.attachments) ? message.attachments.filter(function (item) {
        return item && item.userVisible === true && item.accessible === true && item.id != null;
      }) : [];
      return '<article class="cs-support-message ' + (isTeam ? 'is-team' : 'is-user') + '"><div class="cs-support-message-heading"><span class="cs-support-message-avatar" aria-hidden="true">' +
        (isTeam ? '<svg viewBox="0 0 24 24"><path d="M12 2 20 6v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6z"></path><path d="m8.5 12 2.2 2.2 4.8-5"></path></svg>' : escapeHtml(authorName.slice(0, 2).toLocaleUpperCase('ru'))) + '</span>' +
        '<span class="cs-support-message-author"><strong>' + escapeHtml(authorName) + '</strong><time datetime="' + escapeHtml(message.createdAt || message.created_at || '') + '">' + escapeHtml(formatDate(message.createdAt || message.created_at, timeZone)) + '</time></span></div>' +
        '<p class="cs-support-message-body">' + escapeHtml(body).replace(/\n/g, '<br>') + '</p>' +
        (attachments.length ? '<div class="cs-support-message-files">' + attachments.map(function (attachment) {
          return '<button class="cs-support-attachment-link" type="button" data-download-attachment data-message-id="' + escapeHtml(messageId) + '" data-attachment-id="' + escapeHtml(attachment.id) + '" data-ticket-id="' + escapeHtml(ticketId) + '"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3h7l5 5v13H7z"></path><path d="M14 3v6h5"></path></svg><span>' + escapeHtml(attachment.fileName || attachment.name || 'Вложение') + '</span><span aria-hidden="true">↓</span></button>';
        }).join('') + '</div>' : '') + '</article>';
    }

    function renderThreadContent(ticket, messages, draftKey) {
      var normalized = normalizeTicket(ticket);
      var number = valueOf(ticket, ['number', 'ticketNumber', 'displayNumber'], normalized.number);
      var author = ticket.author && typeof ticket.author === 'object' ? ticket.author : {};
      var authorName = author.displayName || author.name || ticket.authorName || 'Не указан';
      var status = normalizeStatus(ticket.status || ticket.state);
      var related = ticket.relatedRequest && typeof ticket.relatedRequest === 'object' ? ticket.relatedRequest : null;
      var relatedLink = related && related.accessGranted === true && related.id != null
        ? '<div class="cs-support-detail-row"><span>Связанный запрос</span><a class="cs-support-related-link" href="/requests/' + encodeURIComponent(String(related.id)) + '" data-route-link="request">' + escapeHtml(related.number || related.id) + ' <span aria-hidden="true">↗</span></a></div>' : '';
      var messageHistoryAvailable = Array.isArray(messages);
      var visibleMessages = messageHistoryAvailable ? messages.filter(function (message) { return message && message.userVisible === true; }) : [];
      visibleMessages.sort(function (a, b) {
        return (new Date(a.createdAt || a.created_at || 0).getTime() || 0) - (new Date(b.createdAt || b.created_at || 0).getTime() || 0);
      });
      var canReply = ticket.canReply === true && status !== 'closed' && status !== 'resolved';
      var canResolve = ticket.canResolve === true && typeof support.resolve === 'function';
      var canReopen = ticket.canReopen === true && typeof support.reopen === 'function';
      var canRate = status === 'resolved' && ticket.canRate === true && typeof support.rate === 'function' && !ticket.rating && !(ticket.satisfaction && ticket.satisfaction.rating);
      var replyDraft = readDraft(draftKey);
      var categoryValue = valueOf(ticket, ['category', 'categoryCode'], '');
      var priorityValue = valueOf(ticket, ['priority'], '');
      app.innerHTML = '<div class="cs-support-thread-title"><div><div class="cs-support-backline">' + routeLink('/support', '<span aria-hidden="true">←</span> К обращениям', 'cs-support-back-link') + '</div>' +
        '<p class="cs-support-eyebrow">ЦЕНТР ПОМОЩИ</p><div class="cs-support-title-line"><h1>Обращение № ' + escapeHtml(number) + '</h1>' + statusPill(status) + '</div><h2 class="cs-support-ticket-subject">' + escapeHtml(normalized.subject) + '</h2></div></div>' +
        '<div class="cs-support-notice" data-support-notice hidden role="status"></div>' +
        '<div class="cs-support-thread-grid"><section class="cs-support-panel cs-support-conversation" aria-labelledby="cs-support-conversation-title"><h2 id="cs-support-conversation-title">Переписка</h2>' +
          (visibleMessages.length ? '<div class="cs-support-message-list" data-message-list>' + visibleMessages.map(function (message) { return renderMessage(message, normalized.id); }).join('') + '</div>' :
            '<div class="cs-support-empty-history">' + (messageHistoryAvailable ? 'Сообщений, доступных для просмотра, пока нет.' : 'История переписки недоступна: серверная зависимость services.support.messages.list не подключена.') + '</div>') +
          (canReply ? '<form class="cs-support-reply-form" data-reply-form novalidate><label class="cs-support-field"><span class="cs-support-visually-hidden">Ваш ответ</span><textarea data-reply-text rows="3" maxlength="12000" placeholder="Напишите ответ…">' + escapeHtml(replyDraft.text || '') + '</textarea></label>' +
            filePickerMarkup('reply') + '<p class="cs-support-form-error" data-reply-error role="alert"></p><div class="cs-support-reply-actions"><span>Черновик сохраняется в этой вкладке</span><button class="cs-support-button cs-support-button-primary" type="submit" data-send-reply>Отправить</button></div></form>' :
            '<div class="cs-support-readonly-note">Ответить на это обращение нельзя: оно закрыто или сервер не разрешил отправку сообщений.</div>') +
          '</section><aside class="cs-support-panel cs-support-details" aria-labelledby="cs-support-details-title"><h2 id="cs-support-details-title">Данные обращения</h2>' +
            '<div class="cs-support-detail-row"><span>Категория</span><strong>' + escapeHtml(categoryLabel(categoryValue)) + '</strong></div>' +
            '<div class="cs-support-detail-row"><span>Приоритет</span>' + priorityPill(priorityValue) + '</div>' +
            '<div class="cs-support-detail-row"><span>Автор</span><strong>' + escapeHtml(authorName) + '</strong></div>' + relatedLink +
            '<div class="cs-support-detail-actions">' + (canResolve ? '<button class="cs-support-button cs-support-button-outline" type="button" data-resolve>Отметить как решённое</button>' : '') +
              (canReopen ? '<button class="cs-support-button cs-support-button-outline" type="button" data-show-reopen>Открыть повторно</button>' : '') +
              (canRate ? '<div class="cs-support-rating" data-rating-box><label for="cs-support-rating">Оцените поддержку</label><select id="cs-support-rating" data-rating-value><option value="">Выберите оценку</option><option value="5">5 — Отлично</option><option value="4">4 — Хорошо</option><option value="3">3 — Нормально</option><option value="2">2 — Плохо</option><option value="1">1 — Очень плохо</option></select><button class="cs-support-button cs-support-button-primary" type="button" data-submit-rating>Отправить оценку</button></div>' : '') +
              (ticket.rating || (ticket.satisfaction && ticket.satisfaction.rating) ? '<p class="cs-support-rating-done">Ваша оценка: ' + escapeHtml(ticket.rating || ticket.satisfaction.rating) + ' из 5</p>' : '') +
            '</div><form class="cs-support-reopen-form" data-reopen-form hidden novalidate><label class="cs-support-field"><span>Почему нужно открыть обращение повторно? <i>*</i></span><textarea rows="4" maxlength="4000" data-reopen-reason placeholder="Опишите, что осталось нерешённым…"></textarea></label><p class="cs-support-form-error" data-reopen-error role="alert"></p><div class="cs-support-reopen-actions"><button class="cs-support-button cs-support-button-secondary" type="button" data-cancel-reopen>Отмена</button><button class="cs-support-button cs-support-button-primary" type="submit" data-submit-reopen>Отправить пояснение</button></div></form>' +
          '</aside></div>';

      bindFilePicker('reply', function (file) {
        replyFile = file;
        if (file) retainedFiles[draftKey] = file;
        else delete retainedFiles[draftKey];
        persistReplyDraft(draftKey);
      });
      if (replyFile) app.querySelector('[data-selected-file="reply"]').innerHTML = fileMeta(replyFile);
      var replyText = app.querySelector('[data-reply-text]');
      if (replyText) {
        replyText.addEventListener('input', function () { persistReplyDraft(draftKey); });
        app.querySelector('[data-reply-form]').addEventListener('submit', function (event) { submitReply(event, normalized.id, draftKey); });
        if (replyLocked) {
          setError('[data-reply-error]', 'Результат предыдущей отправки не подтверждён. Не отправляйте ответ повторно. Сначала обновите переписку и проверьте, появился ли ответ.');
          app.querySelector('[data-send-reply]').disabled = true;
        }
      }
      var resolveButton = app.querySelector('[data-resolve]');
      if (resolveButton) {
        resolveButton.addEventListener('click', function () { resolveTicket(normalized.id, draftKey); });
        var savedResolve = readJson(storagePrefix + 'attempt:resolve:' + encodeURIComponent(normalized.id), null);
        resolveLocked = !!(savedResolve && savedResolve.locked === true);
        if (resolveLocked) {
          resolveButton.disabled = true;
          resolveButton.textContent = 'Проверьте статус обращения';
        }
      }
      var reopenButton = app.querySelector('[data-show-reopen]');
      if (reopenButton) {
        var savedReopen = readJson(storagePrefix + 'attempt:reopen:' + encodeURIComponent(normalized.id), null);
        reopenLocked = !!(savedReopen && savedReopen.locked === true);
        if (reopenLocked) {
          reopenButton.disabled = true;
          reopenButton.textContent = 'Проверьте статус обращения';
        }
        reopenButton.addEventListener('click', function () { app.querySelector('[data-reopen-form]').hidden = false; app.querySelector('[data-reopen-reason]').focus(); });
      }
      var reopenForm = app.querySelector('[data-reopen-form]');
      if (reopenForm) {
        reopenForm.addEventListener('submit', function (event) { submitReopen(event, normalized.id); });
        app.querySelector('[data-cancel-reopen]').addEventListener('click', function () { reopenForm.hidden = true; app.querySelector('[data-reopen-reason]').value = ''; });
        if (reopenLocked) {
          setError('[data-reopen-error]', 'Результат предыдущего запроса не подтверждён. Не отправляйте его повторно. Сначала обновите обращение.');
          app.querySelector('[data-submit-reopen]').disabled = true;
        }
      }
      var rateButton = app.querySelector('[data-submit-rating]');
      if (rateButton) {
        rateButton.addEventListener('click', function () { submitRating(normalized.id); });
        if (ratingLocked) {
          rateButton.disabled = true;
          setNotice('Результат предыдущей отправки оценки не подтверждён. Не отправляйте её повторно, сначала обновите обращение.', 'error');
        }
      }
      app.querySelectorAll('[data-download-attachment]').forEach(function (button) {
        button.addEventListener('click', function () { downloadAttachment(button); });
      });
      window.addEventListener('beforeunload', beforeUnloadHandler);
    }

    function persistReplyDraft(key) {
      var input = app.querySelector('[data-reply-text]');
      if (!input) return;
      saveDraft(key, { text: input.value });
    }

    function submitReply(event, ticketId, draftKey) {
      event.preventDefault();
      if (formPending || replyLocked) return;
      if (!support.messages || typeof support.messages.send !== 'function') {
        setError('[data-reply-error]', 'Отправка ответа недоступна: серверная зависимость services.support.messages.send не подключена. Черновик сохранён.');
        return;
      }
      if (replyFile && (!support.attachments || typeof support.attachments.upload !== 'function')) {
        setError('[data-reply-error]', 'Загрузка файлов недоступна: подключите services.support.attachments.upload.');
        return;
      }
      var input = app.querySelector('[data-reply-text]');
      var text = input ? input.value : '';
      if (!text.trim()) {
        setError('[data-reply-error]', 'Введите текст ответа.');
        if (input) input.focus();
        return;
      }
      var fingerprint = JSON.stringify({ text: text.trim(), file: replyFile ? [replyFile.name, replyFile.size, replyFile.type, replyFile.lastModified] : null });
      var replyAttemptKey = storagePrefix + 'attempt:reply:' + encodeURIComponent(ticketId);
      if (!replyAttempt || replyAttempt.fingerprint !== fingerprint) {
        replyAttempt = { fingerprint: fingerprint, key: makeIdempotencyKey(), attachmentId: null, locked: false };
        writeJson(replyAttemptKey, replyAttempt);
      }
      replyAttempt.locked = true;
      writeJson(replyAttemptKey, replyAttempt);
      formPending = true;
      var button = app.querySelector('[data-send-reply]');
      setBusy(button, true, 'Отправляем…');
      setError('[data-reply-error]', '');
      var upload = replyFile && !replyAttempt.attachmentId ? callService(support.attachments.upload, [replyFile, {
        purpose: 'support_message', ticketId: ticketId, idempotencyKey: replyAttempt.key + ':attachment'
      }]).then(function (result) {
        var id = result && (result.id || result.attachmentId);
        if (!id) throw Object.assign(new Error('Сервер не подтвердил загрузку вложения.'), { outcomeUnknown: true });
        replyAttempt.attachmentId = String(id);
        writeJson(replyAttemptKey, replyAttempt);
      }) : Promise.resolve();
      upload.then(function () {
        var payload = { text: text.trim() };
        if (replyAttempt.attachmentId) payload.attachmentIds = [replyAttempt.attachmentId];
        return callService(support.messages.send, [ticketId, payload, { idempotencyKey: replyAttempt.key }]);
      }).then(function () {
        formPending = false;
        removeStorage(draftKey);
        delete retainedFiles[draftKey];
        removeStorage(replyAttemptKey);
        replyAttempt = null;
        replyFile = null;
        loadThread(ticketId, draftKey);
      }).catch(function (error) {
        formPending = false;
        if (isUnknownOutcome(error)) {
          replyLocked = true;
          if (replyAttempt) { replyAttempt.locked = true; writeJson(replyAttemptKey, replyAttempt); }
        } else if (replyAttempt) {
          replyAttempt.locked = false;
          writeJson(replyAttemptKey, replyAttempt);
        }
        setBusy(button, false);
        if (replyLocked && button) button.disabled = true;
        setError('[data-reply-error]', getErrorMessage(error, 'Не удалось отправить ответ. Черновик сохранён.') +
          (replyLocked ? ' Результат не подтверждён. Не отправляйте повторно; сначала обновите обращение.' : ' Текст черновика сохранён.'));
      });
    }

    function resolveTicket(ticketId, draftKey) {
      if (actionPending || resolveLocked || typeof support.resolve !== 'function') return;
      var draft = readDraft(draftKey);
      var warning = draft.text ? ' Черновик ответа останется сохранённым, но не будет отправлен.' : '';
      if (!window.confirm('Отметить обращение как решённое?' + warning)) return;
      actionPending = true;
      var button = app.querySelector('[data-resolve]');
      setBusy(button, true, 'Сохраняем…');
      var resolveKey = makeIdempotencyKey();
      var resolveAttemptKey = storagePrefix + 'attempt:resolve:' + encodeURIComponent(ticketId);
      writeJson(resolveAttemptKey, { key: resolveKey, locked: true });
      callService(support.resolve, [ticketId, {}, { idempotencyKey: resolveKey }]).then(function () {
        actionPending = false;
        removeStorage(resolveAttemptKey);
        loadThread(ticketId, draftKey);
      }).catch(function (error) {
        actionPending = false;
        if (isUnknownOutcome(error)) {
          resolveLocked = true;
          writeJson(resolveAttemptKey, { key: resolveKey, locked: true });
        } else {
          resolveLocked = false;
          removeStorage(resolveAttemptKey);
        }
        setBusy(button, false);
        if (resolveLocked && button) { button.disabled = true; button.textContent = 'Проверьте статус обращения'; }
        setNotice(getErrorMessage(error, 'Не удалось изменить статус обращения.'), 'error');
      });
    }

    function submitRating(ticketId) {
      if (actionPending || ratingLocked || typeof support.rate !== 'function') return;
      var value = Number(app.querySelector('[data-rating-value]').value);
      if (![1, 2, 3, 4, 5].includes(value)) {
        setNotice('Выберите оценку от 1 до 5.', 'error');
        return;
      }
      actionPending = true;
      var button = app.querySelector('[data-submit-rating]');
      setBusy(button, true, 'Отправляем…');
      var ratingAttemptKey = storagePrefix + 'attempt:rating:' + encodeURIComponent(ticketId);
      if (!ratingAttempt || ratingAttempt.rating !== value) ratingAttempt = { rating: value, key: makeIdempotencyKey(), locked: false };
      ratingAttempt.locked = true;
      writeJson(ratingAttemptKey, ratingAttempt);
      callService(support.rate, [ticketId, { rating: value }, { idempotencyKey: ratingAttempt.key }]).then(function () {
        actionPending = false;
        removeStorage(ratingAttemptKey);
        ratingAttempt = null;
        loadThread(ticketId, storagePrefix + 'draft:reply:' + encodeURIComponent(ticketId));
      }).catch(function (error) {
        actionPending = false;
        if (isUnknownOutcome(error)) {
          ratingLocked = true;
          ratingAttempt.locked = true;
          writeJson(ratingAttemptKey, ratingAttempt);
        } else {
          ratingLocked = false;
          ratingAttempt.locked = false;
          writeJson(ratingAttemptKey, ratingAttempt);
        }
        setBusy(button, false);
        if (ratingLocked && button) button.disabled = true;
        setNotice(getErrorMessage(error, 'Не удалось сохранить оценку.'), 'error');
      });
    }

    function submitReopen(event, ticketId) {
      event.preventDefault();
      if (actionPending || reopenLocked || typeof support.reopen !== 'function') return;
      var reason = app.querySelector('[data-reopen-reason]').value;
      if (!reason.trim()) {
        setError('[data-reopen-error]', 'Добавьте пояснение: что осталось нерешённым?');
        return;
      }
      actionPending = true;
      var button = app.querySelector('[data-submit-reopen]');
      setBusy(button, true, 'Отправляем…');
      var reopenAttemptKey = storagePrefix + 'attempt:reopen:' + encodeURIComponent(ticketId);
      if (!reopenAttempt || reopenAttempt.reason !== reason.trim()) {
        reopenAttempt = { reason: reason.trim(), key: makeIdempotencyKey() };
      }
      reopenAttempt.locked = true;
      writeJson(reopenAttemptKey, reopenAttempt);
      callService(support.reopen, [ticketId, { reason: reason.trim() }, { idempotencyKey: reopenAttempt.key }]).then(function () {
        actionPending = false;
        removeStorage(reopenAttemptKey);
        reopenAttempt = null;
        loadThread(ticketId, storagePrefix + 'draft:reply:' + encodeURIComponent(ticketId));
      }).catch(function (error) {
        actionPending = false;
        if (isUnknownOutcome(error)) {
          reopenLocked = true;
          writeJson(reopenAttemptKey, { reason: reason.trim(), key: reopenAttempt.key, locked: true });
        } else {
          reopenLocked = false;
          reopenAttempt.locked = false;
          writeJson(reopenAttemptKey, reopenAttempt);
        }
        setBusy(button, false);
        if (reopenLocked && button) button.disabled = true;
        setError('[data-reopen-error]', getErrorMessage(error, 'Не удалось повторно открыть обращение. Пояснение сохраните и проверьте состояние обращения.'));
      });
    }

    function downloadAttachment(button) {
      if (!support.attachments || typeof support.attachments.download !== 'function') {
        setNotice('Скачивание вложений недоступно: серверная операция attachments.download не подключена.', 'error');
        return;
      }
      if (button.disabled) return;
      button.disabled = true;
      var ticketId = button.getAttribute('data-ticket-id');
      var messageId = button.getAttribute('data-message-id');
      var attachmentId = button.getAttribute('data-attachment-id');
      callService(support.attachments.download, [ticketId, messageId, attachmentId]).then(function (result) {
        var blob = result instanceof Blob ? result : result && result.blob;
        var url = result && result.url;
        if (blob instanceof Blob) url = URL.createObjectURL(blob);
        if (!url) throw new Error('Сервер не вернул доступный файл.');
        var anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = (result && result.fileName) || 'attachment';
        anchor.rel = 'noopener';
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        if (blob instanceof Blob) window.setTimeout(function () { URL.revokeObjectURL(url); }, 10000);
      }).catch(function (error) {
        setNotice(getErrorMessage(error, 'Не удалось получить вложение. Проверьте права доступа.'), 'error');
      }).finally(function () { button.disabled = false; });
    }

    function renderRoute() {
      if (!active) return;
      var path = currentPath();
      if (path === '/support' || path === '/') {
        renderList();
      } else if (path === '/support/new') {
        renderNewForm();
      } else if (path.indexOf('/support/') === 0) {
        var id = decodeURIComponent(path.slice('/support/'.length));
        if (!id || id === 'new') renderNewForm();
        else renderThread(id);
      } else {
        renderList();
      }
    }

    function onRouteClick(event) {
      var link = event.target.closest('a[data-support-route]');
      if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      var href = link.getAttribute('href');
      if (!href || href.charAt(0) !== '/') return;
      event.preventDefault();
      var path = new URL(href, window.location.origin).pathname;
      if (path.indexOf('/support/') === 0 && path !== '/support/new') {
        rememberListReturn(link.getAttribute('data-focus-key') || 'list-query');
      }
      if (path === '/support' && currentRouteId) {
        // The list state is restored after the router remounts the module.
      }
      navigate(path);
    }

    function onPopState() { renderRoute(); }

    function onContextChanged() {
      if (activeController) activeController.abort();
      requestSequence += 1;
      app.innerHTML = '<div class="cs-support-notice is-error" role="alert">Контекст организации изменился. Откройте раздел поддержки заново, чтобы загрузить данные текущей организации.</div>';
    }

    app.addEventListener('click', onRouteClick);
    window.addEventListener('popstate', onPopState);
    window.addEventListener('creditshield:organization-changed', onContextChanged);
    window.addEventListener('creditshield:context-changed', onContextChanged);
    renderRoute();

    return {
      refresh: function () { if (currentRouteId) loadThread(currentRouteId, storagePrefix + 'draft:reply:' + encodeURIComponent(currentRouteId)); else loadList(); },
      destroy: function () {
        if (!active) return;
        active = false;
        if (activeController) activeController.abort();
        window.removeEventListener('popstate', onPopState);
        window.removeEventListener('creditshield:organization-changed', onContextChanged);
        window.removeEventListener('creditshield:context-changed', onContextChanged);
        window.removeEventListener('beforeunload', beforeUnloadHandler);
        app.removeEventListener('click', onRouteClick);
        if (root.classList.contains('cs-page--support')) root.classList.remove('cs-page--support');
        root.replaceChildren();
      }
    };
  }

  window.CreditShieldPages.support = { mount: mount };

  function autoMount() {
    var root = document.querySelector('[data-support-root]');
    if (root && !root.__creditShieldSupportMounted) {
      root.__creditShieldSupportMounted = window.CreditShieldPages.support.mount(root, window.CreditShieldServices || {});
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', autoMount, { once: true });
  else autoMount();
})(window, document);
