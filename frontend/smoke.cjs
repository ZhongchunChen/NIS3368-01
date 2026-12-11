const http = require("node:http");
const assert = require("node:assert/strict");
const { once } = require("node:events");
const { createHandler, loadSnapshot } = require("./server.cjs");

async function check() {
  let handler;
  const server = http.createServer((req, res) => handler(req, res));
  try {
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const port = server.address().port;
    const snapshot = process.env.JIAOLIU_CATALOG ? loadSnapshot(process.env.JIAOLIU_CATALOG) : null;
    handler = createHandler({ port, snapshot });
    const origin = "http://127.0.0.1:" + port;
    const home = await fetch(origin, { signal: AbortSignal.timeout(5000) });
    assert.equal(home.status, 200);
    assert.match(await home.text(), /\/api-client\.js/);
    const advisor = snapshot?.advisors[0];
    if (snapshot) {
      const json = async route => (await fetch(origin + "/api/v1/" + route, { signal: AbortSignal.timeout(5000) })).json();
      const filters = await json("filters");
      assert.equal(filters.data.dataset, "faculty-snapshot");
      assert.equal(filters.data.snapshotDate, snapshot.snapshotDate);
      const directory = await json("advisors");
      assert.equal(directory.data.total, snapshot.advisors.length);
      assert.equal(directory.data.items.length, Math.min(30, snapshot.advisors.length));
      if (snapshot.advisors.length > 30) assert.equal((await json("advisors?page=2")).data.items[0].id, snapshot.advisors[30].id);
      const detail = await json("advisors/" + encodeURIComponent(advisor.id));
      assert.equal(detail.data.id, advisor.id);
      assert.equal(detail.data.citations, advisor.citations);
      assert.ok(!Object.hasOwn(detail.data, "searchEvidence"));
      const rankings = await json("rankings?period=recent");
      assert.ok(rankings.data.items.length);
      assert.ok(rankings.data.items.every(item => item.rankScore === null));
      const terms = advisor.tags.slice(0, 2).join(" ");
      if (terms) {
        const match = await fetch(origin + "/api/v1/matches", {
          method: "POST", headers: { origin, "content-type": "application/json" },
          body: JSON.stringify({ direction: terms.slice(0, 200) }), signal: AbortSignal.timeout(5000)
        });
        assert.equal((await match.json()).data.mode, "snapshot-keywords");
      }
    }
    const draft = await fetch(origin + "/api/v1/drafts", {
      method: "POST", headers: { origin, "content-type": "application/json" },
      body: JSON.stringify({ advisorId: advisor?.id || "daniel" }), signal: AbortSignal.timeout(5000)
    });
    assert.ok((await draft.json()).data.body.includes("Professor " + (advisor ? advisor.name.split(" ").at(-1) : "Park")));
    console.log("Loopback HTTP smoke check passed.");
  } finally {
    server.closeAllConnections();
    if (server.listening) server.close();
  }
}

check().catch(error => {
  const detail = error.cause?.code || error.code || error.message;
  console.error("Loopback HTTP smoke check failed:", detail);
  process.exitCode = 1;
});
