"use strict";
(() => {
  const root = document.documentElement;
  const rail = document.getElementById("rail");
  const shade = document.getElementById("shade");
  const opener = document.querySelector("[aria-controls=rail]");
  const mobile = window.matchMedia("(max-width: 930px)");
  function navigation(open, focus = true) {
    if (!rail) return;
    root.classList.toggle("open", open);
    shade.hidden = !open;
    opener.setAttribute("aria-expanded", String(open));
    document.querySelector(".surface").inert = open;
    rail.inert = mobile.matches && !open;
    if (focus) (open ? rail.querySelector("[data-menu]") : opener).focus();
  }
  navigation(false, false);
  document.querySelectorAll("[data-menu]").forEach((button) => {
    button.addEventListener("click", () => navigation(!root.classList.contains("open")));
  });
  shade?.addEventListener("click", () => navigation(false));
  mobile.addEventListener("change", () => navigation(false, false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && root.classList.contains("open")) navigation(false);
  });

  const toast = document.getElementById("toast");
  let timer;
  document.querySelectorAll("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(button.dataset.copy);
        toast.textContent = "Copied to clipboard";
      } catch {
        toast.textContent = "Clipboard unavailable. Select and copy the value manually.";
      }
      clearTimeout(timer);
      timer = window.setTimeout(() => { toast.textContent = ""; }, 3000);
    });
  });

  const file = document.querySelector("#hash-file");
  if (!file || !window.crypto?.subtle) return;
  const status = document.querySelector("#hash-status");
  const input = document.querySelector("#artifact");
  // The file input has no name, so the browser never includes it in the POST.
  document.querySelector(".local-hash").hidden = false;
  let serial = 0;
  const action = file.form.querySelector("button[type=submit], button.primary");
  file.form.addEventListener("submit", (event) => {
    if (action.disabled) event.preventDefault();
  });
  file.addEventListener("change", async () => {
    const chosen = file.files[0];
    const generation = ++serial;
    input.value = "";
    status.textContent = "";
    input.readOnly = false;
    action.disabled = false;
    if (!chosen) return;
    if (chosen.size > 64 * 1024 * 1024 || chosen.size === 0) {
      file.value = "";
      status.textContent = "Choose a nonempty file up to 64 MiB or use the CLI.";
      return;
    }
    input.readOnly = true;
    action.disabled = true;
    status.textContent = "Calculating digest…";
    try {
      const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", await chosen.arrayBuffer()));
      if (generation !== serial) return;
      input.value = "sha256:" + Array.from(hash, n => n.toString(16).padStart(2,"0")).join("");
      status.textContent = "Digest ready. Only the digest will be submitted.";
    } catch {
      if (generation === serial) status.textContent = "Unable to read this artifact. Calculate its digest with the CLI.";
    } finally {
      if (generation === serial) {
        input.readOnly = false;
        action.disabled = false;
      }
    }
  });
  input.addEventListener("input", () => { file.value = ""; status.textContent = ""; });
})();
