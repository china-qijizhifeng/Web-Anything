"use strict";
const { page, parent: folderId, items, p, folders, people } = state,
  drawer = $("#drawer"),
  selection = $("#selection"),
  params = new URLSearchParams(location.search);
const selectedItem = (id) => items.find((x) => x.id === Number(id));
const reload = () => location.reload(),
  go = (path) => location.assign(path);
const refresh = async (f) => {
  await f;
  reload();
};
const switchPref = (key) => refresh(pref({ [key]: p[key] === "open" ? "closed" : "open" }));
const activeFolder = folders.find((x) => x.id === folderId);
let selected = null,
  infoTab = "Details",
  dragged;
const filters = {
  type: state.types,
  owner: Object.fromEntries(people.map((u) => [u.id, u.id === 1 ? "Owned by me" : u.name])),
  days: { 1: "Today", 7: "Last 7 days", 30: "Last 30 days", year:"This year ("+state.baseline.slice(0,4)+")", previous:"Last year ("+(Number(state.baseline.slice(0,4))-1)+")", custom:"Custom date range" },
  source: values(["Gmail", "Meet"]),
  location: {
    mine: "My Drive",
    shared: "Shared",
    starred: "Starred",
    trash: "Trash",
    spam: "Spam",
    all: "Everywhere, including trash and spam",
  },
};
filters.owner.anyone="Anyone with the link";
for (const b of $$("[data-filter]")) {
  const k = b.dataset.filter,
    value = filters[k][params.get(k)];
  if (value) b.innerHTML = esc(value) + icon("down", 18);
}
function query(key, val) {
  if (val) params.set(key, val);
  else params.delete(key);
  go((page === "home" ? "/drive/search" : location.pathname) + "?" + params);
}
function advanced() {
  const fields = {
    type: "Type",
    owner: "Owner",
    days: "Date modified",
    location: "Location",
    source: "Source",
  };
  dialog(
    "Advanced search",
    Object.entries(fields)
      .map(
        ([key, title]) =>
          `<label>${title}<select name="${key}">${'<option value="">Any</option>' + opt(filters[key], params.get(key))}</select></label>`,
      )
      .join("") +
      `<input aria-label="Has the words" name="q" placeholder="Has the words" value="${esc($(".searchbar input").value)}">
      <label>Item name<input name="filename" placeholder="Enter a term that matches part of the file name"></label>
      <label>Shared to<input name="recipient" placeholder="Enter a name or email address"></label>
      <button type="reset" class="link">Reset</button>`,
    "Search",
    async (d) => {
      await recordSearch(d.get("q"));
      go("/drive/search?" + new URLSearchParams([...d].filter((a) => a[1])));
    },
  );
}
function searchMenu() {
  const input = $(".searchbar input");
  if (!input.value)
    menu(input.closest("form"), [
      ["file", "Documents", () => go("/drive/search?type=doc")],
      ["sheet", "Spreadsheets", () => go("/drive/search?type=sheet")],
      ["slide", "Presentations", () => go("/drive/search?type=slide")],
      ["person", "Owned by me", () => go("/drive/search?owner=1")],
      null,
      ["advanced", "Advanced search", advanced],
    ]);
}
async function recordSearch(term) {
  if (!term?.trim()) return;
  const settings = await request("/api/workspace/status");
  if (settings.workspace_history === "open") await request("/api/workspace/searches", {query: term.trim()});
}
if ($(".searchbar")) $(".searchbar").onsubmit = async e => {
  e.preventDefault();
  const form = e.currentTarget;
  await recordSearch(form.elements.q.value);
  form.submit();
};
if ($(".searchbar input")) $(".searchbar input").onfocus = searchMenu;
if ($(".searchbar input")) $(".searchbar input").oninput = () => (popup.hidden = true);
const newEntries = () => [
  [
    "newFolder",
    "New folder",
    () =>
      ask("New folder", "Untitled folder", "Create", async (name) => {
        const created = await request("/api/items", { kind: "folder", name, parent: folderId });
        if (folderId || page === "my-drive") reload();
        else go(pathFor(created));
      }),
  ],
  null,
  ["upload", "File upload", () => $("#upload").click()],
  ["uploadFolder", "Folder upload", () => $("#upload-directory").click()],
  null,
  ...[
    ["doc", "Google Docs", "Untitled document"],
    ["sheet", "Google Sheets", "Untitled spreadsheet"],
    ["slide", "Google Slides", "Untitled presentation"],
  ].map(([kind, label, name]) => [
    kind,
    label,
    async () => go(pathFor(await request("/api/items", { name, parent: folderId, kind }))),
  ]),
];
async function upload(files) {
  if (!files.length) return;
  const parents=new Map([["",folderId]]);
  for (const f of files) {
    let parent=folderId,path="";
    for(const name of (f.webkitRelativePath||"").split("/").slice(0,-1)){
      path+="/"+name;
      if(!parents.has(path)){
        const dir=await request("/api/items",{name,parent,kind:"folder"});
        parents.set(path,dir.id);
      }
      parent=parents.get(path);
    }
    const data = new FormData();
    data.set("file", f);
    data.set("parent", parent || "");
    toast("Uploading " + f.name);
    await request("/api/items", data);
  }
  if (folderId || page === "my-drive") reload();
  else go("/drive/my-drive");
}
if ($("#upload")) $("#upload").onchange = (e) => upload(e.target.files);
if ($("#upload-directory")) $("#upload-directory").onchange = e=>upload(e.target.files);
function move(f) {
  const current = folders.find((x) => x.id === f.id);
  const choices = folders.filter(
    (x) => !current || (x.id !== f.id && !x.path.startsWith(current.path + " / ")),
  );
  dialog(
    "Move “" + f.name + "”",
    `<label>Destination<select name="target">${opt({ "": "My Drive", ...Object.fromEntries(choices.map((x) => [x.id, x.path])) }, f.parent || "")}</select></label>`,
    "Move",
    async (d) => {
      await mutate(f, "move", { parent: Number(d.get("target")) || null });
      reload();
    },
  );
}
function actions(f) {
  if (f.state === "trash" || f.state === "spam")
    return [
      ["back", f.state === "trash" ? "Restore" : "Not spam", () => refresh(mutate(f, "restore"))],
      [
        "trash",
        "Delete forever",
        () =>
          dialog(
            "Delete forever?",
            "<p>" + esc(f.name) + " will be permanently deleted.</p>",
            "Delete forever",
            () => refresh(mutate(f, "delete")),
          ),
      ],
    ];
  return [
    [fileIcon(f), "Open", () => go(pathFor(f))],
    ...(f.kind === "folder"
      ? []
      : [["download", "Download", () => go("/media/" + f.id + "?download=1")]]),
    [
      "rename",
      "Rename",
      () => ask("Rename", f.name, "Save", (name) => refresh(mutate(f, "rename", { name }))),
    ],
    ...(f.kind === "folder"
      ? []
      : [
          [
            "copy",
            "Make a copy",
            async () => {
              const copy = await mutate(f, "copy");
              go(copy.parent ? "/drive/folders/" + copy.parent : "/drive/my-drive");
            },
          ],
        ]),
    null,
    ["invite", "Share", () => share(f)],
    ["move", "Move to", () => move(f)],
    [
      f.starred ? "starredOn" : "starred",
      f.starred ? "Remove from Starred" : "Add to Starred",
      () => refresh(mutate(f, "star")),
    ],
    ["info", "File information", () => details(f)],
    null,
    ...(f.owner !== 1 ? [["spam", "Report spam", () => refresh(mutate(f, "spam"))]] : []),
    ["trash", "Move to trash", () => refresh(mutate(f, "trash"))],
  ];
}
function select(f) {
  selected = f;
  $$(".entry").forEach((el) => el.classList.toggle("selected", Number(el.dataset.id) === f?.id));
  if (!selection) return;
  selection.hidden = !f;
  if (f) {
    selection.innerHTML =
      round("close", "Clear selection", "deselect") +
      "<span>1 selected</span>" +
      (f.state === "live"
        ? ["Share", "Download", "Move to", "Move to trash"].map(label => {
            const entries=actions(f), pos=entries.findIndex(a=>a?.[1]===label);
            return pos<0 ? "" : round(entries[pos][0],label,"action-"+pos);
          }).join("") + round("copyLink","Copy link","copySelectedLink") + round("more","More actions","selectedMenu")
        : actions(f).map((a,i)=>round(a[0],a[1],"action-"+i)).join(""));
    if (!drawer.hidden && drawer.dataset.type === "info") details(f, infoTab);
  }
}
function showDrawer(title, body, type) {
  drawer.hidden = false;
  drawer.dataset.type = type;
  if (["keep","tasks"].includes(type)) {
    drawer.innerHTML = `<div class="between panel-heading"><h3><small>${esc(title)}</small>Google ${esc(title)}</h3>${round("more","About","panelMenu")}${round("close","Close","close")}</div>${body}`;
    return;
  }
  drawer.innerHTML = `<div class="between"><h3>${esc(title)}</h3>${round("close", "Close", "close")}</div>${body}`;
}
async function details(f, tab = "Details") {
  infoTab = tab;
  const d = await request("/api/details/" + (f?.id || 0)),
    x = d.item;
  const tabs = `<div class="tabs">${["Details", "Activity"].map((t) => `<button data-do="${t}" class="${t === tab ? "current" : ""}">${t}</button>`).join("")}</div>`;
  const body =
    tab === "Activity"
      ? d.activity
          .map(
            (a) =>
              `<p>${esc(a.actor === 1 ? "You" : a.who)} ${esc(a.event)}<br><small>${esc(a.stamp.slice(0, 16))} · ${esc(a.name)}</small></p>`,
          )
          .join("") || "<p>No activity yet</p>"
      : x
        ? `<div class="detailicon">${icon(fileIcon(x), 62)}</div><h3>Who has access</h3>${[people.find((u) => u.id === x.owner), ...d.permissions].map((u) => avatar(u)).join(" ")}
 <p>${esc(x.access)}</p><h3>File details</h3>${Object.entries({
   Type: state.types[x.kind],
   Size: x.size.toLocaleString() + " bytes",
   Owner: x.person,
   Location:
     folders.find((y) => y.id === x.parent)?.name || (x.owner === 1 ? "My Drive" : "Shared with me"),
   Modified: x.modified.slice(0, 16),
   Created: x.created.slice(0, 16),
 })
   .map(([k, v]) => "<p><small>" + k + "</small><br>" + esc(v) + "</p>")
   .join("")}
 ${x.state === "live" ? '<textarea aria-label="Description" placeholder="Add a description">' + esc(x.description) + '</textarea><button class="link" data-do="description">Save description</button>' : ""}`
        : '<div class="detailicon">' +
          icon("info", 54) +
          "</div><p>Select a file or folder to view its details.</p>";
  showDrawer(x?.name || "My Drive", tabs + body, "info");
  drawer.dataset.id = x?.id || 0;
}
async function organizer(kind, update) {
  const heading = kind[0].toUpperCase() + kind.slice(1);
  if (kind === "contacts")return contactPanel();
  const loading = ["tasks","keep"].includes(kind) && !update && (drawer.hidden||drawer.dataset.type!==kind);
  if(loading){
    showDrawer(heading,'<div class="panel-loader"><img width="128" height="128" alt="" src="/static/captured/'+kind+'-logo.svg"></div>',kind);
    $(".panel-heading h3",drawer).lastChild.textContent="Loading…";
  }
  const [data]=await Promise.all([request("/api/organizer/"+kind,update),new Promise(resolve=>setTimeout(resolve,loading?750:0))]);
  if(kind==="calendar")return calendarPanel(data,update?.due ? Number(update.due.slice(11,13)) : null);
  if(loading&&(drawer.hidden||drawer.dataset.type!==kind))return;
  showDrawer(
    heading,
    `<form><input required maxlength="255" name="text" placeholder="${{ tasks: "Add a task", keep: "Take a note" }[kind]}">${kind !== "keep" ? '<p><input type="date" name="due" aria-label="Date" required value="' + state.baseline.slice(0,10) + '"></p>' : ""}<button class="link">Add</button></form>` +
      data
        .map(
          (x) =>
            `<div class="personrow">${kind === "tasks" ? '<input type="checkbox" aria-label="Completed" data-task="' + x.id + '" ' + (x.done ? "checked" : "") + ">" : ""}<div>${x.done ? "<s>" : ""}${esc(x.text)}${x.done ? "</s>" : ""}<small>${esc(x.due)}</small></div>${round("trash", "Delete", "remove-" + x.id)}</div>`,
        )
        .join(""),
    kind,
  );
  if(kind==="keep"||kind==="tasks"){
    $(".panel-heading h3",drawer).lastChild.textContent=kind==="keep"?"Notes":"My Tasks";
    if(kind==="keep")addPanelSearch();
    const form=$("form",drawer);
    form.className="panel-entry";
    form.insertAdjacentHTML("beforebegin",'<button class="panel-create">'+icon("add")+(kind==="keep"?"Take a note…":"Add a task")+'</button>');
    $(".panel-create",drawer).onclick=()=>{form.classList.add("expanded");$("input",form).focus()};
    if(!data.length&&kind==="tasks")form.insertAdjacentHTML("afterend",'<div class="tasks-empty"><h3>No tasks yet</h3><p>Add your to-dos and keep track of them across Google Workspace</p></div>');
  }
  $("form", drawer).onsubmit = (e) => {
    e.preventDefault();
    organizer(kind, Object.fromEntries(new FormData(e.target)));
  };
  $$("[data-task]", drawer).forEach(
    (el) => (el.onchange = () => organizer(kind, { id: +el.dataset.task })),
  );
}
const gotoDirectory = () => go("/drive/my-drive");
const smart = $("#smart-settings");
if (smart) {
  const form = $("form", smart);
  form.onsubmit = async (e) => {
    e.preventDefault();
    const data = new FormData(form);
    const result = await pref(Object.fromEntries(["workspace_smart", "other_smart"].map(key => [key, data.has(key) ? "open" : "closed"])));
    Object.assign(p, result);
    smart.close();
  };
}
const cmds = {
  smart: () => {
    for (const input of $$("input", smart)) input.checked = p[input.name] === "open";
    smart.showModal();
  },
  cancelSmart: () => smart.close(),
  skipMain: () => {
    const main = $("main");
    main.tabIndex = -1;
    main.focus();
  },
  shortcuts: () => dialog("Keyboard shortcuts",
    "<p>Search &nbsp; /</p><p>Open selection &nbsp; Enter</p><p>Rename &nbsp; F2</p><p>Star or unstar &nbsp; S</p><p>Move to trash &nbsp; Delete</p>"),
  accessFeedback: () => dialog("Accessibility feedback",
    '<textarea name="message" aria-label="Feedback" required></textarea>', "Send",
    data => request("/api/feedback", {route:location.pathname,message:data.get("message")})),
  desktopHelp: () => dialog("Use Google Drive for desktop",
    "<p>The space tracker in Drive for desktop shows the room left on your computer's hard drive, not your Google Account storage.</p>" +
    "<p>Streaming a file uses almost no computer space, but mirroring downloads a full copy directly to your computer.</p>" +
    '<a class="link" href="/drive/quota">Storage</a>'),
  connectApps: () => go("/workspace/marketplace?source=connect"),
  manageApps: () => go("/workspace/marketplace"),
  selectedMenu: b=>menu(b,actions(selected)),
  copySelectedLink: async ()=>{
    const link=location.origin+pathFor(selected);
    try{
      await navigator.clipboard.writeText(link);
      toast("Link copied");
    }catch{
      dialog("Copy link",'<input aria-label="Link" readonly value="'+esc(link)+'">');
    }
  },
  panelMenu: (b) => {
    const name = drawer.dataset.type === "tasks" ? "Google Tasks" : "Google Keep";
    const help = name === "Google Tasks" ? "Add a task, select a date, and mark it completed." : "Take a note and select Add to save it.";
    menu(b, [
      ["info","About", () => dialog(name, "<p>" + esc(state.profile.display_name) + "</p><a class='link' href='/policies/privacy'>Privacy Policy</a>")],
      ["help","Help", () => dialog(name + " Help", "<p>" + help + "</p>")],
      ["list","Feedback", () => dialog("Send feedback", '<textarea name="message" required aria-label="Feedback"></textarea>', "Send", data => request("/api/feedback",{route:location.pathname,message:data.get("message")}))],
    ]);
    popup.classList.add("app-info");
    popup.insertAdjacentHTML("afterbegin", "<strong>" + name + "</strong>");
    popup.style.left = Math.max(8,innerWidth-popup.offsetWidth-16)+"px";
    popup.style.top = Math.max(8,innerHeight-popup.offsetHeight-24)+"px";
  },
  nav: () => $("#sidebar").classList.toggle("open"),
  new: b=>{
    menu(b,[...newEntries(),["right","More",()=>go("/workspace/marketplace")]]);
    popup.className="new-menu";
    if(b.id==="new")popup.style.top=b.getBoundingClientRect().top+"px";
  },
  folderMenu: async (b) =>
    menu(b, [
      ...newEntries(),
      null,
      ...actions((await request("/api/details/" + folderId)).item).slice(1),
    ]),
  advanced,
  help: (b) =>
    menu(b, [
      ["quota","Google One Help",()=>go("/support/googleone")],
      ["info","Terms and Policy",()=>go("/policies/privacy")],
      [
        "help",
        "Drive Help",
        () =>
          dialog(
            "Drive Help",
            "<h3>Organize your files</h3><p>Use New to upload files and create folders, documents, spreadsheets and presentations. Drag files onto a folder to move them.</p><h3>Find and share</h3><p>Search by name or content. Use More actions next to a file to share it or change access.</p>",
          ),
      ],
      ["list", "Keyboard shortcuts", cmds.shortcuts],
    ]),
  settings: (b) =>
    menu(b, [
      ["gear", "Settings", () => go("/drive/settings")],
      ["quota", "Your storage", () => go("/drive/quota")],
    ]),
  apps: appsPanel,
  account: (b) => {
    menu(b, [
      ["person", "Choose an account", () => go("/accounts/SignOutOptions")],
      ["back", "Sign out", () => {
        const form=document.createElement("form"); form.method="post"; form.action="/accounts/signout";
        document.body.append(form); form.submit();
      }],
      ["person", "Manage your Google Account", () => go("/accounts/ManageAccount")],
      ["add", "Add account", () => go("/accounts/v3/signin/identifier")],
    ]);
    popup.insertAdjacentHTML(
      "afterbegin",
      '<div class="account">' + esc(state.profile.email) + "<h2>Hi, Alex!</h2></div>",
    );
  },
  return: goBack,
  clear: () =>
    go(location.pathname + (params.get("q") ? "?q=" + encodeURIComponent(params.get("q")) : "")),
  details: () =>
    drawer.hidden || drawer.dataset.type !== "info"
      ? details(selected || activeFolder)
      : (drawer.hidden = true),
  Details: () => details({ id: drawer.dataset.id }),
  Activity: () => details({ id: drawer.dataset.id }, "Activity"),
  description: async () => {
    await mutate({ id: drawer.dataset.id }, "describe", { description: $("textarea", drawer).value });
    toast("Description saved");
  },
  close: () => (drawer.hidden = true),
  deselect: () => select(null),
  empty: () =>
    dialog(
      page === "trash" ? "Empty trash?" : "Delete all spam?",
      "<p>All items will be permanently deleted.</p>",
      "Delete forever",
      () => refresh(request("/api/empty/" + page, {})),
    ),
  sort: (b) =>
    menu(b, [
      ["up", "Name (A to Z)", () => query("sort", "name")],
      ["down", "Name (Z to A)", () => query("sort", "-name")],
      ["date", "Last modified", () => query("sort", "-modified")],
      ["quota", "Largest first", () => query("sort", "-size")],
    ]),
};

for (const key of ["tree", "computers", "suggested", "rail"]) cmds[key] = () => switchPref(key);
for (const key of ["list", "grid"])
  cmds[key] = () => {
    if (p.view !== key) refresh(pref({ view: key }));
  };
for (const key of ["calendar", "tasks", "contacts", "keep"]) cmds[key] = () => organizer(key);
document.addEventListener("click", (e) => {
  const b = e.target.closest("button"),
    line = e.target.closest(".entry"),
    f = line && selectedItem(line.dataset.id);
  if (b?.dataset.filter) {
    const k = b.dataset.filter;
    filterMenu(b,k);
  } else if (b?.dataset.sort) {
    const k = b.dataset.sort;
    query("sort", b.querySelector(".arrow:not(.reverse)") || params.get("sort") === k ? "-" + k : k);
  } else if (b?.dataset.do) {
    const cmd = b.dataset.do;
    if(cmd==="quickshare")share(f);
    else if(cmd==="quickdownload")go("/media/"+f.id+"?download=1");
    else if(cmd==="quickrename")ask("Rename", f.name,"Save",name=>refresh(mutate(f,"rename",{name})));
    else if(cmd==="quickstar")refresh(mutate(f,"star"));
    else if (["more", "binmenu"].includes(cmd)) menu(b, actions(f));
    else if (cmd.startsWith("action-")) actions(selected)[+cmd.slice(7)][2]();
    else if (cmd.startsWith("remove-"))
      organizer(drawer.dataset.type, { id: +cmd.slice(7), delete: true });
    else cmds[cmd]?.(b);
  } else if (line && !e.target.closest("a")) select(f);
  else if (e.target.matches(".scroll,.files,main")) select(null);
});
for (const el of $$(".entry")) {
  const f = selectedItem(el.dataset.id);
  el.ondblclick = (e) => {
    if (!e.target.closest("button,a") && f.state === "live") go(pathFor(f));
  };
  el.oncontextmenu = (e) => {
    e.preventDefault();
    menu(el, actions(f), { x: e.clientX, y: e.clientY });
  };
  el.ondragstart = (e) => {
    dragged = f;
    e.dataTransfer.setData("text/plain", f.name);
  };
  el.ondragend = () => (dragged = null);
  el.onkeydown = (e) => {
    if (e.target === el && ["Enter", " "].includes(e.key)) {
      e.preventDefault();
      select(f);
      if (e.key === "Enter" && f.state === "live") go(pathFor(f));
    }
  };
}
$("main").ondragover = (e) => e.preventDefault();
$("main").ondrop = (e) => {
  e.preventDefault();
  if (e.dataTransfer.files.length) return upload(e.dataTransfer.files);
  const f = selectedItem(e.target.closest(".entry")?.dataset.id);
  if (dragged && f?.kind === "folder" && f.id !== dragged.id)
    refresh(mutate(dragged, "move", { parent: f.id }));
};
$$("[data-setting]").forEach(
  (el) => (el.onchange = () => refresh(pref({ [el.dataset.setting]: el.type==="checkbox"?(el.checked?"open":"closed"):el.value }))),
);
document.addEventListener("keydown", (e) => {
  if (modal.open || smart?.open || e.target.matches("input,select,textarea,button,a") || e.ctrlKey || e.metaKey) return;
  if (e.key === "/") {
    e.preventDefault();
    $(".searchbar input")?.focus();
  }
  if (e.key === "Escape") {
    drawer.hidden = true;
    select(null);
  }
  if (!selected || selected.state !== "live") return;
  if (e.key === "Enter" && e.target === document.body) go(pathFor(selected));
  if (e.key === "Delete") refresh(mutate(selected, "trash"));
  if (e.key.toLowerCase() === "s") refresh(mutate(selected, "star"));
  if (e.key === "F2") actions(selected).find((a) => a?.[1] === "Rename")[2]();
});

// Drive settings apply to the same file collection in every view.
if (p.cards === "open") {
  const preview = document.createElement("aside");
  preview.className = "hover-info";
  preview.hidden = true;
  document.body.append(preview);
  let pending;
  function hidePreview() {
    clearTimeout(pending);
    preview.hidden = true;
  }
  for (const glyph of $$(".entry .filename > .icon:first-child")) {
    glyph.addEventListener("pointerenter", () => {
      const row = glyph.closest(".entry");
      const item = selectedItem(row.dataset.id);
      pending = setTimeout(() => {
        if (!popup.hidden || modal.open) return;
        const rect = glyph.getBoundingClientRect();
        preview.innerHTML = "<strong>" + esc(item.name) + "</strong><p>" +
          esc(state.types[item.kind]) + " · " + esc(item.person) + "</p>" +
          "<small>Last modified " + esc(item.modified.slice(0, 10)) + "</small>";
        preview.hidden = false;
        preview.style.left = Math.max(8, Math.min(rect.x, innerWidth - preview.offsetWidth - 8)) + "px";
        preview.style.top = Math.min(rect.bottom + 8, innerHeight - preview.offsetHeight - 8) + "px";
      }, 600);
    });
    glyph.addEventListener("pointerleave", hidePreview);
  }
  document.addEventListener("pointerdown", hidePreview);
  document.addEventListener("scroll", hidePreview, true);
}

let prefix = "", lastKeyTime = 0;
function signal() {
  if (p.sounds !== "open" || !window.AudioContext) return;
  const ctx = new AudioContext(), tone = ctx.createOscillator(), gain = ctx.createGain();
  tone.connect(gain).connect(ctx.destination);
  gain.gain.value = .035;
  gain.gain.exponentialRampToValueAtTime(.001, ctx.currentTime + .08);
  tone.onended = () => ctx.close();
  tone.start(); tone.stop(ctx.currentTime + .08);
}
document.addEventListener("keydown", (e) => {
  if (modal.open || !popup.hidden || e.ctrlKey || e.metaKey || e.altKey ||
      e.target.matches("input,textarea,select,button,a") || !/^[a-z0-9]$/i.test(e.key)) return;
  const key = e.key.toLowerCase();
  if (key === "s" && selected) return;
  const cycle = prefix === key && e.timeStamp - lastKeyTime < 1000;
  prefix = e.timeStamp - lastKeyTime > 1000 || cycle ? key : prefix + key;
  lastKeyTime = e.timeStamp;
  const choices = $$(".entry").filter(el => selectedItem(el.dataset.id).name.toLowerCase().startsWith(prefix));
  if (!choices.length) {signal(); return;}
  let next = cycle ? choices.findIndex(el => el.classList.contains("selected")) + 1 : 0;
  if (next === choices.length) {
    signal();
    if (p.restart !== "open") return;
    next = 0;
  }
  choices[next].focus();
  select(selectedItem(choices[next].dataset.id));
});

function filterMenu(anchor,k){
  const choices=Object.entries(filters[k]);
  const icons={folder:'folder',doc:'doc',slide:'slide',image:'image',pdf:'pdf'};
  const rows=choices.map(([v,t])=>[params.get(k)===v?'check':k==='type'?(icons[v]||'mime-'+v):null,t,()=>query(k,v)]);
  menu(anchor,rows);
  popup.className='filter-'+k;
  if(k==='owner'){
    popup.insertAdjacentHTML('afterbegin','<label class="people-search">'+icon("search")+'<input type="search" placeholder="Search for people and groups" aria-label="Search for people and groups"></label>');
    const input=$('input',popup);
    input.oninput=()=>$$('button',popup).forEach((el,i)=>{
      const u=people.find(u=>String(u.id)===choices[i][0]);
      el.hidden=!(el.textContent+' '+(u?.email||'')).toLowerCase().includes(input.value.toLowerCase());
    });
    for(const [i,el] of $$('button',popup).entries()){
      const person=people.find(u=>String(u.id)===choices[i][0]);
      el.insertAdjacentHTML('afterbegin',person?avatar(person):icon('group'));
    }
    input.focus();
  }
  if(k==='source')for(const [i,el] of $$('button',popup).entries()){
    el.insertAdjacentHTML('afterbegin','<img width="20" height="20" alt="" src="/static/official/'+choices[i][0]+'.svg">');
  }
  if(k==='days'){
    const buttons=$$('button',popup);
    let pending=params.get('days')||'';
    popup.innerHTML='<form class="date-filter">'+buttons.map((b,i)=>'<button type="button" value="'+choices[i][0]+'">'+b.innerHTML+(i===5?icon("right"):"")+'</button>').join('')+
      '<fieldset hidden><label>After<input type="date" name="after"></label><label>Before<input type="date" name="before"></label></fieldset><footer><button type="button" class="reset-date">Clear all</button><button type="button" class="cancel-date">Cancel</button><button class="apply-date">Apply</button></footer></form>';
    popup.onclick=null;
    const form=$('form',popup),range=$('fieldset',form);
    const refreshDates=()=>{
      range.hidden=pending!=='custom';
      for(const btn of $$('form>button',popup))btn.setAttribute('aria-pressed',btn.value===pending);
      $('.apply-date',form).disabled=(!pending&&!params.has('days'))||(!range.hidden&&(!form.after.value&&!form.before.value||form.after.value&&form.before.value&&form.after.value>form.before.value));
      $('.reset-date',form).disabled=!pending;
    };
    for(const n of ['after','before'])form[n].value=params.get(n)||'';
    for(const btn of $$('form>button',popup))btn.onclick=()=>{pending=btn.value;refreshDates()};
    $('.cancel-date',form).onclick=()=>popup.hidden=true;
    $('.reset-date',form).onclick=()=>{pending='';form.reset();refreshDates()};
    form.oninput=refreshDates;
    form.onsubmit=e=>{
      e.preventDefault();
      for(const n of ['after','before'])if(pending==='custom'&&form[n].value)params.set(n,form[n].value);else params.delete(n);
      query(k,pending);
    };
    refreshDates();
  }
  const rect=anchor.getBoundingClientRect();
  popup.style.top=rect.bottom+'px';
  popup.style.maxHeight=(innerHeight-rect.bottom-8)+'px';
  popup.style.left=Math.max(4,Math.min(rect.left,innerWidth-popup.offsetWidth-10))+'px';
}
