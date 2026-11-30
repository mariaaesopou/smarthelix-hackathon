import {useNavigate} from "react-router";
import type {AnalyticsCount} from "../api";
import {GREECE_VIEWBOX, REGION_PATHS} from "./greeceRegions";
import {num, pct} from "./numbers";

// Five blues, light to dark: one hue, steps far enough apart to tell, the lightest still
// clear of the white card (checked with the dataviz palette validator).
export const MAP_STEPS = ["#93b6f8", "#6a98f5", "#3b82f6", "#1d4ed8", "#1e3a8a"];

// Round a class boundary to a number people read easily: 3, 25, 90, 200, 350...
function nice(v: number): number {
    const step = v < 10 ? 1 : v < 50 ? 5 : v < 100 ? 10 : v < 1000 ? 50 : 500;
    return Math.max(step, Math.round(v / step) * step);
}

// Class boundaries on a square-root scale, so one big region (Attica) does not leave all the
// others in the lightest step.
export function mapBreaks(max: number): number[] {
    const breaks: number[] = [];
    for (const f of [0.2, 0.4, 0.6, 0.8]) {
        const b = nice(max * f * f);
        // Above 1 (the first class starts there) and rising; equal ones drop out.
        if (b > 1 && (!breaks.length || b > breaks[breaks.length - 1])) breaks.push(b);
    }
    return breaks;
}

// Classes always start at the lightest blue. With few profiles some boundaries round to the
// same number and drop out, so fewer (and only lighter) steps are used, and the legend shows
// just those.
export function stepOf(count: number, breaks: number[]): number {
    return breaks.filter((b) => count >= b).length;
}

// Greece by region, each shaded by its number of profiles. A click opens the search for that
// region. For keyboards and screen readers the list beside it carries the same counts and
// links, so the map itself is pointer-only.
export function RegionMap({
    items,
    total,
    active,
    onActive,
}: {
    items: AnalyticsCount[];
    total: number;
    active: string | null;
    onActive: (region: string | null) => void;
}) {
    const navigate = useNavigate();
    const counts = new Map(items.filter((i) => i.value).map((i) => [i.value!, i.count]));
    const max = Math.max(1, ...counts.values());
    const breaks = mapBreaks(max);
    const steps = MAP_STEPS.slice(0, breaks.length + 1);
    const legendColumns = {gridTemplateColumns: `repeat(${steps.length}, 1fr)`};
    const activeCount = active ? (counts.get(active) ?? 0) : null;
    // Regions with no profile at all (missing from the counts) are drawn grey, with their own key.
    const anyEmpty = Object.keys(REGION_PATHS).some((r) => !counts.has(r));

    return (
        <figure className="region-map">
            <p className="region-map-caption" aria-live="polite">
                {active ? (
                    <>
                        <strong>{active}</strong>{" "}
                        {activeCount
                            ? `${num(activeCount)} profiles, ${pct(activeCount, total)}`
                            : "no profiles yet"}
                    </>
                ) : (
                    "Darker regions have more profiles. Select one to see them."
                )}
            </p>
            <svg viewBox={GREECE_VIEWBOX} aria-hidden="true" onMouseLeave={() => onActive(null)}>
                {Object.entries(REGION_PATHS).map(([region, d]) => {
                    const count = counts.get(region) ?? 0;
                    return (
                        <path
                            key={region}
                            d={d}
                            className={`region-shape${count ? "" : " is-none"}`}
                            fill={count ? MAP_STEPS[stepOf(count, breaks)] : "var(--map-none)"}
                            onMouseEnter={() => onActive(region)}
                            onClick={count ? () => navigate(`/?region=${encodeURIComponent(region)}`) : undefined}
                        />
                    );
                })}
                {/* The highlighted region drawn again on top, so its outline is not hidden by a neighbour. */}
                {active && REGION_PATHS[active] && <path d={REGION_PATHS[active]} className="region-outline" />}
            </svg>
            <figcaption className="map-legend">
                <span className="map-legend-title">Profiles per region</span>
                <span className="map-legend-steps" style={legendColumns}>
                    {steps.map((c) => (
                        <span key={c} style={{background: c}} />
                    ))}
                </span>
                <span className="map-legend-labels" style={legendColumns}>
                    {steps.map((c, i) => (
                        <span key={c}>{i === 0 ? "1" : num(breaks[i - 1])}</span>
                    ))}
                </span>
                {anyEmpty && (
                    <span className="map-legend-none">
                        <span aria-hidden="true" /> No profiles yet
                    </span>
                )}
            </figcaption>
        </figure>
    );
}
