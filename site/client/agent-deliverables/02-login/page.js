(function (window) {
  'use strict';

  const mountedRoots = new WeakMap();
  const EMAIL_ERROR = 'Введите рабочую почту в формате name@example.org';
  const PASSWORD_ERROR = 'Введите пароль';
  const SIGN_IN_ERROR = 'Не удалось войти. Проверьте почту и пароль';
  const SERVICE_ERROR = 'Сервис временно недоступен. Попробуйте позже';
  const MISSING_SERVICE = 'Сервис входа пока не подключён. Данные не отправлены.';

  function mount(root, services = {}) {
    if (!root || typeof root.querySelector !== 'function') {
      throw new TypeError('CreditShield login: root должен быть DOM-элементом.');
    }

    const page = root.matches?.('.cs-page--login')
      ? root
      : root.querySelector('.cs-page--login');

    if (!page) {
      throw new Error('CreditShield login: внутри root не найден .cs-page--login.');
    }

    mountedRoots.get(page)?.abort();

    const form = page.querySelector('.cs-login__form');
    const email = page.querySelector('#cs-login-email');
    const password = page.querySelector('#cs-login-password');
    const eye = page.querySelector('.cs-login__eye');
    const eyeSlash = page.querySelector('.cs-login__eye-slash');
    const submit = page.querySelector('.cs-login__submit');
    const status = page.querySelector('.cs-login__status');
    const emailError = page.querySelector('#cs-login-email-error');
    const passwordError = page.querySelector('#cs-login-password-error');

    if (!form || !email || !password || !eye || !submit || !status || !emailError || !passwordError) {
      throw new Error('CreditShield login: разметка формы неполная.');
    }

    const controller = new AbortController();
    const { signal } = controller;
    let isSubmitting = false;

    function setStatus(message) {
      status.textContent = message || '';
    }

    function setFieldError(field, errorElement, message) {
      field.setAttribute('aria-invalid', String(Boolean(message)));
      errorElement.textContent = message || '';
    }

    function clearFieldError(field, errorElement) {
      field.removeAttribute('aria-invalid');
      errorElement.textContent = '';
    }

    function validate() {
      email.value = email.value.trim();

      const emailMessage = !email.value || !email.validity.valid ? EMAIL_ERROR : '';
      const passwordMessage = password.value.length === 0 ? PASSWORD_ERROR : '';

      setFieldError(email, emailError, emailMessage);
      setFieldError(password, passwordError, passwordMessage);

      if (emailMessage) {
        email.focus();
        return false;
      }

      if (passwordMessage) {
        password.focus();
        return false;
      }

      return true;
    }

    function setSubmitting(submitting) {
      isSubmitting = submitting;
      submit.disabled = submitting;
      submit.setAttribute('aria-busy', String(submitting));
      submit.innerHTML = submitting
        ? 'Проверяем…'
        : 'Войти <span aria-hidden="true">→</span>';
    }

    function handleVisibilityToggle() {
      const isVisible = password.type === 'password';
      password.type = isVisible ? 'text' : 'password';
      eye.setAttribute('aria-label', isVisible ? 'Скрыть пароль' : 'Показать пароль');
      eye.setAttribute('aria-pressed', String(isVisible));
      if (eyeSlash) eyeSlash.setAttribute('visibility', isVisible ? 'visible' : 'hidden');
    }

    async function handleSubmit(event) {
      event.preventDefault();
      if (isSubmitting || !validate()) return;

      setStatus('');

      if (typeof services?.auth?.login !== 'function') {
        setStatus(MISSING_SERVICE);
        return;
      }

      setSubmitting(true);

      try {
        const result = await services.auth.login(
          { email: email.value, password: password.value },
          { signal }
        );

        if (signal.aborted) return;

        switch (result?.status) {
          case 'authenticated':
            if (typeof services.onAuthenticated === 'function') {
              try {
                await services.onAuthenticated(result);
              } catch {
                setStatus('Вход подтверждён, но перейти в кабинет не удалось.');
              }
            } else {
              setStatus('Вход подтверждён. Переход в кабинет ещё не настроен.');
            }
            break;
          case 'invalid_credentials':
            setStatus(SIGN_IN_ERROR);
            break;
          case 'unavailable':
          case 'network_error':
            setStatus(SERVICE_ERROR);
            break;
          default:
            setStatus(SERVICE_ERROR);
        }
      } catch {
        if (!signal.aborted) setStatus(SERVICE_ERROR);
      } finally {
        if (!signal.aborted) setSubmitting(false);
      }
    }

    email.addEventListener('input', () => {
      clearFieldError(email, emailError);
      setStatus('');
    }, { signal });

    password.addEventListener('input', () => {
      clearFieldError(password, passwordError);
      setStatus('');
    }, { signal });

    eye.addEventListener('click', handleVisibilityToggle, { signal });
    form.addEventListener('submit', handleSubmit, { signal });
    mountedRoots.set(page, controller);

    return function unmount() {
      controller.abort();
      if (mountedRoots.get(page) === controller) mountedRoots.delete(page);
    };
  }

  window.CreditShieldPages = window.CreditShieldPages || {};
  window.CreditShieldPages.login = { mount };

  function autoMount() {
    document.querySelectorAll('[data-cs-login-auto-mount]').forEach((root) => {
      mount(root, window.CreditShieldServices || {});
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', autoMount, { once: true });
  } else {
    autoMount();
  }
}(window));
