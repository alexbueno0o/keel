// The volume grid: move with the keyboard like a spreadsheet, edit in place, comment with F2.
(() => {
  "use strict";
  const grid = document.querySelector("[data-grid]");
  if (!grid) return;
  const editable = grid.dataset.editable === "true";
  const csrf = document.querySelector('meta[name="csrf"]').content;
  const rows = [...grid.tBodies[0].rows];
  const matrix = rows.map((row) => [...row.querySelectorAll("td.cell")]);
  const format = (n) => (n === null || n === "" || Number.isNaN(n) ? "" : Math.round(n).toLocaleString("en").replace(/,/g, "\u202f"));
  const percent = (now, base) => (base ? `${now >= base ? "+" : ""}${(((now - base) / base) * 100).toFixed(1)} %` : now ? "new" : "");
  const toast = (text, bad) => window.keel?.toast(text, bad);
  let current = null;

  const position = (cell) => {
    const r = matrix.findIndex((cells) => cells.includes(cell));
    return [r, matrix[r].indexOf(cell)];
  };
  const focus = (cell) => {
    if (!cell) return;
    current?.classList.remove("focused");
    current = cell;
    cell.classList.add("focused");
    cell.focus({ preventScroll: false });
  };
  const move = (dr, dc) => {
    if (!current) return focus(matrix[0]?.[0]);
    const [r, c] = position(current);
    const row = matrix[Math.max(0, Math.min(matrix.length - 1, r + dr))];
    focus(row[Math.max(0, Math.min(row.length - 1, c + dc))]);
  };

  const totals = (cell) => {
    const row = cell.closest("tr");
    const values = [...row.querySelectorAll("td.cell")].map((td) => Number(td.dataset.value || 0));
    const bases = [...row.querySelectorAll("td.cell")].map((td) => Number(td.dataset.base || 0));
    const sum = values.reduce((a, b) => a + b, 0), base = bases.reduce((a, b) => a + b, 0);
    row.querySelector("[data-row-total]").textContent = format(sum);
    const delta = row.querySelector("[data-row-delta]");
    delta.textContent = percent(sum, base);
    delta.className = `num delta ${sum > base ? "up" : sum < base ? "down" : ""}`;
    const year = cell.dataset.year;
    const column = [...grid.querySelectorAll(`td.cell[data-year="${year}"]`)].reduce((a, td) => a + Number(td.dataset.value || 0), 0);
    const header = grid.querySelector(`[data-total="${year}"]`);
    if (header) header.textContent = format(column);
    const grand = [...grid.querySelectorAll("td.cell")].reduce((a, td) => a + Number(td.dataset.value || 0), 0);
    document.querySelectorAll("[data-grand]").forEach((el) => (el.textContent = format(grand)));
  };

  const save = async (cell, raw) => {
    const value = raw.replace(/[\s\u202f,.]/g, "");
    if (value === (cell.dataset.value ?? "")) return;
    if (value !== "" && !/^\d+$/.test(value)) return toast("Write a whole number of vehicles.", true);
    const body = new FormData();
    body.append("volume", value);
    cell.classList.add("saving");
    const response = await fetch(`/forecast/volumes/${cell.dataset.id}`, { method: "POST", body, headers: { "X-CSRF-Token": csrf } });
    cell.classList.remove("saving");
    const data = await response.json().catch(() => ({ error: "That did not work." }));
    if (!response.ok) return toast(data.error || "That did not work.", true);
    cell.dataset.value = data.volume ?? "";
    cell.textContent = format(data.volume);
    cell.classList.toggle("changed", String(data.volume ?? "") !== String(data.base ?? ""));
    cell.classList.toggle("zero", data.volume === 0);
    cell.classList.remove("flash");
    void cell.offsetWidth;
    cell.classList.add("flash");
    totals(cell);
  };

  const edit = (cell, first = "") => {
    if (!editable || cell.classList.contains("ro") || cell.querySelector("input")) return;
    const input = document.createElement("input");
    input.className = "cell-input";
    input.inputMode = "numeric";
    input.value = first || cell.dataset.value || "";
    cell.textContent = "";
    cell.append(input);
    input.focus();
    if (!first) input.select();
    let done = false;
    const finish = async (commit, dr = 0, dc = 0) => {
      if (done) return;
      done = true;
      const value = input.value;
      input.remove();
      cell.textContent = format(cell.dataset.value === "" ? "" : Number(cell.dataset.value));
      focus(cell);
      if (commit) await save(cell, value);
      if (dr || dc) move(dr, dc);
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); finish(true, e.shiftKey ? -1 : 1, 0); }
      else if (e.key === "Tab") { e.preventDefault(); finish(true, 0, e.shiftKey ? -1 : 1); }
      else if (e.key === "Escape") { e.preventDefault(); finish(false); }
      e.stopPropagation();
    });
    input.addEventListener("blur", () => finish(true));
  };

  // Comments drawer.
  const drawer = document.querySelector("[data-drawer]");
  const list = drawer.querySelector("[data-comments]");
  const form = drawer.querySelector("[data-comment-form]");
  let noteCell = null;
  const renderComments = (data) => {
    list.innerHTML = "";
    if (!data.items.length) list.innerHTML = '<li class="muted">No comments yet.</li>';
    data.items.forEach((c) => {
      const li = document.createElement("li");
      const head = document.createElement("p");
      const who = document.createElement("strong");
      who.textContent = c.author;
      const when = document.createElement("time");
      when.textContent = c.at;
      head.append(who, when);
      const text = document.createElement("p");
      text.textContent = c.body;
      li.append(head, text);
      list.append(li);
    });
    form.hidden = !data.can_add;
  };
  const openComments = async (cell) => {
    if (!cell?.dataset.id) return;
    noteCell = cell;
    const row = cell.closest("tr");
    drawer.querySelector("[data-drawer-title]").textContent = row.querySelector(".prog strong").textContent;
    drawer.querySelector("[data-drawer-year]").textContent = `${cell.dataset.year} · baseline ${format(Number(cell.dataset.base || 0))}`;
    drawer.hidden = false;
    const response = await fetch(`/forecast/volumes/${cell.dataset.id}/comments`);
    if (response.ok) renderComments(await response.json());
    form.querySelector("textarea").focus();
  };
  const closeComments = () => { drawer.hidden = true; focus(noteCell); };
  drawer.querySelector("[data-drawer-close]").addEventListener("click", closeComments);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = new FormData(form);
    const response = await fetch(`/forecast/volumes/${noteCell.dataset.id}/comments`, { method: "POST", body, headers: { "X-CSRF-Token": csrf } });
    const data = await response.json();
    if (!response.ok) return toast(data.error, true);
    form.reset();
    renderComments(data);
    noteCell.classList.add("noted");
    toast("Comment added.");
  });
  drawer.addEventListener("keydown", (e) => { if (e.key === "Escape") closeComments(); });

  // Keyboard and mouse.
  grid.addEventListener("click", (e) => { const cell = e.target.closest("td.cell"); if (cell && !e.target.closest("input")) focus(cell); });
  grid.addEventListener("dblclick", (e) => { const cell = e.target.closest("td.cell"); if (cell) edit(cell); });
  grid.addEventListener("keydown", (e) => {
    if (!current || e.target.closest("input")) return;
    const keys = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    if (keys[e.key]) { e.preventDefault(); move(...keys[e.key]); }
    else if (e.key === "Tab") { e.preventDefault(); move(0, e.shiftKey ? -1 : 1); }
    else if (e.key === "Enter") { e.preventDefault(); edit(current); }
    else if (e.key === "F2") { e.preventDefault(); openComments(current); }
    else if (/^[0-9]$/.test(e.key)) { e.preventDefault(); edit(current, e.key); }
    else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); if (editable && !current.classList.contains("ro")) save(current, ""); }
  });

  // Selection and the bulk bar.
  const bar = document.querySelector("[data-bulkbar]");
  const boxes = [...grid.querySelectorAll('tbody input[name="program"]')];
  const all = grid.querySelector("[data-select-all]");
  const refresh = () => {
    const count = boxes.filter((b) => b.checked).length;
    if (bar) {
      bar.hidden = count === 0;
      bar.querySelector("[data-count]").textContent = count;
      bar.parentElement.classList.toggle("selecting", count > 0);
    }
    boxes.forEach((b) => b.closest("tr").classList.toggle("selected", b.checked));
    all.checked = count === boxes.length && count > 0;
    all.indeterminate = count > 0 && count < boxes.length;
  };
  all.addEventListener("change", () => { boxes.forEach((b) => (b.checked = all.checked)); refresh(); });
  boxes.forEach((b) => b.addEventListener("change", refresh));
  refresh();
})();
