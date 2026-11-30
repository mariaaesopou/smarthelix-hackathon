// Number formats shared by the overview page and its map, so the same value reads the same.
export const num = (n: number) => n.toLocaleString("en-US");

// One decimal under 10% (so 1.8% and 2.6% stay apart), whole numbers above.
export const pct = (n: number, total: number) => {
    const p = total ? (n / total) * 100 : 0;
    return `${p < 10 ? p.toFixed(1) : Math.round(p)}%`;
};
