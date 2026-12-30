// Read your own health insurance claims from ClaimFeed (https://claimfeed.app).

export const VERSION = "0.1.0";
export const SAMPLE_KEY = "cfk_SAMPLE-invented-claims-only-not-a-real-key";

const DEFAULT_BASE_URL = "https://claimfeed.app/api/v1";
const PAGE_SIZE = 200;
const MAX_RETRY_WAIT = 30; // the longest Retry-After, in seconds, that a call waits out

/** A request failed. `status` and `code` are undefined when no answer came. */
export class ClaimFeedError extends Error {
  constructor(message, { status, code, retryAfter } = {}) {
    super(message);
    this.name = new.target.name;
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

/** 2,000 or more claims match. Read one year at a time with fromDate and toDate. */
export class TooManyClaimsError extends ClaimFeedError {}

export class ClaimFeed {
  #key;
  #baseUrl;
  #timeout;
  #sleep;

  constructor({ key, baseUrl = DEFAULT_BASE_URL, timeout = 60_000, sleep = wait } = {}) {
    key = (key ?? globalThis.process?.env?.CLAIMFEED_KEY ?? "").trim();
    if (!key) {
      throw new TypeError(
        "No API key. Pass { key } or set CLAIMFEED_KEY. Create a key at " +
          "https://claimfeed.app/account, or use ClaimFeed.sample() for invented claims.",
      );
    }
    if (!/^[\x21-\x7e]+$/.test(key)) {
      throw new TypeError("The API key has a space or another character that no key has.");
    }
    this.#key = key;
    this.#baseUrl = checkedBaseUrl(baseUrl);
    this.#timeout = timeout;
    this.#sleep = sleep;
  }

  /** A client for the public sample: a year of invented claims, no account needed. */
  static sample(options = {}) {
    return new ClaimFeed({ ...options, key: SAMPLE_KEY });
  }

  /** The account behind the key. */
  me() {
    return this.#get("/me");
  }

  /** Your insurer connections and when each was last read. */
  async connections() {
    return (await this.#get("/connections")).connections;
  }

  /** Every matching claim with its line items, following pages for you. */
  async *claims({ fromDate, toDate, connectionId } = {}) {
    const seen = new Set();
    for (let page = 1; ; page++) {
      const answer = await this.#get("/claims", {
        from_date: fromDate,
        to_date: toDate,
        connection_id: connectionId,
        include: "lines",
        page_size: PAGE_SIZE,
        page,
      });
      if (answer.withheld_on_page?.count) {
        throw new ClaimFeedError("Some claims could not be read just now. Try again later.");
      }
      for (const claim of answer.claims) {
        if (seen.has(claim.id)) continue; // a new claim can shift a row to the next page
        seen.add(claim.id);
        yield claim;
      }
      if (!answer.has_next) return;
    }
  }

  /** One claim, with its line items and the names of its documents. */
  async claim(id) {
    if (typeof id !== "string" || ["", ".", ".."].includes(id)) {
      throw new TypeError("id is not a claim id");
    }
    return (await this.#get(`/claims/${encodeURIComponent(id)}`)).claim;
  }

  /** Totals grouped by "year", "patient" or "provider". */
  spending({ groupBy = "year", fromDate, toDate } = {}) {
    return this.#get("/spending", { group_by: groupBy, from_date: fromDate, to_date: toDate });
  }

  async #get(path, params = {}) {
    const url = new URL(this.#baseUrl + path);
    for (const [name, value] of Object.entries(params)) {
      if (value !== undefined && value !== null) url.searchParams.set(name, value);
    }
    for (let attempt = 1; ; attempt++) {
      let answer, text;
      try {
        answer = await fetch(url, {
          headers: {
            Authorization: `Bearer ${this.#key}`,
            Accept: "application/json",
            "User-Agent": `claimfeed-js/${VERSION}`,
          },
          redirect: "manual", // the key is never sent on to another address
          signal: AbortSignal.timeout(this.#timeout),
        });
        text = await answer.text();
      } catch (error) {
        const reason = error.cause?.code ?? error.cause?.message ?? error.message;
        throw new ClaimFeedError(`Could not reach ${this.#baseUrl}: ${reason}`);
      }
      if (answer.ok) {
        try {
          return JSON.parse(text);
        } catch {
          throw new ClaimFeedError(`${this.#baseUrl} did not answer with JSON.`);
        }
      }
      const failure = failureFrom(answer, text);
      if (failure.status === 429 && attempt === 1 && failure.retryAfter <= MAX_RETRY_WAIT) {
        await this.#sleep(failure.retryAfter * 1000);
      } else if (failure.status >= 500 && attempt < 3) {
        await this.#sleep(attempt * 1000);
      } else {
        throw failure;
      }
    }
  }
}

function wait(ms) {
  return new Promise((done) => setTimeout(done, ms));
}

function checkedBaseUrl(value) {
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new TypeError("baseUrl is not a usable address");
  }
  const local = ["localhost", "127.0.0.1"].includes(url.hostname);
  if (url.username || url.password || !(url.protocol === "https:" || (url.protocol === "http:" && local))) {
    throw new TypeError("baseUrl must start with https:// (http:// only for localhost)");
  }
  return url.href.replace(/\/+$/, "");
}

function failureFrom(answer, text) {
  const { status } = answer;
  if (status < 400) {
    return new ClaimFeedError(`The server answered with a redirect (${status}). It was not followed.`, { status });
  }
  let code;
  let message = `ClaimFeed answered with status ${status}.`;
  try {
    const { error } = JSON.parse(text);
    if (error.code && error.message) ({ code, message } = error);
  } catch {
    // not the API's own error, for example from a proxy
  }
  const header = answer.headers.get("retry-after") ?? "";
  const retryAfter = /^\d+$/.test(header) ? Number(header) : undefined;
  const tooMany = code === "invalid_request" && message.includes("2,000 or more");
  return new (tooMany ? TooManyClaimsError : ClaimFeedError)(message, { status, code, retryAfter });
}
