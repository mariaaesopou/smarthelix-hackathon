import {num} from "./numbers";

interface Props {
    page: number;
    // Last page the user can open (the API caps how deep it pages).
    lastPage: number;
    // All pages the results would fill, including those past lastPage.
    totalPages: number;
    total: number;
    perPage: number;
    onChange: (page: number) => void;
}

// "Showing 11–20 of 134" with Previous, numbered pages and Next.
export default function Pagination({page, lastPage, totalPages, total, perPage, onChange}: Props) {
    const first = (page - 1) * perPage + 1;
    const last = Math.min(page * perPage, total);

    return (
        <nav className="pagination" aria-label="Result pages">
            <p className="pagination-summary">
                Showing <strong>{num(first)}–{num(last)}</strong> of <strong>{num(total)}</strong>
            </p>

            {lastPage > 1 && (
                <div className="pagination-pages">
                    <button
                        type="button"
                        className="page-btn"
                        disabled={page <= 1}
                        onClick={() => onChange(page - 1)}
                        aria-label="Previous page"
                    >
                        ‹
                    </button>
                    {pageNumbers(page, lastPage).map((n, i) =>
                        n === null ? (
                            <span key={`gap-${i}`} className="page-gap" aria-hidden="true">
                                …
                            </span>
                        ) : (
                            <button
                                key={n}
                                type="button"
                                className={`page-btn${n === page ? " active" : ""}`}
                                aria-current={n === page ? "page" : undefined}
                                aria-label={`Page ${n}`}
                                onClick={() => onChange(n)}
                            >
                                {n}
                            </button>
                        ),
                    )}
                    <button
                        type="button"
                        className="page-btn"
                        disabled={page >= lastPage}
                        onClick={() => onChange(page + 1)}
                        aria-label="Next page"
                    >
                        ›
                    </button>
                </div>
            )}

            {lastPage < totalPages && page === lastPage && (
                <p className="pagination-note">Add a word or a filter to see more results.</p>
            )}
        </nav>
    );
}

// The first, the last and two around the current page, with null where pages are skipped:
// 1 … 4 5 [6] 7 8 … 20
export function pageNumbers(page: number, lastPage: number): (number | null)[] {
    const wanted = new Set([1, lastPage, page - 2, page - 1, page, page + 1, page + 2]);
    const sorted = [...wanted].filter((n) => n >= 1 && n <= lastPage).sort((a, b) => a - b);
    const out: (number | null)[] = [];
    for (const n of sorted) {
        const prev = out[out.length - 1];
        if (typeof prev === "number" && n - prev > 1) out.push(null);
        out.push(n);
    }
    return out;
}
