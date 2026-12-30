# claimfeed for Python

Read your own health insurance claims from Python: what was billed, what your plan paid and what you owe, with the services on each claim.

[ClaimFeed](https://claimfeed.app) signs in to your insurer's website at your direction and keeps checking for new claims. It works with [more than 280 insurers](https://claimfeed.app/insurers), including many that run employer plans. It costs $15 a year.

This is the official client. It is read-only, has no dependencies and needs Python 3.10 or newer.

## Try it without an account

```
pip install claimfeed
claimfeed spending --by patient
```

With no key set, the command reads a public sample: a year of invented claims for an invented family. In code:

```python
from claimfeed import ClaimFeed

cf = ClaimFeed.sample()

for claim in cf.claims(from_date="2026-01-01"):
    print(claim["service_date"], claim["provider"], claim["patient_responsibility"])

print(cf.spending("provider")["totals"])
```

## Read your own claims

1. Sign in at https://claimfeed.app, start your plan and connect your insurer.
2. Create an API key on your [account page](https://claimfeed.app/account).
3. Set it as `CLAIMFEED_KEY`, and use `ClaimFeed()` instead of `ClaimFeed.sample()`.

Treat the key like a password: anyone who has it can read your claims.

## What it can do

| Call | Gives you |
|---|---|
| `claims(from_date=, to_date=, connection_id=)` | Every matching claim with its line items, one at a time |
| `claim(claim_id)` | One claim, with the names of its documents |
| `spending(group_by, from_date=, to_date=)` | Totals by `"year"`, `"patient"` or `"provider"` |
| `connections()` | Your insurers and when each was last read |
| `me()` | The account behind the key |

Answers are plain dictionaries with type hints. An amount is `None` when the insurer gives none, which is not the same as zero. A date filter leaves out claims that have no service date.

A failed call raises `ClaimFeedError`, with `status` and `code`. An account with 2,000 or more matching claims raises `TooManyClaimsError`: read one year at a time.

In the terminal: `claimfeed claims`, `claimfeed claims --format csv > claims.csv`, `claimfeed spending`, `claimfeed connections`.

Every field is explained in the [API guide](https://claimfeed.app/api.html). Questions: hello@claimfeed.app. ClaimFeed is operated by TPA Stream Inc. MIT license.
