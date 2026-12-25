import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";
import { chromium } from "playwright-core";

const run = promisify(execFile);
const examples = fileURLToPath(new URL("../../examples", import.meta.url));
const python = process.env.PYTHON ?? "python";
const shots = process.argv[2];
const folder = await mkdtemp(path.join(tmpdir(), "driftwatch-"));

async function makeReport(name, oldFile, newFile, ...options) {
  const output = path.join(folder, name);
  const command = ["-m", "driftwatch", "diff", oldFile, newFile, "--fail-on", "never"];
  await run(python, [...command, "-o", output, ...options], { cwd: examples });
  return output;
}

const dated = ["--config", "ignores.yml", "--as-of", "2026-12-01", "--fail-on", "breaking"];
const report = path.join(folder, "report.html");
await run(python, [
  ...["-m", "driftwatch", "diff", "bookings-v1.yaml", "bookings-v2.yaml", "-o", report],
  ...dated,
], { cwd: examples }).catch((error) => assert.equal(error.code, 1));
const quiet = await makeReport("quiet.html", "bookings-v1.yaml", "bookings-v1.yaml");
const data = await makeReport("report.json", "bookings-v1.yaml", "bookings-v2.yaml");
const broken = path.join(folder, "broken.json");
await writeFile(broken, '{"schema": "driftwatch.diff/1", "failOn": "never"}');
if (shots) await mkdir(shots, { recursive: true });

const browser = await chromium.launch({ channel: "msedge", headless: true });
const problems = [];

async function openPage(file, options) {
  const page = await browser.newPage(options);
  page.on("console", (message) => {
    if (["error", "warning"].includes(message.type())) problems.push(message.text());
  });
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("request", (request) => {
    if (/^https?:/.test(request.url())) problems.push(`network request to ${request.url()}`);
  });
  await page.goto(pathToFileURL(file).href);
  return page;
}

async function capture(page, name) {
  await page.evaluate(() => Promise.all(document.getAnimations().map((item) => item.finished)));
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  assert.equal(overflow, 0, `${name} scrolls sideways`);
  if (shots) await page.screenshot({ path: path.join(shots, `${name}.png`), fullPage: true });
}

try {
  const desktop = await openPage(report, { viewport: { width: 1280, height: 900 }, colorScheme: "light" });
  await desktop.getByRole("heading", { level: 1, name: /changes break existing clients/ }).waitFor();
  const cards = desktop.getByRole("region", { name: "Findings" }).getByRole("listitem");
  const before = await cards.count();
  await desktop.getByRole("button", { name: /^Safe/ }).click();
  assert.ok((await cards.count()) > before, "showing safe findings adds cards");
  await desktop.getByRole("searchbox").fill("boatName");
  await desktop.getByText("Showing 1 of 1 matching findings").waitFor();
  await desktop.getByRole("button", { name: /boatName/ }).press("Enter");
  await desktop.getByText("request-property-added-required").waitFor();
  await desktop.getByRole("searchbox").fill("no such thing");
  await desktop.getByRole("heading", { name: "Nothing matches" }).waitFor();
  await capture(desktop, "desktop-no-match");
  await desktop.getByRole("button", { name: "Clear filters" }).click();
  await desktop.getByRole("button", { name: /^GET \/berths/ }).first().click();
  await desktop.getByRole("button", { name: /parameter "harbour"/ }).click();
  await capture(desktop, "desktop-light");
  await desktop.getByRole("button", { name: "Use the dark theme" }).click();
  await capture(desktop, "desktop-dark");

  await desktop.getByRole("button", { name: "Open another report" }).click();
  await desktop.getByLabel("Report file").setInputFiles(broken);
  await desktop.getByRole("alert").getByText(/report\.asOf is not text/).waitFor();
  await capture(desktop, "desktop-error");
  await desktop.getByLabel("Report file").setInputFiles(data);
  await desktop.getByRole("heading", { level: 1, name: /changes break/ }).waitFor();

  const phone = await openPage(report, {
    viewport: { width: 390, height: 844 },
    colorScheme: "light",
    reducedMotion: "reduce",
  });
  await phone.getByRole("button", { name: /became optional|type changed/ }).first().click();
  await capture(phone, "mobile-light");
  await phone.getByRole("combobox", { name: "Operation" }).selectOption({ index: 1 });
  await phone.getByText(/^Showing/).waitFor();

  const empty = await openPage(quiet, { viewport: { width: 390, height: 844 }, colorScheme: "dark" });
  await empty.getByRole("heading", { name: "No changes to report" }).waitFor();
  await capture(empty, "mobile-empty");

  assert.deepEqual(problems, []);
  process.stdout.write("browser checks passed\n");
} finally {
  await browser.close();
  await rm(folder, { recursive: true, force: true });
}
