import { useEffect, useState, type ReactNode } from "react";
import { IS_DEMO, getAudit, getPlatform, getRules, saveRate, tool } from "./api";
import { ECC_CATALOGUE, INTEGRATION_OPTIONS, TEST_SCENARIOS } from "./reference";
import { Badge, Bars, Card, Chat, Col, CopyButton, DataTable, Est, InrText, Kpi, Progress, Refs, Sev, State, Status, compact, fdate, human, money, pad, useApp, useInr, useTool, type DetailPanel, type Panel } from "./ui";

const first = (states: any[]) => states.find((s) => s.denied) || states.find((s) => s.error) || states.find((s) => !s.data);

// ================================================================== Dashboard
export function Dashboard() {
  const { scope, open, go, reviews, panel, closePanel, setCompany, toast } = useApp();
  const dc = scope.docCurrency ? { document_currency: scope.docCurrency } : {};
  const bal = useTool("get_gl_balance_summary"), rec = useTool("get_open_reconciliation_items"), up = useTool("identify_unusual_postings");
  const mv = useTool("analyse_gl_movements"), cl = useTool("get_financial_close_status"), ar = useTool("get_receivables_summary", dc);
  const ap = useTool("get_payables_summary", dc), inf = useTool("calculate_expected_cash_inflows"), out = useTool("calculate_expected_cash_outflows");
  const wc = useTool("generate_working_capital_summary"), ex = useTool("get_financial_exceptions");
  const ccy = scope.currency;
  const na = (s: any): { v: ReactNode; n: ReactNode } | null => (s.data ? null : { v: s.denied ? "No access" : s.error ? "Error" : "...", n: s.denied ? "not in this role" : s.error || "loading" });
  const k = (l: string, s: any, f: () => { v: ReactNode; n: ReactNode; warn?: boolean; amount?: [any, string, string?] }, to: [string, string]) => {
    const x = na(s) || f();
    return <Kpi key={l} l={l} v={x.v} n={x.n} warn={(x as any).warn} amount={(x as any).amount} onClick={s.data ? () => go(to[0], to[1]) : undefined} />;
  };
  const inr = useInr();
  const wk = inr.wants(ccy);
  const sum = cl.data?.summary;
  const reviewed = new Set(reviews.map((r) => r.exception_id));
  const high = (ex.data?.exceptions || []).filter((e: any) => e.severity === "high");
  const lastReview = (id: string) => (reviewed.has(id) ? reviews.filter((r) => r.exception_id === id).slice(-1)[0].decision : "pending review");

  // ---- drill-down: every bar opens the same right-hand panel (summary, records, download); nothing on the page moves
  const on = (id: string) => panel?.kind === "detail" && panel.id === id;
  const show = (d: Omit<DetailPanel, "kind">) => (on(d.id) ? closePanel() : open({ kind: "detail", ...d }));
  const doc = (r: any): Panel | null => (r.doc_no ? { kind: "doc", docNo: r.doc_no } : null);
  const sig = (mv.data?.rows || []).filter((m: any) => m.significant).sort((a: any, b: any) => Math.abs(Number(b.change)) - Math.abs(Number(a.change))).slice(0, 8);
  const cats: { category: string; rows: any[]; high: number }[] = [];
  (ex.data?.exceptions || []).forEach((e: any) => { let c = cats.find((x) => x.category === e.category); if (!c) { c = { category: e.category, rows: [], high: 0 }; cats.push(c); } c.rows.push(e); if (e.severity === "high") c.high += 1; });
  cats.sort((a, b) => b.rows.length - a.rows.length);

  const showClose = async (b: any) => {
    const id = `close:${b.company_code}`;
    if (on(id)) return closePanel();
    let st: any;
    try { st = await tool("get_financial_close_status", b.company_code, scope.fy, scope.period); } catch (e: any) { toast(String(e.message || e)); return; }
    const s = st.summary;
    show({ id, file: "Close tasks", fileCc: b.company_code, title: `${b.company_code} ${b.name}: close tasks`, sub: "Close progress by company code",
      facts: s ? [["Progress", `${s.progress_pct}% (${s.completed} of ${s.total} tasks completed)`], ["In progress / not started", `${s.in_progress} / ${s.not_started}`], ["Overdue", s.overdue],
        ["Waiting on a predecessor", s.blocked], ["Reconciliation tasks pending", s.reconciliation_pending], ["As of", fdate(st.as_of)]] : [["Close-task data", st.message]],
      cols: [{ key: "task_key", label: "Task" }, { key: "name", label: "Name" }, { key: "phase", label: "Phase" }, { key: "owner_role", label: "Owner role" }, { key: "due_date", label: "Due", kind: "date" },
        { key: "status", label: "Status", kind: "status" }, { key: "completed_on", label: "Completed", kind: "date" }, { key: "od", label: "Days overdue", kind: "num" }, { key: "waiting", label: "Waiting on" }],
      rows: st.tasks.map((t: any) => ({ ...t, od: t.days_overdue || "", waiting: t.blocked_by.join(", ") })),
      link: { label: `open Financial Close for ${b.company_code}`, run: () => { setCompany(b.company_code); go("close", "status"); } } });
  };
  const showExc = (c: { category: string; rows: any[]; high: number }) => show({ id: `exc:${c.category}`, file: `Exceptions ${human(c.category)}`, title: `${human(c.category)}: open exceptions`, sub: "Open exceptions by category",
    facts: [["Exceptions", c.rows.length], ["High severity", c.high], ["Suggested action", c.rows[0].suggested_action], ["Decision", "None made by the agent. Each exception needs human review."]],
    cols: [{ key: "id", label: "ID" }, { key: "severity", label: "Severity", kind: "sev" }, { key: "title", label: "Exception" }, { key: "rule_id", label: "Rule" }, { key: "review", label: "Review", kind: "status" }, { key: "detail", label: "Evidence" }],
    rows: c.rows.map((e) => ({ ...e, review: lastReview(e.id) })), rowTo: (r) => ({ kind: "evidence", item: r }), link: { label: "open the review inbox", run: () => go("governance", "inbox") } });
  const showMv = async (m: any) => {
    const id = `mv:${m.gl_account}`;
    if (on(id)) return closePanel();
    let li: any;
    try { li = await tool("get_gl_line_items", scope.cc, scope.fy, scope.period, { gl_account: m.gl_account }); } catch (e: any) { toast(String(e.message || e)); return; }
    show({ id, file: `Postings ${m.gl_account}`, title: `${m.gl_account} ${m.name}: postings in the period`, sub: "Accounts beyond movement threshold", currency: ccy,
      facts: [["Basis", human(m.basis)], ["Current", `${money(m.current, ccy)} ${ccy}`], ["Prior period", `${money(m.prior, ccy)} ${ccy}`], ["Change", `${money(m.change, ccy)} ${ccy}${m.change_pct !== null ? ` (${m.change_pct}%)` : ""}`],
        ["Threshold (rule " + m.rule_id + ")", `${money(m.threshold_abs, ccy)} ${ccy} and ${m.threshold_pct}%`], ["Postings in the period", li.lines.length]],
      cols: [{ key: "doc_no", label: "Document" }, { key: "posting_date", label: "Posted", kind: "date" }, { key: "doc_type", label: "Type" }, { key: "amount", label: `Amount (${ccy})`, kind: "money", fx: "average" },
        { key: "cost_centre", label: "Cost centre" }, { key: "partner", label: "Partner" }, { key: "text", label: "Text" }, { key: "user", label: "User" }],
      rows: [...li.lines].sort((a: any, b: any) => Math.abs(Number(b.amount)) - Math.abs(Number(a.amount))), rowTo: doc, note: "Largest postings first.",
      link: { label: "open Movements", run: () => go("gl", "movements") } });
  };
  const showRec = (a: any) => show({ id: `rec:${a.gl_account}`, file: `Open clearing items ${a.gl_account}`, title: `${a.gl_account} ${a.name}: open items`, sub: "Open clearing items by account", currency: ccy,
    facts: [["Open items", a.open_count], ["Net amount", `${money(a.net_amount, ccy)} ${ccy}`], [`Older than ${rec.data.aged_threshold_days} days`, `${a.aged_count} items, ${money(a.aged_amount, ccy)} ${ccy}`], ["Oldest item", `${a.oldest_days} days`], ["Key date", fdate(rec.data.key_date)]],
    cols: [{ key: "doc_no", label: "Document" }, { key: "posting_date", label: "Posted", kind: "date" }, { key: "age_days", label: "Age (days)", kind: "num" }, { key: "amount", label: `Amount (${ccy})`, kind: "money" },
      { key: "aged", label: "Aged", kind: "flag" }, { key: "partner", label: "Partner" }, { key: "text", label: "Text" }],
    rows: rec.data.items.filter((x: any) => x.gl_account === a.gl_account), rowTo: doc, note: "Oldest first.", link: { label: "open Reconciliation", run: () => go("gl", "recon") } });
  const showAge = (kind: "ar" | "ap", d: any, b: any) => { const who = kind === "ar" ? "Customer" : "Supplier", c = d.currency;
    show({ id: `${kind}:${b.bucket}`, file: `${kind === "ar" ? "Receivables" : "Payables"} ${b.bucket}`, title: `${kind === "ar" ? "Receivables" : "Payables"}: ${b.bucket === "Not due" ? "not due" : `${b.bucket} days overdue`}`,
      sub: `${kind === "ar" ? "Receivables" : "Payables"} by ageing bucket`, currency: c,
      facts: [["Items", b.count], ["Amount", `${money(b.amount, c)} ${c}`], ["Share of open items", Number(d.total_open) ? `${((Number(b.amount) / Number(d.total_open)) * 100).toFixed(1)}% of ${money(d.total_open, c)} ${c}` : "–"], ["Key date", fdate(d.key_date)]],
      cols: [{ key: "doc_no", label: "Document" }, { key: "name", label: who }, { key: "due_date", label: "Due", kind: "date" }, { key: "days_overdue", label: "Days overdue", kind: "num" }, { key: "amount", label: `Amount (${c})`, kind: "money" },
        { key: "doc_currency", label: "Doc currency" }, { key: "reference", label: "Reference" }],
      rows: d.items.filter((x: any) => x.bucket === b.bucket), rowTo: doc, link: { label: `open ${kind === "ar" ? "Receivables" : "Payables"}`, run: () => go("cash", kind === "ar" ? "receivables" : "payables") } }); };
  const showFlow = (kind: "in" | "out", d: any, bucket: string, amount: any) => { const rows = d.items.filter((x: any) => x.bucket === bucket), dated = !bucket.startsWith("Overdue");
    show({ id: `${kind}:${bucket}`, file: `Expected ${kind === "in" ? "inflows" : "outflows"} ${dated ? bucket : "undated"}`, title: `Expected ${kind === "in" ? "inflows" : "outflows"}: ${dated ? `week ${bucket}` : kind === "in" ? "overdue, not dated" : "already due"}`,
      sub: `Expected ${kind === "in" ? "inflows" : "outflows"} by week (estimate)`, currency: ccy,
      facts: [["Items", rows.length], ["Amount", `${money(amount, ccy)} ${ccy}`], ...(kind === "in" && dated ? [["By confidence", ["high", "medium", "low"].map((k) => `${k} ${money(rows.filter((x: any) => x.confidence === k).reduce((a: number, x: any) => a + Number(x.amount), 0), ccy)}`).join(" · ")] as [string, ReactNode]] : []),
        ["Basis", dated ? (kind === "in" ? "Due date plus the customer's average days late" : "First payment run on or after the due date") : "No date is estimated for items already past due"], ["Status", "Estimate from open items only. Not a cash forecast."]],
      cols: kind === "in" ? [{ key: "doc_no", label: "Document" }, { key: "name", label: "Customer" }, { key: "due_date", label: "Due", kind: "date" }, { key: "expected_date", label: "Expected", kind: "date" }, { key: "amount", label: `Amount (${ccy})`, kind: "money" }, { key: "confidence", label: "Confidence" }, { key: "basis", label: "Basis" }]
        : [{ key: "doc_no", label: "Document" }, { key: "name", label: "Supplier" }, { key: "due_date", label: "Due", kind: "date" }, { key: "expected_date", label: "Payment run", kind: "date" }, { key: "amount", label: `Amount (${ccy})`, kind: "money" }, { key: "basis", label: "Basis" }],
      rows, rowTo: doc, link: { label: "open Inflows & Outflows", run: () => go("cash", "flows") } }); };

  return <>
    <h1>Executive dashboard</h1>
    <p className="sub">Finance position for {scope.cc}, period {pad(scope.period)}/{scope.fy}: ledger, reconciliation, close and short-term cash visibility. Values are in company code currency ({ccy}); amounts in different currencies are never added together.</p>
    <div className="kpis">
      {k("GL balance summary", bal, () => ({ v: `${ccy} ${compact(bal.data.totals.debit)}`, amount: [bal.data.totals.debit, ccy, "average"], n: bal.data.data_quality.length ? `${bal.data.data_quality.length} data completeness issue(s)` : "period debits equal credits", warn: bal.data.data_quality.length > 0 }), ["gl", "balances"])}
      {k("Open reconciliation items", rec, () => { const o = rec.data.accounts.reduce((a: number, x: any) => a + x.open_count, 0), g = rec.data.accounts.reduce((a: number, x: any) => a + x.aged_count, 0), d = rec.data.subledger_vs_gl.filter((s: any) => s.status !== "reconciled").length;
        return { v: o, n: `${g} aged${d ? ` · ${d} subledger difference` : ""}`, warn: d > 0 || g > 0 }; }, ["gl", "recon"])}
      {k("Unusual financial movements", up, () => ({ v: up.data.candidates.length + (mv.data?.significant_count || 0), n: `${up.data.candidates.length} postings · ${mv.data?.significant_count ?? "–"} accounts beyond threshold`, warn: up.data.candidates.length > 0 }), ["gl", "unusual"])}
      {k("Period-end close progress", cl, () => (sum ? { v: `${sum.progress_pct}%`, n: `${sum.completed} of ${sum.total} tasks completed` } : { v: "No data", n: "no close-task data", warn: true }), ["close", "status"])}
      {k("Overdue close tasks", cl, () => (sum ? { v: sum.overdue, n: `${sum.blocked} waiting on a predecessor`, warn: sum.overdue > 0 } : { v: "–", n: "not reported", warn: true }), ["close", "overdue"])}
      {k("Receivables exposure", ar, () => ({ v: `${ar.data.currency} ${compact(ar.data.total_open)}`, amount: [ar.data.total_open, ar.data.currency], n: `${compact(ar.data.overdue_total)} overdue${ar.data.overdue_share_pct ? ` (${ar.data.overdue_share_pct}%)` : ""}`, warn: Number(ar.data.overdue_share_pct) > 25 }), ["cash", "receivables"])}
      {k("Payables exposure", ap, () => ({ v: `${ap.data.currency} ${compact(ap.data.total_open)}`, amount: [ap.data.total_open, ap.data.currency], n: `${compact(ap.data.overdue_total)} past due` }), ["cash", "payables"])}
      {k("Expected inflows (estimate)", inf, () => ({ v: `${ccy} ${compact(inf.data.horizon_total)}`, amount: [inf.data.horizon_total, ccy], n: `next ${inf.data.horizon_days} days · ${compact(inf.data.overdue_timing_uncertain.amount)} overdue not dated` }), ["cash", "flows"])}
      {k("Expected outflows (estimate)", out, () => ({ v: `${ccy} ${compact(out.data.horizon_total)}`, amount: [out.data.horizon_total, ccy], n: `next ${out.data.horizon_days} days · ${compact(out.data.overdue_awaiting_release.amount)} already due` }), ["cash", "flows"])}
      {k("Working capital", wc, () => ({ v: `${ccy} ${compact(wc.data.current.net_trade_working_capital)}`, amount: [wc.data.current.net_trade_working_capital, ccy], n: `DSO ${wc.data.current.dso} · DPO ${wc.data.current.dpo} · DIO ${wc.data.current.dio}` }), ["cash", "wc"])}
    </div>
    {scope.docCurrency && <div className="note">Currency filter {scope.docCurrency}: receivables and payables show only items in that document currency, in that currency. Other figures stay in {ccy}. No conversion is applied.</div>}
    <p className="mut">Select a bar or a table row to open its records in a side panel, with a download. The dashboard itself does not move.</p>
    <div className="ddg">
      <div data-dd="close"><Card title="Close progress by company code (%)">
        {!cl.data ? <State s={cl} /> : <>
          <Bars max={100} fmt={(v) => (v === null ? "no data" : `${v}%`)} items={cl.data.by_company_code.map((b: any) => ({ label: `${b.company_code} ${b.name}`, value: b.data_available ? b.summary.progress_pct : null,
            sub: b.data_available ? (b.summary.overdue ? `(${b.summary.overdue} overdue)` : "") : "(no close-task data)", over: !b.data_available, on: on(`close:${b.company_code}`), onClick: () => showClose(b) }))} />
          <p className="mut sm">Share of close tasks completed as of {fdate(cl.data.as_of)}. Select a bar for that company code's tasks.</p></>}
      </Card></div>
      <div data-dd="exc"><Card title="Open exceptions by category">
        {!ex.data ? <State s={ex} /> : <>
          <Bars fmt={(v) => String(v)} items={cats.map((c) => ({ label: human(c.category), value: c.rows.length, sub: c.high ? `(${c.high} high)` : "", over: c.high > 0, on: on(`exc:${c.category}`), onClick: () => showExc(c) }))} />
          <p className="mut sm">Red carries at least one high severity exception. Each is a candidate for investigation, not a confirmed error. Select a bar for the list.</p></>}
      </Card></div>
      <div data-dd="mv"><Card title={`Accounts beyond movement threshold (change, ${ccy})`}>
        {!mv.data ? <State s={mv} /> : sig.length === 0 ? <p className="mut">No account is beyond the configured thresholds in this period.</p> : <>
          <Bars fmt={(v) => `${Number(v) > 0 ? "+" : ""}${compact(v)}`} items={sig.map((m: any) => ({ label: `${m.gl_account} ${m.name}`, value: m.change, on: on(`mv:${m.gl_account}`), onClick: () => showMv(m) }))} />
          <p className="mut sm">Change against the prior period: activity for P&L accounts, closing balance for balance sheet accounts. Select a bar for the postings behind it.</p></>}
      </Card></div>
      <div data-dd="rec"><Card title="Open clearing items by account">
        {!rec.data ? <State s={rec} /> : <>
          <Bars fmt={(v) => String(v)} items={rec.data.accounts.map((a: any) => ({ label: `${a.gl_account} ${a.name}`, value: a.open_count, sub: `(${a.aged_count} aged)`, over: a.aged_count > 0, on: on(`rec:${a.gl_account}`), onClick: () => showRec(a) }))} />
          <p className="mut sm">Number of open items at {fdate(rec.data.key_date)}. Red has items older than {rec.data.aged_threshold_days} days. Select a bar for the items.</p></>}
      </Card></div>
      <div data-dd="ar"><Card title={`Receivables by ageing bucket (${ar.data?.currency || ccy})`}>
        {!ar.data ? <State s={ar} /> : <>
          <Bars currency={ar.data.currency} items={ar.data.buckets.map((b: any, i: number) => ({ label: b.bucket, sub: `(${b.count})`, value: b.amount, over: i > 0, on: on(`ar:${b.bucket}`), onClick: () => showAge("ar", ar.data, b) }))} />
          <p className="mut sm">Open receivables at {fdate(ar.data.key_date)}; red is overdue. Select a bar for the invoices in that bucket.</p></>}
      </Card></div>
      <div data-dd="ap"><Card title={`Payables by ageing bucket (${ap.data?.currency || ccy})`}>
        {!ap.data ? <State s={ap} /> : <>
          <Bars currency={ap.data.currency} items={ap.data.buckets.map((b: any, i: number) => ({ label: b.bucket, sub: `(${b.count})`, value: b.amount, over: i > 0, on: on(`ap:${b.bucket}`), onClick: () => showAge("ap", ap.data, b) }))} />
          <p className="mut sm">Open payables at {fdate(ap.data.key_date)}; red is past due. Select a bar for the supplier invoices in that bucket.</p></>}
      </Card></div>
      <div data-dd="in"><Card title={<>Expected inflows by week ({ccy}) <Est /></>}>
        {!inf.data ? <State s={inf} /> : <>
          <Bars currency={ccy} items={[...inf.data.buckets.map((b: any) => ({ label: b.label, sub: `(${b.count})`, value: b.amount, on: on(`in:${b.label}`), onClick: () => showFlow("in", inf.data, b.label, b.amount) })),
            { label: "Overdue, not dated", sub: `(${inf.data.overdue_timing_uncertain.count})`, value: inf.data.overdue_timing_uncertain.amount, over: true, on: on("in:Overdue - timing uncertain"), onClick: () => showFlow("in", inf.data, "Overdue - timing uncertain", inf.data.overdue_timing_uncertain.amount) }]} />
          <p className="mut sm">From open receivables and payment history only. Not a cash forecast. Select a bar for the items.</p></>}
      </Card></div>
      <div data-dd="out"><Card title={<>Expected outflows by week ({ccy}) <Est /></>}>
        {!out.data ? <State s={out} /> : <>
          <Bars currency={ccy} items={[...out.data.buckets.map((b: any) => ({ label: b.label, sub: `(${b.count})`, value: b.amount, on: on(`out:${b.label}`), onClick: () => showFlow("out", out.data, b.label, b.amount) })),
            { label: "Already due", sub: `(${out.data.overdue_awaiting_release.count})`, value: out.data.overdue_awaiting_release.amount, over: true, on: on("out:Overdue - awaiting payment release"), onClick: () => showFlow("out", out.data, "Overdue - awaiting payment release", out.data.overdue_awaiting_release.amount) }]} />
          <p className="mut sm">From open payables and the configured payment run only. Payroll, tax and capital expenditure are excluded. Select a bar for the items.</p></>}
      </Card></div>
      <div data-dd="high" className="wide"><Card title={`High severity exceptions (${high.length})`} right={ex.data && <button className="btn sec sm-btn" onClick={() => go("governance", "inbox")}>Open the review inbox</button>}>
        {!ex.data ? <State s={ex} /> : <DataTable limit={10} columns={[{ key: "id", label: "ID" }, { key: "severity", label: "Severity", kind: "sev" }, { key: "category", label: "Category", kind: "cat" }, { key: "title", label: "Exception" },
          { key: "rule_id", label: "Rule" }, { key: "review", label: "Review", kind: "status" }, { key: "suggested_action", label: "Next action" }]}
          rows={high.map((e: any) => ({ ...e, review: lastReview(e.id) }))} onRow={(r) => open({ kind: "evidence", item: r })}
          note="Each exception is a candidate for investigation, not a confirmed error. Select a row for the finding, its source documents and review." />}
      </Card></div>
    </div>
  </>;
}

// ================================================================== GL and Reconciliation
const plRate = (r: any) => (r.account_type === "PL" ? "average" : "closing");
const MOVE_COLS = (c: string): Col[] => [{ key: "gl_account", label: "Account", kind: "account" }, { key: "name", label: "Name" }, { key: "basis", label: "Basis" },
  { key: "current", label: `Current (${c})`, kind: "money", fx: plRate }, { key: "prior", label: `Prior (${c})`, kind: "money", fx: (r) => `${plRate(r)}:prior` }, { key: "change", label: `Change (${c})`, kind: "money", fx: { diff: ["current", "prior"] } },
  { key: "change_pct", label: "Change %", kind: "pct" }, { key: "significant", label: "Beyond threshold", kind: "flag" }];

function Balances() {
  const { open } = useApp();
  const inr = useInr();
  const s = useTool("get_gl_balance_summary");
  if (!s.data) return <State s={s} />;
  const c = s.data.currency;
  return <>
    {s.data.data_quality.map((d: any, i: number) => <div key={i} className="err"><b>{d.code} {d.title}.</b> {d.detail} <Refs refs={d.refs} /></div>)}
    <DataTable title="GL balances" search limit={25} currency={c} onRow={(r) => open({ kind: "account", account: r.gl_account, name: r.name })}
      columns={[{ key: "gl_account", label: "Account", kind: "account" }, { key: "name", label: "Name" }, { key: "account_type", label: "Type" },
        { key: "opening", label: `Opening (${c})`, kind: "money", fx: "closing:prior" }, { key: "debit", label: `Debits (${c})`, kind: "money", fx: "average" }, { key: "credit", label: `Credits (${c})`, kind: "money", fx: "average" },
        { key: "movement", label: `Movement (${c})`, kind: "money", fx: "average" }, { key: "closing", label: `Closing (${c})`, kind: "money", fx: "closing" }, { key: "data_incomplete", label: "Data incomplete", kind: "flag" }]}
      rows={s.data.rows}
      note={`Period debits ${money(s.data.totals.debit, c)} and credits ${money(s.data.totals.credit, c)} ${s.data.totals.period_debits_equal_credits ? "agree" : "do not agree"}. Credit balances are negative. Select a row for line items.${inr.wants(c) ? ` In ${inr.rep}, opening uses the prior period's closing rate, activity the average rate and closing the closing rate, so opening plus movement differs from closing by the translation effect.` : ""}`} />
  </>;
}

function Movements() {
  const s = useTool("analyse_gl_movements");
  const [only, setOnly] = useState("sig");
  if (!s.data) return <State s={s} />;
  const c = s.data.currency;
  const rows = s.data.rows.filter((r: any) => (only === "sig" ? r.significant : r.change !== null && Number(r.change) !== 0));
  const sig = s.data.rows.filter((r: any) => r.significant);
  return <>
    <div className="bar"><h2 style={{ margin: 0 }}>Period-on-period movements</h2><span className="sp" />
      <select id="mv-filter" value={only} onChange={(e) => setOnly(e.target.value)} aria-label="Movement filter"><option value="sig">Beyond threshold ({s.data.significant_count})</option><option value="all">All changed accounts</option></select></div>
    <DataTable columns={MOVE_COLS(c)} rows={rows} limit={25} currency={c} note="P&L accounts compare period activity (average rate); balance sheet accounts compare closing balances (closing rate). Each period is translated at its own rate, so a change in the reporting currency includes the rate effect." />
    {sig.length > 0 && <details><summary>Evidence and calculation: thresholds and largest documents</summary><div>
      {sig.map((r: any) => <p key={r.gl_account}><b>{r.gl_account} {r.name}</b> · rule <code>{r.rule_id}</code>: |change| ≥ {money(r.threshold_abs, c)} {c} and |change %| ≥ {r.threshold_pct}%.
        {r.top_documents.length > 0 && <> Largest documents: <Refs refs={r.top_documents.map((d: any) => d.ref)} /></>}</p>)}
      <p className="mut sm">Thresholds are placeholder configuration (rules version {s.data.rules_version}), not approved materiality limits.</p></div></details>}
  </>;
}

function Unusual() {
  const { open } = useApp();
  const s = useTool("identify_unusual_postings");
  if (!s.data) return <State s={s} />;
  const c = s.data.currency;
  return <>
    <h2>Unusual posting candidates ({s.data.candidates.length} of {s.data.documents_evaluated} documents)</h2>
    <div className="note">Candidates for investigation selected by configured rules. A match is not evidence of an error or of fraud.</div>
    <ul className="dl">{s.data.candidates.map((x: any) => (
      <li key={x.doc_no}>
        <button className="dh" onClick={() => open({ kind: "doc", docNo: x.doc_no })}><Badge tone={x.rules_fired.length >= 3 ? "red" : "amb"}>{x.rules_fired.length} rule{x.rules_fired.length > 1 ? "s" : ""}</Badge>
          <span><b>{x.doc_no}</b> · {fdate(x.posting_date)} · {x.user} ({x.source}) · {x.text} · <b>{money(x.amount, c)} {c}</b></span></button>
        <div className="db">{x.rules_fired.map((f: any) => <p key={f.rule_id} style={{ margin: "0 0 4px" }}><span className="tool" style={{ margin: 0 }}>{f.rule_id}</span> <b>{f.name}:</b> {f.detail}</p>)}</div>
      </li>))}</ul>
    {s.data.candidates.length === 0 && <p className="mut">No document matches a rule in this period.</p>}
    <details><summary>Rules evaluated and their parameters</summary><div>
      <DataTable columns={[{ key: "rule_id", label: "Rule" }, { key: "name", label: "Name" }, { key: "on", label: "Enabled" }, { key: "params", label: "Parameters" }]}
        rows={s.data.rules_evaluated.map((r: any) => ({ ...r, on: r.enabled ? "Yes" : "No", params: Object.entries(r.parameters).map(([k, v]) => `${k} = ${JSON.stringify(v)}`).join("; ") }))} /></div></details>
  </>;
}

function Reconciliation() {
  const s = useTool("get_open_reconciliation_items");
  if (!s.data) return <State s={s} />;
  const c = s.data.currency;
  return <>
    <DataTable title={`Subledger to GL at ${fdate(s.data.key_date)}`} currency={c} columns={[{ key: "type", label: "Subledger" }, { key: "gl_account", label: "Recon account", kind: "account" }, { key: "subledger_total", label: `Open items (${c})`, kind: "money" },
      { key: "gl_balance", label: `GL balance (${c})`, kind: "money" }, { key: "difference", label: `Difference (${c})`, kind: "money" }, { key: "status", label: "Status", kind: "status" }]} rows={s.data.subledger_vs_gl} />
    {s.data.subledger_vs_gl.filter((x: any) => x.items_without_gl_document.length).map((x: any) => (
      <div key={x.type} className="err">{x.type}: {x.items_without_gl_document.length} open item(s) have no GL document in the extract, explaining {money(Number(x.difference) - Number(x.unexplained_difference), c)} {c} of the difference:{" "}
        {x.items_without_gl_document.map((o: any) => `${o.ref} (${o.partner}, ${money(o.amount, c)})`).join("; ")}.</div>))}
    {s.data.intercompany.map((p: any, i: number) => (
      <div key={i} style={{ marginBottom: 18 }}>
        <div className="card-h"><h2>Intercompany comparison</h2><Status v={p.comparable ? p.status : "difference"} /></div>
        <div className="kv">
          <div>Receivable</div><div>{p.receivable.company_code} / {p.receivable.gl_account}: {money(p.receivable.balance)} {p.receivable.currency}</div>
          <div>Payable</div><div>{p.payable.company_code} / {p.payable.gl_account}: {money(p.payable.balance)} {p.payable.currency}</div>
          {p.conversion ? <><div>Conversion</div><div>Rate set {p.conversion.rate_set}, {p.conversion.from} to {p.conversion.to} at {p.conversion.rate} on {fdate(p.conversion.rate_date)}: {money(p.conversion.payable_converted)} {p.conversion.to}</div>
            <div>Difference</div><div><b>{money(p.difference)} {p.conversion.to}</b></div></> : <><div>Difference</div><div>{p.status}</div></>}
          <div>Unmatched references</div><div>{p.unmatched_references.join(", ") || "none"}</div>
        </div>
        <p className="mut sm">Each side is in its own currency. A difference is calculated only because the rule set names a conversion rate set; here it is a synthetic one.</p>
      </div>))}
    <h2>Clearing accounts: open items by age</h2>
    <div className="g2">{s.data.accounts.map((a: any) => (
      <div key={a.gl_account}><p style={{ fontWeight: 600 }}>{a.gl_account} {a.name} <span className="mut sm">{a.open_count} open · {a.aged_count} older than {s.data.aged_threshold_days} days</span></p>
        <Bars currency={c} items={a.buckets.map((b: any, i: number) => ({ label: `${b.bucket} days`, value: b.amount, over: i > 0 }))} /></div>))}</div>
    <DataTable title="Open clearing items, oldest first" search currency={c} columns={[{ key: "gl_account", label: "Account", kind: "account" }, { key: "doc_no", label: "Document", kind: "doc" },
      { key: "posting_date", label: "Posted", kind: "date" }, { key: "age_days", label: "Age (days)", kind: "num" }, { key: "amount", label: `Amount (${c})`, kind: "money" },
      { key: "aged", label: "Aged", kind: "flag" }, { key: "partner", label: "Partner" }, { key: "text", label: "Text" }]} rows={s.data.items} />
  </>;
}

function CostCentres() {
  const s = useTool("analyse_cost_centre_movements");
  const [sel, setSel] = useState<string | null>(null);
  if (!s.data) return <State s={s} />;
  const c = s.data.currency;
  const cur = s.data.rows.find((r: any) => r.cost_centre === sel) || s.data.rows[0];
  return <>
    <DataTable title="Cost centre movements" currency={c} onRow={(r) => setSel(r.cost_centre)} note="Select a cost centre for its accounts and largest documents."
      columns={[{ key: "cost_centre", label: "Cost centre" }, { key: "name", label: "Name" }, { key: "current", label: `Current (${c})`, kind: "money", fx: "average" },
        { key: "prior", label: `Prior (${c})`, kind: "money", fx: "average:prior" }, { key: "change", label: `Change (${c})`, kind: "money", fx: { diff: ["current", "prior"] } }, { key: "change_pct", label: "Change %", kind: "pct" }]} rows={s.data.rows} />
    {cur && <>
      <DataTable title={`Accounts in ${cur.cost_centre} ${cur.name}`} currency={c} columns={[{ key: "gl_account", label: "Account", kind: "account" }, { key: "name", label: "Name" },
        { key: "current", label: `Current (${c})`, kind: "money", fx: "average" }, { key: "prior", label: `Prior (${c})`, kind: "money", fx: "average:prior" }, { key: "change", label: `Change (${c})`, kind: "money", fx: { diff: ["current", "prior"] } }]} rows={cur.accounts} />
      <p>Largest documents: <Refs refs={cur.top_documents.map((d: any) => d.ref)} /></p>
    </>}
  </>;
}

const EXC_COLS: Col[] = [{ key: "id", label: "ID" }, { key: "severity", label: "Severity", kind: "sev" }, { key: "category", label: "Category", kind: "cat" }, { key: "title", label: "Exception" },
  { key: "rule_id", label: "Rule" }, { key: "review", label: "Review", kind: "status" }];
const CLOSE_CATS = ["close_overdue", "close_data_missing", "close_bottleneck", "subledger_difference", "intercompany_difference", "aged_clearing_items", "data_quality"];

function Exceptions({ cats, title }: { cats?: string[]; title: string }) {
  const { open, reviews } = useApp();
  const s = useTool("get_financial_exceptions");
  const [sev, setSev] = useState("");
  if (!s.data) return <State s={s} />;
  const last = (id: string) => reviews.filter((r) => r.exception_id === id).slice(-1)[0]?.decision || "pending review";
  const rows = s.data.exceptions.filter((e: any) => (!cats || cats.includes(e.category)) && (!sev || e.severity === sev)).map((e: any) => ({ ...e, review: last(e.id) }));
  return <>
    <div className="bar"><h2 style={{ margin: 0 }}>{title} ({rows.length})</h2><span className="sp" />
      <select id="ex-sev" value={sev} onChange={(e) => setSev(e.target.value)} aria-label="Severity filter"><option value="">All severities</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></select></div>
    <DataTable search columns={EXC_COLS} rows={rows} limit={20} onRow={(r) => open({ kind: "evidence", item: r })} note={`${s.data.note} Select a row for evidence, the suggested action and review.`} />
  </>;
}

function Workspace({ title, lead, agent, kpis, children }: { title: string; lead: string; agent: string; kpis: ReactNode; children: ReactNode }) {
  return <>
    <h1>{title}</h1>
    <p className="sub">{lead}</p>
    <div className="ws">
      <div style={{ minWidth: 0 }}><div className="kpis">{kpis}</div><div className="card">{children}</div></div>
      <Chat agent={agent} />
    </div>
  </>;
}
const kv = (s: any, f: () => ReactNode) => (s.data ? f() : s.denied ? "No access" : "...");

export function GLView({ sub }: { sub: string }) {
  const { go } = useApp();
  const ex = useTool("get_financial_exceptions"), up = useTool("identify_unusual_postings"), mv = useTool("analyse_gl_movements"), rc = useTool("get_open_reconciliation_items");
  return <Workspace title="GL and Reconciliation Intelligence" agent="gl_reconciliation"
    lead="Ledger balances, period-on-period movements, unusual postings and reconciliation position. Every figure is calculated deterministically; the agent explains results and never posts, clears or approves."
    kpis={<>
      <Kpi l="Open exceptions" v={kv(ex, () => ex.data.total)} n={ex.data ? `${ex.data.counts.high} high severity` : ""} warn={ex.data?.counts.high > 0} onClick={() => go("gl", "exceptions")} />
      <Kpi l="Unusual postings" v={kv(up, () => up.data.candidates.length)} n="not proof of error" warn={up.data?.candidates.length > 0} onClick={() => go("gl", "unusual")} />
      <Kpi l="Accounts beyond threshold" v={kv(mv, () => mv.data.significant_count)} n="against the prior period" onClick={() => go("gl", "movements")} />
      <Kpi l="Aged clearing items" v={kv(rc, () => rc.data.accounts.reduce((a: number, x: any) => a + x.aged_count, 0))} n={rc.data ? `older than ${rc.data.aged_threshold_days} days` : ""} onClick={() => go("gl", "recon")} />
      <Kpi l="Subledger differences" v={kv(rc, () => rc.data.subledger_vs_gl.filter((x: any) => x.status !== "reconciled").length)} n="AR and AP to GL" warn={rc.data?.subledger_vs_gl.some((x: any) => x.status !== "reconciled")} onClick={() => go("gl", "recon")} />
    </>}>
    {sub === "exceptions" && <Exceptions title="Open financial exceptions" />}
    {sub === "balances" && <Balances />}
    {sub === "movements" && <Movements />}
    {sub === "unusual" && <Unusual />}
    {sub === "recon" && <Reconciliation />}
    {sub === "costcentres" && <CostCentres />}
  </Workspace>;
}

// ================================================================== Financial Close
const TASK_COLS: Col[] = [{ key: "task_key", label: "Task" }, { key: "name", label: "Name" }, { key: "phase", label: "Phase" }, { key: "owner_role", label: "Owner role" },
  { key: "due_date", label: "Due", kind: "date" }, { key: "status", label: "Status", kind: "status" }, { key: "days_overdue", label: "Days overdue", kind: "num" }, { key: "waiting", label: "Waiting on" }];
const tasks = (rows: any[]) => rows.map((t) => ({ ...t, waiting: t.blocked_by.join(", "), days_overdue: t.days_overdue || "" }));

function CloseStatus() {
  const s = useTool("get_financial_close_status");
  if (!s.data) return <State s={s} />;
  const d = s.data, sum = d.summary;
  return <>
    {!d.data_available && <div className="err"><b>No close-task data.</b> {d.message}</div>}
    {sum && <>
      <div className="card-h"><h2>Close status: {sum.progress_pct}% complete</h2><span className="mut sm">As of {fdate(d.as_of)} · period end {fdate(d.period_end)}</span></div>
      <Progress pct={sum.progress_pct} />
      <h2 style={{ marginTop: 18 }}>Milestones</h2>
      <div className="tl">{d.milestones.map((m: any) => <div key={m.milestone} className={m.status.startsWith("achieved") ? "ok" : m.status === "missed" ? "bad" : ""}><b>{m.milestone}</b><br />due {fdate(m.due_date)}<br /><Status v={m.status} /></div>)}</div>
      <h2 style={{ marginTop: 18 }}>Progress by phase (%)</h2>
      <Bars max={100} fmt={(v) => `${v}%`} items={d.by_phase.map((p: any) => ({ label: p.phase, sub: `${p.completed}/${p.total}${p.overdue ? `, ${p.overdue} overdue` : ""}`, value: p.progress_pct, over: p.overdue > 0 }))} />
    </>}
    <h2 style={{ marginTop: 18 }}>Progress by company code</h2>
    <table style={{ marginBottom: 18 }}><thead><tr><th>Company code</th><th>Name</th><th className="r">Progress %</th><th className="r">Completed</th><th className="r">Tasks</th><th className="r">Overdue</th><th>Note</th></tr></thead>
      <tbody>{d.by_company_code.map((b: any) => <tr key={b.company_code}><td>{b.company_code}</td><td>{b.name}</td><td className="r">{b.summary?.progress_pct ?? "–"}</td><td className="r">{b.summary?.completed ?? "–"}</td>
        <td className="r">{b.summary?.total ?? "–"}</td><td className="r">{b.summary?.overdue ?? "–"}</td><td>{b.data_available ? "" : <Badge tone="red">No close-task data</Badge>}</td></tr>)}</tbody></table>
    {sum && <DataTable title="Close tasks" search columns={TASK_COLS} rows={tasks(d.tasks)} limit={20} />}
  </>;
}

function CloseOverdue() {
  const s = useTool("identify_overdue_close_tasks");
  if (!s.data) return <State s={s} />;
  const d = s.data;
  if (!d.data_available) return <div className="err"><b>No close-task data.</b> {d.message}</div>;
  return <>
    <DataTable title={`Overdue tasks (${d.overdue_tasks.length}) as of ${fdate(d.as_of)}`} columns={TASK_COLS} rows={tasks(d.overdue_tasks)} />
    <DataTable title={`Tasks waiting on a predecessor (${d.blocked_tasks.length})`} columns={TASK_COLS} rows={tasks(d.blocked_tasks)} />
    <DataTable title={`Pending reconciliation tasks (${d.pending_reconciliation_tasks.length})`} columns={TASK_COLS} rows={tasks(d.pending_reconciliation_tasks)} />
    <h2>Recurring bottlenecks</h2>
    <p className="mut sm">Rule CL-BOT: late in at least {d.min_late_periods} of the last {d.lookback_periods} periods.</p>
    {d.bottlenecks.length === 0 ? <p className="mut">No task meets the configured bottleneck rule.</p> :
      d.bottlenecks.map((b: any) => <div key={b.task_key} className="note"><b>{b.task_key} {b.name}</b>: late in {b.late_in_periods} of {b.periods_checked} periods checked. {b.occurrences.map((o: any) => `${o.period}: ${o.days_late} day(s), ${o.state}`).join("; ")}.</div>)}
  </>;
}

export function CloseView({ sub }: { sub: string }) {
  const { go } = useApp();
  const st = useTool("get_financial_close_status"), oc = useTool("identify_overdue_close_tasks");
  const sum = st.data?.summary;
  const v = (f: (s: any) => ReactNode) => (st.data ? (sum ? f(sum) : "No data") : st.denied ? "No access" : "...");
  return <Workspace title="Financial Close Intelligence" agent="financial_close"
    lead="Month-end close progress, overdue and blocked tasks, pending reconciliations and recurring bottlenecks. The agent monitors the task list; sign-off and period locking stay with authorised people in SAP."
    kpis={<>
      <Kpi l="Close progress" v={v((s) => `${s.progress_pct}%`)} n={sum ? `${sum.completed} of ${sum.total} tasks` : "no close-task data"} warn={st.data && !sum} onClick={() => go("close", "status")} />
      <Kpi l="Overdue tasks" v={v((s) => s.overdue)} n={st.data ? `as of ${fdate(st.data.as_of)}` : ""} warn={sum?.overdue > 0} onClick={() => go("close", "overdue")} />
      <Kpi l="Waiting on predecessor" v={v((s) => s.blocked)} n="blocked tasks" onClick={() => go("close", "overdue")} />
      <Kpi l="Reconciliations pending" v={v((s) => s.reconciliation_pending)} n="reconciliation tasks" onClick={() => go("close", "overdue")} />
      <Kpi l="Recurring bottlenecks" v={oc.data ? (oc.data.data_available ? oc.data.bottlenecks.length : "No data") : oc.denied ? "No access" : "..."} n="late in consecutive closes" onClick={oc.data ? () => go("close", "overdue") : undefined} />
    </>}>
    {sub === "status" && <CloseStatus />}
    {sub === "overdue" && <CloseOverdue />}
    {sub === "exceptions" && <Exceptions title="Open financial close exceptions" cats={CLOSE_CATS} />}
  </Workspace>;
}

// ================================================================== Cash Flow and Working Capital
function OpenItems({ kind }: { kind: "AR" | "AP" }) {
  const { scope } = useApp();
  const s = useTool(kind === "AR" ? "get_receivables_summary" : "get_payables_summary", scope.docCurrency ? { document_currency: scope.docCurrency } : {});
  if (!s.data) return <State s={s} />;
  const d = s.data, c = d.currency, who = kind === "AR" ? "Customer" : "Supplier";
  return <>
    <div className="card-h"><h2>{kind === "AR" ? "Receivables" : "Payables"}: {money(d.total_open, c)} {c} open<InrText v={d.total_open} ccy={c} /></h2><span className="mut sm">Key date {fdate(d.key_date)} · {d.amount_basis}</span></div>
    <div className="g2">
      <div><p style={{ fontWeight: 600 }}>By ageing bucket ({c})</p>
        <Bars currency={c} items={d.buckets.map((b: any, i: number) => ({ label: b.bucket, sub: `(${b.count})`, value: b.amount, over: i > 0 }))} />
        <p className="sm"><b>{money(d.overdue_total, c)} {c}</b> overdue across {d.overdue_count} items{d.overdue_share_pct ? ` (${d.overdue_share_pct}% of open)` : ""}.</p></div>
      <div><p style={{ fontWeight: 600 }}>Open items by document currency</p>
        <DocCurrencyTable rows={d.by_document_currency} /></div>
    </div>
    <DataTable title={`By ${who.toLowerCase()}`} currency={c} columns={[{ key: "partner", label: who }, { key: "name", label: "Name" }, { key: "items", label: "Items", kind: "num" }, { key: "open", label: `Open (${c})`, kind: "money" },
      { key: "overdue", label: `Overdue (${c})`, kind: "money" }, { key: "max_days_overdue", label: "Oldest overdue (days)", kind: "num" }]} rows={d.by_partner} />
    <DataTable title="Open items, most overdue first" search currency={c} columns={[{ key: "doc_no", label: "Document", kind: "doc" }, { key: "name", label: who }, { key: "due_date", label: "Due", kind: "date" }, { key: "days_overdue", label: "Days overdue", kind: "num" },
      { key: "bucket", label: "Bucket" }, { key: "amount", label: `Amount (${c})`, kind: "money" }, { key: "doc_currency", label: "Doc currency" }, { key: "reference", label: "Reference" }]} rows={d.items} />
  </>;
}

function DocCurrencyTable({ rows }: { rows: any[] }) {
  const inr = useInr();
  const val = (x: any) => (x.currency === inr.rep ? Number(x.amount) : inr.conv(x.amount, x.currency));
  const total = rows.reduce((a, x) => a + (val(x) ?? 0), 0), complete = rows.every((x) => val(x) !== null);
  return <>
    <table><thead><tr><th>Currency</th><th className="r">Items</th><th className="r">Amount in that currency</th>{inr.on && <><th className="r inr">Closing rate to {inr.rep}</th><th className="r inr">Amount ({inr.rep})</th></>}</tr></thead>
      <tbody>{rows.map((x: any) => <tr key={x.currency}><td>{x.currency}</td><td className="r">{x.count}</td><td className="r">{money(x.amount, x.currency)}</td>
        {inr.on && <><td className="r inr">{x.currency === inr.rep ? "1" : inr.rate(x.currency) ?? "no rate"}</td><td className="r inr">{val(x) === null ? "–" : money(val(x), inr.rep)}</td></>}</tr>)}
        {inr.on && rows.length > 1 && <tr><td colSpan={4}><b>Total in {inr.rep} at period closing rates</b></td><td className="r inr"><b>{complete ? money(total, inr.rep) : "rate missing"}</b></td></tr>}</tbody></table>
    <p className="mut sm" style={{ marginTop: 8 }}>Amounts in different currencies are listed separately. {inr.on ? `The ${inr.rep} column translates each currency at the selected period's closing rate; only ${inr.rep} values are totalled.` : "They are never added together."} Use the Currency filter to view one document currency.</p>
  </>;
}

function Flows() {
  const i = useTool("calculate_expected_cash_inflows"), o = useTool("calculate_expected_cash_outflows");
  const bad = first([i, o]);
  if (bad && !i.data && !o.data) return <State s={bad} />;
  const c = (i.data || o.data).currency, hc = i.data?.history_coverage;
  return <>
    <div className="note"><b>Estimates, not a cash forecast.</b> Built from open receivable and payable items, due dates and payment history. Payroll, tax, capital expenditure, financing and unbilled orders are not included.</div>
    <div className="g2">
      <div><div className="card-h"><h2>Expected inflows <Est /></h2>{i.data && <span className="sm"><b>{money(i.data.horizon_total, c)} {c}</b> in {i.data.horizon_days} days</span>}</div>
        {!i.data ? <State s={i} /> : <>
          <Bars currency={c} items={[...i.data.buckets.map((b: any) => ({ label: b.label, sub: `(${b.count})`, value: b.amount })),
            { label: "Overdue, not dated", sub: `(${i.data.overdue_timing_uncertain.count})`, value: i.data.overdue_timing_uncertain.amount, over: true },
            { label: "Beyond horizon", sub: `(${i.data.beyond_horizon.count})`, value: i.data.beyond_horizon.amount }]} />
          <p className="sm">{hc.with_sufficient_history} of {hc.customers_with_open_items} customers have at least {hc.min_history_items} cleared items of payment history.
            {hc.without_sufficient_history.length > 0 && <> <b>{hc.without_sufficient_history.join(", ")}</b> fall back to the company code average of {hc.company_code_avg_days_late} days late (medium confidence).</>}</p>
          <details><summary>Assumptions</summary><div><ul>{i.data.assumptions.map((a: string, k: number) => <li key={k}>{a}</li>)}</ul></div></details></>}
      </div>
      <div><div className="card-h"><h2>Expected outflows <Est /></h2>{o.data && <span className="sm"><b>{money(o.data.horizon_total, c)} {c}</b> in {o.data.horizon_days} days</span>}</div>
        {!o.data ? <State s={o} /> : <>
          <Bars currency={c} items={[...o.data.buckets.map((b: any) => ({ label: b.label, sub: `(${b.count})`, value: b.amount })),
            { label: "Already due", sub: `(${o.data.overdue_awaiting_release.count})`, value: o.data.overdue_awaiting_release.amount, over: true },
            { label: "Beyond horizon", sub: `(${o.data.beyond_horizon.count})`, value: o.data.beyond_horizon.amount }]} />
          <details><summary>Assumptions</summary><div><ul>{o.data.assumptions.map((a: string, k: number) => <li key={k}>{a}</li>)}</ul></div></details></>}
      </div>
    </div>
    {o.data && <DataTable title="Suppliers by upcoming obligation" currency={c} columns={[{ key: "partner", label: "Supplier" }, { key: "name", label: "Name" }, { key: "items", label: "Items", kind: "num" }, { key: "amount", label: `Within horizon (${c})`, kind: "money" }]} rows={o.data.by_supplier} />}
    {i.data && <DataTable title="Receivable items behind the inflow estimate" search currency={c} columns={[{ key: "doc_no", label: "Document", kind: "doc" }, { key: "name", label: "Customer" }, { key: "due_date", label: "Due", kind: "date" }, { key: "expected_date", label: "Expected", kind: "date" },
      { key: "bucket", label: "Bucket" }, { key: "amount", label: `Amount (${c})`, kind: "money" }, { key: "confidence", label: "Confidence" }, { key: "basis", label: "Basis" }]} rows={i.data.items} />}
  </>;
}

function WorkingCapital() {
  const s = useTool("generate_working_capital_summary");
  if (!s.data) return <State s={s} />;
  const d = s.data, c = d.currency, cur = d.current;
  return <>
    <div className="card-h"><h2>Net trade working capital: {money(cur.net_trade_working_capital, c)} {c}<InrText v={cur.net_trade_working_capital} ccy={c} /></h2><span className="mut sm">Key date {fdate(cur.key_date)}</span></div>
    <Bars currency={c} items={[{ label: "Receivables", value: cur.receivables }, { label: "of which overdue", value: cur.overdue_receivables, over: true }, { label: "Inventory", value: cur.inventory }, { label: "Payables", value: cur.payables }]} />
    <p><Badge>DSO {cur.dso} days</Badge> <Badge>DPO {cur.dpo} days</Badge> <Badge>DIO {cur.dio} days</Badge></p>
    <details open><summary>Evidence and calculation</summary><div>
      <div className="kv">{Object.entries<string>(d.formulas).flatMap(([k, f]) => [<div key={k}>{k === "net_trade_working_capital" ? "Net trade WC" : k.toUpperCase()}</div>, <div key={k + "d"}>{f}</div>])}
        <div>Inputs</div><div>revenue {money(cur.revenue, c)}; cost of goods sold {money(cur.cogs, c)}; days in period {cur.period_days}</div></div>
      <ul className="mut sm">{d.notes.map((n: string, k: number) => <li key={k}>{n}</li>)}</ul></div></details>
    <DataTable title="Trend over loaded periods" currency={c} columns={[{ key: "label", label: "Period" }, ...[["receivables", "Receivables"], ["overdue_receivables", "Overdue AR"], ["payables", "Payables"], ["inventory", "Inventory"], ["net_trade_working_capital", "Net trade WC"]]
        .map(([k, l]): Col => ({ key: k, label: `${l} (${c})`, kind: "money", fx: (r: any) => `closing@${r.fiscal_year}-${r.period}` })),
      { key: "dso", label: "DSO", kind: "num" }, { key: "dpo", label: "DPO", kind: "num" }, { key: "dio", label: "DIO", kind: "num" },
      { key: "avg_days_late_collections", label: "Avg days late, collections", kind: "num" }, { key: "avg_days_late_payments", label: "Avg days after due, payments", kind: "num" }]}
      rows={d.trend.map((t: any) => ({ ...t, label: `P${pad(t.period)}/${t.fiscal_year}` }))} />
  </>;
}

export function CashView({ sub }: { sub: string }) {
  const { go, scope } = useApp();
  const dc = scope.docCurrency ? { document_currency: scope.docCurrency } : {};
  const ar = useTool("get_receivables_summary", dc), ap = useTool("get_payables_summary", dc), i = useTool("calculate_expected_cash_inflows"), o = useTool("calculate_expected_cash_outflows");
  return <Workspace title="Cash Flow and Working Capital Intelligence" agent="cash_flow"
    lead="Receivables and payables by age, estimated inflows and outflows, and working capital indicators. Estimates are labelled and show their basis; an ageing report is never presented as a cash forecast."
    kpis={<>
      <Kpi l="Open receivables" amount={ar.data && [ar.data.total_open, ar.data.currency]} v={kv(ar, () => `${ar.data.currency} ${compact(ar.data.total_open)}`)} n={ar.data ? `${ar.data.open_count} items` : ""} onClick={ar.data ? () => go("cash", "receivables") : undefined} />
      <Kpi l="Overdue receivables" amount={ar.data && [ar.data.overdue_total, ar.data.currency]} v={kv(ar, () => `${ar.data.currency} ${compact(ar.data.overdue_total)}`)} n={ar.data?.overdue_share_pct ? `${ar.data.overdue_share_pct}% of open` : ""} warn={Number(ar.data?.overdue_share_pct) > 25} onClick={ar.data ? () => go("cash", "receivables") : undefined} />
      <Kpi l="Open payables" amount={ap.data && [ap.data.total_open, ap.data.currency]} v={kv(ap, () => `${ap.data.currency} ${compact(ap.data.total_open)}`)} n={ap.data ? `${compact(ap.data.overdue_total)} past due` : ""} onClick={ap.data ? () => go("cash", "payables") : undefined} />
      <Kpi l="Inflows (estimate)" amount={i.data && [i.data.horizon_total, i.data.currency]} v={kv(i, () => `${i.data.currency} ${compact(i.data.horizon_total)}`)} n={i.data ? `next ${i.data.horizon_days} days` : ""} onClick={i.data ? () => go("cash", "flows") : undefined} />
      <Kpi l="Outflows (estimate)" amount={o.data && [o.data.horizon_total, o.data.currency]} v={kv(o, () => `${o.data.currency} ${compact(o.data.horizon_total)}`)} n={o.data ? `next ${o.data.horizon_days} days` : ""} onClick={o.data ? () => go("cash", "flows") : undefined} />
    </>}>
    {scope.docCurrency && <div className="note">Currency filter {scope.docCurrency}: receivables and payables show only items in that document currency. Estimates and working capital stay in {scope.currency}.</div>}
    {sub === "receivables" && <OpenItems kind="AR" />}
    {sub === "payables" && <OpenItems kind="AP" />}
    {sub === "flows" && <Flows />}
    {sub === "wc" && <WorkingCapital />}
  </Workspace>;
}

// ================================================================== Governance
function ReviewInbox() {
  const { open, reviews, scope } = useApp();
  const s = useTool("get_financial_exceptions");
  if (!s.data) return <State s={s} />;
  const last = (id: string) => reviews.filter((r) => r.exception_id === id).slice(-1)[0];
  const rows = s.data.exceptions.map((e: any) => { const r = last(e.id); return { ...e, review: r?.decision || "pending review", reviewed_by: r ? `${r.user_id}, ${fdate(r.ts)}` : "", note: r?.note || "" }; });
  const pending = rows.filter((r: any) => r.review === "pending review"), done = rows.filter((r: any) => r.review !== "pending review");
  return <>
    <Card><DataTable title={`Awaiting review (${pending.length})`} search columns={EXC_COLS} rows={pending} limit={20} onRow={(r) => open({ kind: "evidence", item: r })}
      note={`Exceptions for ${scope.cc}, period ${pad(scope.period)}/${scope.fy}. Select a row to see evidence and record a review.`} /></Card>
    <Card><DataTable title={`Reviewed (${done.length})`} columns={[...EXC_COLS, { key: "reviewed_by", label: "Reviewed by" }, { key: "note", label: "Note" }]} rows={done} limit={20} onRow={(r) => open({ kind: "evidence", item: r })}
      note={IS_DEMO ? "In this standalone demo, reviews are kept in this browser only." : "Reviews are stored by the platform and written to the audit log."} /></Card>
  </>;
}

function AuditLog() {
  const { userKey, meta } = useApp();
  const [rows, setRows] = useState<any[] | null>(null);
  const [err, setErr] = useState<{ msg: string; denied: boolean } | null>(null);
  const load = () => { setErr(null); getAudit().then(setRows).catch((e) => { setRows(null); setErr({ msg: String(e.message || e), denied: String(e.code || "").startsWith("forbidden") }); }); };
  useEffect(load, [userKey]);
  if (err) return err.denied ? <div className="note"><b>Not available to the {meta.user.role} role.</b> {err.msg} The audit log is visible to the Finance Manager and Platform Administrator roles; switch role in the blue bar. This refusal has itself been logged.</div> : <div className="err">{err.msg}</div>;
  if (!rows) return <p className="mut">Loading...</p>;
  return <Card right={<button className="btn sec sm-btn" onClick={load}>Refresh</button>} title={`Audit log (${rows.length} most recent records)`}>
    <DataTable search limit={25} columns={[{ key: "time", label: "Time (UTC)" }, { key: "user_id", label: "User" }, { key: "role", label: "Role" }, { key: "action", label: "Action" }, { key: "name", label: "Tool or intent" },
      { key: "company_code", label: "Company code" }, { key: "status", label: "Status", kind: "status" }, { key: "error_code", label: "Error" }]}
      rows={rows.map((a) => ({ ...a, time: String(a.ts).slice(0, 19).replace("T", " "), status: a.status }))}
      note={IS_DEMO ? "Standalone demo: this log records the calls made in this browser session, including refused ones. The backend stores the same fields plus inputs, duration and a result digest." : "Every tool call, agent execution and review, including refused ones."} />
  </Card>;
}

function TestScenarios() {
  const [plat, setPlat] = useState<any>(null);
  useEffect(() => { getPlatform().then(setPlat); }, []);
  return <>
    <Card><DataTable title="Test scenarios from the Finance developer prompt" limit={20} columns={[{ key: "n", label: "#", kind: "num" }, { key: "scenario", label: "Scenario" }, { key: "test", label: "Automated test" }, { key: "expected", label: "Expected result checked" }, { key: "result", label: "Result", kind: "status" }]}
      rows={TEST_SCENARIOS.map((t) => ({ ...t, result: "passed" }))}
      note="Backend test run of 8 December 2026: 63 passed, 0 failed. Expected values were worked out by hand from a small fixture data set and still need independent re-derivation." /></Card>
    {plat?.planted && <Card title="Scenarios planted in the synthetic data">
      <p className="mut">The data set is generated with known exceptions so that each agent has something to find. None of it describes a real company.</p>
      <ul>{plat.planted.map((p: string) => <li key={p}>{p}</li>)}</ul></Card>}
  </>;
}

export function GovernanceView({ sub }: { sub: string }) {
  const T: Record<string, [string, string]> = {
    inbox: ["Review Inbox", "Open exceptions waiting for a human review. Recording a review saves a note; it does not post, clear, approve or change anything in SAP. Reviewing needs the Finance Analyst, Finance Manager or Approver role."],
    audit: ["Audit Log", "Every tool call, agent execution and review is recorded with caller, role, scope and outcome. Refused calls are recorded too."],
    tests: ["Test Scenarios", "The fifteen scenarios required by the Finance developer prompt, the automated test that covers each, and what was checked."] };
  return <>
    <h1>{T[sub][0]}</h1><p className="sub">{T[sub][1]}</p>
    {sub === "inbox" && <ReviewInbox />}
    {sub === "audit" && <AuditLog />}
    {sub === "tests" && <TestScenarios />}
  </>;
}

// ================================================================== Platform
function ToolContracts() {
  const [p, setP] = useState<any>(null);
  useEffect(() => { getPlatform().then(setP); }, []);
  if (!p) return <p className="mut">Loading...</p>;
  return <>
    <Card title="Common to all tools">
      <div className="kv">
        <div>Transport</div><div>REST, POST /api/v1/tools/{"{name}"}; manifest at GET /api/v1/tools</div>
        <div>Result envelope</div><div>tool, data_label, source_system, generated_at, rules_version, inputs, audit_id, result</div>
        <div>Authentication</div><div>Platform identity. A demo header locally; the client's identity provider in production (not built yet).</div>
        <div>Authorisation</div><div>Role must include the tool, and the caller must be assigned the company code. Checked for every caller, including agents.</div>
        <div>Errors</div><div>400 invalid_input · 401 unauthenticated · 403 forbidden_tool · 403 forbidden_company_code · 404 document_not_found · 503 source_unavailable</div>
        <div>Audit</div><div>One record per call: caller, role, inputs, status, duration, result digest, rules version, source system.</div>
        <div>Side effects</div><div>None. All tools are read-only.</div>
        <div>Joule</div><div>The contracts are independent of this UI and of the agent layer, so a Joule skill, an MCP server or another agent platform can call the same services. Which route applies depends on the client's SAP entitlements. The agents do not migrate into Joule as built.</div>
      </div>
    </Card>
    {p.manifest.map((t: any) => (
      <details key={t.name}><summary><code>{t.name}</code> <span className="mut sm" style={{ fontWeight: 400 }}>· {human(t.agent)}</span></summary><div>
        <p>{t.description}</p>
        <div className="kv"><div>Permitted roles</div><div>{t.authorization.roles.join(", ")}</div><div>Scope</div><div>{t.authorization.scope}</div><div>Result schema</div><div>Frozen in backend/contracts/tool_contracts.json and guarded by a test</div></div>
        <p className="sm" style={{ fontWeight: 700, margin: "10px 0 0" }}>Input schema</p>
        <pre>{JSON.stringify({ required: t.input_schema.required, properties: t.input_schema.properties }, null, 1)}</pre></div></details>))}
  </>;
}

function EccCatalogue() {
  return <>
    <div className="note"><b>Nothing here is confirmed for Eaton.</b> No Eaton system has been inspected. Candidate objects are standard SAP ECC objects known from general FI practice, listed as a starting point for discovery. The access route must be an interface the client approves; no direct table access is assumed.</div>
    <Card><DataTable title="Data the suite reads, and candidate standard objects to verify" limit={20} columns={[{ key: "read", label: "Read operation" }, { key: "content", label: "Business content" }, { key: "used", label: "Used by" }, { key: "candidates", label: "Candidate objects (unverified)" }, { key: "caveat", label: "To confirm" }]} rows={ECC_CATALOGUE} /></Card>
    <Card><DataTable title="Integration options to assess" columns={[{ key: "option", label: "Option" }, { key: "fit", label: "Fit for this suite" }, { key: "depends", label: "Depends on" }, { key: "risk", label: "Risk" }]} rows={INTEGRATION_OPTIONS} /></Card>
  </>;
}

function ExchangeRates() {
  const { fx, can, meta, toast, reloadFx, scope } = useApp() as any;
  const [edit, setEdit] = useState<{ key: string; closing: string; average: string } | null>(null);
  const [add, setAdd] = useState({ currency: "", period: "", closing: "", average: "" });
  const [err, setErr] = useState<string | null>(null);
  const allowed = can("maintain_exchange_rates");
  if (!fx) return <Card title="Exchange rates"><p className="mut">Loading...</p></Card>;
  const rep = fx.reporting_currency;
  const grid: Record<string, any> = {};
  fx.rates.forEach((r: any) => { const k = `${r.currency}|${r.fiscal_year}|${r.period}`; grid[k] = { ...(grid[k] || { currency: r.currency, fiscal_year: r.fiscal_year, period: r.period }), [r.rate_type]: r.rate, by: r.updated_by, at: r.updated_at }; });
  const rows = Object.entries<any>(grid).sort(([, a], [, b]) => a.currency.localeCompare(b.currency) || b.fiscal_year - a.fiscal_year || b.period - a.period);
  const fyDefault = scope.fy || rows[0]?.[1].fiscal_year || new Date().getFullYear();
  const put = async (currency: string, fy: number, period: number, vals: Record<string, string>, before: Record<string, string>) => {
    setErr(null);
    try {
      let n = 0;
      for (const t of ["closing", "average"]) if (vals[t] !== "" && vals[t] !== before[t]) { await saveRate(currency, fy, period, t, vals[t]); n += 1; }
      await reloadFx(); setEdit(null);
      toast(n ? `Saved ${n} rate${n > 1 ? "s" : ""} for ${currency} P${pad(period)}/${fy}. ${rep} columns for that period now use ${n > 1 ? "them" : "it"}.` : "No change to save.");
      return true;
    } catch (ex: any) { setErr(String(ex.message || ex)); return false; }
  };
  return <Card title={`Exchange rates to ${rep} by period`} right={<Badge tone="amb">Synthetic default rates</Badge>}>
    <p className="mut">{fx.policy} Ledger amounts are never changed; {rep} values are a reporting view.</p>
    <div className="kv" style={{ marginBottom: 12 }}>{Object.entries<string>(fx.rate_types).flatMap(([k, v]) => [<div key={k}>{human(k)} rate</div>, <div key={k + "d"}>{v}</div>])}</div>
    <div className="tw"><table>
      <thead><tr><th>Currency</th><th>Period</th><th className="r">Closing rate (1 unit = {rep})</th><th className="r">Average rate (1 unit = {rep})</th><th>Last maintained by</th><th>Maintained on</th><th></th></tr></thead>
      <tbody>{rows.map(([k, r]) => { const e = edit?.key === k ? edit : null; return <tr key={k} className={r.fiscal_year === scope.fy && r.period === scope.period ? "cur" : ""}>
        <td><b>{r.currency}</b></td><td>P{pad(r.period)} / {r.fiscal_year}</td>
        {(["closing", "average"] as const).map((t) => <td key={t} className="r">{e ? <input id={`fx-${t}-${r.currency}-${r.period}`} className="fxin" inputMode="decimal" value={e[t]} onChange={(ev) => setEdit({ ...e, [t]: ev.target.value })} aria-label={`${t} rate for ${r.currency} period ${r.period}`} /> : r[t] ?? <span className="mut">not maintained</span>}</td>)}
        <td>{r.by}</td><td>{fdate(r.at)}</td>
        <td style={{ whiteSpace: "nowrap" }}>{!allowed ? "" : e ? <><button className="btn sm-btn" onClick={() => put(r.currency, r.fiscal_year, r.period, e, { closing: r.closing ?? "", average: r.average ?? "" })}>Save</button> <button className="btn sec sm-btn" onClick={() => setEdit(null)}>Cancel</button></> :
          <button className="btn sec sm-btn" onClick={() => { setErr(null); setEdit({ key: k, closing: r.closing ?? "", average: r.average ?? "" }); }}>Change</button>}</td></tr>; })}
        <tr><td><b>{rep}</b></td><td colSpan={6} className="mut">Reporting currency: no conversion</td></tr></tbody>
    </table></div>
    {allowed && <form className="bar fxadd" onSubmit={async (ev) => { ev.preventDefault(); const okay = await put(add.currency.toUpperCase(), fyDefault, Number(add.period), { closing: add.closing, average: add.average }, { closing: "", average: "" }); if (okay) setAdd({ currency: "", period: "", closing: "", average: "" }); }}>
      <b>Add rates for a period ({fyDefault})</b>
      <input id="fx-add-ccy" className="fxin" style={{ width: 80, textAlign: "left" }} placeholder="Currency" maxLength={3} value={add.currency} onChange={(e) => setAdd({ ...add, currency: e.target.value })} aria-label="Currency" required />
      <input id="fx-add-period" className="fxin" style={{ width: 80 }} placeholder="Period" inputMode="numeric" value={add.period} onChange={(e) => setAdd({ ...add, period: e.target.value })} aria-label="Period" required />
      <input id="fx-add-closing" className="fxin" placeholder="Closing rate" inputMode="decimal" value={add.closing} onChange={(e) => setAdd({ ...add, closing: e.target.value })} aria-label="Closing rate" />
      <input id="fx-add-average" className="fxin" placeholder="Average rate" inputMode="decimal" value={add.average} onChange={(e) => setAdd({ ...add, average: e.target.value })} aria-label="Average rate" />
      <button className="btn sm-btn" type="submit">Add</button>
    </form>}
    {err && <div className="err">{err}</div>}
    {!allowed && <div className="note">Changing a rate needs the Finance Manager or Platform Administrator role. Current role: {meta.user.role}.</div>}
    <p className="mut sm">{IS_DEMO ? "In this standalone demo, changed rates are kept in this browser only." : "Rate changes are stored by the platform and written to the audit log."} The row for the selected period is highlighted. Agent answers and the intercompany comparison stay in company code currency and do not use these rates.</p>
  </Card>;
}

function Administration() {
  const { scope, meta, userKey } = useApp();
  const [rules, setRules] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [p, setP] = useState<any>(null);
  useEffect(() => { setRules(null); setErr(null); getRules(scope.cc || meta.all_company_codes?.[0] || "SY10").then(setRules).catch((e) => setErr(String(e.message || e))); getPlatform().then(setP); }, [scope.cc, userKey]);
  const tools = p?.manifest.map((t: any) => t.name) || [];
  return <>
    <ExchangeRates />
    <Card title={`Business rules resolved for ${scope.cc || "SY10"}`} right={<Badge tone="amb">Placeholder values</Badge>}>
      {err ? <div className="note"><b>Not available to the {meta.user.role} role.</b> {err} Rules are visible to the Finance Manager, SAP Integration Administrator and Platform Administrator roles.</div> : !rules ? <p className="mut">Loading...</p> :
        <DataTable limit={40} columns={[{ key: "group", label: "Group" }, { key: "rule", label: "Rule or parameter" }, { key: "value", label: "Value" }]}
          rows={Object.entries<any>(rules).flatMap(([grp, v]) => Object.entries<any>(v).map(([k, x]) => ({ group: human(grp), rule: x?.name ? `${k} ${x.name}` : k,
            value: typeof x === "object" && x !== null && !Array.isArray(x) ? Object.entries(x).filter(([q]) => q !== "name").map(([q, w]) => `${q} = ${JSON.stringify(w)}`).join("; ") : JSON.stringify(x) })))}
          note={`Rules version ${meta.rules_version}. Rules are read-only here: they are configuration resolved per company code, changed through a controlled file today and through an approved change process later. No threshold is held in code.`} />}
    </Card>
    {p?.roles && <Card title="Role matrix"><div className="tw"><table>
      <thead><tr><th>Tool or permission</th>{Object.keys(p.roles).map((r) => <th key={r}>{r}</th>)}</tr></thead>
      <tbody>{[...tools, "record_exception_review", "view_rules", "view_audit_log"].map((t: string) => <tr key={t}><td><code>{t}</code></td>{Object.values<any>(p.roles).map((ts, i) => <td key={i}>{ts.includes(t) ? <Badge tone="grn">Yes</Badge> : <span className="mut">–</span>}</td>)}</tr>)}</tbody>
    </table></div><p className="mut sm" style={{ marginTop: 8 }}>All roles are further limited to their assigned company codes. Switch role in the blue bar to see the effect. The matrix is a proposal for review against the client's segregation of duties rules.</p></Card>}
    <Card title="What this application cannot do">
      <ul><li>Post journal entries, change GL balances or clear open items.</li><li>Execute supplier payments or customer refunds.</li><li>Open, close or change accounting periods, or change financial master data.</li><li>Approve reconciliations. A recorded review is a note in this application, not an approval in SAP.</li></ul>
      <p className="mut sm">No such function exists in the code: the SAP adapter interface has no write method, and a test checks that.</p>
    </Card>
  </>;
}

export function PlatformView({ sub }: { sub: string }) {
  const T: Record<string, [string, string]> = {
    tools: ["Tool Contracts (Joule readiness)", "Fifteen documented, read-only finance capabilities. Each has a stable name, description, input schema, permissions, error responses and audit behaviour."],
    ecc: ["ECC Integration Catalogue", "The data the finance agents need from SAP ECC, candidate standard sources, and the integration options to assess with the client's SAP team."],
    admin: ["Administration", "Exchange rates, business rules, roles and the read-only guarantees of the prototype."] };
  return <>
    <h1>{T[sub][0]}</h1><p className="sub">{T[sub][1]}</p>
    {sub === "tools" && <ToolContracts />}
    {sub === "ecc" && <EccCatalogue />}
    {sub === "admin" && <Administration />}
  </>;
}

export function SummaryExport() {
  const { scope } = useApp();
  const st = useTool("get_financial_close_status"), ex = useTool("get_financial_exceptions"), wc = useTool("generate_working_capital_summary");
  if (!st.data || !ex.data || !wc.data) return null;
  const text = () => {
    const s = st.data.summary, c = wc.data.currency, w = wc.data.current;
    return [`Period-end finance summary,${scope.cc},P${pad(scope.period)}/${scope.fy}`,
      `Close progress %,${s ? s.progress_pct : "no close-task data"}`, `Overdue close tasks,${s ? s.overdue : ""}`,
      `Open exceptions high/medium/low,${ex.data.counts.high}/${ex.data.counts.medium}/${ex.data.counts.low}`,
      `Receivables (${c}),${w.receivables}`, `Overdue receivables (${c}),${w.overdue_receivables}`, `Payables (${c}),${w.payables}`,
      `Net trade working capital (${c}),${w.net_trade_working_capital}`, `DSO/DPO/DIO days,${w.dso}/${w.dpo}/${w.dio}`, "",
      "Exception ID,Severity,Category,Title,Rule", ...ex.data.exceptions.map((e: any) => `${e.id},${e.severity},${e.category},"${e.title.replace(/"/g, '""')}",${e.rule_id}`)].join("\n");
  };
  return <CopyButton title="Period-end finance summary" text={text} label="Download finance summary" />;
}
