// Keel: small behaviours on top of server-rendered pages. No framework, no build step.
(() => {
  "use strict";
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const csrf = () => $('meta[name="csrf"]')?.content ?? "";
  const typing = (el) => el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
  // Preferences live in cookies, so the server renders the page already in its final shape.
  const remember = (name, value) => { document.cookie = `${name}=${value}; path=/; max-age=31536000; samesite=lax`; };

  // Theme
  document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-theme-toggle]")) return;
    const root = document.documentElement;
    const dark = root.dataset.theme === "dark" || (!root.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
    root.dataset.theme = dark ? "light" : "dark";
    remember("keel_theme", root.dataset.theme);
  });

  // Sidebar: hidden to give the data the whole width, or an overlay on small screens.
  const narrow = () => matchMedia("(max-width: 860px)").matches;
  const toggleSidebar = () => {
    if (narrow()) { $("#sidebar")?.classList.toggle("open"); return; }
    const closed = document.body.classList.toggle("sidebar-closed");
    remember("keel_sidebar", closed ? "closed" : "open");
  };

  // Menu groups remember whether they are open; the filter finds an item among many.
  document.addEventListener("toggle", (e) => {
    const group = e.target.closest?.("[data-menu]");
    if (!group || group.dataset.filtering) return;
    const states = $$("[data-menu]").map((g) => `${g.dataset.menu}:${g.open ? 1 : 0}`);
    remember("keel_menus", states.join(","));
  }, true);
  document.addEventListener("input", (e) => {
    if (!e.target.matches("[data-menu-filter]")) return;
    const q = e.target.value.trim().toLowerCase();
    let any = false;
    $$("[data-menu]").forEach((group) => {
      let hits = 0;
      $$("li", group).forEach((li) => {
        const hit = !q || li.textContent.toLowerCase().includes(q);
        li.hidden = !hit;
        hits += hit;
      });
      group.hidden = q && !hits;
      if (q) { group.dataset.filtering = "1"; group.open = hits > 0; } else delete group.dataset.filtering;
      any ||= hits > 0;
    });
    $(".menu-none").hidden = any;
  });

  // Toasts
  const toast = (message, bad = false) => {
    const box = $(".toasts");
    if (!box || !message) return;
    const el = document.createElement("div");
    el.className = `toast${bad ? " bad" : ""}`;
    el.setAttribute("role", bad ? "alert" : "status");
    el.textContent = message;
    box.append(el);
    setTimeout(() => { el.classList.add("leaving"); el.addEventListener("animationend", () => el.remove()); }, bad ? 6000 : 3500);
  };
  window.keel = { toast };

  // HTMX: every call carries the CSRF token; failures become toasts.
  document.addEventListener("htmx:configRequest", (e) => { e.detail.headers["X-CSRF-Token"] = csrf(); });
  document.addEventListener("htmx:responseError", (e) => toast(e.detail.xhr.responseText || "That did not work.", true));
  document.addEventListener("htmx:sendError", () => toast("The server cannot be reached.", true));

  // Confirmation before destructive forms, with a real dialog instead of window.confirm.
  document.addEventListener("submit", (e) => {
    const form = e.target;
    const question = e.submitter?.dataset.confirm || form.dataset.confirm;
    if (!question || form.dataset.confirmed) return;
    e.preventDefault();
    const dialog = $("#confirm");
    if (!dialog) return form.submit();
    $(".confirm-text", dialog).textContent = question;
    dialog.returnValue = "";
    dialog.showModal();
    dialog.addEventListener("close", () => {
      if (dialog.returnValue !== "ok") return;
      form.dataset.confirmed = "1";
      form.requestSubmit(e.submitter ?? undefined);
    }, { once: true });
  });

  // Close open menus when clicking elsewhere.
  document.addEventListener("click", (e) => {
    $$("details[data-dismiss][open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
    if (e.target.closest("[data-sidebar-toggle]")) toggleSidebar();
    else if (!e.target.closest("#sidebar")) $("#sidebar")?.classList.remove("open");
  });

  // Lists refresh as filters change: typing waits for a pause, lists and boxes apply at once.
  let pause;
  document.addEventListener("input", (e) => {
    const form = e.target.closest("form.listing");
    if (!form || e.target.type !== "search") return;
    e.target.classList.toggle("on", e.target.value.trim() !== "" && e.target.matches(".col-filter"));
    clearTimeout(pause);
    pause = setTimeout(() => htmx.trigger(form, "submit"), 300);
  });
  document.addEventListener("change", (e) => {
    const form = e.target.closest("form.listing");
    if (!form || e.target.type === "search") return;
    e.target.classList.toggle("on", e.target.value !== "" && e.target.matches(".col-filter"));
    htmx.trigger(form, "submit");
  });

  // Lists: a click on a column header sorts by it; export takes the filters on screen.
  document.addEventListener("click", (e) => {
    const header = e.target.closest("th[data-sort]");
    const form = e.target.closest("form.listing");
    if (header && form) {
      const input = form.elements.sort;
      const name = header.dataset.sort;
      input.value = input.value === name ? `-${name}` : name;
      $$("th[data-sort]", form).forEach((th) => th.removeAttribute("aria-sort"));
      header.setAttribute("aria-sort", input.value.startsWith("-") ? "descending" : "ascending");
      htmx.trigger(form, "submit");
      return;
    }
    if (e.target.closest("[data-history-back]")) { history.back(); return; }
    const exporter = e.target.closest("[data-export]");
    if (exporter) {
      const listing = $("form.listing");
      const params = listing ? new URLSearchParams(new FormData(listing)) : new URLSearchParams();
      ["csrf", "size", "page"].forEach((k) => params.delete(k));
      location.href = `${exporter.dataset.export}?${params}`;
    }
  });

  // Whole table rows open their record.
  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-href]");
    if (!row || e.target.closest("a, button, input, label, select")) return;
    if (e.metaKey || e.ctrlKey) window.open(row.dataset.href, "_blank");
    else location.href = row.dataset.href;
  });

  // Searchable dropdowns for references.
  const combo = (root) => {
    if (root.dataset.ready) return;
    root.dataset.ready = "1";
    const hidden = $('input[type="hidden"]', root);
    const input = $(".combo-input", root);
    const list = $(".combo-list", root);
    let items = [], active = -1, timer, chosen = input.value;
    const render = () => {
      list.innerHTML = "";
      if (!items.length) {
        const li = document.createElement("li");
        li.className = "combo-none";
        li.textContent = "No matches";
        list.append(li);
      }
      items.forEach((item, i) => {
        const li = document.createElement("li");
        li.role = "option";
        li.textContent = item.label;
        li.setAttribute("aria-selected", String(i === active));
        li.addEventListener("mousedown", (e) => { e.preventDefault(); pick(i); });
        list.append(li);
      });
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
    };
    const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); active = -1; };
    const load = async () => {
      const response = await fetch(`${root.dataset.source}?q=${encodeURIComponent(input.value === chosen ? "" : input.value)}`, { headers: { Accept: "application/json" } });
      items = response.ok ? await response.json() : [];
      active = items.length ? 0 : -1;
      render();
    };
    const pick = (i) => {
      const item = items[i];
      if (!item) return;
      hidden.value = item.id;
      input.value = chosen = item.label;
      close();
      hidden.dispatchEvent(new Event("change", { bubbles: true }));
      if (root.hasAttribute("data-submit")) root.closest("form")?.requestSubmit();
    };
    input.addEventListener("focus", () => { input.select(); load(); });
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 150); });
    input.addEventListener("blur", () => {
      close();
      if (!input.value.trim()) { hidden.value = ""; chosen = ""; }
      else input.value = chosen;
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (list.hidden) return load();
        active = (active + (e.key === "ArrowDown" ? 1 : -1) + items.length) % Math.max(items.length, 1);
        render();
        list.children[active]?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter" && !list.hidden) {
        e.preventDefault();
        pick(active);
      } else if (e.key === "Escape") close();
    });
  };

  // Command palette.
  const palette = (() => {
    const dialog = $("#palette");
    if (!dialog) return null;
    const input = $("input", dialog), list = $(".palette-list", dialog);
    let all = null, shown = [], active = 0;
    const score = (text, query) => {
      let t = text.toLowerCase(), pos = 0, total = 0;
      for (const ch of query.toLowerCase()) {
        const found = t.indexOf(ch, pos);
        if (found < 0) return -1;
        total += found === pos ? 2 : 1;
        pos = found + 1;
      }
      return total + (t.startsWith(query.toLowerCase()) ? 10 : 0);
    };
    const mark = (text, query) => {
      const out = document.createDocumentFragment();
      let pos = 0;
      const lower = text.toLowerCase();
      for (const ch of query.toLowerCase()) {
        const found = lower.indexOf(ch, pos);
        if (found < 0) break;
        out.append(text.slice(pos, found));
        const m = document.createElement("mark");
        m.textContent = text[found];
        out.append(m);
        pos = found + 1;
      }
      out.append(text.slice(pos));
      return out;
    };
    const render = () => {
      const query = input.value.trim();
      shown = (all ?? [])
        .map((item) => ({ item, s: query ? score(item.title, query) : 0 }))
        .filter((x) => x.s >= 0)
        .sort((a, b) => b.s - a.s)
        .slice(0, 12)
        .map((x) => x.item);
      active = Math.min(active, Math.max(shown.length - 1, 0));
      list.innerHTML = "";
      shown.forEach((item, i) => {
        const li = document.createElement("li");
        li.role = "option";
        li.setAttribute("aria-selected", String(i === active));
        const title = document.createElement("span");
        title.append(mark(item.title, query));
        const hint = document.createElement("span");
        hint.textContent = item.hint;
        li.append(title, hint);
        li.addEventListener("click", () => (location.href = item.url));
        list.append(li);
      });
    };
    let loading = null;
    const load = () => (loading ??= fetch("/palette.json").then((r) => r.json()).catch(() => []).then((items) => { all = items; render(); }));
    const open = () => {
      input.value = "";
      active = 0;
      render();
      dialog.showModal();
      input.focus();
      load();
    };
    input.addEventListener("input", () => { active = 0; render(); });
    input.addEventListener("keydown", async (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        active = (active + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % Math.max(shown.length, 1);
        render();
      } else if (e.key === "Enter") {
        e.preventDefault();
        await load();
        if (shown[active]) location.href = shown[active].url;
      }
    });
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
    return { open };
  })();
  document.addEventListener("click", (e) => { if (e.target.closest("[data-palette-open]")) palette?.open(); });

  // Keyboard shortcuts: Ctrl K, /, n, [, Esc, Ctrl S.
  document.addEventListener("keydown", (e) => {
    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key.toLowerCase() === "k") { e.preventDefault(); palette?.open(); return; }
    if (mod && e.key.toLowerCase() === "s") {
      const save = $('[data-shortcut="save"]');
      if (save) { e.preventDefault(); save.click(); }
      return;
    }
    if (typing(document.activeElement) || mod || e.altKey || $("dialog[open]")) return;
    if (e.key === "/") { const q = $('[data-shortcut="/"]'); if (q) { e.preventDefault(); q.focus(); } }
    if (e.key === "n") $('[data-shortcut="n"]')?.click();
    if (e.key === "[") toggleSidebar();
    if (e.key === "Escape") $('[data-shortcut="back"]')?.click();
  });

  // Little helpers wired by attributes.
  const init = (root) => {
    $$("[data-combo]", root).forEach(combo);
    $$("textarea[data-autosize]", root).forEach((t) => {
      const fit = () => { t.style.height = "auto"; t.style.height = `${t.scrollHeight + 2}px`; };
      t.addEventListener("input", fit);
      fit();
    });
    $$("[data-autosubmit]", root).forEach((s) => s.addEventListener("change", () => s.form?.requestSubmit()));
    $$("[data-autosubmit-typing]", root).forEach((s) => {
      let wait;
      s.addEventListener("input", () => {
        clearTimeout(wait);
        wait = setTimeout(() => {
          try { sessionStorage.setItem("keel-refocus", s.name); } catch { /* storage blocked */ }
          s.form?.requestSubmit();
        }, 500);
      });
    });
    $$("[data-demo]", root).forEach((b) => b.addEventListener("click", () => {
      $("#email").value = b.dataset.demo;
      $("#password").value = "keel-demo-2026";
      $("#password").focus();
    }));
    $("tr.saved", root)?.scrollIntoView({ block: "center" });
  };
  document.addEventListener("DOMContentLoaded", () => {
    init(document);
    let refocus = null;
    try { refocus = sessionStorage.getItem("keel-refocus"); sessionStorage.removeItem("keel-refocus"); } catch { /* storage blocked */ }
    const again = refocus && document.querySelector(`[name="${CSS.escape(refocus)}"]`);
    if (again) { again.focus(); again.setSelectionRange?.(again.value.length, again.value.length); }
    const flash = document.body.dataset.flash;
    if (flash) toast(flash);
  });
  document.addEventListener("htmx:load", (e) => init(e.target));
})();
