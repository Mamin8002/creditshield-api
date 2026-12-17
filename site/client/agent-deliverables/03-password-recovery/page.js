(function registerRecoveryPage(window, document) {
  'use strict';

  const ROOT_CLASS = 'cs-page--recovery';
  const instances = new WeakMap();
  const INVALID_LINK_CODES = new Set([
    'LINK_INVALID',
    'LINK_EXPIRED',
    'LINK_USED',
    'TOKEN_INVALID',
    'TOKEN_EXPIRED',
    'TOKEN_USED'
  ]);
  const POLICY_CODES = new Set(['PASSWORD_POLICY', 'PASSWORD_TOO_WEAK']);

  const ICONS = {
    mail: '<svg class="cs-recovery__icon" viewBox="0 0 56 56" aria-hidden="true"><rect x="5" y="11" width="46" height="34" rx="4"></rect><path d="m7 14 21 17 21-17"></path></svg>',
    success: '<svg class="cs-recovery__icon" viewBox="0 0 56 56" aria-hidden="true"><circle cx="28" cy="28" r="22"></circle><path d="m17 28 8 8 15-17"></path></svg>',
    eye: '<svg viewBox="0 0 26 22" aria-hidden="true"><path d="M1.5 11S5.7 4 13 4s11.5 7 11.5 7-4.2 7-11.5 7S1.5 11 1.5 11Z"></path><circle cx="13" cy="11" r="3.5"></circle><path data-eye-slash d="M3 2 23 20"></path></svg>'
  };

  const MARKUP = `
    <div class="cs-recovery__layout">
      <section class="cs-recovery__main" aria-label="Форма восстановления">
        <a class="cs-recovery__brand" href="/" aria-label="CreditShield — главная">
          <img src="/agent-deliverables/03-password-recovery/assets/logo.svg" alt="CreditShield" width="279" height="52">
        </a>

        <div class="cs-recovery__content">
          <a class="cs-recovery__back" href="/login">← Ко входу</a>

          <section class="cs-recovery__step" data-recovery-step="request">
            <h1 tabindex="-1">Восстановление<br>пароля</h1>
            <p>Укажите рабочую почту, чтобы получить ссылку для смены пароля.</p>
            <form class="cs-recovery__form" data-form="request" novalidate>
              <div class="cs-recovery__field">
                <label for="cs-recovery-email">Рабочая почта</label>
                <input class="cs-recovery__input" id="cs-recovery-email" type="email" autocomplete="email" autocapitalize="none" spellcheck="false" inputmode="email" required aria-describedby="cs-recovery-email-error">
                <small class="cs-recovery__field-error" id="cs-recovery-email-error" role="alert"></small>
              </div>
              <button class="cs-recovery__primary" type="submit" data-request-submit>
                <span data-request-label>Отправить ссылку</span><span aria-hidden="true">→</span>
              </button>
            </form>
          </section>

          <section class="cs-recovery__step cs-recovery__step--with-icon" data-recovery-step="sent" hidden>
            ${ICONS.mail}
            <h1 tabindex="-1">Проверьте почту</h1>
            <p>Если аккаунт существует, мы отправили письмо со ссылкой для смены пароля.</p>
            <button class="cs-recovery__retry" type="button" data-retry disabled>
              <span data-retry-label>Отправить повторно через</span>
              <span data-retry-countdown aria-live="off">01:00</span>
            </button>
          </section>

          <section class="cs-recovery__step" data-recovery-step="password" hidden>
            <h1 tabindex="-1">Новый пароль</h1>
            <form class="cs-recovery__form" data-form="password" novalidate>
              <div class="cs-recovery__field">
                <label for="cs-recovery-password">Новый пароль</label>
                <div class="cs-recovery__password-wrap">
                  <input class="cs-recovery__input" id="cs-recovery-password" type="password" autocomplete="new-password" required aria-describedby="cs-recovery-policy cs-recovery-password-error">
                  <button class="cs-recovery__password-toggle" type="button" data-password-toggle="cs-recovery-password" aria-label="Показать новый пароль">
                    ${ICONS.eye}
                  </button>
                </div>
                <p class="cs-recovery__policy" id="cs-recovery-policy">Требования к паролю будут проверены сервисом при сохранении.</p>
                <ul class="cs-recovery__policy-list" data-policy-list hidden></ul>
                <small class="cs-recovery__field-error" id="cs-recovery-password-error" role="alert"></small>
              </div>

              <div class="cs-recovery__field">
                <label for="cs-recovery-confirm">Повторите пароль</label>
                <div class="cs-recovery__password-wrap">
                  <input class="cs-recovery__input" id="cs-recovery-confirm" type="password" autocomplete="new-password" required aria-describedby="cs-recovery-match cs-recovery-confirm-error">
                  <button class="cs-recovery__password-toggle" type="button" data-password-toggle="cs-recovery-confirm" aria-label="Показать повтор пароля">
                    ${ICONS.eye}
                  </button>
                </div>
                <p class="cs-recovery__match" id="cs-recovery-match" data-match=""></p>
                <small class="cs-recovery__field-error" id="cs-recovery-confirm-error" role="alert"></small>
              </div>

              <button class="cs-recovery__primary" type="submit" data-password-submit>
                <span data-password-submit-label>Сохранить пароль</span><span aria-hidden="true">→</span>
              </button>
            </form>
          </section>

          <section class="cs-recovery__step cs-recovery__step--with-icon" data-recovery-step="done" hidden>
            ${ICONS.success}
            <h1 tabindex="-1">Пароль изменён</h1>
            <p>Теперь вы можете войти с новым паролем.</p>
            <a class="cs-recovery__primary cs-recovery__primary--link" href="/login">Перейти ко входу <span aria-hidden="true">→</span></a>
          </section>

          <section class="cs-recovery__step" data-recovery-step="invalid" hidden>
            <h1 tabindex="-1">Ссылка недействительна</h1>
            <p>Срок действия ссылки истёк или её уже использовали.</p>
            <button class="cs-recovery__primary" type="button" data-restart>
              Запросить новую ссылку <span aria-hidden="true">→</span>
            </button>
          </section>

          <p class="cs-recovery__notice" data-notice role="alert" aria-live="assertive" hidden></p>
        </div>

        <footer class="cs-recovery__footer">
          <span>© CreditShield</span>
          <a href="/privacy">Конфиденциальность</a>
        </footer>
      </section>

      <aside class="cs-recovery__visual" aria-hidden="true"></aside>
    </div>
  `;

  function isPlainObject(value) {
    return value !== null && typeof value === 'object';
  }

  function getCode(error) {
    return isPlainObject(error) && typeof error.code === 'string'
      ? error.code.toUpperCase()
      : '';
  }

  function getRetryAfter(error) {
    if (!isPlainObject(error)) return 0;
    const seconds = Number(error.retryAfterSeconds);
    return Number.isFinite(seconds) && seconds > 0
      ? Math.min(Math.ceil(seconds), 86400)
      : 0;
  }

  function mount(root, services) {
    if (!root || typeof root.replaceChildren !== 'function') {
      throw new TypeError('CreditShield recovery requires a DOM root element.');
    }

    const existing = instances.get(root);
    if (existing) existing.unmount();

    const serviceSet = isPlainObject(services) ? services : {};
    root.classList.add(ROOT_CLASS);
    root.innerHTML = MARKUP;
    root.dataset.recoveryState = 'request';

    const $ = (selector) => root.querySelector(selector);
    const $$ = (selector) => Array.from(root.querySelectorAll(selector));

    const elements = {
      email: $('#cs-recovery-email'),
      emailError: $('#cs-recovery-email-error'),
      requestForm: $('[data-form="request"]'),
      requestSubmit: $('[data-request-submit]'),
      requestLabel: $('[data-request-label]'),
      retryButton: $('[data-retry]'),
      retryLabel: $('[data-retry-label]'),
      retryCountdown: $('[data-retry-countdown]'),
      passwordForm: $('[data-form="password"]'),
      password: $('#cs-recovery-password'),
      passwordError: $('#cs-recovery-password-error'),
      confirm: $('#cs-recovery-confirm'),
      confirmError: $('#cs-recovery-confirm-error'),
      match: $('#cs-recovery-match'),
      policy: $('#cs-recovery-policy'),
      policyList: $('[data-policy-list]'),
      passwordSubmit: $('[data-password-submit]'),
      passwordSubmitLabel: $('[data-password-submit-label]'),
      notice: $('[data-notice]'),
      restart: $('[data-restart]')
    };

    let active = true;
    let busy = false;
    let currentStep = 'request';
    let recoveryToken = null;
    let retryDeadline = 0;
    let retryInterval = 0;

    function setNotice(message, role) {
      elements.notice.textContent = message || '';
      elements.notice.hidden = !message;
      if (role) {
        elements.notice.setAttribute('role', role);
        elements.notice.setAttribute('aria-live', role === 'status' ? 'polite' : 'assertive');
      }
    }

    function clearTimer() {
      if (retryInterval) window.clearInterval(retryInterval);
      retryInterval = 0;
      retryDeadline = 0;
    }

    function formatRemaining(seconds) {
      const minutes = Math.floor(seconds / 60);
      const remainder = seconds % 60;
      return `${String(minutes).padStart(2, '0')}:${String(remainder).padStart(2, '0')}`;
    }

    function updateRetryButton() {
      const remaining = Math.max(0, Math.ceil((retryDeadline - Date.now()) / 1000));
      const waiting = remaining > 0;
      elements.retryButton.disabled = waiting || busy;
      elements.retryLabel.textContent = waiting ? 'Отправить повторно через' : 'Отправить повторно';
      elements.retryCountdown.hidden = !waiting;
      elements.retryCountdown.textContent = waiting ? formatRemaining(remaining) : '';
      if (!waiting && retryInterval) {
        window.clearInterval(retryInterval);
        retryInterval = 0;
      }
    }

    function startCooldown(seconds) {
      clearTimer();
      const valid = Number.isFinite(Number(seconds)) && Number(seconds) >= 0
        ? Math.min(Math.ceil(Number(seconds)), 86400)
        : 60;
      retryDeadline = Date.now() + valid * 1000;
      updateRetryButton();
      if (valid > 0) retryInterval = window.setInterval(updateRetryButton, 250);
    }

    function clearPasswordFields() {
      elements.password.value = '';
      elements.confirm.value = '';
      elements.password.type = 'password';
      elements.confirm.type = 'password';
      $$('[data-password-toggle]').forEach((button) => {
        const target = button.getAttribute('data-password-toggle');
        const label = target === 'cs-recovery-password'
          ? 'Показать новый пароль'
          : 'Показать повтор пароля';
        button.setAttribute('aria-label', label);
        const slash = button.querySelector('[data-eye-slash]');
        if (slash) slash.hidden = false;
      });
      elements.passwordError.textContent = '';
      elements.confirmError.textContent = '';
      elements.match.textContent = '';
      elements.match.dataset.match = '';
      elements.password.removeAttribute('aria-invalid');
      elements.confirm.removeAttribute('aria-invalid');
      renderPolicy(null);
    }

    function showStep(step, options) {
      const settings = options || {};
      if (!active) return;
      clearTimer();
      setNotice('');
      currentStep = step;
      root.dataset.recoveryState = step;

      $$('[data-recovery-step]').forEach((section) => {
        section.hidden = section.getAttribute('data-recovery-step') !== step;
      });

      if (step !== 'password') {
        clearPasswordFields();
        recoveryToken = null;
      }

      if (settings.focus !== false) {
        const heading = $(`[data-recovery-step="${step}"] h1`);
        if (heading) heading.focus();
      }
    }

    function setBusy(kind, value) {
      busy = value;
      if (kind === 'request') {
        elements.email.disabled = value;
        elements.requestSubmit.disabled = value;
        elements.requestLabel.textContent = value ? 'Отправляем…' : 'Отправить ссылку';
      }
      if (kind === 'password') {
        elements.password.disabled = value;
        elements.confirm.disabled = value;
        elements.passwordSubmit.disabled = value;
        $$('[data-password-toggle]').forEach((button) => { button.disabled = value; });
        elements.passwordSubmitLabel.textContent = value ? 'Сохраняем…' : 'Сохранить пароль';
      }
      if (kind === 'retry') updateRetryButton();
    }

    function serviceUnavailable() {
      setNotice('Сервис временно недоступен. Повторите попытку позже.');
    }

    async function invokeService(name, payload) {
      const service = serviceSet[name];
      if (typeof service !== 'function') {
        const error = new Error('Required recovery service is not configured.');
        error.code = 'SERVICE_UNAVAILABLE';
        throw error;
      }
      return service(payload);
    }

    function isInvalidLinkError(error) {
      return INVALID_LINK_CODES.has(getCode(error));
    }

    function errorMessage(error) {
      if (POLICY_CODES.has(getCode(error))) {
        return 'Пароль не соответствует требованиям сервиса.';
      }
      return 'Сервис временно недоступен. Повторите попытку позже.';
    }

    function setEmailError(message) {
      elements.emailError.textContent = message || '';
      if (message) elements.email.setAttribute('aria-invalid', 'true');
      else elements.email.removeAttribute('aria-invalid');
    }

    function validateEmail() {
      elements.email.value = elements.email.value.trim();
      const value = elements.email.value;
      if (!value || !elements.email.validity.valid) {
        setEmailError('Введите рабочую почту в формате name@example.org');
        elements.email.focus();
        return false;
      }
      setEmailError('');
      return true;
    }

    function renderPolicy(result) {
      elements.policyList.replaceChildren();
      elements.policyList.hidden = true;

      if (!result || typeof result.valid !== 'boolean') {
        elements.policy.textContent = 'Требования к паролю будут проверены сервисом при сохранении.';
        return;
      }

      const requirements = Array.isArray(result.requirements) ? result.requirements : [];
      if (requirements.length) {
        elements.policy.textContent = 'Требования к паролю:';
        requirements.forEach((requirement) => {
          if (!isPlainObject(requirement) || typeof requirement.label !== 'string') return;
          const item = document.createElement('li');
          const passed = requirement.valid === true || requirement.passed === true;
          item.dataset.valid = String(passed);
          item.textContent = `${passed ? 'Выполнено: ' : 'Не выполнено: '}${requirement.label}`;
          elements.policyList.append(item);
        });
        elements.policyList.hidden = elements.policyList.childElementCount === 0;
      } else {
        elements.policy.textContent = result.valid
          ? 'Требования к паролю выполнены.'
          : 'Пароль пока не соответствует требованиям сервиса.';
      }
    }

    function validatePasswordPolicy(value) {
      if (typeof serviceSet.validatePassword !== 'function') return null;
      try {
        const result = serviceSet.validatePassword(value);
        return isPlainObject(result) && typeof result.valid === 'boolean' ? result : null;
      } catch {
        return null;
      }
    }

    function updatePasswordFeedback() {
      const policy = validatePasswordPolicy(elements.password.value);
      renderPolicy(policy);

      const confirmation = elements.confirm.value;
      if (!confirmation) {
        elements.match.textContent = '';
        elements.match.dataset.match = '';
      } else if (elements.password.value === confirmation) {
        elements.match.textContent = 'Пароли совпадают.';
        elements.match.dataset.match = 'true';
      } else {
        elements.match.textContent = 'Пароли не совпадают';
        elements.match.dataset.match = 'false';
      }
      return policy;
    }

    function validatePasswordForm() {
      let firstInvalid = null;
      const password = elements.password.value;
      const confirmation = elements.confirm.value;
      const policy = updatePasswordFeedback();

      let passwordMessage = '';
      let confirmationMessage = '';

      if (!password) passwordMessage = 'Введите новый пароль.';
      else if (policy && policy.valid === false) passwordMessage = 'Пароль не соответствует требованиям сервиса.';

      if (!confirmation) confirmationMessage = 'Повторите пароль.';
      else if (password !== confirmation) confirmationMessage = 'Пароли не совпадают';

      elements.passwordError.textContent = passwordMessage;
      elements.confirmError.textContent = confirmationMessage;

      if (passwordMessage) {
        elements.password.setAttribute('aria-invalid', 'true');
        firstInvalid = elements.password;
      } else {
        elements.password.removeAttribute('aria-invalid');
      }

      if (confirmationMessage) {
        elements.confirm.setAttribute('aria-invalid', 'true');
        if (!firstInvalid) firstInvalid = elements.confirm;
      } else {
        elements.confirm.removeAttribute('aria-invalid');
      }

      if (firstInvalid) {
        firstInvalid.focus();
        return false;
      }
      return true;
    }

    async function submitRequest(event) {
      event.preventDefault();
      if (busy || currentStep !== 'request' || !validateEmail()) return;

      setNotice('');
      setBusy('request', true);
      try {
        const result = await invokeService('requestPasswordReset', {
          email: elements.email.value
        });
        if (!active) return;
        if (!isPlainObject(result) || result.ok !== true) {
          const error = isPlainObject(result) ? result : new Error('The server did not confirm the request.');
          if (!error.code) error.code = 'REQUEST_NOT_CONFIRMED';
          throw error;
        }

        showStep('sent');
        startCooldown(Math.max(60, getRetryAfter(result)));
      } catch (error) {
        if (active) serviceUnavailable();
      } finally {
        if (active) {
          setBusy('request', false);
          if (currentStep === 'sent') updateRetryButton();
        }
      }
    }

    async function resendRequest() {
      if (busy || currentStep !== 'sent' || Date.now() < retryDeadline) return;
      setNotice('');
      setBusy('retry', true);
      try {
        const result = await invokeService('resendPasswordReset', {
          email: elements.email.value
        });
        if (!active) return;
        if (!isPlainObject(result) || result.ok !== true) {
          const error = isPlainObject(result) ? result : new Error('The server did not confirm the resend.');
          if (!error.code) error.code = 'RESEND_NOT_CONFIRMED';
          throw error;
        }
        startCooldown(Math.max(60, getRetryAfter(result)));
      } catch (error) {
        if (!active) return;
        const retryAfter = getRetryAfter(error);
        if (retryAfter > 0) startCooldown(retryAfter);
        serviceUnavailable();
      } finally {
        if (active) setBusy('retry', false);
      }
    }

    async function submitPassword(event) {
      event.preventDefault();
      if (busy || currentStep !== 'password' || !recoveryToken) return;
      if (!validatePasswordForm()) return;

      setNotice('');
      setBusy('password', true);
      try {
        const result = await invokeService('resetPassword', {
          token: recoveryToken,
          password: elements.password.value
        });
        if (!active) return;
        if (!isPlainObject(result) || result.ok !== true) {
          const error = isPlainObject(result) ? result : new Error('The server did not confirm the password change.');
          if (!error.code) error.code = 'RESET_NOT_CONFIRMED';
          throw error;
        }

        recoveryToken = null;
        clearPasswordFields();
        showStep('done');
      } catch (error) {
        if (!active) return;
        if (isInvalidLinkError(error)) {
          recoveryToken = null;
          showStep('invalid');
        } else {
          setNotice(errorMessage(error));
          if (POLICY_CODES.has(getCode(error))) {
            elements.password.focus();
            elements.password.setAttribute('aria-invalid', 'true');
          }
        }
      } finally {
        if (active) setBusy('password', false);
      }
    }

    async function resolveIncomingLink() {
      if (typeof serviceSet.resolveRecoveryLink !== 'function') return;

      elements.email.disabled = true;
      elements.requestSubmit.disabled = true;
      elements.requestLabel.textContent = 'Проверяем ссылку…';
      setNotice('Проверяем ссылку…', 'status');

      try {
        const result = await invokeService('resolveRecoveryLink');
        if (!active) return;
        const status = isPlainObject(result) && typeof result.status === 'string'
          ? result.status.toLowerCase()
          : 'unknown';

        if (status === 'valid' && typeof result.token === 'string' && result.token.length > 0) {
          recoveryToken = result.token;
          showStep('password');
          return;
        }
        if (status === 'expired' || status === 'invalid' || status === 'used') {
          recoveryToken = null;
          showStep('invalid');
          return;
        }
        if (status !== 'none') {
          serviceUnavailable();
        } else {
          setNotice('');
        }
      } catch (error) {
        if (active) {
          if (isInvalidLinkError(error)) showStep('invalid');
          else serviceUnavailable();
        }
      } finally {
        if (active) {
          elements.email.disabled = false;
          elements.requestSubmit.disabled = false;
          elements.requestLabel.textContent = 'Отправить ссылку';
        }
      }
    }

    elements.requestForm.addEventListener('submit', submitRequest);
    elements.passwordForm.addEventListener('submit', submitPassword);
    elements.retryButton.addEventListener('click', resendRequest);
    elements.restart.addEventListener('click', () => {
      recoveryToken = null;
      setEmailError('');
      showStep('request');
    });

    elements.email.addEventListener('input', () => {
      if (elements.emailError.textContent) setEmailError('');
    });

    elements.password.addEventListener('input', () => {
      elements.passwordError.textContent = '';
      elements.password.removeAttribute('aria-invalid');
      updatePasswordFeedback();
      if (elements.confirmError.textContent && elements.password.value === elements.confirm.value) {
        elements.confirmError.textContent = '';
        elements.confirm.removeAttribute('aria-invalid');
      }
    });

    elements.confirm.addEventListener('input', () => {
      elements.confirmError.textContent = '';
      elements.confirm.removeAttribute('aria-invalid');
      updatePasswordFeedback();
      if (elements.confirm.value && elements.password.value === elements.confirm.value) {
        elements.confirmError.textContent = '';
      }
    });

    $$('[data-password-toggle]').forEach((button) => {
      button.addEventListener('click', () => {
        const targetId = button.getAttribute('data-password-toggle');
        const field = document.getElementById(targetId);
        if (!field) return;
        const visible = field.type === 'password';
        field.type = visible ? 'text' : 'password';
        const label = targetId === 'cs-recovery-password' ? 'новый пароль' : 'повтор пароля';
        button.setAttribute('aria-label', `${visible ? 'Скрыть' : 'Показать'} ${label}`);
        const slash = button.querySelector('[data-eye-slash]');
        if (slash) slash.hidden = visible;
      });
    });

    function handleVisibilityChange() {
      if (active && currentStep === 'sent') updateRetryButton();
    }
    document.addEventListener('visibilitychange', handleVisibilityChange);

    const instance = {
      unmount() {
        if (!active) return;
        active = false;
        clearTimer();
        document.removeEventListener('visibilitychange', handleVisibilityChange);
        recoveryToken = null;
        elements.password.value = '';
        elements.confirm.value = '';
        root.replaceChildren();
        root.classList.remove(ROOT_CLASS);
        delete root.dataset.recoveryState;
        instances.delete(root);
      }
    };

    instances.set(root, instance);
    void resolveIncomingLink();
    return instance;
  }

  const registry = window.CreditShieldPages || (window.CreditShieldPages = {});
  registry.recovery = { mount };
})(window, document);
