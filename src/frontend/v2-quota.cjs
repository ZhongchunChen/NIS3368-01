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
    return { data: payload.data, error: payload.error, cookie: res.headers.get("set-cookie")?.split(";")[0] };
  };
  const remaining = async () => (await call("/api/v2/usage")).data.remaining;
  const initial = await remaining();
  const { data: catalog } = await call("/api/v2/disciplines");
  assert.ok(!catalog.items.some((item) => item.id === "bio"));
  assert.equal((await call("/api/v2/advisors?discipline=bio", null, {}, 503)).error.code, "no_snapshot");
  await call("/api/v2/advisors?discipline=math", null, {}, 400);
  const absent = { disciplineIds: ["cs", "bio"], direction: "robotics", releaseId: catalog.releaseId };
  assert.equal((await call("/api/v2/matches", absent, {}, 503)).error.code, "no_snapshot");
  assert.equal(await remaining(), initial);
  if (catalog.items.some((item) => item.id === "microelectronics")) {
    // Partial indexing cannot charge the guest or imply semantic coverage of both subjects.
    const mixed = await call("/api/v2/matches", { direction: "robotics", releaseId: catalog.releaseId });
    assert.equal(mixed.data.mode, "keywords");
    assert.equal(await remaining(), initial);
  }
  const cs = { disciplineIds: ["cs"], direction: "robotics", releaseId: catalog.releaseId };
  const first = await call("/api/v2/matches", cs);
  assert.equal(first.data.mode, "semantic");
  const headers = { Cookie: first.cookie, "Idempotency-Key": require("node:crypto").randomUUID() };
  const profile = { ...cs, filters: { schoolKeys: ["stanford"] } };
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
  const draft = { appointmentId: "cs__stanford-bob-lee", releaseId: catalog.releaseId,
    experience: "Synthetic research", variant: 1, useAI: true };
  await call("/api/v2/drafts", { ...draft, releaseId: "wrong" }, {}, 409);
  await call("/api/v2/drafts", { ...draft, useAI: false });
  assert.equal(initial - (await remaining()), 2, "template, rejected drafts and reorder must be free");
  for (const appointmentId of ["cs__stanford-alice-chen", "cs__stanford-bob-lee", "cs__mit-carol-wang"]) {
    const { data } = await call("/api/v2/drafts", { ...draft, experience: "Synthetic research refund", appointmentId });
    assert.equal(data.mode, appointmentId === draft.appointmentId ? "verified-template" : "ai-template");
  }
  assert.equal(initial - (await remaining()), 4);
  console.log("Verified two matches, isolated guest sessions, replay, stale release and middle draft refund");
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
