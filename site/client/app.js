'use strict';

document.documentElement.classList.add('js');

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

// Header and mobile navigation.
const header = $('#site-header');
const menuToggle = $('#menu-toggle');
const mainNav = $('#main-nav');
const updateHeader = () => header.classList.toggle('is-scrolled', window.scrollY > 8);
updateHeader();
window.addEventListener('scroll', updateHeader, { passive: true });

function closeMenu({ returnFocus = false } = {}) {
  if (!menuToggle || !mainNav) return;
  mainNav.classList.remove('is-open');
  menuToggle.setAttribute('aria-expanded', 'false');
  menuToggle.setAttribute('aria-label', 'Открыть меню');
  if (returnFocus) menuToggle.focus();
}

menuToggle?.addEventListener('click', () => {
  const open = menuToggle.getAttribute('aria-expanded') !== 'true';
  menuToggle.setAttribute('aria-expanded', String(open));
  menuToggle.setAttribute('aria-label', open ? 'Закрыть меню' : 'Открыть меню');
  mainNav.classList.toggle('is-open', open);
});

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && menuToggle?.getAttribute('aria-expanded') === 'true') {
    closeMenu({ returnFocus: true });
  }
});

$$('#main-nav a').forEach((link) => link.addEventListener('click', () => closeMenu()));

// Lightweight, accessible notices for sections that are not available yet.
let toastTimer;
function notify(message) {
  const toast = $('#toast');
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add('is-visible');
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove('is-visible'), 3600);
}

$$('[data-notice]').forEach((button) => {
  button.addEventListener('click', () => {
    notify(button.dataset.notice || 'Раздел пока не подключён.');
    closeMenu();
  });
});

// The three workflow steps remain visible; controls only change the selected step.
const stepButtons = $$('.step-item');
let selectedStep = 0;
function selectStep(index) {
  if (!stepButtons.length) return;
  selectedStep = (index + stepButtons.length) % stepButtons.length;
  stepButtons.forEach((button, i) => {
    const selected = i === selectedStep;
    button.classList.toggle('is-selected', selected);
    button.setAttribute('aria-pressed', String(selected));
  });
  $('#steps-counter').textContent = `${String(selectedStep + 1).padStart(2, '0')} / 03`;
}
$('#step-prev')?.addEventListener('click', () => selectStep(selectedStep - 1));
$('#step-next')?.addEventListener('click', () => selectStep(selectedStep + 1));
stepButtons.forEach((button) => button.addEventListener('click', () => selectStep(Number(button.dataset.step))));

// The current conversation instance is reused for every question.
const phoneMessages = $('#phone-messages');
const conversation = {
  initial: [
    ['bank', 'У вас не было просрочек. Но у вас высокая долговая нагрузка, из каждых 100 рублей дохода около 60 уже уходит на выплаты по кредитам.'],
    ['user', 'Я же плачу вовремя. Почему это важно?'],
    ['bank', 'Вы справляетесь с нынешними платежами. Вопрос в том, сколько останется на обычные расходы, если добавится ещё один.'],
    ['user', 'Что я могу сделать?'],
    ['bank', 'Посмотрите, сколько у вас обычно остаётся к концу месяца. Сравните эту сумму с платежом по новому кредиту. Если денег остаётся впритык, можно вернуться к заявке, когда закончится один из текущих кредитов.']
  ],
  debt: [
    ['bank', 'У вас не было просрочек. Но у вас высокая долговая нагрузка, из каждых 100 рублей дохода около 60 уже уходит на выплаты по кредитам.'],
    ['user', 'Я же плачу вовремя. Почему это важно?'],
    ['bank', 'Вы справляетесь с нынешними платежами. Вопрос в том, сколько останется на обычные расходы, если добавится ещё один.']
  ],
  change: [
    ['bank', 'У вас не было просрочек. Но у вас высокая долговая нагрузка, из каждых 100 рублей дохода около 60 уже уходит на выплаты по кредитам.'],
    ['user', 'Что я могу сделать?'],
    ['bank', 'Посмотрите, сколько у вас обычно остаётся к концу месяца. Сравните эту сумму с платежом по новому кредиту. Если денег остаётся впритык, можно вернуться к заявке, когда закончится один из текущих кредитов.']
  ],
  unknown: [
    ['bank', 'По доступным данным определить причину отказа нельзя.'],
    ['user', 'А если причина неизвестна?'],
    ['bank', 'Модель показывает, какие факторы повлияли на оценку риска. Точная причина решения по этим данным неизвестна.']
  ]
};
let currentConversation = 'initial';
let chatAnimationTimer = 0;

function renderConversation(name, { scroll = true } = {}) {
  const messages = conversation[name] || conversation.initial;
  currentConversation = name;
  window.clearTimeout(chatAnimationTimer);
  phoneMessages.replaceChildren();
  const fragment = document.createDocumentFragment();
  messages.forEach(([sender, text]) => {
    const bubble = document.createElement('div');
    bubble.className = `phone-bubble${sender === 'user' ? ' phone-user' : ''}`;
    const speaker = document.createElement('strong');
    speaker.className = 'phone-speaker';
    speaker.textContent = sender === 'user' ? 'Клиент' : 'Банк';
    const message = document.createElement('span');
    message.textContent = text;
    bubble.append(speaker, message);
    fragment.append(bubble);
  });
  phoneMessages.append(fragment);
  if (scroll) {
    chatAnimationTimer = window.setTimeout(() => {
      phoneMessages.scrollTop = phoneMessages.scrollHeight;
    }, 40);
  }
  $$('.question-button').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.question === name));
  });
}

$$('.question-button').forEach((button) => {
  button.addEventListener('click', () => renderConversation(button.dataset.question));
});
$('#unknown-question')?.addEventListener('click', () => renderConversation('unknown'));
$('#restart-chat')?.addEventListener('click', () => renderConversation('initial'));
$('#hero-question')?.addEventListener('click', () => {
  renderConversation('change');
  $('#conversation').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  window.setTimeout(() => $('.question-button[data-question="change"]')?.focus(), 350);
});

// Copy the actual JSON string without line numbers or presentation markup.
const codeSample = `{
  "features": {
    "RevolvingUtilizationOfUnsecuredLines": 0.72,
    "age": 43,
    "NumberOfTime30-59DaysPastDueNotWorse": 1,
    "DebtRatio": 0.36,
    "MonthlyIncome": 5200,
    "NumberOfOpenCreditLinesAndLoans": 8,
    "NumberOfTimes90DaysLate": 0,
    "NumberRealEstateLoansOrLines": 1,
    "NumberOfTime60-89DaysPastDueNotWorse": 0,
    "NumberOfDependents": 1
  }
}`;
$('#copy-code')?.addEventListener('click', async () => {
  const button = $('#copy-code');
  try {
    await navigator.clipboard.writeText(codeSample);
    button.textContent = 'Скопировано';
  } catch {
    button.textContent = 'Выделите код вручную';
  }
  window.setTimeout(() => { button.textContent = 'Копировать'; }, 2600);
});

// Optional parallax is deliberately subtle and disabled for reduced motion / touch.
const heroVisual = $('.hero-visual');
if (heroVisual && matchMedia('(hover: hover) and (pointer: fine)').matches && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
  $('.hero')?.addEventListener('pointermove', (event) => {
    const bounds = $('.hero').getBoundingClientRect();
    const x = ((event.clientX - bounds.left) / bounds.width - 0.5) * 12;
    const y = ((event.clientY - bounds.top) / bounds.height - 0.5) * 12;
    heroVisual.style.setProperty('--parallax-x', `${x}px`);
    heroVisual.style.setProperty('--parallax-y', `${y}px`);
  }, { passive: true });
}

// Contact form: validate locally and surface server-side validation or CSRF errors.
const contactForm = $('#contact-form');
const formStatus = $('#form-status');
const submitButton = $('#contact-submit');
const fields = [
  { input: $('#organization'), error: $('#organization-error'), message: 'Укажите организацию.' },
  { input: $('#name'), error: $('#name-error'), message: 'Укажите имя буквами (не менее двух букв).' },
  { input: $('#email'), error: $('#email-error'), message: 'Введите рабочую почту в формате name@example.org.' },
  { input: $('#phone'), error: $('#phone-error'), message: 'Введите телефон с 10–15 цифрами или оставьте поле пустым.', optional: true }
];

function setFieldError(field, message) {
  field.input.setAttribute('aria-invalid', String(Boolean(message)));
  field.error.textContent = message || '';
}
function validateContact() {
  let firstInvalid = null;
  fields.forEach((field) => {
    const value = field.input.value.trim();
    field.input.value = value;
    let message = '';
    if (!value && field.optional) message = '';
    else if (!value) message = field.message;
    else if (field.input.type === 'email' && !field.input.validity.valid) message = field.message;
    else if (field.input.id === 'name' && ((value.match(/\p{L}/gu) || []).length < 2 || /\d/.test(value))) message = field.message;
    else if (field.input.id === 'phone' && !/^\+?[\d\s().-]+$/.test(value)) message = field.message;
    else if (field.input.id === 'phone' && ((value.match(/\d/g) || []).length < 10 || (value.match(/\d/g) || []).length > 15)) message = field.message;
    setFieldError(field, message);
    if (message && !firstInvalid) firstInvalid = field.input;
  });
  if (firstInvalid) firstInvalid.focus();
  return !firstInvalid;
}
fields.forEach(({ input, error }) => {
  input.addEventListener('input', () => {
    error.textContent = '';
    input.removeAttribute('aria-invalid');
    formStatus.textContent = '';
  });
});

contactForm?.addEventListener('submit', (event) => {
  event.preventDefault();
  if (submitButton.disabled || !validateContact()) return;
  void (async () => {
    const originalLabel = submitButton.textContent;
    submitButton.disabled = true;
    formStatus.textContent = 'Отправляем заявку…';
    try {
      const csrfResponse = await fetch('/_site/auth/csrf', {
        credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' }
      });
      const csrfData = await csrfResponse.json().catch(() => ({}));
      if (!csrfResponse.ok) throw new Error(csrfData.detail || `Сервис безопасной отправки временно недоступен (HTTP ${csrfResponse.status}). Повторите попытку.`);
      if (!csrfData.csrfToken) throw new Error('Сервис безопасности не вернул токен отправки. Повторите попытку.');
      const response = await fetch('/_site/public/applications', {
        method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRF-Token': csrfData.csrfToken },
        body: JSON.stringify({
          organization: $('#organization').value.trim(),
          organizationType: $('#organization-type')?.value || 'bank',
          name: $('#name').value.trim(),
          email: $('#email').value.trim(),
          phone: normalizePhone($('#phone')?.value.trim() || '')
        })
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || 'Не удалось отправить заявку. Проверьте данные и повторите попытку.');
      formStatus.textContent = `${data.message || 'Заявка отправлена.'} Номер: ${data.applicationNumber}.`;
      contactForm.reset();
      fields.forEach(({ input }) => { input.removeAttribute('aria-invalid'); });
    } catch (error) {
      formStatus.textContent = error.message || 'Сервис временно недоступен. Попробуйте позже.';
    } finally {
      submitButton.disabled = false;
      submitButton.textContent = originalLabel;
    }
  })();
});

function normalizePhone(value) {
  const raw = String(value || '').trim();
  if (!raw) return null;
  const digits = raw.replace(/\D/g, '');
  if (digits.startsWith('00')) return '+' + digits.slice(2);
  return (raw.startsWith('+') ? '+' : '') + digits;
}

// Progressive reveal: content is fully visible when JavaScript is unavailable.
const revealItems = $$('.hero-copy, .steps-grid, .conversation-copy, .integration-copy, .code-panel, .data-copy, .data-shield, .contact-card');
if ('IntersectionObserver' in window && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
  revealItems.forEach((element) => element.classList.add('reveal'));
  const observer = new IntersectionObserver((entries, instance) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add('is-visible');
        instance.unobserve(entry.target);
      }
    });
  }, { threshold: 0.08 });
  revealItems.forEach((element) => observer.observe(element));
}

// Ensure the page starts in the selected initial chat state.
renderConversation('initial', { scroll: false });
