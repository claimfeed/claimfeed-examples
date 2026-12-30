#!/usr/bin/env node
import { parseArgs } from "node:util";
import { ClaimFeed, ClaimFeedError, SAMPLE_KEY, VERSION } from "./index.js";

const HELP = `Read your own health insurance claims from ClaimFeed.

  claimfeed claims [--json] [--from YYYY-MM-DD] [--to YYYY-MM-DD]
  claimfeed spending [--by year|patient|provider] [--from ...] [--to ...]
  claimfeed connections

Set CLAIMFEED_KEY to read your own claims. Without it, you see invented sample claims.`;

const money = (n) =>
  n === null ? "-" : n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Print rows in columns; the last `right` columns are aligned right. */
function table(rows, right) {
  const widths = rows[0].map((_, i) => Math.max(...rows.map((row) => row[i].length)));
  const left = widths.length - right;
  for (const row of rows) {
    console.log(row.map((c, i) => (i < left ? c.padEnd(widths[i]) : c.padStart(widths[i]))).join("  ").trimEnd());
  }
}

async function run(command, options, client) {
  const range = { fromDate: options.from, toDate: options.to };
  if (command === "connections") {
    const rows = (await client.connections()).map((c) => [c.insurer, c.status_label, c.last_successful_sync ?? "never"]);
    table([["INSURER", "STATUS", "LAST READ"], ...rows], 0);
  } else if (command === "spending") {
    const answer = await client.spending({ groupBy: options.by, ...range });
    const rows = [...answer.groups, answer.totals].map((g) => [
      g.key, String(g.claims), money(g.billed), money(g.plan_paid), money(g.patient_responsibility),
    ]);
    table([[options.by.toUpperCase(), "CLAIMS", "BILLED", "PLAN PAID", "YOU OWE"], ...rows], 4);
  } else {
    const rows = [["DATE", "PATIENT", "PROVIDER", "STATUS", "BILLED", "PLAN PAID", "YOU OWE"]];
    for await (const c of client.claims(range)) {
      if (options.json) console.log(JSON.stringify(c));
      else {
        rows.push([
          c.service_date ?? "-", c.patient, c.provider ?? "-", c.status ?? "-",
          money(c.billed), money(c.plan_paid), money(c.patient_responsibility),
        ]);
      }
    }
    if (!options.json) table(rows, 3);
  }
}

process.stdout.on("error", (error) => {
  if (error.code === "EPIPE") process.exit(0); // for example, piped into head
  throw error;
});

try {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      by: { type: "string", default: "year" },
      from: { type: "string" },
      to: { type: "string" },
      json: { type: "boolean" },
      help: { type: "boolean", short: "h" },
      version: { type: "boolean" },
    },
  });
  const [command, ...extra] = positionals;
  if (values.version) console.log(VERSION);
  else if (values.help) console.log(HELP);
  else if (extra.length || !["claims", "spending", "connections"].includes(command)) {
    console.error(HELP);
    process.exitCode = 2;
  } else {
    const key = process.env.CLAIMFEED_KEY?.trim();
    if (!key) console.error("CLAIMFEED_KEY is not set: these are invented sample claims.");
    await run(command, values, new ClaimFeed({ key: key || SAMPLE_KEY }));
  }
} catch (error) {
  if (!(error instanceof ClaimFeedError || error instanceof TypeError)) throw error;
  console.error(`claimfeed: ${error.message}`);
  process.exitCode = 1;
}
