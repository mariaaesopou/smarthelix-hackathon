# The web app

The web app (`apps/web`) is how people use the directory. It is a React 19 single-page app in
TypeScript, built with Vite and routed with React Router. It reads only from the API, through
one typed client whose types are generated from the team's shared JSON Schemas, so a change in
a schema breaks the build instead of the page. It has three pages, Search, Profile and
Overview, and works on desktop and phone.

## 1. Search

One box searches names, skills, services and regions, in Greek or English. Next to it are the
profile type (all, SME, young entrepreneur, freelancer) and five filters: sector, region,
source, cluster and skill. The count of results comes from the API.

- **The search is in the address.** Query, filters and page are kept in the URL
  (`/?q=accounting&region=Attica`), so a search can be bookmarked or shared, and the browser's
  Back button returns to it.
- **Nothing jumps while loading.** The previous results stay on screen, dimmed, until the new
  ones arrive. When the list scrolls, the search bar folds into a compact bar and the filters
  fold away.
- **Desktop: list and profile side by side.** A profile opens next to the list (Figure 3), so
  the list keeps its place and the next card is one click away.
- **Phone: a full-screen sheet.** The profile slides over the list (Figure 5). The page behind
  it cannot be reached with the keyboard or a screen reader, focus moves into the sheet, and
  "Results" returns to the same place in the list.

![Search and a profile, with the window that explains a score](figures/ui-search-profile.png)

*Figure 3. Search for "accounting", a profile open beside the list, and the window that
explains why a similar profile is "Close".*

## 2. Profile and recommendations

A profile shows its type, sector, region and cluster, its skills, services and needs ("Looking
for"), and a link to the page at its source. When a source gives no description, the page says
so instead of leaving a gap. Below are the recommendations from the ML section.

**Similar profiles** show a label (Very close from 90%, Close from 60%, Related below that)
rather than a bare percentage. A good match often scores only around 50–60% text
similarity, so a percentage alone made strong matches look weak. Four are shown, and the
rest of the top 10 are behind "Show all".

**Potential partners** show their score and the needs they cover, in the profile's own words
("Covers: website maintenance"). When the needs were guessed because the source states none,
a "Suggested" badge says so, and its tooltip names the rule that guessed them.

**Potential clients** appear on freelancer profiles only. They read the partner lists the
other way round: the profiles that have this freelancer among their potential partners, that
is, who might hire them ("Needs: web development"). No new ML runs for this: the API reads
the same matching results, sorted by score, so the evaluation of partners covers these
pairs too.

**Why this score?** Pressing a label or a score opens a small window that explains it
(Figure 3). It is worked out in the browser from the two profiles, with no new ML: the score
stays the one Spark computed.

- **Partners:** the needs this partner offers and the ones it does not, the two small boosts
  (same region, different kind of business), and, for guessed needs, that the score is
  weighed down, and that a provider offering many other things scores lower, so focused
  providers come first. These are the parts the formula adds up, shown without their weights.
- **Clients:** the same score seen from the freelancer's side: the client's needs this
  freelancer offers, and the same two boosts.
- **Similar profiles:** the skills and the words both profiles use (the other profile's
  services are loaded when the window opens). This is a guide, and the window says so: the
  score also weighs every word by how rare it is and joins forms of a Greek word, which a
  short list cannot show.

**Your path.** Opening a recommendation from a profile keeps a trail of the
profiles visited, so a chain of recommendations can be followed and retraced in one click.

## 3. Overview

The Overview page (Figure 4) shows who is in the directory: the total, the share of each
profile type, the count per source, a map of Greece by region and a list by sector. Every bar
and every region links to the search with that filter set. The map's five shades of one blue
step on a square-root scale, so Attica, with about 3,200 profiles, does not leave every other
region in the lightest shade.

![The Overview page](figures/ui-overview.png)

*Figure 4. The Overview page during development, on an earlier run with 7,404 profiles.*

![The app on a phone](figures/ui-phone.png)

*Figure 5. On a phone: search (left) and a profile as a full-screen sheet (right).*

## 4. Quality

- **Every state is designed.** Each page has a loading state, an empty state ("No profiles
  match your search") and an error state in plain words, and an unknown address shows a
  not-found page.
- **Accessibility.** Everything works with the keyboard, the filters and the score window close
  with Escape, controls carry labels for screen readers, and animations stop when the system
  asks for reduced motion.
- **Unit tests** (10, `node:test`) check the score explanations: Greek words match without
  accents, stock phrases and the profiles' own names are left out, and the closeness labels
  change exactly at their thresholds. CI runs them on every pull request.
- **End-to-end tests** (4, Playwright) run against the running stack: search and open a
  profile, open a profile by its address, open and close a score window, and the same search
  on a phone. They read the expected counts from the API while they run, so a new import does
  not break them. They are not in CI yet, because that job would also have to start the API,
  the web app and a browser.
