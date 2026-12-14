// Data layer. Live mode calls the FastAPI backend. Demo mode serves the same
// tool results and agent answers from a snapshot produced by
// backend/scripts/build_snapshot.py, and applies the same role and company
// code checks in the browser, so the page works with no server.

import { resolve, type Index, type Resolved } from "./route";

const DEMO: string | undefined = import.meta.env.VITE_DEMO;
export const IS_DEMO = !!DEMO;

export const USERS: { id: string; role: string }[] = [
  { id: "analyst.demo", role: "Finance Analyst" }, { id: "manager.demo", role: "Finance Manager" },
  { id: "business.demo", role: "Business User" }, { id: "buyer.demo", role: "Procurement User" },
  { id: "admin.demo", role: "Platform Administrator" }];
let currentUser = USERS[0].id;
export const setUser = (id: string) => { currentUser = id; };

export class ApiError extends Error {
  code: string;
  constructor(code: string, message: string) { super(message); this.code = code; }
}

let snapshotPromise: Promise<any> | null = null;
function snapshot(): Promise<any> {
  if (!snapshotPromise) {
    const inline = document.getElementById("snapshot");
    snapshotPromise = inline
      ? Promise.resolve(JSON.parse(inline.textContent || "{}"))
      : fetch("./snapshot.json").then((r) => {
          if (!r.ok) throw new Error(`Could not load snapshot.json (${r.status})`);
          return r.json();
        });
  }
  return snapshotPromise;
}

async function http(path: string, body?: any) {
  const r = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { "X-Demo-User": currentUser, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(j?.error?.code || `http_${r.status}`, j?.error?.message || `Request failed (${r.status})`);
  return j;
}

// ---------------------------------------------------------------- demo-mode session state
type AuditRow = { ts: string; user_id: string; role: string; action: string; name: string; company_code: string | null; status: string; error_code: string | null };
const sessionAudit: AuditRow[] = [];
const REVIEW_KEY = "finance-agent-reviews-v1";
let reviewsMem: any[] | null = null;
function loadReviews(): any[] {
  if (reviewsMem) return reviewsMem;
  try { reviewsMem = JSON.parse(localStorage.getItem(REVIEW_KEY) || "[]"); } catch { reviewsMem = []; }
  return reviewsMem!;
}
function saveReviews() { try { localStorage.setItem(REVIEW_KEY, JSON.stringify(reviewsMem)); } catch { /* storage unavailable: kept for this visit only */ } }

async function demoUser() {
  const s = await snapshot();
  const u = s.users[currentUser];
  return { id: currentUser, ...u, tools: new Set<string>(s.roles[u.role] || []) };
}
function log(u: any, action: string, name: string, cc: string | null, status: string, error: string | null = null) {
  sessionAudit.unshift({ ts: new Date().toISOString(), user_id: u.id, role: u.role, action, name, company_code: cc, status, error_code: error });
}
async function demoAuthorise(action: string, permission: string, cc: string | null) {
  const u = await demoUser();
  if (!u.tools.has(permission)) {
    log(u, action, permission, cc, "denied", "forbidden_tool");
    throw new ApiError("forbidden_tool", `Role '${u.role}' is not permitted to use '${permission}'.`);
  }
  if (cc !== null && !u.company_codes.includes(cc)) {
    log(u, action, permission, cc, "denied", "forbidden_company_code");
    throw new ApiError("forbidden_company_code", `User is not assigned company code ${cc}.`);
  }
  return u;
}

// ---------------------------------------------------------------- API
export async function getMeta() {
  if (!IS_DEMO) return http("/api/v1/meta");
  const s = await snapshot();
  const u = await demoUser();
  return { ...s.meta, user: { id: u.id, name: u.name, role: u.role },
    company_codes: s.meta.company_codes.filter((c: any) => u.company_codes.includes(c.code)), permissions: [...u.tools] };
}

export async function getPlatform() {
  if (IS_DEMO) {
    const s = await snapshot();
    return { manifest: s.manifest, roles: s.roles, rules: s.rules, planted: s.planted_scenarios };
  }
  const m = await http("/api/v1/tools");
  return { manifest: m.tools, roles: m.roles ?? null, rules: null, planted: m.planted_scenarios ?? null };
}

export async function getRules(cc: string) {
  if (IS_DEMO) {
    await demoAuthorise("view", "view_rules", null);
    return (await snapshot()).rules[cc];
  }
  return (await http(`/api/v1/rules?company_code=${encodeURIComponent(cc)}`)).resolved;
}

export async function getAudit(): Promise<any[]> {
  if (IS_DEMO) {
    await demoAuthorise("view", "view_audit_log", null);
    return sessionAudit.slice(0, 200);
  }
  return (await http("/api/v1/audit?limit=200")).records;
}

function lineOf(cc: string, fy: number, row: any[], h: any[]) {
  const [doc_no, line_no, gl_account, amount, amount_doc, cost_centre, profit_centre, partner, text, clearing_doc, clearing_date] = row;
  return {
    doc_no, line_no, fiscal_year: fy, period: h[3], posting_date: h[1], doc_type: h[0], gl_account,
    debit_credit: Number(amount) >= 0 ? "debit" : "credit", amount, amount_doc, doc_currency: h[8], cost_centre, profit_centre,
    partner, text: text ?? h[5], reference: h[4], user: h[6], source: h[7], clearing_doc, clearing_date,
    ref: `${cc}/${fy}/${doc_no}/${String(line_no).padStart(3, "0")}`,
  };
}

function emptyOpenItems(base: any, cur: string) {
  return { ...base, currency: cur, amount_basis: "document currency", total_open: "0", open_count: 0, overdue_total: "0",
    overdue_count: 0, overdue_share_pct: null, buckets: base.buckets.map((b: any) => ({ ...b, amount: "0", count: 0 })), by_partner: [], items: [] };
}

export async function tool(name: string, cc: string, fy: number, period: number, extra: Record<string, any> = {}): Promise<any> {
  if (!IS_DEMO) {
    const payload = name === "get_accounting_document" ? { company_code: cc, fiscal_year: fy, ...extra } : { company_code: cc, fiscal_year: fy, period, ...extra };
    return (await http(`/api/v1/tools/${name}`, payload)).result;
  }
  const s = await snapshot();
  const u = await demoAuthorise("tool", name, cc);
  const cur = s.meta.company_codes.find((c: any) => c.code === cc)?.currency;
  let result: any;
  if (name === "get_gl_line_items") {
    const lines = s.lines[cc]
      .filter((r: any[]) => s.headers[cc][r[0]][3] === period && (!extra.gl_account || r[2] === extra.gl_account) && (!extra.cost_centre || r[5] === extra.cost_centre))
      .map((r: any[]) => ({ ...lineOf(cc, fy, r, s.headers[cc][r[0]]), currency: cur }));
    result = { currency: cur, count: lines.length, lines };
  } else if (name === "get_accounting_document") {
    const h = s.headers[cc][extra.doc_no];
    if (!h) { log(u, "tool", name, cc, "error", "document_not_found"); throw new ApiError("document_not_found", `No accounting document ${extra.doc_no} in ${cc}/${fy}.`); }
    const lines = s.lines[cc].filter((r: any[]) => r[0] === extra.doc_no).map((r: any[]) => ({ ...lineOf(cc, fy, r, h), currency: cur }));
    const net = lines.reduce((a: number, l: any) => a + Math.round(Number(l.amount) * 1000), 0);
    result = {
      header: { company_code: cc, fiscal_year: fy, doc_no: extra.doc_no, doc_type: h[0], posting_date: h[1], document_date: h[2], period: h[3],
        reference: h[4], header_text: h[5], user: h[6], source: h[7], doc_currency: h[8] },
      lines, balanced: net === 0, net: (net / 1000).toFixed(2),
    };
  } else {
    const key = `${name}|${cc}|${period}`;
    if (!(key in s.tools)) { log(u, "tool", name, cc, "invalid", "invalid_input"); throw new ApiError("invalid_input", `Period ${fy}/${period} is not available for ${cc}.`); }
    result = extra.document_currency ? s.tools[`${key}|${extra.document_currency}`] ?? emptyOpenItems(s.tools[key], extra.document_currency) : s.tools[key];
    if (name === "get_financial_close_status") result = { ...result, by_company_code: result.by_company_code.filter((b: any) => u.company_codes.includes(b.company_code)) };
  }
  log(u, "tool", name, cc, "ok");
  return result;
}

// ---- demo-mode agent: same routing table and the same answers as the backend
function demoIndex(s: any, u: any, cc: string, period: number): Index {
  const d = s.directory[`${cc}|${period}`];
  if (!d || !u.company_codes.includes(cc)) return { accounts: [], partners: [], tasks: [] };
  const need: Record<string, string> = { AR: "get_receivables_summary", AP: "get_payables_summary" };
  return {
    accounts: u.tools.has("get_gl_balance_summary") ? d.accounts : [],
    partners: d.partners.filter((p: any[]) => u.tools.has(need[p[2]])),
    tasks: u.tools.has("get_financial_close_status") ? d.tasks : [],
  };
}
const col = (key: string, label: string, kind = "text") => ({ key, label, kind });
const p2 = (n: number) => String(n).padStart(2, "0");

function builtAnswer(s: any, question: string, cc: string, fy: number, period: number, intent: string, arg: string | null, agent: string,
  title: string, facts: string[], tables: any[], limitations: string[], tools: string[], method: string) {
  return { execution_id: `demo-${Date.now().toString(36)}`, kind: arg ? "entity" : "topic", intent, arg, agent, agent_label: s.meta.agents[agent], title, question,
    routing: { method, score: null }, scope: { company_code: cc, fiscal_year: fy, period }, narrative: facts.join(" "), narrative_source: "mock",
    facts, tables, findings: [], recommendations: [], calculations: [], limitations, tools_called: tools.map((t) => ({ tool: t, audit_id: null })),
    data_label: s.meta.data_label, source_system: s.meta.source_system, rules_version: s.meta.rules_version };
}

// Mirrors document_detail / document_answer in backend/app/agents/core.py.
async function documentAnswer(s: any, question: string, cc: string, fy: number, period: number, docNo: string, method: string) {
  let d: any;
  const done = (title: string, facts: string[], tables: any[], limitations: string[]) =>
    builtAnswer(s, question, cc, fy, period, "document_detail", docNo, "gl_reconciliation", title, facts, tables, limitations, ["get_accounting_document"], method);
  try { d = await tool("get_accounting_document", cc, fy, period, { doc_no: docNo }); } catch (e) {
    if ((e as ApiError).code !== "document_not_found") throw e;
    return done(`Accounting document ${docNo}`, [`No accounting document ${docNo} exists in ${cc}/${fy}.`], [], []);
  }
  const h = d.header, lines = d.lines, ccy = lines.length ? lines[0].currency : h.doc_currency;
  const facts = [`Document ${h.doc_no} in ${h.company_code}/${h.fiscal_year}: type ${h.doc_type}, posted ${h.posting_date} (period ${p2(Number(h.period))}) by ${h.user}, source ${h.source}, reference ${h.reference || "none"}.`];
  if (h.header_text) facts.push(`Header text: ${h.header_text}.`);
  facts.push(`${lines.length} line items in document currency ${h.doc_currency}; the document ${d.balanced ? "balances." : "does not balance."}`);
  return done(`Accounting document ${h.doc_no}`, facts,
    [{ title: "Line items", note: null, rows: lines, columns: [col("line_no", "Line", "num"), col("gl_account", "Account", "account"), col("debit_credit", "D/C"),
      col("amount", `Amount (${ccy})`, "money"), col("cost_centre", "Cost centre"), col("partner", "Partner"), col("text", "Text")] }],
    ["Read from the accounting document only. Nothing can be posted, reversed or cleared from here."]);
}

// Mirrors exchange_rate_answer in backend/app/agents/core.py, using the rates maintained in this browser.
async function exchangeRateAnswer(s: any, question: string, cc: string, fy: number, period: number, method: string) {
  const fx = await getRates(), rep = fx.reporting_currency;
  const cmp = (a: any, b: any) => a.currency.localeCompare(b.currency) || a.fiscal_year - b.fiscal_year || a.period - b.period || a.rate_type.localeCompare(b.rate_type);
  const rates = [...fx.rates].sort(cmp);
  const facts = [`Amounts are shown in ${rep} beside the company code currency using maintained period rates; ledger amounts are not changed.`];
  for (const c of [...new Set<string>(rates.map((x: any) => x.currency))].sort()) {
    const here: Record<string, string> = {};
    rates.filter((x: any) => x.currency === c && x.fiscal_year === fy && x.period === period).forEach((x: any) => { here[x.rate_type] = x.rate; });
    const parts = ["closing", "average"].filter((t) => t in here).map((t) => `${here[t]} ${rep} (${t})`);
    facts.push(parts.length ? `1 ${c} = ${parts.join(", ")} for period ${p2(period)}/${fy}.`
      : `No ${c} rate is maintained for period ${p2(period)}/${fy}; the latest earlier rate is carried forward.`);
  }
  facts.push("Closing rates translate balances, open items and estimates; average rates translate period activity and postings.");
  return builtAnswer(s, question, cc, fy, period, "exchange_rates", null, "cash_flow", `Exchange rates to ${rep}`, facts,
    [{ title: `Maintained rates to ${rep}`, note: null, rows: rates.map((x: any) => ({ ...x, label: `P${p2(x.period)}/${x.fiscal_year}` })),
      columns: [col("currency", "Currency"), col("label", "Period"), col("rate_type", "Rate type"), col("rate", `${rep} per unit`), col("updated_by", "Maintained by")] }],
    [`${rep} values are a reporting view, not a group-currency ledger. Rates are maintained under Platform > Administration.`], [], method);
}

export async function ask(question: string, cc: string, fy: number, period: number, intent?: string): Promise<any> {
  if (!IS_DEMO) return http("/api/v1/agents/ask", { question, company_code: cc, fiscal_year: fy, period, ...(intent ? { intent } : {}) });
  const s = await snapshot();
  const u = await demoUser();
  const R = s.routing;
  const res: Resolved = intent ? { kind: "topic", intent, score: 0 } : resolve(question, R, demoIndex(s, u, cc, period));
  const method = intent ? "explicit intent" : res.kind === "topic" ? "keyword routing" : res.kind === "entity" ? "named object" : res.kind;
  const plain = (kind: string, title: string, narrative: string, suggestions: any[], name: string, status: string, code: string | null) => {
    log(u, "agent", name, cc, status, code);
    return { kind, intent: null, agent: null, title, question, narrative, facts: [], tables: [], findings: [], recommendations: [], calculations: [],
      limitations: [], tools_called: [], suggestions };
  };
  if (res.kind === "refuse") return plain("refused", "Request declined", R.texts.refused, [], "refused_request", "refused", "write_or_instruction_request");
  if (res.kind === "help") return plain("help", "What you can ask", R.texts.help, [], "help", "ok", null);
  if (res.kind === "ambiguous") return plain("ambiguous", "Which account?", R.texts.ambiguous,
    res.accounts.map(([no, name]) => ({ question: `${no} ${name}`, ask: `account ${no}` })), "ambiguous_account", "invalid", "ambiguous_object");
  const unknown = (near: string[]) => plain("unknown", "Question not recognised",
    `${R.texts.unknown}${near.length ? " The closest things I can answer are below." : ""} Ask 'what can you answer' for the full list.`,
    near.map((k) => R.samples[k]), "unrouted", "invalid", "no_intent");
  if (res.kind === "unknown") return unknown(res.closest);
  const chosen = res.intent;
  try {
    if (chosen === "document_detail") { const a = await documentAnswer(s, question, cc, fy, period, (res as any).arg, method); log(u, "agent", chosen, cc, "ok"); return a; }
    if (chosen === "exchange_rates") { const a = await exchangeRateAnswer(s, question, cc, fy, period, method); log(u, "agent", chosen, cc, "ok"); return a; }
  } catch (e) { log(u, "agent", chosen, cc, "denied", (e as ApiError).code); throw e; }
  const a = s.answers[res.kind === "entity" ? `${chosen}:${res.arg}|${cc}|${period}` : `${chosen}|${cc}|${period}`];
  if (!a) return unknown([]);
  for (const t of a.tools_called) {
    try { await demoAuthorise("agent", t.tool, cc); } catch (e) { log(u, "agent", chosen, cc, "denied", (e as ApiError).code); throw e; }
  }
  a.tools_called.forEach((t: any) => log(u, "tool", t.tool, cc, "ok"));
  log(u, "agent", chosen, cc, "ok");
  return { ...a, question, routing: { method, score: res.kind === "topic" && !intent ? res.score : null } };
}

export async function listReviews(cc: string, fy: number, period: number): Promise<any[]> {
  if (!IS_DEMO) return (await http(`/api/v1/reviews?company_code=${cc}&fiscal_year=${fy}&period=${period}`)).reviews;
  await demoAuthorise("view", "get_financial_exceptions", cc);
  return loadReviews().filter((r) => r.company_code === cc && r.fiscal_year === fy && r.period === period);
}

export async function recordReview(cc: string, fy: number, period: number, exception_id: string, decision: string, note: string): Promise<any> {
  if (!IS_DEMO) return http("/api/v1/reviews", { company_code: cc, fiscal_year: fy, period, exception_id, decision, note });
  const u = await demoAuthorise("review", "record_exception_review", cc);
  const rec = { id: `${Date.now()}`, ts: new Date().toISOString(), company_code: cc, fiscal_year: fy, period, exception_id, decision, note, user_id: u.id, role: u.role };
  loadReviews().push(rec);
  saveReviews();
  log(u, "review", "record_exception_review", cc, "ok");
  return rec;
}

// ---------------------------------------------------------------- exchange rates to the reporting currency
const FX_KEY = "finance-agent-fx-v2";
let fxMem: Record<string, any> = {};
const fxKey = (r: any) => `${r.currency}|${r.fiscal_year}|${r.period}|${r.rate_type}`;
function fxSaved(): Record<string, any> {
  try { return { ...JSON.parse(localStorage.getItem(FX_KEY) || "{}"), ...fxMem }; } catch { return fxMem; }
}
export async function getRates(): Promise<any> {
  if (!IS_DEMO) return http("/api/v1/exchange-rates");
  const base = (await snapshot()).exchange_rates;
  const merged: Record<string, any> = {};
  base.rates.forEach((r: any) => { merged[fxKey(r)] = r; });
  Object.assign(merged, fxSaved());
  return { ...base, rates: Object.values(merged).sort((a: any, b: any) => fxKey(a).localeCompare(fxKey(b), undefined, { numeric: true })) };
}
export async function saveRate(currency: string, fiscal_year: number, period: number, rate_type: string, rate: string): Promise<any> {
  if (!IS_DEMO) {
    if (!(Number(rate) > 0) || !(period >= 1 && period <= 16) || !/^[A-Z]{3}$/.test(currency))
      throw new ApiError("invalid_input", "Enter a rate above zero, a period from 1 to 16 and a three-letter currency.");
    const r = await fetch("/api/v1/exchange-rates", { method: "PUT", headers: { "X-Demo-User": currentUser, "Content-Type": "application/json" }, body: JSON.stringify({ currency, fiscal_year, period, rate_type, rate }) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new ApiError(j?.error?.code || `http_${r.status}`, j?.error?.message || j?.detail?.[0]?.msg || `Request failed (${r.status})`);
    return j;
  }
  const u = await demoAuthorise("config", "maintain_exchange_rates", null);
  if (!(Number(rate) > 0) || !(period >= 1 && period <= 16) || !/^[A-Z]{3}$/.test(currency)) {
    log(u, "config", "maintain_exchange_rates", null, "invalid", "invalid_input");
    throw new ApiError("invalid_input", "Enter a rate above zero, a period from 1 to 16 and a three-letter currency.");
  }
  const rec = { currency, fiscal_year, period, rate_type, rate: String(Number(rate)), updated_by: u.id, updated_at: new Date().toISOString() };
  fxMem = { ...fxMem, [fxKey(rec)]: rec };
  try { localStorage.setItem(FX_KEY, JSON.stringify(fxSaved())); } catch { /* kept for this visit only */ }
  log(u, "config", "maintain_exchange_rates", null, "ok");
  return getRates();
}

// ---------------------------------------------------------------- file download
// Hosted artifact pages save through the platform's downloads capability; a normal browser page uses a link download.
let downloadsCap: Promise<any> | null = null;
function downloadsCapability(): Promise<any> {
  const c = (window as any).claude;
  if (!downloadsCap) downloadsCap = c?.use ? Promise.race([c.use("downloads").catch(() => null), new Promise((r) => setTimeout(() => r(null), 4000))]) : Promise.resolve(null);
  return downloadsCap;
}
downloadsCapability();
export async function saveFile(filename: string, text: string): Promise<"saved" | "declined" | "unavailable"> {
  const cap = await downloadsCapability();
  if (cap) {
    try { await cap.save({ filename, data: "\ufeff" + text }); return "saved"; }
    catch (e: any) { if (e?.code === "declined") return "declined"; }
  }
  let framed = true;
  try { framed = window.self !== window.top; } catch { framed = true; }
  if (framed) return "unavailable";
  const url = URL.createObjectURL(new Blob(["\ufeff" + text], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
  return "saved";
}
