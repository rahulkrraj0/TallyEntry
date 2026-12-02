import { ArrowRight, ArrowUpRight, Check, ChevronDown, Mail, Menu, Phone, Sparkles } from "lucide-react";
import Link from "next/link";

import { Logo } from "@/components/layout/logo";
import { featurePages, policyPages, resourcePages, SITE_URL, type MarketingPageData } from "@/lib/marketing-content";

const featureNav = [
  ["Banking", "/features/banking"],
  ["Invoice Scan", "/features/invoice-scan"],
  ["Purchase", "/features/purchase"],
  ["Sales", "/features/sales"],
  ["Credit Note", "/features/credit-note"],
  ["Debit Note", "/features/debit-note"],
  ["Journal", "/features/journal"],
  ["Credit Card", "/features/credit-card"],
  ["All features", "/features"],
] as const;

const resourceNav = [
  ["Blog", "/resources/blog"],
  ["Why TallyEntry?", "/resources/why-tallyentry"],
  ["Setup Guide", "/resources/setup-guide"],
  ["Automation Guide", "/resources/automation-guide"],
  ["Free Tally data entry software", "/resources/free-data-entry-software-for-tally"],
  ["Free bank statement entry software", "/resources/free-bank-statement-entry-software-for-tally"],
  ["Free GST invoice entry software", "/resources/free-gst-invoice-entry-software-for-tally"],
  ["Unlimited Tally entry for free?", "/resources/unlimited-tally-entry-software-free"],
  ["Tally software comparison", "/resources/tally-entry-software-comparison"],
] as const;

const policyNav = [
  ["Terms & Conditions", "/terms-and-conditions"],
  ["Privacy Policy", "/privacy-policy"],
  ["Refund Policy", "/refund-policy"],
] as const;

function LinkList({ items }: { items: ReadonlyArray<readonly [string, string]> }) {
  return (
    <>
      {items.map(([label, href]) => (
        <Link key={href} href={href} className="block rounded-lg px-3 py-2 text-sm text-slate-600 transition hover:bg-violet-50 hover:text-violet-800">
          {label}
        </Link>
      ))}
    </>
  );
}

export function MarketingHeader() {
  return (
    <header className="sticky top-0 z-30 border-b border-slate-200/70 bg-white/95 backdrop-blur">
      <div className="mx-auto flex h-[70px] max-w-7xl items-center justify-between px-5 sm:px-8">
        <Link href="/" aria-label="TallyEntry home"><Logo /></Link>
        <nav aria-label="Main navigation" className="hidden items-center gap-6 text-sm font-medium text-slate-600 lg:flex">
          <Link className="transition hover:text-slate-950" href="/about">About Us</Link>
          <Link className="transition hover:text-slate-950" href="/pricing">Pricing</Link>
          <details className="group relative">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 py-3 transition hover:text-slate-950">
              Features <ChevronDown className="size-4 transition group-open:rotate-180" />
            </summary>
            <div className="absolute left-1/2 top-full z-30 grid w-[430px] -translate-x-1/2 grid-cols-2 gap-1 rounded-2xl border border-slate-200 bg-white p-3 shadow-xl shadow-slate-900/10">
              <LinkList items={featureNav} />
            </div>
          </details>
          <Link className="transition hover:text-slate-950" href="/partner">Partner Program</Link>
          <Link className="transition hover:text-slate-950" href="/contact-us">Contact</Link>
        </nav>
        <div className="flex items-center gap-2">
          <details className="group relative lg:hidden">
            <summary className="grid size-10 cursor-pointer list-none place-items-center rounded-full text-slate-700 hover:bg-slate-100" aria-label="Open menu">
              <Menu className="size-5 group-open:hidden" />
              <ChevronDown className="hidden size-5 group-open:block" />
            </summary>
            <nav aria-label="Mobile navigation" className="absolute right-0 top-full z-30 mt-3 max-h-[75vh] w-[min(90vw,360px)] overflow-y-auto rounded-2xl border border-slate-200 bg-white p-3 shadow-xl shadow-slate-900/10">
              <LinkList items={[
                ["Home", "/"],
                ["About Us", "/about"],
                ["Pricing", "/pricing"],
                ...featureNav,
                ["Partner Program", "/partner"],
                ["Contact & Support", "/contact-us"],
                ...resourceNav,
              ]} />
            </nav>
          </details>
          <Link href="/login" className="rounded-full px-3 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-100">Sign in</Link>
          <Link href="/register" className="inline-flex items-center gap-2 rounded-full bg-violet-700 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-violet-800 sm:px-5">
            Get started <ArrowUpRight className="size-4" />
          </Link>
        </div>
      </div>
    </header>
  );
}

export function MarketingStructuredData() {
  const data = [
    {
      "@context": "https://schema.org",
      "@type": "Organization",
      name: "TallyEntry",
      url: SITE_URL,
      logo: `${SITE_URL}/icon.svg`,
    },
    {
      "@context": "https://schema.org",
      "@type": "WebSite",
      name: "TallyEntry",
      url: SITE_URL,
      inLanguage: "en-IN",
    },
    {
      "@context": "https://schema.org",
      "@type": "SoftwareApplication",
      name: "TallyEntry",
      applicationCategory: "BusinessApplication",
      operatingSystem: "Web",
      url: SITE_URL,
      description: "A browser-based accounting workspace for importing bank statements, matching ledgers and reviewing entries for Tally.",
    },
  ];

  return <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(data) }} />;
}

export function MarketingFooter() {
  return (
    <footer className="border-t border-slate-200 bg-white px-5 py-10 sm:px-8">
      <div className="mx-auto max-w-7xl">
        <div className="grid gap-8 border-b border-slate-200 pb-8 sm:grid-cols-2 lg:grid-cols-[1.4fr_1fr_1.2fr_1fr_1fr]">
          <div className="space-y-3">
            <Link href="/" aria-label="TallyEntry home"><Logo /></Link>
            <p className="max-w-xs text-xs leading-5 text-slate-500">A thoughtful workflow for bringing bank entries into Tally.</p>
          </div>
          <div>
            <h2 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-900">Menu</h2>
            <div className="space-y-1">
              <LinkList items={[
                ["Home", "/"],
                ["About Us", "/about"],
                ["Contact Us", "/contact-us"],
                ["Book a Demo", "/contact-us"],
                ["Pricing", "/pricing"],
              ]} />
            </div>
          </div>
          <div>
            <h2 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-900">Features</h2>
            <div className="grid grid-cols-2 gap-x-2">
              <LinkList items={featureNav} />
            </div>
          </div>
          <div>
            <h2 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-900">Resources</h2>
            <div className="space-y-1">
              <LinkList items={resourceNav} />
            </div>
          </div>
          <div>
            <h2 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-900">Policies</h2>
            <div className="space-y-1">
              <LinkList items={policyNav} />
            </div>
          </div>
        </div>
        <div className="flex flex-col gap-3 pt-5 text-[11px] leading-5 text-slate-500 sm:flex-row sm:items-center sm:justify-between">
          <p>Product information reflects current TallyEntry availability. Verify accounting entries in Tally.</p>
          <p>© {new Date().getFullYear()} TallyEntry</p>
        </div>
      </div>
    </footer>
  );
}

export function MarketingPage({ page }: { page: MarketingPageData }) {
  const related = page.eyebrow.startsWith("Resources")
    ? Object.entries(resourcePages).filter(([, value]) => value.title !== page.title).map(([slug, value]) => ({ href: `/resources/${slug}`, label: value.title }))
    : page.eyebrow.startsWith("Policies")
      ? Object.entries(policyPages).filter(([, value]) => value.title !== page.title).map(([slug, value]) => ({ href: `/${slug}`, label: value.title }))
      : Object.entries(featurePages).filter(([, value]) => value.title !== page.title).map(([slug, value]) => ({ href: `/features/${slug}`, label: value.title }));

  return (
    <>
      <MarketingHeader />
      <main className="min-h-[65vh] overflow-hidden bg-white text-slate-950">
        <section className="relative isolate border-b border-slate-100">
          <div aria-hidden="true" className="absolute inset-0 -z-10 bg-[radial-gradient(#d9d4e7_0.7px,transparent_0.7px)] [background-size:22px_22px] opacity-35 [mask-image:linear-gradient(to_bottom,black,transparent_85%)]" />
          <div className="mx-auto max-w-5xl px-5 py-16 sm:px-8 sm:py-24">
            <nav aria-label="Breadcrumb" className="mb-8 text-xs text-slate-500">
              <Link className="hover:text-violet-700" href="/">Home</Link><span className="mx-2">/</span><span className="text-slate-700">{page.eyebrow.split(" · ")[0]}</span>
            </nav>
            <div className="inline-flex items-center gap-2 rounded-full border border-violet-200 bg-white/80 px-3.5 py-1.5 text-xs font-semibold text-violet-800 shadow-sm">
              <Sparkles className="size-3.5 text-orange-600" /> {page.eyebrow}
            </div>
            <h1 className="mt-6 max-w-4xl text-4xl font-extrabold leading-tight tracking-[-0.055em] text-slate-950 sm:text-6xl">{page.title}</h1>
            <p className="mt-6 max-w-3xl text-base leading-7 text-slate-600 sm:text-lg sm:leading-8">{page.description}</p>
            {page.availability ? (
              <p className="mt-4 inline-flex rounded-full bg-slate-100 px-3 py-1.5 text-xs font-semibold text-slate-700">
                Feature status: {page.availability === "available" ? "Available in TallyEntry" : page.availability === "partial" ? "Partially available" : "Planned"}
              </p>
            ) : null}
            <div className="mt-8 flex flex-wrap gap-3">
              <Link href={page.ctaHref ?? "/register"} className="inline-flex h-12 items-center gap-2 rounded-full bg-violet-700 px-6 text-sm font-semibold text-white shadow-lg shadow-violet-700/15 transition hover:-translate-y-0.5 hover:bg-violet-800">
                {page.ctaLabel ?? "Get started"} <ArrowRight className="size-4" />
              </Link>
              <Link href="/contact-us" className="inline-flex h-12 items-center rounded-full border border-slate-300 bg-white px-6 text-sm font-semibold text-slate-800 transition hover:border-slate-400">
                Contact support
              </Link>
            </div>
            {page.contactDetails ? (
              <div className="mt-10 grid gap-4 sm:grid-cols-2">
                <a
                  href={`mailto:${page.contactDetails.email}`}
                  className="group rounded-2xl border border-violet-200 bg-white p-5 shadow-sm transition hover:border-violet-400 hover:shadow-md sm:p-6"
                >
                  <span className="flex items-center gap-2 text-sm font-semibold text-violet-800">
                    <Mail className="size-5" aria-hidden="true" /> Email us
                  </span>
                  <span className="mt-3 block break-all text-xl font-extrabold tracking-tight text-slate-950 group-hover:text-violet-800 sm:text-2xl">
                    {page.contactDetails.email}
                  </span>
                </a>
                <a
                  href={`tel:${page.contactDetails.phone.replaceAll(" ", "")}`}
                  className="group rounded-2xl border border-violet-200 bg-white p-5 shadow-sm transition hover:border-violet-400 hover:shadow-md sm:p-6"
                >
                  <span className="flex items-center gap-2 text-sm font-semibold text-violet-800">
                    <Phone className="size-5" aria-hidden="true" /> Call us
                  </span>
                  <span className="mt-3 block text-2xl font-extrabold tracking-tight text-slate-950 group-hover:text-violet-800 sm:text-3xl">
                    {page.contactDetails.phone}
                  </span>
                </a>
              </div>
            ) : null}
          </div>
        </section>

        {page.pricePlan ? (
          <>
          <section aria-label="All-in-One pricing plan" className="mx-auto grid max-w-5xl items-start gap-8 px-5 py-14 sm:px-8 sm:py-20 lg:grid-cols-[1fr_0.85fr]">
            <div className="space-y-5">
              {page.paragraphs.map((paragraph) => <p key={paragraph} className="text-sm leading-7 text-slate-700 sm:text-base sm:leading-8">{paragraph}</p>)}
              <h2 className="pt-2 text-lg font-bold text-slate-900">Included in your plan</h2>
              <ul className="space-y-3">
                {page.bullets?.map((bullet) => (
                  <li key={bullet} className="flex items-start gap-3 text-sm leading-6 text-slate-700">
                    <span className="mt-1 grid size-5 shrink-0 place-items-center rounded-full bg-emerald-100 text-emerald-700"><Check className="size-3.5" /></span>{bullet}
                  </li>
                ))}
              </ul>
            </div>
            <aside className="h-fit rounded-3xl border border-violet-200 bg-white p-6 shadow-[0_24px_70px_-35px_rgba(76,29,149,0.35)] sm:p-8">
              <span className="inline-flex rounded-full bg-violet-100 px-3 py-1 text-[11px] font-bold uppercase tracking-[0.12em] text-violet-800">One simple plan</span>
              <h2 className="mt-4 text-2xl font-extrabold tracking-tight text-slate-950">{page.pricePlan.name}</h2>
              <p className="mt-2 text-sm text-slate-600">All-in-one access for your organization</p>
              <div className="mt-6 flex items-baseline gap-2">
                <span className="text-4xl font-extrabold tracking-[-0.05em] text-slate-950">{page.pricePlan.amount}</span>
                <span className="text-sm text-slate-500">{page.pricePlan.period}</span>
              </div>
              <ul className="mt-6 space-y-3 border-t border-slate-100 pt-5">
                {page.pricePlan.inclusions.map((item) => (
                  <li key={item} className="flex items-start gap-2.5 text-sm text-slate-700">
                    <Check className="mt-0.5 size-4 shrink-0 text-emerald-600" />{item}
                  </li>
                ))}
              </ul>
              <Link href={page.ctaHref ?? "/register"} className="mt-7 inline-flex h-12 w-full items-center justify-center gap-2 rounded-full bg-violet-700 px-5 text-sm font-semibold text-white transition hover:bg-violet-800">
                {page.ctaLabel ?? "Get started"} <ArrowRight className="size-4" />
              </Link>
              <p className="mt-3 text-center text-xs leading-5 text-slate-500">Includes unlimited entries during the 5-day free trial after Tally Bridge activation.</p>
            </aside>
          </section>
          <section aria-labelledby="pricing-overview-title" className="bg-white px-5 pb-14 sm:px-8 sm:pb-16">
            <div className="mx-auto max-w-5xl rounded-3xl border border-slate-200 bg-white p-5 shadow-sm sm:p-8">
              <div className="text-center">
                <span className="text-xs font-bold uppercase tracking-[0.16em] text-orange-700">Pricing at a glance</span>
                <h2 id="pricing-overview-title" className="mt-2 text-xl font-extrabold tracking-tight text-slate-950 sm:text-2xl">Try it free, then choose the one plan</h2>
              </div>
              <div className="mt-7 grid items-stretch gap-3 sm:grid-cols-[1fr_auto_1fr] sm:items-center sm:gap-5">
                <div className="rounded-2xl border border-slate-200 bg-[#faf9fd] p-5 text-center sm:p-6">
                  <span className="text-xs font-bold uppercase tracking-wider text-slate-500">Bridge activation</span>
                  <p className="mt-3 text-3xl font-extrabold tracking-tight text-slate-950">₹0</p>
                  <p className="mt-1 text-sm font-semibold text-slate-700">5-day free trial</p>
                  <p className="mt-2 text-xs leading-5 text-slate-500">Unlimited entries during the trial · one trial per Bridge device</p>
                </div>
                <div aria-hidden="true" className="hidden text-2xl font-light text-violet-400 sm:block">→</div>
                <div className="rounded-2xl border-2 border-violet-300 bg-violet-50/50 p-5 text-center sm:p-6">
                  <span className="text-xs font-bold uppercase tracking-wider text-violet-800">All-in-One plan</span>
                  <p className="mt-3 text-3xl font-extrabold tracking-tight text-slate-950">₹1,100</p>
                  <p className="mt-1 text-sm font-semibold text-slate-700">per 28 days</p>
                  <p className="mt-2 text-xs leading-5 text-slate-500">All currently available features</p>
                </div>
              </div>
              <p className="mt-5 text-center text-xs leading-5 text-slate-500">Unlimited entries during the 5-day trial; it does not automatically convert to a paid plan. After payment, submit your UPI reference; an administrator verifies it before activation.</p>
            </div>
          </section>
          <section aria-labelledby="subscription-process-title" className="border-y border-slate-200 bg-[#faf9fd] px-5 py-14 sm:px-8 sm:py-16">
            <div className="mx-auto max-w-5xl">
              <div className="mx-auto max-w-2xl text-center">
                <span className="text-xs font-bold uppercase tracking-[0.16em] text-violet-700">Simple process</span>
                <h2 id="subscription-process-title" className="mt-3 text-2xl font-extrabold tracking-tight text-slate-950 sm:text-3xl">From trial to subscription</h2>
                <p className="mt-3 text-sm leading-6 text-slate-600">See how to start using TallyEntry and continue with the all-in-one plan.</p>
              </div>
              <div className="relative mt-9">
                <div aria-hidden="true" className="absolute left-[12%] right-[12%] top-6 hidden h-px bg-violet-200 lg:block" />
                <ol className="relative grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                {[
                  { number: "01", title: "Create your account", body: "Register your organization and verify your email." },
                  { number: "02", title: "Activate the Bridge", body: "Connect the Windows computer running Tally to your workspace." },
                  { number: "03", title: "Use your 5-day trial", body: "Get unlimited entries during the trial. It starts when the Bridge is activated; one trial per Bridge device." },
                  { number: "04", title: "Subscribe when ready", body: "Pay ₹1,100 for 28 days and submit your UPI reference for administrator verification." },
                ].map((step) => (
                  <li key={step.number} className="relative rounded-2xl border border-slate-200 bg-white p-5 shadow-sm shadow-slate-900/[0.03]">
                    <span className="relative z-10 grid size-12 place-items-center rounded-full border-4 border-white bg-violet-100 text-xs font-extrabold text-violet-800 shadow-sm">{step.number}</span>
                    <h3 className="mt-4 text-sm font-bold text-slate-900">{step.title}</h3>
                    <p className="mt-2 text-xs leading-5 text-slate-600">{step.body}</p>
                  </li>
                ))}
                </ol>
              </div>
              <p className="mt-5 text-center text-xs text-slate-500">A paid subscription does not activate automatically when the trial ends; payment is reviewed before activation.</p>
            </div>
          </section>
          </>
        ) : (
          <section className="mx-auto grid max-w-5xl gap-10 px-5 py-14 sm:px-8 sm:py-20 lg:grid-cols-[1fr_0.7fr]">
            <div className="space-y-5">
              {page.paragraphs.map((paragraph) => <p key={paragraph} className="text-sm leading-7 text-slate-700 sm:text-base sm:leading-8">{paragraph}</p>)}
              {page.bullets?.length ? (
                <ul className="space-y-3 pt-2">
                  {page.bullets.map((bullet) => (
                    <li key={bullet} className="flex items-start gap-3 text-sm leading-6 text-slate-700">
                      <span className="mt-1 grid size-5 shrink-0 place-items-center rounded-full bg-emerald-100 text-emerald-700"><Check className="size-3.5" /></span>{bullet}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
            <aside className="h-fit rounded-3xl border border-slate-200 bg-[#faf9fd] p-6 sm:p-7">
              <h2 className="text-xs font-bold uppercase tracking-[0.16em] text-violet-700">Explore TallyEntry</h2>
              <p className="mt-3 text-sm leading-6 text-slate-600">Find a workflow or guide that fits what you need.</p>
              <div className="mt-4 divide-y divide-slate-200">
                {related.slice(0, 5).map((item) => (
                  <Link key={item.href} href={item.href} className="flex items-center justify-between gap-3 py-3 text-sm font-medium text-slate-700 transition hover:text-violet-800">
                    <span>{item.label}</span><ArrowUpRight className="size-4 shrink-0" />
                  </Link>
                ))}
              </div>
              <Link href="/resources/setup-guide" className="mt-3 inline-flex items-center gap-2 text-xs font-semibold text-violet-700 hover:text-violet-900">
                Read the setup guide <ArrowRight className="size-3.5" />
              </Link>
            </aside>
          </section>
        )}
        {page.comparison ? (
          <section aria-labelledby="workflow-comparison-title" className="border-y border-slate-200 bg-[#faf9fd] px-5 py-14 sm:px-8 sm:py-16">
            <div className="mx-auto max-w-5xl">
              <h2 id="workflow-comparison-title" className="text-2xl font-extrabold tracking-tight text-slate-950 sm:text-3xl">{page.comparison.heading}</h2>
              <div className="mt-6 overflow-x-auto rounded-2xl border border-slate-200 bg-white">
                <table className="w-full min-w-[720px] border-collapse text-left text-sm">
                  <thead className="bg-violet-50 text-slate-900">
                    <tr>
                      <th scope="col" className="w-40 px-4 py-3 font-bold">Criteria</th>
                      {page.comparison.columns.map((column) => <th scope="col" key={column} className="px-4 py-3 font-bold">{column}</th>)}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {page.comparison.rows.map((row) => (
                      <tr key={row.criterion}>
                        <th scope="row" className="px-4 py-3 font-semibold text-slate-800">{row.criterion}</th>
                        {row.values.map((value, index) => <td key={`${row.criterion}-${index}`} className="px-4 py-3 leading-6 text-slate-600">{value}</td>)}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-3 text-xs leading-5 text-slate-500">Features and prices can change. Confirm current details with each software provider before you decide.</p>
            </div>
          </section>
        ) : null}
        {page.sections?.length ? (
          <div className="mx-auto max-w-5xl space-y-10 px-5 py-14 sm:px-8 sm:py-16">
            {page.sections.map((section) => (
              <section key={section.heading} aria-labelledby={`section-${section.heading.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`}>
                <h2 id={`section-${section.heading.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`} className="text-2xl font-extrabold tracking-tight text-slate-950 sm:text-3xl">{section.heading}</h2>
                <div className="mt-4 space-y-4">
                  {section.paragraphs.map((paragraph) => <p key={paragraph} className="text-sm leading-7 text-slate-700 sm:text-base sm:leading-8">{paragraph}</p>)}
                </div>
                {section.bullets?.length ? (
                  <ul className="mt-5 grid gap-3 sm:grid-cols-2">
                    {section.bullets.map((bullet) => (
                      <li key={bullet} className="flex items-start gap-3 rounded-xl border border-slate-200 bg-white p-4 text-sm leading-6 text-slate-700">
                        <span className="mt-1 grid size-5 shrink-0 place-items-center rounded-full bg-emerald-100 text-emerald-700"><Check className="size-3.5" /></span>{bullet}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </section>
            ))}
          </div>
        ) : null}
        {page.faqs?.length ? (
          <section aria-labelledby="faq-title" className="border-y border-slate-200 bg-[#faf9fd] px-5 py-14 sm:px-8 sm:py-16">
            <div className="mx-auto max-w-5xl">
              <h2 id="faq-title" className="text-2xl font-extrabold tracking-tight text-slate-950 sm:text-3xl">Frequently asked questions</h2>
              <div className="mt-5 divide-y divide-slate-200 rounded-2xl border border-slate-200 bg-white px-5">
                {page.faqs.map((faq) => (
                  <details key={faq.question} className="group py-4">
                    <summary className="flex cursor-pointer list-none items-center justify-between gap-4 text-sm font-bold text-slate-900">
                      {faq.question}<ChevronDown className="size-4 shrink-0 text-violet-700 transition group-open:rotate-180" />
                    </summary>
                    <p className="mt-3 pr-7 text-sm leading-6 text-slate-600">{faq.answer}</p>
                  </details>
                ))}
              </div>
            </div>
          </section>
        ) : null}
        {page.eyebrow.startsWith("Policies") ? (
          <p className="mx-auto max-w-5xl px-5 pb-12 text-xs leading-5 text-slate-500 sm:px-8">
            This page does not replace legal advice. Contact TallyEntry for the current policy document before making a payment or submitting personal information.
          </p>
        ) : null}
      </main>
      <MarketingFooter />
    </>
  );
}
