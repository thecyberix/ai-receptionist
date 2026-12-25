// Tiny zero-dependency server for the Авела landing page.
// Serves the static site, supports byte ranges for the audio players, and
// accepts contact requests at POST /api/contact (stored locally as JSONL,
// optionally forwarded to CONTACT_WEBHOOK_URL).
import { createServer } from "node:http";
import { randomUUID, createHash } from "node:crypto";
import { promises as fs, createReadStream } from "node:fs";
import { extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const SITE_DIR = resolve(fileURLToPath(new URL(".", import.meta.url)));
const PUBLIC_DIRS = new Set(["assets", "css", "js"]);
const DATA_DIR = resolve(process.env.CONTACT_DATA_DIR || join(SITE_DIR, "data"));
const CONTACT_FILE = join(DATA_DIR, "contact-requests.jsonl");
const PORT = Number(process.env.PORT || 4173);
const HOST = process.env.HOST || "0.0.0.0";
const CONTACT_WEBHOOK_URL = (process.env.CONTACT_WEBHOOK_URL || "").trim();
const TRUST_PROXY = process.env.TRUST_PROXY === "1";
const MAX_BODY_BYTES = 16 * 1024;

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
  ".mp3": "audio/mpeg",
  ".ogg": "audio/ogg",
  ".txt": "text/plain; charset=utf-8",
  ".xml": "application/xml; charset=utf-8",
};

const CACHE_CONTROL = {
  ".html": "no-cache",
  ".css": "public, max-age=3600",
  ".js": "public, max-age=3600",
  ".mp3": "public, max-age=604800",
  ".woff2": "public, max-age=31536000, immutable",
  ".png": "public, max-age=86400",
  ".svg": "public, max-age=86400",
};

// Simple in-memory rate limit for the contact form: 5 requests / 10 min / IP.
const RATE_WINDOW_MS = 10 * 60 * 1000;
const RATE_MAX = 5;
const contactHits = new Map();

function clientIp(req) {
  if (TRUST_PROXY) {
    const forwarded = String(req.headers["x-forwarded-for"] || "").split(",")[0].trim();
    if (forwarded) return forwarded;
  }
  return req.socket.remoteAddress || "unknown";
}

function rateLimited(ip) {
  const now = Date.now();
  const recent = (contactHits.get(ip) || []).filter((stamp) => now - stamp < RATE_WINDOW_MS);
  recent.push(now);
  contactHits.set(ip, recent);
  if (contactHits.size > 5000) {
    for (const [key, stamps] of contactHits) {
      if (!stamps.length || now - stamps[stamps.length - 1] > RATE_WINDOW_MS) contactHits.delete(key);
    }
  }
  return recent.length > RATE_MAX;
}

function json(res, status, payload, extraHeaders = {}) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(body),
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    ...extraHeaders,
  });
  res.end(body);
}

function sendText(res, status, text, extraHeaders = {}) {
  res.writeHead(status, {
    "Content-Type": "text/plain; charset=utf-8",
    "Content-Length": Buffer.byteLength(text),
    "Cache-Control": "no-store",
    ...extraHeaders,
  });
  res.end(text);
}

function resolvePublicPath(pathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    return null;
  }
  if (decoded.includes("\0") || decoded.includes("\\")) return null;
  if (decoded === "/" || decoded === "/index.html") return join(SITE_DIR, "index.html");
  if (decoded === "/robots.txt") return join(SITE_DIR, "robots.txt");

  const parts = decoded.split("/").filter(Boolean);
  if (parts.length < 2 || !PUBLIC_DIRS.has(parts[0])) return null;
  if (parts.some((part) => part.startsWith("."))) return null;
  if (parts[1] === ".cache") return null;

  const target = resolve(SITE_DIR, ...parts);
  const root = resolve(SITE_DIR, parts[0]) + sep;
  if (!target.startsWith(root)) return null;
  return target;
}

async function serveStatic(req, res, pathname) {
  if (req.method !== "GET" && req.method !== "HEAD") {
    return sendText(res, 405, "Method Not Allowed", { Allow: "GET, HEAD" });
  }
  const filePath = resolvePublicPath(pathname);
  if (!filePath) return sendText(res, 404, "Не е намерено");

  let stat;
  try {
    stat = await fs.stat(filePath);
  } catch {
    return sendText(res, 404, "Не е намерено");
  }
  if (!stat.isFile()) return sendText(res, 404, "Не е намерено");

  const ext = extname(filePath).toLowerCase();
  const type = MIME[ext] || "application/octet-stream";
  const headers = {
    "Content-Type": type,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "SAMEORIGIN",
    "Accept-Ranges": "bytes",
    "Cache-Control": CACHE_CONTROL[ext] || "public, max-age=300",
  };

  // Byte-range support is required for seeking inside the MP3 conversations.
  const range = req.headers.range;
  if (range && /^bytes=/.test(range)) {
    const match = /^bytes=(\d*)-(\d*)$/.exec(range.trim());
    if (!match) {
      res.writeHead(416, { "Content-Range": `bytes */${stat.size}` });
      return res.end();
    }
    let start;
    let end;
    if (match[1] === "" && match[2] !== "") {
      // Suffix range: last N bytes.
      const suffix = Math.min(Number(match[2]), stat.size);
      start = stat.size - suffix;
      end = stat.size - 1;
    } else {
      start = Number(match[1]);
      end = match[2] === "" ? stat.size - 1 : Math.min(Number(match[2]), stat.size - 1);
    }
    if (!Number.isFinite(start) || !Number.isFinite(end) || start > end || start >= stat.size) {
      res.writeHead(416, { "Content-Range": `bytes */${stat.size}` });
      return res.end();
    }
    headers["Content-Range"] = `bytes ${start}-${end}/${stat.size}`;
    headers["Content-Length"] = String(end - start + 1);
    res.writeHead(206, headers);
    if (req.method === "HEAD") return res.end();
    createReadStream(filePath, { start, end }).pipe(res);
    return;
  }

  headers["Content-Length"] = String(stat.size);
  res.writeHead(200, headers);
  if (req.method === "HEAD") return res.end();
  createReadStream(filePath).pipe(res);
}

function readJsonBody(req) {
  return new Promise((resolveBody, reject) => {
    const chunks = [];
    let size = 0;
    let tooLarge = false;
    req.on("data", (chunk) => {
      if (tooLarge) return;
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        tooLarge = true;
        chunks.length = 0;
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (tooLarge) {
        reject(Object.assign(new Error("payload_too_large"), { code: "TOO_LARGE" }));
        return;
      }
      try {
        resolveBody(JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"));
      } catch {
        reject(Object.assign(new Error("invalid_json"), { code: "INVALID_JSON" }));
      }
    });
    req.on("error", reject);
  });
}

const clean = (value, max) => (typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, max) : "");
const cleanMessage = (value, max) => (typeof value === "string" ? value.replace(/\r\n/g, "\n").trim().slice(0, max) : "");

function validateContact(input) {
  const payload = {
    name: clean(input?.name, 120),
    business: clean(input?.business, 160),
    contact: clean(input?.contact, 160),
    message: cleanMessage(input?.message, 2000),
    source: clean(input?.source, 40) || "website",
  };
  if (payload.name.length < 2) return { error: "Моля, кажете как се казвате." };
  if (payload.business.length < 2) return { error: "Моля, посочете вашия бизнес." };
  if (payload.contact.length < 5) return { error: "Моля, оставете телефон или имейл за връзка." };
  const looksLikeEmail = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(payload.contact);
  const digits = payload.contact.replace(/\D/g, "");
  if (!looksLikeEmail && digits.length < 5) return { error: "Моля, въведете валиден телефон или имейл." };
  return { payload };
}

async function handleContact(req, res) {
  if (req.method !== "POST") {
    return json(res, 405, { error: "method_not_allowed" }, { Allow: "POST" });
  }
  const contentType = String(req.headers["content-type"] || "");
  if (!contentType.toLowerCase().startsWith("application/json")) {
    return json(res, 415, { error: "unsupported_media_type" });
  }
  const ip = clientIp(req);
  if (rateLimited(ip)) {
    return json(res, 429, { error: "too_many_requests", message: "Твърде много опити. Моля, опитайте отново след няколко минути." });
  }
  let input;
  try {
    input = await readJsonBody(req);
  } catch (error) {
    if (error.code === "TOO_LARGE") return json(res, 413, { error: "payload_too_large" });
    return json(res, 400, { error: "invalid_json" });
  }
  // Honeypot field: silently accept so bots do not learn anything.
  if (typeof input?.website === "string" && input.website.trim()) {
    return json(res, 201, { ok: true, message: "Благодарим! Ще се свържем с вас до 1 работен ден." });
  }
  const { payload, error } = validateContact(input);
  if (error) return json(res, 422, { error: "invalid_request", message: error });

  const record = {
    id: randomUUID(),
    receivedAt: new Date().toISOString(),
    name: payload.name,
    business: payload.business,
    contact: payload.contact,
    message: payload.message,
    source: payload.source,
    ipHash: createHash("sha256").update(ip).digest("hex").slice(0, 16),
  };

  try {
    await fs.mkdir(DATA_DIR, { recursive: true });
    await fs.appendFile(CONTACT_FILE, `${JSON.stringify(record)}\n`, { encoding: "utf8", mode: 0o600 });
  } catch (storageError) {
    console.error(JSON.stringify({ event: "contact_store_failed", message: String(storageError) }));
    return json(res, 500, { error: "storage_failed", message: "Запитването не можа да бъде запазено. Моля, опитайте отново." });
  }

  if (CONTACT_WEBHOOK_URL) {
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 5000);
      const webhook = await fetch(CONTACT_WEBHOOK_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(record),
        signal: controller.signal,
      });
      clearTimeout(timer);
      if (!webhook.ok) console.error(JSON.stringify({ event: "contact_webhook_failed", status: webhook.status }));
    } catch (webhookError) {
      console.error(JSON.stringify({ event: "contact_webhook_failed", message: String(webhookError) }));
    }
  }

  console.log(JSON.stringify({ event: "contact_request", id: record.id, business: record.business }));
  const firstName = payload.name.split(/\s+/)[0];
  return json(res, 201, {
    ok: true,
    id: record.id,
    message: `Благодарим, ${firstName}! Получихме запитването ви и ще се свържем с вас до 1 работен ден.`,
  });
}

const server = createServer(async (req, res) => {
  let pathname;
  try {
    pathname = new URL(req.url || "/", "http://localhost").pathname;
  } catch {
    return sendText(res, 400, "Bad Request");
  }
  try {
    if (pathname === "/api/contact") return await handleContact(req, res);
    if (pathname === "/api/health" || pathname === "/healthz") {
      return json(res, 200, { ok: true, service: "avela-website" }, { "Cache-Control": "no-store" });
    }
    if (pathname.startsWith("/api/")) return json(res, 404, { error: "not_found" });
    return await serveStatic(req, res, pathname);
  } catch (error) {
    console.error(JSON.stringify({ event: "request_failed", path: pathname, message: String(error) }));
    if (!res.headersSent) sendText(res, 500, "Internal Server Error");
    else res.end();
  }
});

server.requestTimeout = 30_000;
server.headersTimeout = 15_000;

server.listen(PORT, HOST, () => {
  const address = server.address();
  const actualPort = address && typeof address === "object" ? address.port : PORT;
  console.log(`Авела website listening on http://localhost:${actualPort}`);
});

function shutdown() {
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 2000).unref();
}
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
