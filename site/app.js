// Finance Research Tracker – front end. No build step, no dependencies.
// All text from external sources is inserted with textContent (never innerHTML).
(function () {
  "use strict";

  const state = { reports: [], sources: {}, status: {}, directory: [], dirByName: new Map(), tracked: new Set() };
  const $ = (id) => document.getElementById(id);
  const DAY = 86400000;
  const fmtDate = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric" });
  const fmtDateTime = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v == null || v === false) continue;
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = v;
        else node.setAttribute(k, v);
      }
    }
    for (const c of children) if (c != null) node.append(c);
    return node;
  }

  function safeHref(url) {
    try {
      const u = new URL(url, location.href);
      return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
    } catch { return null; }
  }

  function extLink(url, text, cls) {
    const href = safeHref(url);
    if (!href) return el("span", { class: cls, text });
    return el("a", { class: cls, href, target: "_blank", rel: "noopener noreferrer", text });
  }

  async function getJSON(path, fallback) {
    try {
      const r = await fetch(path, { cache: "no-cache" });
      if (!r.ok) throw new Error(r.status);
      return await r.json();
    } catch { return fallback; }
  }

  function fillSelect(sel, label, values) {
    sel.replaceChildren(el("option", { value: "", text: label }));
    for (const v of values) sel.append(el("option", { value: v, text: v }));
  }

  const uniqSorted = (arr) => [...new Set(arr.filter(Boolean))].sort((a, b) => a.localeCompare(b));
  const TIER_ORDER = ["Core", "Important", "Specialist"];

  // ---------------------------------------------------------- Latest ----
  function reportMeta(r) {
    const src = state.sources[r.source] || {};
    const inst = state.dirByName.get(src.institution) || {};
    return { src, inst };
  }

  function dateOf(r) {
    return r.published || (r.baseline ? null : r.first_seen);
  }

  function isNew(r) {
    return !r.baseline && Date.now() - new Date(r.first_seen).getTime() < 7 * DAY;
  }

  function groupLabel(iso) {
    if (!iso) return "Date not given";
    const d = new Date(iso);
    const start = new Date(); start.setHours(0, 0, 0, 0);
    const diff = start - d;
    if (d >= start) return "Today";
    if (diff < 6 * DAY) return "This week";
    if (diff < 30 * DAY) return "This month";
    return "Earlier";
  }

  function renderLatest() {
    const q = $("q").value.trim().toLowerCase();
    const cat = $("f-category").value, reg = $("f-region").value, tier = $("f-tier").value, sid = $("f-source").value;
    const onlyNew = $("f-new").checked;
    const list = $("latest-list");
    list.replaceChildren();

    if (!state.reports.length) {
      list.append(el("div", { class: "empty-state" },
        el("p", { text: "No reports yet." }),
        el("p", { text: "The first scheduled run of the GitHub Action fills this page. You can also start it by hand: Actions → Update reports → Run workflow." })));
      $("latest-summary").textContent = "";
      return;
    }

    const rows = state.reports.filter((r) => {
      const { src, inst } = reportMeta(r);
      if (sid && r.source !== sid) return false;
      if (cat && inst.category !== cat) return false;
      if (reg && inst.region !== reg) return false;
      if (tier && inst.tier !== tier) return false;
      if (onlyNew && !isNew(r)) return false;
      if (q) {
        const hay = `${r.title} ${src.name || ""} ${src.institution || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const newCount = rows.filter(isNew).length;
    $("latest-summary").textContent = `${rows.length.toLocaleString()} report${rows.length === 1 ? "" : "s"}` +
      (newCount ? ` · ${newCount} new this week` : "");

    let current = null;
    const frag = document.createDocumentFragment();
    for (const r of rows.slice(0, 600)) {
      const when = dateOf(r);
      const g = groupLabel(when);
      if (g !== current) { frag.append(el("h2", { class: "group", text: g })); current = g; }
      const { src, inst } = reportMeta(r);
      const title = el("div", null);
      if (isNew(r)) title.append(el("span", { class: "badge-new", text: "NEW" }));
      title.append(extLink(r.url, r.title, "title"));
      const whenText = r.published ? fmtDate.format(new Date(r.published))
        : r.baseline ? "" : `Spotted ${fmtDate.format(new Date(r.first_seen))}`;
      frag.append(el("article", { class: "report" },
        title,
        el("div", { class: "when", text: whenText }),
        el("div", { class: "sub" },
          el("span", { text: src.institution || r.source }),
          src.name && src.name !== src.institution ? el("span", { text: `· ${src.name}` }) : null,
          inst.region ? el("span", { class: "chip", text: inst.region }) : null,
          inst.tier ? el("span", { class: "chip" + (inst.tier === "Core" ? " core" : ""), text: inst.tier }) : null)));
    }
    if (rows.length > 600) frag.append(el("p", { class: "summary", text: "Showing the newest 600. Use search or filters to narrow down." }));
    list.append(frag);
  }

  // ------------------------------------------------------- Directory ----
  function renderDirectory() {
    const q = $("dq").value.trim().toLowerCase();
    const cat = $("d-category").value, reg = $("d-region").value, tier = $("d-tier").value, acc = $("d-access").value;
    const trackedOnly = $("d-tracked").checked;
    const rows = state.directory.filter((d) => {
      if (cat && d.category !== cat) return false;
      if (reg && d.region !== reg) return false;
      if (tier && d.tier !== tier) return false;
      if (acc && d.access !== acc) return false;
      if (trackedOnly && !state.tracked.has(d.institution)) return false;
      if (q) {
        const hay = [d.institution, d.flagship, d.why, d.voices, d.focus, d.category, d.region].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    $("directory-summary").textContent = `${rows.length} of ${state.directory.length} institutions · ${state.tracked.size} auto-tracked`;
    const list = $("directory-list");
    const frag = document.createDocumentFragment();
    for (const d of rows) {
      frag.append(el("div", { class: "card" },
        el("h3", { text: d.institution }),
        el("div", { class: "row" },
          el("span", { class: "chip" + (d.tier === "Core" ? " core" : ""), text: d.tier }),
          el("span", { class: "chip", text: d.category }),
          el("span", { class: "chip", text: d.region }),
          el("span", { class: "chip", text: d.access })),
        el("p", null, el("span", { class: "label", text: "Flagship  " }), document.createTextNode(d.flagship)),
        el("p", { text: d.why }),
        d.voices ? el("p", null, el("span", { class: "label", text: "Voices  " }), document.createTextNode(d.voices)) : null,
        el("p", null, el("span", { class: "label", text: "When  " }), document.createTextNode(d.cadence)),
        !state.tracked.has(d.institution) && d.not_tracked
          ? el("p", { class: "why-not" }, el("span", { class: "label", text: "Not auto-tracked  " }), document.createTextNode(d.not_tracked))
          : null,
        el("div", { class: "foot" },
          extLink(d.url, "Research hub ↗"),
          state.tracked.has(d.institution) ? el("span", { class: "tracked", text: "● Auto-tracked" }) : el("span"))));
    }
    list.replaceChildren(frag);
  }

  // --------------------------------------------------------- Sources ----
  function renderSources() {
    const body = $("sources-body");
    body.replaceChildren();
    // Only sources the last run checked; switched-off sources are listed in config/sources.yaml
    const statusIds = Object.keys(state.status);
    const ids = statusIds.length ? [] : Object.keys(state.sources);
    const rank = { error: 0, empty: 1, pending: 2, ok: 3 };
    const nameOf = (id) => (state.status[id] || {}).name || (state.sources[id] || {}).name || id;
    const all = [...new Set([...ids, ...statusIds])].sort((a, b) =>
      (rank[(state.status[a] || {}).state || "pending"] - rank[(state.status[b] || {}).state || "pending"]) ||
      nameOf(a).localeCompare(nameOf(b)));
    if (!all.length) {
      body.append(el("tr", null, el("td", { colspan: "6", text: "No run yet. Start the “Update reports” workflow in the Actions tab." })));
      return;
    }
    let ok = 0;
    for (const id of all) {
      const s = state.status[id] || {};
      const st = s.state || "pending";
      if (st === "ok") ok++;
      const label = { ok: "Working", empty: "Nothing found", error: "Failing", pending: "Not run yet" }[st] || st;
      const host = (u) => { try { return new URL(u).hostname; } catch { return u; } };
      const urls = (s.urls || []).map((u, i) => [i ? ", " : "", extLink(u, host(u))]).flat();
      const notes = el("div", { class: "msg" });
      if (s.message) notes.append(el("div", { text: s.message }));
      if (s.note) notes.append(el("div", { text: s.note }));
      if (!s.verified) notes.append(el("div", { text: "Feed/page not checked by hand yet." }));
      body.append(el("tr", null,
        el("td", null, el("div", { text: s.name || id }), el("div", { class: "msg" }, ...urls)),
        el("td", null, el("span", { class: `state ${st}`, text: label })),
        el("td", { text: s.items_found != null ? String(s.items_found) : "–" }),
        el("td", { text: s.new_items != null ? String(s.new_items) : "–" }),
        el("td", { text: s.last_items ? fmtDateTime.format(new Date(s.last_items)) : "never" }),
        el("td", null, notes)));
    }
    $("count-sources").textContent = `${ok}/${all.length}`;
  }

  // ------------------------------------------------------------ Tabs ----
  const TABS = ["latest", "directory", "sources"];
  function showTab(name) {
    if (!TABS.includes(name)) name = "latest";
    for (const t of TABS) {
      $(`tab-${t}`).setAttribute("aria-selected", String(t === name));
      $(`panel-${t}`).hidden = t !== name;
    }
    if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  }

  // ------------------------------------------------------------ Init ----
  async function init() {
    const [rep, stat, dir] = await Promise.all([
      getJSON("data/reports.json", { reports: [], sources: {} }),
      getJSON("data/status.json", { sources: {} }),
      getJSON("data/directory.json", { institutions: [] }),
    ]);
    state.reports = rep.reports || [];
    state.sources = rep.sources || {};
    state.status = stat.sources || {};
    // sources known only from status (e.g. never produced items) still need a name/institution
    for (const [id, s] of Object.entries(state.status)) {
      if (!state.sources[id]) state.sources[id] = { name: s.name, institution: s.institution };
    }
    state.directory = dir.institutions || [];
    state.dirByName = new Map(state.directory.map((d) => [d.institution, d]));
    // "Auto-tracked" = sources the last run actually checked (switched-off ones are absent from status.json)
    const checked = Object.values(state.status);
    state.tracked = new Set((checked.length ? checked : Object.values(state.sources)).map((s) => s.institution));

    const gen = rep.generated || stat.generated;
    $("updated").textContent = gen ? `Updated ${fmtDateTime.format(new Date(gen))}` : "Not updated yet";
    $("count-latest").textContent = state.reports.length ? state.reports.length.toLocaleString() : "";
    $("count-directory").textContent = String(state.directory.length);

    const cats = uniqSorted(state.directory.map((d) => d.category));
    const regs = uniqSorted(state.directory.map((d) => d.region));
    const tiers = TIER_ORDER.filter((t) => state.directory.some((d) => d.tier === t));
    const access = uniqSorted(state.directory.map((d) => d.access));
    fillSelect($("f-category"), "All categories", cats);
    fillSelect($("f-region"), "All regions", regs);
    fillSelect($("f-tier"), "All tiers", tiers);
    const withReports = new Set(state.reports.map((r) => r.source));
    const srcOpts = Object.entries(state.sources).filter(([id]) => withReports.has(id)).sort((a, b) => (a[1].name || a[0]).localeCompare(b[1].name || b[0]));
    $("f-source").replaceChildren(el("option", { value: "", text: "All sources" }),
      ...srcOpts.map(([id, s]) => el("option", { value: id, text: s.name || id })));
    fillSelect($("d-category"), "All categories", cats);
    fillSelect($("d-region"), "All regions", regs);
    fillSelect($("d-tier"), "All tiers", tiers);
    fillSelect($("d-access"), "Any access", access);

    for (const id of ["q", "f-category", "f-region", "f-tier", "f-source", "f-new"]) $(id).addEventListener("input", renderLatest);
    for (const id of ["dq", "d-category", "d-region", "d-tier", "d-access", "d-tracked"]) $(id).addEventListener("input", renderDirectory);
    for (const t of TABS) $(`tab-${t}`).addEventListener("click", () => showTab(t));
    window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));

    renderLatest();
    renderDirectory();
    renderSources();
    showTab(location.hash.slice(1));
  }

  init();
})();
