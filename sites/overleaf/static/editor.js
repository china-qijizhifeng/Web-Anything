const base = "/api/project/" + project.id + "/";
const write = (act, d = {}) => post(base + act, d);
const cm = CodeMirror($("#code"), {
  mode: "stex",
  lineNumbers: true,
  lineWrapping: true,
  indentUnit: 2,
  tabSize: 2,
  extraKeys: {
    "Ctrl-Enter": compileDoc,
    "Cmd-Enter": compileDoc,
    "Ctrl-S": flush,
    "Cmd-S": flush,
    "Ctrl-B": () => wrap("textbf"),
    "Cmd-B": () => wrap("textbf"),
    "Ctrl-I": () => wrap("emph"),
    "Cmd-I": () => wrap("emph"),
    "Ctrl-F": findText,
    "Cmd-F": findText,
  },
});
let current,
  dirty = false,
  saveTimer,
  autoTimer,
  saving = Promise.resolve(),
  ascending = true,
  folderTarget = null;
const closed = new Set(files.filter((f) => f.folder).map((f) => f.id));
const file = (id) => files.find((f) => f.id === id);
function pathOf(f) {
  return f.parent ? pathOf(file(f.parent)) + "/" + f.name : f.name;
}
function flush() {
  clearTimeout(saveTimer);
  if (!dirty) return saving;
  dirty = false;
  const id = String(current.id),
    content = cm.getValue();
  current.content = content;
  saving = saving
    .catch(() => {})
    .then(() => write("save", { id, content }))
    .then(() => {
      if (!dirty) $("#saved").textContent = "Saved";
    })
    .catch((err) => {
      dirty = true;
      $("#saved").textContent = "Save failed";
      throw err;
    });
  return saving;
}
addEventListener("pagehide", flush);
cm.on("change", (_, change) => {
  if (change.origin === "setValue") return;
  dirty = true;
  $("#saved").textContent = "Saving…";
  clearTimeout(saveTimer);
  saveTimer = setTimeout(flush, 220);
  outline();
  if (project.auto) {
    clearTimeout(autoTimer);
    autoTimer = setTimeout(compileDoc, 1100);
  }
});
function clickButton(html, fn, title = "") {
  const b = document.createElement("button");
  b.innerHTML = html;
  b.onclick = fn;
  b.title = title;
  return b;
}
async function openFile(f, line) {
  if (!f || f.folder) return;
  if (current !== f) {
    await flush();
    current = f;
    cm.setValue(f.content);
    cm.clearHistory();
    $("#filetab").innerHTML =
      icon("file-text", 16) +
      "<span>" +
      escapeHTML(f.name) +
      "</span>" +
      icon("caret-down", 12);
    for (let x = f; x.parent; x = file(x.parent)) closed.delete(x.parent);
    visual(false);
    outline();
    tree();
  }
  if (line !== undefined) {
    cm.setCursor(line, 0);
    cm.scrollIntoView({ line, ch: 0 }, 110);
    cm.focus();
  }
}
function tree() {
  const root = $("#tree");
  root.replaceChildren();
  function add(parent, level) {
    const items = files
      .filter((f) => f.parent === parent)
      .sort((a, b) => (ascending ? 1 : -1) * a.name.localeCompare(b.name));
    for (const f of items) {
      const row = document.createElement("div");
      row.className = "file" + (current?.id === f.id ? " active" : "");
      row.style.paddingLeft = level * 12 + "px";
      row.oncontextmenu = (e) => {
        e.preventDefault();
        fileMenu(row, f);
      };
      const toggle = () => {
        if (!f.folder) return openFile(f);
        closed.has(f.id) ? closed.delete(f.id) : closed.add(f.id);
        tree();
      };
      const name = clickButton(
        icon(
          f.folder
            ? closed.has(f.id)
              ? "folder"
              : "folder-open"
            : f.name.endsWith(".bib")
              ? "book-open"
              : "file-text",
        ) +
          "<span>" +
          escapeHTML(f.name) +
          "</span>",
        toggle,
        pathOf(f),
      );
      const options = clickButton(
        icon("dots-three-vertical", 16),
        () => fileMenu(options, f),
        "File options",
      );
      row.append(name, options);
      root.append(row);
      if (f.folder && !closed.has(f.id)) add(f.id, level + 1);
    }
  }
  add(null, 0);
}
function sortFiles() {
  ascending = !ascending;
  tree();
}
function outline() {
  const el = $("#outline");
  el.replaceChildren();
  cm.getValue()
    .split("\n")
    .forEach((line, i) => {
      const m = line.match(/^\s*\\(chapter|(?:sub){0,2}section)\*?\{(.+?)\}/);
      if (!m) return;
      const level = m[1].split("sub").length - 1;
      const btn = clickButton(
        icon("caret-down", 12) + "<span>" + escapeHTML(m[2]) + "</span>",
        () => openFile(current, i),
        m[2],
      );
      btn.style.paddingLeft = 12 + level * 24 + "px";
      el.append(btn);
    });
  if (!el.children.length) el.textContent = "No sections found";
}
function toggleTree() {
  $("#split").classList.toggle(innerWidth <= 860 ? "showTree" : "noTree");
  cm.refresh();
}
function toggleSection(s) {
  $(s).hidden = !$(s).hidden;
  cm.refresh();
}
function newMenu(el, parent = null) {
  menu(el, {
    "New file": () => newFile(parent),
    "New folder": () => newFile(parent, true),
    "Upload file": () => {
      folderTarget = parent;
      $("#upload").click();
    },
  });
}
async function fileAction(action, f, extra = {}) {
  await flush();
  const r = await write(action, { id: String(f?.id || ""), ...extra });
  const prev = current.id;
  if (action === "new" && extra.parent) closed.delete(Number(extra.parent));
  files = r.files;
  project.main = r.main;
  const next =
    action === "new" && !file(Number(r.id)).folder
      ? file(Number(r.id))
      : file(prev) || files.find((x) => pathOf(x) === project.main);
  if (next.id === prev) {
    current = next;
    $("#filetab span").textContent = next.name;
  } else await openFile(next);
  tree();
}
function newFile(parent = null, folder = false) {
  ask(
    folder ? "New folder" : "New file",
    folder ? "Folder name" : "File name",
    "",
    "Create",
    (name) =>
      fileAction("new", null, { name, folder, parent: String(parent || "") }),
  );
}
$("#upload").onchange = async (e) => {
  const f = e.target.files[0];
  if (!f) return;
  e.target.value = "";
  if (f.size > 1500000) return toast("Choose a text file under 1.5 MB");
  const content = await f.text();
  if (content.includes("\x00")) return toast("Choose a text file");
  await fileAction("new", null, {
    name: f.name,
    content,
    parent: String(folderTarget || ""),
  });
};
function fileMenu(el, f) {
  const options = {};
  if (f.folder)
    Object.assign(options, {
      "New file": () => newFile(f.id),
      "New folder": () => newFile(f.id, true),
      "Upload file": () => {
        folderTarget = f.id;
        $("#upload").click();
      },
    });
  if (f.name.endsWith(".tex"))
    options["Set as main document"] = async () => {
      await fileAction("main", f);
      toast("Main document updated");
    };
  options.Rename = () =>
    ask(
      "Rename",
      f.folder ? "Folder name" : "File name",
      f.name,
      "Rename",
      (name) => fileAction("rename-file", f, { name }),
    );
  options.Delete = () =>
    confirmAction(
      "Delete " + (f.folder ? "folder" : "file") + "?",
      pathOf(f),
      "Delete",
      () => fileAction("delete-file", f),
    );
  menu(el, options);
}
function renameProject() {
  ask(
    "Rename project",
    "Project name",
    project.name,
    "Rename",
    async (name) => {
      await write("rename", { name });
      project.name = name;
      $("#projectName b").textContent = name;
      document.title = name + " - Overleaf";
    },
  );
}
function layout(type) {
  $("#split").dataset.layout = type;
  cm.refresh();
}
function layoutMenu(el) {
  menu(el, {
    "Side by side": () => layout("split"),
    "Editor only": () => layout("source"),
    "PDF only": () => layout("pdf"),
    "Toggle file tree": toggleTree,
  });
}
function editorMenu(el, key) {
  const choices = {
    File: {
      "New file": () => newFile(),
      "New folder": () => newFile(null, true),
      "Upload file": () => {
        folderTarget = null;
        $("#upload").click();
      },
      "Rename project": renameProject,
      "Download source": async () => {
        await flush();
        location.href = location.pathname + "/download";
      },
      "Download PDF": location.pathname + "/output.pdf",
      "Back to projects": "/project",
    },
    Edit: {
      Undo: () => cm.undo(),
      Redo: () => cm.redo(),
      "Find and replace": findText,
      "Search in project": searchProject,
      "Select all": () => cm.execCommand("selectAll"),
    },
    Insert: {
      Citation: citations,
      Equation: equation,
      Table: () =>
        insert(
          "\\begin{table}\n\\caption{Results}\n\\begin{tabular}{lr}\nMethod & Score \\\\\nBaseline & 0.82 \\\\\n\\end{tabular}\n\\end{table}",
        ),
      Section: () => wrap("section"),
      "Bulleted list": () =>
        insert("\\begin{itemize}\n  \\item First item\n\\end{itemize}"),
    },
    Format: {
      Bold: () => wrap("textbf"),
      Italic: () => wrap("emph"),
      Underline: () => wrap("underline"),
      Monospace: () => wrap("texttt"),
    },
    Help: helpLinks,
  };
  if (key === "View") return layoutMenu(el);
  menu(el, choices[key]);
}
function sections(el) {
  menu(el, {
    Section: () => wrap("section"),
    Subsection: () => wrap("subsection"),
    Subsubsection: () => wrap("subsubsection"),
  });
}
function insert(text) {
  if (cm.getOption("readOnly"))
    return toast("Switch to Editing to make changes.");
  visual(false);
  cm.replaceSelection(text, "end");
  cm.focus();
}
function wrap(cmd) {
  const val = cm.getSelection() || "Text";
  insert("\\" + cmd + "{" + val + "}");
  const end = cm.indexFromPos(cm.getCursor()) - 1;
  cm.setSelection(cm.posFromIndex(end - val.length), cm.posFromIndex(end));
}
function equation() {
  insert(
    "\\begin{equation}\n  " +
      (cm.getSelection() || "E = mc^2") +
      "\n\\end{equation}",
  );
}
function citations() {
  const keys = new Set();
  for (const f of files.filter((f) => f.name.endsWith(".bib")))
    for (const m of f.content.matchAll(/@\w+\s*\{([^,]+)/g)) keys.add(m[1]);
  for (const ref of refs) keys.add(ref.citekey);
  modal(
    "Insert citation",
    '<label>Citation key<input name="key" list="keys" required value="' +
      escapeHTML([...keys][0]) +
      '"></label><datalist id="keys">' +
      [...keys].map((k) => "<option>" + escapeHTML(k) + "</option>").join("") +
      "</datalist>" +
      refs
        .map((r) => "<p>" + escapeHTML(r.citekey + " · " + r.title) + "</p>")
        .join(""),
    "Insert",
    async ({ key }) => {
      const ref = refs.find((r) => r.citekey === key);
      if (
        ref &&
        !files.some(
          (f) => f.name.endsWith(".bib") && f.content.includes("{" + key + ","),
        )
      ) {
        await flush();
        const bib = files.find((f) => f.name.endsWith(".bib"));
        const extra =
          "\n@article{" +
          key +
          ",\n title={" +
          ref.title +
          "},\n author={" +
          ref.author +
          "},\n year={" +
          ref.year +
          "}\n}\n";
        if (bib) {
          bib.content += extra;
          await write("save", { id: String(bib.id), content: bib.content });
          if (current === bib) cm.setValue(bib.content);
        } else {
          const target = current.id;
          await fileAction("new", null, {
            name: "references.bib",
            content: extra,
          });
          await openFile(file(target));
        }
      }
      insert("\\cite{" + key + "}");
    },
  );
}
function readOnly(v) {
  cm.setOption("readOnly", v);
  $("#editing").innerHTML =
    icon(v ? "eye" : "pencil-simple", 14) +
    (v ? " Viewing" : " Editing") +
    icon("caret-down", 12);
}
function findText() {
  $("#find").hidden = false;
  $("#find input").focus();
}
function findNext() {
  const q = $("#find input").value;
  if (!q) return;
  let cursor = cm.getSearchCursor(q, cm.getCursor("to"), true);
  if (!cursor.findNext()) {
    cursor = cm.getSearchCursor(q, null, true);
    if (!cursor.findNext()) return toast("No matches");
  }
  cm.setSelection(cursor.from(), cursor.to());
  cm.scrollIntoView(cursor.from());
}
function replaceText() {
  if (cm.getSelection() === $("#find input").value)
    insert($$("#find input")[1].value);
  findNext();
}
$("#find input").onkeydown = (e) => {
  if (e.key === "Enter") findNext();
};
function searchProject() {
  drawer(
    "Search in project",
    '<input placeholder="Search files" type="search"><div id="hits"></div>',
  );
  const input = $("#drawer input");
  input.focus();
  input.oninput = () => {
    const q = input.value.toLowerCase(),
      hits = $("#hits");
    hits.replaceChildren();
    if (!q) return;
    for (const f of files)
      (current === f ? cm.getValue() : f.content)
        .split("\n")
        .forEach((line, i) => {
          if (line.toLowerCase().includes(q))
            hits.append(
              clickButton(
                escapeHTML(f.name + " · " + (i + 1) + " " + line),
                () => {
                  closeDrawer();
                  openFile(f, i);
                },
              ),
            );
        });
    if (!hits.children.length) hits.textContent = "No matches";
  };
}
function stats() {
  const text = cm.getValue().replace(/\\[a-zA-Z]+|[{}]/g, "");
  modal(
    "Writing statistics",
    "<p>" +
      escapeHTML(current.name) +
      "</p><p>Words: " +
      (text.match(/\S+/g) || []).length +
      "</p><p>Characters: " +
      text.length +
      "</p><p>Lines: " +
      cm.lineCount() +
      "</p>",
  );
}
function editorSettings() {
  const opts = files
    .filter((f) => f.name.endsWith(".tex"))
    .map(
      (f) =>
        '<option value="' +
        f.id +
        '" ' +
        (pathOf(f) === project.main ? "selected" : "") +
        ">" +
        escapeHTML(pathOf(f)) +
        "</option>",
    );
  modal(
    "Project settings",
    '<label>Main document<select name="main">' +
      opts.join("") +
      '</select></label><label><input name="auto" type="checkbox" ' +
      (project.auto ? "checked" : "") +
      "> Auto compile</label>",
    "Save",
    async (d) => {
      await fileAction("main", file(Number(d.main)));
      if (!!project.auto !== !!d.auto) await toggleAuto();
    },
  );
}
function typeset(root, doc) {
  root.innerHTML = doc.html;
  for (const span of root.querySelectorAll(".formula")) {
    try {
      katex.render(span.textContent, span, {
        displayMode: span.classList.contains("display"),
        strict: "ignore",
      });
    } catch (e) {
      if (!doc.logs.includes(e.message)) doc.logs.push(e.message);
      span.style.color = "firebrick";
    }
  }
}
function draw(doc = output) {
  const pages = $("#pages");
  pages.replaceChildren();
  const src = document.createElement("div");
  typeset(src, doc);
  function page() {
    const p = document.createElement("article");
    p.className = "paper";
    pages.append(p);
    p.dataset.page = pages.children.length;
    return p;
  }
  let paper = page();
  for (const node of [...src.children]) {
    if (node.tagName === "HR") {
      paper = page();
      continue;
    }
    paper.append(node);
    if (paper.offsetHeight > 1124 && paper.children.length > 1) {
      const prev = node.previousElementSibling;
      paper = page();
      if (
        (node.tagName === "TABLE" && prev?.tagName === "CENTER") ||
        /^H[2-4]$/.test(prev?.tagName)
      )
        paper.append(prev);
      paper.append(node);
    }
  }
  $(".pdfbar .tool").classList.toggle("warn", !!doc.logs.length);
  setScale();
}
function setScale() {
  $("#scale").textContent = project.zoom + "%";
  $("#pages").style.setProperty(
    "--scale",
    (Math.max(0.19, ($("#pages").clientWidth - 24) / 794) * project.zoom) / 100,
  );
}
async function zoom(delta) {
  project.zoom = Math.min(200, Math.max(50, project.zoom + delta));
  setScale();
  await write("zoom", { zoom: String(project.zoom) });
}
async function toggleAuto() {
  await write("auto");
  project.auto = 1 - project.auto;
}
function compileOptions(el) {
  menu(el, {
    [project.auto ? "Turn off auto compile" : "Turn on auto compile"]:
      toggleAuto,
    "Project settings": editorSettings,
    "Recompile from scratch": compileDoc,
  });
}
async function compileDoc() {
  const btn = $("#recompile");
  btn.disabled = true;
  btn.textContent = "Compiling…";
  clearTimeout(autoTimer);
  try {
    await flush();
    output = await write("compile");
    draw();
    if (!$("#visual").hidden) typeset($("#visual"), output);
    if ($("#split").dataset.layout === "source") layout("split");
    if (
      !$("#drawer").hidden &&
      $("#drawer h2").textContent === "Logs and output files"
    )
      logs();
  } finally {
    btn.disabled = false;
    btn.textContent = "Recompile";
  }
}
async function visual(on) {
  $("#visual").hidden = !on;
  $("#code").hidden = on;
  $$(".codeSwitch button").forEach((el, i) =>
    el.classList.toggle("green", !!i === on),
  );
  if (on) {
    await compileDoc();
    typeset($("#visual"), output);
  } else cm.refresh();
}
function drawer(title, html) {
  const el = $("#drawer");
  el.classList.remove("left");
  el.hidden = false;
  el.innerHTML =
    '<div class="row"><h2>' +
    title +
    '</h2><button title="Close" onclick="closeDrawer()">' +
    icon("x") +
    "</button></div>" +
    html;
}
function closeDrawer() {
  $("#drawer").hidden = true;
  draw();
}
function logs() {
  drawer(
    "Logs and output files",
    "<h3>" +
      output.logs.length +
      " warnings</h3>" +
      output.logs.map((x) => "<p>" + escapeHTML(x) + "</p>").join("") +
      "<h3>Compiler output</h3><pre>" +
      escapeHTML(output.inputs.join("\n")) +
      "</pre><p>" +
      $("#pages").children.length +
      ' pages typeset</p><a class="link" href="' +
      location.pathname +
      '/output.pdf">Download PDF</a>',
  );
}
const dateTime = (t) => new Date(t * 1000).toLocaleString();
async function review(all = false) {
  const r = await api(base + "comments");
  drawer(
    "Review comments",
    '<form id="comment"><textarea name="body" rows="3" required maxlength="320" placeholder="Add a comment"></textarea><button class="green">Comment</button></form><button class="link" onclick="review(' +
      !all +
      ')">' +
      (all ? "Hide resolved" : "Show resolved") +
      "</button>" +
      r.items
        .filter((c) => all || !c.resolved)
        .map(
          (c) =>
            '<div class="note"><b>' +
            escapeHTML(c.author) +
            "</b><br><small>" +
            escapeHTML(c.filename) +
            " · Line " +
            escapeHTML(c.line) +
            " · " +
            dateTime(c.stamp) +
            "</small><p>" +
            escapeHTML(c.body) +
            '</p><button class="link" onclick="resolveComment(' +
            c.id +
            "," +
            all +
            ')">' +
            (c.resolved ? "Reopen" : "Resolve") +
            "</button></div>",
        )
        .join(""),
  );
  $("#comment").onsubmit = async (e) => {
    e.preventDefault();
    await write("comment", {
      body: $("#comment textarea").value,
      filename: pathOf(current),
      line: String(cm.getCursor().line + 1),
    });
    review(all);
  };
}
async function resolveComment(id, all) {
  await write("resolve", { id: String(id) });
  review(all);
}
async function historyPanel() {
  const r = await api(base + "history");
  drawer(
    "History",
    r.items
      .map(
        (h, i) =>
          '<div class="note"><b>' +
          dateTime(h.stamp) +
          "</b><p>Version " +
          (r.items.length - i) +
          " · " +
          escapeHTML(h.main) +
          '</p><button class="link" onclick="version(' +
          h.id +
          ')">Preview</button> <button class="link" onclick="restore(' +
          h.id +
          ')">Restore</button></div>',
      )
      .join(""),
  );
}
async function version(id) {
  draw(await api(base + "version?id=" + id));
  $("#drawer").classList.add("left");
}
function restore(id) {
  confirmAction(
    "Restore this version?",
    "Your current files will be saved to history.",
    "Restore",
    async () => {
      await flush();
      await write("restore", { id: String(id) });
      reload();
    },
  );
}
async function share() {
  const r = await api(base + "share");
  modal(
    "Share project",
    field("Email address", "email", "", "email") +
      '<select name="permission"><option>Can edit</option><option>Can review</option><option>Can view</option></select><h3>Who has access</h3><p>' +
      escapeHTML(project.owner) +
      ' (Owner)</p><div id="members"></div><label>Link sharing<select id="sharing"><option>Off</option><option>View</option><option>Edit</option></select></label><input readonly id="shareLink" hidden>',
    "Share",
    async (d) => {
      await write("invite", d);
      await share();
    },
  );
  for (const m of r.members) {
    const row = document.createElement("div");
    row.className = "row";
    row.textContent = m.email;
    const role = document.createElement("select");
    for (const value of ["Can view", "Can review", "Can edit"])
      role.add(new Option(value, value));
    role.value = m.permission;
    role.onchange = () =>
      write("invite", { email: m.email, permission: role.value });
    row.append(role);
    row.append(
      clickButton("Remove", async () => {
        await write("revoke", { email: m.email });
        share();
      }),
    );
    row.lastChild.type = "button";
    $("#members").append(row);
  }
  const select = $("#sharing"),
    link = $("#shareLink");
  function refresh() {
    link.hidden = select.value === "Off";
    link.value = r.link ? location.origin + "/read/" + r.link : "";
  }
  select.value = r.sharing;
  refresh();
  select.onchange = async () => {
    r.link = (await write("share", { sharing: select.value })).link;
    refresh();
  };
}
function resize(id, fn) {
  $(id).onpointerdown = (e) => {
    const target = e.currentTarget;
    target.setPointerCapture(e.pointerId);
    target.onpointermove = (ev) => {
      fn(ev);
      cm.refresh();
    };
    target.onlostpointercapture = () => (target.onpointermove = null);
  };
}
resize("#treeHandle", (e) =>
  $("#split").style.setProperty(
    "--tree",
    Math.max(150, Math.min(innerWidth * 0.36, e.clientX - 40)) + "px",
  ),
);
resize(
  "#verticalHandle",
  (e) =>
    ($("#tree").style.flexBasis =
      Math.max(50, Math.min(innerHeight - 210, e.clientY - 80)) + "px"),
);
resize("#previewHandle", (e) =>
  $("#split").style.setProperty(
    "--source",
    Math.max(
      0.2,
      Math.min(
        0.8,
        (e.clientX - $("#sourcePane").offsetLeft) /
          (innerWidth - $("#sourcePane").offsetLeft),
      ),
    ),
  ),
);
new ResizeObserver(setScale).observe($("#pages"));
openFile(
  files.find((f) => pathOf(f) === project.main) || files.find((f) => !f.folder),
);
draw();
function checkWriting() {
  drawer(
    "Writing suggestions",
    "<p>Repeated words and long sentences in " +
      escapeHTML(current.name) +
      '</p><div id="hits"></div>',
  );
  const hits = $("#hits");
  cm.getValue()
    .split("\n")
    .forEach((line, n) => {
      if (/^\s*%/.test(line)) return;
      const repeat = line.match(/\b([a-z]+)\s+\1\b/i);
      const long = line
        .split(/[.!?]/)
        .find((s) => s.trim().split(/\s+/).length > 35);
      const tip = repeat
        ? "Repeated word “" + repeat[1] + "”"
        : long
          ? "Consider splitting this sentence."
          : "";
      if (tip)
        hits.append(
          clickButton(escapeHTML("Line " + (n + 1) + " · " + tip), () => {
            closeDrawer();
            openFile(current, n);
          }),
        );
    });
  if (!hits.children.length)
    hits.textContent = "No repeated words or sentences over 35 words found.";
}
