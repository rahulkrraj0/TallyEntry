import type { Metadata } from "next";
import Link from "next/link";
import { AlertTriangle, BookOpen, Mail } from "lucide-react";

import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export const metadata: Metadata = {
  title: "Help & Support",
  description: "TallyEntry user guide, troubleshooting, and support contact.",
};

const supportEmail = "rahulkrraj0@gmail.com";
const supportMailto = `mailto:${supportEmail}?subject=${encodeURIComponent("TallyEntry bug or error")}`;

export default function SupportPage() {
  return (
    <>
      <PageHeader
        title="Help & Support"
        description="A practical guide to setting up TallyEntry, using its main features, and getting help when something goes wrong."
        actions={
          <Button asChild>
            <a href={supportMailto}><Mail /> Email support</a>
          </Button>
        }
      />

      <div className="space-y-6">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><BookOpen className="size-5" /> Get started</CardTitle>
            <CardDescription>Connect the Windows computer running Tally to your TallyEntry workspace.</CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="list-decimal space-y-3 pl-5 text-sm">
              <li>
                <strong>Create and verify your account.</strong> Register from the sign-in page and verify your email. If you joined by invitation, open the invitation link to accept it.
              </li>
              <li>
                <strong>Register a connector.</strong> Open <Link className="font-medium text-primary underline" href="/connectors">Tally Connector</Link>, select <em>Register connector</em>, name the Windows PC, and copy the one-time pairing code. Keep it private; if it expires, issue a new code from the connector.
              </li>
              <li>
                <strong>Install Bridge on the Tally PC.</strong> Download it from the connector page and run the installer. It installs under Program Files and opens the Bridge setup app.
              </li>
              <li>
                <strong>Connect Bridge.</strong> Enter the pairing code in the Bridge app. Confirm the cloud URL, Tally host/IP, and port for your setup, then choose <em>Install / Save and Connect</em>. The Bridge service starts automatically with Windows and the setup app creates a desktop shortcut. Keep Tally open on the computer with the company you want to use.
              </li>
              <li>
                <strong>Discover and choose a company.</strong> In Tally, open the company, then go to <Link className="font-medium text-primary underline" href="/companies">Companies</Link> in TallyEntry and choose <em>Discover from Tally</em>. Select the company you want to work in.
              </li>
            </ol>
            <p className="mt-4 text-xs text-muted-foreground">
              The Bridge installer supports 64-bit Windows 8.1 and Windows 10; Windows 8.0 is not supported. If Tally runs on another PC, use that PC&apos;s reachable network address as the Tally host.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Using the workspace</CardTitle>
            <CardDescription>Choose a company first when a page works with Tally company data.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4 text-sm">
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/companies">Companies</Link></h2>
              <p className="mt-1 text-muted-foreground">Discover companies from an online connector while the company is open in Tally, then choose <em>Use this company</em>. The active company is shown in the top bar. Company display labels and GST details are workspace metadata; unlinking a company removes it from this workspace but does not delete it from Tally.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/masters/ledgers">Ledgers</Link></h2>
              <p className="mt-1 text-muted-foreground">Search or filter the active company&apos;s ledgers, refresh the list from Tally, and use <em>New ledger</em> or the edit controls to make changes. Tally remains the source of truth; check the result in Tally after a save.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/sales">Transactions</Link></h2>
              <p className="mt-1 text-muted-foreground">Open the needed transaction type, such as Sales, Purchase, Payment, Receipt, Contra, Journal, or a note. Choose <em>New</em> to enter a voucher. Open an existing voucher row for its details and available edit or cancel actions. Check the confirmation message and Jobs &amp; Activity when Tally is slow to respond.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/reports/daybook">Reports and inventory</Link></h2>
              <p className="mt-1 text-muted-foreground">Choose a report or inventory view from the sidebar after selecting a company. Where filters are shown, enter the date range or search value and select <em>Apply</em>; use <em>Clear</em> to remove filters. These pages display data returned by Tally and do not post changes.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/documents/bank-statements">Bank statements</Link></h2>
              <p className="mt-1 text-muted-foreground">Upload a PDF, image, CSV, or Excel statement. Review the extracted rows and the consolidated statement errors, select or create the correct bank ledger, and approve valid rows. Posting is a separate step: nothing is posted to Tally until you choose to post it. Check the statement balance and each row before approving.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/documents">Documents</Link></h2>
              <p className="mt-1 text-muted-foreground">Use the relevant Document Center section to upload PDF, XML, CSV, or Excel files or to create an export. Review the preview and validation messages, make sure the target company and any required ledgers or stock items are correct, then explicitly post an import. Keep your original files until you have checked the result in Tally. Invoice scanning does not currently provide automatic OCR or field extraction.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/sync/jobs">Jobs &amp; Activity</Link></h2>
              <p className="mt-1 text-muted-foreground">Review connector operations, filter by status or date, and open an error message for details. A failed operation can be retried. If a job is marked <strong>UNCERTAIN</strong>, first check whether Tally applied it; do not retry a create until you have checked for duplicates.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/users">Users &amp; Permissions</Link></h2>
              <p className="mt-1 text-muted-foreground">Owners and admins can invite teammates. Members can work with the books; admins can also manage connectors and people. The owner manages roles. Verify your email before inviting users or registering a connector.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/subscription">Billing &amp; Subscription</Link></h2>
              <p className="mt-1 text-muted-foreground">The subscription plan is ₹1,100 for 28 days and requires manual administrator approval. Owners can scan the QR to prefill ₹1,100 to UPI ID <strong>rahulkrraj0@axl</strong> and submit the UPI UTR/reference for verification. File uploads require an active, unexpired plan. During signup, enter only another organization&apos;s referral code. A user cannot use their own referral code. Referral payout UPI ID and contact details are maintained on the Billing page after signup. ₹100 is accrued for each administrator-approved renewal after the referred organization&apos;s first activation. The owner can view the available referral balance and the platform administrator handles payout.</p>
            </section>
            <section>
              <h2 className="font-semibold"><Link className="text-primary underline" href="/settings/security">Account security</Link></h2>
              <p className="mt-1 text-muted-foreground">Open Settings to configure two-step verification and manage recovery options. Keep recovery codes somewhere safe and private.</p>
            </section>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><AlertTriangle className="size-5" /> Common problems</CardTitle>
            <CardDescription>Try these checks before repeating an accounting operation.</CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="list-disc space-y-2 pl-5 text-sm">
              <li><strong>Connector is offline:</strong> Confirm the Bridge service is running, Tally is open, the configured host and port are reachable, and the PC has internet access. Refresh status on the connector page.</li>
              <li><strong>No companies appear:</strong> Open the company in Tally, ensure its connector is online, and run <em>Discover from Tally</em> again.</li>
              <li><strong>Ledger or voucher operation reports an error:</strong> Read the full message in Jobs &amp; Activity. Check that the selected company is correct and required ledgers/groups exist in Tally.</li>
              <li><strong>Operation is uncertain or timed out:</strong> Check Tally and refresh the relevant list before trying again. A timeout does not prove that Tally rejected the change.</li>
              <li><strong>Import has validation errors:</strong> Review the listed row errors, correct the source data or ledger mapping, and only approve/post rows you have checked.</li>
            </ul>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>What to include when reporting a bug</CardTitle>
            <CardDescription>Send enough detail to help reproduce the problem, but never include passwords, pairing codes, or device tokens.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
              <li>The page or action you were using and the steps just before the error.</li>
              <li>The exact error text and a screenshot with sensitive information hidden.</li>
              <li>Approximate time of the issue, your Windows version, and whether Tally and Bridge showed as connected.</li>
              <li>If relevant, the job status/action from Jobs &amp; Activity and whether the change appears in Tally.</li>
            </ul>
            <p>
              Email <a className="font-medium text-primary underline" href={supportMailto}>{supportEmail}</a> for any bug, error, or help using TallyEntry.
            </p>
            <p className="text-xs text-muted-foreground">Some menu items may be incomplete or unavailable. The page will show a notice when a feature is not ready; contact support if a feature you need is missing.</p>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
