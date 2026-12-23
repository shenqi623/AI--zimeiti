import { en } from "../i18n/en";
import type { TimelineBucket } from "../types/models";

const HOURS = Array.from({ length: 16 }, (_, i) => i + 7); // 07–22

export function Timeline({
  buckets,
  selectedHour,
  onSelectHour,
  nowHour,
}: {
  buckets: TimelineBucket[];
  selectedHour: number | null;
  onSelectHour: (hour: number | null) => void;
  nowHour: number;
}) {
  const byHour = new Map(buckets.map((b) => [b.hour, b]));

  return (
    <section className="timeline" aria-label="Day timeline">
      <div className="timeline-track">
        {HOURS.map((hour) => {
          const bucket = byHour.get(hour);
          const left = ((hour - 7) / 16) * 100;
          return (
            <div key={hour} className={`timeline-hour ${hour % 2 === 0 ? "tick" : ""}`}>
              {String(hour).padStart(2, "0")}:00
              {bucket && bucket.count > 0 ? (
                <div className="timeline-marker" style={{ left: `${left + 3}%` }}>
                  <button
                    type="button"
                    className={selectedHour === hour ? "active" : ""}
                    aria-pressed={selectedHour === hour}
                    aria-label={`${bucket.count} tasks at ${hour}:00`}
                    onClick={() =>
                      onSelectHour(selectedHour === hour ? null : hour)
                    }
                  >
                    {bucket.count}
                  </button>
                </div>
              ) : null}
            </div>
          );
        })}
        {nowHour >= 7 && nowHour <= 22 ? (
          <div
            className="timeline-now"
            style={{ left: `${((nowHour - 7 + 0.5) / 16) * 100}%` }}
            aria-hidden="true"
          >
            <span>{en.today.now}</span>
          </div>
        ) : null}
      </div>
    </section>
  );
}
