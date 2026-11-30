import {useEffect, type RefObject} from "react";

// Makes a phone sheet (filters, profile) modal while it is open: everything outside it becomes
// inert (no Tab, no screen reader, no clicks), focus moves into the sheet, and on close focus
// returns to what opened it. Wide screens have no sheets, so nothing changes there.
//
// Elements matching `keepActive` (the sheet's backdrop) stay clickable, so a tap on the dimmed
// page still closes the sheet.
export function useModalSheet(
    sheetRef: RefObject<HTMLElement | null>,
    open: boolean,
    label: string,
    keepActive = ".sheet-backdrop",
) {
    useEffect(() => {
        const sheet = sheetRef.current;
        if (!sheet || !open || !window.matchMedia("(max-width: 900px)").matches) return;

        const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;

        // Inert every sibling of the sheet and of each of its ancestors: the whole page except
        // the path down to the sheet.
        const madeInert: Element[] = [];
        for (let node: Element = sheet; node.parentElement && node !== document.body; node = node.parentElement) {
            for (const sibling of Array.from(node.parentElement.children)) {
                if (sibling === node || sibling.hasAttribute("inert") || sibling.matches(keepActive)) continue;
                if (sibling.tagName === "SCRIPT" || sibling.tagName === "STYLE") continue;
                sibling.setAttribute("inert", "");
                madeInert.push(sibling);
            }
        }

        sheet.setAttribute("role", "dialog");
        sheet.setAttribute("aria-modal", "true");
        sheet.setAttribute("aria-label", label);
        // Focus the sheet itself (not its first button), so nothing looks pre-selected; Tab
        // then moves through the sheet only.
        const hadTabIndex = sheet.hasAttribute("tabindex");
        if (!hadTabIndex) sheet.setAttribute("tabindex", "-1");
        sheet.focus({preventScroll: true});

        return () => {
            for (const el of madeInert) el.removeAttribute("inert");
            sheet.removeAttribute("aria-modal");
            if (!hadTabIndex) sheet.removeAttribute("tabindex");
            // Back to the button or card that opened the sheet, if it is still on the page.
            if (opener?.isConnected) opener.focus({preventScroll: true});
        };
    }, [sheetRef, open, label, keepActive]);
}
