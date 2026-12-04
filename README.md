# Finance Research Tracker

A small website, hosted free on GitHub Pages, that lists **new reports from central banks, banks and fund houses** and links to them at the original publisher. A scheduled GitHub Action checks each source every 4 hours, adds anything new, and redeploys the site.

What you get:

- **Latest reports** – searchable and filterable by category, region, tier and source, with a NEW badge on anything found in the last 7 days.
- **Directory** – all 193 institutions from the research list (flagship reports, why they matter, cadence, access, key people), with the auto-tracked ones marked.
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
| Nothing found (filtered RSS) | Nothing matched the `include` filter this time | Normal for infrequent reports |
| "not a readable feed … bot-check page" | The site answered with a web page instead of the feed | The site is blocking automated requests; set `enabled: false` |

To stop checking a source without deleting it, add `enabled: false` to it.

**Test a URL from GitHub's servers** (sites often treat GitHub differently from your own computer): *Actions → Test a source → Run workflow*, paste the feed or page URL (and optionally a `link_pattern`), then open the run's "Probe" step to see exactly what came back.

---

## Sources included at launch

29 sources are configured (17 RSS feeds, 12 listing pages). On the first run from GitHub's servers (4 Dec 2026), 22 worked straight away and collected 361 reports:

Federal Reserve, NY Fed (Liberty Street Economics), ECB publications, Bank of England, Bank of Japan, BIS, FSB, Bank of Canada (two), RBA, EIA, RBC Economics, ING THINK, Howard Marks memos, Apollo Daily Spark, BlackRock Investment Institute, World Gold Council, TD Economics, GMO, Bridgewater, KKR and Berkshire Hathaway letters.

Three are switched off (`enabled: false`), with the reason in `config/sources.yaml`:
- **CBO** – its robots.txt asks automated tools not to fetch the feed.
- **Morgan Stanley** – its site did not answer requests from GitHub's servers.
- **SBI Research** – its site sends GitHub's servers a placeholder page instead of the research list.

The rest are being worked on. The Source health page shows their current state and, when a source finds nothing, what the publisher's site actually sent back:
- **RBI** – its firewall blocks some of GitHub's server addresses, so it works on some runs and not others. The `www.rbi.org.in` feeds are used, and the publications feed (MPR, FSR, Bulletin) is the dependable one.
- **IMF** – the link pattern was updated after the first run.
- **ECB policy decisions** – nothing matched, which is normal between ECB meetings.

Not included because they need JavaScript, block bots or are paywalled: Goldman Sachs, J.P. Morgan, Vanguard, PIMCO, IEA, CIBC, and all client-only bank research.

## Settings you might change

- **How often it runs** – edit the `cron` line in `.github/workflows/update.yml`. `17 */4 * * *` means every 4 hours at minute 17 (UTC). GitHub allows every 5 minutes at most, but please stay polite to publishers.
- **How much is kept** – `MAX_REPORTS_KEPT` (default 5,000) and `FEED_SIZE` (default 60) at the top of `scripts/fetch.py`.
- **Directory** – `site/data/directory.json` holds the 193 institutions; edit it like any JSON file.

## Good to know

- **GitHub pauses scheduled workflows** in public repositories after 60 days with no repository activity. If updates stop, open the Actions tab and re-enable the workflow.
- **Scheduled runs can be late** by some minutes when GitHub is busy.
- **Etiquette**: the tracker identifies itself, obeys each site's `robots.txt`, waits a second between requests to the same site, and fetches each page only a few times a day. Some publishers' terms of use restrict automated access; check them for any source you add, especially if you share the site publicly.
- **Preview locally**: `python -m http.server -d site 8000`, then open <http://localhost:8000>.

## Project layout

```
config/sources.yaml        what to check
scripts/fetch.py           the checker (RSS + page watcher)
tests/test_fetch.py        offline tests (run with: python -m pytest)
site/                      the website (plain HTML/CSS/JS, no build step)
  data/reports.json        reports found so far   (written by the workflow)
  data/status.json         source health          (written by the workflow)
  data/directory.json      the 193-institution directory
  feed.xml                 RSS feed of new reports (written by the workflow)
.github/workflows/update.yml   schedule, commit, deploy
```

Not investment advice. Titles and reports belong to their publishers.
