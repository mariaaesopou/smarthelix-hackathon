import {type CSSProperties, useEffect, useRef, useState} from "react";
import {Link, NavLink, Outlet, useLocation} from "react-router";

// On wide screens the search page does not scroll the window: only its list of results does.
const LIST_SCROLLER = ".browse-list";

export default function Layout() {
    const [showTop, setShowTop] = useState(false);
    const [topStyle, setTopStyle] = useState<CSSProperties | undefined>();
    const scroller = useRef<HTMLElement | null>(null);
    const {pathname} = useLocation();
    // Search covers the browse view and every open profile (/profiles/...).
    const onSearch = !pathname.startsWith("/analytics");

    // The "back to top" button shows once the page, or the list of results, has scrolled down a bit.
    // Over the list it sits in the list's own bottom-right corner, not over the profile beside it.
    useEffect(() => {
        function update() {
            const list = document.querySelector<HTMLElement>(LIST_SCROLLER);
            const listScrolls = !!list && list.scrollHeight > list.clientHeight + 1 && window.scrollY === 0;
            scroller.current = listScrolls ? list : null;
            setShowTop((listScrolls ? list!.scrollTop : window.scrollY) > 400);
            // Only a new place re-renders; scrolling alone keeps the same style.
            if (!listScrolls) return setTopStyle(undefined);
            // Only the side changes: the list always reaches the bottom of the screen, and its top
            // may be mid-glide (compactSearch) when this runs.
            const left = Math.round(list!.getBoundingClientRect().right - 56);
            setTopStyle((prev) => (prev?.left === left ? prev : {left, right: "auto"}));
        }
        update();
        // Scroll events do not bubble, so listen in the capture phase to hear the list's too.
        document.addEventListener("scroll", update, {passive: true, capture: true});
        window.addEventListener("resize", update);
        return () => {
            document.removeEventListener("scroll", update, {capture: true});
            window.removeEventListener("resize", update);
        };
    }, [pathname]);

    function toTop() {
        (scroller.current ?? window).scrollTo({top: 0, behavior: "smooth"});
    }

    return (
        <div className="app">
            <header className="navbar">
                <div className="navbar-start">
                    <Link to="/" className="navbar-brand" aria-label="SmartHelix home">
                        <span className="brand-icon" aria-hidden="true">
                            <HelixIcon />
                        </span>
                        <span>
                            <span className="brand-smart">Smart</span>
                            <span className="brand-helix">Helix</span>
                        </span>
                    </Link>
                    <nav className="navbar-nav" aria-label="Main">
                        <Link to="/" className={`nav-link${onSearch ? " active" : ""}`} aria-current={onSearch ? "page" : undefined}>
                            Search
                        </Link>
                        <NavLink to="/analytics" className={({isActive}) => `nav-link${isActive ? " active" : ""}`}>
                            Overview
                        </NavLink>
                    </nav>
                </div>
                <span className="navbar-tagline">SMEs, startups and freelancers in one search</span>
            </header>

            <main className="app-main">
                <Outlet />
            </main>

            <button
                type="button"
                className={`scroll-to-top${showTop ? " visible" : ""}`}
                style={topStyle}
                onClick={toTop}
                aria-label="Back to top"
                tabIndex={showTop ? 0 : -1}
            >
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 19V5M5 12l7-7 7 7" />
                </svg>
            </button>
        </div>
    );
}

function HelixIcon() {
    return (
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
            <path d="M7 2C7 8 17 8 17 12S7 16 7 22" />
            <path d="M17 2C17 8 7 8 7 12S17 16 17 22" />
            <path d="M9 5.5h6M9 18.5h6" opacity="0.6" />
        </svg>
    );
}
