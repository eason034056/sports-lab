export function formatAmericanOdds(odds: number | null): string {
  if (odds === null || !Number.isFinite(odds)) {
    return "—";
  }
  const rounded = Math.trunc(odds);
  if (rounded > 0) {
    return `+${rounded}`;
  }
  return String(rounded);
}
