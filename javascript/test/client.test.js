// Runs against a small fake server on this machine. CLAIMFEED_LIVE=1 also reads the public sample.
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { inspect } from "node:util";
import { after, before, beforeEach, test } from "node:test";
import { ClaimFeed, ClaimFeedError, TooManyClaimsError } from "../src/index.js";

let answers, seen, slept, server, baseUrl, client;
const row = (n) => ({ id: `C-${n}` });
const error = (status, code, message, headers = {}) => [status, { error: { code, message } }, headers];

before(async () => {
  server = createServer((req, res) => {
    seen.push(req);
    const [status, body, headers = {}] = answers.shift();
    res.writeHead(status, headers).end(typeof body === "string" ? body : JSON.stringify(body));
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  baseUrl = `http://127.0.0.1:${server.address().port}/api/v1`;
});
after(() => server.close());
beforeEach(() => {
  answers = [];
  seen = [];
  slept = [];
  client = new ClaimFeed({ key: "cfk_test", baseUrl, sleep: async (ms) => slept.push(ms) });
});

test("claims follow pages and drop repeats", async () => {
  answers = [
    [200, { claims: [row(1), row(2)], has_next: true }],
    [200, { claims: [row(2), row(3)], has_next: false }],
  ];
  const got = [];
  for await (const claim of client.claims({ fromDate: "2026-01-01" })) got.push(claim.id);
  assert.deepEqual(got, ["C-1", "C-2", "C-3"]);
  assert.equal(seen[1].url, "/api/v1/claims?from_date=2026-01-01&include=lines&page_size=200&page=2");
  assert.equal(seen[1].headers.authorization, "Bearer cfk_test");
});

test("unreadable claims are an error, not a short list", async () => {
  answers = [[200, { claims: [], has_next: false, withheld_on_page: { count: 1 } }]];
  await assert.rejects(client.claims().next(), ClaimFeedError);
});

test("a claim id stays one path segment", async () => {
  answers = [[200, { claim: row(1) }]];
  await client.claim("a/../b?x");
  assert.equal(seen[0].url, "/api/v1/claims/a%2F..%2Fb%3Fx");
  for (const bad of ["", ".", "..", undefined]) await assert.rejects(client.claim(bad), TypeError);
});

test("errors carry status and code", async () => {
  answers = [error(402, "plan_required", "No current plan.")];
  await assert.rejects(client.me(), { name: "ClaimFeedError", status: 402, code: "plan_required", message: "No current plan." });
});

test("too many claims", async () => {
  answers = [error(400, "invalid_request", "2,000 or more claims match. Read one year.")];
  await assert.rejects(client.claims().next(), TooManyClaimsError);
});

test("a short rate limit is waited out once, a long one is raised", async () => {
  answers = [error(429, "rate_limited", "slow", { "Retry-After": "7" }), [200, { plan: "x" }]];
  assert.deepEqual(await client.me(), { plan: "x" });
  assert.deepEqual(slept, [7000]);
  answers = [error(429, "rate_limited", "slow", { "Retry-After": "3600" })];
  await assert.rejects(client.me(), { retryAfter: 3600 });
  answers = [error(429, "rate_limited", "slow")];
  await assert.rejects(client.me(), { status: 429 });
  assert.equal(slept.length, 1);
});

test("a server error is tried three times", async () => {
  answers = [[503, "busy"], [503, "busy"], [503, "busy"]];
  await assert.rejects(client.me(), { status: 503 });
  assert.equal(seen.length, 3);
});

test("a redirect never takes the key along", async () => {
  answers = [[302, "", { Location: `${baseUrl}/elsewhere` }]];
  await assert.rejects(client.me(), { status: 302 });
  assert.equal(seen.length, 1);
});

test("an answer that is not JSON", async () => {
  answers = [[200, "<html>"]];
  await assert.rejects(client.me(), ClaimFeedError);
});

test("key and address rules", async () => {
  const saved = process.env.CLAIMFEED_KEY;
  delete process.env.CLAIMFEED_KEY;
  assert.throws(() => new ClaimFeed(), TypeError);
  if (saved !== undefined) process.env.CLAIMFEED_KEY = saved;
  assert.throws(() => new ClaimFeed({ key: "cfk_se cret" }), (e) => !e.message.includes("cret"));
  assert.ok(!inspect(client, { showHidden: true }).includes("cfk_test"));
  for (const bad of ["http://example.com", "ftp://x", "https://user@example.com", "nonsense"]) {
    assert.throws(() => new ClaimFeed({ key: "k", baseUrl: bad }), TypeError);
  }
  await assert.rejects(new ClaimFeed({ key: "k", baseUrl: "http://127.0.0.1:9" }).me(), ClaimFeedError);
});

test("the live public sample", { skip: !process.env.CLAIMFEED_LIVE }, async () => {
  const cf = ClaimFeed.sample();
  const claims = await Array.fromAsync(cf.claims());
  assert.ok(claims.length && claims.every((c) => c.sample));
  assert.equal((await cf.claim(claims[0].id)).id, claims[0].id);
  assert.equal((await cf.spending()).totals.claims, claims.length);
  assert.equal((await cf.connections()).length, (await cf.me()).connections);
  await assert.rejects(cf.claim("NOPE"), { code: "not_found" });
});
