/* Store Policy Book page: coverage and gaps first, lookup with 8 field groups, version history and diff, seller note,
   downloads, subscription, developer sandbox and correction. Every status is written out in words. */
(function () {
  "use strict";
  const { el, fill, api, badge, drafts, evidenceList, missingList, envelopeFooter, showError, session } = DK;
  DK.header("policybook");
  DK.footer();
  const $ = (id) => document.getElementById(id);
  const TONE = { stated: "ok", not_stated: "info", explicitly_not_offered: "info", inaccessible: "off", conflicting: "warn", pending_review: "warn" };
  let current = null;

  /* ---------- coverage and gaps (shown first) ---------- */
  async function loadCoverage() {
    try {
      const c = await api("GET", "/policies/coverage", null, "view_policy_coverage");
      const real = c.coverage.real_stores, fx = c.coverage.fictional_pipeline;
      const ev = c.evaluation;
      const rows = Object.entries(fx.slots_by_status || {}).map(([k, v]) => el("tr", {}, el("td", {}, k.replace(/_/g, " ")), el("td", {}, String(v))));
      $("cov-body").replaceChildren(
        el("div", { class: "notice warn" }, el("strong", {}, "Real stores: " + real.covered + " of " + real.target + ". "), real.statement),
        el("p", { class: "small" }, el("span", { class: "sim" }, "Pipeline test on fictional stores (simulated fetch and model)"), " ",
          fx.source_checked + " of " + fx.targets + " listed stores had their source checked; " + fx.published_versions + " versions published; " +
          fx.duplicates_merged + " duplicate rows merged."),
        el("table", { class: "gap-table", "aria-label": "Field slots by status (fictional pipeline test)" },
          el("thead", {}, el("tr", {}, el("th", {}, "Field status"), el("th", {}, "Slots"))), el("tbody", {}, rows)),
        el("p", { class: "small", id: "cov-eval" }, ev.status === "evaluated" && ev.measured && ev.denominator
          ? "Spot check (" + ev.sample_source + "): " + ev.measured.spot_agree + " of " + (ev.measured.spot_published_slots || ev.denominator) +
            " field slots of sampled stores with a published record agree" +
            (ev.measured.spot_inaccessible_stores !== undefined ? " (" + ev.measured.spot_inaccessible_stores + " unreadable stores and " +
              ev.measured.spot_draft_stores + " never-published drafts in the sample are reported separately)" : "") +
            "; version changes flagged " + ev.measured.version_changes_flagged + " of " + ev.measured.version_changes + ". Source: " + ev.file
          : [badge("pending_evaluation"), " " + (ev.reason || "No evaluation file yet.")]),
        el("details", {}, el("summary", {}, "By store category (fictional)"),
          el("ul", { class: "small" }, Object.entries(fx.by_category || {}).map(([k, v]) => el("li", {}, k + ": " + v.stores + " stores, " +
            (v.published || 0) + " published, " + (v.pending_review || 0) + " waiting for review, " + (v.inaccessible || 0) + " page could not be read")))),
        el("p", { class: "small muted" }, "Source limits: " + (fx.source_limits || "")),
        el("details", {}, el("summary", {}, "Gaps by store (" + (fx.gaps || []).length + ")"),
          el("ul", { class: "small" }, (fx.gaps || []).slice(0, 60).map((g) => el("li", {}, g.merchant_id + ": " + g.reason)))));
    } catch (e) { $("cov-body").textContent = "Coverage could not be loaded: " + e.message; }
  }

  async function loadMerchants() {
    try {
      const s = await api("GET", "/policies/search", { limit: 300 }, "search_merchants");
      $("merchant-list").replaceChildren(...s.merchants.map((m) => el("option", { value: m.merchant_id }, m.name + (m.demo ? " (fictional)" : ""))));
    } catch (e) { /* list is a convenience; typing still works */ }
  }

  /* ---------- lookup ---------- */
  const form = $("lookup-form");
  drafts.bind("policybook.lookup", form);
  form.addEventListener("submit", (ev) => { ev.preventDefault(); lookup(formQuery()); });
  $("samples").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-q]"); if (!b) return;
    const q = JSON.parse(b.dataset.q);
    for (const [k, v] of Object.entries(q)) if (form.elements[k]) form.elements[k].value = v;
    if (!q.date) form.elements.date.value = "";
    lookup(formQuery());
  });

  function formQuery() {
    const q = {}; for (const f of form.elements) if (f.name && f.value) q[f.name] = f.value;
    return q;
  }

  async function lookup(q) {
    const out = $("result");
    out.replaceChildren(el("p", { class: "muted" }, "Looking up…"));
    try {
      const r = await api("GET", "/policies", q, "look_up_policy");
      current = r;
      render(r);
      if (r.data.merchant_id) loadHistory(r.data.merchant_id, r.data.record_version);
      $("seller-note").classList.toggle("hidden", (r.data.query || {}).seller !== "third_party");
    } catch (e) { showError(out, e); }
  }

  function fieldCard(f) {
    const tone = TONE[f.status] || "info";
    return el("article", { class: "card field", "aria-label": f.label },
      el("h3", {}, f.label.replace(/^\d+\s+/, "")),
      el("p", {}, el("span", { class: "badge " + tone }, f.status_text)),
      (f.summary || "") && f.summary.toLowerCase() !== f.status_text.toLowerCase() ? el("p", { class: "rule" }, f.summary.replace(/_/g, " ")) : null,
      f.readings ? el("ul", { class: "small" }, f.readings.map((x) => el("li", {}, JSON.stringify(x)))) : null,
      f.review_reasons && f.review_reasons.length ? el("p", { class: "small muted" }, "Why: " + f.review_reasons.join("; ")) : null,
      (f.evidence || []).length ? el("details", {}, el("summary", {}, "Quoted from the page (" + f.evidence.length + ")"), evidenceList(f.evidence)) : null,
      el("details", {}, el("summary", {}, "Where this came from"), el("dl", { class: "kv small" },
        el("dt", {}, "Page"), el("dd", {}, f.source_url || "none"),
        el("dt", {}, "Fetched"), el("dd", {}, f.fetched_at || "not fetched"),
        el("dt", {}, "Applies"), el("dd", {}, (f.effective_from || "unknown") + " to " + (f.effective_to || "now") +
          (f.effective_from_basis ? " (date from " + f.effective_from_basis.replace(/_/g, " ") + ")" : "")),
        el("dt", {}, "Reviewer"), el("dd", {}, f.reviewer || "not reviewed"))));
  }

  function changeList(corr) {
    if (!corr) return null;
    const rows = (corr.changes || []).filter((c) => !String(c.field).startsWith("_"));
    return el("section", { class: "notice info", "aria-label": "What changed after the correction" },
      el("h3", {}, "What changed after your correction"),
      el("p", { class: "small" }, "Status: " + (corr.old_status || "?") + " → " + (corr.new_status || "?") + ". The earlier result is kept and marked as replaced."),
      rows.length ? el("ul", { class: "small" }, rows.slice(0, 30).map((c) => el("li", {}, el("strong", {}, c.field + ": "),
        short(c.before) + " → " + short(c.after)))) : el("p", { class: "small" }, "No field of the answer changed."));
  }

  function short(v) {
    if (v === undefined || v === null) return "none";
    const t = typeof v === "string" ? v : JSON.stringify(v);
    return t.length > 120 ? t.slice(0, 117) + "…" : t;
  }

  function render(r, corr) {
    const d = r.data;
    const out = $("result");
    const head = el("section", { class: "panel" },
      el("h2", {}, (d.merchant_name || "Result") + (d.record_version ? " · version " + d.record_version : "")),
      el("p", {}, badge(r.status), " ", d.status_text || ""),
      r.stale ? el("div", { class: "notice warn" }, "This result was replaced: " + (r.stale_reason || "")) : null,
      changeList(corr),
      d.simulated ? el("p", { class: "sim" }, d.simulated) : null,
      d.automatic_conclusions && d.automatic_conclusions !== "allowed" ? el("div", { class: "notice warn" }, d.automatic_conclusions) : null,
      d.suggestions && d.suggestions.length ? el("ul", {}, d.suggestions.map((s) => el("li", {},
        el("button", { type: "button", class: "secondary", onclick: () => { form.elements.merchant.value = s.merchant_id; lookup(formQuery()); } }, s.name)))) : null,
      missingList(r.missing),
      d.fields && d.fields.length ? el("div", { class: "fields" }, d.fields.map(fieldCard)) : null,
      d.effective_from_basis ? el("p", { class: "small muted" }, "The fetch date is never used as the effective date.") : null,
      correctionForm(r),
      envelopeFooter(r));
    out.replaceChildren(head);
  }

  function correctionForm(r) {
    if (!r.result_id) return null;
    const f = el("form", { class: "row small", "aria-label": "Correct the question" },
      el("label", { for: "corr-date" }, "Wrong date or channel? Correct it:"),
      el("input", { type: "date", id: "corr-date", name: "date", value: (r.data.query || {}).date || "" }),
      el("select", { name: "channel", "aria-label": "Channel" }, ["online", "store"].map((c) =>
        el("option", { value: c, selected: (r.data.query || {}).channel === c ? true : null }, c))),
      el("button", { type: "submit", class: "secondary" }, "Correct"));
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try {
        const out = await DK.raw("POST", "/results/" + r.result_id + "/correct", { corrections: { date: f.elements.date.value, channel: f.elements.channel.value } });
        current = out.result; render(out.result, out);
      } catch (e) { showError($("result"), e); }
    });
    return f;
  }

  /* ---------- versions and diff ---------- */
  async function loadHistory(mid, shown) {
    try {
      const v = await api("GET", "/policies/versions", { merchant: mid }, "list_policy_versions");
      $("history").classList.remove("hidden");
      $("hist-body").replaceChildren(...v.versions.map((x) => el("div", { class: "ver small", "aria-current": x.version === shown ? "true" : null },
        el("strong", {}, x.version), " · " + (x.channel_scope || []).join(", ") + " · " + x.review_status.replace(/_/g, " ") +
        " · applies " + (x.effective_from || "unknown") + " to " + (x.effective_to || "now") +
        (x.changed_fields ? " · changed: " + (x.changed_fields.join(", ") || "nothing") : ""),
        x.previous_version ? el("button", { type: "button", class: "secondary", onclick: () => showDiff(mid, x.previous_version, x.version, (x.channel_scope || []).join(" ")) },
          "Compare with " + x.previous_version) : null)));
      $("diff-body").replaceChildren();
    } catch (e) { $("hist-body").textContent = "Versions could not be loaded: " + e.message; }
  }

  async function showDiff(mid, from, to, scope) {
    try {
      const d = await api("GET", "/policies/diff", { merchant: mid, from, to, scope }, "compare_policy_versions");
      $("diff-body").replaceChildren(el("h3", {}, "What changed from " + from + " to " + to),
        d.changes.length ? el("div", {}, d.changes.map((c) => el("div", { class: "diff-row small" }, el("strong", {}, c.label), el("br"),
          "Before: " + c.before_summary, el("br"), "After: " + c.after_summary))) : el("p", { class: "small" }, "No field changed."));
    } catch (e) { showError($("diff-body"), e); }
  }

  /* ---------- seller note ---------- */
  const noteForm = $("note-form");
  drafts.bind("policybook.note", noteForm);
  noteForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const q = formQuery();
    try {
      const r = await api("POST", "/policies/seller-note", { merchant: q.merchant, date: q.date, channel: q.channel,
        note_text: noteForm.elements.note_text.value, order_ref: noteForm.elements.order_ref.value }, "apply_seller_note");
      const os = r.data.order_specific;
      $("note-result").replaceChildren(el("div", { class: "card" }, badge(r.status), " ", r.data.status_text,
        el("p", {}, "This order: " + (os.summary || JSON.stringify(os.value))),
        el("p", { class: "small" }, "Platform's general rule: " + (r.data.general_rule.summary || "")),
        missingList(r.missing), evidenceList(r.evidence), envelopeFooter(r)));
    } catch (e) { showError($("note-result"), e); }
  });

  /* ---------- downloads, warranty, subscription ---------- */
  document.querySelectorAll("button[data-export]").forEach((b) => b.addEventListener("click", async () => {
    const q = { format: b.dataset.export };
    if ($("export-this").checked && form.elements.merchant.value) q.merchant = form.elements.merchant.value;
    try {
      const out = await api("GET", "/policies/export", q, "export_policies");
      const url = URL.createObjectURL(new Blob([out.content], { type: out.content_type }));
      const a = el("a", { href: url, download: out.filename }); document.body.append(a); a.click(); a.remove();
    } catch (e) { showError($("sub-result"), e); }
  }));

  $("warranty-btn").addEventListener("click", async () => {
    const m = form.elements.merchant.value;
    try {
      const w = await api("GET", "/policies/warranty", m ? { merchant: m } : {}, "view_warranty");
      $("warranty-body").replaceChildren(el("p", { class: "small muted" }, w.note),
        el("ul", { class: "small" }, w.rows.slice(0, 20).map((r) => el("li", {}, r.merchant_id + " " + (r.version || "no version") + (r.effective_to ? " (replaced by " + r.effective_to + ")" : "") + ": " +
          (r.status === "stated" ? (w.responsible_codes[r.value.responsible] || r.value.responsible) +
            (r.value.store_days ? " (store period " + r.value.store_days + " days)" : "") : r.status.replace(/_/g, " "))))));
    } catch (e) { showError($("warranty-body"), e); }
  });

  $("subscribe-btn").addEventListener("click", async () => {
    const m = form.elements.merchant.value;
    if (!m) { $("sub-result").replaceChildren(el("p", { class: "notice warn" }, "Pick a store first.")); return; }
    try {
      const body = { merchants: m };
      if ($("webhook-url").value.trim()) body.webhook_url = $("webhook-url").value.trim();
      const out = await api("POST", "/policies/subscribe", body, "subscribe_policy_changes");
      fill($("sub-result"), el("p", { class: "notice info" }, "Subscribed to " + out.merchants.join(", ") + ". Delivery: " +
        [].concat(out.delivery).join(" and ") + ". " + (out.note || "")),
        out.webhook ? el("p", { class: "small" }, "Webhook secret (shown once, for checking the X-Policybook-Signature header): ", el("code", {}, out.webhook.secret)) : null);
    } catch (e) { showError($("sub-result"), e); }
  });

  /* ---------- sandbox and validator ---------- */
  const sb = $("sandbox-form");
  drafts.bind("policybook.sandbox", sb);
  sb.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const q = JSON.parse(sb.elements.req.value);
      const r = await api("GET", "/policies", q, "look_up_policy");
      $("sandbox-out").textContent = JSON.stringify({ status: r.status, record_version: r.data.record_version,
        fields: (r.data.fields || []).map((f) => ({ group: f.group, status: f.status, summary: f.summary })), missing: r.missing,
        evidence_count: (r.evidence || []).length, result_id: r.result_id, rule_version: r.rule_version }, null, 1);
    } catch (e) { $("sandbox-out").textContent = "Error: " + e.message; }
  });

  const vf = $("validate-form");
  vf.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const body = JSON.parse(vf.elements.records.value);
      const out = await api("POST", "/policies/validate", body, "validate_policy_records");
      $("validate-result").replaceChildren(el("p", { class: "notice " + (out.valid ? "info" : "bad") }, out.valid ? "Valid" : "Refused"),
        el("pre", { class: "code" }, JSON.stringify(out, null, 1)));
    } catch (e) { showError($("validate-result"), e); }
  });

  /* ---------- entry points: ?merchant=...&diff=..., ?result=<id> (dossier link), ?from=home (text sent from the home page) ---------- */
  function merchantFromText(text) {
    const t = String(text || "").trim();
    const url = t.match(/https?:\/\/[^\s"'<>]+/i);
    if (url) return url[0];
    const named = t.match(/return (?:policy|policies)\s+(?:of|for|at|from)\s+([^\n.?!]+)/i) || t.match(/^([^\n.?!]+?)(?:'s)?\s+return (?:policy|policies)/i);
    if (named) return named[1].trim();
    return (t.split(/\n/)[0] || "").slice(0, 80).trim();
  }

  async function openResult(id) {
    try {
      const r = await api("GET", "/results/" + encodeURIComponent(id));
      current = r; render(r);
      const q = r.data.query || {};
      for (const k of ["merchant", "date", "channel", "seller", "region"]) if (q[k] && form.elements[k]) form.elements[k].value = q[k];
      if (r.data.merchant_id) loadHistory(r.data.merchant_id, r.data.record_version);
    } catch (e) { showError($("result"), e); }
  }

  const params = new URLSearchParams(location.search);
  loadCoverage();
  loadMerchants();
  if (params.get("result")) {
    openResult(params.get("result"));
  } else if (params.get("from") === "home") {
    let h = null;
    try { h = JSON.parse(sessionStorage.getItem("dk.handoff") || "null"); } catch (e) { h = null; }
    const m = h && h.text ? merchantFromText(h.text) : "";
    if (m) {
      form.elements.merchant.value = m;
      sessionStorage.removeItem("dk.handoff");
      $("result").replaceChildren(el("p", { class: "small muted" }, "Carried over from the home page: " + m));
      lookup(formQuery()).then(() => {
        if (params.get("diff") && current && current.data.merchant_id) showDiff(current.data.merchant_id, null, params.get("diff"));
      });
    }
  } else if (params.get("merchant")) {
    form.elements.merchant.value = params.get("merchant");
    lookup(formQuery()).then(() => { if (params.get("diff")) showDiff(params.get("merchant"), null, params.get("diff")); });
  }
})();
