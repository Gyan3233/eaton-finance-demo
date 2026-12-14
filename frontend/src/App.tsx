import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { IS_DEMO, USERS, ask, getMeta, getRates, listReviews, recordReview, setUser, tool } from "./api";
import { AppCtx, Drawer, pad, type Msg, type Panel, type Scope } from "./ui";
import { CashView, CloseView, Dashboard, GLView, GovernanceView, PlatformView, SummaryExport } from "./views";

const SECTIONS: Record<string, { label: string; agent?: string; subs: [string, string][] }> = {
  dashboard: { label: "Dashboard", subs: [] },
  gl: { label: "GL & Reconciliation", agent: "gl_reconciliation", subs: [["exceptions", "Exceptions"], ["balances", "Balances"], ["movements", "Movements"], ["unusual", "Unusual Postings"], ["recon", "Reconciliation"], ["costcentres", "Cost Centres"]] },
  close: { label: "Financial Close", agent: "financial_close", subs: [["status", "Close Status"], ["overdue", "Overdue & Bottlenecks"], ["exceptions", "Close Exceptions"]] },
  cash: { label: "Cash Flow", agent: "cash_flow", subs: [["receivables", "Receivables"], ["payables", "Payables"], ["flows", "Inflows & Outflows"], ["wc", "Working Capital"]] },
  governance: { label: "Governance", subs: [["inbox", "Review Inbox"], ["audit", "Audit Log"], ["tests", "Test Scenarios"]] },
  platform: { label: "Platform", subs: [["tools", "Tool Contracts (Joule)"], ["ecc", "ECC Integration Catalogue"], ["admin", "Administration"]] },
};
const VIEW_OF_AGENT: Record<string, string> = { gl_reconciliation: "gl", financial_close: "close", cash_flow: "cash" };
const DATA_VIEWS = ["dashboard", "gl", "close", "cash"];
const viewFromHash = () => { const h = location.hash.replace("#", ""); return SECTIONS[h] ? h : "dashboard"; };
const LOGO_KEY = "finance-agent-client-logo-v1";

const Globe = () => <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="1.6" aria-hidden="true"><circle cx="12" cy="12" r="10" /><path d="M2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20" /></svg>;
const Person = () => <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="1.8" aria-hidden="true"><circle cx="12" cy="8" r="4" /><path d="M4 21c0-4.4 3.6-8 8-8s8 3.6 8 8" /></svg>;
const Search = () => <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#005eb8" strokeWidth="2.4" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M21 21l-4.3-4.3" /></svg>;

export default function App() {
  const [userId, setUserId] = useState(USERS[0].id);
  const [meta, setMeta] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [cc, setCc] = useState("");
  const [period, setPeriod] = useState<{ fiscal_year: number; period: number } | null>(null);
  const [docCurrency, setDocCurrency] = useState<string | null>(null);
  const [currencies, setCurrencies] = useState<string[]>([]);
  const [view, setView] = useState(viewFromHash());
  const [subs, setSubs] = useState<Record<string, string>>({});
  const [panels, setPanels] = useState<Panel[]>([]);
  const panel = panels[panels.length - 1] || null;
  // A drill-down list always starts a fresh trail; records opened from it stack on top so Back returns to the list.
  const setPanel = useCallback((p: Panel | null) => setPanels((ps) => (!p ? [] : p.kind === "detail" ? [p] : [...ps, p].slice(-8))), []);
  const [fx, setFx] = useState<any>(null);
  const [showInr, setShowInr] = useState(true);
  const reloadFx = useCallback(() => getRates().then(setFx).catch(() => setFx(null)), []);
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const [chats, setChats] = useState<Record<string, Msg[]>>({});
  const [reviews, setReviews] = useState<any[]>([]);
  const [excCount, setExcCount] = useState<string[] | null>(null);
  const [logo, setLogo] = useState<string | null>(() => { try { return localStorage.getItem(LOGO_KEY); } catch { return null; } });
  const [gq, setGq] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const toastTimer = useRef<number>();

  const toast = useCallback((t: string) => { setToastMsg(t); window.clearTimeout(toastTimer.current); toastTimer.current = window.setTimeout(() => setToastMsg(null), 2600); }, []);

  useEffect(() => {
    const onHash = () => setView(viewFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // identity: reload what this user may see
  useEffect(() => {
    setUser(userId);
    setPanel(null);
    reloadFx();
    getMeta().then((m) => {
      setMeta(m);
      const keep = m.company_codes.find((c: any) => c.code === cc) || m.company_codes[0];
      setCc(keep ? keep.code : "");
      setPeriod((p) => (keep ? keep.periods.find((x: any) => x.period === p?.period) || keep.periods[keep.periods.length - 1] : null));
    }).catch((e) => setError(String(e.message || e)));
  }, [userId]);

  const company = meta?.company_codes.find((c: any) => c.code === cc);
  const scope: Scope = useMemo(() => ({ cc: company ? cc : "", fy: period?.fiscal_year ?? 0, period: period?.period ?? 0, currency: company?.currency ?? "", docCurrency }), [cc, period, company, docCurrency]);
  const can = useCallback((p: string) => !!meta?.permissions?.includes(p), [meta]);

  // scope-dependent state: document currencies, reviews, exception ids for the governance badge
  useEffect(() => {
    setDocCurrency(null); setChats({}); setCurrencies([]); setReviews([]); setExcCount(null);
    if (!scope.cc || !meta) return;
    let live = true;
    const { cc: c, fy, period: p } = scope;
    Promise.allSettled(["get_receivables_summary", "get_payables_summary"].map((t) => tool(t, c, fy, p))).then((rs) => {
      if (live) setCurrencies([...new Set(rs.flatMap((r) => (r.status === "fulfilled" ? r.value.by_document_currency.map((x: any) => x.currency) : [])))].sort() as string[]);
    });
    listReviews(c, fy, p).then((r) => live && setReviews(r)).catch(() => undefined);
    tool("get_financial_exceptions", c, fy, p).then((r) => live && setExcCount(r.exceptions.map((e: any) => e.id))).catch(() => undefined);
    return () => { live = false; };
  }, [scope.cc, scope.fy, scope.period, meta?.user.id]);

  const go = useCallback((v: string, sub?: string) => {
    if (sub) setSubs((s) => ({ ...s, [v]: sub }));
    if (location.hash !== `#${v}`) location.hash = v;
    setPanels([]);          // a side panel belongs to the view it was opened from
    setView(v);
    window.scrollTo({ top: 0 });
  }, []);
  const close = useCallback(() => setPanels([]), []);
  const back = useCallback(() => setPanels((ps) => ps.slice(0, -1)), []);
  const setCompany = useCallback((code: string) => { const c = meta?.company_codes.find((x: any) => x.code === code); if (c) { setCc(code); setPeriod((p) => c.periods.find((x: any) => x.period === p?.period) || c.periods[c.periods.length - 1]); setPanels([]); } }, [meta]);

  const send = useCallback(async (question: string, opts: { intent?: string; agent?: string } = {}) => {
    const q = question.trim();
    if (!q) return;
    if (!scope.cc) { toast("This role has no company code assigned, so the agents cannot be asked."); return; }
    const put = (agent: string, f: (m: Msg[]) => Msg[]) => setChats((c) => ({ ...c, [agent]: f(c[agent] || []) }));
    if (opts.agent) put(opts.agent, (m) => [...m, { role: "u", text: q }, { role: "a", pending: true }]);
    else toast("Routing your question to the right agent...");
    let target = opts.agent, reply: Msg;
    try {
      const a = await ask(q, scope.cc, scope.fy, scope.period, opts.intent);
      target = target || a.agent || SECTIONS[viewFromHash()].agent || "gl_reconciliation";
      reply = { role: "a", answer: a };
    } catch (e: any) {
      target = target || SECTIONS[viewFromHash()].agent || "gl_reconciliation";
      reply = { role: "a", error: String(e.message || e) };
    }
    if (opts.agent) put(target!, (m) => [...m.filter((x) => !(x.role === "a" && x.pending)), reply]);
    else { put(target!, (m) => [...m, { role: "u", text: q }, reply]); go(VIEW_OF_AGENT[target!]); }
  }, [scope, go, toast]);
  const clearChat = useCallback((agent: string) => setChats((c) => ({ ...c, [agent]: [] })), []);

  const review = useCallback(async (exceptionId: string, decision: string, note: string) => {
    const rec = await recordReview(scope.cc, scope.fy, scope.period, exceptionId, decision, note);
    setReviews((r) => [...r, rec]);
    toast(`Review recorded for ${exceptionId}. Nothing was changed in SAP.`);
  }, [scope, toast]);

  const onLogo = (file?: File) => {
    if (!file) return;
    if (!/^image\/(png|jpeg|svg\+xml|webp)$/.test(file.type) || file.size > 400_000) { toast("Choose a PNG, JPEG, SVG or WebP image under 400 KB."); return; }
    const fr = new FileReader();
    fr.onload = () => { const data = String(fr.result); setLogo(data); try { localStorage.setItem(LOGO_KEY, data); } catch { /* kept for this visit only */ } toast("Logo added. It is stored in this browser only."); };
    fr.readAsDataURL(file);
  };

  const ctx = useMemo(() => meta && { scope, meta, userKey: meta.user.id, open: setPanel, go, toast, can, chats, send, clearChat, reviews, review, fx, showInr, setCompany, reloadFx, panel, closePanel: close },
    [scope, meta, go, toast, can, chats, send, clearChat, reviews, review, fx, showInr, setCompany, reloadFx, panel, close]);

  if (error) return <main><div className="err">Could not start the workspace: {error}</div></main>;
  if (!meta || !ctx) return <main><p className="mut">Loading the finance workspace...</p></main>;

  const section = SECTIONS[view];
  const sub = subs[view] || section.subs[0]?.[0];
  const reviewed = new Set(reviews.map((r) => r.exception_id));
  const pending = excCount ? excCount.filter((id) => !reviewed.has(id)).length : null;
  const needsScope = DATA_VIEWS.includes(view) || (view === "governance" && sub === "inbox");
  const subLabel = (v: string, k: string, label: string) => (v === "governance" && k === "inbox" && pending !== null ? `${label} (${pending})` : label);

  return (
    <AppCtx.Provider value={ctx}>
      <div className="util"><div className="wrap">
        <Globe /><b>Demo environment</b>
        <span className="conn">{IS_DEMO ? "Standalone demo" : meta.source_system} · synthetic data · read-only</span>
        <form className="gs" role="search" onSubmit={(e) => { e.preventDefault(); if (gq.trim()) { send(gq); setGq(""); } }}>
          <input id="global-ask" ref={searchRef} value={gq} onChange={(e) => setGq(e.target.value)} placeholder="Ask the Finance agents" aria-label="Ask the Finance agents" />
          <button type="submit" aria-label="Ask"><Search /></button>
        </form>
        <label className="who"><Person />
          <select id="role" value={userId} onChange={(e) => setUserId(e.target.value)} aria-label="Role">
            {USERS.map((u) => <option key={u.id} value={u.id}>{u.role}</option>)}
          </select></label>
      </div></div>

      <header className="hdr"><div className="wrap">
        <label className={`logo ${logo ? "has" : ""}`} title="Click to load the client logo file">
          {logo ? <img alt="Client logo" src={logo} /> : <span>Client logo<br />click to add an image file</span>}
          <input type="file" accept="image/png,image/jpeg,image/svg+xml,image/webp" onChange={(e) => { onLogo(e.target.files?.[0]); e.target.value = ""; }} aria-label="Load client logo file" />
        </label>
        <div className="brand">Finance AI Agent Suite<small>Record-to-report intelligence · SAP ECC first · Joule ready</small></div>
        <nav className="side" aria-label="Sections">
          {Object.entries(SECTIONS).map(([v, s]) => <a key={v} href={`#${v}`} className={view === v ? "on" : ""} aria-current={view === v ? "page" : undefined}
            onClick={(e) => { e.preventDefault(); go(v); }}>{s.label}{v === "governance" && pending ? <i>{pending}</i> : null}</a>)}
        </nav>
      </div></header>

      {section.subs.length > 0 && <div className="subnav"><div className="wrap" role="tablist" aria-label={`${section.label} views`}>
        {section.subs.map(([k, label]) => <a key={k} href={`#${view}`} role="tab" aria-selected={sub === k} className={sub === k ? "on" : ""} onClick={(e) => { e.preventDefault(); go(view, k); }}>{subLabel(view, k, label)}</a>)}
      </div></div>}

      {view === "dashboard" && <section className="hero">
        <h1>Finance close, explained with evidence.</h1>
        <p>Three agents read ledger balances, accounting documents, open items and close tasks, apply configurable business rules and show the calculation and source documents behind every finding.</p>
        <button onClick={() => go("governance", "inbox")}>Review exceptions</button>
        <button onClick={() => { searchRef.current?.focus(); window.scrollTo({ top: 0 }); }}>Ask a question</button>
      </section>}

      <main key={`${meta.user.id}-${scope.cc}-${scope.period}-${scope.docCurrency}`} className={showInr ? "" : "noinr"}>
        {needsScope && company && <div className="bar scope" role="group" aria-label="Scope filters">
          <label htmlFor="f-cc">Company code
            <select id="f-cc" value={cc} onChange={(e) => { const c = meta.company_codes.find((x: any) => x.code === e.target.value); setCc(c.code); setPeriod(c.periods.find((p: any) => p.period === period?.period) || c.periods[c.periods.length - 1]); }}>
              {meta.company_codes.map((c: any) => <option key={c.code} value={c.code}>{c.code} · {c.name}</option>)}
            </select></label>
          <label htmlFor="f-period">Fiscal period
            <select id="f-period" value={`${scope.fy}-${scope.period}`} onChange={(e) => { const [fy, p] = e.target.value.split("-").map(Number); setPeriod({ fiscal_year: fy, period: p }); }}>
              {company.periods.map((p: any) => <option key={p.period} value={`${p.fiscal_year}-${p.period}`}>P{pad(p.period)} / {p.fiscal_year}</option>)}
            </select></label>
          <label htmlFor="f-ccy">Currency
            <select id="f-ccy" value={docCurrency || ""} onChange={(e) => setDocCurrency(e.target.value || null)}>
              <option value="">Company code currency ({company.currency})</option>
              {currencies.map((c) => <option key={c} value={c}>Document currency {c} only</option>)}
            </select></label>
          {fx && <label htmlFor="f-inr" className="inrt"><input id="f-inr" type="checkbox" checked={showInr} onChange={(e) => setShowInr(e.target.checked)} /> {fx.reporting_currency} columns</label>}
          {fx && showInr && <span className="mut sm">{(() => {
            if (company.currency === fx.reporting_currency) return `Company code currency is ${fx.reporting_currency}`;
            const r = (t: string) => fx.rates.find((x: any) => x.currency === company.currency && x.rate_type === t && x.fiscal_year === scope.fy && x.period === scope.period)?.rate;
            return <>P{pad(scope.period)}: closing 1 {company.currency} = {r("closing") ?? "carried forward"}, average {r("average") ?? "carried forward"} {fx.reporting_currency} · <button className="lk" onClick={() => go("platform", "admin")}>rates</button></>;
          })()}</span>}
          <span className="sp" />
          <span className="mut sm">As of {new Date(meta.today + "T00:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" })}</span>
          <SummaryExport />
        </div>}
        {needsScope && !company ? <>
          <h1>{section.label}</h1>
          <div className="note"><b>No financial data for the {meta.user.role} role.</b> This role has no company code assigned, so finance figures are not shown. It can open Governance (Audit Log, Test Scenarios) and Platform. Switch role in the blue bar to see finance data.</div>
        </> : <>
          {view === "dashboard" && <Dashboard />}
          {view === "gl" && <GLView sub={sub} />}
          {view === "close" && <CloseView sub={sub} />}
          {view === "cash" && <CashView sub={sub} />}
          {view === "governance" && <GovernanceView sub={sub} />}
          {view === "platform" && <PlatformView sub={sub} />}
        </>}
      </main>

      <footer className="foot"><div className="wrap">
        Demonstration prepared for Eaton by InfraBeat Technologies. Every company code, account, customer, supplier, document, user and amount shown is synthetic, and the scenarios are industry-aligned assumptions, not confirmed Eaton processes.
        {IS_DEMO ? " No SAP system is connected and" : " The mock adapter is in use and"} nothing can be posted, cleared, paid or approved from this application.
      </div></footer>

      <Drawer panel={panel} close={close} back={panels.length > 1 ? back : null} backTitle={(() => { const prev: any = panels[panels.length - 2]; return prev?.kind === "detail" ? prev.title : prev?.kind === "doc" ? `document ${prev.docNo}` : prev?.kind === "account" ? `account ${prev.account}` : prev?.kind === "evidence" ? prev.item.id : undefined; })()} />
      {toastMsg && <div className="toast" role="status">{toastMsg}</div>}
    </AppCtx.Provider>
  );
}
