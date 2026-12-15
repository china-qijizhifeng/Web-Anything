const projectById = (id) => projects.find((p) => p.id === id);
const projectPost = (id, act, payload) =>
  post("/api/project/" + id + "/" + act, payload);
async function dismissPromo() {
  await post("/api/account/promo");
  $(".promo").remove();
}
function newTag() {
  ask("New tag", "Tag name", "", "Create", (name) =>
    post("/api/tags/create", { name }).then(reload),
  );
}
function tagMenu(el, tid) {
  const id = String(tid),
    t = tags.find((t) => t.id === tid);
  menu(el, {
    "Rename tag": () =>
      ask("Rename tag", "Tag name", t.name, "Rename", (name) =>
        post("/api/tags/rename", { name, id }).then(reload),
      ),
    "Delete tag": () =>
      confirmAction("Delete tag", t.name, "Delete", async () => {
        await post("/api/tags/delete", { id });
        location.href = "/project";
      }),
  });
}
function refAction(id, action) {
  post("/api/refs/" + action, { id: String(id) }).then(() => {
    document.querySelector('[data-ref="'+id+'"]')?.remove();
    const tab = document.querySelector(".tabs button:last-child");
    if (tab) tab.textContent = "References (" + $$(".reference").length + ")";
  });
}
function newRef() {
  modal(
    "Add reference",
    field("Title", "title") +
      field("Author", "author") +
      field("Year", "year") +
      field("Citation key", "key"),
    "Add",
    (d) => post("/api/refs/add", d).then(reload),
  );
}
function showRefs(show) {
  $("#refs").hidden = !show;
  $("#projects").hidden = show;
  $$(".tabs button").forEach((b, i) =>
    b.classList.toggle("chosen", !!i === show),
  );
  $(".search input").placeholder =
    "Search in trashed " + (show ? "references" : "projects") + "...";
  filterRows();
}
function filterRows() {
  const q = $(".search input").value.toLowerCase();
  for (const el of $$("tbody tr,.reference"))
    el.hidden = !el.textContent.toLowerCase().includes(q);
  $(".count").textContent =
    "Showing " +
    $$("tbody tr:not([hidden])").length +
    " out of " +
    projects.length +
    " projects.";
  updateSelection();
}
let sortKey = "modified",
  descending = true;
function sortRows(key, btn) {
  descending = key === sortKey ? !descending : false;
  sortKey = key;
  $$("th svg").forEach((e) => e.remove());
  btn.insertAdjacentHTML(
    "beforeend",
    icon(descending ? "arrow-down" : "arrow-up", 16),
  );
  const list = $$("tbody tr").sort(
    (a, b) =>
      String(projectById(a.dataset.id)[key]).localeCompare(
        String(projectById(b.dataset.id)[key]),
        "en",
        { numeric: true },
      ) * (descending ? -1 : 1),
  );
  $("tbody").append(...list);
}
function selection() {
  return $$("tbody tr:not([hidden]) input:checked").map(
    (el) => el.closest("tr").dataset.id,
  );
}
function updateSelection() {
  const ids = selection(),
    all = $$("tbody tr:not([hidden])").length;
  $("#checkall").checked = all > 0 && ids.length === all;
  $("#checkall").indeterminate = !!ids.length && ids.length < all;
  const batch = $("#batch");
  batch.hidden = !ids.length || $("#projects").hidden;
  batch.textContent = ids.length + " selected ";
  const actions =
    view === "trashed"
      ? ["Restore", "Delete forever"]
      : ["Tags", view === "archived" ? "Unarchive" : "Archive", "Trash"];
  if (ids.length === 1 && view !== "trashed")
    actions.unshift("Rename", "Make a copy", "Download source");
  for (const act of actions) {
    let b = document.createElement("button");
    b.textContent = act;
    b.onclick = () => projectAction(null, act, ids);
    batch.append(b);
  }
}
function selectOne(id, on) {
  updateSelection();
  return projectPost(id, "select", { on });
}
function bulkSelect(on) {
  for (const el of $$("tbody tr:not([hidden]) input")) {
    el.checked = on;
    el.onchange();
  }
}
function projectAction(el, act, ids) {
  ids = ids || [el.closest("tr").dataset.id];
  const id = ids[0],
    p = projectById(id);
  if (act === "Rename")
    return ask("Rename project", "Project name", p.name, "Rename", (name) =>
      projectPost(id, "rename", { name }).then(reload),
    );
  if (act === "Make a copy")
    return ask(
      "Copy project",
      "Project name",
      p.name + " (Copy)",
      "Copy",
      (name) => post("/api/projects", { name, copy: id }).then(reload),
    );
  if (act === "Download source") {
    location.href = "/project/" + id + "/download";
    return;
  }
  if (act === "Tags") {
    const mixed = new Set();
    modal(
      "Project tags",
      tags
        .map(
          (t) =>
            '<label class="check"><input type="checkbox" name="' +
            t.id +
            '" ' +
            (ids.every((i) => projectById(i).tags.includes(t.id))
              ? "checked"
              : "") +
            ">" +
            escapeHTML(t.name) +
            "</label>",
        )
        .join("") + '<label>New tag<input name="new"></label>',
      "Apply",
      async (data) => {
        if (data.new) {
          let r = await post("/api/tags/create", { name: data.new });
          tags.push(r);
          data[r.id] = "on";
        }
        for (const project of ids)
          for (const t of tags) {
            if (mixed.has(t.id)) continue;
            const on = !!data[t.id];
            if (on !== projectById(project).tags.includes(t.id))
              await post("/api/tags/assign", { project, id: String(t.id), on });
          }
        reload();
      },
    );
    for (const tag of tags) {
      const box = $('#modal input[name="' + tag.id + '"]');
      if (
        !box.checked &&
        ids.some((i) => projectById(i).tags.includes(tag.id))
      ) {
        box.indeterminate = true;
        mixed.add(tag.id);
        box.onchange = () => mixed.delete(tag.id);
      }
    }
    return;
  }
  const run = async () => {
    for (const i of ids)
      await projectPost(i, act === "Delete forever" ? "delete" : "status", {
        status:
          act === "Archive"
            ? "archived"
            : act === "Trash"
              ? "trashed"
              : "active",
      });
    reload();
  };
  if (["Trash", "Delete forever"].includes(act))
    confirmAction(
      act === "Trash" ? "Move to trash?" : "Delete forever?",
      ids.map((i) => projectById(i).name).join(", "),
      act,
      run,
    );
  else run();
}
filterRows();
