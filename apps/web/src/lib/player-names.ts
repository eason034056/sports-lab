const SUFFIX = /^(?:jr\.?|sr\.?|ii|iii|iv|v)$/i;

export function lastName(player: string): string {
  return (
    player
      .split(" ")
      .filter((word) => !SUFFIX.test(word))
      .at(-1) ?? player
  );
}

/** A form of the name that anyone can type: no accents, apostrophes, or dots. */
export function foldName(name: string): string {
  return name
    .normalize("NFD")
    .replace(/[\p{M}'’.]/gu, "")
    .replace(/[\s-]+/g, " ")
    .trim()
    .toLowerCase();
}
