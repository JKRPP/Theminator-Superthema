# Das Superthema

Two random debate topics from the same format and language are shown side by side, and visitors vote for the better one. Every vote is stored so the topics can be ranked and analysed later. Topics come from [Der Theminator](https://themen.krapp.io/) ([achte_minute_scraper](https://github.com/JKRPP/achte_minute_scraper)).

## How it works

- **Topic sync** (`app/topics_sync.py`): runs at startup and then hourly. It fetches `topics.csv` from `TOPICS_URL` and collapses the rows into distinct topics.
  - A topic's identity is its normalised text + factsheet within one format and language.
  - The same topic used at several tournaments therefore becomes one votable topic, and its `occurrences` are counted.
  - Topics that disappear from the CSV are set to `active = 0`, so their votes are kept.
  - Only rows dated from `MIN_DATE` (2016-01-01) onwards count. Older and undated rows are skipped, as are rows with an empty topic or the format `unbekannt`. A topic used both before and after that date is kept, but only its later uses count towards `occurrences` and `first_date`. A CSV with no usable rows is rejected.
- **Pairing** (`app/pairing.py`): two distinct active topics from the chosen pool, in random order. A voter never gets the same pair twice in a row. The default format `BEIDE` ("Beide") draws from all formats of the chosen language, but both topics always share one format. Each format is picked in proportion to its number of topics, so every topic is equally likely to appear.
- **Shareable links** (`static/app.js`): the address bar always shows the current pool, e.g. `/?format=OPD&language=de` or `/?format=beide&language=de`, so it can be copied and sent. Opening such a link selects that pool, ahead of the last pool used on the device. Languages are written as `de`/`en`.
- **Voting** (`app/main.py`): every pair shown is recorded as a matchup bound to the voter's anonymous cookie. A vote is accepted once per matchup, only from that voter, and only within 24 hours.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/pools` | Format/language combinations with at least two topics |
| GET | `/api/pair?format=BP&language=GERMAN` | New matchup: `{matchup_id, a, b, mine, total}`; `format=BEIDE` pairs within any one format |
| POST | `/api/vote` | `{matchup_id, result: "A" \| "B" \| "TIE"}` → `{mine, total}` |
| POST | `/api/skip` | `{matchup_id}` |
| GET | `/api/stats` | `{mine, total}` |
| GET | `/api/info` | Impressum contact details |
| GET | `/api/export` | Database snapshot download, password-protected (see below) |

## Database

SQLite at `DB_PATH`, in WAL mode.

- `topics`: distinct topics with their pool, `occurrences`, first and last date, and the `active` flag.
- `matchups`: every pair shown, with `voter_id`, `issued_at` and `skipped_at`. Topic A is the one shown on the left (desktop) or on top (phone), so position effects can be analysed.
- `votes`: one per matchup, with `result` and `decision_ms`. `decision_ms` is the server-side time between showing the pair and the vote, useful for filtering out careless clicking.

Voters are only identified by a random UUID in the `st_voter` cookie. IP addresses are never stored; they are only held in memory for rate limiting.

## Running locally

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest
```

PowerShell:

```powershell
$env:TOPICS_URL = "https://themen.krapp.io/topics.csv"
$env:COOKIE_SECURE = "0"         
uvicorn app.main:app --reload
```

Then open http://localhost:8000.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `TOPICS_URL` | `http://motion-website/topics.csv` | URL or file path of the Theminator's topics CSV |
| `DB_PATH` | `superthema.db` (`/data/superthema.db` in Docker) | SQLite file |
| `MIN_DATE` | `2016-01-01` | Topic uses before this date (ISO format) are ignored |
| `SYNC_INTERVAL_SECONDS` | `3600` | How often the topics are re-synced |
| `COOKIE_SECURE` | `1` | Set to `0` for local development over http |
| `EXPORT_PASSWORD` | unset | Password for `/api/export`; while unset the download is turned off |
| `DISABLE_SYNC` | unset | `1` turns off the sync (used by the tests) |
| `IMPRESSUM_NAME`, `IMPRESSUM_STREET`, `IMPRESSUM_CITY`, `IMPRESSUM_EMAIL` | placeholders | Impressum shown in the footer dialog; same variables as the Theminator |

## Deployment

To run this project on a server, use the docker-compose file to create a docker container.

## Backups and analysis

The simplest way is the download: set `EXPORT_PASSWORD` in `.env`, open `https://superthema.krapp.io/api/export`. The browser asks for a user name and password; the user name can be anything. You get a consistent snapshot named `superthema-YYYY-MM-DD.db`. From a script:

```bash
curl -u export:"$EXPORT_PASSWORD" -o superthema.db https://superthema.krapp.io/api/export
```

After 10 wrong passwords from one IP address, further attempts are refused for 15 minutes. The password travels with every request, so only use it over https.