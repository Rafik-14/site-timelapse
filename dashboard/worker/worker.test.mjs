// Runs the online backend in Cloudflare's own runtime, with real signed login tokens.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { exportJWK, generateKeyPair, SignJWT } from "jose";
import { getPlatformProxy } from "wrangler";

const root = fileURLToPath(new URL("..", import.meta.url));
const state = mkdtempSync(join(tmpdir(), "timelapse-"));
const PORT = 8791, KEYS = 8792, BARE = 8793;
const TEAM = `http://127.0.0.1:${KEYS}`, SITE = `http://127.0.0.1:${PORT}`;
const wranglerBin = join(root, "node_modules/wrangler/bin/wrangler.js");
const children = [];
let keys, stranger, keyServer, admin, client;

const token = (email, { key = keys.privateKey, aud = "our-app", issuer = TEAM, expires = "1h" } = {}) =>
  new SignJWT(email ? { email } : {}).setProtectedHeader({ alg: "RS256", kid: "k1" })
    .setIssuer(issuer).setAudience(aud).setIssuedAt().setExpirationTime(expires).sign(key);
const call = (path, jwt, { base = SITE, method = "GET", body, headers = {} } = {}) => fetch(base + path, {
  method, body: body === undefined ? undefined : JSON.stringify(body),
  headers: { ...(jwt && { "Cf-Access-Jwt-Assertion": jwt }), ...(method !== "GET" && { Origin: base }), ...headers },
});

async function start(port, folder, vars) {
  const child = spawn(process.execPath, [wranglerBin, "dev", "--port", port, "--inspector-port", port + 100, "--ip", "127.0.0.1",
    "--persist-to", folder, ...vars.flatMap((v) => ["--var", v])], { cwd: root, env: { ...process.env, CI: "1", WRANGLER_SEND_METRICS: "false" } });
  children.push(child);
  let log = "";
  child.stdout.on("data", (d) => (log += d));
  child.stderr.on("data", (d) => (log += d));
  for (let i = 0; i < 120; i++) {
    if (await fetch(`http://127.0.0.1:${port}/api/me`).then(() => true, () => false)) return;
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`The backend did not start:\n${log}`);
}

const pad = (n) => String(n).padStart(2, "0");
before(async () => {
  keys = await generateKeyPair("RS256");
  stranger = await generateKeyPair("RS256");
  const jwk = { ...(await exportJWK(keys.publicKey)), kid: "k1", alg: "RS256" };
  keyServer = createServer((_, res) => res.setHeader("Content-Type", "application/json").end(JSON.stringify({ keys: [jwk] })));
  await new Promise((r) => keyServer.listen(KEYS, "127.0.0.1", r));

  const { env, dispose } = await getPlatformProxy({ configPath: join(root, "wrangler.jsonc"), persist: { path: join(state, "v3") } });
  const put = (key, value) => env.BUCKET.put(key, typeof value === "string" ? value : JSON.stringify(value));
  await put(".index/cameras.json", { utc_offset: 60, cameras: [{ id: "cam1", name: "Main site", interval_minutes: 10, active_hours: [7, 18] }] });
  await put("cam1/status.json", { checked_at: "2026-12-02T08:10:00", error: "no power" });
  for (let d = 1; d <= 60; d++) { // more days than one import run
    const day = new Date(Date.UTC(2026, 9, d)).toISOString().slice(0, 10);
    await put(`.index/cam1/${day}.json`, [["08-00-00", null, "#a0b0c0"], ["08-10-00", d === 1 ? "unreadable" : "dark", null]]);
  }
  const now = new Date(), stamp = (daysAgo) => new Date(now - daysAgo * 86_400_000).toISOString().slice(0, 10).replaceAll("-", "");
  await put(`.alerts/cam1/${stamp(1)}021400_person-87_vehicle-60.jpg`, "ALERT PHOTO");
  await put(`.alerts/cam1/${stamp(2)}230000_vehicle-71.jpg`, "OLDER");
  await put(`.alerts/cam1/${stamp(200)}230000_person-71.jpg`, "TOO OLD");
  await put(".alerts/cam1/status.json", { checked_at: 1, state: "watching", error: null, telegram: { used: true, error: null } });
  await put(".index/cam1/2026-12-24.json", "{ damaged");
  await put("cam1/2026-10-01/08-00-00.jpg", "FULL PHOTO");
  await put(".thumbs/cam1/2026-10-01/08-00-00.jpg", "SMALL");
  await dispose();

  const vars = [`TEAM_DOMAIN:${TEAM}/`, "POLICY_AUD:our-app", "ADMINS:boss@site.dz, Other@site.dz"];
  await Promise.all([start(PORT, state, vars), start(BARE, join(state, "bare"), [])]);
  [admin, client] = await Promise.all([token("Boss@site.dz"), token("client@site.dz")]);
}, { timeout: 60_000 });

after(async () => {
  keyServer.close();
  await Promise.all(children.map((c) => new Promise((r) => {
    c.once("exit", r);
    if (process.platform === "win32") spawn("taskkill", ["/pid", c.pid, "/T", "/F"], { stdio: "ignore" });
    else c.kill();
  })));
  rmSync(state, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
});

test("nobody gets in without a valid login", async () => {
  const none = Buffer.from('{"alg":"none"}').toString("base64url") + "." + Buffer.from('{"email":"boss@site.dz"}').toString("base64url") + ".";
  const bad = [
    undefined, "nonsense", none,
    await token("boss@site.dz", { key: stranger.privateKey }),
    await token("boss@site.dz", { aud: "another-app" }),
    await token("boss@site.dz", { issuer: "https://evil.example" }),
    await token("boss@site.dz", { expires: Math.floor(Date.now() / 1000) - 60 }),
    await token(null),
  ];
  for (const path of ["/api/me", "/api/cameras", "/api/photos?camera=cam1", "/api/photos/20261001080000/image?camera=cam1", "/api/videos?camera=cam1"])
    for (const jwt of bad) assert.equal((await call(path, jwt)).status, 403, `${path} with ${jwt}`);
});

test("everything is refused while the login is not configured", async () => {
  const response = await call("/api/me", admin, { base: `http://127.0.0.1:${BARE}` });
  assert.equal(response.status, 403);
  assert.match((await response.json()).detail, /turn on Cloudflare Access/);
});

test("roles come from the verified email", async () => {
  assert.deepEqual(await (await call("/api/me", admin)).json(), { email: "Boss@site.dz", role: "admin", online: true });
  assert.equal((await (await call("/api/me", client)).json()).role, "viewer");
  const forged = await call("/api/me", client, { headers: { "Cf-Access-Authenticated-User-Email": "boss@site.dz" } });
  assert.equal((await forged.json()).role, "viewer");
});

test("a viewer sees everything and changes nothing", async () => {
  for (const [method, path, body] of [
    ["POST", "/api/photos/hide", { camera: "cam1", ids: [20261001080000], hidden: true }],
    ["POST", "/api/videos", { camera: "cam1", start: "2026-10-01", end: "2026-10-02", from_hour: 0, to_hour: 24, fps: 24, width: 1920 }],
    ["DELETE", "/api/videos/1"]]) {
    const response = await call(path, client, { method, body });
    assert.equal(response.status, 403, path);
    assert.match((await response.json()).detail, /can view/);
  }
  const other = await call("/api/photos/hide", admin, { method: "POST", body: { camera: "cam1", ids: [1], hidden: true }, headers: { Origin: "https://evil.example" } });
  assert.equal(other.status, 403);
  assert.deepEqual((await (await call("/api/photos?camera=cam1", client)).json()).hidden, []);
  assert.deepEqual(await (await call("/api/videos?camera=cam1", client)).json(), []);
});

test("photo lists arrive in runs, and a damaged list is skipped", async () => {
  let cam;
  for (let i = 0; i < 5; i++) [cam] = await (await call("/api/cameras", client)).json();
  assert.equal(cam.photos, 120);
  assert.equal(cam.last_photo, "2026-11-29T08:10:00");
  assert.equal(cam.name, "Main site");
  assert.equal(cam.error, "no power");
  const { days } = await (await call("/api/photos?camera=cam1", client)).json();
  assert.equal(days.length, 60);
  assert.deepEqual(days[0], ["2026-10-01", [["08-00-00", null, "#a0b0c0"], ["08-10-00", "unreadable", null]]]);
});

test("photos are served to signed-in people only, and only photos", async () => {
  const image = await call("/api/photos/20261001080000/image?camera=cam1", client);
  assert.equal(await image.text(), "FULL PHOTO");
  assert.equal(image.headers.get("Content-Type"), "image/jpeg");
  assert.match(image.headers.get("Cache-Control"), /private/);
  assert.equal(await (await call("/api/photos/20261001080000/thumb?camera=cam1", client)).text(), "SMALL");
  assert.equal((await call("/api/photos/20261001080001/image?camera=cam1", client)).status, 404);
  assert.equal((await call(`/api/photos/20261001080000/image?camera=${encodeURIComponent("../.index")}`, client)).status, 404);
  assert.equal((await call("/api/unknown", client)).status, 404);
});

test("an administrator hides photos and asks for a video", async () => {
  const hide = (hidden, ids = [20261001080000, 20261005080000]) =>
    call("/api/photos/hide", admin, { method: "POST", body: { camera: "cam1", ids, hidden } });
  assert.equal((await hide(true)).status, 200);
  assert.equal((await hide(true)).status, 200); // twice is harmless
  assert.deepEqual((await (await call("/api/photos?camera=cam1", client)).json()).hidden, [20261001080000, 20261005080000]);
  assert.equal((await hide(true, ["1; DROP TABLE days"])).status, 422);

  const recipe = { camera: "cam1", start: "2026-10-01", end: "2026-10-03", from_hour: 7, to_hour: 18, fps: 24, width: 1920, timestamp: true, deflicker: true };
  for (const wrong of [{ end: "2026-09-01" }, { to_hour: 7 }, { fps: 0 }, { start: "x" }, { camera: "nope" }, { camera: 5 }])
    assert.equal((await call("/api/videos", admin, { method: "POST", body: { ...recipe, ...wrong } })).status, 422, JSON.stringify(wrong));
  const created = await call("/api/videos", admin, { method: "POST", body: recipe });
  assert.equal(created.status, 201);
  const { id } = await created.json();
  const [video] = await (await call("/api/videos?camera=cam1", client)).json();
  assert.equal(video.id, id);
  assert.equal(video.status, "queued");
  assert.deepEqual(video.recipe, recipe);
  assert.equal((await call(`/api/videos/${id}/file`, client)).status, 404); // not built yet

  const { env, dispose } = await getPlatformProxy({ configPath: join(root, "wrangler.jsonc"), persist: { path: join(state, "v3") } });
  assert.deepEqual((await (await env.BUCKET.get(`.videos/${id}/request.json`)).json()).hidden, [20261001080000]); // only this period
  await env.BUCKET.put(`.videos/${id}/video.mp4`, "0123456789");
  await env.BUCKET.put(`.videos/${id}/status.json`, JSON.stringify({ status: "done", progress: 1, frames: 5, seconds: 0.2, size: 10 }));
  await dispose();
  assert.equal((await (await call("/api/videos?camera=cam1", client)).json())[0].status, "done");
  const file = (range, extra = "") => call(`/api/videos/${id}/file${extra}`, client, { headers: range ? { Range: range } : {} });
  for (const [range, text, shown] of [["bytes=0-3", "0123", "bytes 0-3/10"], ["bytes=6-", "6789", "bytes 6-9/10"], ["bytes=-2", "89", "bytes 8-9/10"]]) {
    const part = await file(range);
    assert.equal(part.status, 206, range);
    assert.equal(part.headers.get("Content-Range"), shown);
    assert.equal(await part.text(), text);
  }
  assert.equal((await file("bytes=50-")).status, 416);
  const whole = await file(null, "?download=true");
  assert.equal(await whole.text(), "0123456789");
  assert.equal(whole.headers.get("Content-Disposition"), 'attachment; filename="cam1_2026-10-01_2026-10-03.mp4"');

  assert.equal((await call(`/api/videos/${id}`, admin, { method: "DELETE" })).status, 200);
  assert.deepEqual(await (await call("/api/videos?camera=cam1", client)).json(), []);
  assert.equal((await file(null)).status, 404);
  assert.equal((await hide(false)).status, 200);
  assert.deepEqual((await (await call("/api/photos?camera=cam1", client)).json()).hidden, []);
});

test("alerts: everyone logged in sees them, only the admin changes the settings", async () => {
  assert.notEqual((await call("/api/alerts?camera=cam1")).status, 200);
  const data = await (await call("/api/alerts?camera=cam1", client)).json();
  assert.deepEqual(data.alerts.map((a) => a.found), [
    [{ kind: "person", score: 87 }, { kind: "vehicle", score: 60 }], [{ kind: "vehicle", score: 71 }]]);
  assert.match(data.alerts[0].at, /^\d{4}-\d\d-\d\dT02:14:00$/);
  assert.deepEqual([data.settings.from_hour, data.settings.to_hour, data.status.state], [18, 6, "watching"]);
  const picture = await call(`/api/alerts/${data.alerts[0].id}/image?camera=cam1`, client);
  assert.equal(await picture.text(), "ALERT PHOTO");
  assert.equal((await call("/api/alerts/settings/image?camera=cam1", client)).status, 404);
  assert.equal((await call("/api/alerts?camera=../cam1", client)).status, 404);

  const url = "/api/alerts/settings?camera=cam1", body = { ...data.settings, from_hour: 20, zone: [0, 0.5, 1, 1] };
  assert.equal((await call(url, client, { method: "PUT", body })).status, 403);
  assert.equal((await call(url, admin, { method: "PUT", body, headers: { Origin: "https://evil.example" } })).status, 403);
  for (const bad of [{ from_hour: 24 }, { from_hour: "8" }, { full_days: [7] }, { zone: [0.5, 0, 0.5, 1] }, { enabled: 1 }, { paused_until: -1 }])
    assert.equal((await call(url, admin, { method: "PUT", body: { ...body, ...bad } })).status, 422, JSON.stringify(bad));
  assert.equal((await call(url, admin, { method: "PUT", body })).status, 200);
  assert.deepEqual((await (await call("/api/alerts?camera=cam1", client)).json()).settings, body);
});
