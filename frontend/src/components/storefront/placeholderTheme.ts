export interface PlaceholderVisual {
  surfaceClass: string;
  badgeClass: string;
  accentStroke: string;
  monogram: string;
}

const PALETTES: Array<{
  surfaceClass: string;
  badgeClass: string;
  accentStroke: string;
}> = [
  {
    surfaceClass: "from-amber-50 via-orange-50/70 to-rose-50",
    badgeClass: "bg-white/90 text-amber-900 ring-amber-900/10",
    accentStroke: "#d97706",
  },
  {
    surfaceClass: "from-sky-50 via-indigo-50/70 to-slate-100",
    badgeClass: "bg-white/90 text-sky-900 ring-sky-900/10",
    accentStroke: "#0284c7",
  },
  {
    surfaceClass: "from-emerald-50 via-teal-50/70 to-stone-100",
    badgeClass: "bg-white/90 text-emerald-900 ring-emerald-900/10",
    accentStroke: "#059669",
  },
  {
    surfaceClass: "from-rose-50 via-red-50/70 to-stone-100",
    badgeClass: "bg-white/90 text-rose-900 ring-rose-900/10",
    accentStroke: "#dc2626",
  },
  {
    surfaceClass: "from-stone-100 via-zinc-100 to-neutral-200/70",
    badgeClass: "bg-white/90 text-slate-800 ring-slate-900/10",
    accentStroke: "#475569",
  },
];

function hashSeed(input: string): number {
  let hash = 0;
  for (let i = 0; i < input.length; i += 1) {
    hash = (hash * 31 + input.charCodeAt(i)) >>> 0;
  }
  return hash;
}

export function getPlaceholderVisual(
  category: string | null,
  productName: string
): PlaceholderVisual {
  const source = (category?.trim() || productName.trim() || "Catalog").toLowerCase();
  const palette = PALETTES[hashSeed(source) % PALETTES.length];
  const words = (category?.trim() || productName.trim() || "KA")
    .split(/\s+/)
    .filter(Boolean);
  const monogram =
    words.length >= 2
      ? `${words[0][0]}${words[1][0]}`.toUpperCase()
      : source.slice(0, 2).toUpperCase();

  return {
    ...palette,
    monogram,
  };
}
