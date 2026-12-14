interface SparklineProps {
  readonly values: readonly number[];
  /** Accessible summary; the sparkline is decorative without it. */
  readonly label?: string;
  readonly className?: string;
}

const WIDTH = 120;
const HEIGHT = 32;
const PAD = 2;

/**
 * Tiny server-renderable trend line for stat tiles. No axes or tooltip on
 * purpose: the tile's number carries the value, this only shows the shape.
 */
export function Sparkline({ values, label, className = '' }: SparklineProps) {
  if (values.length < 2) return null;
  const max = Math.max(...values);
  const min = Math.min(...values);
  const range = max - min || 1;
  const step = (WIDTH - PAD * 2) / (values.length - 1);
  const points = values.map((value, index) => {
    const x = PAD + index * step;
    const y = HEIGHT - PAD - ((value - min) / range) * (HEIGHT - PAD * 2);
    return [x, y] as const;
  });
  const line = points.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const area = `${PAD},${HEIGHT - PAD} ${line} ${(WIDTH - PAD).toFixed(1)},${HEIGHT - PAD}`;

  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      preserveAspectRatio="none"
      className={`text-accent h-8 w-full overflow-visible ${className}`}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      <polygon points={area} className="fill-current opacity-10" />
      <polyline
        points={line}
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinejoin="round"
        strokeLinecap="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
