// Five-step diverging mood scale (validated for color-vision deficiency, with
// the grey midpoint intentionally low-saturation). Mood is never shown by color
// alone: chips always carry the label.
export const MOOD_COLORS: Record<number, string> = {
  [-2]: "#24508F",
  [-1]: "#4F86DA",
  0: "#A3ABAF",
  1: "#E8913A",
  2: "#A84E0C",
};

export const PROCESSING_COLOR = "#B5BFC2";

export function moodColor(valence: number | null | undefined): string {
  return valence == null ? PROCESSING_COLOR : MOOD_COLORS[valence] ?? PROCESSING_COLOR;
}

export function moodChipStyle(valence: number | null | undefined): { background: string; color: string } {
  if (valence == null || valence === 0) return { background: "#EEF1F0", color: "#46535A" };
  return valence < 0
    ? { background: "#E3ECF8", color: "#1F3F70" }
    : { background: "#FBEEDF", color: "#7A3D0B" };
}

export function signed(v: number): string {
  return v > 0 ? `+${v}` : String(v);
}
