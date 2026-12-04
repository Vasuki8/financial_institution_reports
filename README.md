# Finance Research Tracker

A small website, hosted free on GitHub Pages, that lists **new reports from central banks, banks and fund houses** and links to them at the original publisher. A scheduled GitHub Action checks each source every 4 hours, adds anything new, and redeploys the site.

What you get:

- **Latest reports** – searchable and filterable by category, region, tier and source, with a NEW badge on anything found in the last 7 days.
- **Directory** – all 193 institutions from the research list (flagship reports, why they matter, cadence, access, key people), with the auto-tracked ones marked and, for the rest, the reason they can't be tracked.
- **Source health** – which sources are working, which found nothing and which are failing, with the error.
- **RSS feed** (`feed.xml`) of new reports, so you can follow it in a feed reader or get email alerts through one.

What it deliberately does **not** do:

- It does **not copy or host reports**. They are copyrighted, so the site stores only the title, date and link.
- It **cannot track client-only or paid research** (e.g. BofA's Fund Manager Survey, Jefferies' GREED & fear, Kotak Institutional Equities). Those sit behind logins and stay in the Directory only.

---

## Set it up (about 10 minutes, no coding)

1. **Create a repository** on GitHub (e.g. `finance-research-tracker`).
   On a free GitHub account the repository must be **public** for GitHub Pages to work. Private repositories need a paid plan for Pages.
2. **Upload these files**: on the new repository's page choose *Add file → Upload files*, drag in the *contents* of this folder (including the hidden `.github` folder), and commit to `main`.
   If your file browser hides `.github`, upload it separately or use git:
   ```bash
   git init && git add . && git commit -m "Initial commit"
   git branch -M main
   git remote add origin https://github.com/<you>/<repo>.git
   git push -u origin main
   ```
3. **Turn on Pages**: *Settings → Pages → Build and deployment → Source: **GitHub Actions***.
4. **Run it once**: *Actions → Update reports → Run workflow*. The first run takes a few minutes.
5. **Open the site** at `https://<you>.github.io/<repo>/`. The link also appears in the workflow run summary.

From then on it updates itself every 4 hours.

**If the "Commit updated data" step fails with a permission error**, go to *Settings → Actions → General → Workflow permissions*, choose **Read and write permissions**, save, and run the workflow again.

### What the first run looks like

On a source's first successful run, everything already on its page is saved as the starting snapshot. Those items are listed on the site but are **not** marked NEW and are **not** put in the RSS feed. From the second run on, only genuinely new items get the NEW badge and go into the feed.

---

## Adding, fixing or removing sources

Sources live in [`config/sources.yaml`](config/sources.yaml). There are two kinds.

**`rss`** – the publisher offers an RSS/Atom feed. This is the most reliable kind.
```yaml
- id: boc
  name: Bank of Canada – publications
  institution: Bank of Canada          # must match a name in site/data/directory.json
  type: rss
  urls: [https://www.bankofcanada.ca/content_type/publications/feed/]
  include: 'Monetary Policy Report|Financial Stability'   # optional filter (regex)
```

**`page`** – no feed, so the tracker reads a listing page and picks up links whose URL matches `link_pattern`.
```yaml
- id: oaktree-memos
  name: Howard Marks memos
  institution: Oaktree Capital Management
  type: page
  urls: [https://www.oaktreecapital.com/insights/memos]
  link_pattern: '^https://www\.oaktreecapital\.com/insights/memo/[^/?#]+/?$'
```

To find a `link_pattern`, open the publisher's listing page, copy the address of two or three report links, and write a pattern that matches those and not the menu links.

**Test before you commit** (needs Python 3.10+):
```bash
pip install -r requirements.txt
python scripts/fetch.py --only oaktree-memos --dry-run
```
This prints what it finds and writes nothing. When it looks right, commit the change; the workflow runs automatically.

**When a source fails** (Source health page):

| Status | Usual cause | What to do |
|---|---|---|
| Failing – HTTP 403 / 429 | The site blocks automated requests or GitHub's servers | Look for an RSS feed instead, or remove the source |
| Failing – HTTP 404 | The page or feed moved | Find the new address and update `urls` |
| Nothing found (page source) | The site changed its link format, or now loads its list with JavaScript | Update `link_pattern`; if the list needs JavaScript, this simple tracker can't read it |
| "not a readable feed … bot-check page" | The site answered with a web page instead of the feed | The site is blocking automated requests; set `enabled: false` |

To stop checking a source without deleting it, add `enabled: false` to it.

**Test a URL from GitHub's servers** (sites often treat GitHub differently from your own computer): *Actions → Test a source → Run workflow*, paste the feed or page URL (and optionally a `link_pattern`), then open the run's "Probe" step to see exactly what came back.

---

## Sources included

70 sources are checked, covering **67 of the 193 institutions** in the Directory (central banks, the IMF, World Bank, BIS, banks' economics teams, fund houses, rating-adjacent research, consultancies, crypto and real-estate research). The full list, with each source's filter and notes, is in [`config/sources.yaml`](config/sources.yaml); the Source health page shows how each one did on the last run.

The other **126 institutions can't be tracked automatically**, and each Directory card says why:

| Reason | Institutions |
|---|---|
| Research is for paying subscribers or clients only | 32 |
| No feed, and the report list is loaded by scripts or behind a search | 44 |
| The site's robots.txt asks automated tools to stay out (the tracker obeys it) | 21 |
| The site refuses, errors on, or doesn't answer requests from GitHub's servers | 14 |
| The site sends automated readers an almost empty page (script-only or bot check) | 4 |
| Specific cases described on the card (stale or podcast-only feed, topic hubs only, a bot-check page, etc.) | 11 |

Five sources are kept in the config but switched off (`enabled: false`), with the reason next to each: CBO (robots.txt), Morgan Stanley (times out), SBI Research (placeholder page), Bain (script-built list) and the Thinking Ahead Institute (topic hubs, not papers).

Things to know about particular sources:
- **RBI** – its firewall blocks some of GitHub's server addresses, so the publications feed works on some runs and not others.
- **Filtered feeds** (ECB policy, RBI policy, WTO, US Treasury, SEBI, ICI) keep only certain kinds of item. A run where none of the latest items match still counts as working.
- **Listing pages** only show what the publisher puts in the page's HTML; some (GMO, PIMCO, Knight Frank) show just a few featured items.
- Some publishers' card links don't carry a clean title, so for Fidelity, JLL and T. Rowe Price the title is built from the report's web address (e.g. "Four ways growing dividends can add value for investors").

## Settings you might change

- **How often it runs** – edit the `cron` line in `.github/workflows/update.yml`. `17 */4 * * *` means every 4 hours at minute 17 (UTC). GitHub allows every 5 minutes at most, but please stay polite to publishers.
- **How much is kept** – `MAX_REPORTS_KEPT` (default 5,000) and `FEED_SIZE` (default 60) at the top of `scripts/fetch.py`.
- **Directory** – `site/data/directory.json` holds the 193 institutions; edit it like any JSON file. `not_tracked` is the reason shown on a card while no source covers that institution.

## Good to know

- **GitHub pauses scheduled workflows** in public repositories after 60 days with no repository activity. If updates stop, open the Actions tab and re-enable the workflow.
- **Scheduled runs can be late** by some minutes when GitHub is busy.
- **Etiquette**: the tracker identifies itself, obeys each site's `robots.txt`, waits a second between requests to the same site, and fetches each page only a few times a day. Some publishers' terms of use restrict automated access; check them for any source you add, especially if you share the site publicly.
- **Preview locally**: `python -m http.server -d site 8000`, then open <http://localhost:8000>.

## Project layout

```
config/sources.yaml        what to check
config/discover_targets.json  start pages used to look for feeds (Discover feeds workflow)
scripts/fetch.py           the checker (RSS + page watcher)
scripts/discover.py        looks for feeds and report lists on a publisher's pages
tests/test_fetch.py        offline tests (run with: python -m pytest)
site/                      the website (plain HTML/CSS/JS, no build step)
  data/reports.json        reports found so far   (written by the workflow)
  data/status.json         source health          (written by the workflow)
  data/directory.json      the 193-institution directory
  feed.xml                 RSS feed of new reports (written by the workflow)
.github/workflows/update.yml        schedule, commit, deploy
.github/workflows/test-source.yml   try a URL or a source from GitHub's servers
.github/workflows/discover.yml      look for feeds on publishers' sites
```

Not investment advice. Titles and reports belong to their publishers.
