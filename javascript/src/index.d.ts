// Field meanings: https://claimfeed.app/api.html

export const VERSION: string;
export const SAMPLE_KEY: string;

export interface LineItem {
  service_date: string | null;
  procedure_code: string | null;
  description: string | null;
  billed: number | null;
  allowed: number | null;
  plan_paid: number | null;
  patient_responsibility: number | null;
}

export interface ClaimBase {
  id: string;
  service_date: string | null;
  patient: string;
  provider: string | null;
  insurer: string | null;
  status: string | null;
  billed: number | null;
  allowed: number | null;
  plan_paid: number | null;
  patient_responsibility: number | null;
  sample: boolean;
}

export interface Claim extends ClaimBase {
  line_items: LineItem[] | null;
}

export interface ClaimDetail extends ClaimBase {
  service_end_date: string | null;
  patient_relationship: string;
  connection_id: string | null;
  line_items: LineItem[];
  documents: string[];
}

export interface Connection {
  id: string;
  insurer: string;
  status: string;
  status_label: string;
  last_successful_sync: string | null;
  sample: boolean;
}

export interface Account {
  plan: string;
  connections: number;
  key_name: string;
  key_expires_at: string | null;
}

export interface SpendingGroup {
  key: string;
  claims: number;
  billed: number;
  allowed: number;
  plan_paid: number;
  patient_responsibility: number;
  claims_without_amounts: number;
  claims_in_process: number;
  claims_without_allowed_amount: number;
  claims_without_plan_paid: number;
  claims_without_patient_responsibility: number;
}

export type GroupBy = "year" | "patient" | "provider";

export interface Spending {
  group_by: GroupBy;
  from_date: string | null;
  to_date: string | null;
  groups: SpendingGroup[];
  totals: SpendingGroup;
  withheld: { count: number; reasons: string[] };
  sample: boolean;
}

export interface Options {
  /** Defaults to the CLAIMFEED_KEY environment variable. */
  key?: string;
  baseUrl?: string;
  /** Milliseconds for one request. Default 60000. */
  timeout?: number;
  /** Replaces the wait between retries, for tests. */
  sleep?: (ms: number) => Promise<void>;
}

/** Service dates, YYYY-MM-DD, inclusive. A date filter leaves out claims with no service date. */
export interface DateRange {
  fromDate?: string;
  toDate?: string;
}

export class ClaimFeed {
  constructor(options?: Options);
  static sample(options?: Omit<Options, "key">): ClaimFeed;
  me(): Promise<Account>;
  connections(): Promise<Connection[]>;
  claims(options?: DateRange & { connectionId?: string }): AsyncGenerator<Claim, void, undefined>;
  claim(id: string): Promise<ClaimDetail>;
  spending(options?: DateRange & { groupBy?: GroupBy }): Promise<Spending>;
}

export class ClaimFeedError extends Error {
  constructor(message: string, details?: { status?: number; code?: string; retryAfter?: number });
  status?: number;
  code?: string;
  retryAfter?: number;
}

export class TooManyClaimsError extends ClaimFeedError {}
