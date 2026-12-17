import { z } from "zod";

/**
 * Response/request schemas mirroring services/api (see docs/BACKEND_CONTRACT.md).
 * Dates are ISO strings; decimals are strings (the API serializes Decimal as a string).
 */

export const connectorSchema = z.object({
  id: z.string().uuid(),
  name: z.string(),
  online: z.boolean(),
  last_seen_at: z.string().nullable(),
  revoked: z.boolean(),
});
export type Connector = z.infer<typeof connectorSchema>;

export const connectorCreatedSchema = connectorSchema.extend({
  /** Shown exactly once at creation. Never persist it in the browser. */
  device_token: z.string(),
  /** One-time code for the TallyEntry Bridge (valid ~15 minutes). Optional so an older API still works. */
  pairing_code: z.string().optional(),
  pairing_expires_at: z.string().optional(),
});
export type ConnectorCreated = z.infer<typeof connectorCreatedSchema>;

export const pairingCodeIssuedSchema = z.object({
  connector_id: z.string().uuid(),
  pairing_code: z.string(),
  pairing_expires_at: z.string(),
});
export type PairingCodeIssued = z.infer<typeof pairingCodeIssuedSchema>;

export const companySchema = z.object({
  id: z.string().uuid(),
  connector_id: z.string().uuid(),
  tally_guid: z.string(),
  name: z.string(),
  display_name: z.string().nullable().optional(),
  gstin: z.string().nullable().optional(),
  gst_state: z.string().nullable().optional(),
  gst_registration_type: z.string().nullable().optional(),
  tally_version: z.string().nullable(),
  financial_year_start: z.string().nullable(),
  financial_year_end: z.string().nullable(),
  last_discovered_at: z.string(),
});
export type Company = z.infer<typeof companySchema>;

export const jobStatusSchema = z.enum(["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "FAILED", "UNCERTAIN"]);
export type JobStatus = z.infer<typeof jobStatusSchema>;

export const jobSchema = z.object({
  id: z.string().uuid(),
  company_id: z.string().uuid().nullable(),
  connector_id: z.string().uuid(),
  action: z.string(),
  status: jobStatusSchema,
  result_payload: z.record(z.unknown()).nullable(),
  error: z.string().nullable(),
  created_at: z.string(),
  finished_at: z.string().nullable(),
});
export type Job = z.infer<typeof jobSchema>;

/** Result of a ledger create/update/delete. UNCERTAIN means it may have been applied in Tally. */
export const mutationResultSchema = z.object({
  job_id: z.string(),
  status: jobStatusSchema,
  result: z.record(z.unknown()).nullable().optional(),
  error: z.string().nullable().optional(),
});
export type MutationResult = z.infer<typeof mutationResultSchema>;

/** Ledger create form/request body. `opening_balance` stays a decimal string, never a float. */
export const ledgerCreateSchema = z.object({
  name: z.string().trim().min(1, "Name is required").max(255),
  parent_group: z.string().trim().min(1, "Group is required"),
  opening_balance: z
    .string()
    .trim()
    .regex(/^-?\d+(\.\d{1,4})?$/, "Enter a valid amount")
    .default("0"),
  narration: z.string().max(1000).optional(),
});
export type LedgerCreateInput = z.input<typeof ledgerCreateSchema>;

export const healthSchema = z.object({ status: z.string() });

export const userSchema = z.object({
  id: z.string().uuid(),
  email: z.string(),
  full_name: z.string(),
  email_verified: z.boolean(),
  mfa_enabled: z.boolean(),
  is_platform_admin: z.boolean().default(false),
  contact_phone: z.string().nullable().optional(),
});
export const orgSchema = z.object({ id: z.string().uuid(), name: z.string(), role: z.string() });

/** GET /auth/me and the body of login/register/switch-organization. */
export const sessionSchema = z.object({
  user: userSchema,
  organization: orgSchema,
  organizations: z.array(orgSchema),
});
export type Session = z.infer<typeof sessionSchema>;
export type Organization = z.infer<typeof orgSchema>;

export const subscriptionPaymentSchema = z.object({
  id: z.string().uuid(),
  payment_reference: z.string(),
  amount_paise: z.number(),
  status: z.enum(["pending", "approved", "rejected"]),
  submitted_at: z.string(),
  decided_at: z.string().nullable(),
  decision_note: z.string().nullable(),
});

export const billingSchema = z.object({
  organization_id: z.string().uuid(),
  status: z.enum(["pending", "trial_pending", "trial", "active", "expired", "legacy"]),
  starts_at: z.string().nullable(),
  expires_at: z.string().nullable(),
  price_paise: z.number(),
  term_days: z.number(),
  trial_days: z.number(),
  referral_code: z.string().nullable(),
  referral_rewards_paise: z.number(),
  referral_earned_paise: z.number(),
  referral_balance_paise: z.number(),
  payout_upi_id: z.string().nullable(),
  payout_contact_phone: z.string().nullable(),
  activation_count: z.number(),
  payments: z.array(subscriptionPaymentSchema),
});
export type Billing = z.infer<typeof billingSchema>;

export const adminOverviewSchema = z.object({
  organizations: z.array(z.object({
    organization_id: z.string().uuid(),
    organization_name: z.string(),
    owner_email: z.string().nullable(),
    owner_name: z.string().nullable(),
    payout_upi_id: z.string().nullable(),
    owner_contact_phone: z.string().nullable(),
    member_count: z.number(),
    referral_code: z.string(),
    referred_by_organization_id: z.string().uuid().nullable(),
    subscription_status: z.string(),
    starts_at: z.string().nullable(),
    expires_at: z.string().nullable(),
    activation_count: z.number(),
  })),
  users: z.array(z.object({
    user_id: z.string().uuid(),
    email: z.string(),
    full_name: z.string(),
    is_active: z.boolean(),
    is_deleted: z.boolean(),
    email_verified: z.boolean(),
    mfa_enabled: z.boolean(),
    contact_phone: z.string().nullable(),
    created_at: z.string(),
    organizations: z.array(z.object({ id: z.string().uuid(), name: z.string(), role: z.string() })),
  })),
  payments: z.array(subscriptionPaymentSchema.extend({
    organization_id: z.string().uuid(),
    organization_name: z.string(),
  })),
  referral_rewards: z.array(z.object({
    id: z.string().uuid(),
    referrer_organization_id: z.string().uuid(),
    referrer_organization_name: z.string(),
    referred_organization_id: z.string().uuid(),
    payment_id: z.string().uuid(),
    amount_paise: z.number(),
    status: z.string(),
    created_at: z.string(),
    paid_at: z.string().nullable(),
  })),
  payouts_due: z.array(z.object({
    organization_id: z.string().uuid(),
    organization_name: z.string(),
    owner_name: z.string(),
    owner_email: z.string(),
    payout_upi_id: z.string().nullable(),
    owner_contact_phone: z.string().nullable(),
    amount_paise: z.number(),
  })),
});
export type AdminOverview = z.infer<typeof adminOverviewSchema>;

export const adminAuditPageSchema = z.object({
  items: z.array(z.object({
    id: z.string().uuid(),
    actor_email: z.string(),
    organization_name: z.string().nullable(),
    target_user_id: z.string().uuid().nullable(),
    payment_id: z.string().uuid().nullable(),
    action: z.string(),
    reason: z.string(),
    created_at: z.string(),
  })),
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
});

export const importTemplateReviewSchema = z.object({
  id: z.string().uuid(),
  organization_id: z.string().uuid(),
  organization_name: z.string(),
  company_id: z.string().uuid(),
  company_name: z.string(),
  name: z.string(),
  kind: z.enum(["bank_statement", "invoice"]),
  file_format: z.enum(["spreadsheet", "pdf"]),
  mapping: z.record(z.string(), z.string()),
  successful_uses: z.number(),
  review_status: z.enum(["none", "pending", "approved", "rejected"]),
  created_at: z.string(),
  reviewed_at: z.string().nullable(),
  reviewed_by: z.string().nullable(),
  review_note: z.string().nullable(),
});

export const unsupportedFileSchema = z.object({
  id: z.string().uuid(),
  source: z.string(),
  organization_id: z.string().uuid(),
  organization_name: z.string().nullable(),
  company_id: z.string().uuid().nullable(),
  company_name: z.string().nullable(),
  reported_by: z.string(),
  filename: z.string(),
  content_type: z.string(),
  size_bytes: z.number(),
  sha256: z.string(),
  error_message: z.string(),
  status: z.string(),
  occurrences: z.number(),
  created_at: z.string(),
  last_seen_at: z.string(),
  resolved_at: z.string().nullable(),
  resolved_by: z.string().nullable(),
});

export const messageSchema = z.object({ message: z.string() });

/** POST /auth/login: a finished session, or a token for the second step when two-factor is on. */
export const loginResultSchema = z.discriminatedUnion("mfa_required", [
  z.object({ mfa_required: z.literal(true), mfa_token: z.string() }),
  z.object({
    mfa_required: z.literal(false),
    user: userSchema,
    organization: orgSchema,
    organizations: z.array(orgSchema),
  }),
]);
export type LoginResult = z.infer<typeof loginResultSchema>;

export const mfaSetupSchema = z.object({ secret: z.string(), otpauth_uri: z.string() });
export const mfaEnabledSchema = z.object({ recovery_codes: z.array(z.string()) });

export const invitePreviewSchema = z.object({
  organization_name: z.string(),
  email: z.string(),
  role: z.string(),
  account_exists: z.boolean(),
});

export const memberSchema = z.object({
  user_id: z.string().uuid(),
  email: z.string(),
  full_name: z.string(),
  role: z.string(),
  email_verified: z.boolean(),
  mfa_enabled: z.boolean(),
});
export type Member = z.infer<typeof memberSchema>;

export const inviteSchema = z.object({
  id: z.string().uuid(),
  email: z.string(),
  role: z.string(),
  created_at: z.string(),
  expires_at: z.string(),
});
export type Invite = z.infer<typeof inviteSchema>;
