// Concurrency guard for the demo: at most N live demo sessions, and one per invite.
//
// A session is "active" from the moment we hand out a token (a short reservation, because
// LiveKit only creates the room when the visitor joins) until its room is gone.
// admit() runs under a lock, so simultaneous requests cannot all squeeze through.

export function createCapacityGuard({
  listLiveRoomNames, // async () => string[]  names of demo rooms that currently have people in them
  maxConcurrent,
  reservationMs = 90_000, // how long a handed-out token may wait for its visitor to join
  now = () => Date.now(),
}) {
  const reservations = new Map(); // roomName -> { inviteId, at, seenLive }
  let lock = Promise.resolve();

  async function snapshot() {
    const live = new Set(await listLiveRoomNames());
    const t = now();
    for (const [room, r] of reservations) {
      if (live.has(room)) r.seenLive = true;
      else if (r.seenLive || t - r.at > reservationMs) reservations.delete(room); // ended, or never joined
    }
    const unreserved = [...live].filter((n) => !reservations.has(n)); // e.g. after a server restart
    return { activeCount: reservations.size + unreserved.length };
  }

  function admit(inviteId, roomName) {
    const run = async () => {
      const { activeCount } = await snapshot();
      for (const r of reservations.values()) {
        if (r.inviteId === inviteId) return { ok: false, reason: "invite_busy" };
      }
      if (activeCount >= maxConcurrent) return { ok: false, reason: "busy" };
      reservations.set(roomName, { inviteId, at: now(), seenLive: false });
      return { ok: true };
    };
    const result = lock.then(run, run);
    lock = result.catch(() => {}); // a failed check must not block the queue
    return result;
  }

  function release(roomName) {
    reservations.delete(roomName);
  }

  return { admit, release };
}
