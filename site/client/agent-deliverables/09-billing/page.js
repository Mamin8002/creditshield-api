(function (window, document) {
  'use strict';

  var MONTHS = [
    'январь', 'февраль', 'март', 'апрель', 'май', 'июнь',
    'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'
  ];
  var STATUS = {
    due: { label: 'К оплате', tone: 'due' },
    payable: { label: 'К оплате', tone: 'due' },
    unpaid: { label: 'К оплате', tone: 'due' },
    paid: { label: 'Оплачен', tone: 'paid' },
    overdue: { label: 'Просрочен', tone: 'overdue' },
    forming: { label: 'Формируется', tone: 'forming' },
    processing: { label: 'Формируется', tone: 'forming' }
  };
  var PERMISSIONS = [
    { key: 'viewFinancials', permission: 'billing.financials.read', methods: ['canViewFinancials'], flags: ['canViewFinancials', 'viewFinancials'] },
    { key: 'viewContract', permission: 'billing.contract.read', methods: ['canViewContract'], flags: ['canViewContract', 'viewContract'] },
    { key: 'viewDetails', permission: 'billing.details.read', methods: ['canViewAccrualDetails', 'canViewDetails'], flags: ['canViewAccrualDetails', 'canViewDetails', 'viewDetails'] },
    { key: 'download', permission: 'billing.documents.download', methods: ['canDownloadDocuments', 'canDownload'], flags: ['canDownloadDocuments', 'canDownload', 'downloadDocuments'] }
  ];

  var ICONS = {
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18"/>',
    bell: '<path d="M18 9a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9ZM10 21h4"/>',
    check: '<path d="m5 12 4 4L19 6"/>',
    file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
    download: '<path d="M12 3v12m-5-5 5 5 5-5M4 20h16"/>',
    arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    refresh: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M5.5 9A7 7 0 0 1 18 6l2 1M4 17l2 1a7 7 0 0 0 12.5-3"/>'
  };

  function icon(name, className) {
    return '<svg class="' + (className || '') + '" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><g>' + (ICONS[name] || '') + '</g></svg>';
  }

  function markup() {
    return [
      '<div class="cs-page--billing" data-billing-page>',
      '  <header class="cs-billing__topbar">',
      '    <div class="cs-billing__service" data-service-state><span class="cs-billing__service-dot" aria-hidden="true"></span><span data-service-label>Статус сервиса не получен</span></div>',
      '    <button class="cs-billing__refresh-button" type="button" data-refresh>' + icon('refresh') + '<span>Обновить</span></button>',
      '    <button class="cs-billing__icon-button" type="button" data-notifications aria-label="Уведомления" title="Уведомления" hidden>' + icon('bell') + '<span data-notification-count hidden></span></button>',
      '  </header>',
      '  <div class="cs-billing__heading-row">',
      '    <div><h1>Тариф и платежи</h1><p class="cs-billing__subtitle">Начисления и документы вашей организации</p></div>',
      '    <label class="cs-billing__month">' + icon('calendar') + '<span class="cs-billing__sr-only">Расчётный месяц</span><select data-month disabled aria-label="Расчётный месяц"><option>Загрузка периодов…</option></select></label>',
      '  </div>',
      '  <div class="cs-billing__notice" data-notice role="status" aria-live="polite" hidden></div>',
      '  <div class="cs-billing__pair" aria-live="polite">',
      '    <section class="cs-billing__card cs-billing__tariff" aria-labelledby="cs-billing-tariff-title">',
      '      <div class="cs-billing__card-heading"><h2 id="cs-billing-tariff-title">Индивидуальный тариф</h2><span class="cs-billing__tag" data-tariff-status hidden></span></div>',
      '      <div class="cs-billing__price-line"><strong data-tariff-rate>—</strong><span data-tariff-unit>за оплачиваемую единицу</span></div>',
      '      <p class="cs-billing__included"><span class="cs-billing__check">' + icon('check') + '</span><span>Одно объяснение и все связанные уточнения входят в одну оплачиваемую единицу</span></p>',
      '      <p class="cs-billing__meta" data-tariff-period hidden></p>',
      '      <div class="cs-billing__card-action"><button class="cs-billing__text-button" type="button" data-terms disabled>Условия договора <span aria-hidden="true">↗</span></button><span class="cs-billing__inline-state" data-terms-state hidden></span></div>',
      '    </section>',
      '    <section class="cs-billing__card cs-billing__accrual" aria-labelledby="cs-billing-accrual-title">',
      '      <h2 id="cs-billing-accrual-title" data-accrual-title>Начислено за выбранный месяц</h2>',
      '      <strong class="cs-billing__accrual-amount" data-accrual-amount>—</strong>',
      '      <p class="cs-billing__accrual-basis" data-accrual-basis>Сумма начисления будет загружена из биллинга</p>',
      '      <p class="cs-billing__accrual-note">Начисление за период — не остаток к оплате по счёту.</p>',
      '      <div class="cs-billing__card-action"><button class="cs-billing__text-button" type="button" data-details disabled>Детализация ' + icon('arrow') + '</button></div>',
      '    </section>',
      '  </div>',
      '  <section class="cs-billing__panel" aria-labelledby="cs-billing-invoices-title">',
      '    <div class="cs-billing__panel-heading"><div><h2 id="cs-billing-invoices-title">Счета и документы</h2><p class="cs-billing__panel-caption" data-invoice-count></p></div>',
      '      <label class="cs-billing__filter"><span class="cs-billing__sr-only">Фильтр статусов счетов</span><select data-status-filter disabled><option value="">Все статусы</option><option value="due">К оплате</option><option value="paid">Оплачен</option><option value="overdue">Просрочен</option><option value="forming">Формируется</option></select></label>',
      '    </div>',
      '    <div class="cs-billing__table-wrap" data-table-wrap>',
      '      <table class="cs-billing__table"><thead><tr><th scope="col">Счёт</th><th scope="col">Период</th><th scope="col">Обращения</th><th scope="col">Сумма</th><th scope="col">Статус</th><th scope="col">Документы</th></tr></thead><tbody data-invoice-rows><tr><td class="cs-billing__loading-cell" colspan="6">Счета появятся после подключения сервиса биллинга.</td></tr></tbody></table>',
      '    </div>',
      '    <div class="cs-billing__empty" data-invoice-empty hidden></div>',
      '    <div class="cs-billing__table-error" data-invoice-error hidden></div>',
    '  </section>',
    '  <section class="cs-billing__reminders" data-reminders aria-label="Напоминание об оплате" hidden></section>',
    '  <p class="cs-billing__privacy-note">В детализации отображаются только технические идентификаторы и расчётные значения. Переписки и персональные данные заёмщиков не показываются.</p>',
    '  <dialog class="cs-billing__dialog" data-dialog aria-labelledby="cs-billing-dialog-title">',
    '    <div class="cs-billing__dialog-heading"><h2 id="cs-billing-dialog-title" data-dialog-title></h2><button class="cs-billing__icon-button cs-billing__dialog-close" type="button" data-dialog-close aria-label="Закрыть">' + icon('close') + '</button></div>',
    '    <div class="cs-billing__dialog-body" data-dialog-body></div>',
    '  </dialog>',
      '</div>'
    ].join('');
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (char) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char];
    });
  }

  function isNumber(value) {
    return typeof value === 'number' && Number.isFinite(value);
  }

  function monthValue(value) {
    return typeof value === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(value);
  }

  function monthLabel(value) {
    if (!monthValue(value)) return 'Период не указан';
    var parts = value.split('-');
    return MONTHS[Number(parts[1]) - 1].replace(/^./, function (letter) { return letter.toUpperCase(); }) + ' ' + parts[0];
  }

  function monthNoun(value) {
    if (!monthValue(value)) return 'выбранный месяц';
    return MONTHS[Number(value.slice(5, 7)) - 1];
  }

  function numberFormat(value, decimals) {
    if (!isNumber(value)) return '—';
    return new Intl.NumberFormat('ru-RU', {
      minimumFractionDigits: decimals || 0,
      maximumFractionDigits: decimals == null ? 2 : decimals
    }).format(value);
  }

  function currencyFormat(value, currency, minimumFractionDigits) {
    if (!isNumber(value) || typeof currency !== 'string' || !currency) return '—';
    try {
      var currencyDigits = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: currency }).resolvedOptions().maximumFractionDigits;
      return new Intl.NumberFormat('ru-RU', {
        style: 'currency',
        currency: currency,
        minimumFractionDigits: Math.min(minimumFractionDigits || 0, currencyDigits),
        maximumFractionDigits: currencyDigits
      }).format(value);
    } catch (error) {
      return numberFormat(value, 2) + ' ' + escapeHtml(currency);
    }
  }

  function dateFormat(value) {
    if (!value) return 'Срок не указан';
    var date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(String(value)) ? value + 'T12:00:00Z' : value);
    if (Number.isNaN(date.getTime())) return 'Дата не указана';
    return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }).format(date);
  }

  function statusInfo(raw) {
    var key = String(raw == null ? '' : raw).trim().toLowerCase();
    var aliases = {
      'к оплате': 'due', 'ожидает оплаты': 'due', 'оплачен': 'paid', 'оплачено': 'paid',
      'просрочен': 'overdue', 'формируется': 'forming', 'в обработке': 'forming'
    };
    key = aliases[key] || key;
    return STATUS[key] || { label: 'Статус не определён', tone: 'unknown' };
  }

  function normalizeDocumentType(value) {
    var key = String(value || '').toLowerCase();
    var map = {
      invoice: 'Счёт', bill: 'Счёт', 'счёт': 'Счёт', 'счет': 'Счёт',
      act: 'Акт', 'акт': 'Акт', service_act: 'Акт',
      upd: 'УПД', 'упд': 'УПД',
      details: 'Детализация', detail: 'Детализация', 'детализация': 'Детализация',
      statement: 'Детализация'
    };
    return map[key] || null;
  }

  function getOrganizationId(services) {
    if (typeof services.getOrganizationId === 'function') return services.getOrganizationId();
    if (services.organizationId != null) return services.organizationId;
    if (services.organization && services.organization.id != null) return services.organization.id;
    return null;
  }

  function methodOf(services, name) {
    var billing = services.billing || {};
    if (typeof billing[name] === 'function') return { owner: billing, fn: billing[name] };
    if (typeof services[name] === 'function') return { owner: services, fn: services[name] };
    return null;
  }

  function makeAbortController() {
    return typeof window.AbortController === 'function' ? new window.AbortController() : null;
  }

  function callPermission(spec, services, organizationId) {
    var billing = services.billing || {};
    var candidates = [billing, services];
    for (var i = 0; i < candidates.length; i += 1) {
      for (var j = 0; j < spec.methods.length; j += 1) {
        var method = candidates[i][spec.methods[j]];
        if (typeof method === 'function') {
          return Promise.resolve(method.call(candidates[i], { organizationId: organizationId }));
        }
      }
    }
    var hasPermission = methodOf(services, 'hasPermission');
    if (hasPermission) return Promise.resolve(hasPermission.fn.call(hasPermission.owner, spec.permission, { organizationId: organizationId }));
    var sources = [billing.permissions, services.permissions && services.permissions.billing, services.permissions];
    for (var k = 0; k < sources.length; k += 1) {
      var source = sources[k];
      if (!source || typeof source !== 'object') continue;
      for (var m = 0; m < spec.flags.length; m += 1) {
        if (typeof source[spec.flags[m]] === 'boolean') return Promise.resolve(source[spec.flags[m]]);
      }
    }
    return Promise.resolve(false);
  }

  function normalizePeriods(result) {
    var source = Array.isArray(result) ? result : (result && (result.items || result.periods || result.months));
    if (!Array.isArray(source)) throw new Error('Сервис не вернул список доступных периодов.');
    return source.map(function (item) {
      var month = typeof item === 'string' ? item : item && (item.month || item.period || item.value);
      if (!monthValue(month)) return null;
      return { value: month, label: typeof item === 'object' && item.label ? String(item.label) : monthLabel(month) };
    }).filter(Boolean).filter(function (period, index, all) {
      return all.findIndex(function (candidate) { return candidate.value === period.value; }) === index;
    }).sort(function (a, b) { return b.value.localeCompare(a.value); });
  }

  function normalizeInvoices(result) {
    var source = Array.isArray(result) ? result : (result && (result.items || result.invoices));
    if (!Array.isArray(source)) throw new Error('Сервис не вернул список счетов.');
    return source.map(function (invoice) {
      if (!invoice || typeof invoice !== 'object') return null;
      var month = invoice.month || (typeof invoice.period === 'string' ? invoice.period : (invoice.period && invoice.period.month));
      if (!monthValue(month)) return null;
      var rawDocuments = Array.isArray(invoice.documents) ? invoice.documents : (Array.isArray(invoice.availableDocuments) ? invoice.availableDocuments : []);
      var documents = rawDocuments.map(function (item) {
        var rawType = typeof item === 'string' ? item : item && (item.type || item.kind || item.code);
        var type = normalizeDocumentType(rawType);
        if (!type) return null;
        var available = typeof item === 'string' ? true : item.available === true;
        return available ? { type: type, fileName: item && typeof item === 'object' && typeof item.fileName === 'string' ? item.fileName : '' } : null;
      }).filter(Boolean);
      return {
        id: String(invoice.id == null ? '' : invoice.id),
        number: invoice.number == null ? (invoice.invoiceNumber == null ? '' : String(invoice.invoiceNumber)) : String(invoice.number),
        month: month,
        count: isNumber(invoice.billableUnits) ? invoice.billableUnits : (isNumber(invoice.requestCount) ? invoice.requestCount : null),
        amount: isNumber(invoice.amount) ? invoice.amount : null,
        currency: typeof invoice.currency === 'string' ? invoice.currency : null,
        balanceDue: isNumber(invoice.balanceDue) ? invoice.balanceDue : (isNumber(invoice.remainingAmount) ? invoice.remainingAmount : null),
        dueDate: invoice.dueDate || invoice.paymentDueDate || null,
        status: String(invoice.status || ''),
        documents: documents
      };
    }).filter(function (invoice) { return invoice && invoice.id && invoice.number; }).sort(function (a, b) {
      var period = b.month.localeCompare(a.month);
      return period || b.id.localeCompare(a.id, 'ru', { numeric: true });
    });
  }

  function getFilePayload(result) {
    if (result instanceof window.Blob) return Promise.resolve({ blob: result, filename: '' });
    if (result && typeof result.blob === 'function' && typeof result.ok === 'boolean') {
      if (!result.ok) return Promise.reject(new Error('Сервер не смог подготовить документ (' + result.status + ').'));
      var disposition = result.headers && result.headers.get ? result.headers.get('Content-Disposition') : '';
      var match = disposition && disposition.match(/filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i);
      var filename = match ? decodeURIComponent(match[1] || match[2]) : '';
      return result.blob().then(function (blob) { return { blob: blob, filename: filename }; });
    }
    if (result && result.blob instanceof window.Blob) return Promise.resolve({ blob: result.blob, filename: result.filename || '' });
    if (result && result.data instanceof window.Blob) return Promise.resolve({ blob: result.data, filename: result.filename || '' });
    return Promise.reject(new Error('Сервис вернул документ в неподдерживаемом формате.'));
  }

  function safeFilename(value, fallback) {
    var name = String(value || fallback || 'document').split(/[\\/]/).pop().replace(/[\u0000-\u001f<>:"|?*]/g, '_').trim();
    return name || fallback || 'document';
  }

  function saveBlob(blob, filename) {
    if (!(blob instanceof window.Blob)) throw new Error('Файл не получен от сервера.');
    var objectUrl = window.URL.createObjectURL(blob);
    var anchor = document.createElement('a');
    anchor.href = objectUrl;
    anchor.download = safeFilename(filename, 'creditshield-document');
    anchor.hidden = true;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(function () { window.URL.revokeObjectURL(objectUrl); }, 30000);
  }

  function mount(root, services) {
    if (!root || !root.appendChild) throw new TypeError('billing.mount: root must be a DOM element');
    services = services || {};
    var page = root.matches && root.matches('[data-billing-page]') ? root : root.querySelector('[data-billing-page]');
    if (!page) {
      root.innerHTML = markup();
      page = root.querySelector('[data-billing-page]');
    } else if (!page.children.length) {
      if (page === root) {
        var temporary = document.createElement('div');
        temporary.innerHTML = markup();
        page.replaceChildren.apply(page, Array.prototype.slice.call(temporary.firstElementChild.childNodes));
      } else {
        page.outerHTML = markup();
        page = root.querySelector('[data-billing-page]');
      }
    }

    var nodes = {
      month: page.querySelector('[data-month]'),
      notice: page.querySelector('[data-notice]'),
      service: page.querySelector('[data-service-state]'),
      serviceLabel: page.querySelector('[data-service-label]'),
      tariffRate: page.querySelector('[data-tariff-rate]'),
      tariffUnit: page.querySelector('[data-tariff-unit]'),
      tariffStatus: page.querySelector('[data-tariff-status]'),
      tariffPeriod: page.querySelector('[data-tariff-period]'),
      terms: page.querySelector('[data-terms]'),
      termsState: page.querySelector('[data-terms-state]'),
      accrualTitle: page.querySelector('[data-accrual-title]'),
      accrualAmount: page.querySelector('[data-accrual-amount]'),
      accrualBasis: page.querySelector('[data-accrual-basis]'),
      details: page.querySelector('[data-details]'),
      filter: page.querySelector('[data-status-filter]'),
      invoiceRows: page.querySelector('[data-invoice-rows]'),
      invoiceCount: page.querySelector('[data-invoice-count]'),
      invoiceEmpty: page.querySelector('[data-invoice-empty]'),
      invoiceError: page.querySelector('[data-invoice-error]'),
      reminders: page.querySelector('[data-reminders]'),
      dialog: page.querySelector('[data-dialog]'),
      dialogTitle: page.querySelector('[data-dialog-title]'),
      dialogBody: page.querySelector('[data-dialog-body]'),
      dialogClose: page.querySelector('[data-dialog-close]'),
      notifications: page.querySelector('[data-notifications]'),
      notificationCount: page.querySelector('[data-notification-count]')
    };

    var state = {
      organizationId: getOrganizationId(services),
      permissions: { viewFinancials: false, viewContract: false, viewDetails: false, download: false },
      periods: [],
      invoices: [],
      month: '',
      monthData: null,
      detailMonth: null,
      detailRows: [],
      detailVisibleCount: 5,
      totalDetailRows: null,
      filter: '',
      loading: true,
      monthLoading: false,
      invoiceError: null,
      monthError: null,
      ready: false,
      destroyed: false
    };
    var initController = null;
    var monthController = null;
    var detailController = null;
    var actionController = null;
    var initSequence = 0;
    var monthSequence = 0;
    var activeDialogTrigger = null;
    var unsubscribeOrganization = null;

    function method(name) { return methodOf(services, name); }
    function announce(message, kind) {
      nodes.notice.textContent = message || '';
      nodes.notice.className = 'cs-billing__notice' + (kind ? ' is-' + kind : '');
      nodes.notice.hidden = !message;
    }
    function setServiceState(status, label) {
      nodes.service.dataset.state = status || 'unknown';
      nodes.serviceLabel.textContent = label || 'Статус сервиса не получен';
    }
    function permissionsFromResponse(data) {
      if (!data || !data.permissions || typeof data.permissions !== 'object') return;
      var p = data.permissions;
      PERMISSIONS.forEach(function (spec) {
        var names = spec.flags;
        for (var i = 0; i < names.length; i += 1) {
          if (typeof p[names[i]] === 'boolean') {
            state.permissions[spec.key] = state.permissions[spec.key] && p[names[i]];
            break;
          }
        }
      });
    }

    async function resolvePermissions() {
      var permissionOrganizationId = state.organizationId;
      var pairs = await Promise.all(PERMISSIONS.map(function (spec) {
        return callPermission(spec, services, state.organizationId).then(function (allowed) {
          return [spec.key, allowed === true];
        }).catch(function () { return [spec.key, false]; });
      }));
      if (state.destroyed || permissionOrganizationId !== state.organizationId) return;
      pairs.forEach(function (pair) { state.permissions[pair[0]] = pair[1]; });
    }

    async function verifyPermission(key) {
      var spec = PERMISSIONS.find(function (item) { return item.key === key; });
      if (!spec || state.permissions[key] !== true) return false;
      var permissionOrganizationId = state.organizationId;
      var allowed = false;
      try { allowed = await callPermission(spec, services, permissionOrganizationId); }
      catch (error) { allowed = false; }
      if (state.destroyed || permissionOrganizationId !== state.organizationId) return false;
      if (allowed !== true || state.permissions[key] !== true) {
        state.permissions[key] = false;
        render();
        return false;
      }
      return true;
    }

    function hasInvoiceDocument(invoice, type) {
      return Boolean(invoice && invoice.documents.some(function (item) { return item.type === type; }));
    }

    function documentButton(invoice) {
      if (!state.permissions.download) return '<span class="cs-billing__muted">Недоступно</span>';
      var available = invoice.documents.filter(function (document) {
        return document.type !== 'Детализация' || state.permissions.viewDetails;
      }).length;
      if (!available) return '<span class="cs-billing__muted">Нет доступных файлов</span>';
      return '<button class="cs-billing__text-button cs-billing__download-button" type="button" data-invoice-documents="' + escapeHtml(invoice.id) + '">Скачать ' + icon('download') + '</button>';
    }

    function renderLoadingTable() {
      nodes.invoiceRows.innerHTML = '<tr><td class="cs-billing__loading-cell" colspan="6">Загружаем счета и документы…</td></tr>';
      nodes.invoiceCount.textContent = '';
      nodes.invoiceEmpty.hidden = true;
      nodes.invoiceError.hidden = true;
      nodes.filter.disabled = true;
    }

    function renderInvoiceTable() {
      if (state.loading) { renderLoadingTable(); return; }
      if (state.invoiceError) {
        nodes.invoiceRows.innerHTML = '';
        nodes.invoiceCount.textContent = '';
        nodes.invoiceEmpty.hidden = true;
        nodes.invoiceError.hidden = false;
        nodes.invoiceError.textContent = state.invoiceError;
        nodes.filter.disabled = true;
        return;
      }
      if (!state.permissions.viewFinancials) {
        nodes.invoiceRows.innerHTML = '';
        nodes.invoiceCount.textContent = '';
        nodes.invoiceEmpty.hidden = false;
        nodes.invoiceEmpty.textContent = 'Просмотр счетов недоступен по правам.';
        nodes.invoiceError.hidden = true;
        nodes.filter.disabled = true;
        return;
      }
      nodes.filter.disabled = false;
      nodes.invoiceError.hidden = true;
      var visible = state.invoices.filter(function (invoice) {
        return !state.filter || statusInfo(invoice.status).tone === state.filter;
      });
      nodes.invoiceCount.textContent = state.invoices.length ? 'Документы за все доступные периоды' : '';
      nodes.invoiceEmpty.hidden = visible.length > 0;
      if (!visible.length) {
        nodes.invoiceRows.innerHTML = '';
        nodes.invoiceEmpty.textContent = state.invoices.length ? 'Счетов с выбранным статусом нет.' : 'Счета за доступные периоды не найдены.';
        return;
      }
      nodes.invoiceRows.innerHTML = visible.map(function (invoice) {
        var status = statusInfo(invoice.status);
        var count = isNumber(invoice.count) ? numberFormat(invoice.count, 0) : '—';
        var amount = currencyFormat(invoice.amount, invoice.currency);
        var unit = count === '—' ? '—' : count;
        return '<tr>' +
          '<td data-label="Счёт"><strong class="cs-billing__invoice-number">№ ' + escapeHtml(invoice.number) + '</strong></td>' +
          '<td data-label="Период">' + escapeHtml(monthLabel(invoice.month)) + '</td>' +
          '<td data-label="Обращения">' + escapeHtml(unit) + '</td>' +
          '<td data-label="Сумма">' + escapeHtml(amount) + '</td>' +
          '<td data-label="Статус"><span class="cs-billing__status is-' + status.tone + '">' + escapeHtml(status.label) + '</span></td>' +
          '<td data-label="Документы">' + documentButton(invoice) + '</td>' +
          '</tr>';
      }).join('');
    }

    function renderReminder() {
      if (!state.month || !state.monthData || state.loading || state.monthLoading || state.monthError || !state.permissions.viewFinancials) {
        nodes.reminders.hidden = true;
        nodes.reminders.replaceChildren();
        return;
      }
      var relevant = state.invoices.filter(function (invoice) {
        var tone = statusInfo(invoice.status).tone;
        return invoice.month === state.month && (tone === 'due' || tone === 'overdue') && (!isNumber(invoice.balanceDue) || invoice.balanceDue > 0);
      });
      if (!relevant.length) {
        nodes.reminders.hidden = true;
        nodes.reminders.replaceChildren();
        return;
      }
      nodes.reminders.hidden = false;
      nodes.reminders.innerHTML = '<h2 class="cs-billing__reminders-title">Напоминание об оплате · ' + escapeHtml(monthLabel(state.month)) + '</h2>' + relevant.map(function (invoice) {
        var overdue = statusInfo(invoice.status).tone === 'overdue';
        var dueText = overdue ? 'Срок оплаты истёк ' + dateFormat(invoice.dueDate) : 'Оплатить до ' + dateFormat(invoice.dueDate);
        var balance = isNumber(invoice.balanceDue) ? currencyFormat(invoice.balanceDue, invoice.currency) : 'Остаток к оплате не получен';
        var button = state.permissions.download && hasInvoiceDocument(invoice, 'Счёт')
          ? '<button class="cs-billing__primary-button" type="button" data-download-invoice="' + escapeHtml(invoice.id) + '">' + icon('download') + '<span>Скачать счёт</span></button>'
          : '<span class="cs-billing__muted">Счёт для скачивания недоступен</span>';
        return '<div class="cs-billing__reminder' + (overdue ? ' is-overdue' : '') + '"><div class="cs-billing__reminder-copy"><strong>Счёт № ' + escapeHtml(invoice.number) + '</strong><span>' + escapeHtml(dueText) + '</span><small>Остаток к оплате: ' + escapeHtml(balance) + '</small></div>' + button + '</div>';
      }).join('');
    }

    function renderSummary() {
      var data = state.monthData;
      nodes.accrualTitle.textContent = 'Начислено за ' + monthNoun(state.month);
      if (state.loading || state.monthLoading) {
        nodes.tariffRate.textContent = '—';
        nodes.tariffUnit.textContent = 'за оплачиваемую единицу';
        nodes.accrualAmount.textContent = '—';
        nodes.accrualBasis.textContent = 'Загружаем начисления выбранного периода…';
        nodes.details.disabled = true;
        nodes.terms.disabled = true;
        nodes.tariffStatus.hidden = true;
        nodes.tariffPeriod.hidden = true;
        nodes.termsState.hidden = true;
        return;
      }
      if (state.monthError || (state.permissions.viewFinancials && !data)) {
        nodes.tariffRate.textContent = '—';
        nodes.tariffUnit.textContent = 'за оплачиваемую единицу';
        nodes.accrualAmount.textContent = '—';
        nodes.accrualBasis.textContent = state.monthError || 'Данные выбранного периода недоступны.';
        nodes.details.disabled = !state.permissions.viewDetails;
        nodes.details.title = state.permissions.viewDetails ? 'Открыть детализацию начислений' : 'Нет права на просмотр детализации';
        nodes.terms.disabled = !state.permissions.viewContract;
        nodes.terms.title = state.permissions.viewContract ? 'Открыть условия договора' : 'Нет права на просмотр договора';
        nodes.tariffStatus.hidden = true;
        nodes.tariffPeriod.hidden = true;
        nodes.termsState.hidden = state.permissions.viewContract;
        nodes.termsState.textContent = state.permissions.viewContract ? '' : 'Недоступно по правам';
        return;
      }
      if (!state.permissions.viewFinancials) {
        nodes.tariffRate.textContent = 'Нет доступа';
        nodes.tariffUnit.textContent = 'за оплачиваемую единицу';
        nodes.accrualAmount.textContent = 'Нет доступа';
        nodes.accrualBasis.textContent = 'Просмотр финансов организации не разрешён.';
        nodes.details.disabled = !state.permissions.viewDetails;
        nodes.details.title = state.permissions.viewDetails ? 'Открыть детализацию начислений' : 'Нет права на просмотр детализации';
        nodes.terms.disabled = !state.permissions.viewContract;
        nodes.terms.title = state.permissions.viewContract ? 'Открыть условия договора' : 'Нет права на просмотр договора';
        nodes.termsState.hidden = state.permissions.viewContract;
        nodes.termsState.textContent = state.permissions.viewContract ? '' : 'Недоступно по правам';
        nodes.tariffStatus.hidden = true;
        nodes.tariffPeriod.hidden = true;
        return;
      }
      var tariff = data.tariff || {};
      var accrual = data.accrual || {};
      nodes.tariffRate.textContent = currencyFormat(tariff.amountPerUnit, tariff.currency, 2);
      nodes.tariffUnit.textContent = tariff.unitLabel ? 'за ' + String(tariff.unitLabel) : 'за оплачиваемую единицу';
      nodes.tariffStatus.hidden = !tariff.statusLabel;
      nodes.tariffStatus.textContent = tariff.statusLabel ? String(tariff.statusLabel) : '';
      nodes.tariffPeriod.hidden = !tariff.effectiveFrom && !tariff.effectiveTo;
      nodes.tariffPeriod.textContent = tariff.effectiveFrom || tariff.effectiveTo
        ? 'Период действия: ' + (tariff.effectiveFrom ? dateFormat(tariff.effectiveFrom) : 'не указан') + ' — ' + (tariff.effectiveTo ? dateFormat(tariff.effectiveTo) : 'по настоящее время')
        : '';
      nodes.accrualAmount.textContent = currencyFormat(accrual.amount, accrual.currency);
      if (isNumber(accrual.billableUnits)) {
        nodes.accrualBasis.textContent = numberFormat(accrual.billableUnits, 0) + ' оплачиваемых единиц';
      } else {
        nodes.accrualBasis.textContent = 'Основание расчёта доступно в детализации.';
      }
      nodes.details.disabled = !state.permissions.viewDetails;
      nodes.details.title = state.permissions.viewDetails ? 'Открыть детализацию начислений' : 'Нет права на просмотр детализации';
      nodes.terms.disabled = !state.permissions.viewContract;
      nodes.terms.title = state.permissions.viewContract ? 'Открыть условия договора за выбранный период' : 'Нет права на просмотр договора';
      nodes.termsState.hidden = state.permissions.viewContract;
      nodes.termsState.textContent = state.permissions.viewContract ? '' : 'Недоступно по правам';
    }

    function render() {
      renderSummary();
      renderInvoiceTable();
      renderReminder();
    }

    function notifySessionExpired(error) {
      if (!error || (error.status !== 401 && error.code !== 'SESSION_EXPIRED')) return;
      var auth = services.auth || {};
      var handler = auth.onSessionExpired || auth.redirectToLogin;
      if (typeof handler === 'function') handler.call(auth);
    }

    function normalizeError(error, fallback) {
      notifySessionExpired(error);
      if (error && (error.status === 403 || error.code === 'FORBIDDEN')) return 'Недостаточно прав для этой операции.';
      if (error && (error.status === 404 || error.code === 'NOT_FOUND')) return 'Документ или данные за выбранный период не найдены.';
      return fallback;
    }

    async function getApiStatus() {
      var getStatus = method('getApiStatus');
      try {
        var result = getStatus ? await getStatus.fn.call(getStatus.owner) : services.apiStatus;
        if (typeof result === 'string') {
          var stateName = result.toLowerCase();
          setServiceState(stateName === 'online' || stateName === 'operational' ? 'online' : stateName === 'offline' || stateName === 'unavailable' ? 'offline' : 'unknown', result);
        } else if (result && typeof result === 'object') {
          var status = String(result.state || result.status || '').toLowerCase();
          setServiceState(status === 'online' || status === 'operational' ? 'online' : status === 'offline' || status === 'unavailable' ? 'offline' : 'unknown', result.label || (status ? String(result.status || result.state) : 'Статус сервиса не получен'));
        } else {
          setServiceState('unknown', 'Статус сервиса не получен');
        }
      } catch (error) {
        setServiceState('offline', 'Статус сервиса недоступен');
      }
    }

    async function loadPeriodsAndInvoices() {
      var generation = ++initSequence;
      var loadOrganizationId = state.organizationId;
      if (initController) initController.abort();
      initController = makeAbortController();
      var signal = initController ? initController.signal : undefined;
      state.loading = true;
      state.monthLoading = false;
      state.invoiceError = null;
      state.monthError = null;
      state.monthData = null;
      state.detailMonth = null;
      state.periods = [];
      state.invoices = [];
      state.month = '';
      renderLoadingTable();
      renderSummary();
      renderReminder();
      announce('Проверяем права и подключение к биллингу…');
      var getPeriods = method('getAvailablePeriods');
      var listInvoices = method('listInvoices');
      var getSummary = method('getMonthSummary');
      var getContract = method('getContract');
      var getDetails = method('getAccrualDetails');
      await resolvePermissions();
      if (state.destroyed || generation !== initSequence || loadOrganizationId !== state.organizationId) return;
      if (!getPeriods && !listInvoices && !getSummary && !getContract && !getDetails) {
        state.loading = false;
        state.monthLoading = false;
        state.invoiceError = 'Сервис биллинга не подключён. Данные счетов и начислений не загружены.';
        state.monthError = 'Сервис биллинга не подключён.';
        announce('Финансовые данные недоступны: серверный сервис биллинга не подключён.', 'warning');
        render();
        return;
      }
      if (!state.permissions.viewFinancials) {
        state.loading = false;
        state.monthLoading = false;
        state.invoiceError = 'Просмотр счетов недоступен по правам.';
        state.ready = true;
        announce(state.permissions.viewContract || state.permissions.viewDetails
          ? 'Финансовая сводка недоступна по правам. Договор и детализация проверяются отдельно.'
          : 'Нет доступа к финансовой информации этой организации. Обратитесь к администратору.', 'warning');
        render();
        return;
      }
      if (!getPeriods || !listInvoices || !getSummary) {
        state.loading = false;
        state.monthLoading = false;
        state.invoiceError = 'Сервис биллинга не подключён. Данные счетов и начислений не загружены.';
        state.monthError = 'Сервис биллинга не подключён.';
        announce('Финансовые данные недоступны: серверный сервис биллинга не подключён.', 'warning');
        render();
        return;
      }
      try {
        if (!(await verifyPermission('viewFinancials'))) {
          state.loading = false;
          state.invoiceError = 'Нет доступа к финансовой информации этой организации.';
          state.monthError = state.invoiceError;
          announce(state.invoiceError, 'warning');
          render();
          return;
        }
        if (state.destroyed || generation !== initSequence || loadOrganizationId !== state.organizationId) return;
        var args = { organizationId: loadOrganizationId, signal: signal };
        var results = await Promise.all([
          getPeriods.fn.call(getPeriods.owner, args),
          listInvoices.fn.call(listInvoices.owner, args)
        ]);
        if (state.destroyed || generation !== initSequence || loadOrganizationId !== state.organizationId) return;
        state.periods = normalizePeriods(results[0]);
        state.invoices = normalizeInvoices(results[1]);
        state.loading = false;
        state.monthLoading = false;
        if (!state.periods.length) {
          state.monthError = 'Биллинг не вернул доступные расчётные периоды.';
          announce('Нет доступных расчётных периодов.', 'warning');
          render();
          return;
        }
        nodes.month.replaceChildren();
        state.periods.forEach(function (period) { nodes.month.add(new window.Option(period.label, period.value)); });
        nodes.month.disabled = false;
        nodes.month.value = state.periods[0].value;
        nodes.filter.disabled = false;
        state.ready = true;
        announce('');
        render();
        await loadMonth(state.month || nodes.month.value);
      } catch (error) {
        if (state.destroyed || generation !== initSequence || loadOrganizationId !== state.organizationId || (error && error.name === 'AbortError')) return;
        state.loading = false;
        state.monthLoading = false;
        state.invoiceError = normalizeError(error, 'Не удалось загрузить список счетов.');
        state.monthError = state.invoiceError;
        announce(state.invoiceError + ' Повторите загрузку.', 'error');
        render();
      }
    }

    async function loadMonth(month) {
      if (!monthValue(month) || !state.permissions.viewFinancials) return;
      var getSummary = method('getMonthSummary');
      if (!getSummary) {
        state.monthError = 'Сервис сводки начислений не подключён.';
        state.monthData = null;
        render();
        return;
      }
      state.month = month;
      var generation = ++monthSequence;
      var monthOrganizationId = state.organizationId;
      if (nodes.dialog.open) {
        if (detailController) detailController.abort();
        closeDialog();
      }
      if (monthController) monthController.abort();
      monthController = makeAbortController();
      state.monthData = null;
      state.detailMonth = null;
      state.monthError = null;
      state.monthLoading = true;
      render();
      try {
        if (!(await verifyPermission('viewFinancials'))) {
          state.monthLoading = false;
          state.monthError = 'Нет доступа к финансовой информации этой организации.';
          state.monthData = null;
          render();
          return;
        }
        if (state.destroyed || generation !== monthSequence || month !== state.month || monthOrganizationId !== state.organizationId) return;
        var data = await getSummary.fn.call(getSummary.owner, {
          organizationId: monthOrganizationId,
          month: month,
          signal: monthController ? monthController.signal : undefined
        });
        if (state.destroyed || generation !== monthSequence || month !== state.month || monthOrganizationId !== state.organizationId) return;
        if (!data || typeof data !== 'object') throw new Error('Сервис вернул пустую сводку за выбранный месяц.');
        permissionsFromResponse(data);
        if (!state.permissions.viewFinancials) {
          state.monthError = 'Сервер не подтвердил право на просмотр финансовых данных.';
          state.invoices = [];
          throw new Error(state.monthError);
        }
        state.monthData = data;
        state.monthLoading = false;
        render();
      } catch (error) {
        if (state.destroyed || generation !== monthSequence || monthOrganizationId !== state.organizationId || (error && error.name === 'AbortError')) return;
        state.monthLoading = false;
        state.monthError = normalizeError(error, 'Не удалось загрузить начисления за выбранный месяц.');
        state.monthData = null;
        render();
      }
    }

    function openDialog(title, bodyHtml, trigger) {
      activeDialogTrigger = trigger || document.activeElement;
      nodes.dialogTitle.textContent = title;
      nodes.dialogBody.innerHTML = bodyHtml;
      if (!nodes.dialog.open) nodes.dialog.showModal();
      nodes.dialogClose.focus();
    }

    function closeDialog() {
      if (nodes.dialog.open) nodes.dialog.close();
    }

    function allowedDocumentLabel(type) {
      return type === 'Счёт' ? 'Скачать счёт' : 'Скачать ' + type.toLowerCase();
    }

    async function performDownload(title, serviceName, args, fallbackFilename, trigger) {
      var downloadOrganizationId = state.organizationId;
      if (!(await verifyPermission('download'))) {
        announce('Недостаточно прав для скачивания документов.', 'warning');
        return;
      }
      if (state.destroyed || downloadOrganizationId !== state.organizationId) return;
      var downloadMethod = method(serviceName);
      if (!downloadMethod) {
        announce('Скачивание пока не подключено к серверу.', 'warning');
        return;
      }
      if (actionController) actionController.abort();
      actionController = makeAbortController();
      var button = trigger;
      if (button) button.disabled = true;
      announce('Запрашиваем «' + title + '»…');
      try {
        var payload = Object.assign({}, args, {
          organizationId: downloadOrganizationId,
          signal: actionController ? actionController.signal : undefined
        });
        var result = await downloadMethod.fn.call(downloadMethod.owner, payload);
        if (state.destroyed || downloadOrganizationId !== state.organizationId) return;
        var file = await getFilePayload(result);
        saveBlob(file.blob, safeFilename(file.filename, fallbackFilename));
        announce('');
      } catch (error) {
        if (error && error.name === 'AbortError') return;
        announce(normalizeError(error, 'Не удалось скачать документ. Можно повторить попытку.'), 'error');
      } finally {
        if (button && button.isConnected) button.disabled = false;
      }
    }

    async function openTerms(trigger) {
      if (!(await verifyPermission('viewContract'))) {
        announce('Нет права на просмотр условий договора.', 'warning');
        return;
      }
      var getContract = method('getContract');
      if (!getContract) {
        announce('Просмотр условий договора не подключён к серверу.', 'warning');
        return;
      }
      if (detailController) detailController.abort();
      detailController = makeAbortController();
      var selectedMonth = state.month || null;
      var selectedOrganization = state.organizationId;
      openDialog(selectedMonth ? 'Условия договора · ' + monthLabel(selectedMonth) : 'Условия договора', '<p class="cs-billing__dialog-loading">Загружаем применимую редакцию договора…</p>', trigger);
      try {
        var result = await getContract.fn.call(getContract.owner, {
          organizationId: selectedOrganization,
          month: selectedMonth,
          signal: detailController ? detailController.signal : undefined
        });
        if (state.destroyed || selectedMonth !== (state.month || null) || selectedOrganization !== state.organizationId || !nodes.dialog.open) return;
        if (!result || typeof result !== 'object') throw new Error('Сервис не вернул условия договора.');
        permissionsFromResponse(result);
        if (!state.permissions.viewContract) throw new Error('Сервер не подтвердил право на просмотр договора.');
        var title = typeof result.title === 'string' ? result.title : 'Условия обслуживания';
        var version = result.version == null ? '' : ' · Редакция ' + String(result.version);
        var effective = result.effectiveFrom || result.effectiveTo
          ? '<p>Период действия: ' + escapeHtml(result.effectiveFrom ? dateFormat(result.effectiveFrom) : 'не указан') + ' — ' + escapeHtml(result.effectiveTo ? dateFormat(result.effectiveTo) : 'по настоящее время') + '</p>'
          : '';
        var summary = typeof result.summary === 'string' ? result.summary : (typeof result.text === 'string' ? result.text : 'Текст редакции договора не предоставлен сервисом.');
        var download = state.permissions.download && method('getContractDocument')
          ? '<div class="cs-billing__dialog-actions"><button class="cs-billing__primary-button" type="button" data-contract-download>Скачать редакцию договора ' + icon('download') + '</button></div>'
          : '';
        nodes.dialogTitle.textContent = title + version;
        nodes.dialogBody.innerHTML = '<p class="cs-billing__details-meta">' + escapeHtml(selectedMonth ? 'Договор для периода ' + monthLabel(selectedMonth) : 'Текущая применимая редакция договора') + '</p>' + effective + '<div class="cs-billing__contract-text">' + escapeHtml(summary).replace(/\r?\n/g, '<br>') + '</div>' + download;
      } catch (error) {
        if (error && error.name === 'AbortError') return;
        if (!nodes.dialog.open) return;
        nodes.dialogBody.innerHTML = '<div class="cs-billing__dialog-error" role="alert">' + escapeHtml(normalizeError(error, 'Не удалось загрузить условия договора.')) + '</div>';
      }
    }

    function renderDetailRows(rows, visibleCount) {
      if (!Array.isArray(rows) || !rows.length) return '<tr><td colspan="5" class="cs-billing__loading-cell">Строки детализации не найдены.</td></tr>';
      return rows.slice(0, visibleCount).map(function (row) {
        var id = row && (row.requestId != null ? row.requestId : row.id);
        var count = row && (row.clarificationsCount != null ? row.clarificationsCount :
          (row.clarificationCount != null ? row.clarificationCount : row.followUpCount));
        var amount = row && isNumber(row.amount) ? currencyFormat(row.amount, row.currency) : '—';
        var price = row && isNumber(row.appliedUnitPrice) ? currencyFormat(row.appliedUnitPrice, row.currency, 2) : '—';
        var adjustment = row && typeof row.adjustmentLabel === 'string' ? row.adjustmentLabel : '—';
        return '<tr><td data-label="ID обращения">' + escapeHtml(id == null ? '—' : id) + '</td>' +
          '<td data-label="Уточнения">' + escapeHtml(count == null ? '—' : numberFormat(count, 0)) + '</td>' +
          '<td data-label="Цена единицы">' + escapeHtml(price) + '</td>' +
          '<td data-label="Корректировка">' + escapeHtml(adjustment) + '</td>' +
          '<td data-label="Начислено">' + escapeHtml(amount) + '</td></tr>';
      }).join('');
    }

    function updateDetailsPagination() {
      var rows = state.detailRows;
      var shown = Math.min(state.detailVisibleCount, rows.length);
      var total = state.totalDetailRows == null ? rows.length : state.totalDetailRows;
      var hint = nodes.dialogBody.querySelector('[data-details-hint]');
      var controls = nodes.dialogBody.querySelector('[data-details-pagination]');
      var body = nodes.dialogBody.querySelector('[data-details-rows]');
      if (body) body.innerHTML = renderDetailRows(rows, shown);
      if (hint) {
        hint.textContent = 'Показано ' + numberFormat(shown, 0) + ' из ' + numberFormat(total, 0) + ' строк.' +
          (rows.length < total ? ' Сервис вернул не все строки детализации.' : '');
      }
      if (controls) {
        var remaining = Math.max(0, Math.min(5, rows.length - shown));
        controls.innerHTML = remaining > 0
          ? '<button class="cs-billing__secondary-button" type="button" data-details-next>Показать ещё ' + numberFormat(remaining, 0) + '</button>'
          : '';
      }
    }

    async function openDetails(trigger) {
      if (!(await verifyPermission('viewDetails'))) {
        announce('Нет права на просмотр детализации начислений.', 'warning');
        return;
      }
      var getDetails = method('getAccrualDetails');
      if (!getDetails) {
        announce('Детализация начислений не подключена к серверу.', 'warning');
        return;
      }
      if (detailController) detailController.abort();
      detailController = makeAbortController();
      var selectedMonth = state.month || null;
      var selectedOrganization = state.organizationId;
      state.detailMonth = null;
      openDialog(selectedMonth ? 'Детализация · ' + monthLabel(selectedMonth) : 'Детализация начислений', '<p class="cs-billing__dialog-loading">Загружаем обезличенные строки начислений…</p>', trigger);
      try {
        var result = await getDetails.fn.call(getDetails.owner, {
          organizationId: selectedOrganization,
          month: selectedMonth,
          signal: detailController ? detailController.signal : undefined
        });
        if (state.destroyed || selectedMonth !== (state.month || null) || selectedOrganization !== state.organizationId || !nodes.dialog.open) return;
        if (!result || typeof result !== 'object') throw new Error('Сервис не вернул детализацию.');
        permissionsFromResponse(result);
        if (!state.permissions.viewDetails) throw new Error('Сервер не подтвердил право на просмотр детализации.');
        var returnedMonth = result.month || result.period;
        var resolvedMonth = monthValue(returnedMonth) ? returnedMonth : selectedMonth;
        state.detailMonth = resolvedMonth;
        var rows = Array.isArray(result.items) ? result.items : (Array.isArray(result.rows) ? result.rows : []);
        var totalRows = isNumber(result.totalRows) ? result.totalRows : (isNumber(result.rowCount) ? result.rowCount : null);
        state.detailRows = rows;
        state.detailVisibleCount = Math.min(5, rows.length);
        state.totalDetailRows = totalRows == null ? rows.length : totalRows;
        var accrual = state.monthData && state.monthData.accrual ? state.monthData.accrual : {};
        var totalText = currencyFormat(isNumber(result.totalAmount) ? result.totalAmount : accrual.amount, result.currency || accrual.currency);
        var rowCountText = totalRows == null ? 'Количество строк не указано' : numberFormat(totalRows, 0) + ' строк за период';
        var csvDisabled = !state.permissions.download || !method('exportAccruals');
        var csvAvailabilityHint = csvDisabled
          ? (!state.permissions.download
            ? 'Скачивание CSV недоступно для вашей роли. Обратитесь к владельцу организации.'
            : 'Экспорт CSV не подключён в этой версии сервиса.')
          : 'CSV включает все строки выбранного периода.';
        nodes.dialogTitle.textContent = resolvedMonth ? 'Детализация · ' + monthLabel(resolvedMonth) : 'Детализация начислений';
        nodes.dialogBody.innerHTML = '<p class="cs-billing__details-meta">' + escapeHtml(rowCountText) + ' · Период: ' + escapeHtml(resolvedMonth ? monthLabel(resolvedMonth) : 'текущий') + '</p>' +
          '<p class="cs-billing__details-rule">Одна оплачиваемая единица включает исходное объяснение и все уточнения. Количество уточнений не умножает начисление.</p>' +
          '<div class="cs-billing__detail-table-wrap"><table class="cs-billing__detail-table"><thead><tr><th>ID обращения</th><th>Уточнения</th><th>Цена единицы</th><th>Корректировка</th><th>Начислено</th></tr></thead><tbody data-details-rows>' + renderDetailRows(rows, state.detailVisibleCount) + '</tbody></table></div>' +
          '<div class="cs-billing__details-total"><span>Итого начислено за период</span><strong>' + escapeHtml(totalText) + '</strong></div>' +
          '<div class="cs-billing__dialog-actions"><button class="cs-billing__secondary-button" type="button" data-details-cancel>Закрыть</button><button class="cs-billing__primary-button" type="button" data-export-csv ' + (csvDisabled ? 'disabled title="Экспорт CSV не подключён в текущей серверной версии или недоступен по правам организации."' : '') + '>Скачать полный CSV ' + icon('download') + '</button></div>' +
          '<p class="cs-billing__dialog-hint">' + escapeHtml(csvAvailabilityHint) + '</p>' +
          '<p class="cs-billing__dialog-hint" data-details-hint></p><div data-details-pagination></div>';
        updateDetailsPagination();
      } catch (error) {
        if (error && error.name === 'AbortError') return;
        if (!nodes.dialog.open) return;
        nodes.dialogBody.innerHTML = '<div class="cs-billing__dialog-error" role="alert">' + escapeHtml(normalizeError(error, 'Не удалось загрузить детализацию.')) + '</div><button class="cs-billing__secondary-button" type="button" data-details-retry>Повторить</button>';
      }
    }

    async function exportCsv(trigger) {
      var selectedMonth = state.month || state.detailMonth || null;
      var selectedOrganization = state.organizationId;
      if (!(await verifyPermission('viewDetails')) || !(await verifyPermission('download'))) {
        announce('Для экспорта нужны отдельные права на просмотр детализации и скачивание документов.', 'warning');
        return;
      }
      if (state.destroyed || selectedMonth !== (state.month || state.detailMonth || null) || selectedOrganization !== state.organizationId) return;
      await performDownload('полный CSV за ' + (selectedMonth ? monthLabel(selectedMonth) : 'текущий период'), 'exportAccruals', { month: selectedMonth }, 'billing-' + (selectedMonth || 'current') + '.csv', trigger);
    }

    async function downloadContract(trigger) {
      var selectedMonth = state.month || null;
      var selectedOrganization = state.organizationId;
      if (!(await verifyPermission('viewContract'))) {
        announce('Нет права на просмотр договора.', 'warning');
        return;
      }
      if (state.destroyed || selectedMonth !== (state.month || null) || selectedOrganization !== state.organizationId) return;
      await performDownload('редакция договора', 'getContractDocument', { month: selectedMonth }, 'contract-' + (selectedMonth || 'current') + '.pdf', trigger);
    }

    function openDocuments(invoice, trigger) {
      if (!state.permissions.download) {
        announce('Нет права на скачивание документов.', 'warning');
        return;
      }
      var docs = invoice.documents.filter(function (document) {
        return document.type !== 'Детализация' || state.permissions.viewDetails;
      });
      if (!docs.length) {
        announce('Для этого счёта нет доступных документов.', 'warning');
        return;
      }
      var html = '<p class="cs-billing__dialog-hint">Счёт № ' + escapeHtml(invoice.number) + ' · ' + escapeHtml(monthLabel(invoice.month)) + '</p>' +
        '<div class="cs-billing__document-list">' + docs.map(function (doc) {
          return '<button class="cs-billing__document-item" type="button" data-document-type="' + escapeHtml(doc.type) + '" data-invoice-id="' + escapeHtml(invoice.id) + '">' + icon('file') + '<span>' + escapeHtml(allowedDocumentLabel(doc.type)) + '</span>' + icon('download') + '</button>';
        }).join('') + '</div>';
      openDialog('Документы · № ' + invoice.number, html, trigger);
    }

    async function downloadInvoiceDocument(invoiceId, docType, trigger) {
      if (docType === 'Детализация' && !(await verifyPermission('viewDetails'))) {
        announce('Нет права на просмотр детализации начислений.', 'warning');
        return;
      }
      var invoice = state.invoices.find(function (item) { return item.id === String(invoiceId); });
      if (!invoice || !hasInvoiceDocument(invoice, docType)) {
        announce('Запрошенный документ недоступен для этого счёта.', 'warning');
        return;
      }
      var document = invoice.documents.find(function (item) { return item.type === docType; });
      var fileSuffix = docType === 'Детализация' ? '.csv' : '.pdf';
      await performDownload(allowedDocumentLabel(docType), 'getInvoiceDocument', {
        invoiceId: invoice.id,
        documentType: ({ 'Счёт': 'invoice', 'Акт': 'act', 'УПД': 'upd', 'Детализация': 'details' })[docType]
      }, (document && document.fileName) || ('invoice-' + invoice.number + '-' + ({ 'Счёт': 'invoice', 'Акт': 'act', 'УПД': 'upd', 'Детализация': 'details' })[docType] + fileSuffix), trigger);
    }

    async function loadNotifications() {
      if (!state.permissions.viewFinancials) return;
      var list = services.notifications && services.notifications.list;
      if (typeof list !== 'function') return;
      var notificationOrganizationId = state.organizationId;
      try {
        var result = await list.call(services.notifications, { organizationId: notificationOrganizationId });
        if (state.destroyed || notificationOrganizationId !== state.organizationId || !state.permissions.viewFinancials) return;
        var items = Array.isArray(result) ? result : (result && result.items);
        if (!Array.isArray(items)) return;
        var safeItems = items.map(function (item) {
          var kind = String(item && (item.code || item.type || item.kind) || '').toLowerCase();
          var labels = {
            'billing.invoice_issued': ['Счёт выставлен', 'Биллинг выставил счёт за расчётный период.'],
            'invoice_issued': ['Счёт выставлен', 'Биллинг выставил счёт за расчётный период.'],
            'billing.payment_due': ['Счёт ожидает оплаты', 'За выбранный период есть счёт к оплате.'],
            'payment_due': ['Счёт ожидает оплаты', 'За выбранный период есть счёт к оплате.'],
            'billing.payment_due_soon': ['Срок оплаты приближается', 'Срок оплаты выставленного счёта скоро наступит.'],
            'payment_due_soon': ['Срок оплаты приближается', 'Срок оплаты выставленного счёта скоро наступит.'],
            'due_date_approaching': ['Срок оплаты приближается', 'Срок оплаты выставленного счёта скоро наступит.'],
            'billing.invoice_overdue': ['Просрочен срок оплаты', 'По одному из счетов срок оплаты истёк.'],
            'invoice_overdue': ['Просрочен срок оплаты', 'По одному из счетов срок оплаты истёк.'],
            'billing.document_ready': ['Документ готов', 'Для счёта доступен новый документ.'],
            'document_ready': ['Документ готов', 'Для счёта доступен новый документ.'],
            'billing.payment_received': ['Оплата поступила', 'Поступление средств подтверждено биллингом.'],
            'payment_received': ['Оплата поступила', 'Поступление средств подтверждено биллингом.']
          };
          var content = labels[kind];
          if (!content) return null;
          var month = monthValue(item.month || item.period) ? (item.month || item.period) : '';
          return { title: content[0], message: content[1], month: month, read: item.read === true };
        }).filter(Boolean);
        nodes.notifications.hidden = false;
        var unreadCount = safeItems.filter(function (item) { return !item.read; }).length;
        nodes.notificationCount.hidden = unreadCount === 0;
        nodes.notificationCount.textContent = String(unreadCount);
        nodes.notifications.setAttribute('aria-label', 'Уведомления: ' + unreadCount + ' непрочитанных');
        nodes.notifications.dataset.available = 'true';
        nodes.notifications._items = safeItems;
      } catch (error) { /* Notification service is optional; no events are invented. */ }
    }

    function showNotifications(trigger) {
      var items = nodes.notifications._items || [];
      if (!items.length) {
        openDialog('Уведомления', '<p class="cs-billing__dialog-hint">Новых событий биллинга нет.</p>', trigger);
        return;
      }
      var html = '<div class="cs-billing__notification-list">' + items.map(function (item) {
        return '<article><strong>' + escapeHtml(item.title) + '</strong><p>' + escapeHtml(item.message) + '</p>' + (item.month ? '<button type="button" class="cs-billing__text-button" data-open-notification-month="' + escapeHtml(item.month) + '">Открыть период ' + escapeHtml(monthLabel(item.month)) + '</button>' : '') + '</article>';
      }).join('') + '</div>';
      openDialog('Уведомления', html, trigger);
    }

    function resetForOrganization(nextOrganization) {
      var nextId = nextOrganization && typeof nextOrganization === 'object'
        ? (nextOrganization.id != null ? nextOrganization.id : nextOrganization.organizationId)
        : nextOrganization;
      if (nextId == null) nextId = getOrganizationId(services);
      if (String(nextId || '') === String(state.organizationId || '')) return;
      state.organizationId = nextId || null;
      if (initController) initController.abort();
      if (monthController) monthController.abort();
      if (detailController) detailController.abort();
      if (actionController) actionController.abort();
      closeDialog();
      state.permissions = { viewFinancials: false, viewContract: false, viewDetails: false, download: false };
      state.periods = [];
      state.invoices = [];
      state.month = '';
      state.monthData = null;
      state.detailMonth = null;
      state.filter = '';
      state.loading = true;
      state.monthLoading = false;
      state.invoiceError = null;
      state.monthError = null;
      state.ready = false;
      nodes.month.replaceChildren(new window.Option('Загрузка периодов…', ''));
      nodes.month.disabled = true;
      nodes.filter.value = '';
      nodes.notifications.hidden = true;
      nodes.notifications._items = [];
      nodes.termsState.hidden = true;
      setServiceState('unknown', 'Организация изменена');
      announce('Организация изменена. Обновляем финансовые данные…');
      render();
      void initialize();
    }

    function onPageChange(event) {
      var target = event.target;
      if (event.type === 'change') {
        var monthSelect = target.closest('[data-month]');
        if (monthSelect) {
          var nextMonth = monthSelect.value;
          if (monthValue(nextMonth) && nextMonth !== state.month) void loadMonth(nextMonth);
          return;
        }
        var filter = target.closest('[data-status-filter]');
        if (filter) {
          state.filter = filter.value;
          renderInvoiceTable();
          return;
        }
        return;
      }
      var trigger = target.closest('button');
      if (!trigger) return;
      if (trigger.matches('[data-terms]')) { void openTerms(trigger); return; }
      if (trigger.matches('[data-refresh]')) { void initialize(); return; }
      if (trigger.matches('[data-details]')) { void openDetails(trigger); return; }
      if (trigger.matches('[data-details-next]')) {
        state.detailVisibleCount = Math.min(state.detailRows.length, state.detailVisibleCount + 5);
        updateDetailsPagination();
        return;
      }
      if (trigger.matches('[data-dialog-close], [data-details-cancel]')) { closeDialog(); return; }
      if (trigger.matches('[data-export-csv]')) { void exportCsv(trigger); return; }
      if (trigger.matches('[data-contract-download]')) {
        void downloadContract(trigger);
        return;
      }
      if (trigger.matches('[data-details-retry]')) { void openDetails(activeDialogTrigger); return; }
      if (trigger.matches('[data-notifications]')) { showNotifications(trigger); return; }
      if (trigger.matches('[data-download-invoice]')) {
        void downloadInvoiceDocument(trigger.dataset.downloadInvoice, 'Счёт', trigger);
        return;
      }
      if (trigger.matches('[data-invoice-documents]')) {
        var invoice = state.invoices.find(function (item) { return item.id === trigger.dataset.invoiceDocuments; });
        if (invoice) openDocuments(invoice, trigger);
        return;
      }
      if (trigger.matches('[data-document-type]')) {
        void downloadInvoiceDocument(trigger.dataset.invoiceId, trigger.dataset.documentType, trigger);
        return;
      }
      if (trigger.matches('[data-open-notification-month]')) {
        var month = trigger.dataset.openNotificationMonth;
        if (state.periods.some(function (period) { return period.value === month; })) {
          nodes.month.value = month;
          closeDialog();
          void loadMonth(month);
        }
      }
    }

    async function initialize() {
      state.loading = true;
      state.monthLoading = false;
      state.invoiceError = null;
      state.monthError = null;
      state.monthData = null;
      state.detailMonth = null;
      render();
      await getApiStatus();
      if (state.destroyed) return;
      await loadPeriodsAndInvoices();
      if (!state.destroyed) await loadNotifications();
    }

    function onDialogClose() {
      if (activeDialogTrigger && activeDialogTrigger.isConnected && typeof activeDialogTrigger.focus === 'function') activeDialogTrigger.focus();
      activeDialogTrigger = null;
    }

    function onDialogClick(event) {
      if (event.target === nodes.dialog) closeDialog();
    }
    function onDialogCancel() { /* Native Escape closes the dialog and restores focus. */ }

    page.addEventListener('change', onPageChange);
    page.addEventListener('click', onPageChange);
    nodes.dialogClose.addEventListener('click', closeDialog);
    nodes.dialog.addEventListener('close', onDialogClose);
    nodes.dialog.addEventListener('click', onDialogClick);
    nodes.dialog.addEventListener('cancel', onDialogCancel);

    if (services.organizations && typeof services.organizations.subscribe === 'function') {
      unsubscribeOrganization = services.organizations.subscribe(resetForOrganization);
    } else if (typeof services.onOrganizationChange === 'function') {
      unsubscribeOrganization = services.onOrganizationChange(resetForOrganization);
    } else if (typeof services.subscribeOrganization === 'function') {
      unsubscribeOrganization = services.subscribeOrganization(resetForOrganization);
    }
    void initialize();
    return {
      refresh: initialize,
      setMonth: function (month) {
        if (!monthValue(month) || !state.periods.some(function (period) { return period.value === month; })) throw new RangeError('Unknown billing month');
        nodes.month.value = month;
        return loadMonth(month);
      },
      getState: function () {
        return {
          organizationId: state.organizationId,
          month: state.month,
          filter: state.filter,
          permissions: Object.assign({}, state.permissions),
          invoiceCount: state.invoices.length,
          loading: state.loading || state.monthLoading,
          ready: state.ready
        };
      },
      destroy: function () {
        state.destroyed = true;
        initSequence += 1;
        monthSequence += 1;
        if (initController) initController.abort();
        if (monthController) monthController.abort();
        if (detailController) detailController.abort();
        if (actionController) actionController.abort();
        page.removeEventListener('change', onPageChange);
        page.removeEventListener('click', onPageChange);
        nodes.dialog.removeEventListener('close', onDialogClose);
        nodes.dialogClose.removeEventListener('click', closeDialog);
        nodes.dialog.removeEventListener('click', onDialogClick);
        nodes.dialog.removeEventListener('cancel', onDialogCancel);
        if (typeof unsubscribeOrganization === 'function') unsubscribeOrganization();
        if (nodes.dialog.open) nodes.dialog.close();
        if (page.parentNode && page !== root) page.remove();
      }
    };
  }

  window.CreditShieldPages = window.CreditShieldPages || {};
  window.CreditShieldPages.billing = { mount: mount };
})(window, document);
