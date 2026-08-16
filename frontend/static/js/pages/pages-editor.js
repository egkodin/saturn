let currentSession = null;
let sessionsCache = [];
let saveTimer = null;
let savePromise = Promise.resolve();
let dirty = false;
let isStreaming = false;
let openSessionGeneration = 0;
let currentUser = null;
let teamRooms = [];
let teamRoomId = null;
let teamSocket = null;
let teamReconnectTimer = null;
let teamReconnectAttempt = 0;
let teamPageLeaving = false;

function setHidden(id, hidden) {
  document.getElementById(id).hidden = hidden;
}

function setSaveStatus(message) {
  document.getElementById("save-status").textContent = message;
}

async function loadSessions() {
  try {
    const page = await API.getSessions();
    sessionsCache = page.items;
    const list = document.getElementById("sessions-list");
    if (!sessionsCache.length) {
      list.innerHTML = '<div class="history-empty">Нет сессий. Создай первую.</div>';
      return;
    }
    list.innerHTML = sessionsCache.map((session) => {
      const total = session.human_chars + session.ai_chars;
      const aiPct = total ? Math.round((session.ai_chars / total) * 100) : 0;
      return `
        <article class="session-item ${currentSession?.id === session.id ? "active" : ""}">
          <button type="button" class="session-main" data-action="open-session" data-session-id="${session.id}">
            <div class="session-name">${escHtml(session.title || "Без названия")}</div>
            <div class="session-meta">ИИ ${aiPct}% · ${new Date(session.updated_at).toLocaleDateString("ru-RU")}</div>
          </button>
          <div class="session-actions">
            <button type="button" class="icon-mini-btn" title="Удалить сессию" aria-label="Удалить сессию" data-action="delete-session" data-session-id="${session.id}">×</button>
          </div>
        </article>
      `;
    }).join("");
  } catch (error) {
    toast(error.detail || "Не удалось загрузить сессии", "error");
  }
}

async function createSession(title = "Новая сессия") {
  try {
    await flushSave();
    const session = await API.createSession(title);
    await openSession(session.id);
    toast("Сессия создана", "success");
    return session;
  } catch (error) {
    toast(error.detail || "Ошибка создания сессии", "error");
    return null;
  }
}

function clearEditor() {
  openSessionGeneration += 1;
  currentSession = null;
  dirty = false;
  setHidden("editor-empty", false);
  setHidden("editor-area", true);
  setHidden("publish-btn", true);
  setHidden("contrib-display", true);
  document.getElementById("editor-title").value = "";
  document.getElementById("editor-content").value = "";
  document.getElementById("ai-history").innerHTML = '<div class="history-empty">История диалога появится здесь.</div>';
  document.getElementById("versions-list").innerHTML = '<div class="history-empty">Версии документа будут здесь.</div>';
}

async function deleteSession(sessionId) {
  const approved = await confirmAction({
    title: "Удалить сессию?",
    text: "Будут удалены документ, история диалога и сохранённые версии этой сессии.",
    confirmLabel: "Удалить",
  });
  if (!approved) return;
  try {
    if (currentSession?.id === sessionId) await flushSave();
    await API.deleteSession(sessionId);
    if (currentSession?.id === sessionId) clearEditor();
    await loadSessions();
    toast("Сессия удалена", "success");
  } catch (error) {
    toast(error.detail || "Не удалось удалить сессию", "error");
  }
}

async function openSession(id) {
  const generation = ++openSessionGeneration;
  try {
    if (currentSession?.id !== id) await flushSave();
    const session = await API.getSession(id);
    if (generation !== openSessionGeneration) return;
    currentSession = session;
    dirty = false;
    setHidden("editor-empty", true);
    setHidden("editor-area", false);
    setHidden("publish-btn", false);
    document.getElementById("editor-title").value = currentSession.title || "";
    document.getElementById("editor-content").value = currentSession.content || "";
    updateContrib();
    await Promise.all([loadHistory(), loadVersions(), loadSessions()]);
  } catch (error) {
    if (generation !== openSessionGeneration) return;
    toast(error.detail || "Не удалось открыть сессию", "error");
  }
}

function updateContrib() {
  if (!currentSession) return;
  const total = currentSession.human_chars + currentSession.ai_chars;
  setHidden("contrib-display", !total);
  if (!total) return;
  const humanPct = Math.round((currentSession.human_chars / total) * 100);
  document.getElementById("human-pct").textContent = `${humanPct}%`;
  document.getElementById("ai-pct").textContent = `${100 - humanPct}%`;
}

async function loadHistory() {
  if (!currentSession) return;
  const sessionId = currentSession.id;
  const page = await API.getSessionHistory(sessionId);
  if (currentSession?.id !== sessionId) return;
  const history = page.items;
  const historyEl = document.getElementById("ai-history");
  if (!history.length) {
    historyEl.innerHTML = '<div class="history-empty">История диалога появится здесь.</div>';
    return;
  }
  historyEl.innerHTML = history.map((message) => `
    <div class="ai-msg ${message.role}">
      <div class="ai-msg-label">${message.role === "user" ? "Ты" : "Контент-мейкер"}</div>
      <div class="ai-msg-text">${escHtml(message.content)}</div>
    </div>
  `).join("");
  historyEl.scrollTop = historyEl.scrollHeight;
}

async function loadVersions() {
  if (!currentSession) return;
  const sessionId = currentSession.id;
  const page = await API.getSessionVersions(sessionId);
  if (currentSession?.id !== sessionId) return;
  const versions = page.items;
  const versionsEl = document.getElementById("versions-list");
  if (!versions.length) {
    versionsEl.innerHTML = '<div class="history-empty">Версий пока нет.</div>';
    return;
  }
  versionsEl.innerHTML = versions.map((version, index) => `
    <article class="version-card ${index === 0 ? "active" : ""}">
      <strong>${escHtml(version.summary || version.title || "Версия")}</strong>
      <div class="version-meta">${formatDate(version.created_at)} · ${escHtml(version.source)}</div>
      <p>${escHtml((version.content || "").slice(0, 110) || "Пустой документ")}</p>
      <div class="version-actions">
        <button class="btn-sm" type="button" data-action="preview-version" data-version-id="${version.id}">Посмотреть</button>
        <button class="btn-primary-sm" type="button" data-action="rollback-version" data-version-id="${version.id}">Откатить</button>
      </div>
    </article>
  `).join("");
}

async function previewVersion(versionId) {
  const page = await API.getSessionVersions(currentSession.id);
  const version = page.items.find((item) => item.id === versionId);
  if (!version) return;
  document.getElementById("editor-title").value = version.title || "";
  document.getElementById("editor-content").value = version.content || "";
  dirty = true;
  setSaveStatus("Предпросмотр — измени текст или откати версию");
}

async function rollbackVersion(versionId) {
  if (!currentSession || isStreaming) return;
  await flushSave();
  try {
    currentSession = await API.rollbackSession(currentSession.id, versionId);
    document.getElementById("editor-title").value = currentSession.title || "";
    document.getElementById("editor-content").value = currentSession.content || "";
    dirty = false;
    updateContrib();
    await Promise.all([loadVersions(), loadSessions()]);
    toast("Версия восстановлена", "success");
  } catch (error) {
    toast(error.detail || "Откат не удался", "error");
  }
}

function enqueueSave() {
  if (!currentSession || !dirty || isStreaming) return savePromise;
  dirty = false;
  const sessionId = currentSession.id;
  const snapshot = {
    title: document.getElementById("editor-title").value,
    content: document.getElementById("editor-content").value,
  };
  savePromise = savePromise.catch(() => undefined).then(async () => {
    if (!currentSession || currentSession.id !== sessionId) return;
    setSaveStatus("Сохраняем…");
    try {
      const saved = await API.updateSession(sessionId, {
        ...snapshot,
        base_revision: currentSession.revision,
      });
      if (!currentSession || currentSession.id !== sessionId) return;
      currentSession = saved;
      setSaveStatus(dirty ? "Есть несохранённые изменения" : "Сохранено");
      updateContrib();
      await Promise.all([loadVersions(), loadSessions()]);
    } catch (error) {
      dirty = true;
      if (error.status === 409) {
        setSaveStatus("Конфликт версии — обнови страницу");
        toast("Документ изменён в другой вкладке. Локальный текст сохранён в поле.", "error");
      } else {
        setSaveStatus("Ошибка сохранения");
      }
      throw error;
    }
  });
  return savePromise;
}

function scheduleSave() {
  if (!currentSession || isStreaming) return;
  dirty = true;
  setSaveStatus("Есть несохранённые изменения");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => enqueueSave(), 900);
}

async function flushSave() {
  clearTimeout(saveTimer);
  enqueueSave();
  await savePromise;
}

function setStreaming(active) {
  isStreaming = active;
  ["editor-title", "editor-content", "ai-prompt", "ai-send-btn", "ai-discuss-btn", "publish-btn"].forEach((id) => {
    document.getElementById(id).disabled = active;
  });
  document.querySelectorAll(".quick-btn").forEach((button) => { button.disabled = active; });
}

function quickPrompt(text) {
  document.getElementById("ai-prompt").value = text;
  sendPrompt("rewrite");
}

function ssePayload(rawEvent) {
  const dataLine = rawEvent.split("\n").find((line) => line.startsWith("data:"));
  return dataLine ? JSON.parse(dataLine.slice(5).trim()) : null;
}

async function emitSse(rawEvent, onEvent) {
  const payload = ssePayload(rawEvent);
  if (payload) await onEvent(payload);
}

async function handleSse(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const events = buffer.split("\n\n");
    buffer = events.pop() || "";
    for (const rawEvent of events) {
      await emitSse(rawEvent, onEvent);
    }
    if (done) break;
  }
  if (buffer.trim()) await emitSse(buffer, onEvent);
}

async function sendPrompt(mode = "rewrite") {
  if (!currentSession) {
    toast("Сначала открой сессию", "error");
    return;
  }
  if (isStreaming) return;
  const promptInput = document.getElementById("ai-prompt");
  const prompt = promptInput.value.trim();
  if (!prompt) return;

  try {
    await flushSave();
  } catch {
    toast("Сначала разреши конфликт сохранения", "error");
    return;
  }

  const baseRevision = currentSession.revision;
  const historyEl = document.getElementById("ai-history");
  historyEl.insertAdjacentHTML("beforeend", `
    <div class="ai-msg user">
      <div class="ai-msg-label">Ты</div>
      <div class="ai-msg-text">${escHtml(prompt)}</div>
    </div>
  `);
  promptInput.value = "";

  const streamEl = document.createElement("div");
  streamEl.className = "ai-msg assistant";
  streamEl.innerHTML = '<div class="ai-msg-label">Контент-мейкер</div><div class="ai-msg-text">Думаю…</div>';
  historyEl.appendChild(streamEl);
  historyEl.scrollTop = historyEl.scrollHeight;
  const streamText = streamEl.querySelector(".ai-msg-text");
  let proposal = "";
  let applied = false;
  let completed = false;
  setStreaming(true);

  try {
    const response = await API.promptAI(currentSession.id, prompt, baseRevision, mode);
    if (!response?.ok) {
      const payload = await response.json().catch(() => null);
      throw { detail: payload?.error?.message || "ИИ временно недоступен", status: response?.status };
    }
    await handleSse(response, async (event) => {
      if (event.type === "delta") {
        proposal += event.delta || "";
        streamText.textContent = proposal;
      } else if (event.type === "done") {
        completed = true;
        if (event.applied !== false) {
          currentSession = await API.getSession(currentSession.id);
          document.getElementById("editor-title").value = currentSession.title || "";
          document.getElementById("editor-content").value = currentSession.content || "";
          applied = true;
          dirty = false;
          updateContrib();
          await Promise.all([loadHistory(), loadVersions(), loadSessions()]);
        } else {
          await loadHistory();
        }
      } else if (event.type === "conflict") {
        streamText.textContent = proposal || "Предложение не получено";
        toast("Предложение не применено: документ успел измениться.", "error");
      } else if (event.type === "error") {
        streamText.textContent = proposal || event.message || "ИИ временно недоступен";
        toast(event.message || "Предложение не применено", "error");
      }
    });
    if (!completed && !applied && proposal) {
      streamText.textContent = proposal;
      streamEl.classList.add("proposal-only");
    }
  } catch (error) {
    streamText.textContent = proposal || error.detail || "Ошибка соединения с ИИ";
    toast(error.detail || "Ошибка соединения с ИИ", "error");
  } finally {
    setStreaming(false);
  }
}

async function publishToFeed() {
  if (!currentSession || isStreaming) return;
  try {
    await flushSave();
  } catch {
    toast("Документ не сохранён", "error");
    return;
  }
  const title = document.getElementById("editor-title").value.trim();
  const content = document.getElementById("editor-content").value.trim();
  if (!content) {
    toast("Документ пуст", "error");
    return;
  }
  const total = currentSession.human_chars + currentSession.ai_chars;
  const humanPct = total ? Math.round((currentSession.human_chars / total) * 100) : 100;
  try {
    await API.createPost({
      title: title || "Без названия",
      content,
      ai_assisted: currentSession.ai_chars > 0,
      human_contribution: humanPct,
      ai_contribution: 100 - humanPct,
    });
    toast("Пост опубликован", "success");
  } catch (error) {
    toast(error.detail || "Не удалось опубликовать", "error");
  }
}

function switchWorkspaceTab(name) {
  const showTeam = name === "team";
  setHidden("editor-ai-panel", showTeam);
  setHidden("editor-team-panel", !showTeam);
  document.querySelectorAll("[data-workspace-tab]").forEach((button) => {
    const active = button.dataset.workspaceTab === name;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
  if (showTeam && !teamRooms.length) loadTeamRooms();
}

async function startEditor(action) {
  const titles = {
    write: "Новый текст",
    draft: "Черновик",
    discuss: "Обсуждение идеи",
  };
  const session = await createSession(titles[action] || "Новая сессия");
  if (!session) return;
  if (action === "discuss") {
    switchWorkspaceTab("ai");
    const prompt = document.getElementById("ai-prompt");
    prompt.value = "Помоги разобрать идею. Задай уточняющие вопросы и не переписывай документ.";
    prompt.focus();
    return;
  }
  const editor = document.getElementById("editor-content");
  editor.placeholder = action === "draft" ? "Вставь черновик, который нужно доработать…" : "Начни писать…";
  editor.focus();
}

function setTeamStatus(message, status = "") {
  const label = document.getElementById("team-chat-status");
  label.textContent = message;
  label.dataset.status = status;
}

async function loadTeamRooms() {
  try {
    const page = await API.getRooms();
    teamRooms = page.items || [];
    const select = document.getElementById("editor-room-select");
    select.innerHTML = '<option value="">Выбери комнату</option>' + teamRooms.map((room) => `
      <option value="${room.id}">${escHtml(room.name || `Комната ${room.id}`)}</option>
    `).join("");
    if (!teamRooms.length) setTeamStatus("Сначала создай комнату в чате");
  } catch (error) {
    setTeamStatus("Не удалось загрузить комнаты", "offline");
  }
}

function renderTeamMessages(messages) {
  const container = document.getElementById("team-messages");
  if (!messages.length) {
    container.innerHTML = '<div class="history-empty">Сообщений пока нет. Начни обсуждение текста.</div>';
    return;
  }
  container.innerHTML = "";
  messages.forEach(appendTeamMessage);
  container.scrollTop = container.scrollHeight;
}

function appendTeamMessage(message) {
  const container = document.getElementById("team-messages");
  if (!message?.id || container.querySelector(`[data-team-message-id="${message.id}"]`)) return;
  const own = message.sender?.id === currentUser?.id;
  const item = document.createElement("article");
  item.className = `team-message ${own ? "own" : ""}`;
  item.dataset.teamMessageId = message.id;
  item.innerHTML = `
    <div class="team-message-head"><span>${own ? "Ты" : escHtml(message.sender?.display_name || message.sender?.username || "Участник")}</span><span>${formatDate(message.created_at)}</span></div>
    <div class="team-message-text">${message.deleted_for_all ? "Сообщение удалено" : escHtml(message.content || (message.image_url ? "Изображение — открой полный чат" : ""))}</div>
  `;
  container.appendChild(item);
}

function disconnectTeamChat() {
  clearTimeout(teamReconnectTimer);
  const socket = teamSocket;
  teamSocket = null;
  if (socket) socket.close();
}

function scheduleTeamReconnect(roomId) {
  clearTimeout(teamReconnectTimer);
  const delay = Math.min(15_000, 600 * (2 ** teamReconnectAttempt));
  teamReconnectAttempt += 1;
  teamReconnectTimer = setTimeout(() => {
    if (!teamPageLeaving && teamRoomId === roomId) connectTeamChat(roomId);
  }, delay);
}

function connectTeamChat(roomId) {
  disconnectTeamChat();
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${protocol}://${location.host}/api/chat/ws/${roomId}`);
  teamSocket = socket;
  setTeamStatus("Подключение…");
  socket.onopen = () => {
    if (teamSocket !== socket) return;
    teamReconnectAttempt = 0;
    setTeamStatus("Команда на связи", "online");
    document.getElementById("team-message-input").disabled = false;
    document.getElementById("team-message-send").disabled = false;
  };
  socket.onmessage = (event) => {
    let payload;
    try {
      payload = JSON.parse(event.data);
    } catch {
      return;
    }
    if (payload.type === "message.created") {
      appendTeamMessage(payload.message);
      const container = document.getElementById("team-messages");
      container.scrollTop = container.scrollHeight;
    }
    if (payload.type === "message.deleted") {
      const text = document.querySelector(`[data-team-message-id="${payload.message_id}"] .team-message-text`);
      if (text) text.textContent = "Сообщение удалено";
    }
  };
  socket.onclose = () => {
    if (teamSocket !== socket) return;
    teamSocket = null;
    document.getElementById("team-message-input").disabled = true;
    document.getElementById("team-message-send").disabled = true;
    setTeamStatus("Связь потеряна, переподключаемся…", "offline");
    if (!teamPageLeaving && teamRoomId === roomId) scheduleTeamReconnect(roomId);
  };
  socket.onerror = () => setTeamStatus("Ошибка соединения", "offline");
}

async function openTeamRoom(roomId) {
  teamRoomId = roomId || null;
  disconnectTeamChat();
  document.getElementById("team-message-input").disabled = true;
  document.getElementById("team-message-send").disabled = true;
  if (!teamRoomId) {
    setTeamStatus("Чат не выбран");
    renderTeamMessages([]);
    return;
  }
  const selectedRoomId = teamRoomId;
  setTeamStatus("Загружаем переписку…");
  try {
    const page = await API.getMessages(selectedRoomId);
    if (teamRoomId !== selectedRoomId) return;
    renderTeamMessages(page.items || []);
    connectTeamChat(selectedRoomId);
  } catch (error) {
    setTeamStatus("Не удалось открыть комнату", "offline");
    toast(error.detail || "Не удалось открыть командный чат", "error");
  }
}

async function sendTeamMessage() {
  const input = document.getElementById("team-message-input");
  const content = input.value.trim();
  if (!content || !teamRoomId || !teamSocket || teamSocket.readyState !== WebSocket.OPEN) return;
  const button = document.getElementById("team-message-send");
  button.disabled = true;
  try {
    teamSocket.send(JSON.stringify({
      type: "message.create",
      client_id: crypto.randomUUID(),
      content,
      image_id: null,
    }));
    input.value = "";
  } finally {
    button.disabled = false;
  }
}

document.getElementById("sessions-list").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const sessionId = Number(button.dataset.sessionId);
  if (button.dataset.action === "open-session") openSession(sessionId);
  if (button.dataset.action === "delete-session") deleteSession(sessionId);
});
document.getElementById("versions-list").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const versionId = Number(button.dataset.versionId);
  if (button.dataset.action === "preview-version") previewVersion(versionId);
  if (button.dataset.action === "rollback-version") rollbackVersion(versionId);
});
document.getElementById("new-session-btn").addEventListener("click", () => createSession());
document.getElementById("editor-title").addEventListener("input", scheduleSave);
document.getElementById("publish-btn").addEventListener("click", publishToFeed);
document.getElementById("editor-content").addEventListener("input", scheduleSave);
document.querySelector(".ai-quick-btns").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-prompt]");
  if (button) quickPrompt(button.dataset.prompt);
});
document.getElementById("ai-prompt").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    sendPrompt("rewrite");
  }
});
document.getElementById("ai-send-btn").addEventListener("click", () => sendPrompt("rewrite"));
document.getElementById("ai-discuss-btn").addEventListener("click", () => sendPrompt("discuss"));
document.querySelector(".workspace-tabs").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-workspace-tab]");
  if (tab) switchWorkspaceTab(tab.dataset.workspaceTab);
});
document.getElementById("editor-empty").addEventListener("click", (event) => {
  const start = event.target.closest("[data-editor-start]");
  if (start) startEditor(start.dataset.editorStart);
});
document.getElementById("editor-room-select").addEventListener("change", (event) => {
  openTeamRoom(Number(event.target.value) || null);
});
document.getElementById("team-message-send").addEventListener("click", sendTeamMessage);
document.getElementById("team-message-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    sendTeamMessage();
  }
});
window.addEventListener("pagehide", () => {
  clearTimeout(saveTimer);
  teamPageLeaving = true;
  disconnectTeamChat();
  if (dirty && currentSession) enqueueSave();
}, { once: true });

async function initPage() {
  currentUser = await API.bootstrapSession();
  if (!currentUser && !requireAuth()) return;
  initNav("editor");
  clearEditor();
  await loadSessions();
}

initPage();
