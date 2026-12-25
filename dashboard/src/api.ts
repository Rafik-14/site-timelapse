export type Camera = {
  id: string;
  name: string;
  interval_minutes: number;
  active_hours: [number, number];
  photos: number;
  last_photo: string | null;
  error: string | null;
  state: "online" | "late" | "resting" | "waiting";
};
export type Sync = { enabled: boolean; checked_at: string | null; error: string | null };
export type Photo = { id: number; taken_at: string; flag: "dark" | "unreadable" | null; color: string | null; hidden: 0 | 1 };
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

export const remove = (path: string) => request<unknown>(path, { method: "DELETE" });

export const thumbUrl = (id: number) => `/api/photos/${id}/thumb`;
export const imageUrl = (id: number) => `/api/photos/${id}/image`;

export const dayOf = (photo: Photo) => photo.taken_at.slice(0, 10);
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
