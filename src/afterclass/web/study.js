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
    items = live(items, progress);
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
    items = live(items, progress);
    for (const c of items) {
      const p = progress[c.id];
      if (!p) fresh++;
      else { if (p.due <= now) due++; if (p.box >= 3) known++; }
    }
    return { due, fresh, known, all: items.length };
  }
  /* ---- removing an item you don't want to study: kept in the progress (gone: true), so the lesson page and the
     course agree and it can be brought back; one more review (n) so the change wins the merge ---- */
  const gone = (progress, c) => !!(progress[c.id] && progress[c.id].gone);
  const live = (items, progress) => items.filter(c => !gone(progress, c));
  const removed = (items, progress) => items.filter(c => gone(progress, c));
  function remove(progress, item) {
    progress[item.id] = { box: 0, due: 0, n: 0, ...(progress[item.id] || {}), gone: true };
    progress[item.id].n++;
  }
  function restore(progress, item) {
    const p = { ...(progress[item.id] || { box: 0, due: 0, n: 0 }) };
    delete p.gone; p.n++;
    progress[item.id] = p;
  }
  // a multiple-choice question with its options in a new order (the answers follow), so A-D differ every time
  function shuffled(c) {
    if (!c.options) return c;
    const order = c.options.map((_, i) => i);
    for (let i = order.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [order[i], order[j]] = [order[j], order[i]]; }
    return { ...c, options: order.map(i => c.options[i]), answers: (c.answers || []).map(a => order.indexOf(a)).sort((a, b) => a - b) };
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
  // where an option comes from, once answered: a click shows that moment (refs from Study.refs)
  const refTag = r => !r ? "" : `<span class="oref" title="Show where this comes from in the lecture">${r.kind === "slide" ? "📄" : "🎙"} ${clock(r.t)}</span>`;
  // the options (data-opt / data-tf buttons), and once checked: right / wrong, the verdict, the explanation;
  // then each option is a link (data-oref) to where it comes from
  function html(c, a, whyClass = "why", refs = null) {
    const f = format(c), ans = new Set(c.answers), done = a.checked, ref = k => done && refs && refs[k];
    const go = k => ref(k) ? `data-oref="${refs[k].t}"` : "";
    const h = f === "kprim"
      ? `<div class="opts">${c.options.map((o, k) => `<div class="kp ${done ? (a.tf[k] === ans.has(k) ? "right" : "wrong") : ""}"><span class="k">${k + 1}</span><span class="st${ref(k) ? " linked" : ""}" ${go(k)}>${esc(o)} ${refTag(ref(k))}</span>
          ${done ? `<span class="sol">${ans.has(k) ? "true" : "false"}</span>` : ""}<span class="tfb"><button data-tf="${k}" data-v="1" aria-pressed="${a.tf[k] === true}" ${done ? "disabled" : ""}>true</button><button data-tf="${k}" data-v="0" aria-pressed="${a.tf[k] === false}" ${done ? "disabled" : ""}>false</button></span></div>`).join("")}</div>`
      : `<div class="opts">${c.options.map((o, k) => `<button ${done ? (ref(k) ? go(k) : "disabled") : `data-opt="${k}"`}
          class="${done ? (ans.has(k) ? "right" : a.sel.has(k) ? "wrong" : "") + (ref(k) ? " linked" : "") : a.sel.has(k) ? "sel" : ""}"><span class="k">${f === "multi" ? (a.sel.has(k) ? "☑" : "☐") + " " : ""}${L4[k]}</span><span>${esc(o)}</span>${refTag(ref(k))}</button>`).join("")}</div>`;
    if (!done) return h;
    const ok = right(c, a);
    const which = f === "kprim" ? `${a.tf.filter((v, k) => v === ans.has(k)).length} of 4 right`
      : c.answers.length === 1 ? `${L4[c.answers[0]]} is right` : `right are ${c.answers.map(k => L4[k]).join(", ")}`;
    return h + `<div class="verdict ${ok ? "ok" : "no"}">${ok ? "✔ Right" : "✘ Not quite: " + which}</div>${c.why ? `<div class="${whyClass}">${esc(c.why)}</div>` : ""}`;
  }
  /* ---- where each option comes from: the lecture passage that matches it best (offline, no model) ----
     passages: [{t, kind: "slide" | "speech", text}] of the item's lesson. Words of the option count most, the
     question's a little; a passage near the item's own moment is preferred. [{t, kind} or null per option] */
  const STOPW = new Set("the a an and or of to in on for is are was were be by with as at it its this that these those not no from which what who how why can will than then into about there their also only more most such each other der die das und oder ist sind ein eine nicht mit von zu im den dem des".split(" "));
  const toks = s => (String(s || "").toLowerCase().match(/[a-z0-9äöüß][a-z0-9äöüß\-]{2,}/g) || [])
    .filter(w => !STOPW.has(w)).map(w => w.length > 4 ? w.replace(/(ing|ed|es|s|e)$/, "") : w);
  function refs(c, passages) {
    if (!c.options || !passages || !passages.length) return null;
    const docs = passages.map(p => new Set(toks(p.text)));
    const df = new Map();
    for (const d of docs) for (const w of d) df.set(w, (df.get(w) || 0) + 1);
    const idf = w => Math.log(1 + passages.length / (df.get(w) || passages.length));
    const qw = new Set(toks(c.q)), t0 = +c.t || 0;
    return c.options.map(o => {
      const ow = [...new Set(toks(o))];
      if (!ow.length) return null;
      let best = null, bestS = 0;
      docs.forEach((d, i) => {
        let s = 0, hit = 0;
        for (const w of ow) if (d.has(w)) { s += idf(w); hit++; }
        if (!hit) return;
        s *= (hit / ow.length) ** 1.5;
        for (const w of qw) if (d.has(w)) s += 0.15 * idf(w);
        s *= (passages[i].kind === "slide" ? 1.15 : 1) * (1 + 0.6 * Math.exp(-Math.abs(passages[i].t - t0) / 240));
        if (s > bestS) { bestS = s; best = passages[i]; }
      });
      return best && bestS > 1 ? { t: best.t, kind: best.kind } : { t: t0, kind: "speech" };
    });
  }
  const clock = t => { t = Math.max(0, Math.round(+t || 0)); const h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, s = t % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0"); };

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

  return { DAYS, FORMATS, format, queue, arrange, refs, grade, counts, gone, live, removed, remove, restore, shuffled, merge, blank, ready, right, pick, setTF, html, hint,
           solution, anki, ankiHeader, boxes, sourceTag, plainKey };
})();
if (typeof module !== "undefined") module.exports = Study;  // for the tests (node)
