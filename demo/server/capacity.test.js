import test from "node:test";
import assert from "node:assert/strict";
import { createCapacityGuard } from "./capacity.js";

function setup(max = 3) {
  let t = 1_000_000;
  const live = new Set();
  const guard = createCapacityGuard({
    maxConcurrent: max,
    listLiveRoomNames: async () => {
      await new Promise((r) => setTimeout(r, 5)); // simulate the network call
      return [...live];
    },
    now: () => t,
  });
  return { guard, live, advance: (ms) => (t += ms) };
}

test("admits up to the limit, then reports busy", async () => {
  const { guard } = setup(3);
  for (let i = 0; i < 3; i++) assert.equal((await guard.admit(`inv${i}`, `demo-r${i}`)).ok, true);
  const r = await guard.admit("inv9", "demo-r9");
  assert.deepEqual(r, { ok: false, reason: "busy" });
});

test("simultaneous requests cannot exceed the limit", async () => {
  const { guard } = setup(3);
  const results = await Promise.all(Array.from({ length: 10 }, (_, i) => guard.admit(`inv${i}`, `demo-r${i}`)));
  assert.equal(results.filter((r) => r.ok).length, 3);
  assert.equal(results.filter((r) => r.reason === "busy").length, 7);
});

test("one active session per invite", async () => {
  const { guard } = setup(3);
  assert.equal((await guard.admit("same", "demo-a")).ok, true);
  assert.deepEqual(await guard.admit("same", "demo-b"), { ok: false, reason: "invite_busy" });
});

test("a token that is never used frees its slot after the reservation window", async () => {
  const { guard, advance } = setup(1);
  assert.equal((await guard.admit("a", "demo-a")).ok, true);
  assert.equal((await guard.admit("b", "demo-b")).reason, "busy");
  advance(91_000);
  assert.equal((await guard.admit("b", "demo-b")).ok, true);
});

test("a finished session frees its slot immediately", async () => {
  const { guard, live } = setup(1);
  assert.equal((await guard.admit("a", "demo-a")).ok, true);
  live.add("demo-a"); // visitor joined
  assert.equal((await guard.admit("b", "demo-b")).reason, "busy");
  live.delete("demo-a"); // room ended
  assert.equal((await guard.admit("b", "demo-b")).ok, true);
});

test("live rooms we did not reserve (e.g. after a restart) still count", async () => {
  const { guard, live } = setup(2);
  live.add("demo-old1");
  live.add("demo-old2");
  assert.equal((await guard.admit("a", "demo-a")).reason, "busy");
});

test("release frees a reserved slot", async () => {
  const { guard } = setup(1);
  await guard.admit("a", "demo-a");
  guard.release("demo-a");
  assert.equal((await guard.admit("b", "demo-b")).ok, true);
});

test("a failing room listing rejects and does not block later requests", async () => {
  let fail = true;
  const guard = createCapacityGuard({
    maxConcurrent: 2,
    listLiveRoomNames: async () => {
      if (fail) throw new Error("livekit down");
      return [];
    },
  });
  await assert.rejects(guard.admit("a", "demo-a"), /livekit down/);
  fail = false;
  assert.equal((await guard.admit("a", "demo-a")).ok, true);
});
