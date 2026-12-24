using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.ServiceProcess;
using System.Text;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using System.Diagnostics;
using System.Security.Cryptography;

namespace TallyEntry.Bridge.Manager
{
    public class BridgeSettings
    {
        public const string DefaultCloudUrl = "https://api.tallyentry.com";
        public const string DefaultHost = "127.0.0.1";
        public const int DefaultPort = 9000;
        public const string DefaultWebsiteUrl = "https://te.zotaro.xyz";

        public string CloudBaseUrl = DefaultCloudUrl;
        public string TallyHost = DefaultHost;
        public int TallyPort = DefaultPort;
        public string DeviceName = Environment.MachineName;
        public string PairingCode = "";
        public string WebsiteUrl = BridgeSettings.DefaultWebsiteUrl;
    }

    public class ProbeResult
    {
        public bool Ok;
        public string Message;
        public ProbeResult(bool ok, string message) { Ok = ok; Message = message; }
    }

    public static class ConfigStore
    {
        public const string ServiceName = "TallyEntryBridge";

        public static string InstallDir
        {
            get { return AppDomain.CurrentDomain.BaseDirectory; }
        }

        const string RegPath = "Software\\TallyEntry\\Bridge";

        public static string GetWebsiteUrl()
        {
            try
            {
                using (RegistryKey bk = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                using (RegistryKey k = bk.OpenSubKey(RegPath))
                {
                    if (k != null)
                    {
                        string v = k.GetValue("WebsiteUrl") as string;
                        if (!string.IsNullOrEmpty(v)) return v;
                    }
                }
            }
            catch (Exception) { }
            return BridgeSettings.DefaultWebsiteUrl;
        }

        public static void SetWebsiteUrl(string url)
        {
            using (RegistryKey bk = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
            using (RegistryKey k = bk.CreateSubKey(RegPath))
            {
                k.SetValue("WebsiteUrl", url);
            }
        }

        public static bool GetAutoUpdate()
        {
            try
            {
                using (RegistryKey bk = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                using (RegistryKey k = bk.OpenSubKey(RegPath))
                {
                    if (k != null)
                    {
                        object v = k.GetValue("AutoUpdate");
                        if (v != null) return Convert.ToInt32(v) != 0;
                    }
                }
            }
            catch (Exception) { }
            return true;
        }

        public static void SetAutoUpdate(bool on)
        {
            using (RegistryKey bk = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
            using (RegistryKey k = bk.CreateSubKey(RegPath))
            {
                k.SetValue("AutoUpdate", on ? 1 : 0, RegistryValueKind.DWord);
            }
        }

        public static string SettingsPath
        {
            get { return Path.Combine(InstallDir, "appsettings.json"); }
        }

        static Dictionary<string, object> ReadRoot(string path)
        {
            if (!File.Exists(path)) return new Dictionary<string, object>();
            string text = File.ReadAllText(path, Encoding.UTF8);
            JavaScriptSerializer js = new JavaScriptSerializer();
            object parsed = js.DeserializeObject(text);
            Dictionary<string, object> root = parsed as Dictionary<string, object>;
            if (root == null) throw new InvalidDataException("appsettings.json is not a JSON object.");
            return root;
        }

        static Dictionary<string, object> Section(Dictionary<string, object> root)
        {
            object o;
            Dictionary<string, object> sec = null;
            if (root.TryGetValue("TallyEntryBridge", out o)) sec = o as Dictionary<string, object>;
            if (sec == null)
            {
                sec = new Dictionary<string, object>();
                root["TallyEntryBridge"] = sec;
            }
            return sec;
        }

        static string Str(Dictionary<string, object> d, string key, string fallback)
        {
            object o;
            if (d.TryGetValue(key, out o) && o != null) return Convert.ToString(o);
            return fallback;
        }

        static Dictionary<string, object> FirstEndpoint(Dictionary<string, object> sec, bool create)
        {
            object o;
            IList list = null;
            if (sec.TryGetValue("ApprovedEndpoints", out o)) list = o as IList;
            if (list != null && list.Count > 0)
            {
                Dictionary<string, object> first = list[0] as Dictionary<string, object>;
                if (first != null) return first;
            }
            if (!create) return null;
            Dictionary<string, object> ep = new Dictionary<string, object>();
            ArrayList nl = new ArrayList();
            nl.Add(ep);
            sec["ApprovedEndpoints"] = nl;
            return ep;
        }

        public static BridgeSettings Load(string path)
        {
            BridgeSettings s = new BridgeSettings();
            Dictionary<string, object> root = ReadRoot(path);
            Dictionary<string, object> sec = Section(root);
            s.CloudBaseUrl = Str(sec, "CloudBaseUrl", s.CloudBaseUrl);
            s.DeviceName = Str(sec, "DeviceName", s.DeviceName);
            s.PairingCode = Str(sec, "PairingCode", "");
            s.WebsiteUrl = GetWebsiteUrl();
            Dictionary<string, object> ep = FirstEndpoint(sec, false);
            if (ep != null)
            {
                s.TallyHost = Str(ep, "Host", s.TallyHost);
                int p;
                if (int.TryParse(Str(ep, "Port", ""), out p)) s.TallyPort = p;
            }
            return s;
        }

        public static void Save(string path, BridgeSettings s)
        {
            Dictionary<string, object> root = ReadRoot(path);
            Dictionary<string, object> sec = Section(root);
            sec["CloudBaseUrl"] = s.CloudBaseUrl;
            sec["PairingCode"] = s.PairingCode ?? "";
            sec["DeviceName"] = s.DeviceName;
            Dictionary<string, object> ep = FirstEndpoint(sec, true);
            ep["Host"] = s.TallyHost;
            ep["Port"] = s.TallyPort;
            if (!ep.ContainsKey("Product")) ep["Product"] = "TallyPrime 7.2";

            StringBuilder sb = new StringBuilder();
            WriteJson(sb, root, 0);
            sb.Append("\r\n");

            try { SetWebsiteUrl(s.WebsiteUrl); } catch (Exception) { }

            string tmp = path + ".tmp";
            File.WriteAllText(tmp, sb.ToString(), new UTF8Encoding(false));
            if (File.Exists(path)) File.Delete(path);
            File.Move(tmp, path);
        }

        static void Indent(StringBuilder sb, int n) { sb.Append(' ', n * 2); }

        static void WriteJson(StringBuilder sb, object v, int level)
        {
            JavaScriptSerializer js = new JavaScriptSerializer();
            Dictionary<string, object> d = v as Dictionary<string, object>;
            if (v == null) { sb.Append("null"); return; }
            if (d != null)
            {
                if (d.Count == 0) { sb.Append("{}"); return; }
                sb.Append("{\r\n");
                int i = 0;
                foreach (KeyValuePair<string, object> kv in d)
                {
                    Indent(sb, level + 1);
                    sb.Append(js.Serialize(kv.Key)).Append(": ");
                    WriteJson(sb, kv.Value, level + 1);
                    if (++i < d.Count) sb.Append(",");
                    sb.Append("\r\n");
                }
                Indent(sb, level);
                sb.Append("}");
                return;
            }
            string str = v as string;
            if (str != null) { sb.Append(js.Serialize(str)); return; }
            if (v is bool) { sb.Append(((bool)v) ? "true" : "false"); return; }
            IList list = v as IList;
            if (list != null)
            {
                if (list.Count == 0) { sb.Append("[]"); return; }
                sb.Append("[\r\n");
                for (int i = 0; i < list.Count; i++)
                {
                    Indent(sb, level + 1);
                    WriteJson(sb, list[i], level + 1);
                    if (i < list.Count - 1) sb.Append(",");
                    sb.Append("\r\n");
                }
                Indent(sb, level);
                sb.Append("]");
                return;
            }
            IFormattable f = v as IFormattable;
            if (f != null) { sb.Append(f.ToString(null, System.Globalization.CultureInfo.InvariantCulture)); return; }
            sb.Append(js.Serialize(v.ToString()));
        }

        // Returns null when valid; otherwise a user-facing error. Normalises the host in place.
        public static string Validate(BridgeSettings s)
        {
            s.CloudBaseUrl = (s.CloudBaseUrl ?? "").Trim().TrimEnd(new char[] { '/' });
            if (!(s.CloudBaseUrl.StartsWith("https://", StringComparison.OrdinalIgnoreCase) ||
                  s.CloudBaseUrl.StartsWith("http://", StringComparison.OrdinalIgnoreCase)))
                return "Cloud API URL must start with https:// (or http://).";
            Uri u;
            if (!Uri.TryCreate(s.CloudBaseUrl, UriKind.Absolute, out u) || string.IsNullOrEmpty(u.Host))
                return "Cloud API URL is not a valid address.";

            s.WebsiteUrl = (s.WebsiteUrl ?? "").Trim().TrimEnd(new char[] { '/' });
            Uri wu;
            if (!(s.WebsiteUrl.StartsWith("https://", StringComparison.OrdinalIgnoreCase) ||
                  s.WebsiteUrl.StartsWith("http://", StringComparison.OrdinalIgnoreCase)) ||
                !Uri.TryCreate(s.WebsiteUrl, UriKind.Absolute, out wu))
                return "Website address must start with https:// (for example https://te.zotaro.xyz).";

            string h = (s.TallyHost ?? "").Trim();
            if (h.StartsWith("http://", StringComparison.OrdinalIgnoreCase)) h = h.Substring(7);
            if (h.StartsWith("https://", StringComparison.OrdinalIgnoreCase)) h = h.Substring(8);
            h = h.TrimEnd(new char[] { '/' });
            if (h.Length == 0 || h.IndexOfAny(new char[] { '/', ' ', '"', '\\' }) >= 0)
                return "Tally host must be a plain host name or IP address (for example 127.0.0.1).";
            s.TallyHost = h;

            if (s.TallyPort < 1 || s.TallyPort > 65535) return "Tally port must be a number from 1 to 65535.";

            s.DeviceName = (s.DeviceName ?? "").Trim();
            if (s.DeviceName.Length == 0) return "Device name cannot be empty.";
            s.PairingCode = (s.PairingCode ?? "").Trim();
            return null;
        }
    }

    public static class Probe
    {
        static Probe()
        {
            try
            {
                // TLS 1.2 (3072) and 1.3 (12288) for older .NET Framework defaults.
                ServicePointManager.SecurityProtocol =
                    ServicePointManager.SecurityProtocol | (SecurityProtocolType)3072 | (SecurityProtocolType)12288;
            }
            catch (Exception)
            {
                try { ServicePointManager.SecurityProtocol = ServicePointManager.SecurityProtocol | (SecurityProtocolType)3072; }
                catch (Exception) { }
            }
        }

        public static ProbeResult CheckTally(string host, int port)
        {
            try
            {
                using (TcpClient c = new TcpClient())
                {
                    IAsyncResult ar = c.BeginConnect(host, port, null, null);
                    if (!ar.AsyncWaitHandle.WaitOne(3000))
                        return new ProbeResult(false, "No response from " + host + ":" + port);
                    c.EndConnect(ar);
                }
            }
            catch (Exception)
            {
                return new ProbeResult(false, "Cannot reach " + host + ":" + port + " (is Tally open?)");
            }

            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create("http://" + host + ":" + port + "/");
                req.Method = "GET";
                req.Timeout = 4000;
                req.ReadWriteTimeout = 4000;
                req.Proxy = null; // never send LAN/localhost Tally traffic through a corporate proxy
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                using (Stream st = resp.GetResponseStream())
                {
                    byte[] buf = new byte[2048];
                    int n = st.Read(buf, 0, buf.Length);
                    string body = n > 0 ? Encoding.UTF8.GetString(buf, 0, n) : "";
                    if (body.IndexOf("tally", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        string t = body.Replace("<RESPONSE>", "").Replace("</RESPONSE>", "").Trim();
                        if (t.Length > 60) t = t.Substring(0, 60);
                        return new ProbeResult(true, t.Length > 0 ? t : "Tally is running");
                    }
                    return new ProbeResult(false, "Port " + port + " is open but it does not look like Tally.");
                }
            }
            catch (WebException)
            {
                return new ProbeResult(false, "Port " + port + " is open but Tally did not answer.");
            }
            catch (Exception)
            {
                return new ProbeResult(false, "Tally did not answer on " + host + ":" + port + ".");
            }
        }

        // Safe, read-only check that the address really is the TallyEntry API: the bridge pairs with
        // POST <base>/api/v1/connectors/pair, so a GET must answer 405/4xx (route exists), not 404 or a web page.
        public static ProbeResult CheckApi(string baseUrl)
        {
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(baseUrl.TrimEnd(new char[] { '/' }) + "/api/v1/connectors/pair");
                req.Method = "GET";
                req.Timeout = 8000;
                req.AllowAutoRedirect = false;
                req.UserAgent = "TallyEntryBridgeManager/" + Updater.CurrentVersion;
                HttpWebResponse resp;
                try { resp = (HttpWebResponse)req.GetResponse(); }
                catch (WebException ex)
                {
                    resp = ex.Response as HttpWebResponse;
                    if (resp == null) return new ProbeResult(false, "Cannot reach the API: " + ex.Status);
                }
                using (resp)
                {
                    int code = (int)resp.StatusCode;
                    string ct = resp.ContentType ?? "";
                    if (code == 404) return new ProbeResult(false, "API not found at this address (HTTP 404). Check the Cloud API URL.");
                    if (code >= 300 && code < 400) return new ProbeResult(false, "Address redirects (HTTP " + code + ") - it is not the API.");
                    if (code >= 500) return new ProbeResult(false, "API error (HTTP " + code + ")");
                    if (ct.IndexOf("text/html", StringComparison.OrdinalIgnoreCase) >= 0 && code == 200)
                        return new ProbeResult(false, "This address serves a web page, not the API. Check the Cloud API URL.");
                    return new ProbeResult(true, "API found (HTTP " + code + ")");
                }
            }
            catch (Exception ex)
            {
                return new ProbeResult(false, "Cannot reach the API: " + ex.Message);
            }
        }

        // Reachable = the website/API answered with any HTTP response.
        public static ProbeResult CheckCloud(string baseUrl)
        {
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(baseUrl);
                req.Method = "GET";
                req.Timeout = 8000;
                req.UserAgent = "TallyEntryBridgeManager/1.0";
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                    return new ProbeResult(true, "Reachable (HTTP " + (int)resp.StatusCode + ")");
            }
            catch (WebException ex)
            {
                HttpWebResponse r = ex.Response as HttpWebResponse;
                if (r != null)
                {
                    int code = (int)r.StatusCode;
                    r.Close();
                    if (code < 500) return new ProbeResult(true, "Reachable (HTTP " + code + ")");
                    return new ProbeResult(false, "Website answered with an error (HTTP " + code + ")");
                }
                return new ProbeResult(false, "Cannot reach the website: " + ex.Status);
            }
            catch (Exception ex)
            {
                return new ProbeResult(false, "Cannot reach the website: " + ex.Message);
            }
        }
    }

    public static class ServiceControl
    {
        public static string State()
        {
            try
            {
                using (ServiceController sc = new ServiceController(ConfigStore.ServiceName))
                {
                    return sc.Status.ToString(); // throws if not installed
                }
            }
            catch (Exception) { return "Not installed"; }
        }

        public static void Start()
        {
            using (ServiceController sc = new ServiceController(ConfigStore.ServiceName))
            {
                if (sc.Status == ServiceControllerStatus.Running) return;
                sc.Start();
                sc.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(30));
            }
        }

        public static void Stop()
        {
            using (ServiceController sc = new ServiceController(ConfigStore.ServiceName))
            {
                if (sc.Status == ServiceControllerStatus.Stopped) return;
                sc.Stop();
                sc.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(30));
            }
        }

        public static void Restart() { Stop(); Start(); }
    }

    public class UpdateInfo
    {
        public string Version, Url, Sha256;
    }

    // Looks for <website>/bridge/version.json:
    //   { "version": "1.0.2", "url": "https://<same host>/bridge/TallyEntryBridge-Setup.exe", "sha256": "<64 hex>" }
    public static class Updater
    {
        public const string CurrentVersion = "1.0.18";

        public static string ManifestUrl(string website)
        {
            return website.TrimEnd(new char[] { '/' }) + "/bridge/version.json";
        }

        public static string UpdateDir
        {
            get
            {
                return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "TallyEntry\\Bridge\\update");
            }
        }

        // Returns null when up to date; throws on a bad/unreachable manifest.
        public static UpdateInfo Check(string website)
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(ManifestUrl(website));
            req.Timeout = 10000;
            req.UserAgent = "TallyEntryBridgeManager/" + CurrentVersion;
            string text;
            string notFound = "No update file found at " + ManifestUrl(website) +
                              " yet. Upload version.json to the website's /bridge/ folder (and make sure it is not behind the login page).";
            try
            {
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                using (StreamReader r = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    text = r.ReadToEnd();
            }
            catch (WebException wex)
            {
                HttpWebResponse hr = wex.Response as HttpWebResponse;
                if (hr != null && (int)hr.StatusCode == 404) throw new InvalidDataException(notFound);
                throw;
            }
            if (text == null || !text.TrimStart().StartsWith("{")) throw new InvalidDataException(notFound);
            Dictionary<string, object> d;
            try { d = new JavaScriptSerializer().DeserializeObject(text) as Dictionary<string, object>; }
            catch (Exception) { throw new InvalidDataException(notFound); }
            if (d == null) throw new InvalidDataException(notFound);
            UpdateInfo u = new UpdateInfo();
            u.Version = d.ContainsKey("version") ? Convert.ToString(d["version"]) : "";
            u.Url = d.ContainsKey("url") ? Convert.ToString(d["url"]) : "";
            u.Sha256 = d.ContainsKey("sha256") ? Convert.ToString(d["sha256"]).Trim().ToLowerInvariant() : "";

            Version latest, current = new Version(CurrentVersion);
            if (!Version.TryParse(u.Version, out latest)) throw new InvalidDataException("Update manifest has no valid version.");
            if (latest <= current) return null;

            Uri site = new Uri(website), dl;
            if (!Uri.TryCreate(u.Url, UriKind.Absolute, out dl) || dl.Scheme != Uri.UriSchemeHttps ||
                !string.Equals(dl.Host, site.Host, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Update download must be an https address on " + site.Host + ".");
            if (u.Sha256.Length != 64) throw new InvalidDataException("Update manifest is missing its SHA-256 checksum.");
            return u;
        }

        // Downloads and verifies the installer; returns its path.
        public static string Download(UpdateInfo u)
        {
            Directory.CreateDirectory(UpdateDir);
            string path = Path.Combine(UpdateDir, "TallyEntryBridge-Setup-" + u.Version + ".exe");
            if (File.Exists(path)) File.Delete(path);
            using (WebClient wc = new WebClient())
            {
                wc.Headers[HttpRequestHeader.UserAgent] = "TallyEntryBridgeManager/" + CurrentVersion;
                wc.DownloadFile(u.Url, path);
            }
            string actual;
            using (FileStream fs = File.OpenRead(path))
            using (SHA256 sha = SHA256.Create())
            {
                byte[] h = sha.ComputeHash(fs);
                StringBuilder sb = new StringBuilder();
                foreach (byte b in h) sb.Append(b.ToString("x2"));
                actual = sb.ToString();
            }
            if (actual != u.Sha256)
            {
                File.Delete(path);
                throw new InvalidDataException("Downloaded update failed its checksum and was discarded.");
            }
            return path;
        }

        // Runs the installer silently; it keeps existing settings, restarts the service and the tray app.
        public static void RunSilent(string path)
        {
            ProcessStartInfo psi = new ProcessStartInfo(path, "/S");
            psi.UseShellExecute = false;
            Process.Start(psi);
        }
    }

    public static class BridgeLog
    {
        // Newest-first service messages from the Windows Application log (last 7 days).
        public static List<string> Recent(int max)
        {
            List<string> res = new List<string>();
            try
            {
                using (EventLog log = new EventLog("Application"))
                {
                    int scanned = 0;
                    DateTime cutoff = DateTime.Now.AddDays(-7);
                    for (int i = log.Entries.Count - 1; i >= 0 && res.Count < max && scanned < 4000; i--, scanned++)
                    {
                        EventLogEntry e = log.Entries[i];
                        if (e.TimeGenerated < cutoff) break;
                        string src = e.Source ?? "";
                        string msg = e.Message ?? "";
                        bool mine = src.IndexOf("TallyEntry", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                    msg.IndexOf("TallyEntry", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                    msg.IndexOf("Pairing", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                    msg.IndexOf("Heartbeat failed", StringComparison.OrdinalIgnoreCase) >= 0;
                        if (!mine) continue;
                        string one = msg.Replace("\r", " ").Replace("\n", " ");
                        if (one.Length > 600) one = one.Substring(0, 600) + "...";
                        res.Add(e.TimeGenerated.ToString("yyyy-MM-dd HH:mm:ss") + "  [" + e.EntryType + "]  " + one);
                    }
                }
            }
            catch (Exception ex)
            {
                res.Add("Could not read the Windows event log: " + ex.Message);
            }
            return res;
        }

        // Short plain-English summary of the newest relevant problem within the last hour, or null.
        public static string LatestIssue()
        {
            try
            {
                using (EventLog log = new EventLog("Application"))
                {
                    int scanned = 0;
                    DateTime cutoff = DateTime.Now.AddHours(-1);
                    for (int i = log.Entries.Count - 1; i >= 0 && scanned < 1500; i--, scanned++)
                    {
                        EventLogEntry e = log.Entries[i];
                        if (e.TimeGenerated < cutoff) break;
                        string m = e.Message ?? "";
                        if (e.EntryType == EventLogEntryType.Information) continue;
                        if (m.IndexOf("PAIRING_CODE_INVALID", StringComparison.Ordinal) >= 0 || m.IndexOf("invalid, expired or already used", StringComparison.OrdinalIgnoreCase) >= 0)
                            return "Connection code is invalid, expired or already used - create a new one on the website.";
                        if (m.IndexOf("PAIRING_RATE_LIMITED", StringComparison.Ordinal) >= 0)
                            return "Too many pairing attempts - wait a few minutes.";
                        if (m.IndexOf("DEVICE_TOKEN_REJECTED", StringComparison.Ordinal) >= 0)
                            return "Website rejected this PC's credentials - create a new connection code.";
                        if (m.IndexOf("NOT_PAIRED", StringComparison.Ordinal) >= 0 || m.IndexOf("not paired", StringComparison.OrdinalIgnoreCase) >= 0)
                            return "Not paired yet - enter a connection code and click Save && connect.";
                        if (m.IndexOf("Pairing could not reach the cloud", StringComparison.OrdinalIgnoreCase) >= 0)
                            return "Could not reach the cloud API to pair - check the Cloud API URL.";
                        if (m.IndexOf("Pairing failed", StringComparison.OrdinalIgnoreCase) >= 0)
                            return "Pairing failed - open 'View bridge log' for details.";
                        if (m.IndexOf("Heartbeat failed", StringComparison.OrdinalIgnoreCase) >= 0)
                            return "Bridge cannot reach the website (heartbeat failed) - open 'View bridge log'.";
                    }
                }
            }
            catch (Exception) { }
            return null;
        }
    }
}
