/* Study logic shared by the course page and every lesson page; it is inlined into both when they are built, so
   pages stay single files that work from Finder. Repetition in Leitner boxes, and answering the three kinds of
   multiple-choice questions. No page layout or wiring here: each page draws and binds its own. */
const Study = (() => {
  const DAYS = [0, 1, 3, 7, 14, 30], DAY = 86400000, L4 = "ABCD";
  const FORMATS = { single: "exactly one correct", multi: "one or more correct", kprim: "true or false each" };
  const format = c => (c.format in FORMATS ? c.format : "single");
  const esc = s => String(s ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

  /* ---- repetition: boxes 0-5, a card you know comes back after 1, 3, 7, 14, 30 days ---- */
  // what to study now: the due ones (longest due first), then the new ones
  function queue(items, progress, now = Date.now()) {
    const due = items.filter(c => progress[c.id] && progress[c.id].due <= now).sort((a, b) => progress[a.id].due - progress[b.id].due);
    return [...due, ...items.filter(c => !progress[c.id])];
  }
  // the order of a round across lessons: "lesson" = one lesson after the other (in each, what is due first, then
  // the new ones in the order of the lecture); "mixed" = all lessons shuffled together (still due before new)
  function arrange(items, progress, order, now = Date.now()) {
    if (order === "mixed") {
      const shuffle = a => { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
      const isDue = c => progress[c.id] && progress[c.id].due <= now;
      return [...shuffle(items.filter(isDue)), ...shuffle(items.filter(c => !isDue(c)))];
    }
    const rank = c => !progress[c.id] ? 1 : 0;  // due (or practised) first, new after, inside each lesson
    return items.map((c, i) => [c, i]).sort(([a, i], [b, j]) => (a.lesson ?? 0) - (b.lesson ?? 0) || rank(a) - rank(b)
      || (rank(a) ? (a.t ?? 0) - (b.t ?? 0) : 0) || i - j).map(([c]) => c);
  }
  // grade one item into progress; a missed one also goes back into the round, a few items later
  function grade(progress, round, item, knew, now = Date.now()) {
    const p = { box: 0, due: 0, n: 0, ...(progress[item.id] || {}) };
    p.n++;
    if (knew) { p.box = Math.min(p.box + 1, 5); p.due = now + DAYS[p.box] * DAY - 3600000; }
    else { p.box = 0; p.due = now; round.splice(Math.min(3, round.length), 0, item); }
    progress[item.id] = p;
    return p;
  }
  function counts(items, progress, now = Date.now()) {
    let due = 0, fresh = 0, known = 0;
    for (const c of items) {
      const p = progress[c.id];
      if (!p) fresh++;
      else { if (p.due <= now) due++; if (p.box >= 3) known++; }
    }
    return { due, fresh, known, all: items.length };
  }
  // two copies of the progress (this browser, the lesson folder, another open page): per item, the one with more
  // reviews wins, on a tie the second; the same rule as afterclass itself (study.merge_progress)
  function merge(a, b) {
    const out = { ...(a || {}) };
    for (const [k, v] of Object.entries(b || {})) if (v && (!out[k] || v.n >= out[k].n)) out[k] = v;
    return out;
  }

  /* ---- answering a multiple-choice question ----
     one correct: a click answers. one or more: pick them, then Check. true/false: mark each statement, then Check */
  const blank = () => ({ sel: new Set(), tf: [null, null, null, null], checked: false });
  const ready = (c, a) => format(c) === "kprim" ? a.tf.every(v => v !== null) : a.sel.size > 0;
  function right(c, a) {
    const ans = new Set(c.answers);
    if (format(c) === "kprim") return a.tf.every((v, k) => v === ans.has(k));
    return a.sel.size === ans.size && [...a.sel].every(k => ans.has(k));
  }
  // a click or key 1-4; true when that answers the question (one correct)
  function pick(c, a, k) {
    if (a.checked) return false;
    const f = format(c);
    if (f === "single") { a.sel = new Set([k]); return true; }
    if (f === "multi") { if (a.sel.has(k)) a.sel.delete(k); else a.sel.add(k); }
    else a.tf[k] = a.tf[k] !== true;  // the key switches true / false
    return false;
  }
  function setTF(a, k, v) { if (!a.checked) a.tf[k] = v; }
  // the options (data-opt / data-tf buttons), and once checked: right / wrong, the verdict, the explanation
  function html(c, a, whyClass = "why") {
    const f = format(c), ans = new Set(c.answers), done = a.checked;
    const h = f === "kprim"
      ? `<div class="opts">${c.options.map((o, k) => `<div class="kp ${done ? (a.tf[k] === ans.has(k) ? "right" : "wrong") : ""}"><span class="k">${k + 1}</span><span class="st">${esc(o)}</span>
          ${done ? `<span class="sol">${ans.has(k) ? "true" : "false"}</span>` : ""}<span class="tfb"><button data-tf="${k}" data-v="1" aria-pressed="${a.tf[k] === true}" ${done ? "disabled" : ""}>true</button><button data-tf="${k}" data-v="0" aria-pressed="${a.tf[k] === false}" ${done ? "disabled" : ""}>false</button></span></div>`).join("")}</div>`
      : `<div class="opts">${c.options.map((o, k) => `<button data-opt="${k}" ${done ? "disabled" : ""}
          class="${done ? (ans.has(k) ? "right" : a.sel.has(k) ? "wrong" : "") : a.sel.has(k) ? "sel" : ""}"><span class="k">${f === "multi" ? (a.sel.has(k) ? "☑" : "☐") + " " : ""}${L4[k]}</span><span>${esc(o)}</span></button>`).join("")}</div>`;
    if (!done) return h;
    const ok = right(c, a);
    const which = f === "kprim" ? `${a.tf.filter((v, k) => v === ans.has(k)).length} of 4 right`
      : c.answers.length === 1 ? `${L4[c.answers[0]]} is right` : `right are ${c.answers.map(k => L4[k]).join(", ")}`;
    return h + `<div class="verdict ${ok ? "ok" : "no"}">${ok ? "✔ Right" : "✘ Not quite: " + which}</div>${c.why ? `<div class="${whyClass}">${esc(c.why)}</div>` : ""}`;
  }
  // what to do now, under the options (HTML)
  const hint = c => ({ single: "Pick an answer: <kbd>1</kbd>–<kbd>4</kbd>", multi: "Pick every correct answer (<kbd>1</kbd>–<kbd>4</kbd>)",
    kprim: "Mark each statement true or false (<kbd>1</kbd>–<kbd>4</kbd> switch)" })[format(c)];
  // a question's answers as text, for lists and exports
  function solution(c, sep = "\n") {
    const ans = new Set(c.answers);
    return c.options.map((o, k) => format(c) === "kprim" ? `${k + 1}. ${o}: ${ans.has(k) ? "true" : "false"}`
      : `${L4[k]}) ${o}${ans.has(k) ? " ✔" : ""}`).join(sep);
  }
  // one Anki import row (tab separated; questions use HTML for their lines)
  function anki(c, tag) {
    const clean = s => String(s ?? "").replace(/[\t\n]+/g, " ");
    const row = c.options
      ? [`${clean(c.q)} (${FORMATS[format(c)]})<br>${c.options.map((o, k) => (format(c) === "kprim" ? k + 1 + ". " : L4[k] + ") ") + clean(o)).join("<br>")}`,
         `${clean(solution(c, "<br>"))}<br>${clean(c.why)}`]
      : [clean(c.q), clean(c.a)];
    return (tag ? [...row, tag] : row).join("\t");
  }
  const ankiHeader = (mc, tags) => ["#separator:tab", `#html:${mc}`, ...(tags ? ["#tags column:3"] : [])];
  // the 1-5 boxes of how well an item is known
  const boxes = p => `<span class="boxes" title="how well you know it">${[1, 2, 3, 4, 5].map(b => `<i class="${p && p.box >= b ? "f" : ""}"></i>`).join("")}</span>`;
  const sourceTag = c => !c.src ? "" : `<span class="srctag" title="${c.src === "slide" ? "Tests something on the slides" : "Only said in the lecture, not on a slide"}">${c.src === "slide" ? "📄 on the slides" : "🎙 said in the lecture"}</span>`;
  // a key event a study page may act on (not typing in a field, no modifier)
  const plainKey = e => !(e.metaKey || e.ctrlKey || e.altKey) && !(e.target && e.target.closest && e.target.closest("input, textarea, select, [contenteditable=true]"));

  return { DAYS, FORMATS, format, queue, arrange, grade, counts, merge, blank, ready, right, pick, setTF, html, hint,
           solution, anki, ankiHeader, boxes, sourceTag, plainKey };
})();
if (typeof module !== "undefined") module.exports = Study;  // for the tests (node)
