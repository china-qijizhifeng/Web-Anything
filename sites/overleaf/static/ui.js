const $ = (s) => document.querySelector(s),
  $$ = (s) => [...document.querySelectorAll(s)];
const escapeHTML = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const icon = (name, w = 18) =>
  '<svg width="' +
  w +
  '" height="' +
  w +
  '" aria-hidden="true"><use href="/static/icons.svg#' +
  name +
  '"/></svg>';
const product = {
  "Features overview": "/about/features-overview",
  "Overleaf AI": "/about/ai-features",
  "Overleaf MCP": "/for/overleaf-mcp",
  "Customer stories": "/about/customer-stories",
  "About us": "/about",
};
const solutions = {
  Universities: "/for/universities",
  Enterprises: "/for/enterprises",
  Government: "/for/government",
  Publishers: "/for/publishers",
  "Contact sales": "/for/contact-sales-4",
};
const helpLinks = {
  "Learning Center": "/learn",
  "LaTeX tutorials": "/docs/getting-started/latex-tutorials",
  "Live trainings": "/learn/calendar",
  "Template gallery": "/gallery",
  Blog: "/blog",
};
const accountLinks = {
  "Account settings": "/user/settings",
  Subscription: "/user/subscription/plans?plan=individual",
  "Log out": async () => {
    await post("/api/account/logout");
    location.href = "/login";
  },
};
let timer;
function toast(msg) {
  const el = $("#toast");
  el.hidden = false;
  el.textContent = msg;
  clearTimeout(timer);
  timer = setTimeout(() => (el.hidden = true), 3500);
}
async function api(url, options) {
  const r = await fetch(url, options),
    result = await r.json();
  if (!r.ok) {
    toast(result.error);
    throw new Error(result.error);
  }
  return result;
}
function post(url, body = {}) {
  return api(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    keepalive: JSON.stringify(body).length < 30000,
  });
}
async function consent(value) {
  await post("/api/account/consent", { value });
  $(".consent").remove();
}
const reload = () => location.reload();
function menu(anchor, items) {
  const el = $("#popup");
  if (el.anchor === anchor && !el.hidden) {
    el.hidden = true;
    return;
  }
  el.anchor = anchor;
  el.replaceChildren();
  for (const [name, fn] of Object.entries(items)) {
    const entry = document.createElement(
      typeof fn === "string" ? "a" : "button",
    );
    if (typeof fn === "string") entry.href = fn;
    else
      entry.onclick = () => {
        el.hidden = true;
        fn(anchor);
      };
    entry.textContent = name;
    el.append(entry);
  }
  el.hidden = false;
  const box = anchor.getBoundingClientRect();
  el.style.left =
    Math.max(6, Math.min(innerWidth - el.offsetWidth - 8, box.left)) + "px";
  el.style.top =
    (box.bottom + el.offsetHeight > innerHeight
      ? Math.max(5, box.top - el.offsetHeight)
      : box.bottom + 3) + "px";
}
document.addEventListener("pointerdown", (e) => {
  const p = $("#popup");
  if (!p.contains(e.target) && !p.anchor?.contains(e.target)) p.hidden = true;
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") $("#popup").hidden = true;
});
function modal(title, body, label, fn) {
  const d = $("#modal");
  d.innerHTML =
    '<form><div class="row"><h2>' +
    escapeHTML(title) +
    '</h2><button type="button" aria-label="Close" onclick="this.closest(\'dialog\').close()">' +
    icon("x") +
    '</button></div><div class="fields">' +
    body +
    "</div>" +
    (label
      ? '<div class="actions"><button type="button" class="outline" onclick="this.closest(\'dialog\').close()">Cancel</button><button class="green">' +
        escapeHTML(label) +
        "</button></div>"
      : "") +
    '<div role="alert"></div></form>';
  const form = d.querySelector("form");
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (!fn) return;
    const submit = form.querySelector(".green");
    submit.disabled = true;
    try {
      await fn(Object.fromEntries(new FormData(form)));
      if (d.contains(form)) d.close();
    } catch (err) {
      form.querySelector("[role=alert]").textContent = err.message;
    } finally {
      submit.disabled = false;
    }
  };
  if (!d.open) d.showModal();
  d.querySelector("input")?.focus();
}
function field(label, name, value = "", type = "text") {
  return (
    "<label>" +
    escapeHTML(label) +
    '<input required name="' +
    name +
    '" type="' +
    type +
    '" value="' +
    escapeHTML(value) +
    '"></label>'
  );
}
function ask(title, label, value, button, fn) {
  modal(title, field(label, "name", value), button, ({ name }) => fn(name));
}
function confirmAction(title, text, button, fn) {
  modal(title, escapeHTML(text), button, fn);
}
function createProject(template = "", name = "") {
  ask(
    template ? "New project from template" : "New project",
    "Project name",
    name,
    "Create",
    async (name) => {
      const r = await post("/api/projects", { name, template });
      location.href = "/project/" + r.id;
    },
  );
}
function bindForm(id, url, done) {
  const form = $(id);
  form.onsubmit = async (e) => {
    e.preventDefault();
    await post(url, Object.fromEntries(new FormData(form)));
    done();
  };
}
