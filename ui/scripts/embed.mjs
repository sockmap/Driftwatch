import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";

const source = fileURLToPath(new URL("../dist/index.html", import.meta.url));
const folder = new URL("../../src/driftwatch/assets/", import.meta.url);
const page = (await readFile(source, "utf8")).replaceAll("\r\n", "\n");

function hashesOf(pattern) {
  return [...page.matchAll(pattern)].map(
    (match) => `'sha256-${createHash("sha256").update(match[1]).digest("base64")}'`,
  );
}

const scripts = hashesOf(/<script type="module"[^>]*>([\s\S]*?)<\/script>/g);
const styles = hashesOf(/<style[^>]*>([\s\S]*?)<\/style>/g);
if (scripts.length !== 1 || styles.length !== 1) {
  throw new Error(`expected one script and one style, found ${scripts.length} and ${styles.length}`);
}

const policy = [
  "default-src 'none'",
  `script-src ${scripts[0]}`,
  `style-src ${styles[0]}`,
  "font-src data:",
  "img-src data:",
  "base-uri 'none'",
  "form-action 'none'",
].join("; ");
const secured = page.replace(
  '<meta charset="utf-8" />',
  () => `<meta charset="utf-8" />\n    <meta http-equiv="Content-Security-Policy" content="${policy}" />`,
);
if (secured === page || secured.split("__DRIFTWATCH_REPORT__").length !== 2) {
  throw new Error("the page template does not have the expected shape");
}

await mkdir(folder, { recursive: true });
await writeFile(new URL("report.html", folder), secured);
