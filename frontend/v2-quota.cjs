// Run only against the disposable local model fixture. No user data.
const assert = require("node:assert/strict");

async function run() {
  const url = new URL(process.env.JL_TEST_URL);
  assert.equal(url.hostname, "127.0.0.1");
  assert.equal(process.env.JL_LOCAL_MODEL, "1");
  const call = async (path, body, headers = {}, status = 200) => {
    const res = await fetch(new URL(path, url), {
      method: body ? "POST" : "GET",
      headers: { Origin: url.origin, "Content-Type": "application/json", ...headers },
      body: body ? JSON.stringify(body) : undefined,
      redirect: "error",
    });
    const payload = await res.json();
    assert.equal(res.status, status, JSON.stringify(payload.error));
    return { data: payload.data, cookie: res.headers.get("set-cookie")?.split(";")[0] };
  };
  const remaining = async () => (await call("/api/v2/usage")).data.remaining;
  const initial = await remaining();
  const { data: catalog } = await call("/api/v2/disciplines");
  const first = await call("/api/v2/matches", { direction: "robotics" });
  assert.equal(first.data.mode, "semantic");
  const headers = { Cookie: first.cookie, "Idempotency-Key": require("node:crypto").randomUUID() };
  const profile = { direction: "robotics", filters: { schoolKeys: ["stanford"] } };
  const match = await call("/api/v2/matches", profile, headers);
  assert.equal(match.data.items.length, 2);
  assert.equal((await call("/api/v2/matches", profile, headers)).data.matchId, match.data.matchId);
  await call("/api/v2/matches", { direction: "other" }, headers, 409);
  const reorder = { matchId: match.data.matchId,
    weights: { semantic: 100, admission: 0, school: 0, activity: 0, citations: 0 } };
  await call("/api/v2/matches/reorder", reorder, {}, 410);
  await call("/api/v2/matches/reorder", reorder, headers);
  const empty = await call("/api/v2/matches", { ...profile, filters: { query: "unmatched" } });
  assert.equal(empty.data.total, 0);
  const draft = { advisorId: "stanford-bob-lee", experience: "Synthetic research", variant: 1 };
  const release = { "X-Release-ID": catalog.releaseId };
  await call("/api/v1/drafts", draft, { "X-Release-ID": "wrong" }, 409);
  for (const advisorId of ["stanford-alice-chen", "stanford-bob-lee", "mit-carol-wang"]) {
    const { data } = await call("/api/v1/drafts", { ...draft, experience: "Synthetic research refund", advisorId }, release);
    assert.equal(data.mode, advisorId === draft.advisorId ? "verified-template" : "ai-template");
  }
  assert.equal(initial - (await remaining()), 4);
  console.log("Verified two matches, isolated guest sessions, replay, stale release and middle draft refund");
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
