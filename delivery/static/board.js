// The board: drag cards between columns, or move the focused card with the arrow keys.
(() => {
  "use strict";
  const board = document.querySelector("[data-board]");
  if (!board || board.dataset.movable !== "true") return;
  const csrf = document.querySelector('meta[name="csrf"]').content;
  const lanes = [...board.querySelectorAll("[data-lane]")];
  let dragged = null;

  const counts = () => lanes.forEach((lane) => (lane.querySelector("[data-lane-count]").textContent = lane.querySelectorAll("[data-item]").length));
  const move = async (card, lane, before = null) => {
    const from = card.closest("[data-lane]");
    if (from === lane && !before) return;
    const list = lane.querySelector("ol");
    before ? list.insertBefore(card, before) : list.append(card);
    counts();
    if (from === lane) return;
    const body = new FormData();
    body.append("status", lane.dataset.lane);
    const response = await fetch(`/delivery/items/${card.dataset.item}/move`, { method: "POST", body, headers: { "X-CSRF-Token": csrf } });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      from.querySelector("ol").append(card);
      counts();
      window.keel?.toast(data.error || "That did not work.", true);
    }
  };

  board.addEventListener("dragstart", (e) => {
    dragged = e.target.closest("[data-item]");
    if (!dragged) return;
    dragged.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", dragged.dataset.item);
  });
  board.addEventListener("dragend", () => {
    dragged?.classList.remove("dragging");
    lanes.forEach((l) => l.classList.remove("over"));
    dragged = null;
  });
  lanes.forEach((lane) => {
    lane.addEventListener("dragover", (e) => { e.preventDefault(); lane.classList.add("over"); });
    lane.addEventListener("dragleave", (e) => { if (!lane.contains(e.relatedTarget)) lane.classList.remove("over"); });
    lane.addEventListener("drop", (e) => {
      e.preventDefault();
      lane.classList.remove("over");
      if (!dragged) return;
      const after = [...lane.querySelectorAll("[data-item]:not(.dragging)")].find((card) => {
        const box = card.getBoundingClientRect();
        return e.clientY < box.top + box.height / 2;
      });
      move(dragged, lane, after ?? null);
    });
  });
  board.addEventListener("keydown", async (e) => {
    const card = e.target.closest("[data-item]");
    if (!card || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
    e.preventDefault();
    const index = lanes.indexOf(card.closest("[data-lane]")) + (e.key === "ArrowRight" ? 1 : -1);
    if (index < 0 || index >= lanes.length) return;
    await move(card, lanes[index]);
    card.focus();
  });
})();
