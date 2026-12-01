import { z } from "zod";

/** Cookie the API sets (HttpOnly). The browser never reads its value; middleware only checks it exists. */
export const AUTH_COOKIE_NAME = "tallyentry_token";

export const MIN_PASSWORD_LENGTH = 10;
export const MAX_PASSWORD_LENGTH = 128;

/** Same rules as services/api passwords.password_problem. The server is the authority. */
export function passwordProblem(password: string): string | null {
  if (password.length < MIN_PASSWORD_LENGTH) return `Use at least ${MIN_PASSWORD_LENGTH} characters`;
  if (password.length > MAX_PASSWORD_LENGTH) return `Use at most ${MAX_PASSWORD_LENGTH} characters`;
  if (password.toLowerCase() === password || password.toUpperCase() === password || !/\d/.test(password)) {
    return "Include upper and lower case letters and a number";
  }
  return null;
}

const email = z.string().trim().toLowerCase().email("Enter a valid email address").max(320);

const newPassword = z.string().superRefine((value, ctx) => {
  const problem = passwordProblem(value);
  if (problem) ctx.addIssue({ code: z.ZodIssueCode.custom, message: problem });
});

export const loginSchema = z.object({
  email,
  // Strength rules apply only when setting a password, never when checking one.
  password: z.string().min(1, "Enter your password").max(MAX_PASSWORD_LENGTH),
});
export type LoginValues = z.infer<typeof loginSchema>;

export const registerSchema = z
  .object({
    full_name: z.string().trim().min(1, "Enter your name").max(255),
    organization_name: z.string().trim().min(1, "Enter your company or firm name").max(255),
    email,
    contact_phone: z.string().trim().refine((value) => {
      const digits = value.replace(/\D/g, "");
      return digits.length >= 10 && digits.length <= 15;
    }, "Enter a valid mobile number with 10 to 15 digits"),
    referral_code: z
      .string()
      .trim()
      .optional()
      .transform((value) => value || undefined)
      .refine((value) => value === undefined || /^[A-Za-z0-9]{6}$/.test(value), "Enter a 6-character letters-and-numbers referral code"),
    password: newPassword,
    confirm_password: z.string(),
  })
  .refine((v) => v.password === v.confirm_password, {
    path: ["confirm_password"],
    message: "Passwords do not match",
  });
export type RegisterValues = z.infer<typeof registerSchema>;

export const forgotPasswordSchema = z.object({ email });
export type ForgotPasswordValues = z.infer<typeof forgotPasswordSchema>;

export const resetPasswordSchema = z
  .object({ password: newPassword, confirm_password: z.string() })
  .refine((v) => v.password === v.confirm_password, {
    path: ["confirm_password"],
    message: "Passwords do not match",
  });
export type ResetPasswordValues = z.infer<typeof resetPasswordSchema>;

/**
 * Only same-site relative paths are allowed as a post-login destination, so a crafted
 * `?next=https://evil.example` or `?next=//evil.example` cannot bounce users off-site.
 */
export function safeNextPath(next: string | null | undefined, fallback = "/dashboard"): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.includes("\\")) return fallback;
  if (/^\/(login|register|forgot-password|reset-password|verify-email|accept-invite)(\/|\?|$)/.test(next)) return fallback;
  return next;
}

export const AUTH_PATHS = ["/login", "/register", "/forgot-password", "/reset-password", "/verify-email", "/accept-invite"] as const;

export function isAuthPath(pathname: string): boolean {
  return AUTH_PATHS.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

/** A 6-digit authenticator code (spaces tolerated) or a recovery code such as "abcde-fghjk". */
export const totpCodeSchema = z
  .string()
  .transform((v) => v.replace(/\s+/g, ""))
  .pipe(z.string().regex(/^\d{6}$/, "Enter the 6-digit code"));

export const recoveryCodeSchema = z
  .string()
  .transform((v) => v.trim())
  .pipe(z.string().min(8, "Enter a recovery code").max(32));

export const inviteSchemaInput = z.object({
  email,
  role: z.enum(["admin", "member"]),
});
export type InviteValues = z.infer<typeof inviteSchemaInput>;

export const acceptInviteSchema = z
  .object({ full_name: z.string().trim().min(1, "Enter your name").max(255), password: newPassword, confirm_password: z.string() })
  .refine((v) => v.password === v.confirm_password, { path: ["confirm_password"], message: "Passwords do not match" });
export type AcceptInviteValues = z.infer<typeof acceptInviteSchema>;
