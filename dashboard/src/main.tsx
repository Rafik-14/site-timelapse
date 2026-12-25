import "@fontsource-variable/archivo/wdth.css";
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { StrictMode, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  dayOf, formatDay, formatLongDay, formatTime, get, minuteOf, post, remove, thumbUrl,
  type Camera, type Photo, type Sync, type Video,
} from "./api";
import { Compare, type Side } from "./Compare";
import { Grid, type Range } from "./Grid";
import { Settings, type Look } from "./Settings";
import { Videos } from "./Videos";
import { Viewer } from "./Viewer";
import "./style.css";

const STATES = {
  online: "Taking photos",
  late: "No recent photo",
  resting: "Resting until working hours",
  waiting: "Waiting for the first photo",
};
const VIEWS = { timelapse: "Timelapse", compare: "Compare", day: "Day by day", videos: "Videos" };
type View = keyof typeof VIEWS;
type Toast = { text: string; undo?: () => void };

function DaySheet({ photos, day, days, onDay, onOpen, onHide }: {
  photos: Photo[]; day: string; days: string[]; onDay: (day: string) => void; onOpen: (p: Photo) => void; onHide: (p: Photo) => void;
}) {
  const i = days.indexOf(day);
  return (
    <div className="sheet">
      <div className="caption">
        <h2>{formatLongDay(day)}</h2>
        <span>{photos.length} photos</span>
        <div className="row">
          <button disabled={i <= 0} onClick={() => onDay(days[i - 1])}>Previous day</button>
          <button disabled={i >= days.length - 1} onClick={() => onDay(days[i + 1])}>Next day</button>
        </div>
      </div>
      <ul>
        {photos.map((p) => (
          <li key={p.id} className={p.hidden ? "off" : ""}>
            {p.flag === "unreadable" ? <div className="broken">Damaged file</div> : (
              <button className="photo" onClick={() => onOpen(p)} aria-label={`Open the ${formatTime(p.taken_at)} photo`}>
                <img src={thumbUrl(p.id)} loading="lazy" alt="" />
              </button>
            )}
            <div>
              <span>{formatTime(p.taken_at)}{p.flag === "dark" && ", dark"}</span>
              {p.flag !== "unreadable" && <button className="link" onClick={() => onHide(p)}>{p.hidden ? "Show" : "Hide"}</button>}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Workspace({ camera, photos, view, setView, videos, notify }: {
  camera: Camera; photos: Photo[]; view: View; setView: (v: View) => void; videos: Video[]; notify: (t: Toast) => void;
}) {
  const client = useQueryClient();
  const first = dayOf(photos[0]), last = dayOf(photos[photos.length - 1]);
  // Unset values follow the project, so new days join the selection by themselves.
  const [chosen, setChosen] = useState<Partial<Range>>({});
  const [look, setLook] = useState<Look>({ fps: 24, width: 1920, timestamp: true, deflicker: true });
  const [currentId, setCurrentId] = useState<number>();
  const [sides, setSides] = useState<Partial<Record<Side, number>>>({});
  const [side, setSide] = useState<Side>("before");

  const range: Range = {
    start: chosen.start ?? first, end: chosen.end ?? last,
    from_hour: chosen.from_hour ?? camera.active_hours[0], to_hour: chosen.to_hour ?? camera.active_hours[1],
  };
  const changeRange = (change: Partial<Range> | null) =>
    setChosen((old) => {
      const next = change ? { ...old, ...change } : { from_hour: old.from_hour, to_hour: old.to_hour };
      if (next.start === first) delete next.start;
      if (next.end === last) delete next.end;
      return next;
    });

  const selection = useMemo(
    () => photos.filter((p) => {
      const day = dayOf(p), hour = Math.floor(minuteOf(p) / 60);
      return !p.hidden && p.flag !== "unreadable" && day >= range.start && day <= range.end && hour >= range.from_hour && hour < range.to_hour;
    }),
    [photos, range.start, range.end, range.from_hour, range.to_hour],
  );
  const byId = useMemo(() => new Map(photos.map((p) => [p.id, p])), [photos]);
  const usable = useMemo(() => photos.filter((p) => p.flag !== "unreadable"), [photos]);
  const days = useMemo(() => [...new Set(photos.map(dayOf))], [photos]);
  const bright = selection.filter((p) => p.flag !== "dark");
  const current = byId.get(currentId ?? -1) ?? bright.at(-1) ?? usable.at(-1) ?? photos.at(-1)!;
  // The same time of day gives the fairest comparison.
  const after = byId.get(sides.after ?? -1) ?? current;
  const firstDay = usable.filter((p) => dayOf(p) === dayOf(usable[0] ?? photos[0]));
  const before = byId.get(sides.before ?? -1)
    ?? (firstDay.length ? firstDay.reduce((b, p) => (Math.abs(minuteOf(p) - minuteOf(after)) < Math.abs(minuteOf(b) - minuteOf(after)) ? p : b)) : after);

  const hide = useMutation({
    mutationFn: (body: { ids: number[]; hidden: boolean }) => post("/api/photos/hide", body),
    onMutate: ({ ids, hidden }) => {
      const set = new Set(ids);
      client.setQueriesData<Photo[]>({ queryKey: ["photos", camera.id] }, (old) => old?.map((p) => (set.has(p.id) ? { ...p, hidden: hidden ? 1 : 0 } : p)));
    },
    onError: (e) => notify({ text: `Not saved: ${e.message}` }),
    onSettled: () => client.invalidateQueries({ queryKey: ["photos", camera.id] }),
  });
  const setHidden = (ids: number[], hidden: boolean) => {
    hide.mutate({ ids, hidden });
    notify({
      text: `${ids.length === 1 ? "Photo" : `${ids.length} photos`} ${hidden ? "hidden from" : "shown in"} the video`,
      undo: () => hide.mutate({ ids, hidden: !hidden }),
    });
  };
  const hideFromViewer = (p: Photo) => {
    if (!p.hidden) {
      const i = selection.findIndex((s) => s.id === p.id);
      const next = selection[i + 1] ?? selection[i - 1];
      if (i >= 0 && next) setCurrentId(next.id);
    }
    setHidden([p.id], !p.hidden);
  };
  const create = useMutation({
    mutationFn: () => post<Video>("/api/videos", { camera: camera.id, ...range, ...look }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["videos", camera.id] });
      setView("videos");
    },
    onError: (e) => notify({ text: `The export did not start: ${e.message}` }),
  });
  const removeVideo = useMutation({
    mutationFn: (id: number) => remove(`/api/videos/${id}`),
    onSuccess: () => notify({ text: "Video deleted" }),
    onError: (e) => notify({ text: e.message }),
    onSettled: () => client.invalidateQueries({ queryKey: ["videos", camera.id] }),
  });

  if (view === "videos")
    return <main className="scroll"><Videos videos={videos} onDelete={(id) => removeVideo.mutate(id)} onStart={() => setView("timelapse")} /></main>;

  const dark = selection.filter((p) => p.flag === "dark").map((p) => p.id).slice(0, 5000);
  const day = dayOf(current);
  return (
    <main className={`work ${view}`}>
      {view === "timelapse" && (
        <>
          <Viewer photos={selection} first={first} current={current} fps={look.fps} onSeek={(p) => setCurrentId(p.id)} onHide={hideFromViewer} />
          <Settings
            first={first} last={last} range={range} look={look} count={selection.length} dark={dark.length} busy={create.isPending}
            onRange={changeRange} onLook={(change) => setLook((l) => ({ ...l, ...change }))}
            onHideDark={() => setHidden(dark, true)} onExport={() => create.mutate()}
          />
        </>
      )}
      {view === "compare" && <Compare before={before} after={after} side={side} onSide={setSide} />}
      {view === "day" && (
        <DaySheet
          photos={photos.filter((p) => dayOf(p) === day)} day={day} days={days}
          onDay={(d) => setCurrentId(photos.find((p) => dayOf(p) === d)!.id)}
          onOpen={(p) => { setCurrentId(p.id); setView("timelapse"); }}
          onHide={(p) => setHidden([p.id], !p.hidden)}
        />
      )}
      <section className="dock" aria-label="All photos">
        <p className="hint">
          Each stripe is one photo, in the colour of its sky. Blank means no photo, faded means hidden.
          {view === "timelapse" && " Drag to choose the days and hours for your video."}
        </p>
        <Grid
          photos={photos}
          interval={camera.interval_minutes}
          range={view === "timelapse" ? range : null}
          markers={view === "compare"
            ? side === "before" ? [{ photo: after, label: "After" }, { photo: before, label: "Before" }] : [{ photo: before, label: "Before" }, { photo: after, label: "After" }]
            : [{ photo: current }]}
          onSeek={(p) => {
            if (view !== "compare") setCurrentId(p.id);
            else if (p.flag !== "unreadable") setSides({ before: before.id, after: after.id, [side]: p.id });
          }}
          onRange={changeRange}
        />
      </section>
    </main>
  );
}

function App() {
  const [chosen, setChosen] = useState<string>();
  const [view, setView] = useState<View>("timelapse");
  const [toast, setToast] = useState<Toast | null>(null);
  const cameras = useQuery({ queryKey: ["cameras"], queryFn: () => get<Camera[]>("/api/cameras"), refetchInterval: 10_000 });
  const sync = useQuery({ queryKey: ["sync"], queryFn: () => get<Sync>("/api/sync"), refetchInterval: 10_000 });
  const camera = cameras.data?.find((c) => c.id === chosen) ?? cameras.data?.[0];
  const photos = useQuery({
    queryKey: ["photos", camera?.id, camera?.photos],
    queryFn: () => get<Photo[]>("/api/photos", { camera: camera!.id, include_hidden: true }),
    enabled: Boolean(camera),
    placeholderData: (previous, query) => (query?.queryKey[1] === camera?.id ? previous : undefined),
  });
  const videos = useQuery({
    queryKey: ["videos", camera?.id],
    queryFn: () => get<Video[]>("/api/videos", { camera: camera!.id }),
    enabled: Boolean(camera),
    refetchInterval: (q) => (q.state.data?.some((v) => v.status === "queued" || v.status === "running") ? 1000 : false),
  });
  const building = videos.data?.find((v) => v.status === "running");

  useEffect(() => {
    if (camera) document.title = `${camera.state === "late" ? "(!) " : ""}${camera.name} timelapse`;
  }, [camera]);
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 7000);
    return () => clearTimeout(timer);
  }, [toast]);

  const problems = [
    cameras.error && "The app has stopped. Start it again with run.py.",
    camera?.error && `The camera did not answer: ${camera.error}`,
    sync.data?.enabled && sync.data.error && `New photos cannot be downloaded: ${sync.data.error}`,
    !cameras.error && photos.error && `The photo list did not load: ${photos.error.message}`,
  ].filter(Boolean);

  return (
    <div className="app">
      <header>
        {cameras.data && cameras.data.length > 1 ? (
          <select className="site" aria-label="Camera" value={camera?.id} onChange={(e) => setChosen(e.target.value)}>
            {cameras.data.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        ) : <h1 className="site">{camera?.name ?? "Site timelapse"}</h1>}
        <nav aria-label="Views">
          {(Object.keys(VIEWS) as View[]).map((v) => (
            <button key={v} aria-current={view === v ? "page" : undefined} onClick={() => setView(v)}>
              {VIEWS[v]}
              {v === "videos" && building && <em>{Math.round(building.progress * 100)}%</em>}
            </button>
          ))}
        </nav>
        {camera && (
          <p className={`status ${camera.state}`}>
            <b>{STATES[camera.state]}</b>
            {camera.last_photo && <span>Last one {camera.state === "online" ? "at" : `on ${formatDay(camera.last_photo.slice(0, 10))},`} {formatTime(camera.last_photo)}</span>}
          </p>
        )}
      </header>
      <div>{problems.map((p) => <p key={String(p)} className="problem" role="alert">{p}</p>)}</div>
      {camera && photos.data && (photos.data.length ? (
        <Workspace key={camera.id} camera={camera} photos={photos.data} view={view} setView={setView} videos={videos.data ?? []} notify={setToast} />
      ) : (
        <main className="blank">
          <h2>No photos yet</h2>
          <p>The first one appears here shortly after the camera takes it. This camera takes one every {camera.interval_minutes} minutes, from {camera.active_hours[0]}:00 to {camera.active_hours[1]}:00.</p>
        </main>
      ))}
      <div className="toast-area" role="status">
        {toast && (
          <div className="toast">
            {toast.text}
            {toast.undo && <button className="link" onClick={() => { toast.undo!(); setToast(null); }}>Undo</button>}
          </div>
        )}
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
