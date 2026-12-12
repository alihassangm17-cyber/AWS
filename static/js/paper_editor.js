/* Drag-and-drop reordering for the paper editor. Posts the full layout; the server validates it. */
(function () {
  let dragged = null;
  const csrf = () => (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || "";
  function layout() {
    return [...document.querySelectorAll(".pe-section[data-section-id]")].map(s => ({
      section: s.dataset.sectionId, questions: [...s.querySelectorAll(".pe-q[data-uid]")].map(q => q.dataset.uid)
    }));
  }
  document.addEventListener("dragstart", e => {
    const q = e.target.closest && e.target.closest(".pe-q[data-uid]"); if (!q) return;
    dragged = q; q.classList.add("dragging"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", q.dataset.uid);
  });
  document.addEventListener("dragend", () => { if (dragged) dragged.classList.remove("dragging"); document.querySelectorAll(".over").forEach(x => x.classList.remove("over")); dragged = null; });
  document.addEventListener("dragover", e => {
    if (!dragged) return;
    const target = e.target.closest(".pe-q[data-uid], .pe-drop"); if (!target) return;
    e.preventDefault(); document.querySelectorAll(".over").forEach(x => x.classList.remove("over")); target.classList.add("over");
  });
  document.addEventListener("drop", async e => {
    if (!dragged) return;
    const target = e.target.closest(".pe-q[data-uid], .pe-drop"); if (!target) return;
    e.preventDefault();
    if (target.classList.contains("pe-drop")) target.parentElement.insertBefore(dragged, target);
    else { const rect = target.getBoundingClientRect(); const after = e.clientY > rect.top + rect.height / 2; target.parentElement.insertBefore(dragged, after ? target.nextSibling : target); }
    const editor = document.getElementById("editor");
    const r = await fetch(editor.dataset.reorderUrl, { method: "POST", headers: { "X-CSRFToken": csrf(), "Content-Type": "application/json" }, body: JSON.stringify(layout()) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) alert(j.error || "Could not reorder.");
    htmx.ajax("POST", editor.dataset.actionUrl, { target: "#editor", swap: "outerHTML", values: { op: "refresh" } });
  });
})();
