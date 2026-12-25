// Token server for the gated browser DEMO. (Production has no public token endpoint.)
// The browser never chooses the agent, the room, or the metadata: this server does.
import "dotenv/config";
import { randomUUID } from "node:crypto";
import express from "express";
import { rateLimit } from "express-rate-limit";
import jwt from "jsonwebtoken";
import { AccessToken, RoomServiceClient } from "livekit-server-sdk";
import { RoomAgentDispatch, RoomConfiguration } from "@livekit/protocol";
import { createCapacityGuard } from "./capacity.js";

const {
  LIVEKIT_URL,
  LIVEKIT_API_KEY,
  LIVEKIT_API_SECRET,
  INVITE_SECRET,
  AGENT_NAME = "receptionist-demo", // must match AGENT_NAME in demo/agent.py
  PORT = "3000",
  DEMO_MAX_CONCURRENT = "3", // simultaneous demo sessions (stay under your plan's limits)
  PER_INVITE_DAILY_LIMIT = "3", // demo sessions per invite per UTC day
  GLOBAL_DAILY_LIMIT = "100", // hard cap on all demo sessions per UTC day (cost guard)
  REVOKED_INVITES = "", // comma-separated invite ids to switch off
} = process.env;

for (const [k, v] of Object.entries({ LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, INVITE_SECRET })) {
  if (!v) {
    console.error(`Missing environment variable: ${k}`);
    process.exit(1);
  }
}

// Only these personas can be requested (they must exist in personas.json).
const PERSONAS = new Set(["demo-dental", "demo-hotel", "demo-salon", "demo-restaurant"]);
const revoked = new Set(REVOKED_INVITES.split(",").map((s) => s.trim()).filter(Boolean));

const roomClient = new RoomServiceClient(LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET);
const guard = createCapacityGuard({
  maxConcurrent: Number(DEMO_MAX_CONCURRENT),
  listLiveRoomNames: async () => {
    const rooms = await roomClient.listRooms();
    return rooms.filter((r) => r.name.startsWith("demo-") && r.numParticipants > 0).map((r) => r.name);
  },
});

// In-memory daily counters: fine for one small server, reset on restart.
// Replace with a database once you have real traffic.
let counterDay = "";
const counters = new Map();
function rollDay() {
  const day = new Date().toISOString().slice(0, 10);
  if (day !== counterDay) {
    counters.clear();
    counterDay = day;
  }
}
function quotaBlocked(inviteId) {
  rollDay();
  if ((counters.get("*") ?? 0) >= Number(GLOBAL_DAILY_LIMIT)) return "global";
  if ((counters.get(inviteId) ?? 0) >= Number(PER_INVITE_DAILY_LIMIT)) return "invite";
  return null;
}
function commitQuota(inviteId) {
  rollDay();
  counters.set("*", (counters.get("*") ?? 0) + 1);
  counters.set(inviteId, (counters.get(inviteId) ?? 0) + 1);
}

function verifyInvite(req) {
  const header = req.get("authorization") ?? "";
  const token = header.startsWith("Bearer ") ? header.slice(7) : "";
  if (!token) return null;
  try {
    const payload = jwt.verify(token, INVITE_SECRET, { algorithms: ["HS256"], issuer: "receptionist-demo" });
    const id = payload.sub;
    return id && !revoked.has(id) ? id : null;
  } catch {
    return null; // bad signature, expired, wrong issuer
  }
}

const app = express();
// app.set("trust proxy", 1); // enable behind a reverse proxy, so IP limits see the real client
app.use(express.json({ limit: "2kb" }));

app.get("/healthz", (_req, res) => res.json({ ok: true }));

app.post(
  "/api/token",
  rateLimit({ windowMs: 60_000, limit: 10, standardHeaders: "draft-8", legacyHeaders: false }),
  async (req, res) => {
    const inviteId = verifyInvite(req);
    if (!inviteId) return res.status(401).json({ error: "invalid_or_expired_invite" });

    const persona = req.body?.persona;
    if (typeof persona !== "string" || !PERSONAS.has(persona)) {
      return res.status(400).json({ error: "unknown_persona" });
    }

    const blocked = quotaBlocked(inviteId);
    if (blocked) return res.status(429).json({ error: `daily_limit_${blocked}` });

    const suffix = randomUUID().slice(0, 8);
    const roomName = `${persona}-${suffix}`; // starts with "demo-"; no personal data in names

    let admission;
    try {
      admission = await guard.admit(inviteId, roomName);
    } catch (err) {
      console.error(JSON.stringify({ event: "capacity_check_failed", message: String(err) }));
      res.set("Retry-After", "30");
      return res.status(503).json({ error: "capacity_check_failed", retry_after_seconds: 30 });
    }
    if (!admission.ok) {
      if (admission.reason === "invite_busy") return res.status(409).json({ error: "session_in_progress" });
      res.set("Retry-After", "60");
      return res.status(503).json({ error: "busy", retry_after_seconds: 60 });
    }

    try {
      const at = new AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET, {
        identity: `visitor-${suffix}`,
        ttl: "5m", // time allowed to join; the agent enforces the call length
      });
      at.addGrant({
        roomJoin: true,
        room: roomName,
        canPublish: true,
        canSubscribe: true,
        canPublishData: false,
      });
      at.roomConfig = new RoomConfiguration({
        maxParticipants: 2, // the visitor + the agent
        emptyTimeout: 30, // seconds before an empty room is closed
        agents: [
          new RoomAgentDispatch({
            agentName: AGENT_NAME,
            metadata: JSON.stringify({ persona }),
          }),
        ],
      });
      const participantToken = await at.toJwt();
      commitQuota(inviteId);
      console.log(JSON.stringify({ event: "demo_token", invite: inviteId, persona }));
      res.json({ server_url: LIVEKIT_URL, participant_token: participantToken });
    } catch (err) {
      guard.release(roomName); // do not hold a slot for a token that was never issued
      throw err;
    }
  },
);

app.listen(Number(PORT), () => console.log(`Demo token server listening on :${PORT}`));
