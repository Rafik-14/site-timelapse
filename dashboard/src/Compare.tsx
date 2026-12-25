import { useState } from "react";
import { dayOf, daysBetween, formatDay, formatTime, imageUrl, type Photo } from "./api";

export type Side = "before" | "after";

export function Compare({ before, after, side, onSide }: {
  before: Photo; after: Photo; side: Side; onSide: (side: Side) => void;
}) {
  const [split, setSplit] = useState(50);
  const days = Math.abs(daysBetween(dayOf(before), dayOf(after)));
  const pick = (which: Side, photo: Photo) => (
    <button className="pick" aria-pressed={side === which} onClick={() => onSide(which)}>
      <b>{which === "before" ? "Before" : "After"}</b>
      {formatDay(dayOf(photo))}, {formatTime(photo.taken_at)}
    </button>
  );
  return (
    <div className="viewer">
      <div className="caption compare-caption">
        {pick("before", before)}
        <span>{days === 0 ? "Same day" : days === 1 ? "1 day apart" : `${days} days apart`}</span>
        {pick("after", after)}
      </div>
      <div className="stage">
        <div className="wipe">
          <img src={imageUrl(after.id)} alt={`After: ${formatDay(dayOf(after))}`} />
          <img src={imageUrl(before.id)} alt={`Before: ${formatDay(dayOf(before))}`} style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }} />
          <i style={{ left: `${split}%` }} />
          <input type="range" min={0} max={100} step={0.5} value={split} aria-label="Divider between before and after" onChange={(e) => setSplit(Number(e.target.value))} />
        </div>
      </div>
      <p className="hint">Drag across the photo to compare. To change the {side} photo, click a stripe below.</p>
    </div>
  );
}
