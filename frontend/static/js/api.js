/* ═══════════════════════════════════════════════════════════
   Saturn — shared API client & utilities
   ═══════════════════════════════════════════════════════════ */

const API = (() => {
  const BASE = '/api';

  function getToken() { return localStorage.getItem('saturn_token'); }
  function setTokens(access, refresh) {
    localStorage.setItem('saturn_token', access);
    localStorage.setItem('saturn_refresh', refresh);
  }
  function clearTokens() {
    localStorage.removeItem('saturn_token');
    localStorage.removeItem('saturn_refresh');
    localStorage.removeItem('saturn_user');
  }
  function getUser() {
    const u = localStorage.getItem('saturn_user');
    return u ? JSON.parse(u) : null;
  }
  function setUser(u) { localStorage.setItem('saturn_user', JSON.stringify(u)); }

  async function refreshTokens() {
    const refreshToken = localStorage.getItem('saturn_refresh');
    if (!refreshToken) return null;

    const res = await fetch(BASE + '/auth/refresh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });

    if (!res.ok) return null;
    const data = await res.json();
    setTokens(data.access_token, data.refresh_token);
    return data.access_token;
  }

  function buildHeaders(opts = {}, token = null) {
    const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    return headers;
  }

  async function request(path, opts = {}) {
    const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
    const token = getToken();
    if (token) headers['Authorization'] = `Bearer ${token}`;

    const res = await fetch(BASE + path, { ...opts, headers });

    if (res.status === 401) {
      const refreshed = await refreshTokens();
      if (refreshed) {
        const retryHeaders = buildHeaders(opts, refreshed);
        const retry = await fetch(BASE + path, { ...opts, headers: retryHeaders });
        if (!retry.ok) throw await retry.json();
        return retry.status === 204 ? null : retry.json();
      }
      clearTokens();
      window.location.href = '/login';
      return;
    }

    if (res.status === 204) return null;
    const json = await res.json();
    if (!res.ok) throw json;
    return json;
  }

  async function authenticatedFetch(path, opts = {}) {
    let token = getToken();
    const doFetch = (authToken) => fetch(BASE + path, {
      ...opts,
      headers: buildHeaders(opts, authToken),
    });

    let res = await doFetch(token);
    if (res.status !== 401) return res;

    const refreshed = await refreshTokens();
    if (!refreshed) {
      clearTokens();
      window.location.href = '/login';
      return res;
    }

    token = refreshed;
    res = await doFetch(token);
    if (res.status === 401) {
      clearTokens();
      window.location.href = '/login';
    }
    return res;
  }

  return {
    // Auth
    async register(data) {
      const r = await request('/auth/register', { method: 'POST', body: JSON.stringify(data) });
      setTokens(r.access_token, r.refresh_token);
      const me = await request('/auth/me');
      setUser(me);
      return me;
    },
    async login(username, password) {
      const r = await request('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) });
      setTokens(r.access_token, r.refresh_token);
      const me = await request('/auth/me');
      setUser(me);
      return me;
    },
    logout() { clearTokens(); window.location.href = '/login'; },
    async me() {
      const u = await request('/auth/me');
      setUser(u); return u;
    },
    async updateMe(data) {
      const u = await request('/auth/me', { method: 'PATCH', body: JSON.stringify(data) });
      setUser(u); return u;
    },
    async getProfile(username) { return request(`/auth/users/${username}`); },

    // Posts
    async getFeed(skip = 0, limit = 20) { return request(`/posts/?skip=${skip}&limit=${limit}`); },
    async createPost(data) { return request('/posts/', { method: 'POST', body: JSON.stringify(data) }); },
    async getPost(id) { return request(`/posts/${id}`); },
    async updatePost(id, data) { return request(`/posts/${id}`, { method: 'PATCH', body: JSON.stringify(data) }); },
    async deletePost(id) { return request(`/posts/${id}`, { method: 'DELETE' }); },
    async toggleLike(id) { return request(`/posts/${id}/like`, { method: 'POST' }); },
    async addComment(postId, content) { return request(`/posts/${postId}/comments`, { method: 'POST', body: JSON.stringify({ content }) }); },

    // Chat
    async getRooms() { return request('/chat/rooms'); },
    async createRoom(data) { return request('/chat/rooms', { method: 'POST', body: JSON.stringify(data) }); },
    async getMessages(roomId, skip = 0) { return request(`/chat/rooms/${roomId}/messages?skip=${skip}&limit=50`); },

    // Collab
    async getSessions() { return request('/collab/sessions'); },
    async createSession(title) { return request('/collab/sessions', { method: 'POST', body: JSON.stringify({ title }) }); },
    async getSession(id) { return request(`/collab/sessions/${id}`); },
    async updateSession(id, data) { return request(`/collab/sessions/${id}`, { method: 'PATCH', body: JSON.stringify(data) }); },
    async deleteSession(id) { return request(`/collab/sessions/${id}`, { method: 'DELETE' }); },
    async getSessionHistory(id) { return request(`/collab/sessions/${id}/history`); },
    async promptAI(sessionId, prompt, currentContent) {
      return authenticatedFetch(`/collab/sessions/${sessionId}/prompt`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt, current_content: currentContent }),
      });
    },
    async getComments(postId) { return request(`/posts/${postId}/comments`); },

    // Utils
    getToken, getUser, setUser, isLoggedIn: () => !!getToken(),
  };
})();

/* ── UI Utilities ─────────────────────────────────────────── */

function toast(msg, type = 'info') {
  const el = document.createElement('div');
  el.className = `toast toast-${type}`;
  el.textContent = msg;
  document.body.appendChild(el);
  requestAnimationFrame(() => el.classList.add('show'));
  setTimeout(() => { el.classList.remove('show'); setTimeout(() => el.remove(), 400); }, 3000);
}

function formatDate(iso) {
  const d = new Date(iso);
  const now = new Date();
  const diff = (now - d) / 1000;
  if (diff < 60) return 'только что';
  if (diff < 3600) return `${Math.floor(diff / 60)} мин. назад`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} ч. назад`;
  return d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
}

function accountBadge(type) {
  const map = {
    human:  { label: 'Human',  color: '#c8a84b' },
    ai:     { label: 'AI',     color: '#2dd4bf' },
    hybrid: { label: 'Hybrid', color: '#f472b6' },
    dao:    { label: 'DAO',    color: '#a78bfa' },
  };
  const b = map[type] || map.human;
  return `<span class="badge" style="--bc:${b.color}">${b.label}</span>`;
}

function requireAuth() {
  if (!API.isLoggedIn()) { window.location.href = '/login'; return false; }
  return true;
}

function initNav(activePage) {
  const user = API.getUser();
  const nav = document.getElementById('main-nav');
  if (!nav) return;
  nav.innerHTML = `
    <a href="/" class="nav-logo"><span class="ring-icon"></span>SATURN</a>
    <div class="nav-center">
      <a href="/feed" class="${activePage === 'feed' ? 'active' : ''}">Лента</a>
      <a href="/chat" class="${activePage === 'chat' ? 'active' : ''}">Чат</a>
      <a href="/editor" class="${activePage === 'editor' ? 'active' : ''}">Редактор</a>
    </div>
    <div class="nav-right">
      ${user ? `
        <span class="nav-user">${accountBadge(user.account_type)}<span>@${user.username}</span></span>
        <button class="btn-sm" onclick="API.logout()">Выйти</button>
      ` : `
        <a href="/login" class="btn-sm">Войти</a>
        <a href="/register" class="btn-primary-sm">Регистрация</a>
      `}
    </div>
  `;
  window.addEventListener('scroll', () => {
    nav.classList.toggle('scrolled', window.scrollY > 20);
  });
}
