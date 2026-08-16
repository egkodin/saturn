const SATURN_LOGIN_URL = "/login?v=20260510-admin";

const API = (() => {
  const BASE = "/api";
  const CSRF_COOKIE_NAME = "saturn_csrf";
  const CSRF_HEADER_NAME = "X-CSRF-Token";
  let csrfRequestInFlight = null;
  let refreshPromise = null;
  let currentUser = null;

  function clearLegacyTokens() {
    localStorage.removeItem("saturn_token");
    localStorage.removeItem("saturn_refresh");
  }

  function getUser() {
    return currentUser;
  }
  function setUser(user) {
    currentUser = user || null;
  }
  function clearSession() {
    clearLegacyTokens();
    currentUser = null;
  }

  function getCookie(name) {
    const value = `; ${document.cookie}`;
    const parts = value.split(`; ${name}=`);
    if (parts.length !== 2) return null;
    return decodeURIComponent(parts.pop().split(";").shift());
  }

  function methodFor(opts = {}) {
    return String(opts.method || "GET").toUpperCase();
  }

  function isUnsafeMethod(method) {
    return !["GET", "HEAD", "OPTIONS"].includes(method);
  }

  async function ensureCsrfCookie() {
    if (getCookie(CSRF_COOKIE_NAME)) return;
    if (!csrfRequestInFlight) {
      csrfRequestInFlight = fetch(BASE + "/auth/csrf", {
        method: "GET",
        credentials: "same-origin",
      }).finally(() => {
        csrfRequestInFlight = null;
      });
    }
    await csrfRequestInFlight;
  }

  async function parseResponse(res) {
    if (res.status === 204) return null;
    const text = await res.text();
    if (!text) return null;
    try {
      return JSON.parse(text);
    } catch {
      return { error: { code: "invalid_response", message: text, fields: [] } };
    }
  }

  function normalizeError(payload, status) {
    const error = payload?.error || {};
    return {
      ...payload,
      status,
      code: error.code || "request_failed",
      fields: error.fields || [],
      detail: error.message || payload?.detail || "Request failed",
    };
  }

  async function refreshTokens() {
    if (refreshPromise) return refreshPromise;
    refreshPromise = (async () => {
      await ensureCsrfCookie();
      const res = await fetch(BASE + "/auth/refresh", {
        method: "POST",
        headers: { [CSRF_HEADER_NAME]: getCookie(CSRF_COOKIE_NAME) || "" },
        credentials: "same-origin",
      });
      if (!res.ok) return null;
      const payload = await parseResponse(res);
      clearLegacyTokens();
      return payload;
    })().finally(() => {
      refreshPromise = null;
    });
    return refreshPromise;
  }

  function buildHeaders(opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (!(opts.body instanceof FormData) && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const method = methodFor(opts);
    if (isUnsafeMethod(method)) {
      headers[CSRF_HEADER_NAME] = getCookie(CSRF_COOKIE_NAME) || "";
    }
    return headers;
  }

  async function fetchWithRefresh(path, opts = {}, retry = true, redirectOnAuthFail = true) {
    if (isUnsafeMethod(methodFor(opts))) await ensureCsrfCookie();
    const headers = buildHeaders(opts);
    const res = await fetch(BASE + path, {
      ...opts,
      headers,
      credentials: "same-origin",
    });

    if (res.status === 401 && retry) {
      const refreshed = await refreshTokens();
      if (refreshed) return fetchWithRefresh(path, opts, false, redirectOnAuthFail);
      clearSession();
      if (redirectOnAuthFail) {
        window.location.href = SATURN_LOGIN_URL;
        return null;
      }
    }

    return res;
  }

  async function request(path, opts = {}, retry = true, redirectOnAuthFail = true) {
    const res = await fetchWithRefresh(path, opts, retry, redirectOnAuthFail);
    if (!res) return null;
    const payload = await parseResponse(res);
    if (!res.ok) throw normalizeError(payload, res.status);
    return payload;
  }

  return {
    async register(data) {
      const payload = await request("/auth/register", { method: "POST", body: JSON.stringify(data) });
      setUser(payload.user);
      return payload.user;
    },
    async login(username, password) {
      const payload = await request("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) });
      setUser(payload.user);
      return payload.user;
    },
    async logout() {
      try {
        await request("/auth/logout", { method: "POST" });
      } finally {
        clearSession();
        window.location.href = SATURN_LOGIN_URL;
      }
    },
    async me(options = {}) {
      const me = await request("/auth/me", {}, true, options.redirectOnAuthFail ?? true);
      setUser(me);
      return me;
    },
    async session() {
      const session = await request("/auth/session", {}, false, false);
      if (session?.authenticated && session.user) {
        setUser(session.user);
      } else {
        clearSession();
      }
      return session;
    },
    async bootstrapSession() {
      try {
        const session = await this.session();
        if (session?.authenticated) return session.user;
        const refreshed = await refreshTokens();
        if (!refreshed?.user) return null;
        setUser(refreshed.user);
        return refreshed.user;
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
    async deleteAccount(password) {
      await request("/auth/me/deletion", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      clearSession();
    },
    async uploadAvatar(file) {
      const body = new FormData();
      body.append("file", file);
      const media = await request("/auth/me/avatar", { method: "POST", body });
      await this.me();
      return media;
    },
    async getProfile(username) { return request(`/auth/users/${encodeURIComponent(String(username))}`); },
    async getUserPosts(username, cursor = null, limit = 50) {
      const suffix = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
      return request(`/auth/users/${encodeURIComponent(String(username))}/posts?limit=${limit}${suffix}`);
    },

    async getFeed(cursor = null, limit = 50) {
      const suffix = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
      return request(`/posts/?limit=${limit}${suffix}`);
    },
    async createPost(data) { return request("/posts/", { method: "POST", body: JSON.stringify(data) }); },
    async uploadPostImage(file) {
      const body = new FormData();
      body.append("file", file);
      return request("/posts/images", { method: "POST", body });
    },
    async getPost(id) { return request(`/posts/${id}`); },
    async updatePost(id, data) { return request(`/posts/${id}`, { method: "PATCH", body: JSON.stringify(data) }); },
    async deletePost(id) { return request(`/posts/${id}`, { method: "DELETE" }); },
    async setLike(id, liked) {
      return request(`/posts/${id}/like`, { method: liked ? "PUT" : "DELETE" });
    },
    async addComment(postId, content) {
      return request(`/posts/${postId}/comments`, { method: "POST", body: JSON.stringify({ content }) });
    },
    async getComments(postId, cursor = null, limit = 50) {
      const suffix = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
      return request(`/posts/${postId}/comments?limit=${limit}${suffix}`);
    },

    async getRooms(cursor = null) {
      return request(`/chat/rooms${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`);
    },
    async createRoom(data) { return request("/chat/rooms", { method: "POST", body: JSON.stringify(data) }); },
    async updateRoom(roomId, data) {
      return request(`/chat/rooms/${roomId}`, { method: "PATCH", body: JSON.stringify(data) });
    },
    async addRoomMembers(roomId, usernames) {
      return request(`/chat/rooms/${roomId}/members`, {
        method: "POST",
        body: JSON.stringify({ usernames }),
      });
    },
    async leaveRoom(roomId) { return request(`/chat/rooms/${roomId}/leave`, { method: "DELETE" }); },
    async getMessages(roomId, cursor = null, signal = undefined) {
      return request(
        `/chat/rooms/${roomId}/messages?limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`,
        { signal },
      );
    },
    async uploadChatImage(roomId, file) {
      const body = new FormData();
      body.append("file", file);
      return request(`/chat/rooms/${roomId}/images`, { method: "POST", body });
    },
    async deleteMessage(roomId, messageId, scope = "me") {
      return request(`/chat/rooms/${roomId}/messages/${messageId}?scope=${encodeURIComponent(scope)}`, {
        method: "DELETE",
      });
    },
    async getRoomContext(roomId) { return request(`/chat/rooms/${roomId}/context`); },
    async summarizeRoom(roomId) { return request(`/chat/rooms/${roomId}/summary`, { method: "POST" }); },
    async suggestRoomTasks(roomId) {
      return request(`/chat/rooms/${roomId}/task-suggestions`, { method: "POST" });
    },
    async createRoomTasks(roomId, tasks) {
      return request(`/chat/rooms/${roomId}/tasks`, {
        method: "POST",
        body: JSON.stringify({ tasks }),
      });
    },
    async updateRoomTask(roomId, taskId, status) {
      return request(`/chat/rooms/${roomId}/tasks/${taskId}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
    },
    async askCodeColleague(roomId, prompt) {
      return request(`/chat/rooms/${roomId}/agent`, {
        method: "POST",
        body: JSON.stringify({ prompt }),
      });
    },

    async getSessions(cursor = null) { return request(`/collab/sessions${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`); },
    async createSession(title) {
      return request("/collab/sessions", { method: "POST", body: JSON.stringify({ title }) });
    },
    async getSession(id) { return request(`/collab/sessions/${id}`); },
    async updateSession(id, data) {
      return request(`/collab/sessions/${id}`, { method: "PATCH", body: JSON.stringify(data) });
    },
    async deleteSession(id) { return request(`/collab/sessions/${id}`, { method: "DELETE" }); },
    async getSessionHistory(id, cursor = null) { return request(`/collab/sessions/${id}/history${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`); },
    async getSessionVersions(id, cursor = null) { return request(`/collab/sessions/${id}/versions${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`); },
    async rollbackSession(id, versionId) {
      return request(`/collab/sessions/${id}/rollback/${versionId}`, { method: "POST" });
    },
    async promptAI(sessionId, prompt, baseRevision, mode = "rewrite") {
      return fetchWithRefresh(`/collab/sessions/${sessionId}/prompt`, {
        method: "POST",
        body: JSON.stringify({ prompt, base_revision: baseRevision, mode }),
      });
    },

    async search(query, limit = 5, signal = undefined) {
      return request(`/search/?q=${encodeURIComponent(query)}&limit=${limit}`, { signal });
    },
    async getNotifications(unreadOnly = false, cursor = null) {
      return request(`/notifications/?unread_only=${String(unreadOnly)}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
    },
    async markNotificationRead(id) {
      return request(`/notifications/${id}/read`, { method: "PUT" });
    },
    async markAllNotificationsRead() {
      return request("/notifications/read-all", { method: "PUT" });
    },
    async getAdminDashboard() {
      return request("/admin/dashboard");
    },
    async searchAdminUsers(query = "", limit = 20, signal = undefined) {
      return request(`/admin/users?q=${encodeURIComponent(query)}&limit=${limit}`, { signal });
    },
    async getAdminActions(cursor = null, limit = 50) {
      return request(`/admin/actions?limit=${limit}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
    },
    async adminDeletePost(postId, reason) {
      return request(`/admin/posts/${postId}/hide`, { method: "POST", body: JSON.stringify({ reason }) });
    },
    async adminDeleteComment(commentId, reason) {
      return request(`/admin/comments/${commentId}/hide`, { method: "POST", body: JSON.stringify({ reason }) });
    },
    async adminResetProfile(userId, reason, options = {}) {
      return request(`/admin/users/${userId}/reset-profile`, {
        method: "POST",
        body: JSON.stringify({
          reason,
          reset_username: Boolean(options.resetUsername),
          reset_avatar: Boolean(options.resetAvatar),
        }),
      });
    },
    async adminBanUser(userId, reason) {
      return request(`/admin/users/${userId}/ban`, { method: "POST", body: JSON.stringify({ reason }) });
    },

    getUser,
    setUser,
    clearSession,
    isLoggedIn: () => !!getUser(),
  };
})();

function trapDialogFocus(root, event) {
  const focusable = [...root.querySelectorAll(
    'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
  )].filter((element) => !element.hidden);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

const ReasonPrompt = (() => {
  let mounted = false;
  let resolver = null;
  let previousFocus = null;

  function ensureMounted() {
    if (mounted) return;
    mounted = true;
    const root = document.createElement("div");
    root.id = "reason-overlay";
    root.className = "confirm-overlay";
    root.innerHTML = `
      <div class="confirm-card" role="dialog" aria-modal="true" aria-labelledby="reason-title">
        <div class="confirm-title" id="reason-title"></div>
        <div class="confirm-text" id="reason-text"></div>
        <textarea id="reason-input" rows="4" maxlength="500" placeholder="Укажи причину для пользователя и журнала модерации"></textarea>
        <div class="form-error" id="reason-error" hidden></div>
        <div class="confirm-actions">
          <button type="button" class="btn-sm" id="reason-cancel-btn">Отмена</button>
          <button type="button" class="btn-danger-sm" id="reason-accept-btn">Выполнить</button>
        </div>
      </div>
    `;
    document.body.appendChild(root);
    root.addEventListener("click", (event) => {
      if (event.target === root) close(null);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && root.classList.contains("show")) close(null);
      if (event.key === "Tab" && root.classList.contains("show")) trapDialogFocus(root, event);
    });
    root.querySelector("#reason-cancel-btn").addEventListener("click", () => close(null));
    root.querySelector("#reason-accept-btn").addEventListener("click", () => {
      const input = root.querySelector("#reason-input");
      const reason = input.value.trim().replace(/\s+/g, " ");
      const error = root.querySelector("#reason-error");
      if (reason.length < 5) {
        error.textContent = "Причина обязательна, минимум 5 символов.";
        error.hidden = false;
        input.focus();
        return;
      }
      close(reason);
    });
  }

  function close(result) {
    const root = document.getElementById("reason-overlay");
    if (!root) return;
    root.classList.remove("show");
    previousFocus?.focus();
    previousFocus = null;
    const done = resolver;
    resolver = null;
    if (done) done(result);
  }

  function open({
    title = "Причина модерации",
    text = "Пользователь увидит эту причину в уведомлении.",
    confirmLabel = "Выполнить",
  } = {}) {
    ensureMounted();
    const root = document.getElementById("reason-overlay");
    root.querySelector("#reason-title").textContent = title;
    root.querySelector("#reason-text").textContent = text;
    root.querySelector("#reason-accept-btn").textContent = confirmLabel;
    root.querySelector("#reason-input").value = "";
    root.querySelector("#reason-error").hidden = true;
    previousFocus = document.activeElement;
    root.classList.add("show");
    setTimeout(() => root.querySelector("#reason-input").focus(), 0);
    return new Promise((resolve) => {
      resolver = resolve;
    });
  }

  return { open };
})();

const Confirm = (() => {
  let mounted = false;
  let resolver = null;
  let previousFocus = null;

  function ensureMounted() {
    if (mounted) return;
    mounted = true;
    const root = document.createElement("div");
    root.id = "confirm-overlay";
    root.className = "confirm-overlay";
    root.innerHTML = `
      <div class="confirm-card" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
        <div class="confirm-title" id="confirm-title"></div>
        <div class="confirm-text" id="confirm-text"></div>
        <div class="confirm-actions">
          <button type="button" class="btn-sm" id="confirm-cancel-btn">Отмена</button>
          <button type="button" class="btn-danger-sm" id="confirm-accept-btn">Подтвердить</button>
        </div>
      </div>
    `;
    document.body.appendChild(root);

    root.addEventListener("click", (event) => {
      if (event.target === root) close(false);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && root.classList.contains("show")) close(false);
      if (event.key === "Tab" && root.classList.contains("show")) trapDialogFocus(root, event);
    });
    root.querySelector("#confirm-cancel-btn").addEventListener("click", () => close(false));
    root.querySelector("#confirm-accept-btn").addEventListener("click", () => close(true));
  }

  function close(result) {
    const root = document.getElementById("confirm-overlay");
    if (!root) return;
    root.classList.remove("show");
    previousFocus?.focus();
    previousFocus = null;
    const done = resolver;
    resolver = null;
    if (done) done(result);
  }

  async function open({
    title = "Подтвердить действие",
    text = "Это действие нельзя отменить.",
    confirmLabel = "Подтвердить",
    cancelLabel = "Отмена",
  } = {}) {
    ensureMounted();
    const root = document.getElementById("confirm-overlay");
    root.querySelector("#confirm-title").textContent = title;
    root.querySelector("#confirm-text").textContent = text;
    root.querySelector("#confirm-cancel-btn").textContent = cancelLabel;
    root.querySelector("#confirm-accept-btn").textContent = confirmLabel;
    previousFocus = document.activeElement;
    root.classList.add("show");
    requestAnimationFrame(() => root.querySelector("#confirm-cancel-btn").focus());
    return new Promise((resolve) => {
      resolver = resolve;
    });
  }

  return { open };
})();

function toast(msg, type = "info") {
  const el = document.createElement("div");
  el.className = `toast toast-${type}`;
  el.textContent = msg;
  el.setAttribute("role", type === "error" ? "alert" : "status");
  el.setAttribute("aria-live", type === "error" ? "assertive" : "polite");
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

function refreshRelativeTimestamps(root = document) {
  root.querySelectorAll("[data-time-iso]").forEach((node) => {
    const iso = node.getAttribute("data-time-iso");
    if (!iso) return;
    node.textContent = formatDate(iso);
  });
}

function accountBadge(type) {
  const map = {
    human: { label: "ЧЕЛОВЕК", className: "badge-human" },
    ai: { label: "ИИ", className: "badge-ai" },
    dao: { label: "DAO", className: "badge-dao" },
  };
  const badge = map[type] || map.human;
  return `<span class="badge ${badge.className}">${badge.label}</span>`;
}

function contributionBadge(post, options = {}) {
  const compact = Boolean(options.compact);
  const micro = Boolean(options.micro);
  const human = Math.max(0, Math.min(100, Number(post?.human_contribution ?? (post?.ai_assisted ? 0 : 100))));
  const ai = Math.max(0, Math.min(100, Number(post?.ai_contribution ?? 0)));

  if (micro) {
    if (!post?.ai_assisted) {
      return `
        <span class="contribution-badge contribution-badge-micro contribution-badge-human-only" title="Авторство: человек 100%">
          <span class="contribution-micro-row human">
            <span class="contribution-micro-dot" aria-hidden="true"></span>
            <span class="contribution-micro-name">ЧЕЛОВЕК</span>
            <span class="contribution-micro-percent">100%</span>
          </span>
        </span>
      `;
    }

    return `
      <span class="contribution-badge contribution-badge-micro" title="Соавторство: человек ${human}%, ИИ ${ai}%">
        <span class="contribution-micro-row human">
          <span class="contribution-micro-dot" aria-hidden="true"></span>
          <span class="contribution-micro-name">ЧЕЛОВЕК</span>
          <span class="contribution-micro-percent">${human}%</span>
        </span>
        <span class="contribution-micro-row ai">
          <span class="contribution-micro-dot" aria-hidden="true"></span>
          <span class="contribution-micro-name">ИИ</span>
          <span class="contribution-micro-percent">${ai}%</span>
        </span>
      </span>
    `;
  }

  if (!post?.ai_assisted) {
    return `
      <div class="contribution-badge contribution-badge-human-only ${compact ? "compact" : ""}">
        <span class="contribution-eyebrow">Авторство</span>
        <div class="contribution-grid single">
          <div class="contribution-segment human">
            <span class="contribution-label">Человек</span>
            <strong>100%</strong>
          </div>
        </div>
      </div>
    `;
  }

  return `
    <div class="contribution-badge ${compact ? "compact" : ""}">
      <span class="contribution-eyebrow">Соавторство</span>
      <div class="contribution-grid">
        <div class="contribution-segment human">
          <span class="contribution-label">Человек</span>
          <strong>${human}%</strong>
        </div>
        <div class="contribution-segment ai">
          <span class="contribution-label">ИИ</span>
          <strong>${ai}%</strong>
        </div>
      </div>
    </div>
  `;
}

function escHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function safeInternalPath(value) {
  if (typeof value !== "string") return "";
  const trimmed = value.trim();
  if (!trimmed || !trimmed.startsWith("/") || trimmed.startsWith("//")) return "";
  try {
    const url = new URL(trimmed, window.location.origin);
    if (url.origin !== window.location.origin) return "";
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return "";
  }
}

function safeImageSrc(value, options = {}) {
  if (typeof value !== "string") return "";
  const trimmed = value.trim();
  if (options.allowBlob && trimmed.startsWith("blob:")) return trimmed;
  const path = safeInternalPath(trimmed);
  if (!path) return "";
  if (path.startsWith("/api/media/")) return path;
  return "";
}

function avatarInitial(user) {
  return escHtml((user?.display_name || user?.username || "?").charAt(0).toUpperCase());
}

function avatarMarkup(user, className = "avatar-shell") {
  const avatarUrl = safeImageSrc(user?.avatar_url);
  if (avatarUrl) {
    return `<img src="${escHtml(avatarUrl)}" alt="${escHtml(user.display_name || user.username)}" class="${className} avatar-image">`;
  }
  return `<span class="${className} avatar-fallback">${avatarInitial(user)}</span>`;
}

function readyPage() {
  document.body.classList.add("page-ready");
}

function requireAuth() {
  if (!API.isLoggedIn()) {
    window.location.href = SATURN_LOGIN_URL;
    return false;
  }
  return true;
}

async function confirmAction(options) {
  return Confirm.open(options);
}

async function askModerationReason(options) {
  return ReasonPrompt.open(options);
}

async function renderNotifications() {
  const body = document.getElementById("notifications-body");
  const badge = document.getElementById("notifications-badge");
  if (!body || !badge || !API.isLoggedIn()) return;

  try {
    const page = await API.getNotifications(true);
    const notifications = page.items;
    badge.textContent = notifications.length ? String(notifications.length) : "";
    badge.hidden = notifications.length === 0;
    if (!notifications.length) {
      body.innerHTML = '<div class="panel-empty">Пока ничего нового</div>';
      return;
    }
    const safeLinks = new Map();
    body.innerHTML = notifications.map((item) => {
      const id = String(item.id);
      const link = safeInternalPath(item.link || "");
      if (link) safeLinks.set(id, link);
      return `
      <button class="notification-item" data-id="${escHtml(id)}">
        <div class="notification-title">${escHtml(item.title)}</div>
        <div class="notification-text">${escHtml(item.body)}</div>
        <div class="notification-time">${formatDate(item.created_at)}</div>
      </button>
    `;
    }).join("");
    body.querySelectorAll(".notification-item").forEach((button) => {
      button.addEventListener("click", async () => {
        await API.markNotificationRead(button.dataset.id);
        const link = safeLinks.get(button.dataset.id);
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
      ${user?.is_admin ? `<a href="/admin" class="${activePage === "admin" ? "active" : ""}">Админ</a>` : ""}
    </div>
    <div class="nav-right">
      ${user ? `
        <button class="icon-btn" id="notifications-toggle" aria-label="Уведомления">
          <span class="lightning-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" focusable="false">
              <path d="M13.4 2.5 5.7 13.2h5.1l-1.4 8.3 8.9-12.2h-5.4l.5-6.8Z"></path>
            </svg>
          </span>
          <span class="notif-badge" id="notifications-badge" hidden></span>
        </button>
        <a href="/profile?u=${encodeURIComponent(user.username)}" class="nav-user-link">${accountBadge(user.account_type)}<span>@${escHtml(user.username)}</span></a>
      ` : `
        <a href="${SATURN_LOGIN_URL}" class="btn-sm">Войти</a>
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
    menuBtn.setAttribute("aria-expanded", "false");
    menuBtn.addEventListener("click", () => {
      const isOpen = navCenter.classList.toggle("open");
      nav.classList.toggle("menu-open", isOpen);
      menuBtn.setAttribute("aria-expanded", String(isOpen));
    });
    navCenter.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => {
        navCenter.classList.remove("open");
        nav.classList.remove("menu-open");
        menuBtn.setAttribute("aria-expanded", "false");
      });
    });
  }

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
  nav.classList.toggle("scrolled", window.scrollY > 20);

  if (user) renderNotifications();
  readyPage();
}
