"use strict";
const $ = (q, root = document) => root.querySelector(q),
  $$ = (q, root = document) => [...root.querySelectorAll(q)];
const state = JSON.parse($("#state").textContent),
  popup = $("#popup"),
  modal = $("#modal");
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch],
  );
const icon = (id, size = 20) =>
  `<svg aria-hidden="true" class="icon ${id}" width="${size}" height="${size}"><use href="#i-${id}"/></svg>`;
const round = (id, title, action) =>
  `<button class="round" type="button" title="${title}" aria-label="${title}" data-do="${action}">${icon(id)}</button>`;
const opt = (options, val) =>
  Object.entries(options)
    .map(([k, v]) => `<option value="${esc(k)}" ${k == val ? "selected" : ""}>${esc(v)}</option>`)
    .join("");
const values = (list) => Object.fromEntries(list.map((x) => [x, x]));
const pathFor = (f) => "/drive/" + (f.kind === "folder" ? "folders/" : "file/") + f.id;
const fileIcon = (f) => (["binary", "text"].includes(f.kind) ? "file" : f.kind);
const avatar = (u) =>
  `<span class="avatar" style="background:${esc(u.color)}">${esc(u.name[0].toUpperCase())}</span>`;
if (state.p.theme === "System default" && matchMedia("(prefers-color-scheme: dark)").matches)
  document.documentElement.dataset.theme = "Dark";
let timer;
function toast(message) {
  const el = $("#snack");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (el.hidden = true), 3200);
}
async function request(url, body) {
  const opts =
    body === undefined
      ? {}
      : {
          method: "POST",
          ...(body instanceof FormData
            ? { body }
            : {
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
                keepalive: JSON.stringify(body).length < 30000,
              }),
        };
  const resp = await fetch(url, opts),
    data = await resp.json();
  if (!resp.ok) throw Error(data.error || "Could not complete this action");
  return data;
}
window.addEventListener("unhandledrejection", (e) => {
  toast(e.reason.message);
  if (modal.open) $("#error").textContent = e.reason.message;
});
const mutate = (f, act, data = {}) => request("/api/items/" + f.id + "/" + act, data);
const pref = (data) => request("/api/preferences", data);
function menu(anchor, entries, point) {
  popup.className = ""; popup.oninput = null;
  const r = anchor.getBoundingClientRect();
  popup.innerHTML = entries
    .map((row, i) =>
      row ? `<button data-index="${i}">${row[0] ? icon(row[0]) : ""}${esc(row[1])}</button>` : "<hr>",
    )
    .join("");
  popup.hidden = false;
  const x = point?.x ?? r.left,
    y = point?.y ?? r.bottom + 4;
  popup.style.left = Math.max(4, Math.min(x, innerWidth - popup.offsetWidth - 8)) + "px";
  popup.style.top = Math.max(4, Math.min(y, innerHeight - popup.offsetHeight - 8)) + "px";
  popup.onclick = (e) => {
    const b = e.target.closest("button");
    if (b) {
      popup.hidden = true;
      entries[b.dataset.index][2]();
    }
  };
}
document.addEventListener("pointerdown", (e) => {
  if (!popup.contains(e.target)) popup.hidden = true;
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") popup.hidden = true;
});
function dialog(title, html, submit, callback) {
  popup.hidden = true;
  modal.innerHTML = `<form><h2>${esc(title)}</h2>${html}<p id="error" role="alert" style="color:#d93025"></p><footer>${submit ? '<button type="button" class="secondary" id="cancel">Cancel</button>' : ""}<button class="primary">${submit || "Done"}</button></footer></form>`;
  if (!modal.open) modal.showModal();
  if (submit) $("#cancel").onclick = () => modal.close();
  $("form", modal).onsubmit = async (e) => {
    e.preventDefault();
    const b = $(".primary", modal);
    b.disabled = true;
    try {
      if ((await callback?.(new FormData(e.target))) !== false) modal.close();
    } catch (err) {
      $("#error").textContent = err.message;
    } finally {
      b.disabled = false;
    }
  };
  const input = $("input", modal);
  if (input) input.select();
}
function ask(title, value, label, callback) {
  dialog(
    title,
    `<input aria-label="${esc(title)}" required pattern=".*\\S.*" maxlength="255" name="name" value="${esc(value)}">`,
    label,
    (d) => callback(d.get("name").trim()),
  );
}
async function share(f) {
  const detail = await request("/api/details/" + f.id),
    owner = state.people.find((u) => u.id === f.owner);
  const roles = values(["Viewer", "Commenter", "Editor"]);
  const row = (u, role) =>
    `<div class="personrow">${avatar(u)}<div>${esc(u.name)}<small>${esc(u.email)}</small></div>${role}</div>`;
  dialog(
    "Share “" + f.name + "”",
    `
 <div class="between"><input type="email" name="email" list="contacts" aria-label="Add people and groups" placeholder="Add people and groups">
 <datalist id="contacts">${state.people
   .filter((u) => u.id !== 1 && u.id !== f.owner)
   .map((u) => "<option>" + esc(u.email) + "</option>")
   .join("")}</datalist>
 <select aria-label="Role" name="role">${opt(roles, "Editor")}</select></div>
 <h3>People with access</h3>${row(owner, "Owner")}
 ${detail.permissions.map((u) => row(u, u.id === 1 ? u.role : `<select aria-label="Access for ${esc(u.name)}" data-email="${esc(u.email)}" data-role="${u.role}">${opt({ ...roles, Remove: "Remove access" }, u.role)}</select>`)).join("")}
 <hr><h3>General access</h3><div class="between"><select aria-label="General access" name="access">${opt(values(["Restricted", "Anyone with the link"]), detail.item.access)}</select>
 <button type="button" class="secondary" id="copylink">${icon("copy")}Copy link</button></div>`,
    "Done",
    async (data) => {
      if (data.get("email"))
        await mutate(f, "share", { email: data.get("email"), role: data.get("role") });
      for (const el of $$("[data-email]", modal))
        if (el.value !== el.dataset.role)
          await mutate(f, "share", { email: el.dataset.email, role: el.value });
      if (data.get("access") !== detail.item.access)
        await mutate(f, "share", { access: data.get("access") });
      if (!state.item) location.reload();
      else toast("Access updated");
    },
  );
  $("#copylink").onclick = async (e) => {
    await navigator.clipboard.writeText(location.origin + pathFor(f));
    e.target.closest("button").textContent = "Link copied";
  };
}
function goBack() {
  if (
    (document.referrer === location.origin + "/" ||
      document.referrer.startsWith(location.origin + "/drive/")) &&
    history.length > 1
  )
    history.back();
  else location.assign("/drive/my-drive");
}

window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
