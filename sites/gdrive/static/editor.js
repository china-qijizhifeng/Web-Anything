"use strict";
const f = state.item,
  kind = f.kind,
  content = state.content,
  titleField = $("#title"),
  saved = $("#saved");
let rotation = content.rotation,
  zoom = 1,
  read = () => content.body,
  draw = () => {},
  dirty = false,
  pending = Promise.resolve(),
  debounce;
const controls = {
  download: async () => {
    await flush();
    location.assign("/media/" + f.id + "?download=1");
  },
  exit: async () => {
    await flush();
    goBack();
  },
  save: async () => {
    await flush();
    toast("Saved to Drive");
  },
  share: async () => {
    await flush();
    share(f);
  },
  star: async () => {
    const result = await mutate(f, "star"),
      b = $("[data-action=star]");
    b.classList.toggle("is-starred", !!result.starred);
    b.setAttribute("aria-pressed", String(!!result.starred));
    b.innerHTML = icon(result.starred ? "starredOn" : "starred");
    b.title = result.starred ? "Remove from Starred" : "Add to Starred";
    b.setAttribute("aria-label", b.title);
  },
};
function changed() {
  dirty = true;
  saved.textContent = "Saving…";
  clearTimeout(debounce);
  debounce = setTimeout(flush, 230);
}
function flush() {
  clearTimeout(debounce);
  if (!dirty) return pending;
  dirty = false;
  const title = titleField.value.trim() || f.name,
    body = read(),
    angle = rotation;
  pending = pending
    .catch(() => {})
    .then(async () => {
      if (title !== f.name) {
        await mutate(f, "rename", { name: title });
        f.name = title;
        document.title = title + " - Google Drive";
      }
      if (body !== content.body || angle !== content.rotation) {
        await mutate(f, "save", { body, rotation: angle });
        content.body = body;
        content.rotation = angle;
      }
      if (!dirty) saved.textContent = "Saved to Drive";
    })
    .catch((e) => {
      dirty = true;
      saved.textContent = "Save failed";
      throw e;
    });
  return pending;
}
titleField.oninput = changed;
titleField.onkeydown = (e) => {
  if (e.key === "Enter") titleField.blur();
};
titleField.onblur = () => {
  if (!titleField.value.trim()) titleField.value = f.name;
  flush();
};
document.addEventListener("visibilitychange", () => {
  if (document.hidden) flush();
});
window.addEventListener("pagehide", flush);
controls.copy = async () => {
  await flush();
  const copy = await mutate(f, "copy");
  location.assign(pathFor(copy));
};
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-do],[data-action]");
  if (!e.target.closest(".filemenu") || b) $(".filemenu").open = false;
  if (b) controls[b.dataset.do || b.dataset.action]?.();
});
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key === "s") {
    e.preventDefault();
    controls.save();
  }
});
mutate(f, "open");
function adjust(delta) {
  zoom = Math.min(2.5, Math.max(0.4, Math.round((zoom + delta) * 10) / 10));
  $("#zoom").textContent = Math.round(zoom * 100) + "%";
  draw();
}
controls.smaller = () => adjust(-0.1);
controls.larger = () => adjust(0.1);

if (kind === "doc") {
  const paper = $("#paper"),
    template = document.createElement("template");
  // Only the formatting elements the editor can produce may enter the document.
  template.innerHTML = content.body;
  const allowed = new Set("P BR DIV SPAN B I U STRONG EM H1 H2 H3 UL OL LI".split(" "));
  for (const el of $$("*", template.content)) {
    if (!allowed.has(el.tagName)) el.remove();
    else for (const a of [...el.attributes]) el.removeAttribute(a.name);
  }
  paper.append(template.content);
  paper.onpaste = (e) => {
    e.preventDefault();
    document.execCommand("insertText", false, e.clipboardData.getData("text/plain"));
  };
  paper.ondrop = (e) => e.preventDefault();
  paper.oninput = changed;
  read = () => paper.innerHTML;
  draw = () => (paper.style.zoom = zoom);
  for (const b of $$("[data-format]")) {
    b.onmousedown = (e) => e.preventDefault();
    b.onclick = () => {
      paper.focus();
      document.execCommand(b.dataset.format);
      changed();
    };
  }
  $("#style").onchange = (e) => {
    paper.focus();
    document.execCommand("formatBlock", false, e.target.value);
    changed();
  };
}
if (kind === "text") {
  read = () => $("#text").value;
  $("#text").oninput = changed;
}
if (kind === "sheet") {
  const table = $("#sheet"),
    formula = $("#formula"),
    data = JSON.parse(content.body);
  const letter = (c) => String.fromCharCode(c + 65);
  let rowCount = Math.max(40, data.length),
    colCount = Math.max(12, ...data.map((r) => r.length)),
    r = 0,
    c = 0;
  const raw = (i, j) => data[i]?.[j] ?? "";
  function calculate(i, j, seen = new Set()) {
    const value = raw(i, j);
    if (!value.startsWith("=")) return value;
    const key = i + ":" + j;
    if (seen.has(key) || seen.size > 50) return "#REF!";
    const visited = new Set([...seen, key]);
    const number = (a, b) => Number(calculate(a, b, visited));
    const source = value.slice(1).toUpperCase().replace(/\s/g, "");
    const range = source.match(/^(SUM|AVERAGE|MIN|MAX)\(([A-Z])(\d+):([A-Z])(\d+)\)$/);
    if (range) {
      const nums = [];
      for (let a = +range[3] - 1; a < Math.min(+range[5], data.length); a++)
        for (let b = range[2].charCodeAt(0) - 65; b <= range[4].charCodeAt(0) - 65; b++)
          if (raw(a, b) !== "") nums.push(number(a, b));
      const sum = nums.reduce((a, b) => a + b, 0);
      return { SUM: sum, AVERAGE: sum / nums.length, MIN: Math.min(...nums), MAX: Math.max(...nums) }[
        range[1]
      ];
    }
    const expression = source.replace(/([A-Z])(\d+)/g, (_, col, row) =>
      number(+row - 1, col.charCodeAt(0) - 65),
    );
    if (!/^-?\d+(?:\.\d+)?(?:[+*/-]-?\d+(?:\.\d+)?)*$/.test(expression)) return "#VALUE!";
    const parts = expression.match(/(?:^|[+*/-])-?\d+(?:\.\d+)?/g);
    let total = 0,
      term = Number(parts.shift());
    for (const piece of parts) {
      const val = Number(piece.slice(1));
      if (piece[0] === "*") term *= val;
      else if (piece[0] === "/") term /= val;
      else {
        total += term;
        term = piece[0] === "+" ? val : -val;
      }
    }
    return Number.isFinite(total + term) ? Number((total + term).toFixed(8)) : "#DIV/0!";
  }
  function update() {
    while (data.length <= r) data.push([]);
    while (data[r].length <= c) data[r].push("");
    data[r][c] = formula.value;
    changed();
  }
  function render() {
    table.innerHTML =
      "<thead><tr><th></th>" +
      Array.from({ length: colCount }, (_, j) => "<th>" + letter(j) + "</th>").join("") +
      "</tr></thead><tbody>" +
      Array.from(
        { length: rowCount },
        (_, i) =>
          "<tr><th>" +
          (i + 1) +
          "</th>" +
          Array.from(
            { length: colCount },
            (_, j) =>
              '<td><input aria-label="' +
              letter(j) +
              (i + 1) +
              '" value="' +
              esc(calculate(i, j)) +
              '"></td>',
          ).join("") +
          "</tr>",
      ).join("") +
      "</tbody>";
  }
  function recalc() {
    for (const input of $$("td input", table)) {
      const i = input.closest("tr").rowIndex - 1,
        j = input.parentNode.cellIndex - 1;
      if (document.activeElement !== input) input.value = calculate(i, j);
    }
  }
  table.addEventListener("focusin", (e) => {
    r = e.target.closest("tr").rowIndex - 1;
    c = e.target.parentNode.cellIndex - 1;
    $("#cellName").textContent = letter(c) + (r + 1);
    formula.value = e.target.value = raw(r, c);
  });
  table.oninput = (e) => {
    formula.value = e.target.value;
    update();
  };
  table.addEventListener("focusout", () => setTimeout(recalc));
  table.onkeydown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      table.rows[r + 2]?.cells[c + 1].firstChild.focus();
    }
  };
  formula.oninput = () => {
    update();
    recalc();
  };
  formula.onkeydown = (e) => {
    if (e.key === "Enter") formula.blur();
  };
  controls.addrow = () => {
    rowCount++;
    while (data.length < rowCount) data.push([]);
    render();
    table.rows[rowCount].cells[1].firstChild.focus();
    changed();
  };
  controls.addcol = () => {
    if (colCount >= 26) return toast("All 26 columns are visible");
    colCount++;
    while (data[0].length < colCount) data[0].push("");
    render();
    table.rows[1].cells[colCount].firstChild.focus();
    changed();
  };
  controls.deleteRow = () => {
    data.splice(r, 1);
    if (!data.length) data.push([]);
    rowCount = Math.max(1, rowCount - 1);
    r = Math.min(r, rowCount - 1);
    render();
    table.rows[r + 1].cells[c + 1].firstChild.focus();
    changed();
  };
  controls.sum = () => {
    if (!r) return toast("Select a cell below the numbers");
    formula.value = "=SUM(" + letter(c) + "1:" + letter(c) + r + ")";
    update();
    recalc();
  };
  render();
  formula.value = raw(0, 0);
  read = () => JSON.stringify(data);
}
if (kind === "slide") {
  const slides = JSON.parse(content.body),
    pages = $("#pages"),
    deck = $(".deck"),
    a = $("#headline"),
    b = $("#caption"),
    theme = $("#theme");
  let index = 0;
  function show(n) {
    index = Math.min(slides.length - 1, Math.max(n, 0));
    [a.value, b.value, theme.value] = slides[index];
    $("#slide").dataset.slide = theme.value;
    pages.innerHTML = slides
      .map(
        ([t, , color], i) =>
          `<button data-slide="${color}" class="${index === i ? "current" : ""}">${i + 1} &nbsp; ${esc(t)}</button>`,
      )
      .join("");
    $$("button", pages).forEach((el, i) => (el.onclick = () => show(i)));
    $("[data-do=removeSlide]").disabled = slides.length === 1;
  }
  a.oninput =
    b.oninput =
    theme.onchange =
      () => {
        slides[index] = [a.value, b.value, theme.value];
        $("#slide").dataset.slide = theme.value;
        const thumb = $(".current", pages);
        thumb.textContent = index + 1 + "  " + a.value;
        thumb.dataset.slide = theme.value;
        changed();
      };
  const insert = (s) => {
    slides.splice(index + 1, 0, s);
    show(index + 1);
    changed();
    a.focus();
  };
  controls.addslide = () => insert(["", "", theme.value]);
  controls.duplicate = () => insert([...slides[index]]);
  controls.removeSlide = () => {
    slides.splice(index, 1);
    show(index);
    changed();
  };
  controls.present = () => {
    deck.classList.add("present");
    a.readOnly = b.readOnly = true;
    toast("Use arrow keys to navigate · Esc to exit");
  };
  deck.onclick = () => {
    if (deck.classList.contains("present")) show(index + 1);
  };
  document.addEventListener("keydown", (e) => {
    if (!deck.classList.contains("present")) return;
    if (e.key === "Escape") {
      deck.classList.remove("present");
      a.readOnly = b.readOnly = false;
    }
    if (e.key === "ArrowRight" || e.key === " ") show(index + 1);
    if (e.key === "ArrowLeft") show(index - 1);
  });
  show(0);
  read = () => JSON.stringify(slides);
}
if (["pdf", "image"].includes(kind)) {
  const notes = $("#notes");
  read = () => $("textarea", notes).value;
  notes.oninput = changed;
  controls.notes = () => (notes.hidden = !notes.hidden);
  controls.rotate = () => {
    rotation = (rotation + 90) % 360;
    draw();
    changed();
  };
  if (kind === "image") {
    draw = () => {
      const img = $("#picture");
      const frame = img.parentElement,
        swapped = rotation % 180;
      const fullW = swapped ? img.naturalHeight : img.naturalWidth,
        fullH = swapped ? img.naturalWidth : img.naturalHeight;
      const scale = Math.min(2.2, zoom * Math.min((frame.clientWidth - 32) / fullW, (frame.clientHeight - 48) / fullH));
      if (!Number.isFinite(scale)) return;
      const w = fullW * scale,
        h = fullH * scale;
      img.style.width = img.naturalWidth * scale + "px";
      img.style.transform = "rotate(" + rotation + "deg)";
      img.style.margin = swapped ? (h - w) / 2 + "px " + (w - h) / 2 + "px" : "0";
    };
    $("#picture").onload = draw;
    new ResizeObserver(draw).observe($("#picture").parentElement);
    draw();
  } else {
    async function load() {
      const pdf = await import("/static/pdf/distfiles/pdf.min.mjs");
      pdf.GlobalWorkerOptions.workerSrc = "/static/pdf/distfiles/pdf.worker.min.mjs";
      const doc = await pdf.getDocument({
        url: "/media/" + f.id,
        standardFontDataUrl: location.origin + "/static/pdf/standard_fonts/",
        isEvalSupported: false,
      }).promise;
      const frame = $("#pdf").parentElement;
      let n = 1,
        version = 0;
      draw = async () => {
        const ticket = ++version;
        $("#page").textContent = n + " / " + doc.numPages;
        $("[data-do=prev]").disabled = n === 1;
        $("[data-do=next]").disabled = n === doc.numPages;
        const page = await doc.getPage(n);
        const angle = (page.rotate + rotation) % 360;
        const base = page.getViewport({scale: 1, rotation: angle});
        const fit = Math.min(1.3, Math.max(1, frame.clientWidth - 24) / base.width);
        const ratio = Math.max(1, Math.min(2, window.devicePixelRatio, 4096 / (Math.max(base.width, base.height) * fit * zoom)));
        const viewport = page.getViewport({scale: fit * zoom * ratio, rotation: angle});
        const canvas = document.createElement("canvas");
        canvas.width = viewport.width;
        canvas.height = viewport.height;
        canvas.style.width = viewport.width / ratio + "px";
        canvas.style.height = viewport.height / ratio + "px";
        canvas.id = "pdf";
        await page.render({ canvasContext: canvas.getContext("2d"), viewport }).promise;
        if (version === ticket) $("#pdf").replaceWith(canvas);
      };
      controls.prev = () => {
        n--;
        draw();
      };
      controls.next = () => {
        n++;
        draw();
      };
      await draw();
      let width = frame.clientWidth;
      new ResizeObserver(() => {
        if (width !== frame.clientWidth) {
          width = frame.clientWidth;
          draw();
        }
      }).observe(frame);
    }
    load().catch((e) => {
      saved.textContent = "Unable to preview PDF";
      toast(e.message);
    });
  }
}
