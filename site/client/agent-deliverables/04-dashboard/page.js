(function () {
  'use strict';

  var METRICS = [
    { key: 'requests', label: 'Обращения', title: 'обращений', icon: 'chat', unit: 'обращений' },
    { key: 'explanations', label: 'Готовые объяснения', title: 'готовых объяснений', icon: 'document', unit: 'объяснений' },
    { key: 'errors', label: 'Ошибки', title: 'ошибок', icon: 'warning', unit: 'ошибок' },
    { key: 'expenses', label: 'Расходы', title: 'расходов', icon: 'coins', unit: '' }
  ];

  var ICONS = {
    chat: '<path d="M4 4.5h16v12H9l-5 4v-16Z"/><path d="M8 9h8M8 13h5"/>',
    document: '<path d="M6 3.5h12v17H6z"/><path d="M9 8h6M9 12h6M9 16h4"/>',
    warning: '<path d="M12 3 22 20H2L12 3Z"/><path d="M12 9v5M12 17.2v.1"/>',
    coins: '<ellipse cx="9" cy="6" rx="6" ry="3"/><path d="M3 6v4c0 1.7 2.7 3 6 3 .9 0 1.8-.1 2.5-.3M3 10v4c0 1.7 2.7 3 6 3 .8 0 1.6-.1 2.3-.3M3 14v3c0 1.7 2.7 3 6 3 2 0 3.8-.6 4.8-1.5"/><ellipse cx="16" cy="14" rx="5" ry="2.5"/><path d="M11 14v4c0 1.4 2.2 2.5 5 2.5s5-1.1 5-2.5v-4M11 17c0 1.4 2.2 2.5 5 2.5s5-1.1 5-2.5"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18"/>',
    chevron: '<path d="m9 6 6 6-6 6"/>',
    arrow: '<path d="M4 12h15M13 6l6 6-6 6"/>'
  };

  function icon(name, extraClass) {
    return '<svg class="' + (extraClass || '') + '" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><g>' + (ICONS[name] || '') + '</g></svg>';
  }

  function markup() {
    return [
      '<div class="cs-page--dashboard" data-dashboard-content>',
      '  <header class="cs-dashboard__header">',
      '    <div class="cs-dashboard__heading">',
      '      <h1>Обзор</h1>',
      '      <p class="cs-dashboard__service" data-service-status><span class="cs-dashboard__service-dot" aria-hidden="true"></span><span data-service-label>Статус неизвестен</span></p>',
      '    </div>',
      '    <div class="cs-dashboard__toolbar">',
      '      <button class="cs-dashboard__period-button" type="button" data-open-period aria-haspopup="dialog">',
      '        ' + icon('calendar') + '<span data-period-label></span><span class="cs-dashboard__period-chevron" aria-hidden="true">⌄</span>',
      '      </button>',
      '    </div>',
      '  </header>',
      '  <div class="cs-dashboard__notice" data-page-notice role="status" hidden></div>',
      '  <section class="cs-dashboard__cards" data-cards aria-label="Показатели организации" aria-live="polite"></section>',
      '  <section class="cs-dashboard__panel cs-dashboard__chart-panel" aria-labelledby="cs-dashboard-chart-title">',
      '    <div class="cs-dashboard__panel-heading">',
      '      <h2 id="cs-dashboard-chart-title" data-chart-title>Динамика обращений</h2>',
      '      <div class="cs-dashboard__segmented" role="group" aria-label="Группировка графика">',
      '        <button type="button" data-granularity="day" aria-pressed="true">По дням</button>',
      '        <button type="button" data-granularity="week" aria-pressed="false">По неделям</button>',
      '      </div>',
      '    </div>',
      '    <div class="cs-dashboard__chart" data-chart tabindex="0" role="group" aria-label="График. Используйте стрелки влево и вправо для выбора периода" aria-describedby="cs-dashboard-chart-help">',
      '      <p class="cs-dashboard__chart-help" id="cs-dashboard-chart-help">Наведите указатель, коснитесь графика или используйте стрелки на клавиатуре, чтобы посмотреть значение.</p>',
      '      <div class="cs-dashboard__chart-content" data-chart-content></div>',
      '      <div class="cs-dashboard__tooltip" data-chart-tooltip hidden></div>',
      '    </div>',
      '  </section>',
      '  <section class="cs-dashboard__panel cs-dashboard__history-panel" data-history-section aria-labelledby="cs-dashboard-history-title">',
      '    <div class="cs-dashboard__panel-heading">',
      '      <h2 id="cs-dashboard-history-title">Последние запросы</h2>',
      '      <a class="cs-dashboard__history-link" data-history-link data-route-link href="/requests">Вся история ' + icon('arrow') + '</a>',
      '    </div>',
      '    <div class="cs-dashboard__history-content" data-history-content></div>',
      '  </section>',
      '  <dialog class="cs-dashboard__dialog" data-period-dialog aria-labelledby="cs-dashboard-period-title">',
      '    <form data-period-form novalidate>',
      '      <div class="cs-dashboard__dialog-heading"><h2 id="cs-dashboard-period-title">Выбор периода</h2><button class="cs-dashboard__dialog-close" type="button" data-close-period aria-label="Закрыть">×</button></div>',
      '      <div class="cs-dashboard__date-fields">',
      '        <label>С <input type="date" name="from" data-date-from required></label>',
      '        <label>По <input type="date" name="to" data-date-to required></label>',
      '      </div>',
      '      <p class="cs-dashboard__form-error" data-period-error role="alert"></p>',
      '      <div class="cs-dashboard__dialog-actions"><button type="button" class="cs-dashboard__secondary-button" data-close-period>Отмена</button><button type="submit" class="cs-dashboard__primary-button">Применить</button></div>',
      '    </form>',
      '  </dialog>',
      '</div>'
    ].join('');
  }

  function isNumber(value) {
    return typeof value === 'number' && Number.isFinite(value);
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (char) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char];
    });
  }

  function pad(value) {
    return String(value).padStart(2, '0');
  }

  function dateToString(date) {
    return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate());
  }

  function shiftDate(value, days) {
    var date = new Date(value + 'T12:00:00Z');
    date.setUTCDate(date.getUTCDate() + days);
    return date.getUTCFullYear() + '-' + pad(date.getUTCMonth() + 1) + '-' + pad(date.getUTCDate());
  }

  function dayOfWeek(value) {
    return new Date(value + 'T12:00:00Z').getUTCDay();
  }

  function validDate(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(value || ''))) return false;
    var parsed = new Date(value + 'T12:00:00Z');
    return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
  }

  function defaultPeriod() {
    var end = new Date();
    var start = new Date(end.getFullYear(), end.getMonth(), end.getDate());
    start.setDate(start.getDate() - 29);
    return { from: dateToString(start), to: dateToString(end) };
  }

  function formatDate(value, options, timeZone) {
    var date = new Date(value + 'T12:00:00Z');
    var settings = options || { day: 'numeric', month: 'short' };
    if (timeZone) settings.timeZone = timeZone;
    return new Intl.DateTimeFormat('ru-RU', settings).format(date).replace(/\s?г\.$/, '');
  }

  function formatPeriod(from, to) {
    if (!from || !to) return 'Период не выбран';
    var sameMonth = from.slice(0, 7) === to.slice(0, 7);
    if (from === to) return formatDate(from, { day: 'numeric', month: 'long', year: 'numeric' });
    if (sameMonth) {
      var start = formatDate(from, { day: 'numeric' });
      var end = formatDate(to, { day: 'numeric', month: 'long', year: 'numeric' });
      return start + '–' + end;
    }
    return formatDate(from, { day: 'numeric', month: 'short', year: 'numeric' }) + ' — ' +
      formatDate(to, { day: 'numeric', month: 'short', year: 'numeric' });
  }

  function numberFormat(value, decimals) {
    return new Intl.NumberFormat('ru-RU', {
      minimumFractionDigits: decimals || 0,
      maximumFractionDigits: decimals || 0
    }).format(value);
  }

  function currencyFormat(amount, currency) {
    if (!isNumber(amount) || !currency) return '—';
    try {
      return new Intl.NumberFormat('ru-RU', {
        style: 'currency',
        currency: currency,
        maximumFractionDigits: 2
      }).format(amount);
    } catch (error) {
      return numberFormat(amount, 2) + ' ' + escapeHtml(currency);
    }
  }

  function compactNumber(value) {
    if (!isNumber(value)) return '';
    if (Math.abs(value) >= 1000000) return numberFormat(value / 1000000, 1) + ' млн';
    if (Math.abs(value) >= 10000) return numberFormat(value / 1000, 0) + ' тыс.';
    if (Math.abs(value) >= 1000) return numberFormat(value / 1000, 1) + ' тыс.';
    return numberFormat(value, 0);
  }

  function normalizeExpense(value) {
    if (isNumber(value)) return { amount: value, currency: null };
    if (!value || typeof value !== 'object') return { amount: null, currency: null };
    return {
      amount: isNumber(value.amount) ? value.amount : null,
      currency: typeof value.currency === 'string' ? value.currency : null
    };
  }

  function metricValue(record, metricIndex) {
    if (!record) return null;
    if (metricIndex === 3) return normalizeExpense(record.expenses).amount;
    var key = METRICS[metricIndex].key;
    return isNumber(record[key]) ? record[key] : null;
  }

  function pointCurrency(record) {
    var expense = normalizeExpense(record && record.expenses);
    return expense.currency;
  }

  function makeSeriesPoints(series, from, to, weekly) {
    var byDate = Object.create(null);
    (Array.isArray(series) ? series : []).forEach(function (item) {
      if (item && validDate(item.date)) byDate[item.date] = item;
    });

    var points = [];
    var cursor = from;
    while (cursor <= to) {
      var end = cursor;
      if (weekly) {
        end = shiftDate(cursor, (7 - dayOfWeek(cursor)) % 7);
        if (end > to) end = to;
      }

      var values = [null, null, null, null];
      var currencies = [null, null, null, null];
      var records = [];
      var complete = true;
      for (var date = cursor; date <= end; date = shiftDate(date, 1)) {
        if (!byDate[date]) {
          complete = false;
          continue;
        }
        records.push(byDate[date]);
      }

      for (var metricIndex = 0; metricIndex < 4; metricIndex += 1) {
        var metricParts = records.map(function (item) { return metricValue(item, metricIndex); });
        var hasFullCoverage = complete && records.length > 0 && metricParts.every(isNumber);
        if (hasFullCoverage) {
          values[metricIndex] = metricParts.reduce(function (sum, value) { return sum + value; }, 0);
          if (metricIndex === 3) {
            var codes = records.map(pointCurrency).filter(Boolean);
            currencies[metricIndex] = codes.length === records.length && codes.every(function (code) { return code === codes[0]; }) ? codes[0] : null;
          }
        } else if (!weekly && records.length === 1 && isNumber(metricParts[0])) {
          values[metricIndex] = metricParts[0];
          currencies[metricIndex] = metricIndex === 3 ? pointCurrency(records[0]) : null;
        }
      }

      points.push({ start: cursor, end: end, values: values, currencies: currencies });
      cursor = shiftDate(end, 1);
    }
    return points;
  }

  function statusDescription(status) {
    var normalized = String(status || '').toLowerCase();
    if (normalized === 'completed' || normalized === 'done' || normalized === 'success' || normalized === 'ready') {
      return { label: 'Готово', className: 'is-complete' };
    }
    if (normalized === 'failed' || normalized === 'error') {
      return { label: 'Ошибка', className: 'is-error' };
    }
    if (normalized === 'processing' || normalized === 'pending' || normalized === 'queued') {
      return { label: 'В обработке', className: 'is-pending' };
    }
    return { label: 'Статус неизвестен', className: 'is-unknown' };
  }

  function responseTime(request) {
    if (isNumber(request.responseTimeMs)) return numberFormat(request.responseTimeMs / 1000, 2) + ' с';
    if (isNumber(request.responseTimeSeconds)) return numberFormat(request.responseTimeSeconds, 2) + ' с';
    return '—';
  }

  function createdAtFormat(value, timeZone) {
    if (!value) return '—';
    var date = new Date(value);
    if (Number.isNaN(date.getTime())) return '—';
    var options = { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' };
    if (timeZone) options.timeZone = timeZone;
    return new Intl.DateTimeFormat('ru-RU', options).format(date);
  }

  function getPermissions(services, data) {
    var source = data && data.permissions ? data.permissions : {};
    var configured = services && services.permissions ? services.permissions : {};
    function permitted(key) {
      if (typeof source[key] === 'boolean') return source[key];
      return configured[key] === true;
    }
    return {
      canViewFinancials: permitted('canViewFinancials'),
      canViewHistory: permitted('canViewHistory'),
      canViewRequestDetails: permitted('canViewRequestDetails')
    };
  }

  function getHistoryUrl(from, to) {
    return '/requests?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to);
  }

  function getDetailsUrl(id) {
    return '/requests/' + encodeURIComponent(String(id));
  }

  function mount(root, services) {
    if (!root || !root.appendChild) throw new TypeError('dashboard.mount: root must be a DOM element');
    services = services || {};

    var page = root.matches && root.matches('[data-dashboard-content]') ? root : root.querySelector('[data-dashboard-content]');
    if (!page) {
      root.innerHTML = markup();
      page = root.querySelector('[data-dashboard-content]');
    }

    var state = {
      from: '',
      to: '',
      metric: 0,
      weekly: false,
      data: null,
      loading: false,
      error: null,
      activeIndex: null,
      points: [],
      permissions: getPermissions(services, null),
      organizationId: services.organizationId || null
    };

    var controller = null;
    var requestSequence = 0;
    var destroyed = false;
    var unsubscribeOrganization = null;
    var unsubscribeSession = null;

    var cardsNode = page.querySelector('[data-cards]');
    var chartNode = page.querySelector('[data-chart]');
    var chartContent = page.querySelector('[data-chart-content]');
    var tooltipNode = page.querySelector('[data-chart-tooltip]');
    var historySection = page.querySelector('[data-history-section]');
    var historyContent = page.querySelector('[data-history-content]');
    var periodLabel = page.querySelector('[data-period-label]');
    var periodDialog = page.querySelector('[data-period-dialog]');
    var periodForm = page.querySelector('[data-period-form]');
    var dateFrom = page.querySelector('[data-date-from]');
    var dateTo = page.querySelector('[data-date-to]');
    var periodError = page.querySelector('[data-period-error]');
    var notice = page.querySelector('[data-page-notice]');
    var chartTitle = page.querySelector('[data-chart-title]');

    var period = services.initialPeriod || (services.dashboard && services.dashboard.initialPeriod) || defaultPeriod();
    var fallbackPeriod = defaultPeriod();
    if (validDate(period.from) && validDate(period.to) && period.from <= period.to) {
      state.from = period.from;
      state.to = period.to;
    } else {
      state.from = fallbackPeriod.from;
      state.to = fallbackPeriod.to;
    }

    function announce(message) {
      notice.textContent = message || '';
      notice.hidden = !message;
    }

    function hasData() {
      return Boolean(state.data);
    }

    function permissions() {
      return getPermissions(services, state.data);
    }

    function currencyForMetric(index) {
      if (index !== 3) return null;
      var summary = state.data && state.data.summary ? state.data.summary : {};
      return normalizeExpense(summary.expenses).currency;
    }

    function valueLabel(value, metricIndex, currency) {
      if (!isNumber(value)) return '—';
      if (metricIndex === 3) return currencyFormat(value, currency);
      return numberFormat(value, 0);
    }

    function renderLoadingCards() {
      var count = permissions().canViewFinancials ? 4 : 3;
      cardsNode.style.setProperty('--cs-card-count', count);
      var html = '';
      for (var i = 0; i < count; i += 1) {
        html += '<div class="cs-dashboard__card cs-dashboard__card--skeleton" aria-hidden="true"><span></span><b></b></div>';
      }
      cardsNode.innerHTML = html;
    }

    function renderCards() {
      if (state.loading) {
        renderLoadingCards();
        return;
      }

      var p = permissions();
      var summary = state.data && state.data.summary ? state.data.summary : {};
      var availableMetrics = p.canViewFinancials ? METRICS : METRICS.slice(0, 3);
      cardsNode.style.setProperty('--cs-card-count', availableMetrics.length);
      cardsNode.innerHTML = availableMetrics.map(function (metric) {
        var index = METRICS.indexOf(metric);
        var rawValue = index === 3 ? normalizeExpense(summary.expenses).amount : summary[metric.key];
        var value = isNumber(rawValue) ? valueLabel(rawValue, index, index === 3 ? normalizeExpense(summary.expenses).currency : null) : '—';
        return '<button class="cs-dashboard__card' + (state.metric === index ? ' is-selected' : '') + '" type="button" data-metric="' + index + '" aria-pressed="' + String(state.metric === index) + '">' +
          '<span class="cs-dashboard__card-label">' + icon(metric.icon) + '<span>' + metric.label + '</span></span>' +
          '<strong class="cs-dashboard__card-value">' + escapeHtml(value) + '</strong>' +
          '</button>';
      }).join('');
    }

    function formatChartValue(value, metricIndex, currency) {
      if (!isNumber(value)) return 'Нет данных';
      if (metricIndex === 3) return currencyFormat(value, currency);
      return numberFormat(value, 0) + ' ' + METRICS[metricIndex].unit;
    }

    function chartLabel(point, weekly) {
      if (point.start === point.end) return formatDate(point.start, { day: 'numeric', month: 'short' });
      return formatDate(point.start, { day: 'numeric', month: 'short' }) + ' — ' +
        formatDate(point.end, { day: 'numeric', month: 'short' });
    }

    function renderChartMessage(message) {
      chartContent.innerHTML = '<div class="cs-dashboard__chart-message" role="status"><span>' + escapeHtml(message) + '</span></div>';
      tooltipNode.hidden = true;
      state.points = [];
      state.activeIndex = null;
    }

    function updateTooltip(index, layout) {
      if (!state.points.length || index < 0 || index >= state.points.length) {
        tooltipNode.hidden = true;
        return;
      }
      state.activeIndex = index;
      var point = state.points[index];
      var value = point.values[state.metric];
      var currency = point.currencies[state.metric] || currencyForMetric(state.metric);
      var text = formatChartValue(value, state.metric, currency);
      tooltipNode.innerHTML = '<span class="cs-dashboard__tooltip-date">' + escapeHtml(chartLabel(point, state.weekly)) + '</span>' +
        '<strong>' + escapeHtml(text) + '</strong>';
      tooltipNode.hidden = false;
      var tooltipWidth = tooltipNode.offsetWidth || 188;
      tooltipNode.style.left = Math.max(4, Math.min(layout.width - tooltipWidth - 4, layout.x[index] - tooltipWidth / 2)) + 'px';
      tooltipNode.style.top = Math.max(4, layout.y[index] - 66) + 'px';
      chartNode.setAttribute('aria-label', 'График. ' + chartLabel(point, state.weekly) + ': ' + text + '. Стрелки влево и вправо меняют интервал.');
      var markers = chartContent.querySelectorAll('[data-chart-marker]');
      markers.forEach(function (marker) {
        marker.classList.toggle('is-active', Number(marker.getAttribute('data-chart-marker')) === index);
      });
    }

    function renderChart() {
      if (state.loading) {
        renderChartMessage('');
        chartContent.innerHTML = '<div class="cs-dashboard__chart-skeleton" aria-hidden="true"><span></span><span></span><span></span><span></span></div>';
        return;
      }

      if (state.error || !state.data) {
        renderChartMessage('Данные графика пока недоступны.');
        return;
      }

      var isEmpty = state.data.empty === true || (state.data.summary && state.data.summary.requests === 0);
      var points = makeSeriesPoints(state.data.series, state.from, state.to, state.weekly);
      var hasValues = points.some(function (point) { return isNumber(point.values[state.metric]); });
      if (isEmpty) {
        renderChartMessage('За выбранный период обращений нет. Измените даты, чтобы посмотреть другой период.');
        return;
      }
      if (!hasValues) {
        renderChartMessage('Нет данных для построения графика.');
        return;
      }

      state.points = points;
      if (state.activeIndex == null || state.activeIndex >= points.length || !isNumber(points[state.activeIndex].values[state.metric])) {
        state.activeIndex = null;
      }

      var width = Math.max(280, Math.round(chartNode.clientWidth || 720));
      var height = Math.max(220, Math.round(chartNode.clientHeight || 300));
      var left = width < 430 ? 43 : 58;
      var right = width - 14;
      var top = 18;
      var bottom = height - 33;
      var innerHeight = bottom - top;
      var innerWidth = right - left;
      var values = points.map(function (point) { return point.values[state.metric]; }).filter(isNumber);
      var max = Math.max.apply(null, values);
      var step = max <= 5 ? 1 : Math.pow(10, Math.floor(Math.log10(max)));
      var axisMax = max === 0 ? 1 : Math.ceil(max / step) * step;
      var x = points.map(function (point, index) {
        return points.length === 1 ? left + innerWidth / 2 : left + innerWidth * index / (points.length - 1);
      });
      var y = points.map(function (point) {
        var value = point.values[state.metric];
        return isNumber(value) ? bottom - innerHeight * value / axisMax : null;
      });
      var horizontal = '';
      for (var tick = 0; tick <= 4; tick += 1) {
        var tickValue = axisMax * tick / 4;
        var tickY = bottom - innerHeight * tick / 4;
        horizontal += '<path class="cs-dashboard__grid-line" d="M' + left + ' ' + tickY + 'H' + right + '"/>' +
          '<text class="cs-dashboard__axis-label" x="' + (left - 9) + '" y="' + (tickY + 4) + '" text-anchor="end">' +
          escapeHtml(compactNumber(tickValue)) + '</text>';
      }

      var segments = [];
      var currentSegment = [];
      y.forEach(function (value, index) {
        if (value == null) {
          if (currentSegment.length) segments.push(currentSegment);
          currentSegment = [];
        } else {
          currentSegment.push(index);
        }
      });
      if (currentSegment.length) segments.push(currentSegment);

      var paths = '';
      segments.forEach(function (segment) {
        if (segment.length === 1) {
          var only = segment[0];
          paths += '<circle class="cs-dashboard__series-dot" cx="' + x[only] + '" cy="' + y[only] + '" r="4.5"/>';
        } else {
          var line = segment.map(function (index, position) {
            return (position ? 'L' : 'M') + x[index] + ' ' + y[index];
          }).join(' ');
          var area = line + ' L' + x[segment[segment.length - 1]] + ' ' + bottom + ' L' + x[segment[0]] + ' ' + bottom + ' Z';
          paths += '<path class="cs-dashboard__area" d="' + area + '"/><path class="cs-dashboard__line" d="' + line + '"/>';
          segment.forEach(function (index) {
            paths += '<circle class="cs-dashboard__series-dot" cx="' + x[index] + '" cy="' + y[index] + '" r="3.3"/>';
          });
        }
      });

      var labelStep = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(innerWidth / 84))));
      var labels = '';
      points.forEach(function (point, index) {
        if (index % labelStep !== 0 && index !== points.length - 1) return;
        labels += '<text class="cs-dashboard__axis-label cs-dashboard__date-label" x="' + x[index] + '" y="' + (height - 7) + '" text-anchor="middle">' +
          escapeHtml(chartLabel(point, state.weekly)) + '</text>';
      });

      var markerMarkup = points.map(function (point, index) {
        if (!isNumber(point.values[state.metric])) return '';
        return '<circle data-chart-marker="' + index + '" class="cs-dashboard__marker-hit" cx="' + x[index] + '" cy="' + y[index] + '" r="10"/>';
      }).join('');

      chartContent.innerHTML = '<svg class="cs-dashboard__svg" viewBox="0 0 ' + width + ' ' + height + '" role="img" aria-label="Динамика: ' +
        escapeHtml(METRICS[state.metric].title) + '">' +
        '<defs><linearGradient id="cs-dashboard-chart-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1b55ef" stop-opacity=".2"/><stop offset="1" stop-color="#1b55ef" stop-opacity=".015"/></linearGradient></defs>' +
        horizontal + paths + markerMarkup + labels + '</svg>';

      var layout = { width: width, x: x, y: y };
      chartNode._csDashboardLayout = layout;
      chartNode.onpointermove = function (event) {
        if (event.pointerType === 'touch') return;
        var bounds = chartNode.getBoundingClientRect();
        var pointerX = event.clientX - bounds.left;
        var svgScale = width / Math.max(1, bounds.width);
        var chartX = pointerX * svgScale;
        var nearest = 0;
        var distance = Infinity;
        x.forEach(function (pointX, index) {
          if (!isNumber(points[index].values[state.metric])) return;
          var nextDistance = Math.abs(pointX - chartX);
          if (nextDistance < distance) {
            nearest = index;
            distance = nextDistance;
          }
        });
        if (distance < Infinity && nearest !== state.activeIndex) updateTooltip(nearest, layout);
      };
      chartNode.onpointerdown = function (event) {
        var bounds = chartNode.getBoundingClientRect();
        var pointerX = (event.clientX - bounds.left) * width / Math.max(1, bounds.width);
        var nearest = 0;
        var distance = Infinity;
        x.forEach(function (pointX, index) {
          if (!isNumber(points[index].values[state.metric])) return;
          var nextDistance = Math.abs(pointX - pointerX);
          if (nextDistance < distance) {
            nearest = index;
            distance = nextDistance;
          }
        });
        if (distance < Infinity) updateTooltip(nearest, layout);
      };
      chartNode.onpointerleave = function () {
        if (document.activeElement !== chartNode) tooltipNode.hidden = true;
      };
      chartNode.onfocus = function () {
        if (state.activeIndex == null) {
          var first = points.findIndex(function (point) { return isNumber(point.values[state.metric]); });
          if (first >= 0) updateTooltip(first, layout);
        } else updateTooltip(state.activeIndex, layout);
      };
      chartNode.onkeydown = function (event) {
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight' && event.key !== 'Home' && event.key !== 'End') return;
        event.preventDefault();
        var index = state.activeIndex == null ? 0 : state.activeIndex;
        if (event.key === 'Home') index = 0;
        else if (event.key === 'End') index = points.length - 1;
        else index += event.key === 'ArrowRight' ? 1 : -1;
        index = Math.max(0, Math.min(points.length - 1, index));
        while (index >= 0 && index < points.length && !isNumber(points[index].values[state.metric])) {
          index += event.key === 'ArrowLeft' ? -1 : 1;
        }
        if (index >= 0 && index < points.length) updateTooltip(index, layout);
      };
      if (state.activeIndex != null) updateTooltip(state.activeIndex, layout);
      else {
        tooltipNode.hidden = true;
        chartNode.setAttribute('aria-label', 'График динамики ' + METRICS[state.metric].title + '. Используйте стрелки влево и вправо, чтобы выбрать дату или интервал.');
      }
    }

    function renderHistory() {
      var p = permissions();
      historySection.hidden = !p.canViewHistory;
      if (!p.canViewHistory) return;

      var historyLink = page.querySelector('[data-history-link]');
      historyLink.href = getHistoryUrl(state.from, state.to);

      if (state.loading) {
        historyContent.innerHTML = '<div class="cs-dashboard__table-skeleton" aria-hidden="true"><span></span><span></span><span></span><span></span></div>';
        return;
      }
      if (state.error) {
        historyContent.innerHTML = '<p class="cs-dashboard__history-empty">Список запросов пока недоступен.</p>';
        return;
      }

      var requests = state.data && Array.isArray(state.data.recentRequests) ? state.data.recentRequests.slice() : [];
      requests.sort(function (a, b) { return new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime(); });
      requests = requests.slice(0, 4);

      if (!requests.length) {
        historyContent.innerHTML = '<p class="cs-dashboard__history-empty">За выбранный период запросов нет.</p>';
        return;
      }

      var canOpenDetails = p.canViewRequestDetails;
      var timezone = state.data.timezone || undefined;
      var body = requests.map(function (request) {
        var id = request.id == null ? '' : String(request.id);
        var status = statusDescription(request.status);
        var idMarkup = canOpenDetails
          ? '<a href="' + getDetailsUrl(id) + '" data-request-link data-route-link>' + escapeHtml(id) + '</a>'
          : '<span>' + escapeHtml(id) + '</span>';
        var detailsMarkup = canOpenDetails
          ? '<a class="cs-dashboard__row-open" href="' + getDetailsUrl(id) + '" data-request-link data-route-link aria-label="Открыть запрос ' + escapeHtml(id) + '">' + icon('chevron') + '</a>'
          : '<span class="cs-dashboard__row-open-placeholder" aria-hidden="true"></span>';
        return '<tr>' +
          '<td data-label="ID запроса">' + idMarkup + '</td>' +
          '<td data-label="Дата и время">' + escapeHtml(createdAtFormat(request.createdAt, timezone)) + '</td>' +
          '<td data-label="Статус"><span class="cs-dashboard__status ' + status.className + '"><span aria-hidden="true"></span>' + status.label + '</span></td>' +
          '<td data-label="Время ответа">' + escapeHtml(responseTime(request)) + '</td>' +
          '<td class="cs-dashboard__row-open-cell">' + detailsMarkup + '</td>' +
          '</tr>';
      }).join('');

      historyContent.innerHTML = '<div class="cs-dashboard__table-wrap"><table class="cs-dashboard__table">' +
        '<thead><tr><th scope="col">ID запроса</th><th scope="col">Дата и время</th><th scope="col">Статус</th><th scope="col">Время ответа</th><th scope="col"><span class="cs-dashboard__visually-hidden">Открыть</span></th></tr></thead>' +
        '<tbody>' + body + '</tbody></table></div>';
    }

    function renderStatus() {
      var statusNode = page.querySelector('[data-service-status]');
      var label = page.querySelector('[data-service-label]');
      var status = state.data && state.data.serviceStatus ? state.data.serviceStatus.status : null;
      statusNode.classList.remove('is-healthy', 'is-degraded', 'is-unavailable');
      if (status === 'operational') {
        statusNode.classList.add('is-healthy');
        label.textContent = 'Сервис работает';
      } else if (status === 'degraded') {
        statusNode.classList.add('is-degraded');
        label.textContent = 'Есть ограничения';
      } else if (status === 'unavailable') {
        statusNode.classList.add('is-unavailable');
        label.textContent = 'Сервис недоступен';
      } else {
        label.textContent = 'Статус неизвестен';
      }
    }

    function render() {
      page.setAttribute('aria-busy', String(state.loading));
      periodLabel.textContent = formatPeriod(state.from, state.to);
      renderStatus();
      renderCards();
      page.querySelectorAll('[data-granularity]').forEach(function (button) {
        button.setAttribute('aria-pressed', String(button.getAttribute('data-granularity') === (state.weekly ? 'week' : 'day')));
      });

      if (state.error) {
        announce(state.error.message || 'Не удалось загрузить данные.');
        var retry = '<button class="cs-dashboard__retry" type="button" data-retry>Повторить загрузку</button>';
        notice.innerHTML = '<span>' + escapeHtml(state.error.message || 'Не удалось загрузить данные.') + '</span>' + retry;
      } else {
        announce('');
      }

      chartTitle.textContent = 'Динамика ' + METRICS[state.metric].title;
      renderChart();
      renderHistory();
    }

    function sessionExpired(error) {
      var status = error && (error.status || error.statusCode);
      return status === 401 || (error && error.code === 'SESSION_EXPIRED');
    }

    function load() {
      if (destroyed) return Promise.resolve();
      if (controller) controller.abort();
      controller = typeof AbortController === 'function' ? new AbortController() : null;
      var sequence = ++requestSequence;
      var getOverview = services.dashboard && services.dashboard.getOverview;
      state.data = null;
      state.error = null;
      state.loading = true;
      state.activeIndex = null;
      state.permissions = getPermissions(services, null);
      render();

      if (typeof getOverview !== 'function') {
        state.loading = false;
        state.error = new Error('Сервис обзора не подключён.');
        render();
        return Promise.resolve();
      }

      var params = {
        from: state.from,
        to: state.to,
        granularity: 'day',
        organizationId: state.organizationId,
        signal: controller ? controller.signal : undefined
      };

      return Promise.resolve().then(function () {
        return getOverview.call(services.dashboard, params);
      }).then(function (response) {
        if (destroyed || sequence !== requestSequence) return;
        var data = response && response.data && !response.summary ? response.data : response;
        state.data = data || {};
        state.permissions = getPermissions(services, state.data);
        state.loading = false;
        state.error = null;
        render();
      }).catch(function (error) {
        if (destroyed || sequence !== requestSequence || (error && error.name === 'AbortError')) return;
        state.loading = false;
        state.data = null;
        state.error = error instanceof Error ? error : new Error('Не удалось загрузить данные.');
        if (sessionExpired(error)) {
          var onExpired = services.auth && (services.auth.onSessionExpired || services.auth.redirectToLogin);
          if (typeof onExpired === 'function') onExpired.call(services.auth);
          state.error = new Error('Срок действия сессии истёк. Войдите в кабинет снова.');
        }
        render();
      });
    }

    function openPeriod() {
      dateFrom.value = state.from;
      dateTo.value = state.to;
      periodError.textContent = '';
      if (typeof periodDialog.showModal === 'function') periodDialog.showModal();
      else periodDialog.setAttribute('open', '');
      dateFrom.focus();
    }

    function closePeriod() {
      if (typeof periodDialog.close === 'function' && periodDialog.open) periodDialog.close();
      else periodDialog.removeAttribute('open');
    }

    function onPeriodSubmit(event) {
      event.preventDefault();
      var from = dateFrom.value;
      var to = dateTo.value;
      if (!validDate(from) || !validDate(to)) {
        periodError.textContent = 'Укажите обе даты периода.';
        return;
      }
      if (from > to) {
        periodError.textContent = 'Начало периода не может быть позже окончания.';
        dateFrom.focus();
        return;
      }
      state.from = from;
      state.to = to;
      state.activeIndex = null;
      closePeriod();
      load();
    }

    function onClick(event) {
      var metricButton = event.target.closest('[data-metric]');
      if (metricButton && page.contains(metricButton)) {
        state.metric = Number(metricButton.getAttribute('data-metric'));
        state.activeIndex = null;
        renderCards();
        chartTitle.textContent = 'Динамика ' + METRICS[state.metric].title;
        renderChart();
        return;
      }

      var granularity = event.target.closest('[data-granularity]');
      if (granularity && page.contains(granularity)) {
        state.weekly = granularity.getAttribute('data-granularity') === 'week';
        state.activeIndex = null;
        page.querySelectorAll('[data-granularity]').forEach(function (button) {
          button.setAttribute('aria-pressed', String(button === granularity));
        });
        renderChart();
        return;
      }

      if (event.target.closest('[data-open-period]')) openPeriod();
      if (event.target.closest('[data-close-period]')) closePeriod();
      if (event.target.closest('[data-retry]')) load();

      var routeLink = event.target.closest('a[data-route-link]');
      if (routeLink && services.navigation && typeof services.navigation.navigate === 'function' && !event.metaKey && !event.ctrlKey && !event.shiftKey && event.button === 0) {
        event.preventDefault();
        services.navigation.navigate(routeLink.getAttribute('href'));
      }
    }

    function onOrganizationChange(nextOrganization) {
      state.organizationId = nextOrganization && typeof nextOrganization === 'object'
        ? (nextOrganization.id || nextOrganization.organizationId || null)
        : (nextOrganization || null);
      state.data = null;
      state.error = null;
      state.activeIndex = null;
      load();
    }

    function onResize() {
      if (!state.loading && !state.error && state.data) renderChart();
    }

    page.addEventListener('click', onClick);
    window.addEventListener('resize', onResize, { passive: true });
    periodForm.addEventListener('submit', onPeriodSubmit);
    periodDialog.addEventListener('cancel', function () { periodError.textContent = ''; });
    if (services.organizations && typeof services.organizations.subscribe === 'function') {
      unsubscribeOrganization = services.organizations.subscribe(onOrganizationChange);
    } else if (typeof services.onOrganizationChange === 'function') {
      unsubscribeOrganization = services.onOrganizationChange(onOrganizationChange);
    }

    load();

    return {
      refresh: load,
      setPeriod: function (from, to) {
        if (!validDate(from) || !validDate(to) || from > to) throw new RangeError('Invalid dashboard period');
        state.from = from;
        state.to = to;
        return load();
      },
      destroy: function () {
        destroyed = true;
        requestSequence += 1;
        if (controller) controller.abort();
        page.removeEventListener('click', onClick);
        window.removeEventListener('resize', onResize);
        periodForm.removeEventListener('submit', onPeriodSubmit);
        if (typeof unsubscribeOrganization === 'function') unsubscribeOrganization();
        if (typeof unsubscribeSession === 'function') unsubscribeSession();
        if (periodDialog.open && typeof periodDialog.close === 'function') periodDialog.close();
      }
    };
  }

  window.CreditShieldPages = window.CreditShieldPages || {};
  window.CreditShieldPages.dashboard = { mount: mount };
}());
