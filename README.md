# claimfeed-sync

Your health insurance claims. As data, from one feed. ClaimFeed collects the claims your insurers show you and gives them back through a read-only JSON API, so you can keep them in a spreadsheet or a database. ClaimFeed costs $15 a year.

`claimfeed-sync` is a small example client for that API. It uses only the Python standard library (Python 3.10 or newer) and has no dependencies. You can run it as one file or install it.

## Quick start

With no key set, the tool reads the published sample key, which returns 59 invented claims. You do not need an account.

```
git clone <this repository>
cd claimfeed-examples
python3 claimfeed_sync.py csv claims.csv
```

The tool says on stderr that it is using the sample key. From the checkout you can also run it as an installed command, for example `pipx run --spec . claimfeed-sync csv claims.csv` or `uv run claimfeed_sync.py csv claims.csv`.

To read your own claims, sign in at https://claimfeed.app, connect your insurer, create a key on your account page, and set it:

```
export CLAIMFEED_KEY="cfk_..."
```

`CLAIMFEED_API_KEY` is accepted as a second name. You can pass `--key` instead. The key is sent only in the `Authorization` header and is never printed. Treat it like a password.

## Commands

```
claimfeed-sync csv claims.csv      # write every claim to a spreadsheet file
claimfeed-sync sqlite claims.db    # keep a SQLite database up to date
claimfeed-sync json                # print claims as JSON lines on stdout
```

Options for all three: `--key KEY`, `--base-url URL` (for testing), `--from-year YEAR` (see below). `sqlite` also takes `--prune`.

- `csv` overwrites the file each time.
- `sqlite` stores each claim by its id. A second run adds new claims, updates changed ones and leaves the rest alone, so it is safe to repeat. It prints how many were added, updated and unchanged. A claim that is In Process becomes Processed later and gains its amounts, which is why a repeat run can update rows. Without `--prune`, a claim that disappears from the feed stays in your database; with `--prune` it is deleted.
- `json` prints one claim per line, line items included, for use with `jq` or your own program.

The tool asks for 200 claims per request and follows every page. One request can read at most 1,999 claims. If your account has more, the tool reads one year at a time on its own. You can also set `--from-year` to read year by year back to that year. Claims with no service date are found only by the all-claims read.

If something goes wrong, the tool prints one line to stderr and exits with status 1. It handles a rejected key (401), rate limits (429, waiting only if `Retry-After` is 30 seconds or less) and server errors (5xx, retried twice).

## Cron

Run it once a day with your own key:

```
17 6 * * *  CLAIMFEED_KEY=cfk_... /usr/bin/python3 /home/you/claimfeed-examples/claimfeed_sync.py sqlite /home/you/claims.db
```

ClaimFeed checks your insurer about once a day after the first 60 days, so a daily run is enough.

## Columns

| Column | Meaning |
|---|---|
| `id` | The claim's id. Treat it as text. |
| `service_date` | First day of service, `YYYY-MM-DD`; empty if the insurer gives none |
| `patient` | Patient name as the insurer gives it |
| `provider` | Provider name as the insurer gives it |
| `insurer` | Insurer of the connection the claim came through |
| `status` | Status as the insurer gives it, such as In Process or Processed |
| `billed` | What the provider charged, in US dollars |
| `allowed` | The amount the plan allows |
| `plan_paid` | What the plan paid |
| `patient_responsibility` | What the insurer says the patient owes |
| `sample` | `true` for invented sample claims |
| `line_items` | The claim's services as JSON: service date, procedure code, description and the four amounts |

An amount is empty (CSV) or null (SQLite, JSON) when the insurer gives none. That is not the same as zero. In the SQLite database, each row also keeps the whole claim as JSON in a `data` column, and `first_seen` and `last_changed` times in UTC.

## Tests

```
python3 -m unittest discover -s tests -t .
CLAIMFEED_LIVE=1 python3 -m unittest tests.test_sync.TestLive   # optional, uses the real sample key
```

The default tests run against a small fake server on your own machine and use no network.

## More

- API guide: https://claimfeed.app/api.html
- Supported insurers: https://claimfeed.app/insurers

ClaimFeed is run by TPA Stream Inc. This example is released under the MIT licence (see `LICENSE`).
