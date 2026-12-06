# SmartHelix: final report

Hackathon Project 2. Each section is written by the role that built that part, and is read in
this order. `report.pdf` is all of them in one file, with a cover and contents.

| # | Section | Role | File |
|---|---|---|---|
| 1 | Purpose and scope | 4 · Front-end | [introduction.md](introduction.md) |
| 2 | Data sources, the Spark runner and deduplication | 1 · Pipeline and worker | [pipeline.md](pipeline.md) |
| 3 | Back-end, database and API | 3 · Back-end, DB and infra | not written yet (`backend.md`) |
| 4 | Machine learning | 2 · Machine learning | [ml.md](ml.md) |
| 5 | The web app | 4 · Front-end | [frontend.md](frontend.md) |

Appendices, not in the PDF: [ml-evaluation.md](ml-evaluation.md) (all evaluation numbers),
[ml-examples.md](ml-examples.md) (good and bad matches) and
[ml-rating-sample.csv](ml-rating-sample.csv) (the sample for the team to rate).

**Building the PDF.** After changing any section, rebuild `report.pdf` and commit it with the
change:

```bash
pnpm install                       # once
PW_CHANNEL=chrome pnpm report      # uses the installed Chrome; without PW_CHANNEL, run
                                   # pnpm --filter @smarthelix/web exec playwright install chromium first
```

The script is `apps/web/scripts/report.mjs`. A missing section prints as "To be written", and
`## 2. Title` inside section 4 prints as "4.2 Title". Number figures across the whole report.

**Length.** The whole report is 8–15 pages. Sections 1 and 5 take about 4 together, 2 and 4
about 3 each, which leaves 2–3 for section 3.
