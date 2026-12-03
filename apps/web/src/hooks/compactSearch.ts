import {useCallback, useEffect, useRef, useState, type RefObject} from "react";

// Shrinks the search bar while the listings are scrolled: the title and the filter dropdowns
// fold away, the search box, type toggles and active filter chips stay. Back at the top, or
// with the "Filters" button, it opens again. Only on wide screens, where the list scrolls on
// its own; on small screens the whole page scrolls and nothing changes.
//
// How it moves (FLIP): the bar changes size in one step, then the listings below glide from
// where they were to where they now are, with a transform only. Nothing is laid out again
// while it moves, so it stays smooth on slow machines, and React does not re-render: the
// `data-compact` attribute is set on .search-top directly. An attribute and not a class:
// React rewrites className whenever it changes, but never touches attributes it does not set.

const GLIDE_MS = 420;
// The same long, soft landing as opening a profile (--browse-ease), so the page moves one way.
const GLIDE_EASE = "cubic-bezier(0.22, 1, 0.36, 1)";

const COMPACT_AFTER = 48; // px scrolled before shrinking
const EXPAND_BEFORE = 8; // px from the top before opening again
const MANUAL_GRACE = 120; // after "Filters" is pressed, scroll this far before shrinking again
// Shrinking makes the list taller by about the height of the folding parts. Only shrink when there
// is more to scroll than that, so the list never gets so short that it snaps back to the top and
// opens the bar again.
function enoughRoomToShrink(list: HTMLElement): boolean {
    let gained = COMPACT_AFTER;
    document.querySelectorAll(".search-top .collapsible").forEach((el) => {
        gained += el.getBoundingClientRect().height;
    });
    return list.scrollHeight - list.clientHeight > gained;
}

export const COMPACT_CHANGE_EVENT = "browse-compact-change";
export const TRANSITION_END_EVENT = "browse-transition-end";

export function useCompactSearch(listRef: RefObject<HTMLElement | null>) {
    const compactRef = useRef(false);
    // Scroll position when the user opened the bar by hand, or null.
    const manualAnchor = useRef<number | null>(null);

    const apply = useCallback(
        (next: boolean) => {
            if (compactRef.current === next) return;
            compactRef.current = next;
            const page = listRef.current?.closest(".browse-page");
            const bar = page?.querySelector<HTMLElement>(".search-top");
            const below = page?.querySelector<HTMLElement>(".browse");
            if (!bar) return;

            // "Before" is where the listings are on screen now, part-way through an earlier glide
            // if one is still running. Stop that glide before measuring "after", so the new one
            // starts exactly from there instead of jumping by what the old one had left.
            const before = below?.getBoundingClientRect().top ?? 0;
            below?.getAnimations().forEach((a) => a.cancel());
            bar.querySelectorAll<HTMLElement>(".collapsible-inner").forEach((el) => el.getAnimations().forEach((a) => a.cancel()));
            bar.toggleAttribute("data-compact", next);
            // The attribute changes without a render, so the Filters button's state is set here too:
            // never "expanded" while the filters are folded away.
            const toggle = bar.querySelector<HTMLElement>(".filters-toggle");
            toggle?.setAttribute("aria-expanded", String(!next && toggle.dataset.filtersOpen === "true"));
            document.dispatchEvent(new Event(COMPACT_CHANGE_EVENT));
            if (!below || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

            // First / Last / Invert / Play: start the listings where they were, then let them go.
            const delta = before - below.getBoundingClientRect().top;
            if (Math.abs(delta) < 1) return;
            below.animate([{transform: `translateY(${delta}px)`}, {transform: "none"}], {
                duration: GLIDE_MS,
                easing: GLIDE_EASE,
            });
            // Opening: the title and dropdowns come in as the listings make room for them.
            if (!next) {
                bar.querySelectorAll<HTMLElement>(".collapsible-inner").forEach((el) =>
                    el.animate([{opacity: 0, transform: "translateY(-6px)"}, {opacity: 1, transform: "none"}], {
                        duration: GLIDE_MS - 80,
                        delay: 80,
                        easing: GLIDE_EASE,
                        fill: "backwards",
                    }),
                );
            }
        },
        [listRef],
    );

    useEffect(() => {
        const list = listRef.current;
        if (!list) return;

        function update() {
            if (!list) return;
            // Mid-animation the page underneath is hidden; decide once it has finished.
            if (document.documentElement.dataset.browseTransition) return;
            const top = list.scrollTop;
            if (top <= EXPAND_BEFORE) {
                manualAnchor.current = null;
                apply(false);
                return;
            }
            if (compactRef.current) return;
            if (manualAnchor.current !== null && Math.abs(top - manualAnchor.current) < MANUAL_GRACE) return;
            if (top > COMPACT_AFTER && enoughRoomToShrink(list)) {
                manualAnchor.current = null;
                apply(true);
            }
        }

        list.addEventListener("scroll", update, {passive: true});
        window.addEventListener(TRANSITION_END_EVENT, update);
        return () => {
            list.removeEventListener("scroll", update);
            window.removeEventListener(TRANSITION_END_EVENT, update);
        };
    }, [listRef, apply]);

    // The "Filters" button: open the bar while staying where the list is scrolled.
    const expand = useCallback(() => {
        manualAnchor.current = listRef.current?.scrollTop ?? 0;
        apply(false);
    }, [listRef, apply]);

    // Read at click time (the state lives on the element, not in React).
    const isCompact = useCallback(() => compactRef.current, []);

    return {isCompact, expand};
}

// Phones: the sticky search bar slides away while scrolling down the list and comes back on
// the first scroll up, like the browser's own address bar. Near the top it always shows.
export function useHideOnScroll(enabled: boolean): boolean {
    const [hidden, setHidden] = useState(false);
    useEffect(() => {
        if (!enabled) {
            setHidden(false);
            return;
        }
        const narrow = window.matchMedia("(max-width: 900px)");
        let lastY = window.scrollY;
        function onScroll() {
            const y = window.scrollY;
            if (!narrow.matches || y < 120) setHidden(false);
            else if (y > lastY + 8) setHidden(true);
            else if (y < lastY - 8) setHidden(false);
            else return; // small moves: keep the last decision and the reference point
            lastY = y;
        }
        window.addEventListener("scroll", onScroll, {passive: true});
        return () => window.removeEventListener("scroll", onScroll);
    }, [enabled]);
    return hidden;
}
