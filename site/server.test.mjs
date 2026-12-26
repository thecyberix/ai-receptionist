// Integration tests for the zero-dependency site server.
// Run with:  npm test   (inside site/)
import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const SITE_DIR = fileURLToPath(new URL(".", import.meta.url));

async function startServer() {
  const child = spawn(process.execPath, ["server.mjs"], {
    cwd: SITE_DIR,
    env: { ...process.env, PORT: "0", HOST: "127.0.0.1" },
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
    async stop() {
      child.kill();
      await new Promise((resolve) => child.once("exit", resolve));
    },
  };
}

test("site server", async (t) => {
  const server = await startServer();
  t.after(() => server.stop());

  await t.test("serves the landing page with phone-only contact and blocks non-public files", async () => {
    const home = await fetch(`${server.baseUrl}/`);
    assert.equal(home.status, 200);
    assert.match(home.headers.get("content-type"), /text\/html/);
    const html = await home.text();
    assert.match(html, /Нито едно/);
    const contactStart = html.indexOf('id="contact"');
    assert.match(html, /href="tel:0/);
    assert.equal(html.match(/href="tel:/g)?.length, 2);
    assert.ok(html.indexOf('href="tel:') > contactStart, "tel links belong to the contact section");
    assert.match(html, /class="btn btn--acid btn--small header__cta" href="#contact"/);
    assert.match(html, /class="btn btn--acid" href="#contact"/);
    assert.doesNotMatch(html, /id="contact-form"/);
    assert.match(html, /Обадете се на Авела/);
    assert.match(html, /id="pricing"/);
    for (const text of [
      "Starter",
      "Standard",
      "Pro",
      "Business",
      "€49",
      "€99",
      "€199",
      "€499",
      "Неограничени",
      "Интеграция с WhatsApp",
      "Индивидуални функции спрямо вашите нужди",
      "завършване на настройката",
      "едномесечна такса",
    ]) {
      assert.ok(html.includes(text), `pricing includes ${text}`);
    }

    const robots = await fetch(`${server.baseUrl}/robots.txt`);
    assert.equal(robots.status, 200);
    assert.match(await robots.text(), /Allow: \//);

    for (const path of [
      "/tools/dialogues.json",
      "/server.mjs",
      "/package.json",
      "/assets/%2e%2e/server.mjs",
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

  await t.test("has no contact form endpoint and rejects wrong methods for static files", async () => {
    const contact = await fetch(`${server.baseUrl}/api/contact`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "Тест", business: "Тест", contact: "test@example.com" }),
    });
    assert.equal(contact.status, 404);

    const post = await fetch(`${server.baseUrl}/`, { method: "POST" });
    assert.equal(post.status, 405);
  });

  await t.test("health endpoint responds", async () => {
    const health = await fetch(`${server.baseUrl}/api/health`);
    assert.equal(health.status, 200);
    assert.deepEqual(await health.json(), { ok: true, service: "avela-website" });
  });
});
