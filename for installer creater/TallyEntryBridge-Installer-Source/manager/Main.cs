using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

namespace TallyEntry.Bridge.Manager
{
    static class Program
    {
        [STAThread]
        static void Main(string[] args)
        {
            bool createdNew;
            using (Mutex mutex = new Mutex(true, "Global\\TallyEntryBridgeManager", out createdNew))
            {
                EventWaitHandle showEvent = new EventWaitHandle(false, EventResetMode.AutoReset, "Global\\TallyEntryBridgeManagerShow");
                if (!createdNew)
                {
                    // Already running in the tray: just bring its window up.
                    showEvent.Set();
                    return;
                }
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                bool startHidden = false;
                foreach (string a in args) if (a.Equals("--tray", StringComparison.OrdinalIgnoreCase)) startHidden = true;
                Application.Run(new MainForm(startHidden, showEvent));
            }
        }
    }

    class MainForm : Form
    {
        static readonly Color Green = Color.FromArgb(34, 160, 80);
        static readonly Color Red = Color.FromArgb(200, 50, 50);
        static readonly Color Amber = Color.FromArgb(230, 160, 0);
        static readonly Color Grey = Color.FromArgb(140, 140, 140);

        [DllImport("user32.dll", CharSet = CharSet.Auto)]
        static extern bool DestroyIcon(IntPtr handle);

        NotifyIcon tray;
        Icon iconGreen, iconRed, iconAmber;
        System.Windows.Forms.Timer timer, updateTimer;
        int updating;
        bool startHidden, allowShow, hintShown;
        int checking;
        readonly EventWaitHandle showEvent;

        Label updateLabel, linkDot, linkText, svcDot, svcText, tallyDot, tallyText, cloudDot, cloudText, webDot, webText;
        TextBox txtCloud, txtWeb, txtHost, txtPort, txtDevice, txtCode;
        CheckBox chkAuto; Button btnLog, btnUpdate, btnOpen, btnSave, btnTest, btnToggle, btnDefaults, btnClearCode;

        public MainForm(bool startHidden, EventWaitHandle showEvent)
        {
            this.startHidden = startHidden;
            this.showEvent = showEvent;
            BuildUi();
            BuildTray();

            Thread t = new Thread(delegate ()
            {
                while (true)
                {
                    showEvent.WaitOne();
                    try { BeginInvoke(new MethodInvoker(ShowWindow)); } catch (Exception) { return; }
                }
            });
            t.IsBackground = true;
            t.Start();

            LoadIntoFields(false);
            timer = new System.Windows.Forms.Timer();
            timer.Interval = 15000;
            timer.Tick += delegate { RunChecks(null); };
            timer.Start();

            updateTimer = new System.Windows.Forms.Timer();
            updateTimer.Interval = 6 * 60 * 60 * 1000;
            updateTimer.Tick += delegate { if (chkAuto.Checked) CheckUpdates(false); };
            updateTimer.Start();
            System.Windows.Forms.Timer first = new System.Windows.Forms.Timer();
            first.Interval = 60 * 1000;
            first.Tick += delegate { first.Stop(); first.Dispose(); if (chkAuto.Checked) CheckUpdates(false); };
            first.Start();
        }

        // ---------- UI ----------
        Label MakeLabel(string text, int x, int y, int w)
        {
            Label l = new Label();
            l.Text = text; l.Left = x; l.Top = y; l.Width = w; l.Height = 20;
            return l;
        }

        TextBox MakeBox(int x, int y, int w)
        {
            TextBox b = new TextBox();
            b.Left = x; b.Top = y; b.Width = w;
            return b;
        }

        void StatusRow(GroupBox g, string title, int y, out Label dot, out Label text)
        {
            Label name = MakeLabel(title, 14, y, 130);
            name.Font = new Font(Font, FontStyle.Bold);
            dot = MakeLabel("\u25CF", 150, y - 3, 24);
            dot.Font = new Font("Segoe UI", 14f);
            dot.ForeColor = Grey;
            text = MakeLabel("Checking...", 176, y, 250);
            g.Controls.Add(name); g.Controls.Add(dot); g.Controls.Add(text);
        }

        void BuildUi()
        {
            Text = "TallyEntry Bridge " + Updater.CurrentVersion;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(460, 592);
            Font = new Font("Segoe UI", 9f);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }

            GroupBox gs = new GroupBox();
            gs.Text = "Status"; gs.Left = 12; gs.Top = 10; gs.Width = 436; gs.Height = 172;
            StatusRow(gs, "Bridge service", 26, out svcDot, out svcText);
            StatusRow(gs, "Tally", 54, out tallyDot, out tallyText);
            StatusRow(gs, "Cloud API", 82, out cloudDot, out cloudText);
            StatusRow(gs, "TallyEntry website", 110, out webDot, out webText);
            StatusRow(gs, "Bridge to website", 138, out linkDot, out linkText);
            Controls.Add(gs);

            GroupBox gc = new GroupBox();
            gc.Text = "Settings"; gc.Left = 12; gc.Top = 190; gc.Width = 436; gc.Height = 264;
            gc.Controls.Add(MakeLabel("Cloud API URL", 14, 28, 130));
            txtCloud = MakeBox(150, 25, 270); gc.Controls.Add(txtCloud);
            gc.Controls.Add(MakeLabel("Website address", 14, 60, 130));
            txtWeb = MakeBox(150, 57, 270); gc.Controls.Add(txtWeb);
            gc.Controls.Add(MakeLabel("Tally host", 14, 92, 130));
            txtHost = MakeBox(150, 89, 270); gc.Controls.Add(txtHost);
            gc.Controls.Add(MakeLabel("Tally port", 14, 124, 130));
            txtPort = MakeBox(150, 121, 80); gc.Controls.Add(txtPort);
            gc.Controls.Add(MakeLabel("Device name", 14, 156, 130));
            txtDevice = MakeBox(150, 153, 270); gc.Controls.Add(txtDevice);
            gc.Controls.Add(MakeLabel("Connection code", 14, 188, 130));
            txtCode = MakeBox(150, 185, 180); gc.Controls.Add(txtCode);
            btnClearCode = new Button(); btnClearCode.Text = "Clear"; btnClearCode.Left = 338; btnClearCode.Top = 183; btnClearCode.Width = 82;
            btnClearCode.Click += delegate { txtCode.Text = ""; };
            gc.Controls.Add(btnClearCode);
            Label hint = MakeLabel("Sign in on the website, register a connector, and paste its one-time connection code here, then click Save && connect. " +
                                   "Clear it once the website shows the connector online.", 14, 216, 410);
            hint.Height = 40; hint.ForeColor = Grey;
            gc.Controls.Add(hint);
            Controls.Add(gc);

            btnSave = new Button(); btnSave.Text = "Save && connect"; btnSave.Left = 12; btnSave.Top = 466; btnSave.Width = 140; btnSave.Height = 30;
            btnSave.Click += delegate { SaveAndRestart(); };
            btnTest = new Button(); btnTest.Text = "Test connection"; btnTest.Left = 160; btnTest.Top = 466; btnTest.Width = 140; btnTest.Height = 30;
            btnTest.Click += delegate { TestNow(); };
            btnDefaults = new Button(); btnDefaults.Text = "Reset to defaults"; btnDefaults.Left = 308; btnDefaults.Top = 466; btnDefaults.Width = 140; btnDefaults.Height = 30;
            btnDefaults.Click += delegate
            {
                txtWeb.Text = BridgeSettings.DefaultWebsiteUrl;
                txtCloud.Text = BridgeSettings.DefaultCloudUrl;
                txtHost.Text = BridgeSettings.DefaultHost;
                txtPort.Text = BridgeSettings.DefaultPort.ToString();
            };
            btnToggle = new Button(); btnToggle.Text = "Start service"; btnToggle.Left = 12; btnToggle.Top = 504; btnToggle.Width = 140; btnToggle.Height = 30;
            btnToggle.Click += delegate { ToggleService(); };
            btnOpen = new Button(); btnOpen.Text = "Open website"; btnOpen.Left = 160; btnOpen.Top = 504; btnOpen.Width = 140; btnOpen.Height = 30;
            btnOpen.Click += delegate { OpenWebsite(); };
            btnLog = new Button(); btnLog.Text = "View bridge log"; btnLog.Left = 308; btnLog.Top = 504; btnLog.Width = 140; btnLog.Height = 30;
            btnLog.Click += delegate { ShowLog(); };
            Controls.Add(btnSave); Controls.Add(btnTest); Controls.Add(btnDefaults); Controls.Add(btnToggle); Controls.Add(btnOpen); Controls.Add(btnLog);

            chkAuto = new CheckBox(); chkAuto.Text = "Update automatically"; chkAuto.Left = 12; chkAuto.Top = 546; chkAuto.Width = 200;
            try { chkAuto.Checked = ConfigStore.GetAutoUpdate(); } catch (Exception) { chkAuto.Checked = true; }
            chkAuto.CheckedChanged += delegate
            {
                try { ConfigStore.SetAutoUpdate(chkAuto.Checked); } catch (Exception) { }
            };
            btnUpdate = new Button(); btnUpdate.Text = "Check for updates"; btnUpdate.Left = 308; btnUpdate.Top = 542; btnUpdate.Width = 140; btnUpdate.Height = 28;
            btnUpdate.Click += delegate { CheckUpdates(true); };
            updateLabel = MakeLabel("Closing this window keeps the Bridge running in the background.", 12, 570, 436);
            updateLabel.ForeColor = Grey;
            Controls.Add(chkAuto); Controls.Add(btnUpdate); Controls.Add(updateLabel);
        }

        Icon MakeDotIcon(Color c)
        {
            using (Bitmap bmp = new Bitmap(32, 32))
            {
                using (Graphics g = Graphics.FromImage(bmp))
                {
                    g.SmoothingMode = SmoothingMode.AntiAlias;
                    using (SolidBrush b = new SolidBrush(Color.FromArgb(15, 118, 110)))
                        g.FillEllipse(b, 1, 1, 30, 30);
                    using (SolidBrush w = new SolidBrush(Color.White))
                    {
                        g.FillRectangle(w, 8, 8, 16, 4);
                        g.FillRectangle(w, 14, 12, 4, 12);
                    }
                    using (SolidBrush st = new SolidBrush(c))
                    using (Pen outline = new Pen(Color.White, 2f))
                    {
                        g.FillEllipse(st, 17, 17, 14, 14);
                        g.DrawEllipse(outline, 17, 17, 14, 14);
                    }
                }
                IntPtr h = bmp.GetHicon();
                Icon tmp = Icon.FromHandle(h);
                Icon copy = (Icon)tmp.Clone();
                tmp.Dispose();
                DestroyIcon(h);
                return copy;
            }
        }

        void BuildTray()
        {
            iconGreen = MakeDotIcon(Green);
            iconRed = MakeDotIcon(Red);
            iconAmber = MakeDotIcon(Amber);

            ContextMenuStrip menu = new ContextMenuStrip();
            menu.Items.Add("Open TallyEntry Bridge", null, delegate { ShowWindow(); });
            menu.Items.Add("Check now", null, delegate { RunChecks(null); });
            menu.Items.Add("Check for updates", null, delegate { CheckUpdates(true); });
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Close manager (service keeps running)", null, delegate { ExitManager(); });

            tray = new NotifyIcon();
            tray.Icon = iconAmber;
            tray.Text = "TallyEntry Bridge - checking...";
            tray.ContextMenuStrip = menu;
            tray.Visible = true;
            tray.DoubleClick += delegate { ShowWindow(); };
        }

        // ---------- window behaviour ----------
        protected override void SetVisibleCore(bool value)
        {
            if (!allowShow && !IsHandleCreated)
            {
                // Create the handle now so BeginInvoke works while hidden, then honour --tray.
                CreateHandle();
                allowShow = true;
                value = !startHidden;
                RunChecks(null);
            }
            base.SetVisibleCore(value);
        }

        void ShowWindow()
        {
            LoadIntoFields(false);
            Show();
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            BringToFront();
            RunChecks(null);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
                Hide();
                if (!hintShown)
                {
                    hintShown = true;
                    tray.ShowBalloonTip(3000, "TallyEntry Bridge", "Still running in the background. Use the tray icon to reopen.", ToolTipIcon.Info);
                }
                return;
            }
            base.OnFormClosing(e);
        }

        void ExitManager()
        {
            tray.Visible = false;
            tray.Dispose();
            Application.Exit();
            Environment.Exit(0);
        }

        // ---------- settings ----------
        void LoadIntoFields(bool quiet)
        {
            try
            {
                BridgeSettings s = ConfigStore.Load(ConfigStore.SettingsPath);
                txtCloud.Text = s.CloudBaseUrl;
                txtWeb.Text = s.WebsiteUrl;
                txtHost.Text = s.TallyHost;
                txtPort.Text = s.TallyPort.ToString();
                txtDevice.Text = s.DeviceName;
                txtCode.Text = s.PairingCode;
            }
            catch (Exception ex)
            {
                if (!quiet) MessageBox.Show(this, "Could not read settings:\r\n" + ex.Message, "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        bool ReadFields(out BridgeSettings s)
        {
            s = new BridgeSettings();
            s.CloudBaseUrl = txtCloud.Text;
            s.WebsiteUrl = txtWeb.Text;
            s.TallyHost = txtHost.Text;
            s.DeviceName = txtDevice.Text;
            s.PairingCode = txtCode.Text;
            int port;
            if (!int.TryParse(txtPort.Text.Trim(), out port)) port = 0;
            s.TallyPort = port;
            string err = ConfigStore.Validate(s);
            if (err != null)
            {
                MessageBox.Show(this, err, "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return false;
            }
            txtCloud.Text = s.CloudBaseUrl;
            txtWeb.Text = s.WebsiteUrl;
            txtHost.Text = s.TallyHost;
            return true;
        }

        void SetBusy(string msg)
        {
            updateLabel.Text = msg;
            bool enable = string.IsNullOrEmpty(msg);
            btnSave.Enabled = enable; btnTest.Enabled = enable; btnToggle.Enabled = enable; btnDefaults.Enabled = enable;
        }

        void SaveAndRestart()
        {
            BridgeSettings s;
            if (!ReadFields(out s)) return;
            try
            {
                ConfigStore.Save(ConfigStore.SettingsPath, s);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "Could not save settings (run the manager as administrator):\r\n" + ex.Message,
                    "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }
            SetBusy("Saved. Restarting the Bridge service...");
            ThreadPool.QueueUserWorkItem(delegate
            {
                string error = null;
                try
                {
                    if (ServiceControl.State() == "Not installed") error = "Settings saved, but the Bridge service is not installed. Re-run the installer.";
                    else ServiceControl.Restart();
                }
                catch (Exception ex) { error = "Settings saved, but the service could not be restarted:\r\n" + ex.Message; }
                try
                {
                    BeginInvoke(new MethodInvoker(delegate
                    {
                        SetBusy("");
                        if (error != null) MessageBox.Show(this, error, "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                        RunChecks(null);
                    }));
                }
                catch (Exception) { }
            });
        }

        // manual == true: user clicked; ask before installing and report "up to date".
        void CheckUpdates(bool manual)
        {
            if (Interlocked.CompareExchange(ref updating, 1, 0) != 0) return;
            string website = BridgeSettings.DefaultWebsiteUrl;
            try { website = ConfigStore.Load(ConfigStore.SettingsPath).WebsiteUrl; } catch (Exception) { }
            if (manual) updateLabel.Text = "Checking for updates...";
            ThreadPool.QueueUserWorkItem(delegate
            {
                UpdateInfo info = null; string error = null;
                try { info = Updater.Check(website); }
                catch (Exception ex) { error = ex.Message; }
                try
                {
                    BeginInvoke(new MethodInvoker(delegate
                    {
                        if (error != null)
                        {
                            updateLabel.Text = "Update check failed: " + error;
                            if (manual) MessageBox.Show(this, "Could not check for updates:\r\n" + error, "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                            Interlocked.Exchange(ref updating, 0);
                        }
                        else if (info == null)
                        {
                            updateLabel.Text = "You have the latest version (" + Updater.CurrentVersion + ").";
                            if (manual) MessageBox.Show(this, "You have the latest version (" + Updater.CurrentVersion + ").", "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Information);
                            Interlocked.Exchange(ref updating, 0);
                        }
                        else if (manual && MessageBox.Show(this, "Version " + info.Version + " is available. Install it now?\r\nThe Bridge restarts briefly.",
                                     "TallyEntry Bridge", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
                        {
                            updateLabel.Text = "Version " + info.Version + " is available.";
                            Interlocked.Exchange(ref updating, 0);
                        }
                        else InstallUpdate(info);
                    }));
                }
                catch (Exception) { Interlocked.Exchange(ref updating, 0); }
            });
        }

        void InstallUpdate(UpdateInfo info)
        {
            updateLabel.Text = "Downloading version " + info.Version + "...";
            tray.ShowBalloonTip(3000, "TallyEntry Bridge", "Updating to version " + info.Version + "...", ToolTipIcon.Info);
            ThreadPool.QueueUserWorkItem(delegate
            {
                string path = null, error = null;
                try { path = Updater.Download(info); }
                catch (Exception ex) { error = ex.Message; }
                try
                {
                    BeginInvoke(new MethodInvoker(delegate
                    {
                        if (error != null)
                        {
                            updateLabel.Text = "Update failed: " + error;
                            Interlocked.Exchange(ref updating, 0);
                            return;
                        }
                        try
                        {
                            Updater.RunSilent(path);
                            tray.Visible = false;
                            Environment.Exit(0); // the installer replaces this program and starts it again
                        }
                        catch (Exception ex)
                        {
                            updateLabel.Text = "Could not start the update: " + ex.Message;
                            Interlocked.Exchange(ref updating, 0);
                        }
                    }));
                }
                catch (Exception) { Interlocked.Exchange(ref updating, 0); }
            });
        }

        void ShowLog()
        {
            Cursor = Cursors.WaitCursor;
            System.Collections.Generic.List<string> lines;
            try { lines = BridgeLog.Recent(60); } finally { Cursor = Cursors.Default; }
            Form f = new Form();
            f.Text = "Bridge log (Windows Application log, last 7 days)";
            f.StartPosition = FormStartPosition.CenterParent;
            f.ClientSize = new Size(760, 440);
            f.Font = Font;
            TextBox tb = new TextBox();
            tb.Multiline = true; tb.ReadOnly = true; tb.ScrollBars = ScrollBars.Both; tb.WordWrap = false;
            tb.Dock = DockStyle.Fill; tb.Font = new Font("Consolas", 9f);
            tb.Text = lines.Count == 0
                ? "No bridge messages found. The service only writes warnings and errors to the Windows log, so no messages usually means no problems."
                : string.Join("\r\n\r\n", lines.ToArray());
            Button copy = new Button(); copy.Text = "Copy all"; copy.Dock = DockStyle.Bottom; copy.Height = 30;
            copy.Click += delegate { try { Clipboard.SetText(tb.Text); } catch (Exception) { } };
            f.Controls.Add(tb); f.Controls.Add(copy);
            f.ShowDialog(this);
            f.Dispose();
        }

        void OpenWebsite()
        {
            string url = BridgeSettings.DefaultWebsiteUrl;
            try
            {
                string u = txtWeb.Text.Trim();
                if (u.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || u.StartsWith("https://", StringComparison.OrdinalIgnoreCase)) url = u;
                System.Diagnostics.Process.Start(url);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "Could not open " + url + "\r\n" + ex.Message, "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        void ToggleService()
        {
            string state = ServiceControl.State();
            if (state == "Not installed")
            {
                MessageBox.Show(this, "The Bridge service is not installed. Re-run the installer.", "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            bool stopping = state == "Running";
            SetBusy(stopping ? "Stopping service..." : "Starting service...");
            ThreadPool.QueueUserWorkItem(delegate
            {
                string error = null;
                try { if (stopping) ServiceControl.Stop(); else ServiceControl.Start(); }
                catch (Exception ex) { error = ex.Message; }
                try
                {
                    BeginInvoke(new MethodInvoker(delegate
                    {
                        SetBusy("");
                        if (error != null) MessageBox.Show(this, error, "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                        RunChecks(null);
                    }));
                }
                catch (Exception) { }
            });
        }

        void TestNow()
        {
            BridgeSettings s;
            if (!ReadFields(out s)) return;
            RunChecks(s);
        }

        // ---------- status checks ----------
        void PaintRow(Label dot, Label text, Color c, string msg)
        {
            dot.ForeColor = c;
            text.Text = msg;
        }

        // overrideSettings == null -> use what is saved on disk.
        void RunChecks(BridgeSettings overrideSettings)
        {
            if (Interlocked.CompareExchange(ref checking, 1, 0) != 0) return;
            BridgeSettings s = overrideSettings;
            string loadError = null;
            if (s == null)
            {
                try { s = ConfigStore.Load(ConfigStore.SettingsPath); }
                catch (Exception ex) { loadError = ex.Message; s = new BridgeSettings(); }
            }
            BridgeSettings cfg = s;
            ThreadPool.QueueUserWorkItem(delegate
            {
                string svc = ServiceControl.State();
                string issue = BridgeLog.LatestIssue();
                ProbeResult tally = loadError != null ? new ProbeResult(false, "Settings unreadable: " + loadError)
                                                      : Probe.CheckTally(cfg.TallyHost, cfg.TallyPort);
                ProbeResult cloud = loadError != null ? new ProbeResult(false, "Settings unreadable")
                                                      : Probe.CheckApi(cfg.CloudBaseUrl);
                ProbeResult web = loadError != null ? new ProbeResult(false, "Settings unreadable")
                                                    : Probe.CheckCloud(cfg.WebsiteUrl);
                try
                {
                    BeginInvoke(new MethodInvoker(delegate
                    {
                        ApplyResults(svc, tally, cloud, web, issue);
                        Interlocked.Exchange(ref checking, 0);
                    }));
                }
                catch (Exception) { Interlocked.Exchange(ref checking, 0); }
            });
        }

        void ApplyResults(string svc, ProbeResult tally, ProbeResult cloud, ProbeResult web, string issue)
        {
            bool svcOk = svc == "Running";
            PaintRow(svcDot, svcText, svcOk ? Green : (svc == "Not installed" ? Red : Amber),
                  svcOk ? "Running" : (svc == "Not installed" ? "Not installed" : svc));
            PaintRow(tallyDot, tallyText, tally.Ok ? Green : Red, tally.Ok ? "Connected - " + tally.Message : "Not connected - " + tally.Message);
            PaintRow(cloudDot, cloudText, cloud.Ok ? Green : Red, cloud.Ok ? "Connected - " + cloud.Message : "Not connected - " + cloud.Message);
            PaintRow(webDot, webText, web.Ok ? Green : Red, web.Ok ? "Connected - " + web.Message : "Not connected - " + web.Message);
            bool linkOk = svcOk && issue == null;
            PaintRow(linkDot, linkText, !svcOk ? Amber : (issue == null ? Green : Red),
                     !svcOk ? "Service is not running" : (issue == null ? "No problems reported by the bridge" : "Not connected - " + issue));
            btnToggle.Text = svc == "Running" ? "Stop service" : "Start service";

            int good = (svcOk ? 1 : 0) + (tally.Ok ? 1 : 0) + (cloud.Ok ? 1 : 0) + (web.Ok ? 1 : 0) + (linkOk ? 1 : 0);
            tray.Icon = good == 5 ? iconGreen : (good == 0 ? iconRed : iconAmber);
            string tip = "Bridge: " + (svcOk ? "running" : "stopped") + " | Tally: " + (tally.Ok ? "connected" : "NOT connected");
            if (tip.Length > 63) tip = tip.Substring(0, 63);
            tray.Text = tip;
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                if (tray != null) tray.Dispose();
                if (timer != null) timer.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}
