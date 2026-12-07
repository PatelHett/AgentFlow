/** "5 min ago", "in 1 h", "in 2 d": coarse, for lists. An unreadable time is an empty string. */
export function relativeTime(iso: string, now: Date): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const seconds = Math.round((then - now.getTime()) / 1000);
  const size = Math.abs(seconds);
  let amount: string;
  if (size < 60) return seconds < 0 ? "just now" : "in under a minute";
  if (size < 3600) amount = `${String(Math.floor(size / 60))} min`;
  else if (size < 86_400) amount = `${String(Math.floor(size / 3600))} h`;
  else amount = `${String(Math.floor(size / 86_400))} d`;
  return seconds < 0 ? `${amount} ago` : `in ${amount}`;
}
