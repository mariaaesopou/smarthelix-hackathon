import {useEffect, useRef, useState} from "react";
import {Link, Outlet, useLocation, useParams} from "react-router";
import {TYPE_LABELS} from "../api";
import {loadProfile, PER_PAGE, TYPES, useClusters, useProfileSearch} from "../hooks/profiles";
import {Icon, Meta, PillList, SourceBadge, TypePill} from "../components/ui";
import {useBrowseTransition} from "../hooks/browseTransition";
import type {ProfileOutletContext} from "./ProfilePage";
import {useCompactSearch, useHideOnScroll} from "../hooks/compactSearch";
import {useModalSheet} from "../hooks/modalSheet";
import SearchFilters from "../components/SearchFilters";
import {nextTrail, TrailPanel, trailCurrent, type Trail, type TrailProfile, type TrailVia} from "../components/Trail";
import Pagination from "../components/Pagination";
import {num} from "../components/numbers";

// Browse view: full-width search bar on top. With no profile open the listings fill a grid;
// opening one eases the grid into a left column and shows the profile on the right.
export default function SearchPage() {
    const {
        q,
        type,
        filters,
        activeFilterCount,
        page,
        lastPage,
        totalPages,
        result,
        error,
        loading,
        updateParams,
        clearFilters,
        clearAll,
        handleSubmit,
        retry,
    } = useProfileSearch();
    const {search} = useLocation();
    const listRef = useRef<HTMLDivElement>(null);
    const {id: openId} = useParams();
    const {go, linkHandler} = useBrowseTransition(listRef, openId, loading ? null : result);
    const {isCompact, expand} = useCompactSearch(listRef);
    const {clusters, failed: clustersFailed, retry: retryClusters} = useClusters();
    // Set when a profile is opened from "Similar profiles" or "Potential partners".
    const [trail, setTrail] = useState<Trail | null>(null);
    // Only while its profile is the open one (e.g. not after the Back button moved elsewhere),
    // and only with somewhere to go back to: walking back to the first stop leaves a single one.
    const activeTrail = trail && trail.steps.length > 1 && openId === trailCurrent(trail).id ? trail : null;
    const clearTrail = () => setTrail(null);
    // Small screens: the filter dropdowns stay folded until "Filters" is pressed.
    const [filtersOpen, setFiltersOpen] = useState(false);
    // Phones: the search bar slides away while scrolling down (not while a sheet is open).
    const barHidden = useHideOnScroll(!filtersOpen && !openId);
    const sideRef = useRef<HTMLElement>(null);
    // Phones: the profile sheet is modal while open.
    useModalSheet(sideRef, !!openId, "Profile");

    // The phone's Back gesture (and Escape) closes the filter sheet instead of leaving the page.
    // CloseWatcher stacks, so an open dropdown list still closes first.
    useEffect(() => {
        if (!filtersOpen) return;
        type Watcher = {onclose: (() => void) | null; destroy: () => void};
        const CW = (window as unknown as {CloseWatcher?: new () => Watcher}).CloseWatcher;
        if (CW) {
            const watcher = new CW();
            watcher.onclose = () => setFiltersOpen(false);
            return () => watcher.destroy();
        }
        const onKey = (e: KeyboardEvent) => {
            // An open dropdown list takes Escape first; only the next Escape closes the sheet.
            if (e.key !== "Escape" || document.querySelector(":popover-open")) return;
            setFiltersOpen(false);
        };
        window.addEventListener("keydown", onKey);
        return () => window.removeEventListener("keydown", onKey);
    }, [filtersOpen]);

    // A new profile in the phone sheet starts at its top.
    useEffect(() => {
        sideRef.current?.scrollTo({top: 0});
    }, [openId]);
    // Skeletons only before the first results; later searches keep the old list, dimmed,
    // so the page does not collapse and grow back on every change.
    const firstLoad = loading && !result;
    const refreshing = loading && !!result;

    return (
        <section
            className={`browse-page${filtersOpen ? " filters-open" : ""}${barHidden ? " bar-hidden" : ""}`}
        >
            <div className="search-top">
                {/* Small screens: dims the page behind the filter sheet; a tap closes it. Inside
                    search-top, so it shares a layer with the sheet and stays below it. */}
                {filtersOpen && <div className="sheet-backdrop" onClick={() => setFiltersOpen(false)} aria-hidden="true" />}
                {/* The search box is the visible headline; the heading is for screen readers. */}
                <h1 className="sr-only">Find the right partner</h1>

                <div className="card filters-card search-toolbar">
                    <form key={q} role="search" className="search-row" onSubmit={handleSubmit}>
                        <div className="search-input-wrap">
                            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true">
                                <circle cx="11" cy="11" r="7" />
                                <path d="m20 20-3.5-3.5" />
                            </svg>
                            <input
                                name="q"
                                type="search"
                                enterKeyHint="search"
                                className="search-input"
                                defaultValue={q}
                                placeholder="Name, skill, service or region"
                                aria-label="Search profiles"
                            />
                        </div>
                        <button type="submit" className="btn">
                            Search
                        </button>
                    </form>

                    <div className="filters-second-row">
                        <span className="filter-label profile-type-label">Profile type</span>
                        <div className="toggle-group" role="group" aria-label="Filter by profile type">
                            <button
                                type="button"
                                className={`btn-toggle${type === undefined ? " active" : ""}`}
                                aria-pressed={type === undefined}
                                onClick={() => updateParams({type: undefined})}
                            >
                                All
                            </button>
                            {TYPES.map((t) => (
                                <button
                                    key={t}
                                    type="button"
                                    className={`btn-toggle${type === t ? " active" : ""}`}
                                    data-type={t}
                                    aria-pressed={type === t}
                                    onClick={() => updateParams({type: t})}
                                >
                                    {TYPE_LABELS[t]}
                                </button>
                            ))}
                        </div>
                    </div>

                    {/* Shown when the dropdowns are folded: in the compact bar, and on small screens. */}
                    <button
                        type="button"
                        className="btn btn-sm btn-outline filters-toggle"
                        onClick={() => (isCompact() ? expand() : setFiltersOpen(!filtersOpen))}
                        // Folded into the compact bar the filters are hidden, even if they were open.
                        // compactSearch.ts keeps this in step when the bar folds between renders.
                        aria-expanded={!isCompact() && filtersOpen}
                        data-filters-open={filtersOpen}
                    >
                        Filters{activeFilterCount > 0 && <span className="filters-toggle-count">{activeFilterCount}</span>}
                    </button>

                    <p className={`results-count${refreshing ? " is-refreshing" : ""}`} aria-live="polite">
                        {error && !loading ? "No results" : !result ? "Searching…" : (
                            <>
                                <strong>{num(result.total)}</strong> {result.total === 1 ? "profile" : "profiles"} found
                            </>
                        )}
                    </p>

                    <SearchFilters
                        filters={filters}
                        activeFilterCount={activeFilterCount}
                        skillSuggestions={skillSuggestions(result?.items.flatMap((p) => p.skills) ?? [])}
                        clusters={clusters}
                        clustersFailed={clustersFailed}
                        onRetryClusters={retryClusters}
                        sheetOpen={filtersOpen}
                        onChange={updateParams}
                        onClear={clearFilters}
                        onDone={() => setFiltersOpen(false)}
                        resultCount={loading ? null : (result?.total ?? null)}
                    />
                </div>
            </div>

            <div className={`browse${openId ? " is-open" : ""}`}>
                <div className="browse-list" ref={listRef}>
                    {activeTrail && (
                        <TrailPanel
                            trail={activeTrail}
                            search={search}
                            currentInList={!!result?.items.some((p) => p.id === trailCurrent(activeTrail).id)}
                            // Back to stop i: the trail ends there (at the start it is not needed any more).
                            onJump={(i) => {
                                const id = activeTrail.steps[i].profile.id;
                                return linkHandler({pathname: `/profiles/${id}`, search}, id, () =>
                                    setTrail(i === 0 ? null : {steps: activeTrail.steps.slice(0, i + 1)}),
                                );
                            }}
                        />
                    )}
                    {firstLoad && <SkeletonList />}

                    {error && !loading && (
                        <div className="card state-card error" role="alert">
                            <div className="state-icon">
                                <Icon path="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" size={26} />
                            </div>
                            <h2>{error.title}</h2>
                            <p>{error.detail}</p>
                            <div className="state-actions">
                                {error.canRetry && (
                                    <button type="button" className="btn btn-outline" onClick={retry}>
                                        <Icon path="M21 12a9 9 0 1 1-2.64-6.36M21 4v5h-5" size={14} /> Try again
                                    </button>
                                )}
                                {error.tooDeep && (
                                    <button type="button" className="btn btn-outline" onClick={() => updateParams({page: 1})}>
                                        Go to the first page
                                    </button>
                                )}
                                {/* A refused search (400): the message says to remove filters, so offer that. */}
                                {!error.canRetry && !error.tooDeep && activeFilterCount > 0 && (
                                    <button type="button" className="btn btn-outline" onClick={clearFilters}>
                                        Clear filters
                                    </button>
                                )}
                            </div>
                        </div>
                    )}

                    {result && !firstLoad && !error && (
                        <div className={`results${refreshing ? " is-refreshing" : ""}`} aria-busy={refreshing}>
                            {result.items.length === 0 ? (
                                <div className="card state-card">
                                    <div className="state-icon">
                                        <Icon path="M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-3.5-3.5" size={26} />
                                    </div>
                                    <h2>No profiles match your search</h2>
                                    <p>
                                        {activeFilterCount > 0
                                            ? "Try removing a filter or using fewer words."
                                            : "Try fewer words or a different profile type."}
                                    </p>
                                    <button type="button" className="btn btn-outline" onClick={clearAll}>
                                        Clear search and filters
                                    </button>
                                </div>
                            ) : (
                                <ul className="profile-list">
                                    {result.items.map((p, i) => {
                                        // Clicking the open listing again closes it.
                                        const isOpen = p.id === openId;
                                        return (
                                            <li key={p.id}>
                                                <article
                                                    className={`card profile-card${isOpen ? " active" : ""}`}
                                                    data-card-id={p.id}
                                                    data-type={p.type}
                                                    // Start loading on hover, so opening has the data ready.
                                                    onPointerEnter={() => void loadProfile(p.id).catch(() => undefined)}
                                                    onFocus={() => void loadProfile(p.id).catch(() => undefined)}
                                                    aria-labelledby={`card-${p.id}`}
                                                    style={{animationDelay: `${Math.min(i, 10) * 40}ms`}}
                                                >
                                                    <div className="profile-card-top">
                                                        <h2 className="profile-card-name" id={`card-${p.id}`}>{p.name}</h2>
                                                        <TypePill type={p.type} />
                                                    </div>
                                                    <Meta sector={p.sector} region={p.region} />
                                                    {/* Summary: clamped to two lines, full text on hover. */}
                                                    <p className="profile-card-desc" title={p.description}>
                                                        {p.description}
                                                    </p>
                                                    {p.skills.length > 0 && <PillList items={p.skills} max={4} />}
                                                    <div className="profile-card-footer">
                                                        <div className="source-badges" aria-label="Sources">
                                                            {p.sources.map((s) => (
                                                                <SourceBadge key={s} name={s} />
                                                            ))}
                                                        </div>
                                                        {/* Its ::after stretches over the card, so the whole card stays clickable. */}
                                                        <Link
                                                            to={{pathname: isOpen ? "/" : `/profiles/${p.id}`, search}}
                                                            onClick={linkHandler(
                                                                {pathname: isOpen ? "/" : `/profiles/${p.id}`, search},
                                                                isOpen ? undefined : p.id,
                                                                clearTrail,
                                                            )}
                                                            className="btn btn-sm btn-outline card-action"
                                                            aria-current={isOpen ? "page" : undefined}
                                                            aria-label={`${isOpen ? "Close details for" : "View details for"} ${p.name}`}
                                                        >
                                                            {isOpen ? "Close details" : "View details"}
                                                        </Link>
                                                    </div>
                                                </article>
                                            </li>
                                        );
                                    })}
                                </ul>
                            )}

                            {result.total > 0 && (
                                <Pagination
                                    page={page}
                                    lastPage={lastPage}
                                    totalPages={totalPages}
                                    total={result.total}
                                    perPage={PER_PAGE}
                                    onChange={(n) => {
                                        updateParams({page: n});
                                        listRef.current?.scrollTo({top: 0});
                                        window.scrollTo({top: 0});
                                    }}
                                />
                            )}
                        </div>
                    )}
                </div>

                {openId && (
                    <aside className="browse-side" ref={sideRef}>
                        {/* Small screens: the profile is a full-screen sheet; this bar leads back. */}
                        <div className="sheet-bar">
                            <Link
                                to={{pathname: "/", search}}
                                className="sheet-back"
                                onClick={linkHandler({pathname: "/", search}, undefined, clearTrail)}
                            >
                                <Icon path="M15 18l-6-6 6-6" size={18} />
                                Results
                            </Link>
                        </div>
                        {activeTrail && (
                            <div className="trail-in-sheet">
                                <TrailPanel
                                    trail={activeTrail}
                                    search={search}
                                    currentInList={false}
                                    onJump={(i) => {
                                        const id = activeTrail.steps[i].profile.id;
                                        return linkHandler({pathname: `/profiles/${id}`, search}, id, () =>
                                            setTrail(i === 0 ? null : {steps: activeTrail.steps.slice(0, i + 1)}),
                                        );
                                    }}
                                />
                            </div>
                        )}
                        {/* The profile's close button animates back to the grid through this context. */}
                        <Outlet
                            context={
                                {
                                    closeProfile: () => void go({pathname: "/", search}, undefined, clearTrail),
                                    // From a panel of `from`: open the target and extend the trail.
                                    openRecommendation: (target: TrailProfile, from: TrailProfile, via: TrailVia) =>
                                        void go({pathname: `/profiles/${target.id}`, search}, target.id, () =>
                                            setTrail((t) => nextTrail(t, from, target, via)),
                                        ),
                                    // A cluster tag: close the profile and list that cluster only.
                                    showCluster: (cluster: number) =>
                                        void go({pathname: "/", search: `?cluster=${cluster}`}, undefined, clearTrail),
                                } satisfies ProfileOutletContext
                            }
                        />
                    </aside>
                )}
            </div>
        </section>
    );
}

function SkeletonList() {
    return (
        <ul className="profile-list" aria-busy="true" aria-label="Loading profiles">
            {Array.from({length: 4}, (_, i) => (
                <li key={i} className="card skeleton-card">
                    <div className="skeleton" style={{width: "60%", height: 22}} />
                    <div className="skeleton" style={{width: "40%", height: 14}} />
                    <div className="skeleton" style={{width: "100%", height: 40}} />
                </li>
            ))}
        </ul>
    );
}

// Unique skills of the current results, alphabetical, as suggestions for the skill filter.
function skillSuggestions(skills: string[]): string[] {
    return [...new Set(skills)].sort((a, b) => a.localeCompare(b));
}
