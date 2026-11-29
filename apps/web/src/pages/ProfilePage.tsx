import {useRef, useState, type MouseEvent, type ReactNode} from "react";
import {Link, useLocation, useOutletContext, useParams} from "react-router";
import {sourceLabel, type Recommendation} from "../api";
import {formatDate, initials, useProfile, useScrollIntoViewOnMobile, useSimilarProfiles} from "../hooks/profiles";
import {Icon, Meta, PillList, TypePill} from "../components/ui";

// Given by SearchPage, so closing and opening profiles from here animate like the list does.
export interface ProfileOutletContext {
    closeProfile: () => void;
    openProfile: (id: string) => void;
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
    const {profile, error} = useProfile(id);
    const {closeProfile, openProfile} = useOutletContext<ProfileOutletContext>();
    const onClose = animatedClick(closeProfile);
    const ref = useRef<HTMLDivElement>(null);
    useScrollIntoViewOnMobile(ref, id);

    if (error) {
        return (
            <div ref={ref} className="card state-card error" role="alert">
                <div className="state-icon">
                    <Icon path="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" size={26} />
                </div>
                <h2>{error}</h2>
                <Link to={{pathname: "/", search}} className="btn btn-outline" onClick={onClose}>
                    Close
                </Link>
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

            <SimilarProfiles id={profile.id} search={search} onOpen={openProfile} />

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
const SIMILAR_SHOWN = 4;

function SimilarProfiles({id, search, onOpen}: {id: string; search: string; onOpen: (id: string) => void}) {
    const {items, failed} = useSimilarProfiles(id);
    const [showAll, setShowAll] = useState(false);
    // A different profile starts collapsed again.
    const [shownFor, setShownFor] = useState(id);
    if (shownFor !== id) {
        setShownFor(id);
        setShowAll(false);
    }

    let body: ReactNode;
    if (failed) {
        body = <p className="empty-note">Similar profiles could not be loaded.</p>;
    } else if (!items) {
        body = (
            <ul className="similar-list" aria-busy="true" aria-label="Loading similar profiles">
                {Array.from({length: 3}, (_, i) => (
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
        body = <p className="empty-note">No similar profiles yet.</p>;
    } else {
        const shown = showAll ? items : items.slice(0, SIMILAR_SHOWN);
        body = (
            <>
                <ul className="similar-list">
                    {shown.map((r) => (
                        <SimilarItem key={r.profile.id} item={r} search={search} onOpen={onOpen} />
                    ))}
                </ul>
                {items.length > SIMILAR_SHOWN && (
                    <button type="button" className="text-link similar-more" onClick={() => setShowAll(!showAll)}>
                        {showAll ? "Show fewer" : `Show all ${items.length}`}
                    </button>
                )}
            </>
        );
    }

    return (
        <section className="similar" aria-labelledby="similar-heading">
            <h2 id="similar-heading" className="similar-heading">
                Similar profiles
            </h2>
            {body}
        </section>
    );
}

function SimilarItem({item, search, onOpen}: {item: Recommendation; search: string; onOpen: (id: string) => void}) {
    const p = item.profile;
    return (
        <li>
            <Link
                to={{pathname: `/profiles/${p.id}`, search}}
                className="similar-item"
                onClick={animatedClick(() => onOpen(p.id))}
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
                </span>
                {/* The similarity job's score, 0 to 1. */}
                <span className="similar-score" title="How similar this profile is, from the ML similarity job">
                    {Math.round(item.score * 100)}%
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
