let me = null;
  let currentRoom = null;
  let ws = null;
  let rooms = [];
  let roomModalMode = "create";
  let selectedImageFile = null;
  let selectedImageUrl = null;
  let messageLongPressTimer = null;
  let roomsCursor = null;
  let messagesCursor = null;
  let reconnectTimer = null;
  let reconnectAttempt = 0;
  let intentionalClose = false;
  let pageLeaving = false;
  let timestampTimer = null;
  let previousModalFocus = null;
  let previousImageFocus = null;
  let roomsLoading = false;
  let olderMessagesLoading = false;
  let roomLoadController = null;
  let projectContextGeneration = 0;
  let suggestedTasks = [];
  const pendingMessages = new Map();

  function updateWsStatus(status) {
    const label = document.getElementById("chat-ws-status");
    if (!label) return;
    const text = { connecting: "Подключение…", online: "Онлайн", offline: "Нет соединения" }[status] || status;
    label.textContent = text;
    label.dataset.status = status;
  }

  async function loadRooms() {
    if (roomsLoading) return;
    roomsLoading = true;
    try {
      const page = await API.getRooms();
      rooms = page.items;
      roomsCursor = page.next_cursor;
      renderRooms();
    } catch (e) {
      toast("Не удалось загрузить комнаты", "error");
    } finally {
      roomsLoading = false;
    }
  }

  function renderRooms() {
    const list = document.getElementById("rooms-list");
    if (!rooms.length) {
      list.innerHTML = '<div class="empty rooms-empty">Нет комнат</div>';
      return;
    }
    list.innerHTML = rooms.map((room) => `
      <button type="button" class="room-item ${currentRoom?.id === room.id ? "active" : ""}" data-action="open-room" data-room-id="${room.id}">
        <div class="room-row">
          <div class="room-icon">${escHtml((room.name || "R")[0].toUpperCase())}</div>
          <div class="room-main">
            <div class="room-name">${escHtml(room.name || `Комната ${room.id}`)}</div>
            <div class="room-preview">${room.is_direct ? "Личный чат" : `Участников: ${room.member_count}`}</div>
          </div>
        </div>
      </button>
    `).join("") + (roomsCursor ? '<button class="btn-sm rooms-more" type="button" data-action="load-rooms">Загрузить ещё</button>' : "");
  }

  async function loadMoreRooms() {
    if (!roomsCursor || roomsLoading) return;
    roomsLoading = true;
    const loadButton = document.querySelector('[data-action="load-rooms"]');
    if (loadButton) loadButton.disabled = true;
    try {
      const page = await API.getRooms(roomsCursor);
      rooms = rooms.concat(page.items);
      roomsCursor = page.next_cursor;
      renderRooms();
    } catch (error) {
      toast(error.detail || "Не удалось загрузить комнаты", "error");
    } finally {
      roomsLoading = false;
      if (loadButton?.isConnected) loadButton.disabled = false;
    }
  }

  async function openRoom(roomId) {
    const nextRoom = rooms.find((room) => room.id === roomId);
    if (!nextRoom) return;
    roomLoadController?.abort();
    const controller = new AbortController();
    roomLoadController = controller;
    disconnectWS();
    clearSelectedImage();
    closeChatActions();
    currentRoom = nextRoom;
    resetProjectContext();
    renderRooms();

    document.getElementById("chat-empty").hidden = true;
    document.getElementById("chat-header").hidden = false;
    document.getElementById("messages-wrap").hidden = false;
    document.getElementById("chat-input-wrap").hidden = false;
    document.getElementById("chat-room-name").textContent = currentRoom.name || `Комната ${currentRoom.id}`;
    const memberNames = (currentRoom.member_usernames || []).filter((username) => username !== me.username);
    const membersLabel = currentRoom.is_direct ? "direct-chat" : `${currentRoom.member_count} участника(ов)`;
    document.getElementById("chat-room-members").innerHTML = `
      ${membersLabel}
      ${memberNames.length ? `<div class="chat-room-members-list">${memberNames.map((username) => `@${escHtml(username)}`).join(", ")}</div>` : ""}
    `;

    const wrap = document.getElementById("messages-wrap");
    wrap.innerHTML = '<div class="empty messages-loading"><span class="spinner"></span></div>';

    try {
      const page = await API.getMessages(roomId, null, controller.signal);
      if (controller.signal.aborted || currentRoom?.id !== roomId) return;
      const messages = page.items;
      messagesCursor = page.next_cursor;
      wrap.innerHTML = "";
      renderOlderMessagesButton();
      messages.forEach(appendMsg);
      wrap.scrollTop = wrap.scrollHeight;
      connectWS(roomId);
      if (!document.getElementById("project-context-panel").hidden) loadProjectContext();
    } catch (e) {
      if (e?.name === "AbortError") return;
      toast(e.detail || "Не удалось открыть комнату", "error");
    } finally {
      if (roomLoadController === controller) roomLoadController = null;
    }
  }

  function renderOlderMessagesButton() {
    document.getElementById("messages-load-older")?.remove();
    if (!messagesCursor) return;
    const button = document.createElement("button");
    button.id = "messages-load-older";
    button.className = "btn-sm messages-load-older";
    button.type = "button";
    button.dataset.action = "load-messages";
    button.textContent = "Загрузить предыдущие";
    document.getElementById("messages-wrap").prepend(button);
  }

  async function loadOlderMessages() {
    if (!currentRoom || !messagesCursor || olderMessagesLoading) return;
    olderMessagesLoading = true;
    const roomId = currentRoom.id;
    const cursor = messagesCursor;
    const loadButton = document.getElementById("messages-load-older");
    if (loadButton) loadButton.disabled = true;
    try {
      const page = await API.getMessages(roomId, cursor);
      if (currentRoom?.id !== roomId) return;
      messagesCursor = page.next_cursor;
      const wrap = document.getElementById("messages-wrap");
      const anchor = wrap.querySelector(".msg");
      page.items.slice().reverse().forEach((message) => {
        const element = createMessageElement(message);
        if (element) wrap.insertBefore(element, anchor);
      });
      renderOlderMessagesButton();
    } catch (error) {
      toast(error.detail || "Не удалось загрузить сообщения", "error");
    } finally {
      olderMessagesLoading = false;
      if (loadButton?.isConnected) loadButton.disabled = false;
    }
  }

  function disconnectWS() {
    intentionalClose = true;
    clearTimeout(reconnectTimer);
    if (ws) ws.close();
    ws = null;
  }

  function connectWS(roomId) {
    intentionalClose = false;
    const protocol = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${protocol}://${location.host}/api/chat/ws/${roomId}`);
    updateWsStatus("connecting");

    ws.onopen = () => {
      reconnectAttempt = 0;
      updateWsStatus("online");
      pendingMessages.forEach((pending) => {
        if (pending.roomId === roomId) ws.send(JSON.stringify(pending.payload));
      });
    };
    ws.onclose = () => {
      updateWsStatus("offline");
      if (!intentionalClose && !pageLeaving && currentRoom?.id === roomId) scheduleReconnect(roomId);
    };
    ws.onerror = () => toast("Ошибка WebSocket", "error");
    ws.onmessage = (event) => {
      let payload;
      try {
        payload = JSON.parse(event.data);
      } catch {
        toast("Получен некорректный ответ чата", "error");
        return;
      }
      if (payload.type === "error") {
        toast(payload.message || "Ошибка сообщения", "error");
        if (payload.client_id && payload.code !== "rate_limited") pendingMessages.delete(payload.client_id);
        return;
      }
      if (payload.type === "message.deleted") {
        markMessageDeletedForAll(payload.message_id);
        return;
      }
      if (payload.type !== "message.created") return;
      pendingMessages.delete(payload.client_id);
      appendMsg(payload.message);
      const wrap = document.getElementById("messages-wrap");
      wrap.scrollTop = wrap.scrollHeight;
    };
  }

  function scheduleReconnect(roomId) {
    clearTimeout(reconnectTimer);
    const delay = Math.min(30_000, 500 * (2 ** reconnectAttempt)) + Math.floor(Math.random() * 400);
    reconnectAttempt += 1;
    reconnectTimer = setTimeout(async () => {
      if (pageLeaving || currentRoom?.id !== roomId) return;
      try {
        const page = await API.getMessages(roomId);
        page.items.forEach(appendMsg);
        connectWS(roomId);
      } catch {
        scheduleReconnect(roomId);
      }
    }, delay);
  }

  async function leaveCurrentRoom() {
    if (!currentRoom) return;
    closeChatActions();
    const approved = await confirmAction({
      title: "Выйти из комнаты?",
      text: "Ты перестанешь видеть сообщения этой комнаты, пока тебя не добавят снова.",
      confirmLabel: "Выйти",
    });
    if (!approved) return;

    try {
      roomLoadController?.abort();
      await API.leaveRoom(currentRoom.id);
      disconnectWS();
      currentRoom = null;
      closeProjectContext();
      document.getElementById("chat-header").hidden = true;
      document.getElementById("messages-wrap").hidden = true;
      document.getElementById("chat-input-wrap").hidden = true;
      document.getElementById("chat-empty").hidden = false;
      document.getElementById("messages-wrap").innerHTML = "";
      await loadRooms();
      updateWsStatus("offline");
      toast("Ты вышел из комнаты", "success");
    } catch (e) {
      toast(e.detail || "Не удалось выйти из комнаты", "error");
    }
  }

  function appendMsg(msg) {
    const wrap = document.getElementById("messages-wrap");
    const element = createMessageElement(msg);
    if (element) wrap.appendChild(element);
  }

  function createMessageElement(msg) {
    if (!msg?.id || document.querySelector(`.msg[data-message-id="${msg.id}"]`)) return null;
    const isOwn = msg.sender.id === me.id;
    const isDeleted = Boolean(msg.deleted_for_all);
    const hasText = Boolean((msg.content || "").trim());
    const imageUrl = !isDeleted ? safeImageSrc(msg.image_url) : "";
    const div = document.createElement("div");
    div.className = `msg ${isOwn ? "own" : ""} ${isDeleted ? "deleted" : ""}`;
    div.dataset.messageId = msg.id;
    div.innerHTML = `
      <div class="msg-avatar">${avatarMarkup(msg.sender)}</div>
      <div class="msg-bubble">
        ${!isOwn ? `<div class="msg-sender"><span>${escHtml(msg.sender.display_name || msg.sender.username)}</span>${accountBadge(msg.sender.account_type)}</div>` : ""}
        <div class="msg-actions-menu">
          <button class="msg-action-item" type="button" data-action="delete-message-me" data-message-id="${msg.id}">Удалить у себя</button>
          ${isOwn && !isDeleted ? `<button class="msg-action-item danger" type="button" data-action="delete-message-all" data-message-id="${msg.id}">Удалить у всех</button>` : ""}
        </div>
        ${isDeleted ? `<div class="msg-text msg-deleted-text">Сообщение удалено</div>` : ""}
        ${!isDeleted && hasText ? `<div class="msg-text">${escHtml(msg.content)}</div>` : ""}
        ${imageUrl ? `<img class="msg-image ${hasText ? "" : "only"}" src="${escHtml(imageUrl)}" alt="Изображение в чате" loading="lazy">` : ""}
        <div class="msg-time" data-time-iso="${escHtml(msg.created_at)}">${formatDate(msg.created_at)}</div>
      </div>
    `;
    const image = div.querySelector(".msg-image");
    if (image) {
      image.addEventListener("click", () => {
        if (div.dataset.longPressed === "true") return;
        openImageLightbox(imageUrl);
      });
    }
    bindMessageDeleteGestures(div, msg.id);
    return div;
  }

  function bindMessageDeleteGestures(messageEl, messageId) {
    messageEl.addEventListener("contextmenu", (event) => {
      event.preventDefault();
      openMessageActions(messageId);
    });
    messageEl.addEventListener("touchstart", () => {
      clearTimeout(messageLongPressTimer);
      messageLongPressTimer = setTimeout(() => {
        messageEl.dataset.longPressed = "true";
        openMessageActions(messageId);
      }, 520);
    }, { passive:true });
    ["touchend", "touchmove", "touchcancel"].forEach((eventName) => {
      messageEl.addEventListener(eventName, () => {
        clearTimeout(messageLongPressTimer);
        setTimeout(() => {
          delete messageEl.dataset.longPressed;
        }, 80);
      }, { passive:true });
    });
  }

  function toggleMessageActions(event, messageId) {
    event.stopPropagation();
    openMessageActions(messageId);
  }

  function openMessageActions(messageId) {
    document.querySelectorAll(".msg-actions-menu.show").forEach((menu) => {
      if (menu.closest(".msg")?.dataset.messageId !== String(messageId)) {
        menu.classList.remove("show");
      }
    });
    const message = document.querySelector(`.msg[data-message-id="${messageId}"]`);
    message?.querySelector(".msg-actions-menu")?.classList.add("show");
  }

  function closeMessageActions() {
    document.querySelectorAll(".msg-actions-menu.show").forEach((menu) => menu.classList.remove("show"));
  }

  function removeMessageFromView(messageId) {
    document.querySelector(`.msg[data-message-id="${messageId}"]`)?.remove();
  }

  function markMessageDeletedForAll(messageId) {
    const message = document.querySelector(`.msg[data-message-id="${messageId}"]`);
    if (!message) return;
    const bubble = message.querySelector(".msg-bubble");
    const timeNode = message.querySelector(".msg-time");
    const timeIso = timeNode?.getAttribute("data-time-iso") || "";
    const time = timeIso ? `<div class="msg-time" data-time-iso="${escHtml(timeIso)}">${formatDate(timeIso)}</div>` : "";
    const sender = message.querySelector(".msg-sender")?.outerHTML || "";
    const actions = `
      <div class="msg-actions-menu">
        <button class="msg-action-item" type="button" data-action="delete-message-me" data-message-id="${messageId}">Удалить у себя</button>
      </div>
    `;
    message.classList.add("deleted");
    if (bubble) {
      bubble.innerHTML = `${sender}${actions}<div class="msg-text msg-deleted-text">Сообщение удалено</div>${time}`;
    }
  }

  async function deleteMessageForMe(messageId) {
    closeMessageActions();
    if (!currentRoom) return;
    const approved = await confirmAction({
      title: "Удалить у себя?",
      text: "Сообщение исчезнет только из твоей истории чата.",
      confirmLabel: "Удалить",
    });
    if (!approved) return;

    try {
      await API.deleteMessage(currentRoom.id, messageId, "me");
      removeMessageFromView(messageId);
      toast("Сообщение удалено у тебя", "success");
    } catch (e) {
      toast(e.detail || "Не удалось удалить сообщение", "error");
    }
  }

  async function deleteMessageForAll(messageId) {
    closeMessageActions();
    if (!currentRoom) return;
    const approved = await confirmAction({
      title: "Удалить у всех?",
      text: "Сообщение будет удалено для всех участников чата.",
      confirmLabel: "Удалить у всех",
    });
    if (!approved) return;

    try {
      await API.deleteMessage(currentRoom.id, messageId, "all");
      markMessageDeletedForAll(messageId);
      toast("Сообщение удалено у всех", "success");
    } catch (e) {
      toast(e.detail || "Не удалось удалить сообщение у всех", "error");
    }
  }

  function openImageLightbox(imageUrl) {
    const safeUrl = safeImageSrc(imageUrl);
    if (!safeUrl) return;
    const lightbox = document.getElementById("image-lightbox");
    const image = document.getElementById("image-lightbox-img");
    image.src = safeUrl;
    previousImageFocus = document.activeElement;
    lightbox.classList.add("show");
    document.body.classList.add("modal-open");
    lightbox.querySelector("button").focus();
  }

  function closeImageLightbox(event) {
    if (event && event.target.id !== "image-lightbox" && !event.target.classList.contains("image-lightbox-close")) {
      return;
    }
    const lightbox = document.getElementById("image-lightbox");
    const image = document.getElementById("image-lightbox-img");
    lightbox.classList.remove("show");
    image.src = "";
    document.body.classList.remove("modal-open");
    previousImageFocus?.focus();
    previousImageFocus = null;
  }

  function toggleChatActions(event) {
    event.stopPropagation();
    closeMessageActions();
    document.querySelector(".chat-header-actions")?.classList.toggle("show");
  }

  function closeChatActions() {
    document.querySelector(".chat-header-actions")?.classList.remove("show");
  }

  function resetProjectContext() {
    projectContextGeneration += 1;
    suggestedTasks = [];
    document.getElementById("project-summary").innerHTML = '<div class="context-empty">Итогов пока нет.</div>';
    document.getElementById("project-tasks").innerHTML = '<div class="context-empty">Сохранённых задач пока нет.</div>';
    document.getElementById("task-suggestions").innerHTML = "";
    document.getElementById("agent-history").innerHTML = "";
  }

  function toggleProjectContext() {
    if (!currentRoom) {
      toast("Сначала выбери комнату", "error");
      return;
    }
    const panel = document.getElementById("project-context-panel");
    if (!panel.hidden) {
      closeProjectContext();
      return;
    }
    panel.hidden = false;
    document.querySelector(".chat-layout")?.classList.add("context-open");
    document.getElementById("project-context-toggle")?.setAttribute("aria-expanded", "true");
    loadProjectContext();
    requestAnimationFrame(() => document.getElementById("code-colleague-prompt")?.focus());
  }

  function closeProjectContext() {
    const panel = document.getElementById("project-context-panel");
    panel.hidden = true;
    document.querySelector(".chat-layout")?.classList.remove("context-open");
    document.getElementById("project-context-toggle")?.setAttribute("aria-expanded", "false");
  }

  function summaryList(label, items) {
    if (!items?.length) return "";
    return `
      <div class="summary-block">
        <strong>${escHtml(label)}</strong>
        <ul>${items.map((item) => `<li>${escHtml(item)}</li>`).join("")}</ul>
      </div>
    `;
  }

  function renderProjectSummary(summary) {
    const container = document.getElementById("project-summary");
    if (!summary) {
      container.innerHTML = '<div class="context-empty">Итогов пока нет.</div>';
      return;
    }
    container.innerHTML = [
      summaryList("Что решили", summary.decisions),
      summaryList("Что сделали", summary.completed),
      summaryList("Осталось", summary.open_tasks),
      summaryList("Кто за что отвечает", summary.ownership),
      summaryList("Следующий шаг", summary.next_steps),
    ].join("") || '<div class="context-empty">В переписке пока недостаточно конкретики для итога.</div>';
  }

  function renderAgentHistory(history) {
    const container = document.getElementById("agent-history");
    container.innerHTML = (history || []).map((item) => `
      <article class="agent-exchange">
        <div class="agent-question">${escHtml(item.prompt)}</div>
        <div class="agent-answer">${escHtml(item.content)}</div>
      </article>
    `).join("");
  }

  function renderProjectTasks(tasks) {
    const container = document.getElementById("project-tasks");
    if (!tasks?.length) {
      container.innerHTML = '<div class="context-empty">Сохранённых задач пока нет.</div>';
      return;
    }
    const priority = { low: "Низкий", medium: "Средний", high: "Высокий" };
    container.innerHTML = tasks.map((task) => `
      <label class="project-task ${task.status === "done" ? "done" : ""}">
        <input type="checkbox" data-project-task-id="${task.id}" ${task.status === "done" ? "checked" : ""} aria-label="Отметить задачу выполненной">
        <span>
          <span class="task-name">${escHtml(task.title)}</span>
          ${task.description ? `<span class="task-description">${escHtml(task.description)}</span>` : ""}
          <span class="task-meta">${priority[task.priority] || "Средний"} приоритет${task.assignee_username ? ` · @${escHtml(task.assignee_username)}` : " · без исполнителя"}</span>
        </span>
      </label>
    `).join("");
  }

  function renderTaskSuggestions() {
    const container = document.getElementById("task-suggestions");
    if (!suggestedTasks.length) {
      container.innerHTML = '<div class="context-empty">В переписке не нашлось достаточно конкретных задач.</div>';
      return;
    }
    const priority = { low: "Низкий", medium: "Средний", high: "Высокий" };
    container.innerHTML = suggestedTasks.map((task, index) => `
      <label class="task-suggestion">
        <input type="checkbox" data-task-suggestion-index="${index}" checked aria-label="Сохранить задачу">
        <span>
          <span class="task-name">${escHtml(task.title)}</span>
          ${task.description ? `<span class="task-description">${escHtml(task.description)}</span>` : ""}
          <span class="task-meta">${priority[task.priority] || "Средний"} приоритет${task.assignee_username ? ` · @${escHtml(task.assignee_username)}` : " · исполнитель не указан"}</span>
        </span>
      </label>
    `).join("") + `
      <div class="task-save-row">
        <span class="task-meta">Отметь только нужные</span>
        <button class="btn-primary-sm" type="button" data-chat-action="save-task-suggestions">Сохранить выбранные</button>
      </div>
    `;
  }

  async function loadProjectContext() {
    if (!currentRoom) return;
    const roomId = currentRoom.id;
    const generation = ++projectContextGeneration;
    try {
      const context = await API.getRoomContext(roomId);
      if (generation !== projectContextGeneration || currentRoom?.id !== roomId) return;
      renderProjectSummary(context.latest_summary);
      renderProjectTasks(context.tasks);
      renderAgentHistory(context.agent_history);
    } catch (error) {
      if (generation !== projectContextGeneration) return;
      toast(error.detail || "Не удалось загрузить контекст проекта", "error");
    }
  }

  async function withContextButton(buttonId, action) {
    const button = document.getElementById(buttonId);
    if (!button || button.disabled) return;
    button.disabled = true;
    try {
      await action();
    } finally {
      button.disabled = false;
    }
  }

  async function summarizeRoom() {
    if (!currentRoom) return;
    const roomId = currentRoom.id;
    await withContextButton("summarize-room-btn", async () => {
      document.getElementById("project-summary").innerHTML = '<div class="context-empty">Собираю решения и следующий шаг…</div>';
      try {
        const summary = await API.summarizeRoom(roomId);
        if (currentRoom?.id === roomId) renderProjectSummary(summary);
      } catch (error) {
        document.getElementById("project-summary").innerHTML = '<div class="context-empty">Не удалось подготовить итог.</div>';
        toast(error.detail || "Не удалось подвести итоги", "error");
      }
    });
  }

  async function findTasks() {
    if (!currentRoom) return;
    const roomId = currentRoom.id;
    await withContextButton("find-tasks-btn", async () => {
      document.getElementById("task-suggestions").innerHTML = '<div class="context-empty">Ищу конкретные задачи в переписке…</div>';
      try {
        const result = await API.suggestRoomTasks(roomId);
        if (currentRoom?.id !== roomId) return;
        suggestedTasks = result.tasks || [];
        renderTaskSuggestions();
      } catch (error) {
        document.getElementById("task-suggestions").innerHTML = '<div class="context-empty">Не удалось найти задачи.</div>';
        toast(error.detail || "Не удалось найти задачи", "error");
      }
    });
  }

  async function saveTaskSuggestions() {
    if (!currentRoom || !suggestedTasks.length) return;
    const selected = [...document.querySelectorAll("[data-task-suggestion-index]:checked")]
      .map((input) => suggestedTasks[Number(input.dataset.taskSuggestionIndex)])
      .filter(Boolean);
    if (!selected.length) {
      toast("Выбери хотя бы одну задачу", "error");
      return;
    }
    const button = document.querySelector('[data-chat-action="save-task-suggestions"]');
    button.disabled = true;
    try {
      await API.createRoomTasks(currentRoom.id, selected);
      suggestedTasks = [];
      document.getElementById("task-suggestions").innerHTML = "";
      await loadProjectContext();
      toast("Выбранные задачи сохранены", "success");
    } catch (error) {
      toast(error.detail || "Не удалось сохранить задачи", "error");
    } finally {
      if (button.isConnected) button.disabled = false;
    }
  }

  async function updateProjectTask(input) {
    if (!currentRoom) return;
    input.disabled = true;
    try {
      await API.updateRoomTask(currentRoom.id, Number(input.dataset.projectTaskId), input.checked ? "done" : "open");
      await loadProjectContext();
    } catch (error) {
      input.checked = !input.checked;
      toast(error.detail || "Не удалось обновить задачу", "error");
    } finally {
      if (input.isConnected) input.disabled = false;
    }
  }

  async function askCodeColleague() {
    if (!currentRoom) return;
    const input = document.getElementById("code-colleague-prompt");
    const prompt = input.value.trim();
    if (!prompt) return;
    const roomId = currentRoom.id;
    await withContextButton("code-colleague-send", async () => {
      try {
        await API.askCodeColleague(roomId, prompt);
        input.value = "";
        if (currentRoom?.id === roomId) await loadProjectContext();
      } catch (error) {
        toast(error.detail || "Коллега по коду временно недоступен", "error");
      }
    });
  }

  async function sendMessage() {
    const input = document.getElementById("chat-input");
    const content = input.value.trim();
    if ((!content && !selectedImageFile) || !currentRoom || !ws || ws.readyState !== WebSocket.OPEN) return;

    const sendBtn = document.getElementById("send-btn");
    sendBtn.disabled = true;
    try {
      let imageId = null;
      if (selectedImageFile) {
        const uploaded = await API.uploadChatImage(currentRoom.id, selectedImageFile);
        imageId = uploaded.media_id;
      }
      const clientId = crypto.randomUUID();
      const payload = { type: "message.create", client_id: clientId, content, image_id: imageId };
      pendingMessages.set(clientId, { roomId: currentRoom.id, payload });
      ws.send(JSON.stringify(payload));
      input.value = "";
      autoResize(input);
      clearSelectedImage();
    } catch (e) {
      toast(e.detail || "Не удалось отправить изображение", "error");
    } finally {
      sendBtn.disabled = false;
    }
  }

  function handleKey(event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  }

  function autoResize(el) {
    el.rows = Math.min(6, Math.max(1, el.value.split("\n").length));
  }

  function clearSelectedImage() {
    selectedImageFile = null;
    if (selectedImageUrl) {
      URL.revokeObjectURL(selectedImageUrl);
      selectedImageUrl = null;
    }
    const input = document.getElementById("chat-image-input");
    const preview = document.getElementById("image-preview");
    if (input) input.value = "";
    if (preview) preview.classList.remove("show");
  }

  function handleImageSelection(file) {
    if (!file) return;
    const allowed = ["image/png", "image/jpeg", "image/webp"];
    if (!allowed.includes(file.type)) {
      toast("Поддерживаются только JPG, PNG и WEBP", "error");
      clearSelectedImage();
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      toast("Изображение должно быть не больше 10 МБ", "error");
      clearSelectedImage();
      return;
    }

    clearSelectedImage();
    selectedImageFile = file;
    selectedImageUrl = URL.createObjectURL(file);
    document.getElementById("image-preview-img").src = selectedImageUrl;
    document.getElementById("image-preview-name").textContent = file.name;
    document.getElementById("image-preview").classList.add("show");
  }

  function showNewRoom() {
    closeChatActions();
    roomModalMode = "create";
    document.getElementById("room-modal-title").textContent = "Создать комнату";
    document.getElementById("room-submit-btn").textContent = "Создать";
    document.getElementById("room-name-group").hidden = false;
    document.getElementById("room-name-note").textContent = "Оставь пустым для личного чата";
    document.getElementById("room-members-input").value = "";
    document.getElementById("room-members-note").textContent = "Укажи username через запятую, чтобы сразу создать общий чат";
    document.getElementById("room-members-input").closest(".form-group").hidden = false;
    previousModalFocus = document.activeElement;
    document.getElementById("new-room-modal").classList.add("show");
    requestAnimationFrame(() => document.getElementById("room-name-input").focus());
  }

  function showRenameRoom() {
    if (!currentRoom) return;
    closeChatActions();
    roomModalMode = "rename";
    document.getElementById("room-modal-title").textContent = "Переименовать чат";
    document.getElementById("room-submit-btn").textContent = "Сохранить";
    document.getElementById("room-name-group").hidden = false;
    document.getElementById("room-name-note").textContent = "Название будет видно всем участникам";
    document.getElementById("room-name-input").value = currentRoom.name || "";
    document.getElementById("room-members-input").closest(".form-group").hidden = true;
    previousModalFocus = document.activeElement;
    document.getElementById("new-room-modal").classList.add("show");
    requestAnimationFrame(() => document.getElementById("room-name-input").focus());
  }

  function showAddMembers() {
    if (!currentRoom) return;
    closeChatActions();
    roomModalMode = "add";
    document.getElementById("room-modal-title").textContent = "Добавить участников";
    document.getElementById("room-submit-btn").textContent = "Добавить";
    document.getElementById("room-name-group").hidden = true;
    document.getElementById("room-members-input").closest(".form-group").hidden = false;
    document.getElementById("room-members-note").textContent = "Укажи username через запятую, чтобы добавить людей в эту комнату";
    previousModalFocus = document.activeElement;
    document.getElementById("new-room-modal").classList.add("show");
    requestAnimationFrame(() => document.getElementById("room-members-input").focus());
  }

  function hideNewRoom() {
    document.getElementById("new-room-modal").classList.remove("show");
    document.getElementById("room-name-input").value = "";
    document.getElementById("room-members-input").value = "";
    document.getElementById("room-members-input").closest(".form-group").hidden = false;
    previousModalFocus?.focus();
    previousModalFocus = null;
  }

  function parseUsernames(raw) {
    return raw
      .split(",")
      .map((value) => value.trim().replace(/^@+/, "").toLowerCase())
      .filter(Boolean);
  }

  async function createRoom() {
    const name = document.getElementById("room-name-input").value.trim();
    const memberUsernames = parseUsernames(document.getElementById("room-members-input").value);

    if (!name && memberUsernames.length === 0) {
      toast("Укажи название или хотя бы одного участника", "error");
      return;
    }

    try {
      const room = await API.createRoom({ name, member_usernames: memberUsernames });
      rooms.unshift(room);
      renderRooms();
      hideNewRoom();
      toast("Комната создана", "success");
      openRoom(room.id);
    } catch (e) {
      toast(e.detail || "Ошибка создания комнаты", "error");
    }
  }

  async function addMembersToCurrentRoom() {
    if (!currentRoom) return;
    const usernames = parseUsernames(document.getElementById("room-members-input").value);
    if (!usernames.length) {
      toast("Укажи хотя бы один username", "error");
      return;
    }

    try {
      const room = await API.addRoomMembers(currentRoom.id, usernames);
      rooms = rooms.map((item) => item.id === room.id ? room : item);
      currentRoom = room;
      renderRooms();
      hideNewRoom();
      toast("Участники добавлены", "success");
      await openRoom(room.id);
    } catch (e) {
      toast(e.detail || "Не удалось добавить участников", "error");
    }
  }

  async function renameCurrentRoom() {
    if (!currentRoom) return;
    const name = document.getElementById("room-name-input").value.trim();
    if (!name) {
      toast("Укажи название чата", "error");
      return;
    }

    try {
      const room = await API.updateRoom(currentRoom.id, { name });
      rooms = rooms.map((item) => item.id === room.id ? room : item);
      currentRoom = room;
      renderRooms();
      document.getElementById("chat-room-name").textContent = room.name || `Комната ${room.id}`;
      hideNewRoom();
      toast("Название обновлено", "success");
    } catch (e) {
      toast(e.detail || "Не удалось переименовать чат", "error");
    }
  }

  async function submitRoomModal() {
    const button = document.getElementById("room-submit-btn");
    button.disabled = true;
    try {
      if (roomModalMode === "rename") await renameCurrentRoom();
      else if (roomModalMode === "add") await addMembersToCurrentRoom();
      else await createRoom();
    } finally {
      button.disabled = false;
    }
  }


  function handleRoomsClick(event) {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    if (button.dataset.action === "open-room") openRoom(Number(button.dataset.roomId));
    if (button.dataset.action === "load-rooms") loadMoreRooms();
  }

  function handleMessagesClick(event) {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const messageId = Number(button.dataset.messageId);
    if (button.dataset.action === "delete-message-me") deleteMessageForMe(messageId);
    if (button.dataset.action === "delete-message-all") deleteMessageForAll(messageId);
    if (button.dataset.action === "load-messages") loadOlderMessages();
  }

  function handleDocumentKeydown(event) {
    const roomModal = document.getElementById("new-room-modal");
    const lightbox = document.getElementById("image-lightbox");
    if (event.key === "Escape") {
      closeImageLightbox({ target: lightbox });
      closeChatActions();
      closeMessageActions();
      closeProjectContext();
      if (roomModal.classList.contains("show")) hideNewRoom();
    }
    if (event.key !== "Tab") return;
    if (roomModal.classList.contains("show")) trapDialogFocus(roomModal, event);
    if (lightbox.classList.contains("show")) trapDialogFocus(lightbox, event);
  }

  function runChatAction(action, event) {
    const actions = {
      "new-room": showNewRoom,
      "toggle-actions": () => toggleChatActions(event),
      "toggle-project-context": toggleProjectContext,
      "close-project-context": closeProjectContext,
      "summarize-room": summarizeRoom,
      "find-tasks": findTasks,
      "save-task-suggestions": saveTaskSuggestions,
      "ask-code-colleague": askCodeColleague,
      "rename-room": showRenameRoom,
      "add-members": showAddMembers,
      "leave-room": leaveCurrentRoom,
      "select-image": () => document.getElementById("chat-image-input").click(),
      "clear-image": clearSelectedImage,
      "send-message": sendMessage,
      "close-room-modal": hideNewRoom,
      "submit-room-modal": submitRoomModal,
    };
    actions[action]?.();
  }

  function handleDocumentClick(event) {
    const actionButton = event.target.closest("[data-chat-action]");
    runChatAction(actionButton?.dataset.chatAction, event);
    if (!event.target.closest(".msg-actions-menu")) closeMessageActions();

    const actions = document.querySelector(".chat-header-actions");
    const toggle = document.querySelector(".chat-actions-toggle");
    if (!actions || !toggle || !actions.classList.contains("show")) return;
    if (!actions.contains(event.target) && !toggle.contains(event.target)) closeChatActions();
  }

  function cleanupPage() {
    pageLeaving = true;
    roomLoadController?.abort();
    clearInterval(timestampTimer);
    clearTimeout(reconnectTimer);
    clearTimeout(messageLongPressTimer);
    disconnectWS();
    clearSelectedImage();
  }

  async function initPage() {
    me = await API.bootstrapSession();
    if (!me && !requireAuth()) return;
    initNav("chat");
    document.getElementById("chat-image-input").addEventListener("change", (event) => {
      handleImageSelection(event.target.files?.[0]);
    });
    document.getElementById("chat-input").addEventListener("input", (event) => autoResize(event.target));
    document.getElementById("chat-input").addEventListener("keydown", handleKey);
    document.getElementById("image-lightbox").addEventListener("click", closeImageLightbox);
    document.getElementById("rooms-list").addEventListener("click", handleRoomsClick);
    document.getElementById("messages-wrap").addEventListener("click", handleMessagesClick);
    document.getElementById("project-context-panel").addEventListener("change", (event) => {
      const task = event.target.closest("[data-project-task-id]");
      if (task) updateProjectTask(task);
    });
    document.getElementById("code-colleague-prompt").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        askCodeColleague();
      }
    });
    refreshRelativeTimestamps();
    timestampTimer = setInterval(() => refreshRelativeTimestamps(document.getElementById("messages-wrap")), 30_000);
    document.addEventListener("keydown", handleDocumentKeydown);
    document.addEventListener("click", handleDocumentClick);
    await loadRooms();
    window.addEventListener("pagehide", cleanupPage, { once: true });
  }

  initPage();
