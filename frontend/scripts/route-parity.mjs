// Checks that the demo's router (src/route.ts) decides every question exactly as the backend router does.
// Usage, from frontend/:  python ../backend/scripts/route_cases.py > /tmp/cases.json && node scripts/route-parity.mjs /tmp/cases.json
import { readFileSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { transformSync } from "esbuild";

const dir = mkdtempSync(join(tmpdir(), "route-"));
const js = transformSync(readFileSync(new URL("../src/route.ts", import.meta.url), "utf8"), { loader: "ts", format: "esm" }).code;
writeFileSync(join(dir, "route.mjs"), js);
const { resolve } = await import(pathToFileURL(join(dir, "route.mjs")).href);

const snap = JSON.parse(readFileSync(new URL("../public/snapshot.json", import.meta.url), "utf8"));
const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
const need = { AR: "get_receivables_summary", AP: "get_payables_summary" };
let bad = 0, done = 0;
for (const c of cases) {
  const u = snap.users[c.user];
  if (!u) continue;                                   // a user that exists only in the backend test set
  done += 1;
  const tools = new Set(snap.roles[u.role] || []);
  const d = snap.directory[`${c.company_code}|${c.period}`];
  const index = !d || !u.company_codes.includes(c.company_code) ? { accounts: [], partners: [], tasks: [] } : {
    accounts: tools.has("get_gl_balance_summary") ? d.accounts : [],
    partners: d.partners.filter((p) => tools.has(need[p[2]])),
    tasks: tools.has("get_financial_close_status") ? d.tasks : [],
  };
  const got = JSON.stringify(resolve(c.question, snap.routing, index));
  const want = JSON.stringify(c.expected);
  if (got !== want) { bad += 1; if (bad <= 15) console.log(`MISMATCH [${c.user} ${c.company_code}] ${c.question}\n  backend ${want}\n  demo    ${got}`); }
}
console.log(`${done - bad} of ${done} routing decisions identical`);
process.exit(bad ? 1 : 0);
