import { formatDay, formatLength, type Video } from "./api";

export function Videos({ videos, online, onDelete, onStart }: {
  videos: Video[]; online: boolean; onDelete?: (id: number) => void; onStart: () => void; // no onDelete for viewers
}) {
  if (!videos.length)
    return (
      <div className="blank">
        <h2>No videos yet</h2>
        <p>{onDelete ? "Choose the days and hours you want, then export." : "Finished videos appear here. Until then, play the photos in Timelapse."}</p>
        <button className="primary" onClick={onStart}>{onDelete ? "Make a video" : "Open Timelapse"}</button>
      </div>
    );
  return (
    <ul className="videos">
      {videos.map((v) => {
        const r = v.recipe, file = `/api/videos/${v.id}/file`;
        const waiting = v.status === "queued" || v.status === "running";
        return (
          <li key={v.id}>
            {v.status === "done" ? (
              <video src={file} controls preload="metadata" />
            ) : (
              <div className="pending" role="status">
                <b>{v.status === "failed" ? "Export failed" : v.status === "queued" ? "Waiting to start" : `Building ${Math.round(v.progress * 100)}%`}</b>
                {waiting && <progress value={v.progress} aria-label="Export progress" />}
              </div>
            )}
            <div className="about">
              <div>
                <h3>{r.start === r.end ? formatDay(r.start) : `${formatDay(r.start)} to ${formatDay(r.end)}`}</h3>
                <p>
                  {v.status === "done"
                    ? `${formatLength(v.seconds!)} from ${v.frames} photos, ${(v.size! / 1e6).toFixed(1)} MB`
                    : (v.error ?? (online && v.status === "queued"
                      ? "It starts when the office computer is on."
                      : "You can keep working while it builds."))}
                </p>
              </div>
              {v.status === "done" && <a className="button" href={`${file}?download=true`}>Download</a>}
              {onDelete && (online || v.status !== "running") && (
                <button className="quiet" onClick={() => confirm("Delete this video? Your photos are kept.") && onDelete(v.id)}>Delete</button>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
