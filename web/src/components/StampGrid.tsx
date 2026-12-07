interface Props {
  count: number;
  goal: number;
  /** Highlights the most recently earned stamp. */
  highlightLast?: boolean;
}

/** Stamp board. Filled vs empty differs by symbol and border, not only by colour. */
export function StampGrid({ count, goal, highlightLast = false }: Props) {
  const safeGoal = Math.max(1, Math.min(goal, 50));
  const filled = Math.max(0, Math.min(count, safeGoal));
  return (
    <ol className="stamp-grid" aria-label={`스탬프 ${goal}개 중 ${count}개 모음`}>
      {Array.from({ length: safeGoal }, (_, i) => {
        const on = i < filled;
        const latest = highlightLast && on && i === filled - 1;
        return (
          <li
            key={i}
            className={`stamp${on ? " stamp-on" : ""}${latest ? " stamp-latest" : ""}`}
            aria-hidden="true"
          >
            {on ? "✓" : i + 1}
          </li>
        );
      })}
    </ol>
  );
}
