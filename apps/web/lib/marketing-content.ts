export const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || "https://tallyentry.com").replace(/\/+$/, "");

export interface MarketingPageData {
  title: string;
  metaTitle: string;
  description: string;
  eyebrow: string;
  paragraphs: string[];
  bullets?: string[];
  sections?: Array<{
    heading: string;
    paragraphs: string[];
    bullets?: string[];
  }>;
  comparison?: {
    heading: string;
    columns: [string, string, string];
    rows: Array<{
      criterion: string;
      values: [string, string, string];
    }>;
  };
  faqs?: Array<{
    question: string;
    answer: string;
  }>;
  ctaLabel?: string;
  ctaHref?: string;
  contactDetails?: {
    email: string;
    phone: string;
  };
  availability?: "available" | "partial" | "planned";
  pricePlan?: {
    name: string;
    amount: string;
    period: string;
    inclusions: string[];
  };
}

export function findMarketingPage(
  pages: Record<string, MarketingPageData>,
  slug: string,
): MarketingPageData | undefined {
  return pages[slug];
}

export const featurePages = {
  banking: {
    title: "Bank statement import for Tally",
    metaTitle: "Bank Statement Import for Tally | TallyEntry",
    description: "Import PDF, image, CSV and Excel bank statements, match transactions to Tally ledgers, review entries and post approved vouchers with TallyEntry.",
    eyebrow: "Banking · Available",
    paragraphs: [
      "Bring bank statement transactions into a clear review workflow instead of re-entering every line by hand. TallyEntry supports statement uploads in PDF, image, CSV and Excel formats.",
      "Review extracted dates, narrations and amounts, apply ledger suggestions or saved narration rules, then approve the entries you want to send to your connected Tally company.",
    ],
    bullets: ["PDF, image, CSV and Excel statement uploads", "Ledger suggestions and reusable narration rules", "Review and approve before posting to Tally"],
    ctaLabel: "Explore bank statements",
    ctaHref: "/register",
    availability: "available",
  },
  "invoice-scan": {
    title: "Invoice document workspace",
    metaTitle: "Invoice Document Workspace for Tally | TallyEntry",
    description: "Keep invoice documents organized with TallyEntry. See what document tools are currently available and create a workspace for your Tally team.",
    eyebrow: "Documents · In progress",
    paragraphs: [
      "TallyEntry includes document upload and organization tools for accounting workflows. Automated invoice OCR and field extraction are not available yet, so uploaded invoices still need to be reviewed and entered using your existing process.",
      "We keep this page specific about what is ready today, so your team can choose the right process without expecting automation that is not yet available.",
    ],
    bullets: ["Organize accounting documents in your workspace", "Automated invoice OCR is not yet available", "Use the existing Tally workflow for invoice entry"],
    ctaLabel: "Create an account",
    ctaHref: "/register",
    availability: "partial",
  },
  purchase: {
    title: "Purchase workflows for Tally",
    metaTitle: "Purchase Workflows for Tally | TallyEntry",
    description: "Explore purchase voucher workflows in TallyEntry, with connected-company access and clear visibility into what is available in your workspace.",
    eyebrow: "Accounting · Workspace feature",
    paragraphs: [
      "TallyEntry brings Tally company workflows into a browser-based workspace. Purchase voucher pages are available after you connect a company and sign in.",
      "Use the workspace to work with your Tally data, while keeping source documents and accounting entries in their intended review flow.",
    ],
    bullets: ["Work with purchase vouchers in your connected company", "Access requires a TallyEntry account and connected Bridge", "Check entries in Tally before relying on them for filing"],
    ctaLabel: "Create an account",
    ctaHref: "/register",
    availability: "available",
  },
  sales: {
    title: "Sales workflows for Tally",
    metaTitle: "Sales Workflows for Tally | TallyEntry",
    description: "Access sales voucher workflows for your connected Tally company with TallyEntry’s browser-based accounting workspace.",
    eyebrow: "Accounting · Workspace feature",
    paragraphs: [
      "TallyEntry provides browser access to sales voucher workflows for a company connected through the Tally Bridge.",
      "Sign in to choose your company and work with the available Tally data. Review accounting output in Tally as part of your normal checks.",
    ],
    bullets: ["Access sales voucher pages in the workspace", "Connect the Windows computer running Tally", "Use your existing accounting review process"],
    ctaLabel: "Create an account",
    ctaHref: "/register",
    availability: "available",
  },
  "credit-note": {
    title: "Credit note workflows for Tally",
    metaTitle: "Credit Note Workflows for Tally | TallyEntry",
    description: "Work with credit note voucher data for a connected Tally company through the TallyEntry accounting workspace.",
    eyebrow: "Vouchers · Workspace feature",
    paragraphs: [
      "TallyEntry provides access to credit note voucher workflows for your connected Tally company. Sign in to select a company and view the available voucher tools.",
      "Keep your source records available and verify the resulting voucher in Tally before completing your accounting checks.",
    ],
    bullets: ["Credit note voucher workspace", "Requires a connected Tally company", "Review records in Tally after processing"],
    ctaLabel: "Create an account",
    ctaHref: "/register",
    availability: "available",
  },
  "debit-note": {
    title: "Debit note workflows for Tally",
    metaTitle: "Debit Note Workflows for Tally | TallyEntry",
    description: "Access debit note voucher workflows for your connected Tally company using TallyEntry’s browser-based workspace.",
    eyebrow: "Vouchers · Workspace feature",
    paragraphs: [
      "TallyEntry provides a debit note voucher workspace for connected Tally companies. Sign in to select a company and use the voucher tools available to your account.",
      "Verify the saved voucher in Tally as part of your standard review and reconciliation process.",
    ],
    bullets: ["Debit note voucher workspace", "Requires a connected Tally company", "Confirm results in Tally"],
    ctaLabel: "Create an account",
    ctaHref: "/register",
    availability: "available",
  },
  journal: {
    title: "Journal voucher workflows for Tally",
    metaTitle: "Journal Voucher Workflows for Tally | TallyEntry",
    description: "Use TallyEntry to access journal voucher workflows for a connected Tally company and keep accounting work in one browser workspace.",
    eyebrow: "Vouchers · Workspace feature",
    paragraphs: [
      "TallyEntry includes journal voucher workflows for connected Tally companies. After signing in, select your company and use the available voucher screens.",
      "Journal entries can affect account balances in important ways. Review the voucher details carefully in Tally before finalizing your books.",
    ],
    bullets: ["Journal voucher workspace", "Connected Tally company required", "Review accounting impact before finalizing"],
    ctaLabel: "Create an account",
    ctaHref: "/register",
    availability: "available",
  },
  "credit-card": {
    title: "Payment and card transaction workflows",
    metaTitle: "Payment Workflows for Tally | TallyEntry",
    description: "Explore payment voucher workflows in TallyEntry. Dedicated credit-card statement reconciliation is not currently listed as an available feature.",
    eyebrow: "Payments · Current availability",
    paragraphs: [
      "TallyEntry includes a Payment voucher workspace for connected Tally companies. It can be used to work with payment entries supported by your Tally company.",
      "A dedicated credit-card statement import and reconciliation module is not currently available. For bank statement imports, use the Banking workflow instead.",
    ],
    bullets: ["Payment vouchers are available in the workspace", "Dedicated card statement reconciliation is not yet available", "Bank statements can be imported in the Banking workflow"],
    ctaLabel: "Explore bank statements",
    ctaHref: "/features/banking",
    availability: "partial",
  },
} satisfies Record<string, MarketingPageData>;

export const resourcePages = {
  blog: {
    title: "TallyEntry guides and articles",
    metaTitle: "Accounting Resources and Articles | TallyEntry",
    description: "Read practical guides to Tally connectivity, bank statement imports, ledger matching and accounting workflows with TallyEntry.",
    eyebrow: "Resources",
    paragraphs: [
      "Use these TallyEntry guides to understand the bank statement workflow, connect your Tally company and review ledger assignments before posting.",
      "The resource library focuses on practical setup and workflow information. Product availability is described on each feature page.",
    ],
    bullets: ["Why TallyEntry?", "Connect Tally with the setup guide", "Review statement entries and ledger suggestions"],
    ctaLabel: "Read the setup guide",
    ctaHref: "/resources/setup-guide",
  },
  "why-tallyentry": {
    title: "Why use TallyEntry?",
    metaTitle: "Why TallyEntry for Tally Workflows? | TallyEntry",
    description: "Learn how TallyEntry organizes bank statement uploads, ledger matching and review before posting entries to Tally.",
    eyebrow: "About TallyEntry",
    paragraphs: [
      "TallyEntry is a browser-based workspace designed to make selected Tally workflows easier to access and review.",
      "For bank statements, the workflow combines file import, transaction extraction, ledger suggestions, human approval and posting to a connected Tally company. It does not claim that every entry is automatically correct: users remain responsible for review.",
    ],
    bullets: ["A clear statement-to-review workflow", "Ledger suggestions that users can check", "Approval stays with the accounting team"],
    ctaLabel: "See the Banking workflow",
    ctaHref: "/features/banking",
  },
  "setup-guide": {
    title: "Set up TallyEntry and connect Tally",
    metaTitle: "TallyEntry Setup Guide: Connect Your Tally Company",
    description: "Follow the TallyEntry setup guide to create an account, connect the Tally Bridge, discover a company and import a bank statement.",
    eyebrow: "Setup guide",
    paragraphs: [
      "Create and verify your TallyEntry account, then register the Bridge on the Windows computer that runs Tally. Keep the one-time pairing code private and follow the setup instructions shown in your workspace.",
      "Open the company in Tally, discover it from TallyEntry, choose it as the active company, and start with a bank statement upload. Review the extracted rows and ledger assignments before approving or posting.",
    ],
    bullets: ["Create and verify your account", "Install and pair the Tally Bridge", "Discover your Tally company", "Upload and review a statement"],
    ctaLabel: "Open full help and support",
    ctaHref: "/contact-us",
  },
  "automation-guide": {
    title: "A practical guide to accounting workflow automation",
    metaTitle: "Accounting Workflow Automation Guide | TallyEntry",
    description: "Understand how to use statement imports, narration rules and review steps to reduce repetitive bank-entry work in TallyEntry.",
    eyebrow: "Automation guide",
    paragraphs: [
      "Useful accounting automation starts with a reliable source file and a workflow that makes exceptions visible. TallyEntry extracts statement rows and can suggest ledger assignments based on available matches.",
      "Saved narration rules can help apply consistent ledger choices, but automation should not replace review. Check dates, amounts, ledgers and statement balance warnings before approving entries for Tally.",
    ],
    bullets: ["Start with a readable statement file", "Use ledger suggestions as suggestions", "Save repeatable narration rules", "Review entries before posting"],
    ctaLabel: "See bank statement imports",
    ctaHref: "/features/banking",
  },
  "free-data-entry-software-for-tally": {
    title: "Free data entry software for Tally: options, trial and pricing",
    metaTitle: "Free Data Entry Software for Tally: Trial & Pricing | TallyEntry",
    description: "Looking for free Tally data entry software? TallyEntry's five-day trial includes unlimited entries. See the trial terms and current price.",
    eyebrow: "Resources · Tally software guide",
    paragraphs: [
      "If you are searching for free data entry software for Tally, first check whether “free” means a trial, a limited plan or a permanently free product. TallyEntry's five-day free trial includes unlimited entries after Tally Bridge activation; continued use is ₹1,100 per 28 days.",
      "TallyEntry currently focuses on bank statement imports, ledger suggestions and review before posting approved entries to a connected Tally company. The five-day trial includes unlimited entries during the trial; it is not a permanently free plan.",
    ],
    sections: [
      {
        heading: "What to check before choosing Tally entry software",
        paragraphs: ["Compare more than the headline price. Confirm which source files are supported, how entries are reviewed, whether a Tally connection is required, and what happens when a trial ends."],
        bullets: [
          "Supported input formats and accounting workflows",
          "Whether suggestions are reviewed before posting",
          "Trial duration, renewal terms and the paid price",
          "Clear statements about features that are not available",
        ],
      },
      {
        heading: "What TallyEntry includes today",
        paragraphs: [
          "For bank-entry work, TallyEntry accepts PDF, image, CSV and Excel statement files, provides ledger suggestions and lets users review entries before posting. See the Banking feature page for the current workflow.",
          "Invoice document organization is available, but automatic GST invoice OCR and field extraction are not currently available. Check the feature pages before choosing software for another entry type.",
        ],
      },
    ],
    faqs: [
      { question: "Is TallyEntry permanently free?", answer: "No. TallyEntry provides unlimited entries during its five-day free trial after Bridge activation. Continued use is ₹1,100 per 28 days." },
      { question: "Can I enter unlimited Tally data for free?", answer: "The five-day free trial includes unlimited entries during the trial period. TallyEntry does not offer a permanently free plan; continued use is ₹1,100 per 28 days." },
      { question: "What data entry can TallyEntry help with today?", answer: "Its available bank statement workflow supports file import, ledger suggestions, review and posting to a connected Tally company. Other workflows have their own availability details." },
    ],
    ctaLabel: "See TallyEntry pricing",
    ctaHref: "/pricing",
  },
  "free-bank-statement-entry-software-for-tally": {
    title: "Free bank statement entry software for Tally: try the workflow",
    metaTitle: "Free Bank Statement Entry Software for Tally | TallyEntry",
    description: "Explore free bank statement entry software for Tally: unlimited entries during the five-day trial, PDF/image/CSV/Excel imports, ledger review and pricing.",
    eyebrow: "Resources · Bank statement guide",
    paragraphs: [
      "Searching for free bank statement entry software for Tally? TallyEntry offers unlimited entries during its five-day free trial, which starts when you activate the Tally Bridge. After the trial, the all-in-one plan costs ₹1,100 per 28 days; it is not an ongoing free service.",
      "The bank statement workflow is designed to reduce repetitive typing while keeping accounting decisions reviewable. Upload a supported file, check extracted transaction details and ledger suggestions, then approve entries before sending them to Tally.",
    ],
    sections: [
      {
        heading: "Bank statement to Tally: supported workflow",
        paragraphs: ["Import PDF, image, CSV or Excel statements into the Banking workflow. Check dates, narrations and amounts, use ledger suggestions or saved narration rules, and review the result before posting."],
        bullets: ["Statement upload in supported formats", "Ledger suggestions and reusable narration rules", "User review and approval before posting"],
      },
      {
        heading: "Trial and price, clearly stated",
        paragraphs: ["The trial includes unlimited entries for five days, starts when the Tally Bridge is activated and is limited to one organization per Bridge device. It does not automatically convert to a paid subscription. See the pricing page for the current plan and payment steps."],
      },
    ],
    faqs: [
      { question: "Is bank statement entry free forever with TallyEntry?", answer: "No. The five-day trial includes unlimited entries during the trial, then continued use is covered by the ₹1,100 per 28-day all-in-one plan." },
      { question: "Which statement formats can I upload?", answer: "The current Banking workflow supports PDF, image, CSV and Excel statement files." },
      { question: "Does TallyEntry post entries without review?", answer: "No. Users review and approve entries before posting them to a connected Tally company." },
    ],
    ctaLabel: "Explore bank statement imports",
    ctaHref: "/features/banking",
  },
  "free-gst-invoice-entry-software-for-tally": {
    title: "Free GST invoice entry software for Tally: check availability first",
    metaTitle: "Free GST Invoice Entry Software for Tally | TallyEntry",
    description: "Need free GST invoice data entry software for Tally? Check current invoice support and learn what unlimited entries during TallyEntry's five-day trial covers.",
    eyebrow: "Resources · Invoice entry guide",
    paragraphs: [
      "Before choosing free GST invoice entry software for Tally, check whether it actually extracts invoice fields and creates vouchers, or only stores documents. TallyEntry currently provides invoice document organization, but automated invoice OCR and GST field extraction are not available.",
      "TallyEntry offers a five-day free trial with unlimited entries during the trial for features that are available. Automated GST invoice OCR and field extraction are not available, so the trial does not provide automated GST invoice entry. Its all-in-one plan is ₹1,100 per 28 days.",
    ],
    sections: [
      {
        heading: "Invoice storage is not the same as invoice data entry",
        paragraphs: ["A document workspace can help organize files, but it does not replace checking invoice details or entering vouchers in Tally. TallyEntry's invoice page describes the current document tools and clearly identifies automated OCR as unavailable."],
        bullets: ["Confirm OCR and GST field extraction are live before relying on them", "Review supplier, tax, invoice and ledger details in your accounting workflow", "Do not treat document upload as automatic voucher creation"],
      },
      {
        heading: "Looking for Tally bank statement entry instead?",
        paragraphs: ["TallyEntry's bank statement workflow is available for supported PDF, image, CSV and Excel files. It offers ledger suggestions and review before posting, separately from invoice OCR."],
      },
    ],
    faqs: [
      { question: "Does TallyEntry automatically read GST invoices?", answer: "No. Automated invoice OCR and GST field extraction are not currently available. Invoice document organization tools do not automatically create a Tally voucher." },
      { question: "Is the GST invoice workflow free?", answer: "The five-day trial includes unlimited entries during the trial for available features, but automated GST invoice OCR and field extraction are not available. There is no permanently free GST invoice automation plan." },
      { question: "Where can I see current invoice feature details?", answer: "Visit the Invoice Scan feature page for the current availability statement." },
    ],
    ctaLabel: "Check invoice feature availability",
    ctaHref: "/features/invoice-scan",
  },
  "unlimited-tally-entry-software-free": {
    title: "Unlimited Tally data entry for free? Plans and limits explained",
    metaTitle: "Unlimited Tally Entry for Free? Trial & Plan Details | TallyEntry",
    description: "Searching for unlimited Tally entry software free? TallyEntry includes unlimited entries during its five-day free trial. Review the paid plan and terms.",
    eyebrow: "Resources · Pricing guide",
    paragraphs: [
      "TallyEntry includes unlimited entries during its five-day free trial, which begins after Tally Bridge activation. After the trial, the all-in-one plan costs ₹1,100 per 28 days.",
      "The unlimited-entry offer applies during the five-day trial only; it is not an ongoing free plan. If your workload depends on a specific monthly volume or usage cap after the trial, confirm the applicable limits with support before subscribing.",
    ],
    sections: [
      {
        heading: "What the TallyEntry trial means",
        paragraphs: ["The trial begins when the Bridge is activated, includes unlimited entries during the five-day trial, is limited to one organization per Bridge device, and does not automatically convert to a paid subscription. Unlimited entry applies during the trial only; it is not a lifetime-free plan."],
      },
      {
        heading: "Questions to ask about unlimited-entry offers",
        paragraphs: ["Check whether a limit applies per user, organization, document or month. Ask how trial usage is counted, whether the published price includes all features, and what support is available if a limit is reached."],
        bullets: ["Is the product free permanently or only during a trial?", "Are there transaction, file-size or monthly volume limits?", "What price and renewal period apply after the trial?", "Which entry types are actually automated today?"],
      },
    ],
    faqs: [
      { question: "Does TallyEntry provide unlimited entries for free?", answer: "Yes, entries are unlimited during the five-day free trial. The trial is not permanent; continued use is ₹1,100 per 28 days. Confirm any post-trial volume limits with support." },
      { question: "Will the free trial start charging me automatically?", answer: "No. The trial does not automatically convert to a paid plan. Subscription activation requires payment and administrator verification." },
      { question: "Where can I see the exact current price?", answer: "The pricing page lists the current ₹1,100 per 28-day plan and trial terms." },
    ],
    ctaLabel: "Review plan and trial terms",
    ctaHref: "/pricing",
  },
  "tally-entry-software-comparison": {
    title: "Tally data entry software comparison: manual, spreadsheets and TallyEntry",
    metaTitle: "Tally Data Entry Software Comparison | TallyEntry",
    description: "Compare manual Tally entry, spreadsheets and TallyEntry for bank statements. Includes supported features, unlimited five-day trial entries and pricing.",
    eyebrow: "Resources · Software comparison",
    paragraphs: [
      "Comparing Tally data-entry software? This practical comparison focuses on workflow choices rather than unverified claims about named competitor websites. Other providers change their features, limits and prices, so check each vendor's current documentation before deciding.",
      "TallyEntry is currently focused on bank statement import and review. It supports PDF, image, CSV and Excel statements, ledger suggestions, and user approval before posting. Entries are unlimited during its five-day trial; after that, the plan is ₹1,100 per 28 days.",
    ],
    comparison: {
      heading: "Compare common Tally entry workflows",
      columns: ["Manual Tally entry", "Spreadsheet workflow", "TallyEntry"],
      rows: [
        { criterion: "How entries are prepared", values: ["Keyed into Tally by a user", "Organized or prepared in a spreadsheet", "Bank statement data imported for review"] },
        { criterion: "Bank statement formats", values: ["Depends on manual process", "Depends on spreadsheet setup", "PDF, image, CSV and Excel"] },
        { criterion: "Ledger assignment", values: ["Selected by the user", "Set up in the spreadsheet process", "Suggestions and reusable narration rules"] },
        { criterion: "Before posting", values: ["User checks the voucher", "User checks the prepared data", "User reviews and approves entries"] },
        { criterion: "GST invoice OCR", values: ["Not applicable to this workflow", "Depends on tools used", "Not currently available"] },
        { criterion: "Trial and price", values: ["Depends on staffing and process", "Depends on tools and process", "Unlimited entries during the five-day trial, then ₹1,100 per 28 days"] },
      ],
    },
    sections: [
      {
        heading: "How to compare other Tally software websites",
        paragraphs: ["For a named competitor, verify the live product page, supported Tally versions, entry types, trial length, volume limits and renewal price. Do not rely on an old comparison or assume that a feature shown as planned is available today."],
        bullets: ["Check the date and source of each pricing claim", "Separate bank statement import from invoice OCR", "Confirm whether a human approves entries before posting", "Ask about data retention and support before uploading business files"],
      },
    ],
    faqs: [
      { question: "Does TallyEntry compare itself with a named competitor?", answer: "This page compares common workflow approaches and does not make unverified claims about named vendors. Check each provider's current product and pricing information." },
      { question: "What is TallyEntry best suited for today?", answer: "Its currently available bank statement workflow imports supported statement files, suggests ledgers and lets the user review and approve entries before posting to a connected Tally company." },
      { question: "Is TallyEntry free or unlimited?", answer: "Entries are unlimited during the five-day trial after Bridge activation. The trial is not permanent; the plan is ₹1,100 per 28 days." },
    ],
    ctaLabel: "Compare current pricing",
    ctaHref: "/pricing",
  },
} satisfies Record<string, MarketingPageData>;

export const publicPages = {
  about: {
    title: "Accounting workflows, made clearer",
    metaTitle: "About TallyEntry | Accounting Workflows for Tally",
    description: "Meet TallyEntry, a browser-based workspace for connecting Tally data and managing bank statement review workflows.",
    eyebrow: "About us",
    paragraphs: [
      "TallyEntry helps accounting teams access selected Tally workflows through a browser-based workspace connected to Tally using the Bridge.",
      "Our focus is clarity: bring statement data into a review flow, show ledger suggestions, and keep approval with the user before entries are posted.",
    ],
    bullets: ["Built around connected Tally companies", "Bank statement upload and review", "Human approval before posting"],
    ctaLabel: "Explore TallyEntry",
    ctaHref: "/features/banking",
  },
  pricing: {
    title: "One all-in-one plan. ₹1,100 for 28 days.",
    metaTitle: "TallyEntry Pricing: All-in-One Plan ₹1,100 / 28 Days",
    description: "One TallyEntry all-in-one plan for ₹1,100 per 28 days, plus unlimited entries during the five-day free trial after Tally Bridge activation.",
    eyebrow: "Pricing",
    paragraphs: [
      "Keep pricing simple: TallyEntry has one all-in-one plan at ₹1,100 for each 28-day subscription period. There are no separate feature tiers on this plan.",
      "New organizations get unlimited entries during the five-day free trial when they activate the Tally Bridge. Trial eligibility is limited to one organization per Bridge device. Free trial users can upload files across the available upload sections.",
      "To subscribe, sign in and open Billing & Subscription. Submit your UPI transaction reference after payment; subscription activation follows administrator verification.",
    ],
    bullets: [
      "Bank statement uploads: PDF, images, CSV and Excel",
      "Ledger suggestions and reusable narration rules",
      "Review, approve and post statement entries to Tally",
      "Access to current TallyEntry workspace features",
      "Unlimited entries during the five-day trial after Bridge activation",
    ],
    pricePlan: {
      name: "All-in-One",
      amount: "₹1,100",
      period: "per 28 days",
      inclusions: [
        "All currently available TallyEntry features",
        "Bank statement import and ledger matching",
        "Review and approval before posting",
        "One organization subscription",
      ],
    },
    ctaLabel: "Start your 5-day free trial",
    ctaHref: "/register",
  },
  partner: {
    title: "Partner with TallyEntry",
    metaTitle: "TallyEntry Partner Program",
    description: "Contact TallyEntry about partnership opportunities for accounting teams and Tally users.",
    eyebrow: "Partner program",
    paragraphs: [
      "We welcome enquiries from accounting professionals and organizations interested in working with TallyEntry.",
      "The partner program details are not yet published. Contact support with a short introduction and the type of partnership you have in mind.",
    ],
    bullets: ["Accounting and implementation partners", "Introduce your organization and audience", "Partnership terms confirmed directly with TallyEntry"],
    ctaLabel: "Contact TallyEntry",
    ctaHref: "/contact-us",
  },
  "contact-us": {
    title: "Contact TallyEntry support",
    metaTitle: "Contact TallyEntry Support",
    description: "Get help with TallyEntry setup, Tally Bridge connectivity, bank statement imports and account questions.",
    eyebrow: "Contact and support",
    paragraphs: [
      "For help with setup, account access, subscriptions or statement imports, sign in to your TallyEntry account and use Help & Support. Include a short description of the issue and the page where it occurred.",
      "Do not include passwords, one-time pairing codes, payment credentials or unnecessary customer financial data in a support request.",
    ],
    bullets: ["Setup and Tally Bridge questions", "Statement import and ledger matching support", "Account and subscription questions"],
    contactDetails: {
      email: "rahulkrraj0@gmail.com",
      phone: "+91 8360529364",
    },
    ctaLabel: "Sign in to contact support",
    ctaHref: "/login",
  },
} satisfies Record<string, MarketingPageData>;

export const policyPages = {
  "terms-and-conditions": {
    title: "Terms and conditions",
    metaTitle: "Terms and Conditions | TallyEntry",
    description: "Read the TallyEntry terms and conditions. Contact support for the current terms applicable to your account.",
    eyebrow: "Policies",
    paragraphs: ["The full terms and conditions have not yet been published on this website. Please contact TallyEntry support to request the current terms before relying on or purchasing the service."],
    ctaLabel: "Request the current terms",
    ctaHref: "/contact-us",
  },
  "privacy-policy": {
    title: "Privacy policy",
    metaTitle: "Privacy Policy | TallyEntry",
    description: "Learn how to request the current TallyEntry privacy policy and information about account and uploaded data handling.",
    eyebrow: "Policies",
    paragraphs: ["The full privacy policy has not yet been published on this website. Please contact TallyEntry support for the current policy and information about personal data, uploaded files and retention before using the service."],
    ctaLabel: "Request the current privacy policy",
    ctaHref: "/contact-us",
  },
  "refund-policy": {
    title: "Refund policy",
    metaTitle: "Refund Policy | TallyEntry",
    description: "Request the current TallyEntry refund policy and subscription payment guidance from support.",
    eyebrow: "Policies",
    paragraphs: ["The full refund policy has not yet been published on this website. Contact TallyEntry support to request the current refund terms before making a subscription payment."],
    ctaLabel: "Request the current refund policy",
    ctaHref: "/contact-us",
  },
} satisfies Record<string, MarketingPageData>;

export const seoPages = [
  ...Object.entries(featurePages).map(([slug, page]) => ({ path: `/features/${slug}`, page })),
  ...Object.entries(resourcePages).map(([slug, page]) => ({ path: `/resources/${slug}`, page })),
  ...Object.entries(publicPages).map(([slug, page]) => ({ path: `/${slug}`, page })),
];
