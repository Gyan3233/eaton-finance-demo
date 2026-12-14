import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { saveFile, tool } from "./api";

// ------------------------------------------------------------------ context
export type Scope = { cc: string; fy: number; period: number; currency: string; docCurrency: string | null };
export type Panel =
  | { kind: "account"; account: string; name?: string }
  | { kind: "doc"; docNo: string }
  | { kind: "evidence"; item: any }
  | { kind: "answer"; answer: any }
  | DetailPanel
  | { kind: "text"; title: string; text: string };
/** Drill-down list behind one clicked chart bar or table row. `id` identifies the selection and marks the bar as selected. */
export type DetailPanel = { kind: "detail"; id: string; title: string; sub?: string; facts?: [string, ReactNode][]; cols: Col[]; rows: any[]; file: string; fileCc?: string; currency?: string;
  rowTo?: (r: any) => Panel | null; link?: { label: string; run: () => void }; note?: string };
export type Msg = { role: "u"; text: string } | { role: "a"; answer?: any; error?: string; pending?: boolean };
type Ctx = {
  scope: Scope; meta: any; userKey: string;
  open: (p: Panel) => void; go: (view: string, sub?: string) => void; toast: (t: string) => void;
  can: (permission: string) => boolean;
  chats: Record<string, Msg[]>; send: (question: string, opts?: { intent?: string; agent?: string }) => void; clearChat: (agent: string) => void;
  reviews: any[]; review: (exceptionId: string, decision: string, note: string) => Promise<void>;
  fx: any; showInr: boolean; setCompany: (cc: string) => void;
  panel: Panel | null; closePanel: () => void;
};
export const AppCtx = createContext<Ctx>(null as any);
export const useApp = () => useContext(AppCtx);

/** Reporting-currency translation from the maintained period rates.
 *  A spec names the rate: "closing" (default) or "average", optionally ":prior" (period before the selected one)
 *  or "@2026-10" (an explicit period). Balances and open items use closing; P&L activity and postings use average.
 *  If the period has no rate, the latest earlier rate of that type is used and reported as carried forward. */
export type FxSpec = string;
export type FxHit = { rate: number; type: string; fy: number; period: number; carried: boolean; ccy: string };
export function useInr() {
  const { fx, showInr, scope } = useApp();
  const rep: string = fx?.reporting_currency || "INR";
  const hit = (ccy?: string, spec: FxSpec = "closing"): FxHit | null => {
    if (!fx || !ccy || ccy === rep) return null;
    const type = spec.startsWith("average") ? "average" : "closing";
    let fy = scope.fy, period = scope.period;
    const at = /@(\d{4})-(\d{1,2})/.exec(spec);
    if (at) { fy = Number(at[1]); period = Number(at[2]); }
    else if (spec.includes(":prior")) { if (period === 1) { fy -= 1; period = 12; } else period -= 1; }
    let best: any = null;
    for (const r of fx.rates) {
      if (r.currency !== ccy || r.rate_type !== type) continue;
      if (r.fiscal_year > fy || (r.fiscal_year === fy && r.period > period)) continue;
      if (!best || r.fiscal_year > best.fiscal_year || (r.fiscal_year === best.fiscal_year && r.period > best.period)) best = r;
    }
    return best ? { rate: Number(best.rate), type, fy: best.fiscal_year, period: best.period, carried: best.fiscal_year !== fy || best.period !== period, ccy } : null;
  };
  const rate = (ccy?: string, spec?: FxSpec) => hit(ccy, spec)?.rate ?? null;
  const conv = (v: any, ccy?: string, spec?: FxSpec) => { const r = rate(ccy, spec); return r === null || v === null || v === undefined || v === "" ? null : Math.round(Number(v) * r * 100) / 100; };
  const describe = (h: FxHit) => `${h.type} P${pad(h.period)} 1 ${h.ccy} = ${h.rate}${h.carried ? " (carried forward)" : ""}`;
  return { rep, hit, rate, conv, describe, on: showInr && !!fx, wants: (ccy?: string) => showInr && !!fx && !!ccy && ccy !== rep && fx.rates.some((r: any) => r.currency === ccy) };
}
export const colCcy = (label: string) => /\(([A-Z]{3})\)\s*$/.exec(label)?.[1];

export function useTool(name: string, extra: Record<string, any> = {}, ccOverride?: string) {
  const { scope: base, userKey } = useApp();
  const scope = ccOverride ? { ...base, cc: ccOverride } : base;
  const key = JSON.stringify(extra);
  const [state, setState] = useState<{ data: any; error: string | null; denied: boolean; loading: boolean }>({ data: null, error: null, denied: false, loading: true });
  useEffect(() => {
    let live = true;
    setState({ data: null, error: null, denied: false, loading: true });
    tool(name, scope.cc, scope.fy, scope.period, JSON.parse(key))
      .then((data) => live && setState({ data, error: null, denied: false, loading: false }))
      .catch((e) => live && setState({ data: null, error: String(e.message || e), denied: String(e.code || "").startsWith("forbidden"), loading: false }));
    return () => { live = false; };
  }, [name, scope.cc, scope.fy, scope.period, key, userKey]);
  return state;
}

// ------------------------------------------------------------------ formatting
const DECIMALS: Record<string, number> = { JPY: 0, KWD: 3 };
export function money(v: any, ccy?: string) {
  if (v === null || v === undefined || v === "") return "–";
  const d = ccy ? DECIMALS[ccy] ?? 2 : 2;
  return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
}
export function compact(v: any) {
  const n = Number(v), a = Math.abs(n);
  if (a >= 1e9) return (n / 1e9).toFixed(2) + "bn";
  if (a >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return n.toFixed(0);
}
export const fdate = (s: any) => (s ? new Date(String(s).slice(0, 10) + "T00:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "–");
export const human = (s: string) => (s ? s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()) : "");
export const pad = (p: number) => String(p).padStart(2, "0");

const SEV: Record<string, string> = { high: "red", medium: "amb", low: "gry" };
const STATUS: Record<string, string> = { completed: "grn", in_progress: "amb", not_started: "gry", reconciled: "grn", matched: "grn", difference: "red",
  achieved: "grn", "achieved late": "amb", missed: "red", upcoming: "gry", explained: "grn", follow_up: "amb", "pending review": "amb", passed: "grn", ok: "grn", denied: "red", invalid: "amb", error: "red" };
export const Badge = ({ tone = "gry", children }: { tone?: string; children: ReactNode }) => <span className={`b ${tone}`}>{children}</span>;
export const Sev = ({ v }: { v: string }) => <Badge tone={SEV[v]}>{human(v)}</Badge>;
export const Status = ({ v }: { v: string }) => <Badge tone={STATUS[v] || "gry"}>{human(v)}</Badge>;
export const Est = () => <span className="b gry est" title="Estimated from open items and payment history. Not a cash forecast.">ESTIMATE</span>;

// ------------------------------------------------------------------ export
function toCsv(columns: any[], rows: any[]) {
  const esc = (x: any) => { const s = x === null || x === undefined ? "" : String(x); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  return [columns.map((c) => esc(c.label)).join(","), ...rows.map((r) => columns.map((c) => esc(r[c.key])).join(","))].join("\n");
}
export function CopyButton({ title, text, label = "Download CSV", cc }: { title: string; text: () => string; label?: string; cc?: string }) {
  const { open, toast, scope, fx } = useApp();
  const run = async () => {
    const rates = fx ? fx.rates.filter((r: any) => r.fiscal_year === scope.fy && (r.period === scope.period || r.period === scope.period - 1))
      .map((r: any) => `${r.rate_type} P${pad(r.period)} 1 ${r.currency} = ${r.rate}`).join("; ") : "";
    const body = `"SYNTHETIC DATA - not client data"\n"${title.replace(/"/g, '""')}"${rates ? `\n"${fx.reporting_currency} translation: closing rate for balances and open items, average rate for P&L activity and postings. Rates: ${rates}"` : ""}\n${text()}`;
    const name = `${title}${cc || scope.cc ? ` ${cc || scope.cc} P${pad(scope.period)}-${scope.fy}` : ""}`.replace(/[^A-Za-z0-9 ._-]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 90) + ".csv";
    const res = await saveFile(name, body);
    if (res === "saved") { toast(`${name} saved`); return; }
    if (res === "declined") { toast("Download cancelled"); return; }
    try { await navigator.clipboard.writeText(body); toast("Downloads are not available in this view, so the CSV was copied to the clipboard instead"); }
    catch { open({ kind: "text", title, text: body }); }      // neither download nor clipboard: show the text to copy by hand
  };
  return <button className="btn sec sm-btn" onClick={run}>{label}</button>;
}

// ------------------------------------------------------------------ table
export type Col = { key: string; label: string; kind?: string; inrOf?: string; fx?: FxSpec | ((row: any) => FxSpec) | { diff: [string, string] } };
const RIGHT = ["money", "num", "pct"];
export function DataTable({ title, columns: baseCols, rows: baseRows, limit = 12, onRow, note, currency, search, noInr, extra, exportTitle, exportCc, records }:
  { records?: boolean; exportTitle?: string; exportCc?: string; title?: string; columns: Col[]; rows: any[]; limit?: number; onRow?: (r: any) => void; note?: string | null; currency?: string; search?: boolean; noInr?: boolean; extra?: ReactNode }) {
  const { open } = useApp();
  const inr = useInr();
  const [all, setAll] = useState(false);
  const [q, setQ] = useState("");
  // one reporting-currency column after every amount column that is in another currency
  const columns: Col[] = baseCols.flatMap((c) => {
    const ccy = c.kind === "money" ? colCcy(c.label) || currency : undefined;
    return !noInr && ccy && inr.wants(ccy) ? [c, { key: `${c.key}__inr`, label: /\([A-Z]{3}\)\s*$/.test(c.label) ? c.label.replace(/\([A-Z]{3}\)\s*$/, `(${inr.rep})`) : `${c.label} (${inr.rep})`, kind: "money", inrOf: ccy, fx: c.fx }] : [c];
  });
  const hasInr = columns.length > baseCols.length;
  const usedRates = new Map<string, string>();
  const rows = hasInr ? baseRows.map((r) => {
    const x = { ...r };
    columns.forEach((c) => {
      if (!c.inrOf || (typeof c.fx === "object" && c.fx)) return;
      const spec = typeof c.fx === "function" ? c.fx(r) : (c.fx as FxSpec | undefined);
      const h = inr.hit(c.inrOf, spec), v = r[c.key.replace("__inr", "")];
      if (h) usedRates.set(inr.describe(h), "");
      x[c.key] = h && v !== null && v !== undefined && v !== "" ? Math.round(Number(v) * h.rate * 100) / 100 : null;
    });
    columns.forEach((c) => {      // differences are taken between translated values, so they include the rate effect
      if (c.inrOf && typeof c.fx === "object" && c.fx) { const [a, b] = c.fx.diff.map((k) => x[`${k}__inr`]); x[c.key] = a === null || b === null || a === undefined || b === undefined ? null : Math.round((a - b) * 100) / 100; }
    });
    return x;
  }) : baseRows;
  const filtered = q ? rows.filter((r) => columns.some((c) => String(r[c.key] ?? "").toLowerCase().includes(q.toLowerCase()))) : rows;
  const shown = all ? filtered : filtered.slice(0, limit);
  const cell = (c: Col, r: any) => {
    const v = r[c.key];
    switch (c.kind) {
      case "money": return <td key={c.key} className={`r ${Number(v) < 0 ? "neg" : ""} ${c.inrOf ? "inr" : ""}`}>{money(v, c.inrOf ? inr.rep : colCcy(c.label) || currency)}</td>;
      case "num": return <td key={c.key} className="r">{v ?? "–"}</td>;
      case "pct": return <td key={c.key} className="r">{v === null || v === undefined ? "–" : `${v}%`}</td>;
      case "date": return <td key={c.key} style={{ whiteSpace: "nowrap" }}>{fdate(v)}</td>;
      case "doc": return <td key={c.key}><button className="lk" onClick={(e) => { e.stopPropagation(); open({ kind: "doc", docNo: v }); }}>{v}</button></td>;
      case "account": return <td key={c.key}><button className="lk" onClick={(e) => { e.stopPropagation(); open({ kind: "account", account: v, name: r.name || r.account_name }); }}>{v}</button></td>;
      case "sev": return <td key={c.key}><Sev v={v} /></td>;
      case "status": return <td key={c.key}><Status v={v} /></td>;
      case "cat": return <td key={c.key}>{human(v)}</td>;
      case "flag": return <td key={c.key}>{v ? <Badge tone="amb">Yes</Badge> : ""}</td>;
      default: return <td key={c.key}>{v ?? ""}</td>;
    }
  };
  const used = [...usedRates.keys()].sort();
  return (
    <div className="dt">
      {(title || search) && <div className="bar">
        {title && <h2 style={{ margin: 0 }}>{title}</h2>}
        <span className="sp" />
        {search && <input type="search" placeholder="Search..." value={q} onChange={(e) => setQ(e.target.value)} aria-label={`Search ${title || "table"}`} />}
      </div>}
      {records && <h3 className="h3b"><span>Records ({filtered.length})</span>{filtered.length > 0 && <CopyButton title={exportTitle || title || "Table"} cc={exportCc} text={() => toCsv(columns, filtered)} />}</h3>}
      {filtered.length === 0 ? <p className="mut">Nothing to show for this selection.</p> : (
        <div className="tw">
          <table>
            <thead><tr>{columns.map((c) => <th key={c.key} className={`${RIGHT.includes(c.kind || "") ? "r" : ""} ${c.inrOf ? "inr" : ""}`}>{c.label}</th>)}</tr></thead>
            <tbody>{shown.map((r, i) => <tr key={i} className={onRow ? "ck" : ""} onClick={onRow ? () => onRow(r) : undefined}>{columns.map((c) => cell(c, r))}</tr>)}</tbody>
          </table>
        </div>
      )}
      <div className="bar tf">
        <span className="mut sm">{note ? `${note} ` : ""}{used.length > 0 && `${inr.rep} at ${used.slice(0, 4).join("; ")}${used.length > 4 ? `; and ${used.length - 4} more period rates` : ""}. `}{filtered.length > limit && <>{all ? `All ${filtered.length} rows.` : `${limit} of ${filtered.length} rows.`} <button className="lk" onClick={() => setAll(!all)}>{all ? "Show fewer" : "Show all"}</button></>}</span>
        <span className="sp" />
        {extra}
        {filtered.length > 0 && !records && <CopyButton title={exportTitle || title || "Table"} cc={exportCc} text={() => toCsv(columns, filtered)} />}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ bars, cards, states
export function Bars({ items, currency, fmt, max: fixed, fx }: { items: { label: string; value: any; over?: boolean; sub?: string; onClick?: () => void; hint?: string; on?: boolean }[]; currency?: string; fmt?: (v: any) => string; max?: number; fx?: FxSpec }) {
  const inr = useInr();
  const withInr = !fmt && inr.wants(currency);
  const max = fixed ?? Math.max(1, ...items.map((i) => Math.abs(Number(i.value))));
  return <div className={withInr ? "hbs inr" : "hbs"}>
    {withInr && <div className="hb hbh"><span /><span /><span className="n">{currency}</span><span className="n">{inr.rep}</span></div>}
    {items.map((i, k) => {
      const inner = <>
        <span>{i.label}{i.sub && <span className="mut sm"> {i.sub}</span>}</span>
        <span className="t"><span className={`f ${i.over ? "o" : ""}`} style={{ display: "block", width: `${Math.min(100, (Math.abs(Number(i.value)) / max) * 100)}%` }} /></span>
        <span className="n">{fmt ? fmt(i.value) : money(i.value, currency)}</span>
        {withInr && <span className="n inr">{money(inr.conv(i.value, currency, fx), inr.rep)}</span>}
      </>;
      return i.onClick ? <button key={k} className={`hb hbk pick ${i.on ? "on" : ""}`} aria-pressed={!!i.on} onClick={i.onClick} title={i.hint || "Show the records behind this bar"}>{inner}</button> : <div className="hb" key={k}>{inner}</div>;
    })}</div>;
}
export const Progress = ({ pct }: { pct: any }) => <div className="pg" role="img" aria-label={`${pct}% complete`}><i style={{ width: `${Number(pct) || 0}%` }} /></div>;
export const Card = ({ title, right, children }: { title?: ReactNode; right?: ReactNode; children: ReactNode }) =>
  <section className="card">{(title || right) && <div className="card-h">{title && <h2>{title}</h2>}{right}</div>}{children}</section>;
export function State({ s }: { s: { loading: boolean; error: string | null; denied: boolean } }) {
  const { meta } = useApp();
  if (s.denied) return <div className="note"><b>Not available to the {meta.user.role} role.</b> {s.error} Switch role in the blue bar to see this view.</div>;
  if (s.error) return <div className="err"><b>Could not load.</b> {s.error}</div>;
  return <p className="mut">Loading...</p>;
}
export function Kpi({ l, v, n, warn, onClick, amount }: { l: string; v: ReactNode; n?: ReactNode; warn?: boolean; onClick?: () => void; amount?: [any, string, FxSpec?] | null }) {
  const inr = useInr();
  const x = amount && inr.wants(amount[1]) ? inr.conv(amount[0], amount[1], amount[2]) : null;
  return <button className={`kpi ${warn ? "warn" : ""}`} disabled={!onClick} onClick={onClick}><div className="l">{l}</div><div className="v">{v}</div>
    {x !== null && <div className="n inr">{inr.rep} {compact(x)}</div>}<div className="n">{n}</div></button>;
}

// ------------------------------------------------------------------ drawer
const DOC_REF = /^([A-Z0-9]{4})\/(\d{4})\/(\d{10})(?:\/\d+)?$/;
export function Refs({ refs }: { refs: string[] }) {
  const { open } = useApp();
  if (!refs?.length) return <span className="mut">No document references</span>;
  return <span className="evs" style={{ display: "inline-flex", margin: 0 }}>{refs.map((r) => {
    const m = DOC_REF.exec(r);
    return m ? <button key={r} className="lk" onClick={() => open({ kind: "doc", docNo: m[3] })}>{r}</button> : <span key={r} className="ev sap">{r}</span>;
  })}</span>;
}

function AccountPanel({ account, name }: { account: string; name?: string }) {
  const { scope } = useApp();
  const s = useTool("get_gl_line_items", { gl_account: account });
  const lines = s.data?.lines || [];
  const sum = (f: (n: number) => boolean) => lines.map((l: any) => Number(l.amount)).filter(f).reduce((a: number, b: number) => a + b, 0);
  return <>
    <h2>GL account {account} {name}</h2>
    <p className="mut">Line items for {scope.cc}, period {pad(scope.period)}/{scope.fy}. Select a document number to open it.</p>
    {!s.data ? <State s={s} /> : <>
      <h3>Totals from line items</h3>
      <div className="kv"><div>Lines</div><div>{lines.length}</div><div>Debits</div><div>{money(sum((n) => n > 0))} {s.data.currency}</div><div>Credits</div><div>{money(sum((n) => n < 0))} {s.data.currency}</div></div>
      <h3>Line items, largest first</h3>
      <DataTable limit={25} currency={s.data.currency} columns={[{ key: "doc_no", label: "Document", kind: "doc" }, { key: "posting_date", label: "Posted", kind: "date" }, { key: "doc_type", label: "Type" },
        { key: "amount", label: `Amount (${s.data.currency})`, kind: "money", fx: "average" }, { key: "cost_centre", label: "Cost centre" }, { key: "partner", label: "Partner" }, { key: "text", label: "Text" }, { key: "user", label: "User" }]}
        rows={[...lines].sort((a: any, b: any) => Math.abs(Number(b.amount)) - Math.abs(Number(a.amount)))} />
    </>}
  </>;
}

function DocPanel({ docNo }: { docNo: string }) {
  const { scope } = useApp();
  const s = useTool("get_accounting_document", { doc_no: docNo });
  const h = s.data?.header;
  return <>
    <h2>Accounting document {docNo}</h2>
    <p className="mut">Source reference {scope.cc}/{scope.fy}/{docNo}</p>
    {!h ? <State s={s} /> : <>
      <h3>Header</h3>
      <div className="kv">
        <div>Document type</div><div>{h.doc_type}</div><div>Posting date</div><div>{fdate(h.posting_date)} (period {h.period})</div><div>Document date</div><div>{fdate(h.document_date)}</div>
        <div>Reference</div><div>{h.reference || "–"}</div><div>Text</div><div>{h.header_text}</div><div>Entered by</div><div>{h.user} ({h.source})</div>
        <div>Document currency</div><div>{h.doc_currency}</div>
        <div>Balance check</div><div>{s.data.balanced ? <Badge tone="grn">Debits equal credits</Badge> : <Badge tone="red">Out of balance by {money(s.data.net)}</Badge>}</div>
      </div>
      {!s.data.balanced && <div className="err" style={{ marginTop: 12 }}>The line-item data for this document does not balance. One or more lines may be missing from the extract.</div>}
      <h3>Line items</h3>
      <DataTable limit={30} columns={[{ key: "line_no", label: "Line", kind: "num" }, { key: "gl_account", label: "Account", kind: "account" }, { key: "debit_credit", label: "D/C" },
        { key: "amount", label: `Amount (${s.data.lines[0]?.currency || ""})`, kind: "money", fx: `average@${h.fiscal_year}-${h.period}` }, { key: "amount_doc", label: `Doc amount (${h.doc_currency})`, kind: "money", fx: `average@${h.fiscal_year}-${h.period}` },
        { key: "cost_centre", label: "Cost centre" }, { key: "partner", label: "Partner" }, { key: "text", label: "Text" }, { key: "clearing_doc", label: "Cleared by" }]} rows={s.data.lines} />
    </>}
  </>;
}

function DocInline({ docNo }: { docNo: string }) {
  const { open } = useApp();
  const s = useTool("get_accounting_document", { doc_no: docNo });
  if (!s.data) return <State s={s} />;
  const h = s.data.header;
  return <div style={{ marginBottom: 14 }}>
    <p style={{ margin: "0 0 4px" }}><button className="lk" onClick={() => open({ kind: "doc", docNo })}><b>{docNo}</b></button> · {h.doc_type} · posted {fdate(h.posting_date)} · {h.user} ({h.source}) · {h.header_text}</p>
    <DataTable exportTitle={`Document ${docNo} line items`} limit={8} columns={[{ key: "gl_account", label: "Account", kind: "account" }, { key: "amount", label: `Amount (${s.data.lines[0]?.currency || ""})`, kind: "money", fx: `average@${h.fiscal_year}-${h.period}` },
      { key: "cost_centre", label: "Cost centre" }, { key: "partner", label: "Partner" }, { key: "text", label: "Text" }]} rows={s.data.lines} />
  </div>;
}

function EvidencePanel({ item }: { item: any }) {
  const { reviews, review, can, meta } = useApp();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const mine = reviews.filter((r) => r.exception_id === item.id);
  const allowed = can("record_exception_review");
  const docs: string[] = [...new Set<string>((item.refs || []).map((r: string) => DOC_REF.exec(r)?.[3]).filter(Boolean))].slice(0, 4);
  const act = async (decision: string) => {
    setBusy(true); setErr(null);
    try { await review(item.id, decision, note); setNote(""); } catch (e: any) { setErr(String(e.message || e)); } finally { setBusy(false); }
  };
  const csv = () => [["Exception ID", "Severity", "Category", "Title", "Rule", "Amount", "Currency", "Evidence", "Source references", "Suggested action", "Review"].join(","),
    [item.id, item.severity, item.category, item.title, item.rule_id, item.amount ?? "", item.currency ?? "", item.detail, (item.refs || []).join(" | "), item.suggested_action,
      mine.length ? mine[mine.length - 1].decision : "pending review"].map((x) => `"${String(x).replace(/"/g, '""')}"`).join(",")].join("\n");
  return <>
    <h2>{item.title}</h2>
    <div className="bar"><span className="mut">{item.id} · {human(item.category)}</span><span className="sp" /><CopyButton title={`Exception ${item.id}`} text={csv} label="Download finding (CSV)" /></div>
    <div>
      <div>
        <h3>Finding</h3>
        <div className="kv">
          <div>Severity</div><div><Sev v={item.severity} /></div><div>Status</div><div>{mine.length ? <Status v={mine[mine.length - 1].decision} /> : <Badge tone="amb">Pending review</Badge>}</div>
          <div>Rule</div><div><span className="tool" style={{ margin: 0 }}>{item.rule_id}</span></div>
          {item.amount !== null && item.amount !== undefined && <><div>Amount</div><div>{money(item.amount, item.currency)} {item.currency}<InrText v={item.amount} ccy={item.currency} /></div></>}
          <div>Evidence</div><div>{item.detail}</div><div>Source references</div><div><Refs refs={item.refs} /></div>
        </div>
        <h3>Suggested investigation action</h3>
        <div className="rec">{item.suggested_action}</div>
        <div className="note">This is a candidate for investigation produced by a configured rule. It is not a confirmed error or fraud.</div>
        <h3>Review</h3>
        {mine.map((r) => <div key={r.id} className="rec"><Status v={r.decision} /> by {r.user_id} ({r.role}) on {fdate(r.ts)}{r.note ? `: ${r.note}` : ""}</div>)}
        {allowed ? <>
          <label className="sm mut" htmlFor="review-note">Review note (optional)</label>
          <textarea id="review-note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="What was checked and what was found" maxLength={1000} />
          <div className="bar" style={{ marginTop: 8 }}>
            <button className="btn" disabled={busy} onClick={() => act("explained")}>Record as explained</button>
            <button className="btn sec" disabled={busy} onClick={() => act("follow_up")}>Record as needing follow-up</button>
          </div>
          <p className="mut sm">Recording a review saves a note in this application only. It does not post, clear, approve or change anything in SAP.</p>
        </> : <div className="note">Recording a review needs the Finance Analyst, Finance Manager or Approver role. Current role: {meta.user.role}.</div>}
        {err && <div className="err">{err}</div>}
      </div>
      <div>
        <h3>Source documents</h3>
        {docs.length === 0 ? <p className="mut">This finding refers to an account, task or period, not to individual accounting documents. Its references are listed on the left.</p> : docs.map((d) => <DocInline key={d} docNo={d} />)}
      </div>
    </div>
  </>;
}

export function InrText({ v, ccy, fx }: { v: any; ccy?: string; fx?: FxSpec }) {
  const inr = useInr();
  if (!inr.wants(ccy) || inr.conv(v, ccy, fx) === null) return null;
  return <span className="mut sm"> · {inr.rep} {money(inr.conv(v, ccy, fx), inr.rep)}</span>;
}

function DetailList({ d }: { d: DetailPanel }) {
  const { open, scope, closePanel } = useApp();
  const to = d.rowTo;
  return <>
    <h1>{d.title}</h1>
    <div className="mut">{d.sub}{d.sub ? " · " : ""}{scope.cc}, period {pad(scope.period)}/{scope.fy}{d.link && <> · <button className="lk" onClick={() => { closePanel(); d.link!.run(); }}>{d.link.label}</button></>}</div>
    {d.facts && d.facts.length > 0 && <><h3>Summary</h3><div className="kv">{d.facts.flatMap(([k, v], i) => [<div key={`k${i}`}>{k}</div>, <div key={`v${i}`}>{v}</div>])}</div></>}
    <DataTable records exportTitle={d.file} exportCc={d.fileCc} columns={d.cols} rows={d.rows} limit={40} currency={d.currency} onRow={to ? (r) => { const t = to(r); if (t) open(t); } : undefined} />
    <p className="mut sm">Synthetic data. {d.note ? `${d.note} ` : ""}{to ? "Select a row to open the record; a link at the top brings you back to this list." : ""}</p>
  </>;
}

export function AnswerBody({ a, full }: { a: any; full?: boolean }) {
  const { open } = useApp();
  const ccy = a.tables?.[0]?.columns?.find((c: any) => c.kind === "money")?.label.match(/\((\w{3})\)/)?.[1];
  const tables = full ? a.tables : (a.tables || []).slice(0, 1);
  return <>
    {tables?.map((t: any, i: number) => <div key={i} className="at">
      {full ? <h3>{t.title}</h3> : <div className="sm" style={{ fontWeight: 700, margin: "8px 0 2px" }}>{t.title}</div>}
      <DataTable columns={full ? t.columns : t.columns.slice(0, 4)} rows={t.rows} limit={full ? 15 : 5} note={full ? t.note : null} currency={ccy} noInr />
    </div>)}
    {full && a.recommendations?.length > 0 && <><h3>Recommended next actions</h3>{a.recommendations.map((r: any, i: number) => <div key={i} className="rec">{r.action} <span className="mut sm">Based on {r.basis.length} finding{r.basis.length > 1 ? "s" : ""}.</span></div>)}</>}
    {full && a.findings?.length > 0 && <><h3>Findings behind this answer</h3>
      <ul className="dl">{a.findings.map((f: any) => <li key={f.id}><button className="dh" onClick={() => open({ kind: "evidence", item: f })}><Sev v={f.severity} /><span>{f.title}</span></button></li>)}</ul></>}
    {full && a.calculations?.length > 0 && <><h3>Calculation</h3>{a.calculations.map((c: any, i: number) => <p key={i}><span className="tool" style={{ margin: 0 }}>{c.rule_id}</span> <b>{c.name}:</b> {c.formula}</p>)}</>}
    {full && a.limitations?.length > 0 && <><h3>Limitations and assumptions</h3><ul>{a.limitations.map((l: string, i: number) => <li key={i}>{l}</li>)}</ul></>}
  </>;
}

function AnswerPanel({ a }: { a: any }) {
  return <>
    <h2>{a.title}</h2>
    <p className="mut">{a.agent_label} · {a.scope?.company_code}, period {pad(a.scope?.period || 0)}/{a.scope?.fiscal_year}</p>
    <div className="rec" style={{ whiteSpace: "pre-wrap" }}>{a.narrative}</div>
    <AnswerBody a={a} full />
    <p className="mut sm">Agent answers are stated in company code currency. Reporting-currency values are shown in the workspace tables, where each column carries its rate type.</p>
    <h3>Provenance</h3>
    <div>{a.tools_called?.map((t: any, i: number) => <span key={i} className="tool" style={{ marginRight: 6 }}>{t.tool}</span>)}</div>
    <p className="src">Source {a.source_system} · rules {a.rules_version} · wording by the {a.narrative_source} provider from calculated facts · audit record {String(a.execution_id || "").slice(0, 8)}</p>
  </>;
}

export function Drawer({ panel, close, back, backTitle }: { panel: Panel | null; close: () => void; back: (() => void) | null; backTitle?: string }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [close]);
  useEffect(() => { ref.current?.scrollTo({ top: 0 }); }, [panel]);
  if (!panel) return null;
  // The panel slides over the page from the right; the page underneath keeps its layout and stays usable.
  return (
    <aside ref={ref} className={`drawer ${panel.kind === "text" ? "" : "wide"}`} aria-label="Details">
      <button className="x" onClick={close} aria-label="Close panel">×</button>
      {back && panel.kind !== "detail" && <button className="lk back" onClick={back}>← Back{backTitle ? ` to ${backTitle}` : ""}</button>}
      {panel.kind === "detail" && <DetailList key={panel.id} d={panel} />}
      {panel.kind === "account" && <AccountPanel key={panel.account} account={panel.account} name={panel.name} />}
      {panel.kind === "doc" && <DocPanel key={panel.docNo} docNo={panel.docNo} />}
      {panel.kind === "evidence" && <EvidencePanel key={panel.item.id} item={panel.item} />}
      {panel.kind === "answer" && <AnswerPanel a={panel.answer} />}
      {panel.kind === "text" && <><h2>{panel.title}</h2><p className="mut">Select the text and copy it.</p><textarea style={{ minHeight: 260, fontFamily: "Consolas,Menlo,monospace", fontSize: 12 }} readOnly value={panel.text} onFocus={(e) => e.currentTarget.select()} /></>}
    </aside>
  );
}

// ------------------------------------------------------------------ chat
export function Chat({ agent }: { agent: string }) {
  const { chats, send, clearChat, meta, open, scope } = useApp();
  const [q, setQ] = useState("");
  const msgs = chats[agent] || [];
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.scrollTo({ top: box.current.scrollHeight }); }, [msgs.length, msgs[msgs.length - 1]]);
  const samples = meta.sample_questions.filter((s: any) => s.agent === agent);
  const busy = msgs.some((m) => m.role === "a" && m.pending);
  return (
    <aside className="chat" aria-label="Ask the agent">
      <div className="hd">Ask the agent <small>{meta.model_provider === "mock" ? "rule-based" : meta.model_provider} · read-only</small><span className="sp" /><button className="btn sec sm-btn" onClick={() => clearChat(agent)}>Clear</button></div>
      <div className="msgs" ref={box}>
        {msgs.length === 0 && <p className="mut">Pick a suggested question or type your own: a topic, a GL account, a document number, a customer or supplier, or a close task. Ask "what can you answer" for the full list. Answers use {scope.cc}, period {pad(scope.period)}/{scope.fy}. Each answer shows the tools that were called and its source, and is written to the audit log.</p>}
        {msgs.map((m, i) => m.role === "u" ? <div key={i} className="m u"><span>{m.text}</span></div> : (
          <div key={i} className="m a">
            {m.pending ? <div className="bub mut">Working...</div> : m.error ? <div className="err" style={{ margin: 0 }}>{m.error}</div> : <>
              <div className="bub"><b>{m.answer.title}</b>{"\n"}{m.answer.narrative}</div>
              {m.answer.suggestions?.length > 0 && <div className="sug in">{m.answer.suggestions.map((g: any, k: number) =>
                <button key={k} disabled={busy} onClick={() => send(g.ask || g.question, { ...(g.intent ? { intent: g.intent } : {}), agent })}>{g.question}</button>)}</div>}
              {m.answer.tables?.length > 0 && <AnswerBody a={m.answer} />}
              <div>{m.answer.tools_called?.map((t: any, k: number) => <span key={k} className="tool" style={{ marginRight: 4 }}>{t.tool}</span>)}</div>
              {m.answer.intent && <div className="src">Source {m.answer.source_system} · rules {m.answer.rules_version} · audit {String(m.answer.execution_id || "").slice(0, 8)} · <button className="lk" onClick={() => open({ kind: "answer", answer: m.answer })}>Open full answer and evidence</button></div>}
            </>}
          </div>))}
      </div>
      <div className="sug">{samples.map((s: any) => <button key={s.intent} disabled={busy} onClick={() => send(s.question, { intent: s.intent, agent })}>{s.question}</button>)}</div>
      <form className="ask" onSubmit={(e) => { e.preventDefault(); if (q.trim()) { send(q, { agent }); setQ(""); } }}>
        <input id={`ask-${agent}`} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Topic, account, document, customer..." aria-label="Question for the agent" />
        <button className="btn" type="submit" disabled={busy || !q.trim()}>Ask</button>
      </form>
    </aside>
  );
}
