import {useState, type CSSProperties, type ReactNode} from "react";
import {Link} from "react-router";
import {sectorLabel, sourceLabel, TYPE_LABELS, type AnalyticsCount, type ProfileType} from "../api";
import {useAnalytics} from "../hooks/analytics";
import {Icon} from "../components/ui";
import {RegionMap} from "../components/RegionMap";

const num = (n: number) => n.toLocaleString("en-US");
// One decimal under 10% (so 1.8% and 2.6% stay apart), whole numbers above.
const pct = (n: number, total: number) => {
    const p = total ? (n / total) * 100 : 0;
    return `${p < 10 ? p.toFixed(1) : Math.round(p)}%`;
};

// The overview of the directory (GET /analytics). Every bar links to the search with that
// filter, so a count is one click away from the profiles behind it.
export default function AnalyticsPage() {
    const {data, error, retry} = useAnalytics();
    // The region under the pointer, on the map or in the list: both show it.
    const [activeRegion, setActiveRegion] = useState<string | null>(null);

    return (
        <div className="analytics-page">
            <header className="analytics-head">
                <h1>Who's in the directory</h1>
                <p>Live profiles from both platforms; a business listed on both counts once. Select a bar to see its profiles.</p>
            </header>

            {error ? (
                <div className="card state-card error" role="alert">
                    <div className="state-icon">
                        <Icon path="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" size={26} />
                    </div>
                    <h2>{error.title}</h2>
                    <p>{error.detail}</p>
                    {error.canRetry && (
                        <div className="state-actions">
                            <button type="button" className="btn btn-outline" onClick={retry}>
                                <Icon path="M21 12a9 9 0 1 1-2.64-6.36M21 4v5h-5" size={14} /> Try again
                            </button>
                        </div>
                    )}
                </div>
            ) : !data ? (
                <AnalyticsSkeleton />
            ) : data.total === 0 ? (
                <div className="card state-card">
                    <h2>No profiles yet</h2>
                    <p>The directory fills up after the first sync from the two platforms. Run the sync, then come back here.</p>
                </div>
            ) : (
                <>
                    <section className="card analytics-overview" aria-label="Totals, profile types and sources">
                        <div className="analytics-total">
                            <span className="analytics-total-value">{num(data.total)}</span>
                            <span className="analytics-total-label">live profiles</span>
                        </div>
                        <div className="analytics-types">
                            <h2>Profile type</h2>
                            <TypeBar items={data.by_type} total={data.total} />
                        </div>
                        <div className="analytics-sources">
                            <h2>Source</h2>
                            <BarList
                                items={data.by_source}
                                total={data.total}
                                label={sourceLabel}
                                href={(v) => `/?source=${encodeURIComponent(v)}`}
                            />
                            <p className="analytics-note">
                                A business listed on both platforms counts under each, so these add up to more than{" "}
                                {num(data.total)}.
                            </p>
                        </div>
                    </section>

                    <section className="card analytics-regions" aria-labelledby="by-region">
                        <h2 id="by-region">Region</h2>
                        <div className="analytics-regions-body">
                            <RegionMap items={data.by_region} total={data.total} active={activeRegion} onActive={setActiveRegion} />
                            <BarList
                                items={data.by_region}
                                total={data.total}
                                label={(v) => v}
                                href={(v) => `/?region=${encodeURIComponent(v)}`}
                                active={activeRegion}
                                onActive={setActiveRegion}
                            />
                        </div>
                    </section>

                    <section className="card analytics-sectors" aria-labelledby="by-sector">
                        <h2 id="by-sector">Sector</h2>
                        <BarList
                            items={data.by_sector}
                            total={data.total}
                            label={sectorLabel}
                            href={(v) => `/?sector=${encodeURIComponent(v)}`}
                            className="bar-list-columns"
                        />
                    </section>
                </>
            )}
        </div>
    );
}

// Profile types as one bar split into parts, in the type colours the cards use. Each part
// prints its share when it is wide enough; the legend below names the parts and their counts.
function TypeBar({items, total}: {items: AnalyticsCount[]; total: number}) {
    const parts = items.filter((i): i is AnalyticsCount & {value: ProfileType} => !!i.value && i.value in TYPE_LABELS);
    return (
        <>
            <div className="type-bar">
                {parts.map((p) => {
                    const width = (p.count / total) * 100;
                    return (
                        <Link
                            key={p.value}
                            to={`/?type=${p.value}`}
                            className="type-bar-part"
                            data-type={p.value}
                            style={{flexGrow: p.count}}
                            aria-label={`${TYPE_LABELS[p.value]}: ${num(p.count)} profiles, ${pct(p.count, total)}. Show them`}
                        >
                            {width >= 9 && <span aria-hidden="true">{pct(p.count, total)}</span>}
                            <Tip>
                                {TYPE_LABELS[p.value]}: {num(p.count)} profiles, {pct(p.count, total)}
                            </Tip>
                        </Link>
                    );
                })}
            </div>
            <ul className="type-legend">
                {parts.map((p) => (
                    <li key={p.value} data-type={p.value}>
                        <span className="type-legend-key" aria-hidden="true" />
                        {TYPE_LABELS[p.value]} <strong>{num(p.count)}</strong>
                    </li>
                ))}
            </ul>
        </>
    );
}

// Ranked horizontal bars, longest first; the value sits at the tip of each bar. Profiles with
// the field empty come last, in grey, and are not a link (the search cannot filter on "empty").
function BarList({
    items,
    total,
    label,
    href,
    active = null,
    onActive,
    className = "",
}: {
    items: AnalyticsCount[];
    total: number;
    label: (value: string) => string;
    href: (value: string) => string;
    // Linked highlight (the region map): the row of `active` is marked, hover/focus reports back.
    active?: string | null;
    onActive?: (value: string | null) => void;
    className?: string;
}) {
    const known = items.filter((i) => i.value !== null);
    const empty = items.find((i) => i.value === null);
    const max = Math.max(1, ...items.map((i) => i.count));
    const bar = (count: number) => ({"--share": count / max}) as CSSProperties;

    return (
        <ul className={`bar-list ${className}`} onMouseLeave={onActive && (() => onActive(null))}>
            {known.map((i) => (
                <li key={i.value}>
                    <Link
                        to={href(i.value!)}
                        className={`bar-row${active === i.value ? " is-active" : ""}`}
                        onMouseEnter={onActive && (() => onActive(i.value))}
                        onFocus={onActive && (() => onActive(i.value))}
                        onBlur={onActive && (() => onActive(null))}
                        aria-label={`${label(i.value!)}: ${num(i.count)} profiles. Show them`}>
                        <span className="bar-name">{label(i.value!)}</span>
                        <span className="bar-track" aria-hidden="true">
                            <span className="bar" style={bar(i.count)} />
                            <span className="bar-value">{num(i.count)}</span>
                        </span>
                        <Tip>{pct(i.count, total)} of live profiles</Tip>
                    </Link>
                </li>
            ))}
            {empty && (
                <li>
                    <div className="bar-row is-empty">
                        <span className="bar-name">Not specified</span>
                        <span className="bar-track">
                            <span className="bar" style={bar(empty.count)} aria-hidden="true" />
                            <span className="bar-value">{num(empty.count)}</span>
                        </span>
                    </div>
                </li>
            )}
        </ul>
    );
}

// Shown on hover and keyboard focus of its bar.
function Tip({children}: {children: ReactNode}) {
    return (
        <span className="bar-tip" aria-hidden="true">
            {children}
        </span>
    );
}

function AnalyticsSkeleton() {
    return (
        <div aria-busy="true" aria-label="Loading the overview">
            <div className="card analytics-overview">
                <div className="skeleton" style={{width: 140, height: 56}} />
                <div className="skeleton" style={{flex: 1, height: 28, alignSelf: "end"}} />
            </div>
            <div className="analytics-grid">
                {[0, 1].map((c) => (
                    <div key={c} className="card">
                        {[90, 75, 62, 50, 41, 33].map((w) => (
                            <div key={w} className="skeleton" style={{width: `${w}%`, height: 10, margin: "14px 0"}} />
                        ))}
                    </div>
                ))}
            </div>
        </div>
    );
}
