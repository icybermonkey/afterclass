/* Study logic shared by the course page and every lesson page; it is inlined into both when they are built, so
   pages stay single files that work from Finder. Repetition in Leitner boxes, and answering the three kinds of
   multiple-choice questions. No page layout or wiring here: each page draws and binds its own. */
const Study = (() => {
  const DAYS = [0, 1, 3, 7, 14, 30], WEAK_DAYS = [0, 1, 1, 3, 7, 7], DAY = 86400000, L4 = "ABCDEF";
  const FORMATS = { single: "exactly one correct", multi: "one or more correct", kprim: "true or false each", order: "put in order" };
  const SHORT = { single: "One answer", multi: "One or more", kprim: "True / false", order: "Order" };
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
  /* ---- how an item went: w times wrong, r times right, f right the first time, f2 right by the second.
     Kept with the progress since this version; for older progress it is worked out from box and n where that is
     certain (box n after n reviews: never wrong; box b < n after n reviews: wrong at least once, right the last
     b times), else left open (undefined). ---- */
  function hist(p) {
    if (!p || !p.n) return null;
    if (p.w !== undefined || p.r !== undefined) return { w: p.w || 0, r: p.r || 0, f: p.f, f2: p.f2, s: p.s ?? p.box, n: p.n };
    const h = { w: 0, r: p.box, f: undefined, f2: undefined, s: p.box, n: p.n, guessed: true };
    if (p.n <= 5 && p.box === p.n) { h.f = 1; h.f2 = 1; }
    else if (p.box < p.n) {
      h.w = 1;  // at least once (more is not known)
      if (p.n - p.box === 1) { h.f = 0; if (p.box >= 1) h.f2 = 1; }  // only the first review was wrong
      if (p.n === 2 && p.box === 0) h.f2 = 0;  // two reviews, the last one wrong: not right by the second
    }
    return h;
  }
  // grade one item into progress; a missed one also goes back into the round: the more often it was missed,
  // the sooner (after 3, 2, then 1 item). An item missed twice or more comes back after shorter breaks until
  // it was right twice in a row.
  function grade(progress, round, item, knew, now = Date.now()) {
    const old = progress[item.id] || {}, h = hist(old) || { w: 0, r: 0, s: 0 };
    const p = { box: 0, due: 0, n: 0, ...old, w: h.w, r: h.r, s: h.s || 0 };
    if (h.f !== undefined) p.f = h.f;
    if (h.f2 !== undefined) p.f2 = h.f2;
    p.n++;
    if (p.n === 1) p.f = knew ? 1 : 0;
    if (p.f2 === undefined && p.n <= 2) { if (knew) p.f2 = 1; else if (p.n === 2) p.f2 = 0; }
    if (knew) {
      p.r++; p.s++;
      p.box = Math.min(p.box + 1, 5);
      p.due = now + (p.w >= 2 && p.s < 2 ? WEAK_DAYS : DAYS)[p.box] * DAY - 3600000;
    } else {
      p.w++; p.s = 0; p.box = 0; p.due = now;
      round.splice(Math.min(Math.max(1, 4 - p.w), round.length), 0, item);
    }
    p.last = now;
    progress[item.id] = p;
    return p;
  }
  /* ---- choosing what to practise (the setup of a round) ----
     opts: {which: "smart" | "new" | "wrong" | "first" | "second" | "all", minWrong: 1-3, formats: [..] (questions),
     topic: "" | text, lessons: [indexes] | null, weighted: bool, order: "lesson" | "mixed", size: 0 = all} */
  const weakness = (p, now) => { const h = hist(p); return !h ? 0 : h.w * 4 - h.r + (p.box === 0 ? 2 : 0) + (p.due <= now ? 1 : 0); };
  const shuffle = a => { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  function matches(c, progress, opts, now = Date.now()) {
    const p = progress[c.id], h = hist(p);
    if (opts.formats && c.options && !opts.formats.includes(format(c))) return false;
    if (opts.lessons && !opts.lessons.includes(c.lesson ?? 0)) return false;
    if (opts.topic && c.topic !== opts.topic) return false;
    switch (opts.which || "smart") {
      case "smart": return !p || p.due <= now;
      case "new": return !p;
      case "wrong": return !!h && h.w >= (opts.minWrong || 1);
      case "first": return !!h && h.f === 1;
      case "second": return !!h && h.f2 === 1;
      case "known": return !!p && p.box >= 3;
      default: return true;
    }
  }
  function select(items, progress, opts = {}, now = Date.now()) {
    const pool = live(items, progress).filter(c => matches(c, progress, opts, now));
    const byLesson = (a, b) => (a.lesson ?? 0) - (b.lesson ?? 0);
    let out;
    if (opts.weighted === false) {  // no weighting: a fresh run, by lesson in lecture order or all shuffled
      out = opts.order === "mixed" ? shuffle(pool) : pool.map((c, i) => [c, i]).sort(([a, i], [b, j]) => byLesson(a, b) || (a.t ?? 0) - (b.t ?? 0) || i - j).map(([c]) => c);
    } else {  // weighted: the weakest first (most misses, last answer wrong, due), then the new ones
      const seen = pool.filter(c => progress[c.id]), fresh = pool.filter(c => !progress[c.id]);
      const w = new Map(seen.map(c => [c.id, weakness(progress[c.id], now) + (opts.order === "mixed" ? Math.random() * 0.5 : 0)]));
      seen.sort((a, b) => (opts.order === "mixed" ? 0 : byLesson(a, b)) || w.get(b.id) - w.get(a.id) || progress[a.id].due - progress[b.id].due);
      const nw = opts.order === "mixed" ? shuffle(fresh) : fresh.map((c, i) => [c, i]).sort(([a, i], [b, j]) => byLesson(a, b) || (a.t ?? 0) - (b.t ?? 0) || i - j).map(([c]) => c);
      out = opts.order === "mixed" ? [...seen, ...nw] : [...seen, ...nw].map((c, i) => [c, i]).sort(([a, i], [b, j]) => byLesson(a, b) || i - j).map(([c]) => c);
    }
    return opts.size ? out.slice(0, opts.size) : out;
  }
  // how it is going, for the overview: per group of items
  function stats(items, progress, now = Date.now()) {
    const s = { all: 0, fresh: 0, answered: 0, due: 0, known: 0, first: 0, wrong1: 0, wrong2: 0, open: 0 };
    for (const c of live(items, progress)) {
      const p = progress[c.id], h = hist(p);
      s.all++;
      if (!p) { s.fresh++; continue; }
      s.answered++;
      if (p.due <= now) s.due++;
      if (p.box >= 3) s.known++;
      if (h.f === 1) s.first++;
      if (h.w >= 2) s.wrong2++; else if (h.w === 1) s.wrong1++;
      if (p.box === 0) s.open++;  // the last answer was wrong
    }
    return s;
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
  // (order: the steps are shown shuffled; answers[k] is then the shown step that belongs in place k)
  function shuffled(c) {
    if (!c.options) return c;
    const order = c.options.map((_, i) => i);
    for (let i = order.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [order[i], order[j]] = [order[j], order[i]]; }
    if (format(c) === "order" && order.every((o, i) => o === i) && order.length > 1) [order[0], order[1]] = [order[1], order[0]];
    const answers = (c.answers || []).map(a => order.indexOf(a));
    return { ...c, options: order.map(i => c.options[i]), answers: format(c) === "order" ? answers : answers.sort((a, b) => a - b) };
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
  const blank = () => ({ sel: new Set(), tf: [null, null, null, null], slots: [], checked: false });
  const ready = (c, a) => format(c) === "kprim" ? a.tf.every(v => v !== null) : format(c) === "order" ? a.slots.length === c.options.length : a.sel.size > 0;
  const placedRight = (c, a) => a.slots.filter((o, k) => o === c.answers[k]).length;
  function right(c, a) {
    const ans = new Set(c.answers);
    if (format(c) === "order") return placedRight(c, a) === c.options.length;
    if (format(c) === "kprim") return a.tf.every((v, k) => v === ans.has(k));
    return a.sel.size === ans.size && [...a.sel].every(k => ans.has(k));
  }
  // a click or key 1-4; true when that answers the question (one correct)
  function pick(c, a, k) {
    if (a.checked) return false;
    const f = format(c);
    if (f === "single") { a.sel = new Set([k]); return true; }
    if (f === "order") { const at = a.slots.indexOf(k); if (at >= 0) a.slots.splice(at, 1); else if (k < c.options.length) a.slots.push(k); return false; }
    if (f === "multi") { if (a.sel.has(k)) a.sel.delete(k); else a.sel.add(k); }
    else a.tf[k] = a.tf[k] !== true;  // the key switches true / false
    return false;
  }
  function setTF(a, k, v) { if (!a.checked) a.tf[k] = v; }
  // order: take the step out of a slot again, or drop a step into a slot (drag and drop)
  function unplace(a, pos) { if (!a.checked) a.slots.splice(pos, 1); }
  function place(c, a, k, pos) {
    if (a.checked) return;
    const at = a.slots.indexOf(k);
    if (at >= 0) a.slots.splice(at, 1);
    a.slots.splice(Math.min(pos, a.slots.length), 0, k);
  }
  // where an option comes from, once answered: a click shows that moment (refs from Study.refs)
  const refTag = r => !r ? "" : `<span class="oref" title="Show where this comes from in the lecture">${r.kind === "slide" ? "📄" : "🎙"} ${clock(r.t)}</span>`;
  // the options (data-opt / data-tf buttons), and once checked: right / wrong, the verdict, the explanation;
  // then each option is a link (data-oref) to where it comes from
  function html(c, a, whyClass = "why", refs = null) {
    const f = format(c), ans = new Set(c.answers), done = a.checked, ref = k => done && refs && refs[k];
    const go = k => ref(k) ? `data-oref="${refs[k].t}"` : "";
    if (f === "order") {
      const n = c.options.length;
      const slots = Array.from({ length: n }, (_, pos) => {
        const k = a.slots[pos], filled = k !== undefined, ok = done && k === c.answers[pos];
        return `<div class="slot ${filled ? "filled" : ""} ${done ? (ok ? "right" : "wrong") : ""}" data-slot="${pos}" ${filled && !done ? 'draggable="true" data-drag="' + k + '"' : ""}>
          <span class="n">${pos + 1}</span><span class="st">${filled ? esc(c.options[k]) : ""}</span>${done && !ok ? `<span class="sol">${esc(c.options[c.answers[pos]])}</span>` : ""}</div>`;
      }).join("");
      const chips = done ? "" : `<div class="chips">${c.options.map((o, k) => a.slots.includes(k) ? "" :
        `<button class="chip" data-opt="${k}" draggable="true" data-drag="${k}"><span class="k">${k + 1}</span>${esc(o)}</button>`).join("")}</div>`;
      const h = `<div class="order"><div class="slots">${slots}</div>${chips}</div>`;
      if (!done) return h;
      const ok = right(c, a), m = placedRight(c, a);
      return h + `<div class="verdict ${ok ? "ok" : "no"}">${ok ? "✔ Right" : `✘ Not quite: ${m} of ${n} in the right place`}</div>${c.why ? `<div class="${whyClass}">${esc(c.why)}</div>` : ""}`;
    }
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
    kprim: "Mark each statement true or false (<kbd>1</kbd>–<kbd>4</kbd> switch)",
    order: `Click the steps in order (or <kbd>1</kbd>–<kbd>${(c.options || []).length}</kbd>, or drag them); click a filled place to take it back` })[format(c)];
  // a question's answers as text, for lists and exports
  function solution(c, sep = "\n") {
    const ans = new Set(c.answers);
    if (format(c) === "order") return (c.answers || []).map((k, pos) => `${pos + 1}. ${c.options[k]}`).join(sep);
    return c.options.map((o, k) => format(c) === "kprim" ? `${k + 1}. ${o}: ${ans.has(k) ? "true" : "false"}`
      : `${L4[k]}) ${o}${ans.has(k) ? " ✔" : ""}`).join(sep);
  }
  // one Anki import row (tab separated; questions use HTML for their lines)
  function anki(c, tag) {
    const clean = s => String(s ?? "").replace(/[\t\n]+/g, " ");
    const row = c.options
      ? [`${clean(c.q)} (${FORMATS[format(c)]})<br>${c.options.map((o, k) => (format(c) === "kprim" ? k + 1 + ". " : format(c) === "order" ? "• " : L4[k] + ") ") + clean(o)).join("<br>")}`,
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

  return { DAYS, FORMATS, SHORT, format, queue, arrange, refs, grade, counts, gone, live, removed, remove, restore, shuffled, merge, blank, ready, right, pick, setTF, html, hint,
           solution, anki, ankiHeader, boxes, sourceTag, plainKey, hist, select, matches, stats, place, unplace, esc, clock };
})();
if (typeof module !== "undefined") module.exports = Study;  // for the tests (node)
