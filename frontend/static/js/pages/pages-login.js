API.bootstrapSession().then((user) => {
    if (user) window.location.href = "/feed";
  });
  readyPage();

  document.getElementById("login-form").addEventListener("submit", (event) => {
    event.preventDefault();
    doLogin();
  });

  async function doLogin() {
    const btn = document.getElementById('login-btn');
    const username = document.getElementById('username').value.trim();
    const password = document.getElementById('password').value;

    document.querySelectorAll('.form-error').forEach(e => e.textContent = '');
    if (!username) { document.getElementById('err-username').textContent = 'Введи имя пользователя'; return; }
    if (!password) { document.getElementById('err-password').textContent = 'Введи пароль'; return; }

    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span>';

    try {
      await API.login(username, password);
      window.location.href = '/feed';
    } catch (e) {
      const error = document.getElementById('err-global');
      error.textContent = e.detail || 'Неверные данные для входа';
      error.hidden = false;
      btn.disabled = false;
      btn.textContent = 'Войти';
    }
  }
