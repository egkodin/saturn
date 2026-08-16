API.bootstrapSession().then((user) => {
    if (user) window.location.href = "/feed";
  });
  readyPage();

  // Prefill email if passed from landing page
  const urlParams = new URLSearchParams(window.location.search);
  const emailParam = urlParams.get('email');
  if (emailParam) document.getElementById('email').value = emailParam;

  async function doRegister() {
    document.querySelectorAll('.form-error').forEach(e => e.textContent = '');
    const username = document.getElementById('username').value.trim();
    const email    = document.getElementById('email').value.trim();
    const password = document.getElementById('password').value;
    const display_name = document.getElementById('display_name').value.trim();
    let ok = true;
    if (!username) { document.getElementById('err-username').textContent = 'Обязательное поле'; ok = false; }
    if (!email) { document.getElementById('err-email').textContent = 'Обязательное поле'; ok = false; }
    if (password.length < 8) { document.getElementById('err-password').textContent = 'Минимум 8 символов'; ok = false; }
    if (!ok) return;

    const btn = document.getElementById('register-btn');
    btn.disabled = true; btn.innerHTML = '<span class="spinner"></span>';

    try {
      await API.register({ username, email, password, display_name });
      window.location.href = '/feed';
    } catch(e) {
      const msg = e.detail || (Array.isArray(e.detail) ? e.detail[0].msg : 'Ошибка регистрации');
      const error = document.getElementById('err-global');
      error.textContent = typeof msg === 'string' ? msg : JSON.stringify(msg);
      error.hidden = false;
      btn.disabled = false; btn.textContent = 'Войти в орбиту';
    }
  }

  document.getElementById("register-form").addEventListener("submit", (event) => {
    event.preventDefault();
    doRegister();
  });
