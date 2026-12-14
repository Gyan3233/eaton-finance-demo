// Embed snapshot.json into the single-file demo so it opens straight from disk (file://) with no server.
import { readFileSync, writeFileSync } from "node:fs";
const dir = "dist-demo-inline";
const snap = readFileSync("public/snapshot.json", "utf8").replace(/</g, "\\u003c");
const html = readFileSync(`${dir}/index.html`, "utf8");
const tag = `<script type="application/json" id="snapshot">${snap}</script>`;
writeFileSync(`${dir}/finance-workspace-demo.html`, html.replace("<div id=\"root\"></div>", () => `<div id="root"></div>${tag}`));
console.log("wrote", `${dir}/finance-workspace-demo.html`);
