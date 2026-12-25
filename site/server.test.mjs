// Integration tests for the zero-dependency site server.
// Run with:  npm test   (inside site/)
import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const SITE_DIR = fileURLToPath(new URL(".", import.meta.url));

async function startServer() {
  const dataDir = await mkdtemp(join(tmpdir(), "avela-contact-test-"));
  const child = spawn(process.execPath, ["server.mjs"], {
    cwd: SITE_DIR,
    env: { ...process.env, PORT: "0", HOST: "127.0.0.1", CONTACT_DATA_DIR: dataDir, CONTACT_WEBHOOK_URL: "" },
    stdio: ["ignore", "pipe", "pipe"],
  });
  const baseUrl = await new Promise((resolve, reject) => {
    let out = "";
    const timer = setTimeout(() => reject(new Error(`server did not start: ${out}`)), 5000);
    child.stdout.on("data", (chunk) => {
      out += chunk.toString();
      const match = /http:\/\/localhost:(\d+)/.exec(out);
      if (match) {
        clearTimeout(timer);
        resolve(`http://127.0.0.1:${match[1]}`);
      }
    });
    child.stderr.on("data", (chunk) => {
      out += chunk.toString();
    });
    child.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`server exited early with ${code}: ${out}`));
    });
  });
  return {
    baseUrl,
    dataDir,
    async stop() {
      child.kill();
      await new Promise((resolve) => child.once("exit", resolve));
      await rm(dataDir, { recursive: true, force: true });
    },
  };
}

test("site server", async (t) => {
  const server = await startServer();
  t.after(() => server.stop());

  await t.test("serves the landing page and blocks non-public files", async () => {
    const home = await fetch(`${server.baseUrl}/`);
    assert.equal(home.status, 200);
    assert.match(home.headers.get("content-type"), /text\/html/);
    assert.match(await home.text(), /Нито едно/);

    const robots = await fetch(`${server.baseUrl}/robots.txt`);
    assert.equal(robots.status, 200);
    assert.match(await robots.text(), /Allow: \//);

    for (const path of [
      "/tools/dialogues.json",
      "/server.mjs",
      "/package.json",
      "/assets/%2e%2e/server.mjs",
      "/data/contact-requests.jsonl",
      "/does-not-exist",
    ]) {
      const response = await fetch(`${server.baseUrl}${path}`);
      assert.equal(response.status, 404, path);
    }
  });

  await t.test("supports byte ranges for audio seeking", async () => {
    const response = await fetch(`${server.baseUrl}/assets/audio/angel-dental.mp3`, {
      headers: { Range: "bytes=0-99" },
    });
    assert.equal(response.status, 206);
    assert.equal(response.headers.get("content-type"), "audio/mpeg");
    assert.equal(response.headers.get("content-length"), "100");
    assert.match(response.headers.get("content-range"), /^bytes 0-99\/\d+$/);
    assert.equal((await response.arrayBuffer()).byteLength, 100);

    const invalid = await fetch(`${server.baseUrl}/assets/audio/angel-dental.mp3`, {
      headers: { Range: "bytes=99999999-" },
    });
    assert.equal(invalid.status, 416);
  });

  await t.test("validates and stores contact requests", async () => {
    const bad = await fetch(`${server.baseUrl}/api/contact`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "А", business: "", contact: "x" }),
    });
    assert.equal(bad.status, 422);
    assert.equal((await bad.json()).error, "invalid_request");

    const good = await fetch(`${server.baseUrl}/api/contact`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: "Мария Иванова",
        business: "Дентален кабинет „Тест“",
        contact: "maria@example.com",
        message: "Искам демо.  <script>alert(1)</script>",
      }),
    });
    assert.equal(good.status, 201);
    const body = await good.json();
    assert.equal(body.ok, true);
    assert.match(body.message, /Благодарим, Мария!/);

    const stored = (await readFile(join(server.dataDir, "contact-requests.jsonl"), "utf8")).trim().split("\n").map((line) => JSON.parse(line));
    assert.equal(stored.length, 1);
    assert.equal(stored[0].business, "Дентален кабинет „Тест“");
    assert.match(stored[0].message, /<script>/); // stored as text, never rendered as HTML by the site
    assert.equal(stored[0].ipHash.length, 16);
  });

  await t.test("honeypot submissions are silently accepted and not stored", async () => {
    const response = await fetch(`${server.baseUrl}/api/contact`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "Бот", business: "Бот ООД", contact: "bot@example.com", website: "https://spam.example" }),
    });
    assert.equal(response.status, 201);
    const lines = (await readFile(join(server.dataDir, "contact-requests.jsonl"), "utf8")).trim().split("\n");
    assert.equal(lines.length, 1);
  });

  await t.test("rejects wrong methods and content types", async () => {
    const get = await fetch(`${server.baseUrl}/api/contact`);
    assert.equal(get.status, 405);
    const plain = await fetch(`${server.baseUrl}/api/contact`, { method: "POST", headers: { "Content-Type": "text/plain" }, body: "hi" });
    assert.equal(plain.status, 415);
  });

  await t.test("health endpoint responds", async () => {
    const health = await fetch(`${server.baseUrl}/api/health`);
    assert.equal(health.status, 200);
    assert.deepEqual(await health.json(), { ok: true, service: "avela-website" });
  });
});
