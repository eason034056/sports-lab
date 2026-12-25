const SUFFIX = /^(?:jr\.?|sr\.?|ii|iii|iv|v)$/i;

export function lastName(player: string): string {
  return (
    player
      .split(" ")
      .filter((word) => !SUFFIX.test(word))
      .at(-1) ?? player
  );
}
