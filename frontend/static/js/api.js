const API = (() => {
  const BASE = "/api";

  function getToken() { return localStorage.getItem("saturn_token"); }
  function getRefreshToken() { return localStorage.getItem("saturn_refresh"); }
  function setTokens(accessToken, refreshToken) {
    if (accessToken) localStorage.setItem("saturn_token", accessToken);
    if (refreshToken) localStorage.setItem("saturn_refresh", refreshToken);
  }
  function getUser() {
    const user = localStorage.getItem("saturn_user");
    return user ? JSON.parse(user) : null;
  }
  function setUser(user) {
    if (!user) {
      localStorage.removeItem("saturn_user");
      return;
    }
    localStorage.setItem("saturn_user", JSON.stringify(user));
  }
  function clearSession() {
    localStorage.removeItem("saturn_token");
    localStorage.removeItem("saturn_refresh");
    localStorage.removeItem("saturn_user");
  }

  async function parseResponse(res) {
    if (res.status === 204) return null;
    const text = await res.text();
    if (!text) return null;
    try {
      return JSON.parse(text);
    } catch {
      return { detail: text };
    }
  }

  async function refreshTokens() {
    const refreshToken = getRefreshToken();
    const res = await fetch(BASE + "/auth/refresh", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(refreshToken ? { refresh_token: refreshToken } : {}),
    });
    if (!res.ok) return null;
    const payload = await parseResponse(res);
    if (payload?.access_token) setTokens(payload.access_token, payload.refresh_token);
    return payload;
  }

  async function request(path, opts = {}, retry = true) {
    const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(BASE + path, {
      ...opts,
      headers,
      credentials: "same-origin",
    });

    if (res.status === 401 && retry) {
      const refreshed = await refreshTokens();
      if (refreshed) return request(path, opts, false);
      clearSession();
      window.location.href = "/login";
      return null;
    }

    const payload = await parseResponse(res);
    if (!res.ok) throw payload || { detail: "Request failed" };
    return payload;
  }

  async function authenticatedFetch(path, opts = {}, retry = true) {
    const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(BASE + path, {
      ...opts,
      headers,
      credentials: "same-origin",
    });
    if (res.status === 401 && retry) {
      const refreshed = await refreshTokens();
      if (refreshed) return authenticatedFetch(path, opts, false);
      clearSession();
      window.location.href = "/login";
    }
    return res;
  }

  return {
    async register(data) {
      const auth = await request("/auth/register", { method: "POST", body: JSON.stringify(data) });
      if (auth?.access_token) setTokens(auth.access_token, auth.refresh_token);
      const me = await request("/auth/me");
      setUser(me);
      return me;
    },
    async login(username, password) {
      const auth = await request("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) });
      if (auth?.access_token) setTokens(auth.access_token, auth.refresh_token);
      const me = await request("/auth/me");
      setUser(me);
      return me;
    },
    async logout() {
      try {
        await request("/auth/logout", { method: "POST" });
      } finally {
        clearSession();
        window.location.href = "/login";
      }
    },
    async me() {
      const me = await request("/auth/me");
      setUser(me);
      return me;
    },
    async bootstrapSession() {
      const cachedUser = getUser();
      if (cachedUser) return cachedUser;
      if (!getToken()) return null;
      try {
        return await this.me();
      } catch {
        clearSession();
        return null;
      }
    },
    async updateMe(data) {
      const me = await request("/auth/me", { method: "PATCH", body: JSON.stringify(data) });
      setUser(me);
      return me;
    },
    async getProfile(username) { return request(`/auth/users/${username}`); },
    async getUserPosts(username) { return request(`/auth/users/${username}/posts`); },

    async getFeed(skip = 0, limit = 20) { return request(`/posts/?skip=${skip}&limit=${limit}`); },
    async createPost(data) { return request("/posts/", { method: "POST", body: JSON.stringify(data) }); },
    async getPost(id) { return request(`/posts/${id}`); },
    async updatePost(id, data) { return request(`/posts/${id}`, { method: "PATCH", body: JSON.stringify(data) }); },
    async deletePost(id) { return request(`/posts/${id}`, { method: "DELETE" }); },
    async toggleLike(id) { return request(`/posts/${id}/like`, { method: "POST" }); },
    async addComment(postId, content) {
      return request(`/posts/${postId}/comments`, { method: "POST", body: JSON.stringify({ content }) });
    },
    async getComments(postId) { return request(`/posts/${postId}/comments`); },

    async getRooms() { return request("/chat/rooms"); },
    async createRoom(data) { return request("/chat/rooms", { method: "POST", body: JSON.stringify(data) }); },
    async getMessages(roomId, skip = 0) { return request(`/chat/rooms/${roomId}/messages?skip=${skip}&limit=50`); },

    async getSessions() { return request("/collab/sessions"); },
    async createSession(title) {
      return request("/collab/sessions", { method: "POST", body: JSON.stringify({ title }) });
    },
    async getSession(id) { return request(`/collab/sessions/${id}`); },
    async updateSession(id, data) {
      return request(`/collab/sessions/${id}`, { method: "PATCH", body: JSON.stringify(data) });
    },
    async deleteSession(id) { return request(`/collab/sessions/${id}`, { method: "DELETE" }); },
    async getSessionHistory(id) { return request(`/collab/sessions/${id}/history`); },
    async getSessionVersions(id) { return request(`/collab/sessions/${id}/versions`); },
    async rollbackSession(id, versionId) {
      return request(`/collab/sessions/${id}/rollback/${versionId}`, { method: "POST" });
    },
    async promptAI(sessionId, prompt, currentContent) {
      return authenticatedFetch(`/collab/sessions/${sessionId}/prompt`, {
        method: "POST",
        body: JSON.stringify({ prompt, current_content: currentContent }),
      });
    },

    async search(query, limit = 5) {
      return request(`/search/?q=${encodeURIComponent(query)}&limit=${limit}`);
    },
    async getNotifications(unreadOnly = false) {
      return request(`/notifications/?unread_only=${String(unreadOnly)}`);
    },
    async markNotificationRead(id) {
      return request(`/notifications/${id}/read`, { method: "POST" });
    },
    async markAllNotificationsRead() {
      return request("/notifications/read-all", { method: "POST" });
    },

    getToken,
    getRefreshToken,
    setTokens,
    getUser,
    setUser,
    clearSession,
    isLoggedIn: () => !!(getToken() || getUser()),
  };
})();

function toast(msg, type = "info") {
  const el = document.createElement("div");
  el.className = `toast toast-${type}`;
  el.textContent = msg;
  document.body.appendChild(el);
  requestAnimationFrame(() => el.classList.add("show"));
  setTimeout(() => {
    el.classList.remove("show");
    setTimeout(() => el.remove(), 400);
  }, 3200);
}

function formatDate(iso) {
  const d = new Date(iso);
  const now = new Date();
  const diff = (now - d) / 1000;
  if (diff < 60) return "только что";
  if (diff < 3600) return `${Math.floor(diff / 60)} мин. назад`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} ч. назад`;
  return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
}

function accountBadge(type) {
  const map = {
    human: { label: "Human", color: "#c8a84b" },
    ai: { label: "AI", color: "#2dd4bf" },
    dao: { label: "DAO", color: "#a78bfa" },
  };
  const badge = map[type] || map.human;
  return `<span class="badge" style="--bc:${badge.color}">${badge.label}</span>`;
}

function escHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function requireAuth() {
  if (!API.isLoggedIn()) {
    window.location.href = "/login";
    return false;
  }
  return true;
}

async function renderNotifications() {
  const body = document.getElementById("notifications-body");
  const badge = document.getElementById("notifications-badge");
  if (!body || !badge || !API.isLoggedIn()) return;

  try {
    const notifications = await API.getNotifications(true);
    badge.textContent = notifications.length ? String(notifications.length) : "";
    badge.style.display = notifications.length ? "inline-flex" : "none";
    if (!notifications.length) {
      body.innerHTML = '<div class="panel-empty">Пока ничего нового</div>';
      return;
    }
    body.innerHTML = notifications.map((item) => `
      <button class="notification-item" data-id="${item.id}" data-link="${item.link || ''}">
        <div class="notification-title">${escHtml(item.title)}</div>
        <div class="notification-text">${escHtml(item.body)}</div>
        <div class="notification-time">${formatDate(item.created_at)}</div>
      </button>
    `).join("");
    body.querySelectorAll(".notification-item").forEach((button) => {
      button.addEventListener("click", async () => {
        await API.markNotificationRead(button.dataset.id);
        const link = button.dataset.link;
        if (link) {
          window.location.href = link;
          return;
        }
        await renderNotifications();
      });
    });
  } catch (error) {
    body.innerHTML = '<div class="panel-empty">Не удалось загрузить уведомления</div>';
  }
}

function initNav(activePage) {
  const user = API.getUser();
  const nav = document.getElementById("main-nav");
  if (!nav) return;

  nav.innerHTML = `
    <a href="/" class="nav-logo"><span class="ring-icon"></span>SATURN</a>
    <button class="nav-menu-btn" id="nav-menu-btn" aria-label="Открыть меню">☰</button>
    <div class="nav-center" id="nav-center">
      <a href="/feed" class="${activePage === "feed" ? "active" : ""}">Лента</a>
      <a href="/chat" class="${activePage === "chat" ? "active" : ""}">Чат</a>
      <a href="/editor" class="${activePage === "editor" ? "active" : ""}">Редактор</a>
      ${user ? `<a href="/profile?u=${encodeURIComponent(user.username)}" class="${activePage === "profile" ? "active" : ""}">Профиль</a>` : ""}
    </div>
    <div class="nav-right">
      ${user ? `
        <button class="icon-btn" id="notifications-toggle" aria-label="Уведомления">
          ⌁ <span class="notif-badge" id="notifications-badge" style="display:none"></span>
        </button>
        <a href="/profile?u=${encodeURIComponent(user.username)}" class="nav-user-link">${accountBadge(user.account_type)}<span>@${user.username}</span></a>
        <button class="btn-sm" id="logout-btn">Выйти</button>
      ` : `
        <a href="/login" class="btn-sm">Войти</a>
        <a href="/register" class="btn-primary-sm">Регистрация</a>
      `}
    </div>
    <div class="notifications-panel" id="notifications-panel">
      <div class="panel-head">
        <span>Уведомления</span>
        <button class="btn-sm" id="notifications-read-all">Прочитать всё</button>
      </div>
      <div id="notifications-body" class="notifications-body"></div>
    </div>
  `;

  const menuBtn = document.getElementById("nav-menu-btn");
  const navCenter = document.getElementById("nav-center");
  if (menuBtn && navCenter) {
    menuBtn.addEventListener("click", () => navCenter.classList.toggle("open"));
  }

  const logoutBtn = document.getElementById("logout-btn");
  if (logoutBtn) logoutBtn.addEventListener("click", () => API.logout());

  const notificationsPanel = document.getElementById("notifications-panel");
  const notificationsToggle = document.getElementById("notifications-toggle");
  const notificationsReadAll = document.getElementById("notifications-read-all");
  if (notificationsToggle && notificationsPanel) {
    notificationsToggle.addEventListener("click", async (event) => {
      event.stopPropagation();
      notificationsPanel.classList.toggle("show");
      if (notificationsPanel.classList.contains("show")) {
        await renderNotifications();
      }
    });
    document.addEventListener("click", (event) => {
      if (!notificationsPanel.contains(event.target) && event.target !== notificationsToggle) {
        notificationsPanel.classList.remove("show");
      }
    });
  }
  if (notificationsReadAll) {
    notificationsReadAll.addEventListener("click", async () => {
      await API.markAllNotificationsRead();
      await renderNotifications();
    });
  }

  window.addEventListener("scroll", () => {
    nav.classList.toggle("scrolled", window.scrollY > 20);
  });

  if (user) renderNotifications();
}
