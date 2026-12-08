"use strict";

// Record actual UI interactions and model output in an isolated Chromium browser.
const fs = require("node:fs/promises");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

const root = "/workspace/examples";
const mode = process.env.SHOWCASE_MODE || "sample";
if (!["sample", "real"].includes(mode)) throw new Error("SHOWCASE_MODE must be sample or real");
const inputs = mode === "sample"
  ? { a: path.join(root, "plate_A.pdf"), b: path.join(root, "plate_B.pdf") }
  : { a: path.join(root, "private", "P006647-115BK10-020-MC0001_0.PDF"),
      b: path.join(root, "private", "P006647-115BK10-020-MC0001_1E.PDF") };
const askQuestion = mode === "sample"
  ? "What is the H4 hole diameter, and where is it shown on the drawing?"
  : "What numbers are in the legend, where do they appear in the drawing, and are there duplicates or legend numbers without a matching callout?";
const focus = mode === "sample" ? "Focus on hole diameters and slot dimensions." : "";
const baseUrl = (process.env.SHOWCASE_BASE_URL || "http://backend:8000").replace(/\/$/, "");
const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\..+/, "");
const output = path.join(root, "output", "showcase", `${stamp}-${mode}`);

function transcode(input, outputFile, speed) {
  return new Promise((resolve, reject) => {
    const args = ["-y", "-i", input, "-an", "-vf", `setpts=PTS/${speed},fps=30`,
      "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", outputFile];
    const process = spawn("ffmpeg", args, { stdio: ["ignore", "ignore", "pipe"] });
    let errorText = "";
    process.stderr.on("data", chunk => { errorText = (errorText + chunk).slice(-2000); });
    process.on("error", reject);
    process.on("exit", code => code === 0 ? resolve() : reject(new Error(`ffmpeg exited ${code}: ${errorText}`)));
  });
}

async function waitForOutcome(page, resultSelector, lineSelector, textSelector, timeout) {
  await page.waitForFunction(([result, line]) => {
    const panel = document.querySelector(result);
    const status = document.querySelector(line);
    return (panel && !panel.hidden) || (status && status.classList.contains("error"));
  }, [resultSelector, lineSelector], { timeout });
  if (await page.locator(lineSelector).evaluate(element => element.classList.contains("error"))) {
    throw new Error((await page.locator(textSelector).innerText()).trim());
  }
}

async function recordFlow(browser, name, run) {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1,
    acceptDownloads: true, recordVideo: { dir: path.join(output, "raw"), size: { width: 1440, height: 900 } },
  });
  const page = await context.newPage();
  const video = page.video();
  const browserErrors = [];
  const timeline = [];
  page.on("pageerror", error => browserErrors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error") browserErrors.push(message.text());
  });
  page.on("response", async response => {
    if (!/\/(?:ask\/status|status)\//.test(response.url()) || !response.ok()) return;
    try {
      const status = await response.json();
      timeline.push({ at: new Date().toISOString(), status: status.status,
        progress: status.progress, streamed_characters: status.live?.streamed_characters
          ?? status.analysis?.streamed_characters ?? 0,
        stream_events: status.live?.stream_events ?? status.analysis?.stream_events ?? 0,
        explanation_status: status.explanation_status || null });
    } catch { /* A completed navigation may close an in-flight status response. */ }
  });
  let result;
  try {
    result = { ok: true, ...(await run(page)) };
    await page.screenshot({ path: path.join(output, `${name}-final.png`), fullPage: true });
  } catch (error) {
    result = { ok: false, error: String(error) };
    await page.screenshot({ path: path.join(output, `${name}-error.png`), fullPage: true }).catch(() => {});
  } finally {
    await page.waitForTimeout(1500).catch(() => {});
    await context.close();
    await fs.rename(await video.path(), path.join(output, `${name}-full.webm`));
  }
  result.browserErrors = browserErrors;
  await fs.writeFile(path.join(output, `${name}-timeline.json`), JSON.stringify(timeline, null, 2));
  try {
    const speed = name === "compare" ? 4 : 2;
    await transcode(path.join(output, `${name}-full.webm`),
      path.join(output, `${name}-showcase.mp4`), speed);
    result.showcaseSpeed = speed;
  } catch (error) {
    result.transcodeError = String(error);
  }
  console.log(`${name}: ${result.ok ? "complete" : "failed"}`, result.error || "");
  return result;
}

async function moveTo(page, selector) {
  const box = await page.locator(selector).boundingBox();
  if (box) await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 12 });
}

async function runAsk(page) {
  await page.goto(`${baseUrl}/ask`, { waitUntil: "domcontentloaded" });
  await page.locator("#ask-file").setInputFiles(inputs.b);
  await page.locator("#question").click();
  await page.locator("#question").pressSequentially(askQuestion, { delay: 18 });
  await page.waitForTimeout(700);
  await moveTo(page, "#ask-submit");
  await page.locator("#ask-submit").click();
  await waitForOutcome(page, "#ask-result", "#ask-status-line", "#ask-status",
    mode === "real" ? 1800000 : 600000);
  const answer = (await page.locator("#answer-text").innerText()).trim();
  const uncertainty = (await page.locator("#answer-uncertainty").innerText()).trim();
  const evidence = (await page.locator("#answer-quote").innerText()).trim();
  if (mode === "sample" && !/16/.test(answer)) throw new Error(`Unexpected sample answer: ${answer}`);
  const [download] = await Promise.all([
    page.waitForEvent("download"), page.locator("#ask-download").click(),
  ]);
  await download.saveAs(path.join(output, "ask-marked.pdf"));
  await page.locator("#ask-result").scrollIntoViewIfNeeded();
  await page.waitForTimeout(2500);
  return { question: askQuestion, answer, uncertainty, evidence, downloaded: download.suggestedFilename() };
}

async function runCompare(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#file-a").setInputFiles(inputs.a);
  await page.locator("#file-b").setInputFiles(inputs.b);
  if (focus) {
    await page.locator(".focus-options summary").click();
    await page.locator("#compare-prompt").click();
    await page.locator("#compare-prompt").pressSequentially(focus, { delay: 18 });
  }
  await page.waitForTimeout(700);
  await moveTo(page, "#compare");
  await page.locator("#compare").click();
  await waitForOutcome(page, "#results", "#status-line", "#status-text",
    mode === "real" ? 3600000 : 1200000);
  const badge = (await page.locator("#result-badge").innerText()).trim();
  const report = (await page.locator("#report-content").innerText()).trim();
  await fs.writeFile(path.join(output, "compare-report.txt"), report + "\n");
  const [download] = await Promise.all([
    page.waitForEvent("download"), page.locator("#download").click(),
  ]);
  await download.saveAs(path.join(output, "compare-results.zip"));
  await page.locator("#results").scrollIntoViewIfNeeded();
  await page.waitForTimeout(2500);
  if (mode === "sample" && badge !== "Analysis ready") {
    throw new Error(`Sample comparison was ${badge}; output ZIP and video were kept`);
  }
  return { focus, badge, report, downloaded: download.suggestedFilename() };
}

(async () => {
  console.log(`Starting ${mode} UI recording; output: ${output}`);
  await Promise.all([fs.access(inputs.a), fs.access(inputs.b)]);
  await fs.mkdir(path.join(output, "raw"), { recursive: true });
  console.log("Input PDFs found; checking analyzer health");
  const health = await fetch(`${baseUrl}/health`, { signal: AbortSignal.timeout(15000) });
  if (!health.ok) throw new Error(`Analyzer health returned HTTP ${health.status}`);
  console.log("Analyzer healthy; launching isolated Chromium");
  const browser = await chromium.launch({ headless: true });
  const results = { mode, inputs: { a: path.basename(inputs.a), b: path.basename(inputs.b) },
    baseUrl, startedAt: new Date().toISOString(), output };
  try {
    console.log("Recording Ask");
    results.ask = await recordFlow(browser, "ask", runAsk);
    console.log("Recording Compare");
    results.compare = await recordFlow(browser, "compare", runCompare);
  } finally {
    await browser.close();
    results.finishedAt = new Date().toISOString();
    await fs.writeFile(path.join(output, "results.json"), JSON.stringify(results, null, 2));
    console.log(`RESULTS_DIR=${output}`);
  }
  if (!results.ask.ok || !results.compare.ok) process.exitCode = 1;
})().catch(error => { console.error(error); process.exitCode = 1; });
