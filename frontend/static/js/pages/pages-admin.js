let currentUser = null;
    let pendingResetUserId = null;
    let pendingBanUser = null;
    let dashboardRefreshTimer = null;
    let adminSearchController = null;
    let resetModalFocus = null;
    let banModalFocus = null;
    const adminUsersById = new Map();

    function metric(label, value, note = "") {
      return `
      <div class="metric-card">
        <div class="metric-label">${escHtml(label)}</div>
        <div class="metric-value">${escHtml(value)}</div>
        <div class="metric-note">${escHtml(note)}</div>
      </div>
    `;
    }

    function renderStats(stats) {
      document.getElementById("stats-grid").innerHTML = [
        metric("Всего пользователей", stats.total_users, `${stats.active_users} активных`),
        metric("Новые за 24 часа", stats.new_users_24h, `${stats.admins} админов`),
        metric("Посты", stats.published_posts, `${stats.hidden_posts} скрыто`),
        metric("Комментарии", stats.visible_comments, `${stats.hidden_comments} скрыто`),
        metric("Лайки", stats.likes, "за всё время"),
        metric("Действия", stats.moderation_actions, "модерация"),
      ].join("");
    }

    function userRow(item) {
      const statusLabel = item.is_admin ? "админ" : (item.is_active ? "пользователь" : "забанен");
      const statusClass = item.is_admin ? "admin-role" : (!item.is_active ? "admin-banned" : "");
      const canBan = item.is_active && !item.is_admin && item.id !== currentUser?.id;
      return `
	      <article class="admin-row">
	        <div class="admin-user">
	          <div class="admin-avatar">${avatarMarkup(item)}</div>
	          <div class="admin-user-main ${item.is_active ? "" : "is-banned"}">
	            <strong>${escHtml(item.display_name || item.username)}</strong>
	            <div class="admin-meta">@${escHtml(item.username)} · ${escHtml(item.email)} · <span class="${statusClass}">${statusLabel}</span></div>
	          </div>
	        </div>
	        <div class="admin-actions">
	          <a class="btn-sm" href="/profile?u=${encodeURIComponent(item.username)}">Профиль</a>
          ${canBan ? `<button class="btn-danger-sm" type="button" data-action="ban-user" data-user-id="${item.id}">Забанить</button>` : ""}
          <button class="btn-danger-sm" type="button" data-action="reset-user" data-user-id="${item.id}">Сбросить...</button>
	        </div>
	      </article>
	    `;
    }

    function actionTitle(action) {
      const labels = {
        hide_post: "Скрыт пост",
        hide_comment: "Скрыт комментарий",
        ban_user: "Пользователь забанен",
        reset_profile_ник: "Сброшен ник",
        reset_profile_фото_профиля: "Сброшено фото профиля",
        reset_profile_ник_фото_профиля: "Сброшены ник и фото профиля",
      };
      return labels[action] || action.replaceAll("_", " ");
    }

    function actionRow(item) {
      const target = item.target_user ? `@${item.target_user.username}` : `${item.target_type} #${item.target_id}`;
      return `
	      <article class="admin-row">
	        <div>
	          <strong class="admin-action-title"><span class="admin-action-kind">${escHtml(actionTitle(item.action))}</span> · <span class="admin-action-target">${escHtml(target)}</span></strong>
	          <div class="admin-meta">${escHtml(item.reason)}</div>
	          <div class="admin-meta">${formatDate(item.created_at)} · <span class="admin-action-admin">@${escHtml(item.admin.username)}</span></div>
	        </div>
	      </article>
	    `;
    }

    function renderUsers(users) {
      const list = document.getElementById("users-list");
      adminUsersById.clear();
      users.forEach((user) => adminUsersById.set(user.id, user));
      list.innerHTML = users.length ? users.map(userRow).join("") : '<div class="empty">Ничего не найдено</div>';
    }

    function renderActions(actions) {
      const list = document.getElementById("actions-list");
      list.innerHTML = actions.length ? actions.map(actionRow).join("") : '<div class="empty">Действий пока нет</div>';
    }

    async function loadDashboard(options = {}) {
      try {
        const [dashboard, usersPage, actionsPage] = await Promise.all([
          API.getAdminDashboard(),
          API.searchAdminUsers(document.getElementById("user-search").value.trim(), 30),
          API.getAdminActions(null, 50),
        ]);
        renderStats(dashboard.stats);
        if (!document.getElementById("user-search").value.trim()) {
          renderUsers(usersPage.items);
        }
        renderActions(actionsPage.items);
      } catch (e) {
        if (!options.silent) toast(e.detail || "Не удалось загрузить админ-панель", "error");
        if (e.detail === "Admin access required") window.location.href = "/feed";
      }
    }

    async function searchUsers() {
      const query = document.getElementById("user-search").value.trim();
      try {
        adminSearchController?.abort();
        adminSearchController = new AbortController();
        const page = await API.searchAdminUsers(query, 30, adminSearchController.signal);
        renderUsers(page.items);
      } catch (e) {
        if (e?.name === "AbortError") return;
        toast(e.detail || "Поиск пользователей недоступен", "error");
      }
    }

    function resetSuccessText(resetUsername, resetAvatar) {
      if (resetUsername && resetAvatar) return "Ник и фото сброшены";
      if (resetUsername) return "Ник сброшен";
      return "Фото сброшено";
    }

    function openProfileResetModal(userId) {
      pendingResetUserId = userId;
      resetModalFocus = document.activeElement;
      document.getElementById("reset-username-checkbox").checked = false;
      document.getElementById("reset-avatar-checkbox").checked = false;
      document.getElementById("profile-reset-reason").value = "";
      document.getElementById("profile-reset-error").hidden = true;
      document.getElementById("profile-reset-overlay").classList.add("show");
      setTimeout(() => document.getElementById("reset-username-checkbox").focus(), 0);
    }

    function closeProfileResetModal() {
      const overlay = document.getElementById("profile-reset-overlay");
      if (!overlay.classList.contains("show")) return;
      pendingResetUserId = null;
      overlay.classList.remove("show");
      resetModalFocus?.focus();
      resetModalFocus = null;
    }

    function openUserBanModal(userId) {
      const user = adminUsersById.get(userId);
      if (!user) {
        toast("Пользователь не найден в текущем списке", "error");
        return;
      }
      pendingBanUser = user;
      banModalFocus = document.activeElement;
      document.getElementById("user-ban-name").textContent = user.display_name || user.username;
      document.getElementById("user-ban-meta").textContent = `@${user.username} · ${user.email}`;
      document.getElementById("user-ban-reason").value = "";
      document.getElementById("user-ban-error").hidden = true;
      document.getElementById("user-ban-overlay").classList.add("show");
      setTimeout(() => document.getElementById("user-ban-reason").focus(), 0);
    }

    function closeUserBanModal() {
      const overlay = document.getElementById("user-ban-overlay");
      if (!overlay.classList.contains("show")) return;
      pendingBanUser = null;
      overlay.classList.remove("show");
      banModalFocus?.focus();
      banModalFocus = null;
    }

    async function submitUserBanModal() {
      const reason = document.getElementById("user-ban-reason").value.trim().replace(/\s+/g, " ");
      const error = document.getElementById("user-ban-error");
      if (reason.length < 5) {
        error.textContent = "Причина обязательна, минимум 5 символов.";
        error.hidden = false;
        document.getElementById("user-ban-reason").focus();
        return;
      }
      error.hidden = true;
      try {
        await API.adminBanUser(pendingBanUser.id, reason);
        closeUserBanModal();
        toast("Пользователь забанен", "success");
        await searchUsers();
        await loadDashboard();
      } catch (e) {
        toast(e.detail || "Не удалось забанить пользователя", "error");
      }
    }

    async function submitProfileResetModal() {
      const resetUsername = document.getElementById("reset-username-checkbox").checked;
      const resetAvatar = document.getElementById("reset-avatar-checkbox").checked;
      const reason = document.getElementById("profile-reset-reason").value.trim().replace(/\s+/g, " ");
      const error = document.getElementById("profile-reset-error");
      if (!resetUsername && !resetAvatar) {
        error.textContent = "Выбери ник, фото или оба пункта.";
        error.hidden = false;
        return;
      }
      if (reason.length < 5) {
        error.textContent = "Причина обязательна, минимум 5 символов.";
        error.hidden = false;
        document.getElementById("profile-reset-reason").focus();
        return;
      }
      error.hidden = true;
      try {
        await API.adminResetProfile(pendingResetUserId, reason, { resetUsername, resetAvatar });
        closeProfileResetModal();
        toast(resetSuccessText(resetUsername, resetAvatar), "success");
        await loadDashboard();
      } catch (e) {
        toast(e.detail || "Не удалось сбросить профиль", "error");
      }
    }

    document.getElementById("user-search").addEventListener("keydown", (event) => {
      if (event.key === "Enter") searchUsers();
    });
    document.getElementById("users-list").addEventListener("click", (event) => {
      const button = event.target.closest("button[data-action]");
      if (!button) return;
      const userId = Number(button.dataset.userId);
      if (button.dataset.action === "ban-user") openUserBanModal(userId);
      if (button.dataset.action === "reset-user") openProfileResetModal(userId);
    });
    document.getElementById("profile-reset-overlay").addEventListener("click", (event) => {
      if (event.target.id === "profile-reset-overlay") closeProfileResetModal();
    });
    document.getElementById("user-ban-overlay").addEventListener("click", (event) => {
      if (event.target.id === "user-ban-overlay") closeUserBanModal();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        closeProfileResetModal();
        closeUserBanModal();
      }
      if (event.key === "Tab" && document.getElementById("profile-reset-overlay").classList.contains("show")) {
        trapDialogFocus(document.getElementById("profile-reset-overlay"), event);
      }
      if (event.key === "Tab" && document.getElementById("user-ban-overlay").classList.contains("show")) {
        trapDialogFocus(document.getElementById("user-ban-overlay"), event);
      }
    });
    document.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-admin-action]");
      const action = button?.dataset.adminAction;
      if (action === "close-reset") closeProfileResetModal();
      if (action === "close-ban") closeUserBanModal();
      if (action === "submit-reset" || action === "submit-ban") {
        if (button.disabled) return;
        button.disabled = true;
        try {
          if (action === "submit-reset") await submitProfileResetModal();
          else await submitUserBanModal();
        } finally {
          button.disabled = false;
        }
      }
    });

    async function initPage() {
      currentUser = await API.bootstrapSession();
      initNav("admin");
      if (!currentUser?.is_admin) {
        toast("Нужны права администратора", "error");
        setTimeout(() => { window.location.href = "/feed"; }, 500);
        return;
      }
      await loadDashboard();
      startDashboardPolling();
    }

    function startDashboardPolling() {
      clearInterval(dashboardRefreshTimer);
      if (!document.hidden) dashboardRefreshTimer = setInterval(() => loadDashboard({ silent: true }), 30_000);
    }

    document.addEventListener("visibilitychange", startDashboardPolling);
    window.addEventListener("pagehide", () => {
      clearInterval(dashboardRefreshTimer);
      adminSearchController?.abort();
      document.removeEventListener("visibilitychange", startDashboardPolling);
    }, { once: true });

    initPage();
