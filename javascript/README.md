# claimfeed for JavaScript

Read your own health insurance claims from JavaScript: what was billed, what your plan paid and what you owe, with the services on each claim.

[ClaimFeed](https://claimfeed.app) signs in to your insurer's website at your direction and keeps checking for new claims. It works with [more than 270 insurers](https://claimfeed.app/insurers), including many that run employer plans. It costs $15 a year.

This is the official client. It is read-only, has no dependencies, includes TypeScript types and needs Node.js 20 or newer. Use it on your own computer or server, not in a web page, where visitors could see your key.

## Try it without an account

```
npx claimfeed spending --by patient
```

With no key set, the command reads a public sample: a year of invented claims for an invented family. In code, after `npm install claimfeed`:

```js
import { ClaimFeed } from "claimfeed";

const cf = ClaimFeed.sample();

for await (const claim of cf.claims({ fromDate: "2026-01-01" })) {
  console.log(claim.service_date, claim.provider, claim.patient_responsibility);
}

console.log((await cf.spending({ groupBy: "provider" })).totals);
```

## Read your own claims

1. Sign in at https://claimfeed.app, start your plan and connect your insurer.
2. Create an API key on your [account page](https://claimfeed.app/account).
3. Set it as `CLAIMFEED_KEY`, and use `new ClaimFeed()` instead of `ClaimFeed.sample()`.

Treat the key like a password: anyone who has it can read your claims.

## What it can do

| Call | Gives you |
|---|---|
| `claims({ fromDate, toDate, connectionId })` | Every matching claim with its line items, one at a time |
| `claim(id)` | One claim, with the names of its documents |
| `spending({ groupBy, fromDate, toDate })` | Totals by `"year"`, `"patient"` or `"provider"` |
| `connections()` | Your insurers and when each was last read |
| `me()` | The account behind the key |

An amount is `null` when the insurer gives none, which is not the same as zero. A date filter leaves out claims that have no service date.

A failed call throws `ClaimFeedError`, with `status` and `code`. An account with 2,000 or more matching claims throws `TooManyClaimsError`: read one year at a time.

In the terminal: `npx claimfeed claims`, `npx claimfeed claims --json`, `npx claimfeed spending`, `npx claimfeed connections`.

Every field is explained in the [API guide](https://claimfeed.app/api.html). Questions: hello@claimfeed.app. ClaimFeed is operated by TPA Stream Inc. MIT license.
