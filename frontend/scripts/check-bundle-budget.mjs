import { createReadStream, readFileSync, readdirSync, statSync } from "node:fs";
import { basename, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { createGzip } from "node:zlib";

const root = fileURLToPath(new URL("../dist/", import.meta.url));
const files = [];
const visit = (directory) => {
  for (const name of readdirSync(directory)) {
    const path = join(directory, name);
    if (statSync(path).isDirectory()) visit(path);
    else files.push(path);
  }
};
visit(root);

const failures = [];
const wasm = files.filter((path) => path.endsWith(".wasm"));
if (wasm.length !== 1) failures.push(`expected exactly one WASM file, found ${wasm.length}`);
if (wasm.length === 1 && !basename(wasm[0]).includes("jsep")) {
  failures.push(`expected the JSEP WASM runtime, found ${basename(wasm[0])}`);
}

const productionBytes = files
  .filter((path) => !path.endsWith(".map"))
  .reduce((total, path) => total + statSync(path).size, 0);
if (productionBytes > 35 * 1024 * 1024) {
  failures.push(`production assets are ${(productionBytes / 1024 / 1024).toFixed(2)} MiB (limit 35 MiB)`);
}

const gzipSize = (path) => new Promise((resolve, reject) => {
  let bytes = 0;
  const gzip = createGzip();
  gzip.on("data", (chunk) => { bytes += chunk.length; });
  gzip.on("end", () => resolve(bytes));
  gzip.on("error", reject);
  createReadStream(path).on("error", reject).pipe(gzip);
});
const html = readFileSync(join(root, "index.html"), "utf8");
const initialScriptNames = [...html.matchAll(/<(?:script|link)[^>]+(?:src|href)="\.\/([^"]+\.js)"/g)]
  .map((match) => match[1]);
const initialScripts = initialScriptNames.map((name) => join(root, name));
const initialGzipBytes = (await Promise.all(initialScripts.map(gzipSize)))
  .reduce((total, bytes) => total + bytes, 0);
if (initialGzipBytes > 350 * 1024) {
  failures.push(`initial JavaScript is ${(initialGzipBytes / 1024).toFixed(1)} KiB gzip (limit 350 KiB)`);
}

if (failures.length) {
  for (const failure of failures) console.error(`bundle-budget: ${failure}`);
  process.exit(1);
}
console.log(`bundle-budget: ok (${wasm.length} WASM, ${(productionBytes / 1024 / 1024).toFixed(2)} MiB assets, ${(initialGzipBytes / 1024).toFixed(1)} KiB initial JS gzip)`);
console.log(files.map((path) => relative(root, path)).join("\n"));
