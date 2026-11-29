// Which incidents the Incidents page shows: today (from midnight on the viewer's clock), the last 7 days, or all.
export const RANGES = [{ value: "today", label: "Today" }, { value: "7d", label: "7 days" }, { value: "all", label: "All" }];

const localOffset = () => -new Date().getTimezoneOffset() * 60;

export function inRange(incident, range, now = Date.now() / 1000, offset = localOffset()) {
  if (range === "all") return true;
  const t = incident.detected_at;
  if (range === "7d") return now - t <= 7 * 86400;
  const midnight = Math.floor((now + offset) / 86400) * 86400 - offset;
  return t >= midnight;
}
