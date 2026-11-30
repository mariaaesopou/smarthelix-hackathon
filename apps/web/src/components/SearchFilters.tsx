import {useEffect, useId, useRef, useState} from "react";
import {REGIONS, SECTORS, SOURCE_LABELS, TYPE_LABELS, sectorLabel, sourceLabel, type Cluster, type ProfileType} from "../api";
import type {FilterKey, Filters, MultiFilterKey} from "../hooks/profiles";
import {useSheetDrag} from "../hooks/sheetDrag";
import {useModalSheet} from "../hooks/modalSheet";
import {Icon} from "./ui";

interface Props {
    filters: Filters;
    activeFilterCount: number;
    // Skills shown as suggestions while typing, e.g. the skills of the current results.
    skillSuggestions: string[];
    // Clusters of the current run (GET /clusters); the filter is hidden while there are none.
    clusters: Cluster[];
    // The cluster list failed to load: show that, with a retry, instead of hiding the filter.
    clustersFailed?: boolean;
    onRetryClusters?: () => void;
    // Small screens: the bottom sheet is open (it is then modal).
    sheetOpen?: boolean;
    onChange: (patch: Filters) => void;
    onClear: () => void;
    // Small screens: the dropdowns are a bottom sheet; these close it.
    onDone?: () => void;
    resultCount?: number | null;
}

type Option = {value: string; label: string};

const OPTIONS: Record<Exclude<MultiFilterKey, "cluster">, Option[]> = {
    sector: SECTORS.map((s) => ({value: s, label: sectorLabel(s)})),
    region: REGIONS.map((r) => ({value: r, label: r})),
    source: Object.keys(SOURCE_LABELS).map((s) => ({value: s, label: sourceLabel(s)})),
};

// Sector, region, source and skill filters, plus a chip for each active filter value.
// The dropdowns sit in a collapsible row that folds away when the search bar is compact;
// the chips stay visible.
export default function SearchFilters({
    filters,
    activeFilterCount,
    skillSuggestions,
    clusters,
    clustersFailed = false,
    onRetryClusters,
    sheetOpen = false,
    onChange,
    onClear,
    onDone,
    resultCount,
}: Props) {
    // Phones: swipe the filter sheet down to close it.
    const sheetRef = useRef<HTMLDivElement>(null);
    useSheetDrag(sheetRef, onDone);
    useModalSheet(sheetRef, sheetOpen, "Filters");
    const clustersError = clustersFailed && (
        <p className="filter-error" role="alert">
            <Icon path="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" size={13} />
            <span>Couldn't load clusters.</span>
            <button type="button" className="text-link" onClick={onRetryClusters}>
                Try again
            </button>
        </p>
    );
    const clusterLabels = new Map(clusters.map((c) => [String(c.id), c.label]));
    const text = (key: FilterKey, value: string) =>
        key === "cluster" ? (clusterLabels.get(value) ?? `#${value}`) : chipText(key, value);
    return (
        <div className="filters-panel">
            <div ref={sheetRef} className="collapsible filters-collapsible" role="group" aria-label="Filters">
                <div className="collapsible-inner">
                    {/* Small screens: header of the bottom sheet. */}
                    <div className="sheet-head">
                        <span className="sheet-title">Filters</span>
                        {activeFilterCount > 0 && (
                            <button type="button" className="text-link sheet-clear" onClick={onClear}>
                                Clear all
                            </button>
                        )}
                    </div>
                    {/* Small screens: every option as a chip to tap, instead of dropdown lists. */}
                    <div className="sheet-chips">
                        {(["sector", "region", "source"] as const).map((key) => (
                            <ChipFilter
                                key={key}
                                label={FILTER_NAMES[key]}
                                values={filters[key] ?? []}
                                options={OPTIONS[key]}
                                onChange={(values) => onChange({[key]: values})}
                            />
                        ))}
                        {clusters.length > 0 && (
                            <ChipFilter
                                label={FILTER_NAMES.cluster}
                                values={filters.cluster ?? []}
                                options={clusters.map((c) => ({value: String(c.id), label: c.label}))}
                                onChange={(values) => onChange({cluster: values})}
                            />
                        )}
                        {clustersFailed && (
                            <fieldset className="chip-filter">
                                <legend className="filter-label">{FILTER_NAMES.cluster}</legend>
                                {clustersError}
                            </fieldset>
                        )}
                    </div>
                    <div className="filters-grid">
                        {(["sector", "region", "source"] as const).map((key) => (
                            <MultiSelectFilter
                                key={key}
                                label={FILTER_NAMES[key]}
                                values={filters[key] ?? []}
                                options={OPTIONS[key]}
                                onChange={(values) => onChange({[key]: values})}
                            />
                        ))}
                        {clusters.length > 0 && (
                            <MultiSelectFilter
                                label={FILTER_NAMES.cluster}
                                values={filters.cluster ?? []}
                                options={clusters.map((c) => ({value: String(c.id), label: `${c.label} (${c.size})`}))}
                                summaryLabel={(value) => clusterLabels.get(value) ?? value}
                                onChange={(values) => onChange({cluster: values})}
                            />
                        )}
                        {clustersFailed && (
                            <div className="filter-field filter-field-multi">
                                <span className="filter-label">{FILTER_NAMES.cluster}</span>
                                {clustersError}
                            </div>
                        )}
                        <SkillFilter value={filters.skill} suggestions={skillSuggestions} onChange={(skill) => onChange({skill})} />
                    </div>
                    {/* Small screens: filters apply as you pick them; this closes the sheet. */}
                    <button type="button" className="btn sheet-apply" onClick={onDone}>
                        {resultCount == null ? "Show profiles" : `Show ${resultCount.toLocaleString()} ${resultCount === 1 ? "profile" : "profiles"}`}
                    </button>
                </div>
            </div>

            {activeFilterCount > 0 && (
                <div className="active-filters" aria-label="Active filters">
                    {chips(filters).map(({key, value}) => (
                        <button
                            key={`${key}:${value}`}
                            type="button"
                            className="filter-chip"
                            onClick={() => onChange(without(filters, key, value))}
                            aria-label={`Remove filter ${FILTER_NAMES[key]}: ${text(key, value)}`}
                        >
                            <span className="filter-chip-key">{FILTER_NAMES[key]}</span>
                            {text(key, value)}
                            <span aria-hidden="true" className="filter-chip-x">×</span>
                        </button>
                    ))}
                    <button type="button" className="text-link clear-filters" onClick={onClear}>
                        Clear filters
                    </button>
                </div>
            )}
        </div>
    );
}

const FILTER_NAMES: Record<FilterKey, string> = {
    type: "Type",
    sector: "Sector",
    region: "Region",
    skill: "Skill",
    source: "Source",
    cluster: "Cluster",
};

// One chip per value, in a fixed order.
function chips(filters: Filters): {key: FilterKey; value: string}[] {
    const order: FilterKey[] = ["type", "sector", "region", "source", "cluster", "skill"];
    return order.flatMap((key) => {
        const v = filters[key];
        if (!v) return [];
        return (Array.isArray(v) ? v : [v]).map((value) => ({key, value}));
    });
}

// The patch that removes one chip's value.
function without(filters: Filters, key: FilterKey, value: string): Filters {
    const current = filters[key];
    if (Array.isArray(current)) return {[key]: current.filter((v) => v !== value)};
    return {[key]: undefined};
}

function chipText(key: FilterKey, value: string): string {
    if (key === "sector") return sectorLabel(value);
    if (key === "source") return sourceLabel(value);
    if (key === "type") return TYPE_LABELS[value as ProfileType] ?? value;
    return value;
}

// Phone version of a multi-select: all options as chips; tapping one turns it on or off.
function ChipFilter({
    label,
    values,
    options,
    onChange,
}: {
    label: string;
    values: string[];
    options: Option[];
    onChange: (values: string[]) => void;
}) {
    const toggle = (value: string) => {
        const next = new Set(values);
        if (next.has(value)) next.delete(value);
        else next.add(value);
        onChange(options.filter((o) => next.has(o.value)).map((o) => o.value));
    };
    return (
        <fieldset className="chip-filter">
            <legend className="filter-label">
                {label}
                {values.length > 0 && <span className="chip-filter-count"> · {values.length}</span>}
            </legend>
            <div className="chip-options">
                {options.map((o) => (
                    <button
                        key={o.value}
                        type="button"
                        className="chip-option"
                        aria-pressed={values.includes(o.value)}
                        onClick={() => toggle(o.value)}
                    >
                        {o.label}
                    </button>
                ))}
            </div>
        </fieldset>
    );
}

// A dropdown of checkboxes. Uses the browser's popover, so the list is drawn above the page
// (never cut off by the collapsing filter row) and closes on Escape or a click outside.
function MultiSelectFilter({
    label,
    values,
    options,
    summaryLabel,
    onChange,
}: {
    label: string;
    values: string[];
    options: Option[];
    // Text for the button when one value is picked; defaults to the option's label.
    summaryLabel?: (value: string) => string;
    onChange: (values: string[]) => void;
}) {
    const id = useId();
    const popoverId = `${id}-menu`;
    const labelId = `${id}-label`;
    const buttonRef = useRef<HTMLButtonElement>(null);
    const menuRef = useRef<HTMLDivElement>(null);
    const [open, setOpen] = useState(false);

    useEffect(() => {
        const menu = menuRef.current;
        if (!menu) return;
        // Place the list right under its button just before it opens.
        function onBeforeToggle(event: Event) {
            const button = buttonRef.current;
            if (!menu || !button || (event as ToggleEvent).newState !== "open") return;
            const r = button.getBoundingClientRect();
            menu.style.top = `${r.bottom + 4}px`;
            menu.style.left = `${r.left}px`;
            menu.style.minWidth = `${r.width}px`;
            menu.style.maxHeight = `${Math.max(160, window.innerHeight - r.bottom - 16)}px`;
        }
        function onToggle(event: Event) {
            setOpen((event as ToggleEvent).newState === "open");
        }
        // The list is placed once, so close it rather than leave it behind when the page moves.
        function close() {
            if (menu?.matches(":popover-open")) menu.hidePopover();
        }
        menu.addEventListener("beforetoggle", onBeforeToggle);
        menu.addEventListener("toggle", onToggle);
        window.addEventListener("resize", close);
        document.addEventListener("browse-compact-change", close);
        return () => {
            menu.removeEventListener("beforetoggle", onBeforeToggle);
            menu.removeEventListener("toggle", onToggle);
            window.removeEventListener("resize", close);
            document.removeEventListener("browse-compact-change", close);
        };
    }, []);

    function toggle(value: string) {
        const next = new Set(values);
        if (next.has(value)) next.delete(value);
        else next.add(value);
        onChange(options.filter((o) => next.has(o.value)).map((o) => o.value));
    }

    const selectedLabels = options
        .filter((o) => values.includes(o.value))
        .map((o) => (summaryLabel ? summaryLabel(o.value) : o.label));
    const summary =
        selectedLabels.length === 0
            ? "All"
            : selectedLabels.length === 1
              ? selectedLabels[0]
              : `${selectedLabels[0]} +${selectedLabels.length - 1}`;

    return (
        <div className="filter-field filter-field-multi">
            <span className="filter-label" id={labelId}>
                {label}
            </span>
            <button
                ref={buttonRef}
                type="button"
                className={`filter-select multi-trigger${values.length > 0 ? " has-value" : ""}`}
                popoverTarget={popoverId}
                aria-haspopup="true"
                aria-expanded={open}
                aria-labelledby={`${labelId} ${id}-summary`}
            >
                <span id={`${id}-summary`} className="multi-summary">
                    {summary}
                </span>
                <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="m6 9 6 6 6-6" />
                </svg>
            </button>
            <div ref={menuRef} id={popoverId} popover="auto" className="multi-menu" role="group" aria-labelledby={labelId}>
                {options.map((o) => (
                    <label key={o.value} className="multi-option">
                        <input type="checkbox" checked={values.includes(o.value)} onChange={() => toggle(o.value)} />
                        <span>{o.label}</span>
                    </label>
                ))}
                {values.length > 0 && (
                    <button type="button" className="text-link multi-clear" onClick={() => onChange([])}>
                        Clear {label.toLowerCase()}
                    </button>
                )}
            </div>
        </div>
    );
}

// A text box rather than a list, because there are hundreds of skills. Applies on Enter
// or when the box loses focus; the browser shows matching suggestions while typing.
function SkillFilter({
    value,
    suggestions,
    onChange,
}: {
    value: string | undefined;
    suggestions: string[];
    onChange: (value: string | undefined) => void;
}) {
    function apply(raw: string) {
        const next = raw.trim() || undefined;
        if (next !== value) onChange(next);
    }

    return (
        <label className="filter-field">
            <span className="filter-label">Skill</span>
            <input
                key={value ?? ""}
                className="filter-select"
                list="skill-suggestions"
                defaultValue={value ?? ""}
                placeholder="e.g. React"
                onBlur={(e) => apply(e.currentTarget.value)}
                onKeyDown={(e) => {
                    if (e.key === "Enter") {
                        e.preventDefault();
                        apply(e.currentTarget.value);
                    }
                }}
            />
            <datalist id="skill-suggestions">
                {suggestions.map((s) => (
                    <option key={s} value={s} />
                ))}
            </datalist>
        </label>
    );
}
