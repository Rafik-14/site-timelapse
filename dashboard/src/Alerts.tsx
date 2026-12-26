import { useRef, useState } from "react";
import { alertUrl, dayOf, formatLongDay, formatTime, imageUrl, type Alert, type AlertData, type AlertSettings, type Photo } from "./api";

const DAYS = [["Sun", 6], ["Mon", 0], ["Tue", 1], ["Wed", 2], ["Thu", 3], ["Fri", 4], ["Sat", 5]] as const; // Monday is 0
const LONG = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const STALE_SECONDS = 20 * 60;

const title = (alert: Alert) => {
  const text = [...new Set(alert.found.map((f) => f.kind))].join(" and ");
  return text[0].toUpperCase() + text.slice(1);
};
const clock = (seconds: number) =>
  new Date(seconds * 1000).toLocaleString("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit" });
const schedule = (s: AlertSettings) => {
  const days = [...s.full_days].sort().map((d) => LONG[d]).join(", ");
  const hours = s.from_hour === s.to_hour ? "all day, every day" : `from ${s.from_hour}:00 to ${s.to_hour}:00`;
  return days && s.from_hour !== s.to_hour ? `${hours}, and all day on ${days}` : hours;
};

/** What the detector is doing, and whether it can be trusted right now. */
export function detectorState({ settings: s, status }: AlertData): { text: string; tone: "good" | "quiet" | "bad" } {
  if (!status) return { text: "Detection has not started on site yet", tone: "bad" };
  if (Date.now() / 1000 - status.checked_at > STALE_SECONDS) return { text: `Not working: nothing heard from the site since ${clock(status.checked_at)}`, tone: "bad" };
  if (status.error) return { text: `Not working: ${status.error}`, tone: "bad" };
  if (!s.enabled) return { text: "Alerts are off", tone: "quiet" };
  if (s.paused_until > Date.now() / 1000) return { text: `Paused until ${clock(s.paused_until)}`, tone: "quiet" };
  if (status.state === "watching") return { text: "Watching now", tone: "good" };
  if (status.state === "resting") return { text: `Working hours. Watching starts at ${s.from_hour}:00`, tone: "quiet" };
  return { text: "Waiting for the site to apply the change", tone: "quiet" };
}

function Zone({ photo, zone, onChange }: { photo: Photo; zone: AlertSettings["zone"]; onChange: (zone: AlertSettings["zone"]) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const from = useRef<[number, number] | null>(null);
  const at = (e: React.PointerEvent): [number, number] => {
    const r = box.current!.getBoundingClientRect();
    return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
  };
  return (
    <div
      ref={box} className="zone" role="img" aria-label="Watched zone on the latest photo"
      onPointerDown={(e) => { from.current = at(e); e.currentTarget.setPointerCapture(e.pointerId); }}
      onPointerMove={(e) => {
        if (!from.current) return;
        const [x, y] = at(e), [a, b] = from.current;
        const next = [Math.min(a, x), Math.min(b, y), Math.max(a, x), Math.max(b, y)].map((v) => Math.round(v * 1000) / 1000);
        if (next[2] - next[0] >= 0.03 && next[3] - next[1] >= 0.03) onChange(next as AlertSettings["zone"]);
      }}
      onPointerUp={() => (from.current = null)}
      onPointerCancel={() => (from.current = null)}
    >
      <img src={imageUrl(photo)} alt="" draggable={false} />
      <i style={{ left: `${zone[0] * 100}%`, top: `${zone[1] * 100}%`, width: `${(zone[2] - zone[0]) * 100}%`, height: `${(zone[3] - zone[1]) * 100}%` }} />
    </div>
  );
}

function Panel({ data, photo, busy, online, onSave }: {
  data: AlertData; photo: Photo; busy: boolean; online: boolean; onSave: (s: AlertSettings, done: string) => void;
}) {
  const saved = data.settings;
  const [draft, setDraft] = useState(saved);
  const change = (part: Partial<AlertSettings>) => setDraft((d) => ({ ...d, ...part }));
  const same = JSON.stringify({ ...draft, paused_until: 0 }) === JSON.stringify({ ...saved, paused_until: 0 });
  const paused = saved.paused_until > Date.now() / 1000;
  const pause = (hours: number) => onSave({ ...saved, paused_until: hours ? Math.round(Date.now() / 1000 + hours * 3600) : 0 }, hours ? "Alerts paused" : "Alerts resumed");
  const hours = Array.from({ length: 24 }, (_, h) => h);
  return (
    <form className="settings" onSubmit={(e) => { e.preventDefault(); onSave({ ...draft, paused_until: saved.paused_until }, "Alert settings saved"); }}>
      {saved.enabled && (
        <fieldset>
          <legend>Someone working late?</legend>
          {paused ? <button type="button" disabled={busy} onClick={() => pause(0)}>Resume alerts now</button> : (
            <div className="choices">
              <button type="button" disabled={busy} onClick={() => pause(2)}>Pause 2 hours</button>
              <button type="button" disabled={busy} onClick={() => pause(12)}>Pause 12 hours</button>
            </div>
          )}
        </fieldset>
      )}
      <label className="check"><input type="checkbox" checked={draft.enabled} onChange={(e) => change({ enabled: e.target.checked })} />Send alerts</label>
      <fieldset disabled={!draft.enabled}>
        <legend>Watch every night</legend>
        <div className="pair">
          <select aria-label="From hour" value={draft.from_hour} onChange={(e) => change({ from_hour: Number(e.target.value) })}>
            {hours.map((h) => <option key={h} value={h}>{h}:00</option>)}
          </select>
          <span>to</span>
          <select aria-label="Until hour" value={draft.to_hour} onChange={(e) => change({ to_hour: Number(e.target.value) })}>
            {hours.map((h) => <option key={h} value={h}>{h}:00</option>)}
          </select>
        </div>
      </fieldset>
      <fieldset disabled={!draft.enabled}>
        <legend>Watch all day on</legend>
        <div className="days">
          {DAYS.map(([name, d]) => (
            <button
              key={d} type="button" aria-pressed={draft.full_days.includes(d)}
              onClick={() => change({ full_days: draft.full_days.includes(d) ? draft.full_days.filter((x) => x !== d) : [...draft.full_days, d] })}
            >{name}</button>
          ))}
        </div>
      </fieldset>
      <fieldset disabled={!draft.enabled}>
        <legend>Zone</legend>
        <Zone photo={photo} zone={draft.zone} onChange={(zone) => change({ zone })} />
        <p className="hint">
          Drag on the photo to draw it. Someone counts when their feet are inside.{" "}
          <button type="button" className="link" onClick={() => change({ zone: [0, 0, 1, 1] })}>Whole picture</button>
        </p>
      </fieldset>
      <button className="primary" disabled={same || busy}>Save</button>
      {online && <p className="hint">Changes and pauses reach the site within 5 minutes.</p>}
    </form>
  );
}

export function Alerts({ data, photo, canEdit, online, busy, onSave }: {
  data: AlertData; photo: Photo; canEdit: boolean; online: boolean; busy: boolean; onSave: (s: AlertSettings, done: string) => void;
}) {
  const [open, setOpen] = useState<string>();
  const state = detectorState(data);
  const chosen = data.alerts.find((a) => a.id === open);
  const days = [...new Set(data.alerts.map((a) => dayOf({ taken_at: a.at })))];
  return (
    <main className={`work alerts ${canEdit ? "" : "wide"}`}>
      <div className="sheet">
        <div className="caption">
          <h2 className={`watch ${state.tone}`}>{state.text}</h2>
          {data.settings.enabled && <span>Set to watch {schedule(data.settings)}.</span>}
        </div>
        {data.status && !data.status.telegram.used && <p className="note">Phone notifications are not set up on site, so alerts only appear here. See ALERTS.md.</p>}
        {data.status?.telegram.error && <p className="note">Phone notifications are failing: {data.status.telegram.error}</p>}
        {chosen && (
          <figure className="alert-open">
            <img src={alertUrl(photo.camera, chosen.id)} alt={`${title(chosen)} on ${formatLongDay(dayOf({ taken_at: chosen.at }))} at ${formatTime(chosen.at)}`} />
            <figcaption>
              <b>{title(chosen)}</b> {formatLongDay(dayOf({ taken_at: chosen.at }))}, {formatTime(chosen.at)}. {chosen.found.map((f) => `${f.score}% sure it is a ${f.kind}`).join(", ")}.
              <button onClick={() => setOpen(undefined)}>Close</button>
            </figcaption>
          </figure>
        )}
        {!data.alerts.length && <p className="note">Nobody seen in the last 90 days. An alert appears here with its photo when a person or vehicle enters the zone while watching.</p>}
        {days.map((day) => (
          <section key={day}>
            <h3>{formatLongDay(day)}</h3>
            <ul>
              {data.alerts.filter((a) => a.at.startsWith(day)).map((a) => (
                <li key={a.id}>
                  <button className="photo" aria-pressed={a.id === open} onClick={() => setOpen(a.id)} aria-label={`Open the ${formatTime(a.at)} alert`}>
                    <img src={alertUrl(photo.camera, a.id)} loading="lazy" alt="" />
                  </button>
                  <div><b>{title(a)}</b><span>{formatTime(a.at)}</span></div>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {canEdit && <Panel key={JSON.stringify({ ...data.settings, paused_until: 0 })} data={data} photo={photo} busy={busy} online={online} onSave={onSave} />}
    </main>
  );
}
