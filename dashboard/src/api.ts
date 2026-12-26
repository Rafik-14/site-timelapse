export type Camera = {
  id: string;
  name: string;
  interval_minutes: number;
  active_hours: [number, number];
  detection: boolean;
  photos: number;
  last_photo: string | null;
  error: string | null;
  state: "online" | "late" | "resting" | "waiting";
};
export type Sync = { enabled: boolean; checked_at: string | null; error: string | null };
export type Alert = { id: string; at: string; found: { kind: "person" | "vehicle"; score: number }[] };
export type AlertSettings = {
  enabled: boolean; from_hour: number; to_hour: number; full_days: number[]; // Monday is 0
  zone: [left: number, top: number, right: number, bottom: number]; paused_until: number;
};
export type AlertData = {
  alerts: Alert[]; settings: AlertSettings;
  status: { checked_at: number; state: string; error: string | null; telegram: { used: boolean; error: string | null } } | null;
};
export type Me = { role: "admin" | "viewer"; online: boolean; email?: string };
export type Photo = { camera: string; id: number; taken_at: string; flag: "dark" | "unreadable" | null; color: string | null; hidden: 0 | 1 };
export type Recipe = {
  camera: string;
  start: string;
  end: string;
  from_hour: number;
  to_hour: number;
  fps: number;
  width: number;
  timestamp: boolean;
  deflicker: boolean;
};
export type Video = {
  id: number;
  created_at: string;
  recipe: Recipe;
  status: "queued" | "running" | "done" | "failed";
  progress: number;
  frames: number | null;
  seconds: number | null;
  size: number | null;
  error: string | null;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    throw new Error(
      Array.isArray(detail) ? detail.map((d) => d.msg).join(". ") : (detail ?? `Request failed (${response.status})`),
    );
  }
  return response.json();
}

export const get = <T,>(path: string, params: Record<string, string | number | boolean> = {}) =>
  request<T>(`${path}?${new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)]))}`);

export const post = <T,>(path: string, body: unknown) =>
  request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const put = <T,>(path: string, body: unknown) =>
  request<T>(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const remove = (path: string) => request<unknown>(path, { method: "DELETE" });

/** The online dashboard sends short lists by day; the local one sends complete photos. */
type DayLists = { days: [day: string, photos: [time: string, flag: Photo["flag"], color: string | null][]][]; hidden: number[] };

export async function getPhotos(camera: string): Promise<Photo[]> {
  const data = await get<Omit<Photo, "camera">[] | DayLists>("/api/photos", { camera, include_hidden: true });
  if (Array.isArray(data)) return data.map((p) => ({ ...p, camera }));
  const hidden = new Set(data.hidden);
  return data.days.flatMap(([day, photos]) => photos.map(([time, flag, color]) => {
    const id = Number((day + time).replaceAll("-", ""));
    return {
      camera, id, flag, color, taken_at: `${day}T${time.replaceAll("-", ":")}`,
      hidden: hidden.has(id) || flag === "unreadable" ? 1 : 0,
    };
  }));
}

export const thumbUrl = (p: Photo) => `/api/photos/${p.id}/thumb?camera=${p.camera}`;
export const imageUrl = (p: Photo) => `/api/photos/${p.id}/image?camera=${p.camera}`;

export const alertUrl = (camera: string, id: string) => `/api/alerts/${id}/image?camera=${camera}`;

export const dayOf = (photo: Pick<Photo, "taken_at">) => photo.taken_at.slice(0, 10);
export const minuteOf = (photo: Photo) => Number(photo.taken_at.slice(11, 13)) * 60 + Number(photo.taken_at.slice(14, 16));
/** Whole days between two YYYY-MM-DD dates. */
export const daysBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 86_400_000);
export const addDays = (day: string, n: number) => new Date(Date.parse(day) + n * 86_400_000).toISOString().slice(0, 10);

const pad = (n: number) => String(n).padStart(2, "0");
export const formatDay = (day: string) =>
  new Date(`${day}T12:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
export const formatLongDay = (day: string) =>
  new Date(`${day}T12:00:00`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
export const formatTime = (iso: string) => iso.slice(11, 16);
export const formatLength = (seconds: number) =>
  seconds < 60 ? `${seconds.toFixed(1)} s` : `${Math.floor(seconds / 60)} min ${pad(Math.round(seconds % 60))} s`;
