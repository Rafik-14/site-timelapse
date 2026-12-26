import type { Env } from "./auth";

/*
 * The site device writes, for each day, .index/<camera>/<day>.json: [[time, flag, colour], ...].
 * D1 keeps a copy of these lists, because reading hundreds of small files on each visit is slow.
 * R2 stays the source of truth: the database can be rebuilt from it, except for hidden photos.
 */
const CHECK_SECONDS = 30;
const DAYS_PER_RUN = 40; // the first import of a long project takes a few visits
const DAY_FILE = /^\.index\/([A-Za-z0-9_-]+)\/(\d{4}-\d{2}-\d{2})\.json$/;

export type SiteInfo = {
  utc_offset: number;
  cameras: { id: string; name: string; interval_minutes: number; active_hours: [number, number]; detection?: boolean }[];
};

let ready: Promise<unknown> | null = null;
export function prepare(env: Env) {
  ready ??= env.DB.batch([
    env.DB.prepare("CREATE TABLE IF NOT EXISTS days (camera TEXT, day TEXT, etag TEXT, photos TEXT, count INTEGER, last TEXT, PRIMARY KEY (camera, day)) WITHOUT ROWID"),
    env.DB.prepare("CREATE TABLE IF NOT EXISTS hidden (camera TEXT, photo INTEGER, PRIMARY KEY (camera, photo)) WITHOUT ROWID"),
    env.DB.prepare("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID"),
  ]).catch((e) => {
    ready = null;
    throw e;
  });
  return ready;
}

const save = (env: Env, key: string, value: string) =>
  env.DB.prepare("INSERT INTO state VALUES (?, ?) ON CONFLICT DO UPDATE SET value = excluded.value").bind(key, value).run();

export async function readState(env: Env): Promise<Record<string, string>> {
  const { results } = await env.DB.prepare("SELECT key, value FROM state").all<{ key: string; value: string }>();
  return Object.fromEntries(results.map((r) => [r.key, r.value]));
}

/** Copies new and changed lists. At most one visitor does this every 30 seconds. */
export async function sync(env: Env, now = Date.now()) {
  const claimed = await env.DB.prepare(
    "INSERT INTO state VALUES ('checked', ?1) ON CONFLICT DO UPDATE SET value = ?1 WHERE CAST(value AS INTEGER) < ?2 RETURNING key",
  ).bind(String(now), now - CHECK_SECONDS * 1000).first();
  if (!claimed) return;

  const known = new Map<string, string>();
  const stored = await env.DB.prepare("SELECT camera, day, etag FROM days").all<{ camera: string; day: string; etag: string }>();
  for (const d of stored.results) known.set(`.index/${d.camera}/${d.day}.json`, d.etag);

  const changed: string[] = [];
  let hasSite = false;
  let cursor: string | undefined;
  do {
    const page = await env.BUCKET.list({ prefix: ".index/", cursor });
    for (const o of page.objects) {
      if (o.key === ".index/cameras.json") hasSite = true;
      else if (DAY_FILE.test(o.key) && known.get(o.key) !== o.etag) changed.push(o.key);
    }
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);

  if (hasSite) {
    const site = await (await env.BUCKET.get(".index/cameras.json"))!.text();
    await save(env, "site", site);
    await Promise.all((JSON.parse(site) as SiteInfo).cameras.map(async ({ id }) => {
      const status = await env.BUCKET.get(`${id}/status.json`);
      if (status) await save(env, `status:${id}`, await status.text());
    }));
  }

  changed.sort((a, b) => (a.slice(-15) < b.slice(-15) ? 1 : -1)); // newest days first
  const rows = await Promise.all(changed.slice(0, DAYS_PER_RUN).map(async (key) => {
    const [, camera, day] = DAY_FILE.exec(key)!;
    const object = await env.BUCKET.get(key);
    return object && { camera, day, etag: object.etag, photos: await object.text() };
  }));
  for (let i = 0; i < rows.length; i += 10)
    await env.DB.prepare(
      `INSERT INTO days SELECT r ->> 'camera', r ->> 'day', r ->> 'etag', p, json_array_length(p), p ->> '$[#-1][0]'
       FROM (SELECT value AS r, value ->> 'photos' AS p FROM json_each(?))
       WHERE json_valid(p) AND json_array_length(p) > 0
       ON CONFLICT DO UPDATE SET etag = excluded.etag, photos = excluded.photos, count = excluded.count, last = excluded.last`,
    ).bind(JSON.stringify(rows.slice(i, i + 10).filter(Boolean))).run();
  if (changed.length > DAYS_PER_RUN) await save(env, "checked", "0"); // the next request continues
}
