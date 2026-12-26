import { useEffect, useMemo, useRef, useState } from "react";
import { dayOf, daysBetween, formatLongDay, formatTime, imageUrl, thumbUrl, type Photo } from "./api";

const MAX_FRAMES = 600; // long selections are sampled, and still play at the right speed

export function Viewer({ photos, first, current, fps, onSeek, onHide }: {
  photos: Photo[]; // the selection, in order
  first: string; // first day of the project
  current: Photo;
  fps: number;
  onSeek: (photo: Photo) => void;
  onHide?: (photo: Photo) => void; // not for viewers
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const images = useRef(new Map<number, HTMLImageElement>());
  const [playing, setPlaying] = useState(false);
  const [loaded, setLoaded] = useState(0);

  const frames = useMemo(() => {
    if (photos.length <= MAX_FRAMES) return photos;
    return Array.from({ length: MAX_FRAMES }, (_, i) => photos[Math.floor((i * photos.length) / MAX_FRAMES)]);
  }, [photos]);
  const position = useMemo(() => {
    const i = frames.findIndex((f) => f.taken_at >= current.taken_at);
    return i < 0 ? Math.max(0, frames.length - 1) : i;
  }, [frames, current]);
  const ready = frames.length > 0 && loaded >= frames.length;

  useEffect(() => {
    let active = true;
    const wanted = new Set(frames.map((f) => f.id));
    for (const id of images.current.keys()) if (!wanted.has(id)) images.current.delete(id);
    const count = () => active && setLoaded(frames.filter((f) => images.current.get(f.id)?.complete).length);
    for (const frame of frames) {
      const { id } = frame;
      let img = images.current.get(id);
      if (!img) {
        img = new Image();
        img.src = thumbUrl(frame);
        images.current.set(id, img);
      }
      if (!img.complete) {
        img.addEventListener("load", count);
        img.addEventListener("error", count);
      }
    }
    count();
    return () => {
      active = false;
    };
  }, [frames]);

  useEffect(() => {
    let active = true;
    const draw = (img: HTMLImageElement) => {
      const c = canvas.current;
      if (!active || !c || !img.naturalWidth) return;
      const height = Math.round((1600 * img.naturalHeight) / img.naturalWidth);
      if (c.height !== height) c.height = height;
      c.getContext("2d")!.drawImage(img, 0, 0, 1600, height);
    };
    const load = (url: string) => {
      const img = new Image();
      img.onload = () => draw(img);
      img.src = url;
    };
    const small = images.current.get(current.id);
    if (small?.complete) draw(small);
    else load(thumbUrl(current));
    // Paused: swap in the full photo after a moment.
    const timer = playing ? undefined : setTimeout(() => load(imageUrl(current)), 150);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [current.id, playing]);

  const start = useRef(0);
  start.current = position;
  const seek = useRef(onSeek);
  seek.current = onSeek;
  useEffect(() => {
    if (!playing || !frames.length) return;
    const perFrame = (photos.length / fps / frames.length) * 1000;
    const from = start.current >= frames.length - 1 ? 0 : start.current;
    const began = performance.now();
    let request = requestAnimationFrame(function step(now) {
      const next = from + Math.floor(Math.max(0, now - began) / perFrame);
      seek.current(frames[Math.min(next, frames.length - 1)]);
      if (next >= frames.length - 1) setPlaying(false);
      else request = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(request);
  }, [playing, frames, fps, photos.length]);

  const step = (by: number) => {
    setPlaying(false);
    const next = frames[Math.max(0, Math.min(frames.length - 1, position + by))];
    if (next) onSeek(next);
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if ((e.target as HTMLElement).closest("input, select, textarea, button, a, [role=slider]") && e.key !== "h") return;
      if (e.key === " " && ready) setPlaying((p) => !p);
      else if (e.key === "ArrowLeft") step(-1);
      else if (e.key === "ArrowRight") step(1);
      else if (e.key === "h" && onHide && !playing) onHide(current);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  return (
    <div className="viewer">
      <div className="caption">
        <h2>{formatLongDay(dayOf(current))}</h2>
        <time>{formatTime(current.taken_at)}</time>
        <span>Day {daysBetween(first, dayOf(current)) + 1}</span>
      </div>
      <div className="stage">
        <canvas ref={canvas} width={1600} height={900} role="img" aria-label={`Site on ${formatLongDay(dayOf(current))} at ${formatTime(current.taken_at)}`} />
      </div>
      <div className="transport">
        <button className="play" onClick={() => setPlaying(!playing)} disabled={!ready} title="Space">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d={playing ? "M3 2h4v12H3zM9 2h4v12H9z" : "M3 1.5 14 8 3 14.5z"} /></svg>
          {!frames.length ? "Nothing selected" : !ready ? `Loading ${Math.round((loaded / frames.length) * 100)}%` : playing ? "Pause" : "Play"}
        </button>
        <input
          type="range"
          aria-label="Position in the video"
          min={0}
          max={Math.max(0, frames.length - 1)}
          value={position}
          disabled={!frames.length}
          onChange={(e) => {
            setPlaying(false);
            onSeek(frames[Number(e.target.value)]);
          }}
        />
        {onHide && (
          <button onClick={() => onHide(current)} disabled={playing || current.flag === "unreadable"} title="H">
            {current.hidden ? "Show in video" : "Hide from video"}
          </button>
        )}
      </div>
    </div>
  );
}
