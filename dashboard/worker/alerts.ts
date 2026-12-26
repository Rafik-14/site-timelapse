import type { Env } from "./auth";

// The same files and rules as timelapse/alerts.py.
export type AlertSettings = {
  enabled: boolean; from_hour: number; to_hour: number; full_days: number[];
  zone: [number, number, number, number]; paused_until: number;
};
const DEFAULTS: AlertSettings = { enabled: true, from_hour: 18, to_hour: 6, full_days: [4], zone: [0, 0, 1, 1], paused_until: 0 };
export const ALERT = /^(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)((?:_(?:person|vehicle)-\d{1,3})+)$/;
const DAYS_SHOWN = 90;

/** Valid settings, or the reason they are not. */
export function checkSettings(raw: Record<string, unknown>): AlertSettings | string {
  const s = { ...DEFAULTS, ...Object.fromEntries(Object.entries(raw).filter(([k]) => k in DEFAULTS)) } as AlertSettings;
  const within = (v: unknown, low: number, high: number) => typeof v === "number" && v >= low && v <= high;
  if (typeof s.enabled !== "boolean" || ![s.from_hour, s.to_hour].every((h) => Number.isInteger(h) && within(h, 0, 23))) return "The hours are not valid";
  if (!Array.isArray(s.full_days) || !s.full_days.every((d) => Number.isInteger(d) && within(d, 0, 6))) return "The days are not valid";
  const z = s.zone;
  if (!Array.isArray(z) || z.length !== 4 || !z.every((v) => within(v, 0, 1)) || z[2] - z[0] < 0.02 || z[3] - z[1] < 0.02) return "The zone is too small";
  if (!within(s.paused_until, 0, 1e11)) return "The pause is not valid";
  return s;
}

export async function readAlerts(env: Env, camera: string) {
  const prefix = `.alerts/${camera}/`;
  const first = new Date(Date.now() - DAYS_SHOWN * 86_400_000).toISOString().slice(0, 10).replaceAll("-", "");
  const names: string[] = [];
  let cursor: string | undefined;
  do {
    const page = await env.BUCKET.list({ prefix, ...(cursor ? { cursor } : { startAfter: prefix + first }) });
    names.push(...page.objects.map((o) => o.key.slice(prefix.length)));
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);
  const read = async (name: string) =>
    names.includes(name) ? (await env.BUCKET.get(prefix + name))?.json<Record<string, unknown>>().catch(() => null) : null;
  const [settings, status] = await Promise.all([read("settings.json"), read("status.json")]);
  const checked = checkSettings(settings ?? {});
  return {
    alerts: names.reverse().flatMap((file) => {
      const id = file.replace(/\.jpg$/, "");
      const m = ALERT.exec(id);
      if (!m || id === file) return [];
      const found = m[7].slice(1).split("_").map((part) => ({ kind: part.split("-")[0], score: Number(part.split("-")[1]) }));
      return [{ id, at: `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}`, found }];
    }),
    settings: typeof checked === "string" ? DEFAULTS : checked,
    status: status ?? null,
  };
}
