// Routing of free-form questions in the standalone demo. It applies the same table as the backend router
// (backend/app/agents/core.py: resolve), exported into the snapshot, so both decide identically.
// Pure functions with no browser dependency: scripts/route-parity.mjs runs them against the backend's decisions.

export type Index = { accounts: [string, string][]; partners: [string, string, string][]; tasks: string[] };
export type Resolved =
  | { kind: "refuse" }
  | { kind: "help" }
  | { kind: "entity"; intent: string; arg: string }
  | { kind: "topic"; intent: string; score: number }
  | { kind: "ambiguous"; accounts: [string, string][] }
  | { kind: "unknown"; closest: string[] };

export function words(text: string, R: any): Set<string> {
  const stop = new Set<string>(R.stop);
  const out = new Set<string>();
  for (const w of text.toLowerCase().split(/[^a-z]+/)) {
    if (w.length <= 3) continue;
    const x = w.endsWith("s") ? w.slice(0, -1) : w;
    if (!stop.has(x)) out.add(x);
  }
  return out;
}

export function route(question: string, R: any): [string | null, number] {
  const text = ` ${question.toLowerCase().trim()} `;
  let best: string | null = null, bestScore = 0;
  for (const [intent, kws] of Object.entries<any>(R.topics)) {
    const score = kws.reduce((a: number, [kw, w]: [string, number]) => a + (text.includes(kw) ? w : 0), 0);
    if (score > bestScore) { best = intent; bestScore = score; }
  }
  return [best, bestScore];
}

export function closest(question: string, R: any): string[] {
  const qw = words(question, R);
  const order = Object.keys(R.topics);
  return order
    .map((k) => [(R.words[k] as string[]).filter((w) => qw.has(w)).length, k] as [number, string])
    .sort((a, b) => b[0] - a[0] || order.indexOf(a[1]) - order.indexOf(b[1]))
    .slice(0, 3).filter(([sc]) => sc > 0).map(([, k]) => k);
}

const accountName = (name: string) => name.replace(/\s*\(.*?\)/g, "").trim().toLowerCase();

export function resolve(question: string, R: any, index: Index): Resolved {
  const text = ` ${question.toLowerCase().trim()} `;
  if (R.refuse.some((p: string) => new RegExp(p).test(text))) return { kind: "refuse" };
  if (R.help.some((p: string) => new RegExp(p).test(text))) return { kind: "help" };
  const doc = text.match(new RegExp(R.doc));
  if (doc) return { kind: "entity", intent: "document_detail", arg: doc[0] };
  const codes = new Set((text.match(new RegExp(R.code, "g")) || []).map((c) => c.toUpperCase()));
  for (const [pid, name, kind] of index.partners)
    if (codes.has(pid.toUpperCase()) || text.includes(name.toLowerCase())) return { kind: "entity", intent: "partner_items", arg: `${kind}:${pid}` };
  for (const key of index.tasks) if (codes.has(key.toUpperCase())) return { kind: "entity", intent: "close_task", arg: key };
  const numbers = new Set(text.match(new RegExp(R.number, "g")) || []);
  for (const [no] of index.accounts) if (numbers.has(no)) return { kind: "entity", intent: "account_detail", arg: no };
  const [intent, score] = route(question, R);
  if (intent && score >= R.strong_topic) return { kind: "topic", intent, score };
  const named = index.accounts.filter(([, name]) => text.includes(accountName(name)))
    .sort((a, b) => accountName(b[1]).length - accountName(a[1]).length || (a[0] < b[0] ? -1 : 1));
  if (named.length) return { kind: "entity", intent: "account_detail", arg: named[0][0] };
  if (intent) return { kind: "topic", intent, score };
  const generic = new Set<string>([...Object.values<string[]>(R.words).flat(), ...R.name_noise]);
  const qw = [...words(question, R)].filter((w) => !generic.has(w));
  const hits = index.accounts.filter(([, name]) => { const nw = words(accountName(name), R); return qw.some((w) => nw.has(w)); });
  if (hits.length === 1) return { kind: "entity", intent: "account_detail", arg: hits[0][0] };
  if (hits.length) return { kind: "ambiguous", accounts: hits };
  return { kind: "unknown", closest: closest(question, R) };
}
