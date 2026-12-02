import {
  ArrowRight,
  ArrowUpRight,
  Check,
  ChevronDown,
  FileSpreadsheet,
  FileText,
  Link2,
  LockKeyhole,
  Menu,
  Sparkles,
  Upload,
  Workflow,
} from "lucide-react";
import Link from "next/link";
import type { Metadata } from "next";

import { Logo } from "@/components/layout/logo";
import { MarketingStructuredData } from "@/components/marketing/marketing-page";
import { SITE_URL } from "@/lib/marketing-content";

export const metadata: Metadata = {
  title: "Accounting automation for Tally",
  description: "Import bank statements, match ledgers, review transactions, and post approved entries to Tally with TallyEntry.",
  keywords: ["Tally accounting software", "bank statement import to Tally", "Tally bank reconciliation", "Tally ledger matching", "TallyEntry"],
  robots: { index: true, follow: true },
  alternates: { canonical: `${SITE_URL}/` },
  openGraph: {
    type: "website",
    url: `${SITE_URL}/`,
    siteName: "TallyEntry",
    title: "Accounting Automation for Tally | TallyEntry",
    description: "Import bank statements, match ledgers, review transactions, and post approved entries to Tally with TallyEntry.",
    locale: "en_IN",
  },
  twitter: {
    card: "summary",
    title: "Accounting Automation for Tally | TallyEntry",
    description: "Import bank statements, match ledgers, review transactions, and post approved entries to Tally with TallyEntry.",
  },
};

const features = [
  {
    icon: FileText,
    number: "01",
    title: "Bring in your statement",
    description: "Upload PDF, image, CSV, or Excel statements and review the extracted transactions in one place.",
  },
  {
    icon: Sparkles,
    number: "02",
    title: "Match the right ledger",
    description: "Use narration suggestions and reusable rules to quickly assign entries to the ledgers you use.",
  },
  {
    icon: Check,
    number: "03",
    title: "Review, then post",
    description: "Keep control of every entry. Approve the rows you’re ready to send and post them to Tally.",
  },
];

const sampleRows = [
  { date: "02 Apr", narration: "Office supplies", ledger: "Office Expenses", amount: "₹ 4,250", color: "bg-violet-100 text-violet-700" },
  { date: "03 Apr", narration: "Cloud services", ledger: "Software Expenses", amount: "₹ 2,400", color: "bg-amber-100 text-amber-700" },
  { date: "04 Apr", narration: "Client payment", ledger: "Customer Receipts", amount: "₹ 18,000", color: "bg-emerald-100 text-emerald-700" },
];

const featureLinks = [
  { label: "Banking", href: "/features/banking" },
  { label: "Invoice Scan", href: "/features/invoice-scan" },
  { label: "Purchase", href: "/features/purchase" },
  { label: "Sales", href: "/features/sales" },
  { label: "Credit Note", href: "/features/credit-note" },
  { label: "Debit Note", href: "/features/debit-note" },
  { label: "Journal", href: "/features/journal" },
  { label: "Credit Card", href: "/features/credit-card" },
  { label: "All features", href: "/features" },
];

const resourceLinks = [
  { label: "Blog", href: "/resources/blog", description: "Guides and product updates" },
  { label: "Why TallyEntry?", href: "/resources/why-tallyentry", description: "Understand the review workflow" },
  { label: "Setup Guide", href: "/resources/setup-guide", description: "Connect the Tally Bridge" },
  { label: "Automation Guide", href: "/resources/automation-guide", description: "Explore statement workflows" },
  { label: "Free data entry software for Tally", href: "/resources/free-data-entry-software-for-tally", description: "Trial terms and software checklist" },
  { label: "Free bank statement entry software", href: "/resources/free-bank-statement-entry-software-for-tally", description: "Formats, review steps and pricing" },
  { label: "Free GST invoice entry software", href: "/resources/free-gst-invoice-entry-software-for-tally", description: "Current invoice feature availability" },
  { label: "Unlimited Tally entry for free?", href: "/resources/unlimited-tally-entry-software-free", description: "Unlimited entries during the five-day trial" },
  { label: "Tally data entry software comparison", href: "/resources/tally-entry-software-comparison", description: "Compare manual, spreadsheet and review workflows" },
];

const legalLinks = [
  { label: "Terms & Conditions", href: "/terms-and-conditions" },
  { label: "Privacy Policy", href: "/privacy-policy" },
  { label: "Refund Policy", href: "/refund-policy" },
];

function FeatureLinks({ className = "" }: { className?: string }) {
  return (
    <div className={className}>
      {featureLinks.map((item) => (
        <Link key={item.label} href={item.href} className="block rounded-lg px-3 py-2 text-sm text-slate-600 transition hover:bg-violet-50 hover:text-violet-800">
          {item.label}
        </Link>
      ))}
    </div>
  );
}

export default function HomePage() {
  return (
    <main className="min-h-screen overflow-hidden bg-white text-slate-950">
      <MarketingStructuredData />
      <header className="relative z-10 border-b border-slate-200/70 bg-white/90 backdrop-blur">
        <div className="mx-auto flex h-[72px] max-w-7xl items-center justify-between px-5 sm:px-8">
          <Link href="/" aria-label="TallyEntry home">
            <Logo />
          </Link>
          <nav aria-label="Main navigation" className="hidden items-center gap-6 text-sm font-medium text-slate-600 lg:flex">
            <Link className="transition hover:text-slate-950" href="/about">About Us</Link>
            <Link className="transition hover:text-slate-950" href="/pricing">Pricing</Link>
            <details className="group relative">
              <summary className="flex cursor-pointer list-none items-center gap-1.5 py-3 transition hover:text-slate-950">
                Features <ChevronDown className="size-4 transition group-open:rotate-180" />
              </summary>
              <div className="absolute left-1/2 top-full z-30 grid w-[430px] -translate-x-1/2 grid-cols-2 gap-1 rounded-2xl border border-slate-200 bg-white p-3 shadow-xl shadow-slate-900/10">
                <FeatureLinks className="contents" />
              </div>
            </details>
            <Link className="transition hover:text-slate-950" href="/partner">Partner Program</Link>
            <Link className="transition hover:text-slate-950" href="/contact-us">Support</Link>
          </nav>
          <div className="flex items-center gap-2 sm:gap-4">
            <details className="group relative lg:hidden">
              <summary aria-label="Open menu" className="grid size-10 cursor-pointer list-none place-items-center rounded-full text-slate-700 transition hover:bg-slate-100">
                <Menu className="size-5 group-open:hidden" />
                <ChevronDown className="hidden size-5 group-open:block" />
              </summary>
              <nav aria-label="Mobile navigation" className="absolute right-0 top-full z-30 mt-3 max-h-[75vh] w-[min(90vw,360px)] overflow-y-auto rounded-2xl border border-slate-200 bg-white p-3 shadow-xl shadow-slate-900/10">
                <Link className="block rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-violet-50" href="/about">About Us</Link>
                <Link className="block rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-violet-50" href="/pricing">Pricing</Link>
                <p className="px-3 pb-1 pt-3 text-[10px] font-bold uppercase tracking-wider text-slate-400">Features</p>
                <FeatureLinks />
                <Link className="block rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-violet-50" href="/partner">Partner Program</Link>
                <Link className="block rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-violet-50" href="/contact-us">Support</Link>
              </nav>
            </details>
            <Link href="/login" className="rounded-full px-3 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-100 hover:text-slate-950 sm:px-4">
              Sign in
            </Link>
            <Link href="/register" className="inline-flex items-center gap-2 rounded-full bg-violet-700 px-4 py-2.5 text-sm font-semibold text-white shadow-lg shadow-violet-700/15 transition hover:bg-violet-800 sm:px-5">
              Get started <ArrowUpRight className="size-4" />
            </Link>
          </div>
        </div>
      </header>

      <section className="relative isolate">
        <div aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10 overflow-hidden">
          <div className="absolute -right-36 -top-40 size-[520px] rounded-full bg-violet-100/70 blur-3xl" />
          <div className="absolute -left-36 top-36 size-[360px] rounded-full bg-orange-100/60 blur-3xl" />
          <div className="absolute inset-0 bg-[radial-gradient(#d9d4e7_0.7px,transparent_0.7px)] [background-size:22px_22px] opacity-30 [mask-image:linear-gradient(to_bottom,black,transparent_76%)]" />
        </div>

        <div className="mx-auto grid max-w-7xl items-center gap-14 px-5 pb-20 pt-16 sm:px-8 sm:pt-24 lg:grid-cols-[0.92fr_1.08fr] lg:gap-10 lg:pb-28 lg:pt-24">
          <div className="max-w-2xl">
            <div className="mb-7 inline-flex items-center gap-2 rounded-full border border-violet-200 bg-white/80 px-3.5 py-1.5 text-xs font-semibold text-violet-800 shadow-sm">
              <span className="grid size-5 place-items-center rounded-full bg-orange-100 text-orange-700"><Sparkles className="size-3" /></span>
              A clearer way to work with Tally
            </div>
            <h1 className="text-[clamp(2.9rem,6.4vw,5.25rem)] font-extrabold leading-[0.99] tracking-[-0.065em] text-slate-950">
              Less time on
              <span className="relative mx-2 inline-block whitespace-nowrap">
                <span className="relative z-10">data entry.</span>
                <span aria-hidden="true" className="absolute -bottom-1 left-0 right-0 -z-0 h-3 -rotate-1 rounded-full bg-orange-300/80 sm:h-4" />
              </span>
              <br className="hidden sm:block" />
              More time for
              <span className="text-violet-700"> your business.</span>
            </h1>
            <p className="mt-7 max-w-xl text-base leading-7 text-slate-600 sm:text-lg sm:leading-8">
              Turn bank statements into review-ready Tally entries. Import, match ledgers, and post with a workflow that keeps you in control.
            </p>
            <div className="mt-9 flex flex-wrap items-center gap-3">
              <Link href="/register" className="group inline-flex h-12 items-center gap-2 rounded-full bg-violet-700 px-6 text-sm font-semibold text-white shadow-lg shadow-violet-700/20 transition hover:-translate-y-0.5 hover:bg-violet-800">
                Create your free account <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5" />
              </Link>
              <Link href="/login" className="inline-flex h-12 items-center gap-2 rounded-full border border-slate-300 bg-white/80 px-6 text-sm font-semibold text-slate-800 transition hover:border-slate-400 hover:bg-white">
                Sign in to TallyEntry
              </Link>
            </div>
            <div className="mt-7 flex flex-wrap items-center gap-x-5 gap-y-2 text-xs font-medium text-slate-500">
              <span className="inline-flex items-center gap-1.5"><Check className="size-3.5 text-emerald-600" /> PDF and image statements</span>
              <span className="inline-flex items-center gap-1.5"><Check className="size-3.5 text-emerald-600" /> CSV and Excel files</span>
              <span className="inline-flex items-center gap-1.5"><LockKeyhole className="size-3.5 text-emerald-600" /> Review before posting</span>
            </div>
            <p className="mt-3 text-xs text-slate-500">Includes unlimited entries during the 5-day trial after you activate your Tally Bridge.</p>
          </div>

          <div className="relative mx-auto w-full max-w-[650px] lg:ml-auto">
            <div aria-hidden="true" className="absolute -right-5 -top-6 size-24 rounded-[2rem] border border-orange-200 bg-orange-100/80 rotate-12" />
            <div aria-hidden="true" className="absolute -bottom-7 -left-5 size-28 rounded-full border border-violet-200 bg-violet-100/80" />
            <div className="relative rounded-[1.65rem] border border-slate-200 bg-white p-2.5 shadow-[0_35px_90px_-40px_rgba(47,32,89,0.38)] sm:p-3.5">
              <div className="overflow-hidden rounded-[1.15rem] border border-slate-200 bg-[#f8f8fb]">
                <div className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3.5 sm:px-5">
                  <div className="flex items-center gap-2.5">
                    <div className="grid size-8 place-items-center rounded-lg bg-violet-700 text-white"><Workflow className="size-4" /></div>
                    <div>
                      <p className="text-xs font-bold tracking-tight text-slate-900 sm:text-sm">Bank statement review</p>
                      <p className="mt-0.5 text-[10px] text-slate-500 sm:text-[11px]">April 2026 · SBI statement.csv</p>
                    </div>
                  </div>
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-1 text-[10px] font-semibold text-emerald-700 sm:text-xs">
                    <span className="size-1.5 rounded-full bg-emerald-500" /> Ready to review
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2.5 p-3.5 sm:gap-3 sm:p-5">
                  <div className="rounded-xl border border-slate-200 bg-white p-3 sm:p-4">
                    <p className="text-[10px] font-medium text-slate-500 sm:text-xs">Transactions</p>
                    <p className="mt-1.5 text-lg font-bold tracking-tight text-slate-900 sm:text-2xl">128</p>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-white p-3 sm:p-4">
                    <p className="text-[10px] font-medium text-slate-500 sm:text-xs">Matched</p>
                    <p className="mt-1.5 text-lg font-bold tracking-tight text-violet-700 sm:text-2xl">96</p>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-white p-3 sm:p-4">
                    <p className="text-[10px] font-medium text-slate-500 sm:text-xs">Need review</p>
                    <p className="mt-1.5 text-lg font-bold tracking-tight text-orange-600 sm:text-2xl">32</p>
                  </div>
                </div>

                <div className="mx-3.5 mb-3.5 overflow-hidden rounded-xl border border-slate-200 bg-white sm:mx-5 sm:mb-5">
                  <div className="flex items-center justify-between border-b border-slate-100 px-3.5 py-3 sm:px-4">
                    <div>
                      <p className="text-xs font-bold text-slate-800 sm:text-sm">Suggested ledger matches</p>
                      <p className="mt-0.5 text-[10px] text-slate-500 sm:text-xs">Check each entry before approving</p>
                    </div>
                    <button type="button" className="rounded-lg bg-violet-700 px-3 py-2 text-[10px] font-semibold text-white sm:text-xs">Review entries</button>
                  </div>
                  <div className="divide-y divide-slate-100">
                    {sampleRows.map((row) => (
                      <div key={row.narration} className="grid grid-cols-[1fr_auto] items-center gap-x-3 px-3.5 py-3 sm:grid-cols-[1fr_1.1fr_auto] sm:px-4">
                        <div className="flex min-w-0 items-center gap-2.5">
                          <span className={`grid size-7 shrink-0 place-items-center rounded-lg ${row.color}`}><FileSpreadsheet className="size-3.5" /></span>
                          <div className="min-w-0">
                            <p className="truncate text-[11px] font-semibold text-slate-800 sm:text-xs">{row.narration}</p>
                            <p className="text-[10px] text-slate-400">{row.date}</p>
                          </div>
                        </div>
                        <span className="hidden truncate rounded-full bg-slate-100 px-2.5 py-1 text-[10px] font-medium text-slate-600 sm:inline-flex sm:justify-self-start">{row.ledger}</span>
                        <span className="text-right text-[11px] font-bold tabular-nums text-slate-800 sm:text-xs">{row.amount}</span>
                      </div>
                    ))}
                  </div>
                  <div className="flex items-center justify-between border-t border-slate-100 bg-slate-50/80 px-3.5 py-2.5 text-[10px] text-slate-500 sm:px-4 sm:text-[11px]">
                    <span>Sample preview · Nothing posts without your approval</span>
                    <span className="hidden items-center gap-1 font-semibold text-violet-700 sm:inline-flex">Connected to Tally <Link2 className="size-3" /></span>
                  </div>
                </div>
              </div>
            </div>
            <div className="absolute -left-8 top-[44%] hidden -translate-y-1/2 items-center gap-2 rounded-2xl border border-slate-200 bg-white px-3.5 py-3 shadow-xl shadow-slate-900/5 sm:flex">
              <span className="grid size-8 place-items-center rounded-xl bg-orange-100 text-orange-700"><Upload className="size-4" /></span>
              <span><span className="block text-xs font-bold text-slate-800">Statement imported</span><span className="mt-0.5 block text-[10px] text-slate-500">Ready for your review</span></span>
            </div>
          </div>
        </div>
      </section>

      <section aria-labelledby="homepage-pricing-title" className="border-y border-slate-200 bg-[#faf9fd] px-5 py-10 sm:px-8 sm:py-12">
        <div className="mx-auto max-w-7xl">
          <div className="flex flex-col justify-between gap-5 lg:flex-row lg:items-end">
            <div>
              <span className="text-xs font-bold uppercase tracking-[0.16em] text-violet-700">Pricing at a glance</span>
              <h2 id="homepage-pricing-title" className="mt-2 text-2xl font-extrabold tracking-tight text-slate-950 sm:text-3xl">Try TallyEntry, then choose one clear plan</h2>
            </div>
            <Link href="/pricing" className="inline-flex items-center gap-2 text-sm font-semibold text-violet-800 hover:text-violet-950">
              Full pricing and terms <ArrowRight className="size-4" />
            </Link>
          </div>
          <div className="mt-6 grid gap-3 md:grid-cols-2">
            <article className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <p className="text-xs font-bold uppercase tracking-wider text-slate-500">01 · Start with a trial</p>
                  <p className="mt-2 text-3xl font-extrabold tracking-tight text-slate-950">₹0</p>
                  <p className="mt-1 text-sm font-semibold text-slate-700">5-day free trial</p>
                </div>
                <span className="rounded-full bg-emerald-50 px-3 py-1 text-xs font-bold text-emerald-700">No automatic conversion</span>
              </div>
              <p className="mt-3 text-xs leading-5 text-slate-500">Unlimited entries during the trial; begins at Bridge activation, with one trial per Bridge device.</p>
            </article>
            <article className="rounded-2xl border-2 border-violet-200 bg-white p-5 sm:p-6">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <p className="text-xs font-bold uppercase tracking-wider text-violet-800">02 · Continue with the plan</p>
                  <p className="mt-2 text-3xl font-extrabold tracking-tight text-slate-950">₹1,100</p>
                  <p className="mt-1 text-sm font-semibold text-slate-700">per 28 days · all-in-one</p>
                </div>
                <Link href="/register" className="inline-flex h-10 shrink-0 items-center gap-2 rounded-full bg-violet-700 px-4 text-xs font-semibold text-white transition hover:bg-violet-800">
                  Get started <ArrowRight className="size-3.5" />
                </Link>
              </div>
              <p className="mt-3 text-xs leading-5 text-slate-500">One plan for currently available TallyEntry features.</p>
            </article>
          </div>
        </div>
      </section>

      <section aria-label="Product highlights" className="border-y border-slate-200 bg-[#fbfaff]">
        <div className="mx-auto grid max-w-7xl gap-5 px-5 py-6 sm:grid-cols-3 sm:px-8 sm:py-8">
          <div className="flex items-center justify-center gap-3 sm:justify-start">
            <span className="grid size-10 place-items-center rounded-xl bg-violet-100 text-violet-700"><FileText className="size-5" /></span>
            <span><strong className="block text-sm font-bold">Flexible imports</strong><span className="text-xs text-slate-500">PDF, image, CSV, and Excel</span></span>
          </div>
          <div className="flex items-center justify-center gap-3 border-slate-200 sm:justify-start sm:border-x sm:px-7">
            <span className="grid size-10 place-items-center rounded-xl bg-orange-100 text-orange-700"><Sparkles className="size-5" /></span>
            <span><strong className="block text-sm font-bold">Smarter matching</strong><span className="text-xs text-slate-500">Suggestions and reusable rules</span></span>
          </div>
          <div className="flex items-center justify-center gap-3 sm:justify-start sm:pl-2">
            <span className="grid size-10 place-items-center rounded-xl bg-emerald-100 text-emerald-700"><Check className="size-5" /></span>
            <span><strong className="block text-sm font-bold">You stay in control</strong><span className="text-xs text-slate-500">Approve before sending to Tally</span></span>
          </div>
        </div>
      </section>

      <section id="features" className="scroll-mt-20 px-5 py-20 sm:px-8 sm:py-28">
        <div className="mx-auto max-w-7xl">
          <div className="mx-auto max-w-2xl text-center">
            <span className="inline-flex items-center gap-2 rounded-full bg-orange-50 px-3 py-1.5 text-xs font-bold text-orange-700"><span className="size-1.5 rounded-full bg-orange-500" /> A smoother workflow</span>
            <h2 className="mt-5 text-3xl font-extrabold tracking-[-0.045em] text-slate-950 sm:text-5xl">From statement to Tally,<br className="hidden sm:block" /> without the busywork.</h2>
            <p className="mx-auto mt-5 max-w-xl text-sm leading-6 text-slate-600 sm:text-base sm:leading-7">Keep your bank-entry workflow organized—from the first upload to the final approved voucher.</p>
          </div>

          <div className="mt-12 grid gap-4 md:grid-cols-3">
            {features.map(({ icon: Icon, number, title, description }) => (
              <article key={number} className="group relative overflow-hidden rounded-3xl border border-slate-200 bg-white p-6 transition hover:-translate-y-1 hover:border-violet-200 hover:shadow-xl hover:shadow-violet-950/5 sm:p-8">
                <div className="flex items-center justify-between">
                  <span className="grid size-12 place-items-center rounded-2xl bg-violet-50 text-violet-700 transition group-hover:bg-violet-700 group-hover:text-white"><Icon className="size-5" /></span>
                  <span className="text-xs font-bold tracking-[0.16em] text-slate-300">{number}</span>
                </div>
                <h3 className="mt-7 text-lg font-bold tracking-tight text-slate-900">{title}</h3>
                <p className="mt-2 text-sm leading-6 text-slate-600">{description}</p>
                <div aria-hidden="true" className="absolute -bottom-12 -right-12 size-32 rounded-full bg-violet-50 transition group-hover:scale-150" />
              </article>
            ))}
          </div>
        </div>
      </section>

      <section id="how-it-works" className="scroll-mt-20 bg-[#f7f5fc] px-5 py-20 sm:px-8 sm:py-24">
        <div id="about" className="mx-auto grid max-w-7xl items-start gap-10 lg:grid-cols-[0.8fr_1.2fr]">
          <div className="scroll-mt-24 lg:sticky lg:top-28">
            <span className="text-xs font-bold uppercase tracking-[0.18em] text-violet-700">TallyEntry quick-start tutorial</span>
            <h2 className="mt-4 max-w-lg text-3xl font-extrabold tracking-[-0.045em] text-slate-950 sm:text-4xl">Your first bank entry, step by step.</h2>
            <p className="mt-5 max-w-lg text-sm leading-7 text-slate-600 sm:text-base">Follow the setup, bring in a statement, and review each entry before it reaches your connected Tally company. Expand a step to see what to do.</p>
            <Link href="/resources/setup-guide" className="mt-7 inline-flex items-center gap-2 text-sm font-bold text-violet-700 transition hover:text-violet-900">
              Open the full setup guide <ArrowRight className="size-4" />
            </Link>
          </div>
          <div className="space-y-3">
            {[
              {
                step: "01",
                title: "Create your account",
                body: "Register for TallyEntry and verify your account. Then sign in to start connecting the computer where Tally is installed.",
                link: "/register",
                linkLabel: "Create an account",
              },
              {
                step: "02",
                title: "Connect Tally with the Bridge",
                body: "Install the Tally Bridge on your Windows computer, pair it with your account, and discover the company you want to use.",
                link: "/resources/setup-guide",
                linkLabel: "See Bridge setup steps",
              },
              {
                step: "03",
                title: "Upload a bank statement",
                body: "Choose a PDF, image, CSV, or Excel statement. TallyEntry prepares transactions for review; a custom format can help with files that use a different layout.",
                link: "/features/banking",
                linkLabel: "Explore bank statement imports",
              },
              {
                step: "04",
                title: "Check, approve, and post",
                body: "Review dates, amounts, and suggested ledgers. Fix anything that needs attention, approve the entries you are ready to send, then verify the posted vouchers in Tally.",
                link: "/resources/automation-guide",
                linkLabel: "Learn about the review workflow",
              },
            ].map((item, index) => (
              <details key={item.step} open={index === 0} className="group rounded-2xl border border-white bg-white shadow-sm shadow-slate-900/[0.03]">
                <summary className="flex cursor-pointer list-none items-center gap-4 rounded-2xl p-5 marker:hidden sm:p-6 [&::-webkit-details-marker]:hidden">
                  <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-violet-50 text-xs font-bold tracking-[0.12em] text-violet-700">{item.step}</span>
                  <span className="min-w-0 flex-1 text-base font-bold text-slate-900">{item.title}</span>
                  <ChevronDown aria-hidden="true" className="size-5 shrink-0 text-slate-400 transition-transform group-open:rotate-180" />
                </summary>
                <div className="pb-5 pl-[4.75rem] pr-5 sm:pb-6 sm:pl-[5.5rem] sm:pr-6">
                  <p className="text-sm leading-6 text-slate-600">{item.body}</p>
                  <Link href={item.link} className="mt-3 inline-flex items-center gap-1.5 text-sm font-semibold text-violet-700 transition hover:text-violet-900">
                    {item.linkLabel} <ArrowRight className="size-3.5" />
                  </Link>
                </div>
              </details>
            ))}
          </div>
        </div>
      </section>

      <section id="pricing" className="scroll-mt-20 border-y border-slate-200 bg-white px-5 py-16 sm:px-8 sm:py-20">
        <div className="mx-auto flex max-w-7xl flex-col items-start justify-between gap-6 rounded-3xl bg-orange-50 px-6 py-7 sm:flex-row sm:items-center sm:px-9 sm:py-8">
          <div>
            <span className="text-xs font-bold uppercase tracking-[0.16em] text-orange-700">One all-in-one plan</span>
            <h2 className="mt-2 text-2xl font-extrabold tracking-tight text-slate-950">₹1,100 for 28 days</h2>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-600">Get all currently available TallyEntry features in one plan. Start with unlimited entries during your 5-day free trial after Tally Bridge activation.</p>
          </div>
          <Link href="/register" className="inline-flex h-11 shrink-0 items-center gap-2 rounded-full bg-violet-700 px-5 text-sm font-semibold text-white transition hover:bg-violet-800">
            See plan details <ArrowRight className="size-4" />
          </Link>
        </div>
      </section>

      <section id="partner" className="scroll-mt-20 px-5 py-14 sm:px-8">
        <div className="mx-auto flex max-w-7xl flex-col items-start justify-between gap-4 rounded-3xl border border-slate-200 p-6 sm:flex-row sm:items-center sm:p-8">
          <div>
            <h2 className="text-xl font-bold tracking-tight text-slate-950">Interested in partnering with TallyEntry?</h2>
            <p className="mt-1.5 text-sm text-slate-600">Sign in to reach the support team about partnership enquiries.</p>
          </div>
          <Link href="/contact-us" className="inline-flex items-center gap-2 rounded-full border border-slate-300 px-5 py-2.5 text-sm font-semibold text-slate-800 transition hover:border-violet-300 hover:text-violet-800">
            Contact support <ArrowUpRight className="size-4" />
          </Link>
        </div>
      </section>

      <section id="resources" className="scroll-mt-20 px-5 py-14 sm:px-8 sm:py-16">
        <div className="mx-auto max-w-7xl">
          <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-end">
            <div>
              <span className="text-xs font-bold uppercase tracking-[0.16em] text-violet-700">Resources</span>
              <h2 className="mt-2 text-2xl font-extrabold tracking-tight text-slate-950">Helpful links for your workflow</h2>
            </div>
            <p className="text-xs text-slate-500">Guides and updates are being added as TallyEntry grows.</p>
          </div>
          <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {resourceLinks.map((resource) => (
              <Link key={resource.href} href={resource.href} className="rounded-2xl border border-slate-200 p-4 transition hover:border-violet-200 hover:bg-violet-50/50">
                <span className="text-sm font-bold text-slate-900">{resource.label}</span>
                <span className="mt-1 block text-xs text-slate-500">{resource.description}</span>
              </Link>
            ))}
          </div>
        </div>
      </section>

      <section className="px-5 py-16 sm:px-8 sm:py-24">
        <div className="relative mx-auto max-w-7xl overflow-hidden rounded-[2rem] bg-violet-800 px-6 py-12 text-center text-white sm:px-12 sm:py-16">
          <div aria-hidden="true" className="absolute -right-16 -top-32 size-80 rounded-full border-[40px] border-white/[0.06]" />
          <div aria-hidden="true" className="absolute -bottom-40 -left-20 size-96 rounded-full bg-orange-400/20 blur-2xl" />
          <div className="relative mx-auto max-w-2xl">
            <span className="inline-flex items-center gap-2 rounded-full border border-white/20 bg-white/10 px-3 py-1.5 text-xs font-semibold text-violet-100"><LockKeyhole className="size-3.5" /> Your review. Your approval. Your books.</span>
            <h2 className="mt-5 text-3xl font-extrabold tracking-[-0.045em] sm:text-5xl">Ready to make bank entries simpler?</h2>
            <p className="mx-auto mt-4 max-w-xl text-sm leading-6 text-violet-100 sm:text-base sm:leading-7">Create your TallyEntry account and bring your next statement into a workflow built for review and control.</p>
            <Link href="/register" className="group mt-7 inline-flex h-12 items-center gap-2 rounded-full bg-white px-6 text-sm font-bold text-violet-800 shadow-lg transition hover:-translate-y-0.5 hover:bg-orange-100">
              Get started <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5" />
            </Link>
          </div>
        </div>
      </section>

      <footer className="border-t border-slate-200 px-5 py-8 sm:px-8">
        <div className="mx-auto max-w-7xl">
          <div className="grid gap-8 border-b border-slate-200 pb-8 sm:grid-cols-2 lg:grid-cols-[1.4fr_1fr_1.2fr_1fr_1fr]">
            <div className="space-y-3">
              <Link href="/" aria-label="TallyEntry home"><Logo /></Link>
              <p className="max-w-xs text-xs leading-5 text-slate-500">A thoughtful workflow for bringing bank entries into Tally.</p>
            </div>
            <div>
              <h2 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-900">Menu</h2>
              <div className="space-y-2 text-xs text-slate-600">
                <Link className="block hover:text-violet-700" href="/">Home</Link>
                <Link className="block hover:text-violet-700" href="/about">About Us</Link>
                <Link className="block hover:text-violet-700" href="/contact-us">Contact Us</Link>
                <Link className="block hover:text-violet-700" href="/contact-us">Book a Demo</Link>
                <Link className="block hover:text-violet-700" href="/pricing">Pricing</Link>
              </div>
            </div>
            <div>
              <h2 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-900">Features</h2>
              <div className="grid grid-cols-2 gap-x-3 gap-y-2 text-xs text-slate-600">
                {featureLinks.map((item) => (
                  <Link key={item.label} className="hover:text-violet-700" href={item.href}>{item.label}</Link>
                ))}
              </div>
            </div>
            <div>
              <h2 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-900">Resources</h2>
              <div className="space-y-2 text-xs text-slate-600">
                {resourceLinks.map((item) => (
                  <Link key={item.label} className="block hover:text-violet-700" href={item.href}>{item.label}</Link>
                ))}
                <Link className="block hover:text-violet-700" href="/contact-us">Support</Link>
              </div>
            </div>
            <div>
              <h2 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-900">Policies</h2>
              <div className="space-y-2 text-xs text-slate-600">
                {legalLinks.map((item) => (
                  <Link key={item.label} className="block hover:text-violet-700" href={item.href}>{item.label}</Link>
                ))}
              </div>
            </div>
          </div>
          <div className="flex flex-col gap-3 pt-5 text-[11px] leading-5 text-slate-500 sm:flex-row sm:items-center sm:justify-between">
            <p>Contact TallyEntry support for current policy documents before making a payment or submitting personal information.</p>
            <div className="flex shrink-0 items-center gap-4 font-semibold">
              <Link className="hover:text-violet-700" href="/login">Sign in</Link>
              <Link className="hover:text-violet-700" href="/register">Create account</Link>
            </div>
          </div>
        </div>
      </footer>
    </main>
  );
}
