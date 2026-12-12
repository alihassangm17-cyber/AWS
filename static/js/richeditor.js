/* Lightweight structured rich-text editor (contenteditable + toolbar).
   Emits HTML into a hidden input on every change; the SERVER parses and sanitises it into
   a whitelisted JSON document (apps/question_bank/richtext.py). Nothing here is trusted. */
(function () {
  const BTNS = [
    ["B", "bold", "Bold"], ["I", "italic", "Italic"], ["U", "underline", "Underline"],
    ["H", "h", "Heading"], ["1.", "insertOrderedList", "Numbered list"], ["•", "insertUnorderedList", "Bullet list"],
    ["❝", "quote", "Quote"], ["⇤", "justifyLeft", "Align left"], ["↔", "justifyCenter", "Center"], ["⇥", "justifyRight", "Align right"],
    ["▦", "table", "Insert table"], ["🖼", "image", "Insert image"],
  ];
  function csrf() { const m = document.cookie.match(/csrftoken=([^;]+)/); return m ? m[1] : (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value; }

  function build(root) {
    if (root.dataset.ready) return; root.dataset.ready = "1";
    const body = root.querySelector(".rte-body"), input = root.querySelector("input[type=hidden]");
    const bar = document.createElement("div"); bar.className = "rte-toolbar";
    BTNS.forEach(([label, cmd, title]) => {
      const b = document.createElement("button"); b.type = "button"; b.textContent = label; b.title = title;
      b.addEventListener("mousedown", e => e.preventDefault());
      b.addEventListener("click", () => run(cmd)); bar.appendChild(b);
    });
    root.insertBefore(bar, body);
    const sync = () => { input.value = body.innerHTML; };
    function run(cmd) {
      body.focus();
      if (cmd === "h") document.execCommand("formatBlock", false, "h3");
      else if (cmd === "quote") document.execCommand("formatBlock", false, "blockquote");
      else if (cmd === "table") document.execCommand("insertHTML", false, "<table><tbody><tr><td>&nbsp;</td><td>&nbsp;</td></tr><tr><td>&nbsp;</td><td>&nbsp;</td></tr></tbody></table><p><br></p>");
      else if (cmd === "image") pick();
      else document.execCommand(cmd, false, null);
      sync();
    }
    function pick() {
      const f = document.createElement("input"); f.type = "file"; f.accept = "image/png,image/jpeg,image/gif,image/webp";
      f.onchange = async () => {
        const fd = new FormData(); fd.append("image", f.files[0]);
        const r = await fetch(root.dataset.upload, { method: "POST", body: fd, headers: { "X-CSRFToken": csrf() } });
        const j = await r.json();
        if (!r.ok) { alert(j.error || "Upload failed"); return; }
        body.focus();
        document.execCommand("insertHTML", false, `<img src="${j.url}" data-asset-id="${j.asset_id}" alt="">`); sync();
      };
      f.click();
    }
    body.addEventListener("input", sync);
    body.addEventListener("paste", e => {  // paste as plain text: no foreign markup
      e.preventDefault(); const t = (e.clipboardData || window.clipboardData).getData("text/plain");
      document.execCommand("insertText", false, t);
    });
    sync();
  }

  function initDynamic(scope) {
    scope.querySelectorAll(".rte").forEach(build);
    scope.querySelectorAll("[data-add]").forEach(btn => {
      if (btn.dataset.bound) return; btn.dataset.bound = "1";
      btn.addEventListener("click", () => {
        const target = document.querySelector(btn.dataset.add), tpl = document.querySelector(btn.dataset.template);
        const node = tpl.content.firstElementChild.cloneNode(true); target.appendChild(node); initDynamic(node); reindex();
      });
    });
  }
  function reindex() {
    document.querySelectorAll("[data-options]").forEach(box => {
      box.querySelectorAll(".opt-row").forEach((row, i) => { const r = row.querySelector("input[type=radio]"); if (r) r.value = i; });
    });
  }
  document.addEventListener("click", e => {
    const rm = e.target.closest("[data-remove]");
    if (rm) { rm.closest(rm.dataset.remove).remove(); reindex(); }
  });
  // show/hide sections depending on the selected question type
  function applyType() {
    const form = document.querySelector("[data-flags]"); if (!form) return;
    const flags = JSON.parse(form.dataset.flags), sel = form.querySelector("[name=qtype]");
    if (!sel) return;
    const opt = sel.options[sel.selectedIndex]; const f = flags[opt ? opt.dataset.code : ""] || {};
    form.querySelectorAll("[data-show-if]").forEach(el => {
      const k = el.dataset.showIf; const on = k === "options" ? f.uses_options : k === "parts" ? f.allows_parts : k === "rubric" ? f.style === "RUBRIC" : k === "answer" ? f.style !== "KEY" : true;
      el.style.display = on ? "" : "none";
      el.querySelectorAll("input,select,textarea").forEach(x => { x.disabled = !on; });
    });
  }
  document.addEventListener("change", e => { if (e.target.name === "qtype") applyType(); });
  function boot(scope) { initDynamic(scope || document); applyType(); reindex(); }
  document.addEventListener("DOMContentLoaded", () => boot());
  document.addEventListener("htmx:afterSwap", e => boot(e.target));
  window.RTE = { boot };
})();
