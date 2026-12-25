import { useEffect, useMemo, useRef, useState } from "react";
import { addDays, dayOf, daysBetween, formatDay, formatTime, minuteOf, thumbUrl, type Photo } from "./api";

export type Range = { start: string; end: string; from_hour: number; to_hour: number };
export type Marker = { photo: Photo; label?: string };

/** Every photo as a stripe in its own sky colour. Days run across, hours run down. */
export function Grid({ photos, interval, range, markers, onSeek, onRange }: {
  photos: Photo[];
  interval: number;
  range: Range | null;
  markers: Marker[];
  onSeek: (photo: Photo) => void;
  onRange: (range: Range) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [hover, setHover] = useState<{ photo: Photo; x: number } | null>(null);
  const [drag, setDrag] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);

  const map = useMemo(() => {
    const first = dayOf(photos[0]);
    const byDay = new Map<number, Photo[]>();
    let low = 24, high = 0;
    for (const p of photos) {
      const n = daysBetween(first, dayOf(p));
      if (!byDay.has(n)) byDay.set(n, []);
      byDay.get(n)!.push(p);
      const hour = Math.floor(minuteOf(p) / 60);
      low = Math.min(low, hour);
      high = Math.max(high, hour + 1);
    }
    return { first, byDay, count: daysBetween(first, dayOf(photos[photos.length - 1])) + 1, low, high };
  }, [photos]);

  useEffect(() => {
    const watch = new ResizeObserver(([entry]) => setSize({ w: entry.contentRect.width, h: entry.contentRect.height }));
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);

  const span = (map.high - map.low) * 60;
  const column = size.w / map.count;
  const yOf = (minute: number) => ((minute - map.low * 60) / span) * size.h;
  const xOf = (day: string) => daysBetween(map.first, day) * column;

  useEffect(() => {
    const c = canvas.current!;
    const scale = window.devicePixelRatio || 1;
    c.width = Math.round(size.w * scale);
    c.height = Math.round(size.h * scale);
    const g = c.getContext("2d")!;
    g.scale(scale, scale);
    const gap = column > 8 ? 2 : column > 4 ? 1 : 0;
    for (const [n, list] of map.byDay) {
      const gaps = list.slice(1).map((p, i) => minuteOf(p) - minuteOf(list[i])).sort((a, b) => a - b);
      const usual = gaps[Math.floor(gaps.length / 2)] || interval;
      list.forEach((p, i) => {
        const at = minuteOf(p);
        const next = list[i + 1] ? minuteOf(list[i + 1]) : Infinity;
        // A stripe lasts until the next photo, unless photos are missing: then the gap shows.
        const length = Math.min(next - at, usual * 1.5, map.high * 60 - at);
        g.globalAlpha = p.hidden ? 0.18 : 1;
        g.fillStyle = p.color ?? "#888";
        g.fillRect(n * column, yOf(at), Math.max(1, column - gap), Math.max(1.5, (length / span) * size.h + 0.3));
      });
    }
  }, [map, size, interval]);

  const nearest = (x: number, y: number) => {
    const n = Math.max(0, Math.min(map.count - 1, Math.floor(x / column)));
    let day = n;
    for (let d = 0; d < map.count && !map.byDay.has(day); d++) day = map.byDay.has(n - d) ? n - d : n + d;
    const minute = map.low * 60 + (y / size.h) * span;
    const list = map.byDay.get(day)!;
    return list.reduce((best, p) => (Math.abs(minuteOf(p) - minute) < Math.abs(minuteOf(best) - minute) ? p : best));
  };
  const point = (e: React.PointerEvent) => {
    const r = box.current!.getBoundingClientRect();
    return { x: Math.max(0, Math.min(size.w - 0.01, e.clientX - r.left)), y: Math.max(0, Math.min(size.h - 0.01, e.clientY - r.top)) };
  };
  const toRange = (d: NonNullable<typeof drag>): Range => {
    const hour = (y: number) => map.low + (y / size.h) * (map.high - map.low);
    const from = Math.floor(hour(Math.min(d.y0, d.y1)));
    return {
      start: addDays(map.first, Math.floor(Math.min(d.x0, d.x1) / column)),
      end: addDays(map.first, Math.floor(Math.max(d.x0, d.x1) / column)),
      from_hour: from,
      to_hour: Math.max(from + 1, Math.ceil(hour(Math.max(d.y0, d.y1)))),
    };
  };
  const moved = drag && Math.hypot(drag.x1 - drag.x0, drag.y1 - drag.y0) > 6;
  const shown = moved && range ? toRange(drag) : range;

  const main = markers[markers.length - 1]?.photo;
  const onKey = (e: React.KeyboardEvent) => {
    if (!main) return;
    const i = photos.findIndex((p) => p.id === main.id);
    let target: Photo | undefined;
    if (e.key === "ArrowUp") target = photos[i - 1];
    else if (e.key === "ArrowDown") target = photos[i + 1];
    else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const step = e.key === "ArrowLeft" ? -1 : 1;
      let n = daysBetween(map.first, dayOf(main)) + step;
      while (n >= 0 && n < map.count && !map.byDay.has(n)) n += step;
      const at = minuteOf(main);
      target = map.byDay.get(n)?.reduce((b, p) => (Math.abs(minuteOf(p) - at) < Math.abs(minuteOf(b) - at) ? p : b));
    } else return;
    e.preventDefault();
    e.stopPropagation();
    if (target) onSeek(target);
  };

  const hourStep = map.high - map.low > 14 ? 6 : 3;
  const hourTicks = Array.from({ length: map.high - map.low + 1 }, (_, i) => map.low + i).filter((h) => h % hourStep === 0);
  const dayStep = [1, 2, 5, 7, 14, 30, 60, 90].find((s) => s * column >= 62) ?? 180;
  const dayTicks = size.w ? Array.from({ length: Math.ceil(map.count / dayStep) }, (_, i) => i * dayStep).filter((n) => size.w - n * column > 36) : [];
  const area = shown && {
    left: Math.max(0, xOf(shown.start)),
    right: Math.min(size.w, xOf(shown.end) + column),
    top: Math.max(0, yOf(shown.from_hour * 60)),
    bottom: Math.min(size.h, yOf(shown.to_hour * 60)),
  };

  return (
    <div className="grid">
      <div className="hours" aria-hidden="true">
        {hourTicks.map((h) => <span key={h} style={{ top: yOf(h * 60) }}>{h}:00</span>)}
      </div>
      <div
        ref={box}
        className="cells"
        role="slider"
        tabIndex={0}
        aria-label="Photo position. Left and right change the day, up and down change the time."
        aria-valuemin={0}
        aria-valuemax={photos.length - 1}
        aria-valuenow={main ? photos.findIndex((p) => p.id === main.id) : 0}
        aria-valuetext={main ? `${formatDay(dayOf(main))}, ${formatTime(main.taken_at)}` : undefined}
        onKeyDown={onKey}
        onPointerDown={(e) => {
          if (e.button) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          const { x, y } = point(e);
          setDrag({ x0: x, y0: y, x1: x, y1: y });
        }}
        onPointerMove={(e) => {
          const { x, y } = point(e);
          if (drag) setDrag({ ...drag, x1: x, y1: y });
          if (e.pointerType === "mouse") setHover({ photo: nearest(x, y), x });
        }}
        onPointerUp={() => {
          if (!drag) return;
          if (moved && range) onRange(toRange(drag));
          else onSeek(nearest(drag.x1, drag.y1));
          setDrag(null);
        }}
        onPointerCancel={() => setDrag(null)}
        onPointerLeave={() => setHover(null)}
      >
        <canvas ref={canvas} />
        {area && area.right > area.left && area.bottom > area.top && (
          <div className="selection" style={{ left: area.left, top: area.top, width: area.right - area.left, height: area.bottom - area.top }} />
        )}
        {size.w > 0 && markers.map(({ photo, label }) => (
          <div
            key={label ?? "playhead"}
            className="marker"
            style={{ left: xOf(dayOf(photo)), width: Math.max(4, column), top: yOf(minuteOf(photo)) }}
          >
            {label && <span className={xOf(dayOf(photo)) > size.w - 80 ? "flip" : ""}>{label}</span>}
          </div>
        ))}
        {hover && !moved && (
          <figure className="peek" style={{ left: Math.max(90, Math.min(size.w - 90, hover.x)) }}>
            <img src={thumbUrl(hover.photo.id)} alt="" />
            <figcaption>{formatDay(dayOf(hover.photo))}, {formatTime(hover.photo.taken_at)}{hover.photo.hidden ? ", hidden" : ""}</figcaption>
          </figure>
        )}
      </div>
      <div className="dates" aria-hidden="true">
        {dayTicks.map((n) => (
          <span key={n} style={{ left: n * column }}>
            {new Date(`${addDays(map.first, n)}T12:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}
          </span>
        ))}
      </div>
    </div>
  );
}
