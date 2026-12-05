// Number formats shared by the overview page and its map, so the same value reads the same.
export const num = (n: number) => n.toLocaleString("en-US");

// A similarity score as words. Thin or generated texts tie at exactly 100%, which a percentage
// reads as "identical business"; the label says "very close" and the exact value is in the score
// window. The thresholds are exported so the window can quote them.
export const CLOSENESS = {veryClose: 0.9, close: 0.6} as const;
export const closeness = (score: number) =>
    score >= CLOSENESS.veryClose ? "Very close" : score >= CLOSENESS.close ? "Close" : "Related";

// One decimal under 10% (so 1.8% and 2.6% stay apart), whole numbers above.
export const pct = (n: number, total: number) => {
    const p = total ? (n / total) * 100 : 0;
    return `${p < 10 ? p.toFixed(1) : Math.round(p)}%`;
};
