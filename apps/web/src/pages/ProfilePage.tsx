import {useEffect, useId, useRef, useState, type MouseEvent, type ReactNode} from "react";
import {Link, useLocation, useNavigate, useOutletContext, useParams} from "react-router";
import {sourceLabel, type Profile, type Recommendation} from "../api";
import {clientReasons, partnerReasons, similarReasons} from "../components/scoreReasons";
import {CLOSENESS, closeness} from "../components/numbers";
import {
    formatDate,
    initials,
    useClients,
    usePartners,
    useProfile,
    useSimilarProfiles,
} from "../hooks/profiles";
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

            {/* Many live profiles (OpenStreetMap, ΓΕΜΗ) come with no description at all. */}
            <p className="detail-description">
                {profile.description || <span className="empty-note">No description from the source</span>}
            </p>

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
                open={profile}
                title="Similar profiles"
                empty="No similar profiles yet."
                search={search}
                onOpen={(target) => openRecommendation(target, profile, "similar")}
            />
            <RecommendationsPanel
                id={profile.id}
                kind="partners"
                open={profile}
                title="Potential partners"
                empty={profile.needs.length > 0 ? "No partners found yet." : "No needs listed, so no partners to suggest."}
                search={search}
                onOpen={(target) => openRecommendation(target, profile, "partners")}
            />
            {/* The partner lists read the other way round: who might hire this freelancer. */}
            {profile.type === "freelancer" && (
                <RecommendationsPanel
                    id={profile.id}
                    kind="clients"
                    open={profile}
                    title="Potential clients"
                    empty="No profile has this one among its potential partners yet."
                    search={search}
                    onOpen={(target) => openRecommendation(target, profile, "clients")}
                />
            )}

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

type Kind = "similar" | "partners" | "clients";

// One list of ML recommendations: potential partners or clients (with why each one matches),
// or similar profiles. Each row opens that profile.
function RecommendationsPanel({
    id,
    kind,
    open,
    title,
    empty,
    search,
    onOpen,
}: {
    id: string;
    kind: Kind;
    // The profile these are recommended for, to explain each score.
    open: Profile;
    title: string;
    empty: string;
    search: string;
    onOpen: (target: Recommendation["profile"]) => void;
}) {
    // kind is fixed for each panel, so the same hook runs on every render.
    const {items, failed, retry} =
        kind === "partners" ? usePartners(id) : kind === "clients" ? useClients(id) : useSimilarProfiles(id);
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
                <ul className={`similar-list${kind !== "similar" ? " partner-list" : ""}`}>
                    {shown.map((r) => (
                        <RecommendationItem key={r.profile.id} item={r} kind={kind} open={open} search={search} onOpen={onOpen} />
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
    open,
    search,
    onOpen,
}: {
    item: Recommendation;
    kind: Kind;
    open: Profile;
    search: string;
    onOpen: (target: Recommendation["profile"]) => void;
}) {
    const p = item.profile;
    const guessedBy = item.inferred_from;
    return (
        <li className="similar-row">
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
                    {/* Why this partner: the needs of the open profile that it offers. Why this client:
                        its needs that the open profile offers. A need that was not stated but
                        guessed by a rule is marked as a suggestion. */}
                    {kind !== "similar" && item.matched_needs.length > 0 && (
                        <span className="match-reason">
                            {guessedBy.length > 0 ? (
                                <>
                                    <span
                                        className="suggested-badge"
                                        title={`Not stated by ${kind === "clients" ? p.name : "this profile"}: guessed from ${guessedBy.map((rule) => `"${rule}"`).join(" and ")}`}
                                    >
                                        Suggested
                                    </span>
                                    <span>
                                        <strong>{item.matched_needs.join(", ")}</strong>
                                        <span className="match-because"> · {guessedBy.join(" · ")}</span>
                                    </span>
                                </>
                            ) : (
                                <>
                                    <Icon path="M20 6 9 17l-5-5" size={12} />
                                    <span>
                                        {kind === "clients" ? "Needs" : "Covers"}: <strong>{item.matched_needs.join(", ")}</strong>
                                    </span>
                                </>
                            )}
                        </span>
                    )}
                </span>
            </Link>
            {/* Outside the link (a button inside a link is not allowed): the score, which opens why. */}
            <ScoreWhy item={item} kind={kind} open={open} />
        </li>
    );
}

const POPOVER_W = 300; // px, as in .score-why
const SHOWN_WORDS = 10;

// The ML job's score (0 to 1) as a button; it opens a small window next to it that explains
// the number from the two profiles. A native popover: it closes on Escape or a click outside.
function ScoreWhy({item, kind, open}: {item: Recommendation; kind: Kind; open: Profile}) {
    const popId = useId();
    const button = useRef<HTMLButtonElement>(null);
    const pct = Math.round(item.score * 100);
    // A percentage for partners and clients; a label for similar profiles, since thin or generated texts tie
    // at 100%, which would read as "identical business". The exact value is inside the window.
    const shown = kind === "similar" ? closeness(item.score) : `${pct}%`;
    // Opened at least once: only then is the other profile loaded in full (see SimilarWhy).
    const [opened, setOpened] = useState(false);

    // Next to the button: below it, right edges lined up, kept on screen; above it if there is
    // no room below. It is fixed on screen, so it closes when anything scrolls underneath.
    useEffect(() => {
        const pop = document.getElementById(popId);
        const btn = button.current;
        if (!pop || !btn) return;
        const close = () => pop.hidePopover();
        function onBeforeToggle(e: Event) {
            if ((e as ToggleEvent).newState !== "open" || !btn || !pop) return;
            const r = btn.getBoundingClientRect();
            const width = Math.min(POPOVER_W, window.innerWidth - 16);
            pop.style.left = `${Math.max(8, Math.min(r.right - width, window.innerWidth - width - 8))}px`;
            pop.style.top = `${r.bottom + 6}px`;
        }
        function onToggle(e: Event) {
            if ((e as ToggleEvent).newState !== "open") {
                document.removeEventListener("scroll", close, true);
                window.removeEventListener("resize", close);
                return;
            }
            setOpened(true);
            const r = btn!.getBoundingClientRect();
            const h = pop!.offsetHeight;
            if (r.bottom + 6 + h > window.innerHeight - 8 && r.top - 6 - h > 8) pop!.style.top = `${r.top - 6 - h}px`;
            document.addEventListener("scroll", close, {capture: true, passive: true});
            window.addEventListener("resize", close);
        }
        pop.addEventListener("beforetoggle", onBeforeToggle);
        pop.addEventListener("toggle", onToggle);
        return () => {
            pop.removeEventListener("beforetoggle", onBeforeToggle);
            pop.removeEventListener("toggle", onToggle);
            document.removeEventListener("scroll", close, true);
            window.removeEventListener("resize", close);
        };
    }, [popId]);

    return (
        <>
            <button
                ref={button}
                type="button"
                className="similar-score"
                popoverTarget={popId}
                aria-label={`${shown}, ${pct}%: why this score`}
            >
                {shown}
            </button>
            <div id={popId} popover="auto" className="score-why" role="dialog" aria-label={`Why ${shown}`}>
                <p className="score-why-title">
                    Why <strong>{shown}</strong>
                    {kind === "similar" && <span className="score-why-exact"> · {pct}% text similarity</span>}
                </p>
                {kind === "similar" ? (
                    <SimilarWhy open={open} item={item} opened={opened} />
                ) : kind === "partners" ? (
                    <PartnerWhy open={open} item={item} />
                ) : (
                    <ClientWhy open={open} item={item} />
                )}
            </div>
        </>
    );
}

// A list row carries only a card, without services, but the job compares services too. So once
// the window is opened, the other profile is loaded in full (and cached: opening it later is
// instant); until it arrives, or if it fails, the card is compared.
function SimilarWhy({open, item, opened}: {open: Profile; item: Recommendation; opened: boolean}) {
    return opened ? <SimilarWhyFull open={open} item={item} /> : <SimilarWhyBody open={open} item={item} other={item.profile} />;
}

function SimilarWhyFull({open, item}: {open: Profile; item: Recommendation}) {
    const {profile} = useProfile(item.profile.id);
    return <SimilarWhyBody open={open} item={item} other={profile ?? item.profile} />;
}

const asPct = (n: number) => `${Math.round(n * 100)}%`;

function SimilarWhyBody({open, item, other}: {open: Profile; item: Recommendation; other: Recommendation["profile"] | Profile}) {
    const {skills, words} = similarReasons(open, other);
    return (
        <>
            <p className="score-why-text">
                How much the two profiles use the same words in their description, services and skills.
                Rare words count for more than common ones.
            </p>
            {skills.length > 0 && (
                <div className="score-why-group">
                    <span className="score-why-label">Skills in common</span>
                    <PillList items={skills} />
                </div>
            )}
            {words.length > 0 && (
                <div className="score-why-group">
                    <span className="score-why-label">Words in common</span>
                    <span className="score-why-words">
                        {words.slice(0, SHOWN_WORDS).join(", ")}
                        {words.length > SHOWN_WORDS && ` and ${words.length - SHOWN_WORDS} more`}
                    </span>
                </div>
            )}
            {skills.length === 0 && words.length === 0 && (
                <p className="score-why-text">No exact words in common; forms of the same word still count.</p>
            )}
            <p className="score-why-note">
                A guide, not the exact sum: the score also weighs each word by how rare it is and joins forms of the
                same word. {" "}
                {item.score >= 0.995
                    ? "100% means the same words in the same proportions; short or generated texts can match fully, so it does not mean the same business."
                    : `Very close from ${asPct(CLOSENESS.veryClose)}, close from ${asPct(CLOSENESS.close)}, related below that.`}
            </p>
        </>
    );
}

function PartnerWhy({open, item}: {open: Profile; item: Recommendation}) {
    const {covered, notCovered, sameRegion, otherType} = partnerReasons(open, item);
    const guessedBy = item.inferred_from;
    return (
        <>
            <p className="score-why-text">
                Mostly how much of what {open.name} is looking for this profile offers. Rarer needs count for more.
                A profile that also offers many other things scores a little lower, so focused providers come first.
            </p>
            {guessedBy.length > 0 && (
                <p className="score-why-suggested">
                    <span className="suggested-badge">Suggested</span> {open.name} lists no needs, so these were guessed
                    from: {guessedBy.join(", ")}. A guessed need counts for less than a stated one (half or four fifths,
                    depending on the rule), so this score is lower than the same match on stated needs.
                </p>
            )}
            {covered.length > 0 && (
                <div className="score-why-group">
                    <span className="score-why-label">{guessedBy.length > 0 ? "Would offer" : "Offers"}</span>
                    <ul className="score-why-list">
                        {covered.map((n) => (
                            <li key={n} className="is-yes">
                                <Icon path="M20 6 9 17l-5-5" size={12} /> {n}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
            {notCovered.length > 0 && (
                <div className="score-why-group">
                    <span className="score-why-label">Does not offer</span>
                    <ul className="score-why-list">
                        {notCovered.map((n) => (
                            <li key={n} className="is-no">
                                <Icon path="M18 6 6 18M6 6l12 12" size={12} /> {n}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
            <Boosts sameRegion={sameRegion} otherType={otherType} />
        </>
    );
}

// The same score as in the client's potential partners, explained from this profile's side.
function ClientWhy({open, item}: {open: Profile; item: Recommendation}) {
    const {offered, sameRegion, otherType} = clientReasons(open, item);
    const client = item.profile.name;
    const guessedBy = item.inferred_from;
    return (
        <>
            <p className="score-why-text">
                Mostly how much of what {client} is looking for {open.name} offers. Rarer needs count for more. The
                more other things {open.name} offers, the lower the score, because the score is spread over
                everything it offers. The same score as {open.name} has in {client}'s potential partners.
            </p>
            {guessedBy.length > 0 && (
                <p className="score-why-suggested">
                    <span className="suggested-badge">Suggested</span> {client} lists no needs, so these were guessed
                    from: {guessedBy.join(", ")}. A guessed need counts for less than a stated one (half or four fifths,
                    depending on the rule), so this score is lower than the same match on stated needs.
                </p>
            )}
            {offered.length > 0 && (
                <div className="score-why-group">
                    <span className="score-why-label">{guessedBy.length > 0 ? "Might need, and you offer" : "Needs, and you offer"}</span>
                    <ul className="score-why-list">
                        {offered.map((n) => (
                            <li key={n} className="is-yes">
                                <Icon path="M20 6 9 17l-5-5" size={12} /> {n}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
            <Boosts sameRegion={sameRegion} otherType={otherType} />
        </>
    );
}

// The two small boosts of the partner score; they work both ways.
function Boosts({sameRegion, otherType}: {sameRegion: string | null; otherType: string | null}) {
    if (!sameRegion && !otherType) return null;
    return (
        <div className="score-why-group">
            <span className="score-why-label">Small extras</span>
            <ul className="score-why-list">
                {sameRegion && <li className="is-plus">+ Same region ({sameRegion})</li>}
                {otherType && <li className="is-plus">+ A different kind of business ({otherType})</li>}
            </ul>
        </div>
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
