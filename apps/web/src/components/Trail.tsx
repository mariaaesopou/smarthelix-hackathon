import type {MouseEvent} from "react";
import {Link} from "react-router";
import type {ProfileType} from "../api";
import {initials} from "../hooks/profiles";
import {Icon, Meta, TypePill} from "./ui";

// The few fields the trail shows for a profile.
export interface TrailProfile {
    id: string;
    name: string;
    type: ProfileType;
    sector: string | null;
    region: string | null;
}

export type TrailVia = "similar" | "partners" | "clients";

// One stop on the way: a profile, and the panel of the previous stop it was opened from
// (null for the listing we started from).
export interface TrailStep {
    profile: TrailProfile;
    via: TrailVia | null;
}

// The whole way from a listing to the open profile through "Similar profiles", "Potential
// partners" and "Potential clients": steps[0] is where we started, the last step is open now.
export interface Trail {
    steps: TrailStep[];
}

const VIA_LABELS: Record<TrailVia, string> = {
    similar: "Similar profiles",
    partners: "Potential partners",
    clients: "Potential clients",
};

export function trailCurrent(trail: Trail): TrailProfile {
    return trail.steps[trail.steps.length - 1].profile;
}

// The trail after opening `target` from a panel of `from`. It continues when `from` is the
// open end of the trail; a profile already on the trail cuts it back to there, so going in
// a circle never repeats stops. Otherwise a new trail starts at `from`.
export function nextTrail(trail: Trail | null, from: TrailProfile, target: TrailProfile, via: TrailVia): Trail {
    if (trail && trailCurrent(trail).id === from.id) {
        const seen = trail.steps.findIndex((s) => s.profile.id === target.id);
        if (seen >= 0) return {steps: trail.steps.slice(0, seen + 1)};
        return {steps: [...trail.steps, {profile: target, via}]};
    }
    return {steps: [{profile: from, via: null}, {profile: target, via}]};
}

// Top of the left column while a profile reached from a panel is open: every stop from the
// listing we started at to the profile open now. Earlier stops can be clicked to go back.
export function TrailPanel({
    trail,
    search,
    currentInList,
    onJump,
}: {
    trail: Trail;
    search: string;
    currentInList: boolean;
    // Handler for a click on stop `index` (going back to it).
    onJump: (index: number) => (event: MouseEvent<HTMLAnchorElement>) => void;
}) {
    const last = trail.steps.length - 1;
    return (
        <section className="card trail" aria-label="How you got to this profile">
            <div className="trail-label">Your path · {trail.steps.length} profiles</div>
            <ol className="trail-steps">
                {trail.steps.map((step, i) => (
                    <li key={`${i}-${step.profile.id}`}>
                        {step.via && (
                            <div className="trail-via">
                                <Icon path="M12 5v14M6 13l6 6 6-6" size={13} />
                                <span>
                                    via <strong>{VIA_LABELS[step.via]}</strong> of {trail.steps[i - 1].profile.name}
                                </span>
                            </div>
                        )}
                        {i === last ? (
                            <div className="trail-item trail-current" aria-current="page">
                                <TrailRow profile={step.profile} />
                                <span className="trail-viewing">{currentInList ? "Viewing, also in the list" : "Viewing"}</span>
                            </div>
                        ) : (
                            <Link
                                to={{pathname: `/profiles/${step.profile.id}`, search}}
                                className={`trail-item${i === 0 ? " trail-origin" : ""}`}
                                onClick={onJump(i)}
                                title={`Back to ${step.profile.name}`}
                            >
                                <TrailRow profile={step.profile} />
                                <span className="trail-back">
                                    <Icon path="M9 14 4 9l5-5M4 9h11a5 5 0 0 1 0 10h-3" size={13} />
                                    {i === 0 ? "Start" : "Back"}
                                </span>
                            </Link>
                        )}
                    </li>
                ))}
            </ol>
        </section>
    );
}

function TrailRow({profile}: {profile: TrailProfile}) {
    return (
        <>
            <span className="avatar trail-avatar" data-type={profile.type} aria-hidden="true">
                {initials(profile.name)}
            </span>
            <span className="trail-main">
                <span className="trail-name-row">
                    <span className="trail-name">{profile.name}</span>
                    <TypePill type={profile.type} />
                </span>
                <Meta sector={profile.sector} region={profile.region} />
            </span>
        </>
    );
}
