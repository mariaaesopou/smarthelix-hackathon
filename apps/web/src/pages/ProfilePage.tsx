import {useEffect, useRef, useState, type MouseEvent, type ReactNode} from "react";
import {Link, useLocation, useNavigate, useOutletContext, useParams} from "react-router";
import {sourceLabel, type Recommendation} from "../api";
import {
    formatDate,
    initials,
    usePartners,
    useProfile,
    useSimilarProfiles,
} from "../hooks/profiles";
import {closeness} from "../components/numbers";
import {Icon, Meta, PillList, TypePill} from "../components/ui";
import type {TrailProfile, TrailVia} from "../components/Trail";

// Given by SearchPage, so closing and opening profiles from here animate like the list does.
export interface ProfileOutletContext {
    closeProfile: () => void;
    openRecommendation: (target: TrailProfile, from: TrailProfile, via: TrailVia) => void;
    showCluster: (cluster: number) => void;
}

// Plain clicks run the animated version; ctrl/cmd-click, middle-click etc. stay normal links.
function animatedClick(action: () => void) {
    return (event: MouseEvent<HTMLAnchorElement>) => {
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        action();
    };
}

// Detail panel shown in the right column of the browse view.
// Fills the column; a long profile scrolls inside the card.
export default function ProfilePage() {
    const {id = ""} = useParams();
    const {search} = useLocation();
    const {profile, error, retry} = useProfile(id);
    const navigate = useNavigate();

    // A merged id loads its survivor (the API answers 307 and fetch follows it). Put the
    // survivor's id in the address bar, replacing the old entry, so shared links and Back
    // use the right id.
    useEffect(() => {
        if (profile && profile.id !== id) {
            navigate({pathname: `/profiles/${profile.id}`, search}, {replace: true});
        }
    }, [profile, id, search, navigate]);
    const {closeProfile, openRecommendation, showCluster} = useOutletContext<ProfileOutletContext>();
    const onClose = animatedClick(closeProfile);
    const ref = useRef<HTMLDivElement>(null);

    if (error) {
        return (
            <div ref={ref} className="card state-card error" role="alert">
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
                    <Link to={{pathname: "/", search}} className="btn btn-outline" onClick={onClose}>
                        Close
                    </Link>
                </div>
            </div>
        );
    }

    if (!profile) {
        return (
            <div ref={ref} className="card skeleton-card" aria-busy="true">
                <div className="skeleton" style={{width: 40, height: 40, borderRadius: 6}} />
                <div className="skeleton" style={{width: "60%", height: 24}} />
                <div className="skeleton" style={{width: "40%", height: 14}} />
                <div className="skeleton" style={{width: "100%", height: 60}} />
            </div>
        );
    }

    return (
        <div ref={ref} className="card detail">
            <header className="detail-head">
                <div className="avatar" data-type={profile.type} aria-hidden="true">
                    {initials(profile.name)}
                </div>
                <div className="detail-title">
                    <div className="detail-name-row">
                        <h1>{profile.name}</h1>
                        <TypePill type={profile.type} />
                    </div>
                    <Meta sector={profile.sector} region={profile.region} />
                    {/* The ML clustering group; clicking lists every profile in it. */}
                    {profile.cluster && (
                        <Link
                            to={{pathname: "/", search: `?cluster=${profile.cluster.id}`}}
                            className="cluster-tag"
                            title="Show every profile in this cluster"
                            onClick={animatedClick(() => showCluster(profile.cluster!.id))}
                        >
                            <Icon path="M12 3 3 8l9 5 9-5-9-5zM3 13l9 5 9-5M3 17.5l9 5 9-5" size={12} />
                            <span className="cluster-tag-key">Cluster</span>
                            <span className="cluster-tag-label">{profile.cluster.label}</span>
                        </Link>
                    )}
                </div>
                <div className="detail-actions">
                    {profile.website && (
                        <a href={profile.website} target="_blank" rel="noreferrer" className="btn btn-sm">
                            Website ↗
                        </a>
                    )}
                    {/* The listing on the platform it was imported from (one per source after a merge). */}
                    {profile.sources.map((s) => (
                        <a
                            key={s.original_url}
                            href={s.original_url}
                            target="_blank"
                            rel="noreferrer"
                            className="btn btn-sm btn-outline"
                            title={`Open the original listing on ${sourceLabel(s.name)}`}
                        >
                            View on {sourceLabel(s.name)} ↗
                        </a>
                    ))}
                    <Link to={{pathname: "/", search}} className="detail-close" aria-label="Close profile" onClick={onClose}>
                        <Icon path="M18 6 6 18M6 6l12 12" size={14} />
                    </Link>
                </div>
            </header>

            <p className="detail-description">{profile.description}</p>

            <dl className="detail-sections">
                <Row title="Skills">
                    {profile.skills.length > 0 ? <PillList items={profile.skills} /> : <Empty />}
                </Row>
                <Row title="Services">
                    <TextList items={profile.services} />
                </Row>
                <Row title="Looking for">
                    <TextList items={profile.needs} />
                </Row>
            </dl>

            <RecommendationsPanel
                id={profile.id}
                kind="similar"
                title="Similar profiles"
                empty="No similar profiles yet."
                search={search}
                onOpen={(target) => openRecommendation(target, profile, "similar")}
            />
            <RecommendationsPanel
                id={profile.id}
                kind="partners"
                title="Potential partners"
                empty={profile.needs.length > 0 ? "No partners found yet." : "No needs listed, so no partners to suggest."}
                search={search}
                onOpen={(target) => openRecommendation(target, profile, "partners")}
            />

            <footer className="detail-footer">
                <span>
                    Languages: <TextList items={profile.languages.map((l) => l.toUpperCase())} />
                </span>
                <span>Updated {formatDate(profile.updated_at)}</span>
            </footer>
        </div>
    );
}

// Shown at first; the rest behind "Show all".
const SHOWN = 4;

type Kind = "similar" | "partners";

// One list of ML recommendations: potential partners (with why each one matches) or
// similar profiles. Each row opens that profile.
function RecommendationsPanel({
    id,
    kind,
    title,
    empty,
    search,
    onOpen,
}: {
    id: string;
    kind: Kind;
    title: string;
    empty: string;
    search: string;
    onOpen: (target: Recommendation["profile"]) => void;
}) {
    // kind is fixed for each panel, so the same hook runs on every render.
    const {items, failed, retry} = kind === "partners" ? usePartners(id) : useSimilarProfiles(id);
    const [showAll, setShowAll] = useState(false);
    // A different profile starts collapsed again.
    const [shownFor, setShownFor] = useState(id);
    if (shownFor !== id) {
        setShownFor(id);
        setShowAll(false);
    }
    const headingId = `${kind}-heading`;

    let body: ReactNode;
    if (failed) {
        body = (
            <p className="panel-error" role="alert">
                <Icon path="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" size={14} />
                <span>Couldn't load {title.toLowerCase()}.</span>
                <button type="button" className="text-link" onClick={retry}>
                    Try again
                </button>
            </p>
        );
    } else if (!items) {
        body = (
            <ul className="similar-list" aria-busy="true" aria-label={`Loading ${title.toLowerCase()}`}>
                {Array.from({length: 2}, (_, i) => (
                    <li key={i} className="similar-item similar-skeleton">
                        <div className="skeleton" style={{width: 30, height: 30}} />
                        <div style={{flex: 1, display: "grid", gap: 6}}>
                            <div className="skeleton" style={{width: "55%", height: 13}} />
                            <div className="skeleton" style={{width: "35%", height: 11}} />
                        </div>
                    </li>
                ))}
            </ul>
        );
    } else if (items.length === 0) {
        body = <p className="empty-note">{empty}</p>;
    } else {
        const shown = showAll ? items : items.slice(0, SHOWN);
        body = (
            <>
                <ul className={`similar-list${kind === "partners" ? " partner-list" : ""}`}>
                    {shown.map((r) => (
                        <RecommendationItem key={r.profile.id} item={r} kind={kind} search={search} onOpen={onOpen} />
                    ))}
                </ul>
                {items.length > SHOWN && (
                    <button type="button" className="text-link similar-more" onClick={() => setShowAll(!showAll)}>
                        {showAll ? "Show fewer" : `Show all ${items.length}`}
                    </button>
                )}
            </>
        );
    }

    return (
        <section className="similar" aria-labelledby={headingId}>
            <h2 id={headingId} className="similar-heading">
                {title}
            </h2>
            {body}
        </section>
    );
}

function RecommendationItem({
    item,
    kind,
    search,
    onOpen,
}: {
    item: Recommendation;
    kind: Kind;
    search: string;
    onOpen: (target: Recommendation["profile"]) => void;
}) {
    const p = item.profile;
    const exact = `${Math.round(item.score * 100)}%`;
    const scoreTitle =
        kind === "partners"
            ? `${exact}: how well this partner covers what the profile is looking for, from the ML matching job`
            : `${exact} text similarity, from the ML similarity job`;
    return (
        <li>
            <Link
                to={{pathname: `/profiles/${p.id}`, search}}
                className="similar-item"
                onClick={animatedClick(() => onOpen(p))}
            >
                <span className="avatar similar-avatar" data-type={p.type} aria-hidden="true">
                    {initials(p.name)}
                </span>
                <span className="similar-main">
                    <span className="similar-name-row">
                        <span className="similar-name">{p.name}</span>
                        <TypePill type={p.type} />
                    </span>
                    <Meta sector={p.sector} region={p.region} />
                    {/* Why this partner: the needs of the open profile that it offers. A need the
                        profile does not state but a rule guessed is marked as a suggestion. */}
                    {kind === "partners" && item.matched_needs.length > 0 && (
                        <span className="match-reason">
                            {item.inferred_from.length > 0 ? (
                                <>
                                    <span
                                        className="suggested-badge"
                                        title={`Not stated by this profile: guessed from ${item.inferred_from
                                            .map((rule) => `"${rule}"`)
                                            .join(" and ")}`}
                                    >
                                        Suggested
                                    </span>
                                    <span>
                                        <strong>{item.matched_needs.join(", ")}</strong>
                                        <span className="match-because"> · {item.inferred_from.join(" · ")}</span>
                                    </span>
                                </>
                            ) : (
                                <>
                                    <Icon path="M20 6 9 17l-5-5" size={12} />
                                    <span>
                                        Covers: <strong>{item.matched_needs.join(", ")}</strong>
                                    </span>
                                </>
                            )}
                        </span>
                    )}
                </span>
                {/* The ML job's score, 0 to 1: a percentage for partners, a label for similar profiles
                    (many tie at 100%, which would read as "identical"); the exact value is the tooltip. */}
                <span className="similar-score" title={scoreTitle}>
                    {kind === "partners" ? exact : closeness(item.score)}
                </span>
            </Link>
        </li>
    );
}

function Row({title, children}: {title: string; children: ReactNode}) {
    return (
        <div className="detail-row">
            <dt>{title}</dt>
            <dd>{children}</dd>
        </div>
    );
}

function TextList({items}: {items: string[]}) {
    return items.length > 0 ? <>{items.join(", ")}</> : <Empty />;
}

function Empty() {
    return <span className="empty-note">Nothing listed</span>;
}
