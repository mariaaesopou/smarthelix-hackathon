import {useCallback, useLayoutEffect, useRef, type MouseEvent, type RefObject} from "react";
import {useNavigate, type To} from "react-router";
import {TRANSITION_END_EVENT} from "./compactSearch";
import {loadProfile} from "./profiles";

// Animated open/close of a profile: the grid of listings eases into the left column and the
// detail card slides in on the right (and back again on close). On small screens the profile
// is a full-screen sheet that slides in from the right. Uses the View Transitions API;
// browsers without it and "reduce motion" simply navigate without animation.
// On wide screens the open listing is also scrolled to the top of the left column.

const CARD_SELECTOR = ".profile-card[data-card-id]";
// Opening waits at most this long for the profile, so the animation ends on the real content.
const MAX_DATA_WAIT_MS = 700;
// If the page does not update (e.g. a navigation that changes nothing), do not freeze the page.
const MAX_RENDER_WAIT_MS = 600;

type Kind = "open" | "close" | "switch";

function isWide(): boolean {
    return window.matchMedia("(min-width: 901px)").matches;
}

function canAnimate(): boolean {
    return (
        typeof document.startViewTransition === "function" &&
        !window.matchMedia("(prefers-reduced-motion: reduce)").matches
    );
}

// Only cards visible inside the list take part. A card moving between two visible spots stays
// inside the list's box; off-screen cards would otherwise fly across the search bar.
function nameVisibleCards(list: HTMLElement) {
    const box = list.getBoundingClientRect();
    list.querySelectorAll<HTMLElement>(CARD_SELECTOR).forEach((card) => {
        const r = card.getBoundingClientRect();
        const visible = r.bottom > box.top && r.top < box.bottom && r.right > box.left && r.left < box.right;
        card.style.viewTransitionName = visible ? `card-${card.dataset.cardId}` : "";
    });
}

function clearNames(list: HTMLElement) {
    list.querySelectorAll<HTMLElement>(CARD_SELECTOR).forEach((card) => {
        card.style.viewTransitionName = "";
    });
}

// Scrolls the open listing to the top edge of the list. Listings near the end get extra room
// below them so they can still reach the top.
function alignOpenCard(list: HTMLElement, openId: string | undefined, behavior: ScrollBehavior) {
    list.style.removeProperty("--end-space");
    if (!openId || !isWide()) return;
    const card = list.querySelector<HTMLElement>(`[data-card-id="${CSS.escape(openId)}"]`);
    // Reached through a panel: the trail at the top of the list shows it, so show the top.
    if (list.querySelector(".trail")) {
        list.scrollTo({top: 0, behavior});
        return;
    }
    if (!card) return;
    const top = card.getBoundingClientRect().top - list.getBoundingClientRect().top + list.scrollTop;
    // The list can still grow after this (the search bar shrinks, sizes settle by a few px),
    // so leave room for that too.
    let growth = 16;
    document.querySelectorAll(".search-top .collapsible").forEach((el) => {
        growth += el.getBoundingClientRect().height;
    });
    const missing = list.clientHeight + growth - (list.scrollHeight - top);
    if (missing > 0) list.style.setProperty("--end-space", `${Math.ceil(missing)}px`);
    list.scrollTo({top, behavior});
}

// Back in the grid: return to where the grid was scrolled before opening, and make sure the
// listing that was just closed is in view (without moving the page itself).
function restoreGrid(list: HTMLElement, savedScroll: number, closedId: string | undefined) {
    list.style.removeProperty("--end-space");
    list.scrollTop = savedScroll;
    const card = closedId ? list.querySelector<HTMLElement>(`[data-card-id="${CSS.escape(closedId)}"]`) : null;
    if (!card) return;
    const box = list.getBoundingClientRect();
    const r = card.getBoundingClientRect();
    if (r.top < box.top) list.scrollTop -= box.top - r.top;
    else if (r.bottom > box.bottom) list.scrollTop += Math.min(r.bottom - box.bottom, r.top - box.top);
}

export function useBrowseTransition(
    listRef: RefObject<HTMLElement | null>,
    openId: string | undefined,
    // Changes when new results render, so the open listing is aligned once it exists.
    resultsKey: unknown,
) {
    const navigate = useNavigate();
    // Set while a transition waits for React to show the new route.
    const pending = useRef<(() => void) | null>(null);
    // Grid scroll position before a profile opened, and the profile open in the last render.
    const gridScroll = useRef(0);
    const lastOpenId = useRef(openId);

    // Runs after React updated the DOM, before the browser paints or takes the "after" picture.
    useLayoutEffect(() => {
        const list = listRef.current;
        const done = pending.current;
        pending.current = null;
        const closedId = lastOpenId.current;
        lastOpenId.current = openId;
        if (list) {
            if (!openId && closedId) {
                restoreGrid(list, gridScroll.current, closedId);
            } else {
                // Inside a transition jump straight there: the animation itself does the gliding.
                alignOpenCard(list, openId, done ? "instant" : "smooth");
            }
            // Cards glide only in the two-column layout; on phones the sheet covers the list.
            if (done && isWide()) nameVisibleCards(list);
        }
        done?.();
    }, [openId, resultsKey, listRef]);

    const go = useCallback(
        // commit: state changes that belong to the new page (e.g. the trail); they run in the
        // same update as the navigation, so they appear together with it.
        async (to: To, nextOpenId: string | undefined, commit?: () => void) => {
            const list = listRef.current;
            if (list && !openId && nextOpenId) gridScroll.current = list.scrollTop;
            if (!list || !canAnimate() || nextOpenId === openId) {
                commit?.();
                navigate(to);
                return;
            }
            const root = document.documentElement;
            if (nextOpenId && isWide()) {
                // Wide screens: wait for the profile (usually already loaded on hover), so the
                // glide ends on real content. Capped so a slow API does not make the click feel
                // ignored, and a thin bar at the top shows the wait (see styles.css).
                root.dataset.profileLoading = "";
                await Promise.race([
                    loadProfile(nextOpenId).catch(() => undefined),
                    new Promise((r) => setTimeout(r, MAX_DATA_WAIT_MS)),
                ]);
                delete root.dataset.profileLoading;
            }
            // Phones: no wait. The sheet slides in right away and shows a skeleton until the
            // profile arrives, so the tap always answers at once.
            const kind: Kind = !nextOpenId ? "close" : openId ? "switch" : "open";
            root.dataset.browseTransition = kind;
            if (isWide()) nameVisibleCards(list);
            const transition = document.startViewTransition(
                () =>
                    new Promise<void>((resolve) => {
                        const timer = window.setTimeout(() => {
                            pending.current = null;
                            resolve();
                        }, MAX_RENDER_WAIT_MS);
                        pending.current = () => {
                            window.clearTimeout(timer);
                            resolve();
                        };
                        commit?.();
                        navigate(to);
                    }),
            );
            transition.finished.finally(() => {
                clearNames(list);
                if (root.dataset.browseTransition === kind) delete root.dataset.browseTransition;
                window.dispatchEvent(new Event(TRANSITION_END_EVENT));
            });
        },
        [listRef, navigate, openId],
    );

    // onClick for a <Link>: keeps ctrl/cmd-click, middle-click etc. working as normal links.
    const linkHandler = useCallback(
        (to: To, nextOpenId: string | undefined, commit?: () => void) => (event: MouseEvent<HTMLAnchorElement>) => {
            if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            void go(to, nextOpenId, commit);
        },
        [go],
    );

    return {go, linkHandler};
}
