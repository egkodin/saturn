  let currentUser = null;
  let postsCursor = null;
  let profilePosts = [];
  let postsLoading = false;
  let previousLightboxFocus = null;
  let previousCropFocus = null;
  let previousAccountDeleteFocus = null;
  let accountDeletionPending = false;
  let cropState = {
    fileName: "avatar.png",
    image: null,
    offsetX: 0,
    offsetY: 0,
    scale: 1,
    minScale: 1,
    dragging: false,
    pointerId: null,
    startX: 0,
    startY: 0,
    baseX: 0,
    baseY: 0,
    animation: null,
  };

  function renderProfile(profile) {
    document.title = `${profile.display_name || profile.username} — Saturn`;
    document.getElementById("profile-card").innerHTML = `
      <div class="profile-hero">
        <div class="profile-avatar">${avatarMarkup(profile)}</div>
        ${accountBadge(profile.account_type)}
      </div>
      <div>
        <div class="profile-name">${escHtml(profile.display_name || profile.username)}</div>
        <div class="profile-handle">@${escHtml(profile.username)}</div>
      </div>
      <div class="profile-bio">${escHtml(profile.bio || "Пока без описания.")}</div>
      <div class="profile-stats">
        <div class="profile-stat"><strong>${profile.posts_count}</strong><span>Постов</span></div>
        <div class="profile-stat"><strong>${profile.reputation}</strong><span>Репутация</span></div>
      </div>
    `;
  }

  function renderPosts(posts) {
    const postsList = document.getElementById("posts-list");
    const params = new URLSearchParams(window.location.search);
    const viewedUsername = params.get("u") || currentUser?.username;
    const canManagePosts = currentUser && currentUser.username === viewedUsername;
    if (!posts.length) {
      postsList.innerHTML = '<div class="empty">Публикаций пока нет.</div>';
      return;
    }

    postsList.innerHTML = posts.map((post) => {
      const postImageUrl = safeImageSrc(post.image_url);
      return `
      <article class="profile-post">
        <div class="profile-post-head">
          <div class="profile-post-title"><a href="/post?id=${post.id}">${escHtml(post.title || "Без названия")}</a></div>
          <div class="profile-post-actions">
            <div class="profile-post-badge">${contributionBadge(post, { micro: true })}</div>
            ${canManagePosts ? `<button class="btn-sm" type="button" data-action="delete-post" data-post-id="${post.id}">Удалить</button>` : ""}
          </div>
        </div>
        <div class="profile-post-meta">
          <span>${formatDate(post.created_at)}</span>
          <span>${post.likes} лайков</span>
          <span>${post.comments_count || 0} комментариев</span>
        </div>
        <div class="profile-post-content">${escHtml((post.content || "").slice(0, 320))}${(post.content || "").length > 320 ? "..." : ""}</div>
        ${postImageUrl ? `<img class="profile-post-image" src="${escHtml(postImageUrl)}" alt="Изображение публикации" loading="lazy">` : ""}
      </article>
    `;
    }).join("") + (postsCursor ? '<button class="btn-sm profile-posts-more" type="button" data-action="load-posts">Загрузить ещё</button>' : "");

    postsList.querySelectorAll(".profile-post-image").forEach((image) => {
      image.addEventListener("click", () => openProfileImageLightbox(image.getAttribute("src")));
    });
  }

  function openProfileImageLightbox(imageUrl) {
    const safeUrl = safeImageSrc(imageUrl);
    if (!safeUrl) return;
    const lightbox = document.getElementById("profile-image-lightbox");
    const image = document.getElementById("profile-image-lightbox-img");
    image.src = safeUrl;
    previousLightboxFocus = document.activeElement;
    lightbox.classList.add("show");
    document.body.classList.add("modal-open");
    lightbox.querySelector("button").focus();
  }

  function closeProfileImageLightbox(event) {
    if (event && event.target.id !== "profile-image-lightbox" && !event.target.classList.contains("profile-image-lightbox-close")) {
      return;
    }
    const lightbox = document.getElementById("profile-image-lightbox");
    const image = document.getElementById("profile-image-lightbox-img");
    lightbox.classList.remove("show");
    image.src = "";
    document.body.classList.remove("modal-open");
    previousLightboxFocus?.focus();
    previousLightboxFocus = null;
  }

  async function loadProfile() {
    const me = currentUser;
    const params = new URLSearchParams(window.location.search);
    const username = params.get("u") || me?.username;
    if (!username) {
      window.location.href = "/login?v=20260510-admin";
      return;
    }

    try {
      const [profile, postsPage] = await Promise.all([
        API.getProfile(username),
        API.getUserPosts(username),
      ]);

      renderProfile(profile);
      profilePosts = postsPage.items;
      postsCursor = postsPage.next_cursor;
      renderPosts(profilePosts);

      if (me && me.username === profile.username) {
        document.getElementById("profile-edit").hidden = false;
        document.getElementById("edit-display-name").value = profile.display_name || "";
        document.getElementById("edit-bio").value = profile.bio || "";
      } else {
        document.getElementById("profile-edit").hidden = true;
      }
    } catch (e) {
      toast(e.detail || "Профиль недоступен", "error");
    }
  }

  async function loadMorePosts() {
    if (!postsCursor || postsLoading) return;
    postsLoading = true;
    const loadButton = document.querySelector('[data-action="load-posts"]');
    if (loadButton) loadButton.disabled = true;
    const params = new URLSearchParams(window.location.search);
    const username = params.get("u") || currentUser?.username;
    try {
      const page = await API.getUserPosts(username, postsCursor);
      profilePosts = profilePosts.concat(page.items);
      postsCursor = page.next_cursor;
      renderPosts(profilePosts);
    } catch (error) {
      toast(error.detail || "Не удалось загрузить публикации", "error");
    } finally {
      postsLoading = false;
      if (loadButton?.isConnected) loadButton.disabled = false;
    }
  }

  async function saveProfile(button) {
    if (button?.disabled) return;
    if (button) button.disabled = true;
    try {
      const updated = await API.updateMe({
        display_name: document.getElementById("edit-display-name").value.trim(),
        bio: document.getElementById("edit-bio").value.trim(),
      });
      API.setUser(updated);
      toast("Профиль обновлён", "success");
      await loadProfile();
    } catch (e) {
      toast(e.detail || "Не удалось сохранить профиль", "error");
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function deletePost(postId) {
    if (!currentUser) {
      window.location.href = "/login?v=20260510-admin";
      return;
    }
    const approved = await confirmAction({
      title: "Удалить пост?",
      text: "Публикация исчезнет из профиля, ленты и страницы обсуждения.",
      confirmLabel: "Удалить",
    });
    if (!approved) return;

    try {
      await API.deletePost(postId);
      toast("Пост удалён", "success");
      await loadProfile();
    } catch (e) {
      toast(e.detail || "Не удалось удалить пост", "error");
    }
  }

  function openAccountDeletionDialog() {
    const modal = document.getElementById("account-delete-modal");
    previousAccountDeleteFocus = document.activeElement;
    document.getElementById("account-delete-password").value = "";
    document.getElementById("account-delete-error").hidden = true;
    modal.classList.add("show");
    document.body.classList.add("modal-open");
    requestAnimationFrame(() => document.getElementById("account-delete-password").focus());
  }

  function closeAccountDeletionDialog() {
    if (accountDeletionPending) return;
    document.getElementById("account-delete-modal").classList.remove("show");
    document.body.classList.remove("modal-open");
    previousAccountDeleteFocus?.focus();
    previousAccountDeleteFocus = null;
  }

  async function deleteAccount() {
    if (accountDeletionPending) return;
    const password = document.getElementById("account-delete-password").value;
    const error = document.getElementById("account-delete-error");
    if (!password) {
      error.textContent = "Введи текущий пароль.";
      error.hidden = false;
      document.getElementById("account-delete-password").focus();
      return;
    }

    const button = document.getElementById("account-delete-submit");
    accountDeletionPending = true;
    button.disabled = true;
    error.hidden = true;
    try {
      await API.deleteAccount(password);
      window.location.href = SATURN_LOGIN_URL;
    } catch (requestError) {
      error.textContent = requestError.detail || "Не удалось удалить аккаунт.";
      error.hidden = false;
    } finally {
      accountDeletionPending = false;
      button.disabled = false;
    }
  }

  function clampCropOffsets() {
    if (!cropState.image) return;
    const stage = document.getElementById("crop-stage");
    const frame = stage.clientWidth;
    const displayW = cropState.image.naturalWidth * cropState.scale;
    const displayH = cropState.image.naturalHeight * cropState.scale;

    const maxX = Math.max(0, (displayW - frame) / 2);
    const maxY = Math.max(0, (displayH - frame) / 2);

    cropState.offsetX = Math.min(maxX, Math.max(-maxX, cropState.offsetX));
    cropState.offsetY = Math.min(maxY, Math.max(-maxY, cropState.offsetY));
  }

  function paintCropImage() {
    if (!cropState.image) return;
    clampCropOffsets();
    const image = document.getElementById("crop-image");
    image.src = cropState.image.src;
    cropState.animation?.cancel();
    cropState.animation = image.animate(
      [{ transform: `translate(calc(-50% + ${cropState.offsetX}px), calc(-50% + ${cropState.offsetY}px)) scale(${cropState.scale})` }],
      { duration: 0, fill: "forwards" },
    );
  }

  function closeCropModal() {
    document.getElementById("crop-modal").classList.remove("show");
    cropState.image = null;
    cropState.animation?.cancel();
    cropState.animation = null;
    cropState.dragging = false;
    document.getElementById("avatar-file-input").value = "";
    previousCropFocus?.focus();
    previousCropFocus = null;
  }

  function openCropModal(source, fileName) {
    const stage = document.getElementById("crop-stage");
    const modal = document.getElementById("crop-modal");
    const image = new Image();
    image.onload = () => {
      previousCropFocus = document.activeElement;
      modal.classList.add("show");
      requestAnimationFrame(() => {
        const frame = stage.clientWidth || 320;
        cropState.image = image;
        cropState.fileName = fileName || "avatar.png";
        cropState.minScale = Math.max(frame / image.naturalWidth, frame / image.naturalHeight);
        cropState.scale = cropState.minScale;
        cropState.offsetX = 0;
        cropState.offsetY = 0;

        const zoom = document.getElementById("crop-zoom");
        zoom.min = String(cropState.minScale);
        zoom.max = String(cropState.minScale * 3);
        zoom.step = String(cropState.minScale / 100);
        zoom.value = String(cropState.scale);

        paintCropImage();
        document.getElementById("crop-zoom").focus();
      });
    };
    image.src = source;
  }

  async function handleAvatarSelection(file) {
    if (!file) return;
    const allowed = ["image/png", "image/jpeg", "image/webp"];
    if (!allowed.includes(file.type)) {
      toast("Поддерживаются JPG, PNG и WebP", "error");
      return;
    }

    const reader = new FileReader();
    reader.onload = () => openCropModal(reader.result, file.name);
    reader.readAsDataURL(file);
  }

  function setupCropInteractions() {
    const stage = document.getElementById("crop-stage");
    const image = document.getElementById("crop-image");
    const zoom = document.getElementById("crop-zoom");
    const input = document.getElementById("avatar-file-input");
    const modal = document.getElementById("crop-modal");

    input.addEventListener("change", () => handleAvatarSelection(input.files?.[0]));
    modal.addEventListener("click", (event) => {
      if (event.target === modal) closeCropModal();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && modal.classList.contains("show")) {
        closeCropModal();
      }
      if (event.key === "Tab" && modal.classList.contains("show")) {
        trapDialogFocus(modal, event);
      }
    });

    zoom.addEventListener("input", () => {
      cropState.scale = Number(zoom.value);
      paintCropImage();
    });

    stage.addEventListener("pointerdown", (event) => {
      if (!cropState.image) return;
      cropState.dragging = true;
      cropState.pointerId = event.pointerId;
      cropState.startX = event.clientX;
      cropState.startY = event.clientY;
      cropState.baseX = cropState.offsetX;
      cropState.baseY = cropState.offsetY;
      image.classList.add("dragging");
      stage.setPointerCapture(event.pointerId);
    });

    stage.addEventListener("pointermove", (event) => {
      if (!cropState.dragging || event.pointerId !== cropState.pointerId) return;
      cropState.offsetX = cropState.baseX + (event.clientX - cropState.startX);
      cropState.offsetY = cropState.baseY + (event.clientY - cropState.startY);
      paintCropImage();
    });

    function releasePointer(event) {
      if (event.pointerId !== cropState.pointerId) return;
      cropState.dragging = false;
      cropState.pointerId = null;
      image.classList.remove("dragging");
    }

    stage.addEventListener("pointerup", releasePointer);
    stage.addEventListener("pointercancel", releasePointer);
  }

  function buildCroppedBlob() {
    return new Promise((resolve) => {
      const stage = document.getElementById("crop-stage");
      const frame = stage.clientWidth;
      const canvas = document.createElement("canvas");
      canvas.width = 512;
      canvas.height = 512;

      const displayW = cropState.image.naturalWidth * cropState.scale;
      const displayH = cropState.image.naturalHeight * cropState.scale;
      const topLeftX = (frame - displayW) / 2 + cropState.offsetX;
      const topLeftY = (frame - displayH) / 2 + cropState.offsetY;

      const sx = Math.max(0, -topLeftX / cropState.scale);
      const sy = Math.max(0, -topLeftY / cropState.scale);
      const sw = Math.min(cropState.image.naturalWidth, frame / cropState.scale);
      const sh = Math.min(cropState.image.naturalHeight, frame / cropState.scale);

      const ctx = canvas.getContext("2d");
      ctx.drawImage(cropState.image, sx, sy, sw, sh, 0, 0, 512, 512);
      canvas.toBlob((blob) => resolve(blob), "image/png", 0.95);
    });
  }

  async function saveCroppedAvatar() {
    if (!cropState.image) return;

    const button = document.getElementById("crop-save-btn");
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span>';
    try {
      const blob = await buildCroppedBlob();
      if (!blob) throw new Error("Не удалось подготовить изображение");
      const file = new File([blob], "avatar.png", { type: "image/png" });
      await API.uploadAvatar(file);
      currentUser = API.getUser();
      closeCropModal();
      toast("Фото профиля обновлено", "success");
      await loadProfile();
    } catch (error) {
      toast(error.detail || error.message || "Не удалось сохранить изображение", "error");
    } finally {
      button.disabled = false;
      button.textContent = "Сохранить";
    }
  }


  function handlePostsClick(event) {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    if (button.dataset.action === "delete-post") deletePost(Number(button.dataset.postId));
    if (button.dataset.action === "load-posts") loadMorePosts();
  }

  function runProfileAction(action, button) {
    const actions = {
      "select-avatar": () => document.getElementById("avatar-file-input").click(),
      "save-profile": () => saveProfile(button),
      "reset-profile": loadProfile,
      logout: () => API.logout(),
      "open-account-deletion": openAccountDeletionDialog,
      "close-account-deletion": closeAccountDeletionDialog,
      "delete-account": deleteAccount,
      "close-crop": closeCropModal,
      "save-crop": saveCroppedAvatar,
    };
    actions[action]?.();
  }

  function handleProfileKeydown(event) {
    const lightbox = document.getElementById("profile-image-lightbox");
    const accountDeleteModal = document.getElementById("account-delete-modal");
    if (event.key === "Escape") {
      closeProfileImageLightbox({ target: lightbox });
      if (accountDeleteModal.classList.contains("show")) closeAccountDeletionDialog();
    }
    if (event.key !== "Tab") return;
    if (lightbox.classList.contains("show")) trapDialogFocus(lightbox, event);
    if (accountDeleteModal.classList.contains("show")) trapDialogFocus(accountDeleteModal, event);
  }

  async function initPage() {
    currentUser = await API.bootstrapSession();
    initNav("profile");
    setupCropInteractions();
    const accountDeleteModal = document.getElementById("account-delete-modal");
    accountDeleteModal.addEventListener("click", (event) => {
      if (event.target === accountDeleteModal) closeAccountDeletionDialog();
    });
    document.getElementById("posts-list").addEventListener("click", handlePostsClick);
    document.getElementById("profile-image-lightbox").addEventListener("click", closeProfileImageLightbox);
    document.addEventListener("click", (event) => {
      const button = event.target.closest("[data-profile-action]");
      runProfileAction(button?.dataset.profileAction, button);
    });
    document.addEventListener("keydown", handleProfileKeydown);
    await loadProfile();
  }

  initPage();
