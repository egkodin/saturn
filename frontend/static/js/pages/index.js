const nav = document.getElementById("nav");
const navToggle = document.getElementById("nav-toggle");
const navMenu = document.getElementById("nav-menu");

function closeMenu() {
  navMenu.classList.remove("open");
  navToggle.setAttribute("aria-expanded", "false");
}

navToggle.addEventListener("click", () => {
  const isOpen = navMenu.classList.toggle("open");
  navToggle.setAttribute("aria-expanded", String(isOpen));
});
navMenu.querySelectorAll("a").forEach((link) => link.addEventListener("click", closeMenu));

function updateNav() {
  nav.classList.toggle("scrolled", window.scrollY > 50);
}

window.addEventListener("scroll", updateNav, { passive: true });
window.addEventListener("pagehide", () => window.removeEventListener("scroll", updateNav));
updateNav();

document.querySelectorAll(".reveal").forEach((element) => element.classList.add("visible"));
