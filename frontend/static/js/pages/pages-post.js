let currentUser = null;
  let currentPost = null;
  let commentsCursor = null;
  let comments = [];
  let commentsLoading = false;
  let previousLightboxFocus = null;

  function getPostId() {
    const id = Number(new URLSearchParams(window.location.search).get("id"));
    return Number.isFinite(id) && id > 0 ? id : null;
  }

  function renderPost(post) {
    document.title = `${post.title || "Пост"} — Saturn`;
    const isOwnPost = currentUser && currentUser.id === post.author.id;
    const canDeletePost = Boolean(currentUser?.is_admin || isOwnPost);
    const shell = document.getElementById("post-shell");
    const postImageUrl = safeImageSrc(post.image_url);
    shell.innerHTML = `
      <div class="post-stack">
        <div class="post-header">
          <div class="post-author">
            <div class="post-avatar">${avatarMarkup(post.author)}</div>
            <div class="post-author-meta">
              <div class="post-author-name">
                <a href="/profile?u=${encodeURIComponent(post.author.username)}">${escHtml(post.author.display_name || post.author.username)}</a>
                ${accountBadge(post.author.account_type)}
              </div>
              <div class="post-time">${formatDate(post.created_at)}</div>
            </div>
          </div>
          <div class="post-actions">
            <div class="post-contribution">${contributionBadge(post, { micro: true })}</div>
            ${canDeletePost ? '<button class="btn-sm" type="button" data-action="delete-post">Удалить</button>' : ""}
            <a class="btn-sm" href="/feed">К ленте</a>
          </div>
        </div>
        ${post.title ? `<h1 class="post-title">${escHtml(post.title)}</h1>` : ""}
        <div class="post-content">${escHtml(post.content)}</div>
        ${postImageUrl ? `<img class="post-image" src="${escHtml(postImageUrl)}" alt="Изображение поста" loading="lazy">` : ""}
        <div class="post-toolbar">
          <div class="post-toolbar-actions">
            <button class="post-like ${post.liked_by_me ? "liked" : ""}" id="like-btn" type="button" data-action="toggle-like" aria-pressed="${String(Boolean(post.liked_by_me))}">
              <span class="post-action-symbol like-symbol" id="like-symbol">${post.liked_by_me ? "♥" : "♡"}</span><span>Нравится</span><span class="post-action-count" id="like-count">${post.likes}</span>
            </button>
            <a class="post-comment-link" href="#comments-list">
              <span class="post-action-symbol">◎</span><span>Комментарии</span><span class="post-action-count">${post.comments_count || 0}</span>
            </a>
          </div>
        </div>
      </div>
    `;
    const image = shell.querySelector(".post-image");
    if (image) {
      image.addEventListener("click", () => openPostImageLightbox(postImageUrl));
    }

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

  function renderCommentForm() {
    const wrap = document.getElementById("comment-form-wrap");
    if (!currentUser) {
      wrap.innerHTML = `
        <div class="comment-form">
          <div class="comment-login-note">Чтобы участвовать в обсуждении, войди в аккаунт.</div>
          <a class="btn-primary-sm comment-login-link" href="/login?v=20260510-admin">Войти</a>
        </div>
      `;
      return;
    }

    wrap.innerHTML = `
      <div class="comment-form">
        <textarea id="comment-input" rows="4" maxlength="1000" placeholder="Напиши комментарий к публикации"></textarea>
        <div class="comment-submit-row">
          <button class="btn-primary-sm" type="button" data-action="submit-comment">Отправить комментарий</button>
        </div>
      </div>
    `;
  }

  function renderComments(comments) {
    const list = document.getElementById("comments-list");
    if (!comments.length) {
      list.innerHTML = '<div class="empty">Обсуждение ещё не началось. Ты можешь оставить первый комментарий.</div>';
      return;
    }
    list.innerHTML = comments.map((comment) => `
      <article class="comment-card" data-comment-id="${comment.id}">
        <div class="comment-head">
          <div class="comment-author">
            <div class="comment-avatar">${avatarMarkup(comment.author)}</div>
            <div>
              <strong><a href="/profile?u=${encodeURIComponent(comment.author.username)}">${escHtml(comment.author.display_name || comment.author.username)}</a></strong>
              <div class="comment-meta">@${escHtml(comment.author.username)}</div>
            </div>
          </div>
          <div class="comment-head-actions">
            <div class="comment-meta">${formatDate(comment.created_at)}</div>
            ${currentUser?.is_admin ? `<button class="btn-sm" type="button" data-action="delete-comment" data-comment-id="${comment.id}">Удалить</button>` : ""}
          </div>
        </div>
        <div class="comment-text">${escHtml(comment.content)}</div>
      </article>
    `).join("") + (commentsCursor ? '<button class="btn-sm comments-more" type="button" data-action="load-comments">Загрузить ещё</button>' : "");
  }

  async function loadComments(reset = false) {
    if (!currentPost || commentsLoading) return;
    commentsLoading = true;
    const loadButton = document.querySelector('[data-action="load-comments"]');
    if (loadButton) loadButton.disabled = true;
    if (reset) {
      comments = [];
      commentsCursor = null;
    }
    try {
      const page = await API.getComments(currentPost.id, commentsCursor, 50);
      comments = comments.concat(page.items);
      commentsCursor = page.next_cursor;
      renderComments(comments);
    } catch (error) {
      toast(error.detail || "Не удалось загрузить комментарии", "error");
    } finally {
      commentsLoading = false;
      if (loadButton?.isConnected) loadButton.disabled = false;
    }
  }

  async function loadPost() {
    const postId = getPostId();
    if (!postId) {
      document.getElementById("post-shell").innerHTML = '<div class="empty">Некорректный идентификатор поста.</div>';
      document.getElementById("comments-list").innerHTML = "";
      document.getElementById("comment-form-wrap").innerHTML = "";
      return;
    }

    try {
      const post = await API.getPost(postId);
      currentPost = post;
      renderPost(post);
      renderCommentForm();
      await loadComments(true);
    } catch (e) {
      document.getElementById("post-shell").innerHTML = `<div class="empty">${escHtml(e.detail || "Не удалось загрузить пост")}</div>`;
      document.getElementById("comments-list").innerHTML = "";
      document.getElementById("comment-form-wrap").innerHTML = "";
    }
  }

  async function submitComment() {
    if (!currentUser || !currentPost) {
      window.location.href = "/login?v=20260510-admin";
      return;
    }

    const input = document.getElementById("comment-input");
    const button = document.querySelector('[data-action="submit-comment"]');
    const content = input.value.trim();
    if (!content) {
      toast("Напиши комментарий", "error");
      return;
    }

    button.disabled = true;
    try {
      await API.addComment(currentPost.id, content);
      input.value = "";
      toast("Комментарий опубликован", "success");
      await loadComments(true);
    } catch (e) {
      toast(e.detail || "Не удалось отправить комментарий", "error");
    } finally {
      button.disabled = false;
    }
  }

  async function toggleLike() {
    if (!currentUser || !currentPost) {
      window.location.href = "/login?v=20260510-admin";
      return;
    }

    try {
      const button = document.getElementById("like-btn");
      button.disabled = true;
      const result = await API.setLike(currentPost.id, !currentPost.liked_by_me);
      const liked = result.liked;
      currentPost.likes = result.likes;
      currentPost.liked_by_me = liked;
      document.getElementById("like-btn").classList.toggle("liked", liked);
      document.getElementById("like-btn").setAttribute("aria-pressed", String(liked));
      document.getElementById("like-symbol").textContent = liked ? "♥" : "♡";
      document.getElementById("like-count").textContent = result.likes;
    } catch (e) {
      toast(e.detail || "Не удалось поставить лайк", "error");
    } finally {
      document.getElementById("like-btn").disabled = false;
    }
  }

  async function deleteCurrentPost() {
    if (!currentUser || !currentPost) {
      window.location.href = "/login?v=20260510-admin";
      return;
    }
    if (!currentUser.is_admin && currentUser.id !== currentPost.author.id) {
      toast("Можно удалить только свой пост", "error");
      return;
    }
    let reason = "";
    if (currentUser.is_admin) {
      reason = await askModerationReason({
        title: "Удалить пост?",
        text: "Причина обязательна: автор получит уведомление с этим текстом.",
        confirmLabel: "Удалить",
      });
      if (!reason) return;
    }
    const approved = await confirmAction({
      title: "Удалить пост?",
      text: currentUser.is_admin
        ? "Пост будет скрыт из ленты, действие попадёт в журнал модерации."
        : "Пост и его обсуждение будут удалены. Это действие нельзя отменить.",
      confirmLabel: "Удалить",
    });
    if (!approved) return;

    try {
      if (currentUser.is_admin) {
        await API.adminDeletePost(currentPost.id, reason);
      } else {
        await API.deletePost(currentPost.id);
      }
      toast("Пост удалён", "success");
      setTimeout(() => {
        window.location.href = "/feed";
      }, 300);
    } catch (e) {
      toast(e.detail || "Не удалось удалить пост", "error");
    }
  }

  async function deleteCommentAsAdmin(commentId) {
    if (!currentUser?.is_admin) {
      toast("Недостаточно прав", "error");
      return;
    }
    const reason = await askModerationReason({
      title: "Удалить комментарий?",
      text: "Причина обязательна: автор комментария получит уведомление.",
      confirmLabel: "Удалить",
    });
    if (!reason) return;
    const approved = await confirmAction({
      title: "Удалить комментарий?",
      text: "Комментарий будет скрыт, действие попадёт в журнал модерации.",
      confirmLabel: "Удалить",
    });
    if (!approved) return;
    try {
      await API.adminDeleteComment(commentId, reason);
      toast("Комментарий удалён", "success");
      await loadComments(true);
    } catch (e) {
      toast(e.detail || "Не удалось удалить комментарий", "error");
    }
  }

  async function initPage() {
    currentUser = await API.bootstrapSession();
    initNav("");
    renderCommentForm();
    document.getElementById("post-shell").addEventListener("click", (event) => {
      const action = event.target.closest("[data-action]")?.dataset.action;
      if (action === "delete-post") deleteCurrentPost();
      if (action === "toggle-like") toggleLike();
    });
    document.querySelector(".comments-shell").addEventListener("click", (event) => {
      const button = event.target.closest("[data-action]");
      if (!button) return;
      if (button.dataset.action === "submit-comment") submitComment();
      if (button.dataset.action === "delete-comment") deleteCommentAsAdmin(Number(button.dataset.commentId));
      if (button.dataset.action === "load-comments") loadComments();
    });
    document.getElementById("post-image-lightbox").addEventListener("click", closePostImageLightbox);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closePostImageLightbox({ target: document.getElementById("post-image-lightbox") });
      if (event.key === "Tab" && document.getElementById("post-image-lightbox").classList.contains("show")) {
        trapDialogFocus(document.getElementById("post-image-lightbox"), event);
      }
    });
    await loadPost();
  }

  initPage();
