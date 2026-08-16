let nextCursor = null;
  let initialFeedLoad = true;
  const LIMIT = 20;
  let user = null;
  let selectedPostImageFile = null;
  let selectedPostImageUrl = null;
  let searchController = null;
  let feedLoading = false;
  let previousLightboxFocus = null;
  const POST_IMAGE_MAX_SOURCE_BYTES = 40 * 1024 * 1024;
  const POST_IMAGE_MAX_UPLOAD_BYTES = 850 * 1024;
  const POST_IMAGE_MAX_EDGE = 1600;

  function renderCurrentUser() {
    const sidebar = document.getElementById("user-sidebar");
    if (!user) {
      sidebar.innerHTML = "";
      document.getElementById("compose-box").hidden = true;
      return;
    }
    document.getElementById("compose-box").hidden = false;
    sidebar.innerHTML = `
      <div class="sidebar-card">
        <div class="sidebar-title">Профиль</div>
        <div class="sidebar-user-row">
          <div class="post-avatar">${avatarMarkup(user)}</div>
          <div>
            <div class="sidebar-user-name">${escHtml(user.display_name || user.username)}</div>
            <a class="mini-link" href="/profile?u=${encodeURIComponent(user.username)}">@${escHtml(user.username)}</a>
          </div>
        </div>
        ${accountBadge(user.account_type)}
        <div class="sidebar-stats">
          <div class="stat-row"><span class="stat-key">Репутация</span><span class="stat-val">${user.reputation}</span></div>
        </div>
      </div>
    `;
  }

  function updateCount() {
    const v = document.getElementById("post-content").value.length;
    document.getElementById("char-count").textContent = `${v} / 4000`;
  }

  async function submitPost() {
    const content = document.getElementById("post-content").value.trim();
    if (!content) { toast("Напиши что-нибудь", "error"); return; }
    const submitButton = document.getElementById("post-submit");
    submitButton.disabled = true;
    try {
      let imageId = null;
      if (selectedPostImageFile) {
        const uploaded = await API.uploadPostImage(selectedPostImageFile);
        imageId = uploaded.media_id;
      }
      const post = await API.createPost({
        title: "",
        content,
        image_id: imageId,
        ai_assisted: false,
        human_contribution: 100,
        ai_contribution: 0,
      });
      document.getElementById("post-content").value = "";
      clearSelectedPostImage();
      updateCount();
      prependPost(post);
      toast("Опубликовано", "success");
    } catch (e) {
      toast(e.detail || "Ошибка публикации", "error");
    } finally {
      submitButton.disabled = false;
    }
  }

  function createPostEl(post) {
    const div = document.createElement("article");
    div.className = "post-card";
    div.dataset.id = post.id;
    div.dataset.authorId = post.author.id;
    div.dataset.commentsCount = post.comments_count || 0;
    const isOwn = user && user.id === post.author.id;
    const canModerate = user?.is_admin || isOwn;
    const postImageUrl = safeImageSrc(post.image_url);
    div.innerHTML = `
      <div class="post-header">
        <div class="post-author-block">
          <div class="post-avatar">${avatarMarkup(post.author)}</div>
          <div class="post-meta">
            <div class="post-author-row">
              <a class="post-author-link" href="/profile?u=${encodeURIComponent(post.author.username)}">${escHtml(post.author.display_name || post.author.username)}</a>
              ${accountBadge(post.author.account_type)}
            </div>
            <div class="post-time">${formatDate(post.created_at)}</div>
          </div>
        </div>
        <div class="post-head-actions">
          <div class="post-contribution">${contributionBadge(post, { micro: true })}</div>
          ${canModerate ? `<button class="post-action post-action-corner" type="button" data-action="delete-post">Удалить</button>` : ""}
        </div>
      </div>
      ${post.title ? `<h2 class="post-title"><a href="/post?id=${post.id}">${escHtml(post.title)}</a></h2>` : ""}
      <div class="post-content">${escHtml(post.content)}</div>
      ${postImageUrl ? `<img class="post-image" src="${escHtml(postImageUrl)}" alt="Изображение поста" loading="lazy">` : ""}
      <div class="post-footer">
        <div class="post-actions-left">
          <button class="post-action ${post.liked_by_me ? "liked" : ""}" type="button" data-action="toggle-like" aria-pressed="${String(Boolean(post.liked_by_me))}">
            <span class="post-action-symbol like-symbol">${post.liked_by_me ? "♥" : "♡"}</span><span>Нравится</span><span class="like-count post-action-count">${post.likes}</span>
          </button>
          <a class="post-action" href="/post?id=${post.id}">
            <span class="post-action-symbol">◎</span><span>Комментарии</span><span class="post-action-count">${post.comments_count || 0}</span>
          </a>
        </div>
      </div>
    `;
    const image = div.querySelector(".post-image");
    if (image) {
      image.addEventListener("click", () => openPostImageLightbox(postImageUrl));
    }
    return div;
  }

  function openPostImageLightbox(imageUrl) {
    const safeUrl = safeImageSrc(imageUrl);
    if (!safeUrl) return;
    const lightbox = document.getElementById("post-image-lightbox");
    const image = document.getElementById("post-image-lightbox-img");
    image.src = safeUrl;
    previousLightboxFocus = document.activeElement;
    lightbox.classList.add("show");
    document.body.classList.add("modal-open");
    lightbox.querySelector("button").focus();
  }

  function closePostImageLightbox(event) {
    if (event && event.target.id !== "post-image-lightbox" && !event.target.classList.contains("post-image-lightbox-close")) {
      return;
    }
    const lightbox = document.getElementById("post-image-lightbox");
    const image = document.getElementById("post-image-lightbox-img");
    lightbox.classList.remove("show");
    image.src = "";
    document.body.classList.remove("modal-open");
    previousLightboxFocus?.focus();
    previousLightboxFocus = null;
  }

  function clearSelectedPostImage() {
    selectedPostImageFile = null;
    if (selectedPostImageUrl) {
      URL.revokeObjectURL(selectedPostImageUrl);
      selectedPostImageUrl = null;
    }
    const input = document.getElementById("post-image-input");
    const preview = document.getElementById("post-image-preview");
    if (input) input.value = "";
    if (preview) preview.classList.remove("show");
  }

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes)) return "";
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} КБ`;
    return `${(bytes / 1024 / 1024).toFixed(1)} МБ`;
  }

  function loadImageForCompression(file) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const image = new Image();
      image.onload = () => {
        URL.revokeObjectURL(url);
        resolve(image);
      };
      image.onerror = () => {
        URL.revokeObjectURL(url);
        reject(new Error("Не удалось прочитать изображение"));
      };
      image.src = url;
    });
  }

  function canvasToBlob(canvas, type, quality) {
    return new Promise((resolve) => {
      canvas.toBlob((blob) => resolve(blob), type, quality);
    });
  }

  async function compressPostImage(file) {
    const image = await loadImageForCompression(file);
    const scale = Math.min(1, POST_IMAGE_MAX_EDGE / Math.max(image.naturalWidth, image.naturalHeight));
    const width = Math.max(1, Math.round(image.naturalWidth * scale));
    const height = Math.max(1, Math.round(image.naturalHeight * scale));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) throw new Error("Браузер не смог подготовить изображение");
    ctx.fillStyle = "#0b0e14";
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(image, 0, 0, width, height);

    let bestBlob = null;
    for (const quality of [0.82, 0.74, 0.66, 0.58, 0.5, 0.42]) {
      const blob = await canvasToBlob(canvas, "image/webp", quality);
      if (!blob) continue;
      bestBlob = blob;
      if (blob.size <= POST_IMAGE_MAX_UPLOAD_BYTES) break;
    }
    if (!bestBlob || bestBlob.size > POST_IMAGE_MAX_UPLOAD_BYTES) {
      throw new Error("Изображение слишком большое даже после сжатия. Попробуй выбрать другое фото.");
    }
    const baseName = file.name.replace(/\.[^.]+$/, "") || "post-image";
    return new File([bestBlob], `${baseName}.webp`, { type: "image/webp" });
  }

  async function handlePostImageSelection(file) {
    if (!file) return;
    const allowed = ["image/png", "image/jpeg", "image/webp"];
    if (!allowed.includes(file.type)) {
      toast("Поддерживаются только JPG, PNG и WEBP", "error");
      clearSelectedPostImage();
      return;
    }
    if (file.size > POST_IMAGE_MAX_SOURCE_BYTES) {
      toast("Исходное изображение должно быть не больше 40 МБ", "error");
      clearSelectedPostImage();
      return;
    }

    clearSelectedPostImage();
    const previewName = document.getElementById("post-image-preview-name");
    const preview = document.getElementById("post-image-preview");
    previewName.textContent = "Сжимаем изображение...";
    preview.classList.add("show");
    try {
      selectedPostImageFile = await compressPostImage(file);
      selectedPostImageUrl = URL.createObjectURL(selectedPostImageFile);
      document.getElementById("post-image-preview-img").src = selectedPostImageUrl;
      previewName.textContent = `${selectedPostImageFile.name} · ${formatBytes(selectedPostImageFile.size)}`;
      toast("Изображение сжато для публикации", "success");
    } catch (error) {
      toast(error.message || "Не удалось сжать изображение", "error");
      clearSelectedPostImage();
    }
  }

  function prependPost(post) {
    const list = document.getElementById("feed-list");
    const el = createPostEl(post);
    if (list.querySelector(".empty")) list.innerHTML = "";
    list.prepend(el);
  }

  async function loadFeed() {
    if (feedLoading) return;
    feedLoading = true;
    const loadMoreButton = document.getElementById("load-more");
    loadMoreButton.disabled = true;
    try {
      const page = await API.getFeed(nextCursor, LIMIT);
      const posts = page.items;
      const list = document.getElementById("feed-list");
      if (initialFeedLoad) list.innerHTML = "";
      if (posts.length === 0 && initialFeedLoad) {
        list.innerHTML = '<div class="empty">Лента пуста. Будь первым.</div>';
        document.getElementById("load-more").hidden = true;
        return;
      }
      posts.forEach((post) => list.appendChild(createPostEl(post)));
      nextCursor = page.next_cursor;
      initialFeedLoad = false;
      document.getElementById("load-more").hidden = !nextCursor;
    } catch (e) {
      toast("Не удалось загрузить ленту", "error");
    } finally {
      feedLoading = false;
      loadMoreButton.disabled = false;
    }
  }

  function loadMore() { loadFeed(); }

  async function toggleLike(postId, btn) {
    if (!API.isLoggedIn()) { window.location.href = "/login?v=20260510-admin"; return; }
    try {
      const liked = !btn.classList.contains("liked");
      btn.disabled = true;
      const result = await API.setLike(postId, liked);
      btn.querySelector(".like-count").textContent = result.likes;
      btn.querySelector(".like-symbol").textContent = result.liked ? "♥" : "♡";
      btn.classList.toggle("liked", result.liked);
      btn.setAttribute("aria-pressed", String(result.liked));
    } catch (e) {
      toast(e.detail || "Не удалось поставить лайк", "error");
    } finally {
      btn.disabled = false;
    }
  }

  async function deletePost(postId) {
    const card = document.querySelector(`[data-id="${postId}"]`);
    const postAuthorId = Number(card?.dataset.authorId || 0);
    const useAdminDelete = Boolean(user?.is_admin);
    let reason = "";
    if (useAdminDelete) {
      reason = await askModerationReason({
        title: "Удалить пост?",
        text: "Причина обязательна: автор получит уведомление с этим текстом.",
        confirmLabel: "Удалить",
      });
      if (!reason) return;
    }
    const approved = await confirmAction({
      title: "Удалить пост?",
      text: useAdminDelete
        ? "Пост будет скрыт из ленты, действие попадёт в журнал модерации."
        : "Публикация исчезнет из ленты и обсуждения. Это действие нельзя отменить.",
      confirmLabel: "Удалить",
    });
    if (!approved) return;
    try {
      if (useAdminDelete) {
        await API.adminDeletePost(postId, reason);
      } else if (user?.id === postAuthorId) {
        await API.deletePost(postId);
      } else {
        toast("Недостаточно прав", "error");
        return;
      }
      card?.remove();
      const list = document.getElementById("feed-list");
      if (!list.querySelector(".post-card")) {
        list.innerHTML = '<div class="empty">Лента пуста. Будь первым.</div>';
      }
      toast("Пост удалён", "success");
    } catch (e) {
      toast(e.detail || "Ошибка удаления", "error");
    }
  }

  async function performSearch() {
    const query = document.getElementById("search-query").value.trim();
    const results = document.getElementById("search-results");
    if (!query) {
      clearSearch();
      return;
    }
    try {
      searchController?.abort();
      searchController = new AbortController();
      const data = await API.search(query, 5, searchController.signal);
      results.hidden = false;
      const userItems = data.users.map((item) => `
        <a class="search-pill" href="/profile?u=${encodeURIComponent(item.username)}">
          <div>
            <strong>${escHtml(item.display_name || item.username)}</strong>
            <small>@${escHtml(item.username)}</small>
          </div>
          ${accountBadge(item.account_type)}
        </a>
      `);
      const postItems = data.posts.map((item) => `
        <a class="search-pill" href="/post?id=${item.id}">
          <div>
            <strong>${escHtml(item.title || "Без названия")}</strong>
            <small>${escHtml((item.content || "").slice(0, 90))}</small>
          </div>
          <span class="search-hint">${item.likes} лайков</span>
        </a>
      `);
      results.innerHTML = [...userItems, ...postItems].join("") || '<div class="panel-empty">Ничего не найдено</div>';
    } catch (e) {
      if (e?.name === "AbortError") return;
      toast("Поиск недоступен", "error");
    }
  }

  function clearSearch() {
    document.getElementById("search-query").value = "";
    const results = document.getElementById("search-results");
    searchController?.abort();
    results.hidden = true;
    results.innerHTML = "";
  }

  document.getElementById("search-query").addEventListener("keydown", (event) => {
    if (event.key === "Enter") performSearch();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closePostImageLightbox({ target: document.getElementById("post-image-lightbox") });
    if (event.key === "Tab" && document.getElementById("post-image-lightbox").classList.contains("show")) {
      trapDialogFocus(document.getElementById("post-image-lightbox"), event);
    }
  });

  async function initPage() {
    user = await API.bootstrapSession();
    initNav("feed");
    renderCurrentUser();
    document.getElementById("post-image-input")?.addEventListener("change", (event) => {
      handlePostImageSelection(event.target.files?.[0]);
    });
    document.getElementById("post-content").addEventListener("input", updateCount);
    document.getElementById("post-image-remove").addEventListener("click", clearSelectedPostImage);
    document.getElementById("post-image-select").addEventListener("click", () => {
      document.getElementById("post-image-input").click();
    });
    document.getElementById("post-submit").addEventListener("click", submitPost);
    document.getElementById("load-more").addEventListener("click", loadMore);
    document.getElementById("post-image-lightbox").addEventListener("click", closePostImageLightbox);
    document.getElementById("feed-list").addEventListener("click", (event) => {
      const button = event.target.closest("button[data-action]");
      const card = button?.closest(".post-card");
      if (!button || !card) return;
      const postId = Number(card.dataset.id);
      if (button.dataset.action === "toggle-like") toggleLike(postId, button);
      if (button.dataset.action === "delete-post") deletePost(postId);
    });
    window.addEventListener("pagehide", () => {
      searchController?.abort();
      clearSelectedPostImage();
    }, { once: true });
    await loadFeed();
  }

  initPage();
