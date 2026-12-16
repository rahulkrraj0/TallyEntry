# TallyEntry Web

Next.js (App Router) + TypeScript strict + Tailwind + TanStack Query + Zustand + Zod.

```bash
cp .env.example .env.local   # set API_PROXY_TARGET (or NEXT_PUBLIC_API_URL)
npm install
npm run dev
npm run typecheck && npm run lint && npm test   # 30 unit tests
```

## What exists
- App shell: collapsible sidebar (all spec sections), top bar (company selector, FY chip, connector status, theme).
- Dashboard: live connector status and jobs; accounting figures/charts shown as **Unavailable** (no report endpoints).
- Typed API client (Zod-validated, cookie auth, cancellation, no auto-retry for writes), error mapping, backoff helper.
- Every sidebar route resolves: unsupported modules explain the missing backend contract.
- `docs/BACKEND_CONTRACT.md`: real endpoints, auth model, and the list of missing contracts.

## Screens built on the real API
Companies (discover, choose active), Tally connector (register with one-time token, revoke), Ledgers (search, group filter, sort, pagination, create, edit, delete, refresh from Tally), Jobs & activity, Users & permissions (members, roles, invitations), Security (two-step verification). See `SETUP.md` to run everything.

## User help
After signing in, open **Help & Support** from the sidebar for the in-app user guide, setup and troubleshooting steps, and the support email address.

## Demo billing and referrals
New organizations can start a five-day free trial when the Bridge is activated; a Bridge device can start only one organization trial. The Subscription page displays a generated ₹1,100 UPI payment QR for `rahulkrraj0@axl`. Owners submit the UPI UTR/reference for manual administrator verification. Configure platform-admin email addresses in the API environment; each admin must verify their account. Two-step verification is optional. Admins can activate subscriptions for 28 days and review ₹100 referral credits for approved renewals. Users cannot apply their own referral code. Signup requires a mobile number; referral payout UPI ID and contact number can be maintained on the billing page. The platform-admin page shows organizations with their users nested in a tree, mobile numbers, subscription data, and referral payout details. Audit entries are paginated newest-first, 25 per page. Admin account deletion is a soft delete that disables sign-in and preserves records; organization owners must be transferred before deletion. File uploads require an active, unexpired trial or paid subscription.

## Authentication
Pages: `/login`, `/register`, `/forgot-password`, `/reset-password?token=`. The dashboard `AuthGate` confirms the session with `GET /auth/me`; an unauthenticated API response returns the visitor to sign-in. API authentication, rather than web-host cookie visibility, protects dashboard routes.
The session is an HttpOnly cookie set by the API; the browser never stores a token.
Sign-out, organization switching and the account menu are live. Also: email verification banner and `/verify-email`, `/accept-invite`, two-step sign-in with authenticator codes or recovery codes, silent session refresh on 401.

## Not done yet
- Everything outside the screens above (vouchers, reports, other masters, inventory, documents) needs backend endpoints first.
- Ledger fields beyond name, group, opening balance and narration (GST, bank, mailing, credit limit).
- Browser WebSocket: none in backend; status is polled every 15s.
- **Not yet compiled**: dependencies were not installed in the build environment. Run the commands above first.
