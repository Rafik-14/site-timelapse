import { ALERT, checkSettings, readAlerts } from "./alerts";
import { identify, type Env, type User } from "./auth";
import { prepare, readState, sync, type SiteInfo } from "./sync";

class Problem extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

const json = (body: unknown, status = 200) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });

async function readBody(request: Request): Promise<Record<string, unknown>> {
  const body = await request.json().catch(() => null);
  if (typeof body !== "object" || body === null || Array.isArray(body)) throw new Problem(422, "The request is not valid");
  return body as Record<string, unknown>;
}

/** Photo 20261225081000 is <camera>/2026-12-25/08-10-00.jpg */
function photoKey(camera: string, id: string) {
  const m = /^(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)$/.exec(id);
  if (!m || !/^[A-Za-z0-9_-]+$/.test(camera)) throw new Problem(404, "Unknown photo");
  return `${camera}/${m[1]}-${m[2]}-${m[3]}/${m[4]}-${m[5]}-${m[6]}.jpg`;
}

async function sendFile(env: Env, request: Request, key: string, headers: Record<string, string>) {
  const ranged = /^bytes=(\d+-\d*|-\d+)$/.test(request.headers.get("Range") ?? "");
  let object: R2ObjectBody | null;
  try {
    object = await env.BUCKET.get(key, ranged ? { range: request.headers } : {});
  } catch (e) {
    if (ranged) throw new Problem(416, "That part of the file does not exist");
    throw e;
  }
  if (!object) throw new Problem(404, "The file is not available");
  // R2 answers with the whole file when the part starts after its end.
  if (ranged && Number(/^bytes=(\d+)/.exec(request.headers.get("Range")!)?.[1] ?? 0) >= object.size)
    throw new Problem(416, "That part of the file does not exist");
  const out = new Headers({
    ETag: object.httpEtag, "Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, max-age=31536000, immutable", ...headers,
  });
  const range = object.range as { offset?: number; length?: number } | undefined;
  if (!ranged || !range) {
    out.set("Content-Length", String(object.size));
    return new Response(object.body, { headers: out });
  }
  const offset = range.offset ?? 0;
  const length = range.length ?? object.size - offset;
  out.set("Content-Length", String(length));
  out.set("Content-Range", `bytes ${offset}-${offset + length - 1}/${object.size}`);
  return new Response(object.body, { status: 206, headers: out });
}

/** online, late, resting (outside its hours) or waiting. The same rules as timelapse/api.py. */
export function cameraState(cam: SiteInfo["cameras"][number], last: string | null, siteNow: Date) {
  if (!last) return "waiting";
  const hour = siteNow.getUTCHours();
  if (hour < cam.active_hours[0] || hour >= cam.active_hours[1]) return "resting";
  const opened = new Date(siteNow).setUTCHours(cam.active_hours[0], 0, 0, 0);
  const since = Math.max(Date.parse(`${last}Z`), opened);
  return siteNow.getTime() - since > (2 * cam.interval_minutes + 1) * 60_000 ? "late" : "online";
}

async function cameras(env: Env) {
  await sync(env);
  const state = await readState(env);
  if (!state.site) return [];
  const site = JSON.parse(state.site) as SiteInfo;
  const { results } = await env.DB.prepare("SELECT camera, SUM(count) AS photos, MAX(day || 'T' || last) AS last FROM days GROUP BY camera")
    .all<{ camera: string; photos: number; last: string }>();
  // The site's local time, kept in the UTC fields of a Date.
  const siteNow = new Date(Date.now() + site.utc_offset * 60_000);
  return site.cameras.map((cam) => {
    const stats = results.find((r) => r.camera === cam.id);
    const last = stats ? `${stats.last.slice(0, 11)}${stats.last.slice(11).replaceAll("-", ":")}` : null;
    const status = state[`status:${cam.id}`];
    return {
      id: cam.id, name: cam.name, interval_minutes: cam.interval_minutes, active_hours: cam.active_hours, detection: cam.detection === true,
      photos: stats?.photos ?? 0, last_photo: last, error: status ? JSON.parse(status).error : null,
      state: cameraState(cam, last, siteNow),
    };
  });
}

/** Compact, and put together as text: a year of photos must fit in the free plan's 10 ms. */
async function photos(env: Env, camera: string) {
  const [days, hidden] = await env.DB.batch<{ day: string; photos: string; photo: number }>([
    env.DB.prepare("SELECT day, photos FROM days WHERE camera = ? ORDER BY day").bind(camera),
    env.DB.prepare("SELECT photo FROM hidden WHERE camera = ?").bind(camera),
  ]);
  const list = days.results.map((d) => `["${d.day}",${d.photos}]`).join(",");
  return new Response(`{"days":[${list}],"hidden":${JSON.stringify(hidden.results.map((h) => h.photo))}}`, {
    headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
  });
}

async function hide(env: Env, request: Request) {
  const { camera, ids, hidden } = await readBody(request);
  if (typeof camera !== "string" || typeof hidden !== "boolean" || !Array.isArray(ids) || !ids.length || ids.length > 5000
    || !ids.every((id) => Number.isSafeInteger(id))) throw new Problem(422, "The request is not valid");
  const sql = hidden
    ? "INSERT OR IGNORE INTO hidden SELECT ?1, value FROM json_each(?2)"
    : "DELETE FROM hidden WHERE camera = ?1 AND photo IN (SELECT value FROM json_each(?2))";
  await env.DB.prepare(sql).bind(camera, JSON.stringify(ids)).run();
  return json({ ok: true });
}

type Recipe = {
  camera: string; start: string; end: string; from_hour: number; to_hour: number;
  fps: number; width: number; timestamp: boolean; deflicker: boolean;
};

function checkRecipe(b: Record<string, unknown>): Recipe {
  const whole = (name: string, min: number, max: number) => {
    const v = b[name];
    if (!Number.isInteger(v) || (v as number) < min || (v as number) > max) throw new Problem(422, `${name} must be between ${min} and ${max}`);
    return v as number;
  };
  const day = (name: string) => {
    const v = b[name];
    if (typeof v !== "string" || !/^\d{4}-\d\d-\d\d$/.test(v) || Number.isNaN(Date.parse(v))) throw new Problem(422, `${name} is not a date`);
    return v;
  };
  if (typeof b.camera !== "string") throw new Problem(422, "The camera is missing");
  const recipe = {
    camera: b.camera, start: day("start"), end: day("end"), from_hour: whole("from_hour", 0, 23), to_hour: whole("to_hour", 1, 24),
    fps: whole("fps", 1, 60), width: whole("width", 320, 3840), timestamp: b.timestamp !== false, deflicker: b.deflicker !== false,
  };
  if (recipe.end < recipe.start) throw new Problem(422, "The end date is before the start date");
  if (recipe.to_hour <= recipe.from_hour) throw new Problem(422, "The end hour must be after the start hour");
  return recipe;
}

type VideoRequest = { created_at: string; recipe: Recipe; hidden: number[] };
const waiting = { status: "queued", progress: 0, frames: null, seconds: null, size: null, error: null };

/** The office computer looks for these requests, builds the video and adds status.json and video.mp4. */
async function createVideo(env: Env, request: Request) {
  const recipe = checkRecipe(await readBody(request));
  const found = await env.DB.prepare("SELECT 1 FROM days WHERE camera = ? AND day BETWEEN ? AND ? LIMIT 1")
    .bind(recipe.camera, recipe.start, recipe.end).first();
  if (!found) throw new Problem(422, "No photos in this selection");
  const number = (day: string) => Number(day.replaceAll("-", "")) * 1_000_000;
  const { results } = await env.DB.prepare("SELECT photo FROM hidden WHERE camera = ? AND photo BETWEEN ? AND ?")
    .bind(recipe.camera, number(recipe.start), number(recipe.end) + 999_999).all<{ photo: number }>();
  const state = await readState(env);
  const offset = state.site ? (JSON.parse(state.site) as SiteInfo).utc_offset : 0;
  const id = Date.now();
  const body: VideoRequest = {
    created_at: new Date(id + offset * 60_000).toISOString().slice(0, 19), recipe, hidden: results.map((r) => r.photo),
  };
  await env.BUCKET.put(`.videos/${id}/request.json`, JSON.stringify(body));
  return json({ id, created_at: body.created_at, recipe, ...waiting }, 201);
}

async function videoIds(env: Env) {
  const found = new Map<number, Set<string>>();
  let cursor: string | undefined;
  do {
    const page = await env.BUCKET.list({ prefix: ".videos/", cursor });
    for (const { key } of page.objects) {
      const m = /^\.videos\/(\d+)\/(.+)$/.exec(key);
      if (m) found.set(Number(m[1]), (found.get(Number(m[1])) ?? new Set()).add(m[2]));
    }
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);
  return [...found].filter(([, files]) => files.has("request.json")).sort((a, b) => b[0] - a[0]);
}

async function videos(env: Env, camera: string) {
  const read = async (key: string) => (await env.BUCKET.get(key))?.json<Record<string, unknown>>().catch(() => null);
  const list = await Promise.all((await videoIds(env)).slice(0, 100).map(async ([id, files]) => {
    const [request, status] = await Promise.all([
      read(`.videos/${id}/request.json`), files.has("status.json") ? read(`.videos/${id}/status.json`) : null,
    ]);
    return request && { id, created_at: request.created_at, recipe: request.recipe as Recipe, ...waiting, ...status };
  }));
  return json(list.filter((v) => v && v.recipe.camera === camera));
}

async function videoFile(env: Env, request: Request, id: string, download: boolean) {
  const about = await (await env.BUCKET.get(`.videos/${id}/request.json`))?.json<VideoRequest>();
  if (!about) throw new Problem(404, "This video is not available");
  const { camera, start, end } = about.recipe;
  return sendFile(env, request, `.videos/${id}/video.mp4`, {
    "Content-Type": "video/mp4",
    "Content-Disposition": `${download ? "attachment" : "inline"}; filename="${camera.replace(/[^\w-]/g, "")}_${start}_${end}.mp4"`,
  });
}

async function route(request: Request, env: Env, user: User) {
  const { pathname, searchParams, origin } = new URL(request.url);
  const camera = searchParams.get("camera") ?? "";
  const call = `${request.method} ${pathname}`;
  let m: RegExpExecArray | null;

  if (request.method !== "GET") {
    // Changing anything is for administrators, and only from the dashboard itself.
    if (user.role !== "admin") throw new Problem(403, "Your account can view, but not change anything");
    if (request.headers.get("Origin") !== origin) throw new Problem(403, "This request came from another site");
  }
  if (call === "GET /api/me") return json({ ...user, online: true });
  await prepare(env);
  if (call === "GET /api/cameras") return json(await cameras(env));
  if (call === "GET /api/sync") return json({ enabled: false, checked_at: null, error: null });
  if (call === "GET /api/photos") return photos(env, camera);
  if (call === "POST /api/photos/hide") return hide(env, request);
  if ((m = /^GET \/api\/photos\/(\d+)\/(thumb|image)$/.exec(call)))
    return sendFile(env, request, (m[2] === "thumb" ? ".thumbs/" : "") + photoKey(camera, m[1]), { "Content-Type": "image/jpeg" });
  if (call === "GET /api/videos") return videos(env, camera);
  if (call === "POST /api/videos") return createVideo(env, request);
  if ((m = /^GET \/api\/videos\/(\d+)\/file$/.exec(call))) return videoFile(env, request, m[1], searchParams.has("download"));
  if ((m = /^DELETE \/api\/videos\/(\d+)$/.exec(call))) {
    const names = ["request.json", "status.json", "video.mp4"];
    await env.BUCKET.delete(names.map((name) => `.videos/${m![1]}/${name}`));
    return json({ ok: true });
  }
  const known = /^[A-Za-z0-9_-]+$/.test(camera);
  if (call === "GET /api/alerts" && known) return json(await readAlerts(env, camera));
  if ((m = /^GET \/api\/alerts\/([\w-]+)\/image$/.exec(call)) && known && ALERT.test(m[1]))
    return sendFile(env, request, `.alerts/${camera}/${m[1]}.jpg`, { "Content-Type": "image/jpeg" });
  if (call === "PUT /api/alerts/settings" && known) {
    const settings = checkSettings(await readBody(request));
    if (typeof settings === "string") throw new Problem(422, settings);
    await env.BUCKET.put(`.alerts/${camera}/settings.json`, JSON.stringify(settings));
    return json(settings);
  }
  throw new Problem(404, "Not found");
}

export default {
  async fetch(request, env) {
    try {
      const user = await identify(request, env);
      if (!user) return json({ detail: "Sign in to see this site. If you just set it up, turn on Cloudflare Access (see ONLINE.md)." }, 403);
      return await route(request, env, user);
    } catch (e) {
      if (e instanceof Problem) return json({ detail: e.message }, e.status);
      console.error(e);
      return json({ detail: "Something went wrong. Try again in a moment." }, 500);
    }
  },
} satisfies ExportedHandler<Env>;
