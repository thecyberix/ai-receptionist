// Tiny zero-dependency server for the Авела landing page.
// Serves the static site, supports byte ranges for the audio players, and
// exposes /api/health. Contact is handled by phone through the Avela line
// (avela/agent.py), so there is no contact form endpoint.
import { createServer } from "node:http";
import { promises as fs, createReadStream } from "node:fs";
import { extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const SITE_DIR = resolve(fileURLToPath(new URL(".", import.meta.url)));
const PUBLIC_DIRS = new Set(["assets", "css", "js"]);
const PORT = Number(process.env.PORT || 4173);
const HOST = process.env.HOST || "0.0.0.0";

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

const server = createServer(async (req, res) => {
  let pathname;
  try {
    pathname = new URL(req.url || "/", "http://localhost").pathname;
  } catch {
    return sendText(res, 400, "Bad Request");
  }
  try {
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
