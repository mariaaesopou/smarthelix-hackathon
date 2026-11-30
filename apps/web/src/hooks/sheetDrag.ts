import {useEffect, useRef, type RefObject} from "react";

// Swipe down to close a bottom sheet (phones). The sheet follows the finger and the
// backdrop fades; letting go after a long or fast enough pull closes it, otherwise it
// springs back. A drag only starts at the top of the sheet's own scroll (or on its header),
// so scrolling through the options still works.

const START_SLOP = 6; // px before a pull counts as a drag
const CLOSE_DISTANCE = 110; // px pulled to close on release...
const CLOSE_FRACTION = 0.25; // ...or this share of the sheet's height, whichever is smaller
const CLOSE_SPEED = 0.5; // px/ms over the last moments: a quick flick also closes
const SPEED_WINDOW = 100; // ms of movement the release speed is measured over

export function useSheetDrag(
    sheetRef: RefObject<HTMLElement | null>,
    onClose: (() => void) | undefined,
    backdropSelector = ".sheet-backdrop",
) {
    // The latest close handler, without re-binding the touch listeners on every render.
    const closeRef = useRef(onClose);
    closeRef.current = onClose;

    useEffect(() => {
        const sheet = sheetRef.current;
        if (!sheet) return;
        const narrow = window.matchMedia("(max-width: 900px)");
        let tracking = false;
        let dragging = false;
        let startY = 0;
        let pulled = 0;
        // Recent finger positions, to measure the speed at release.
        let samples: {y: number; t: number}[] = [];

        const backdrop = () => document.querySelector<HTMLElement>(backdropSelector);

        function onStart(e: TouchEvent) {
            if (!narrow.matches || e.touches.length !== 1 || !closeRef.current) return;
            const onHeader = (e.target as Element).closest(".sheet-head") !== null;
            tracking = onHeader || sheet!.scrollTop <= 0;
            dragging = false;
            pulled = 0;
            startY = e.touches[0].clientY;
            samples = [{y: startY, t: performance.now()}];
        }

        function onMove(e: TouchEvent) {
            if (!tracking) return;
            const y = e.touches[0].clientY;
            const d = y - startY;
            if (!dragging) {
                if (d < -START_SLOP) {
                    tracking = false; // scrolling up through the options: not a drag
                    return;
                }
                if (d <= START_SLOP) return;
                dragging = true;
                sheet!.classList.add("is-dragging");
            }
            // Own the gesture: no page scroll and no pull-to-refresh while dragging.
            e.preventDefault();
            pulled = Math.max(0, d - START_SLOP);
            sheet!.style.transform = `translateY(${pulled}px)`;
            const b = backdrop();
            if (b) b.style.opacity = String(Math.max(0, 1 - pulled / sheet!.offsetHeight));
            const now = performance.now();
            samples.push({y, t: now});
            while (samples.length > 2 && now - samples[0].t > SPEED_WINDOW) samples.shift();
        }

        function onEnd() {
            if (!dragging) {
                tracking = false;
                return;
            }
            tracking = dragging = false;
            // Downward speed over the last moments of the pull; holding still before letting go
            // counts as no speed.
            const first = samples[0];
            const last = samples[samples.length - 1];
            const held = performance.now() - last.t > SPEED_WINDOW;
            const speed = held || last.t === first.t ? 0 : (last.y - first.y) / (last.t - first.t);
            const close =
                pulled > Math.min(CLOSE_DISTANCE, sheet!.offsetHeight * CLOSE_FRACTION) || speed > CLOSE_SPEED;
            sheet!.classList.remove("is-dragging"); // transitions back on
            const b = backdrop();
            if (close) {
                // Keep the sheet where the finger left it for this frame; once the page has
                // re-rendered as closed, dropping the inline position lets the CSS transition
                // carry it the rest of the way down.
                closeRef.current?.();
                requestAnimationFrame(() =>
                    requestAnimationFrame(() => {
                        sheet!.style.transform = "";
                        if (b) b.style.opacity = "";
                    }),
                );
            } else {
                sheet!.style.transform = ""; // springs back up
                if (b) b.style.opacity = "";
            }
        }

        sheet.addEventListener("touchstart", onStart, {passive: true});
        // Not passive: it must be able to cancel the scroll while dragging.
        sheet.addEventListener("touchmove", onMove, {passive: false});
        sheet.addEventListener("touchend", onEnd);
        sheet.addEventListener("touchcancel", onEnd);
        return () => {
            sheet.removeEventListener("touchstart", onStart);
            sheet.removeEventListener("touchmove", onMove);
            sheet.removeEventListener("touchend", onEnd);
            sheet.removeEventListener("touchcancel", onEnd);
        };
    }, [sheetRef, backdropSelector]);
}
