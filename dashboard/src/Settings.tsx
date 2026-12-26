import { addDays, formatLength, type Recipe } from "./api";
import type { Range } from "./Grid";

export type Look = Pick<Recipe, "fps" | "width" | "timestamp" | "deflicker">;

export function Settings({ first, last, range, look, count, dark, busy, canEdit, onRange, onLook, onHideDark, onExport }: {
  first: string;
  last: string;
  range: Range;
  look: Look;
  count: number;
  dark: number;
  busy: boolean;
  canEdit: boolean; // viewers choose what to play, but do not export
  onRange: (change: Partial<Range> | null) => void; // null: the whole project
  onLook: (change: Partial<Look>) => void;
  onHideDark: () => void;
  onExport: () => void;
}) {
  const hours = Array.from({ length: 25 }, (_, h) => h);
  const week = addDays(last, -6) < first ? first : addDays(last, -6);
  const valid = range.start <= range.end && range.from_hour < range.to_hour;
  return (
    <form
      className="settings"
      onSubmit={(e) => {
        e.preventDefault();
        if (canEdit) onExport();
      }}
    >
      <p className="length">
        <output>{formatLength(count / look.fps)}</output>
        {valid ? `of video from ${count.toLocaleString("en-GB")} photos` : "The start must come before the end."}
      </p>
      <label>
        <span>Speed <b>{look.fps} photos a second</b></span>
        <input type="range" min={5} max={60} value={look.fps} onChange={(e) => onLook({ fps: Number(e.target.value) })} />
      </label>

      <fieldset>
        <legend>Days</legend>
        <div className="choices">
          <button type="button" aria-pressed={range.start === first && range.end === last} onClick={() => onRange(null)}>Whole project</button>
          <button type="button" aria-pressed={range.start === week && range.end === last} onClick={() => onRange({ start: week, end: last })}>Last 7 days</button>
        </div>
        <div className="pair">
          <input aria-label="First day" type="date" required min={first} max={last} value={range.start} onChange={(e) => e.target.value && onRange({ start: e.target.value })} />
          <span>to</span>
          <input aria-label="Last day" type="date" required min={first} max={last} value={range.end} onChange={(e) => e.target.value && onRange({ end: e.target.value })} />
        </div>
      </fieldset>
      <fieldset>
        <legend>Hours</legend>
        <div className="pair">
          <select aria-label="From hour" value={range.from_hour} onChange={(e) => onRange({ from_hour: Number(e.target.value) })}>
            {hours.slice(0, 24).map((h) => <option key={h} value={h}>{h}:00</option>)}
          </select>
          <span>to</span>
          <select aria-label="Until hour" value={range.to_hour} onChange={(e) => onRange({ to_hour: Number(e.target.value) })}>
            {hours.slice(1).map((h) => <option key={h} value={h}>{h}:00</option>)}
          </select>
        </div>
        {canEdit && dark > 0 && (
          <p className="dark">
            {dark === 1 ? "1 photo is" : `${dark} photos are`} too dark.
            <button type="button" className="link" onClick={onHideDark}>Hide {dark === 1 ? "it" : "them"}</button>
          </p>
        )}
      </fieldset>
      {canEdit && <fieldset>
        <legend>Picture</legend>
        <select aria-label="Video size" value={look.width} onChange={(e) => onLook({ width: Number(e.target.value) })}>
          <option value={1280}>HD, smaller file</option>
          <option value={1920}>Full HD</option>
          <option value={3840}>Original size, up to 4K</option>
        </select>
        <label className="check"><input type="checkbox" checked={look.timestamp} onChange={(e) => onLook({ timestamp: e.target.checked })} />Show date and time</label>
        <label className="check"><input type="checkbox" checked={look.deflicker} onChange={(e) => onLook({ deflicker: e.target.checked })} />Reduce flicker</label>
      </fieldset>}
      {canEdit && <button className="primary" disabled={!count || !valid || busy}>Export video</button>}
    </form>
  );
}
