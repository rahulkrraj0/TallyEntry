using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Xml.Linq;

namespace TallyEntry.Bridge.MockTally;

public enum Fault { None, DropBeforeProcessing, DropAfterProcessing, Http500AfterProcessing, SlowAfterProcessing, MalformedAfterProcessing }

/// <summary>Lines of a mock voucher. Amount is signed like Tally exports it (debit negative). LegacyNames emits LEDGERENTRIES.LIST / INVENTORYENTRIES.LIST.</summary>
public sealed record MockVoucherExtra(string Party = "", string Narration = "", bool Optional = false, bool LegacyNames = false,
    List<(string Ledger, decimal Amount)>? Entries = null,
    List<(string Item, string Godown, string Qty, string Rate, decimal Amount, bool Inward)>? Stock = null);

public sealed record MockVoucher(string Guid, string MasterId, string Type, string Number, string Date, bool Cancelled, decimal Total, string Reference = "", string RemoteId = "");

/// <summary>Stand-in for a Tally HTTP endpoint. Models Tally's behaviour as described in the blueprint; real Tally fixtures are still required.</summary>
public sealed class MockTallyServer : IDisposable
{
    private static readonly string[] Groups = ["Sundry Debtors", "Sundry Creditors", "Sales Accounts", "Purchase Accounts", "Duties & Taxes", "Cash-in-Hand", "Bank Accounts"];
    private readonly object _lock = new();
    private HttpListener? _listener;
    private readonly Queue<Fault> _faults = new();
    private int _master = 100;

    public int Port { get; }
    public string Product { get; set; }
    public int SlowMs { get; set; } = 3000;
    public Func<string, string?>? ReadResponseOverride { get; set; }
    /// <summary>Emit collection fields as child elements instead of attributes.</summary>
    public bool ChildElementShape { get; set; }
    /// <summary>Answer imports with a bare RESPONSE root carrying the counts instead of ENVELOPE/IMPORTRESULT.</summary>
    public bool ImportAsResponseRoot { get; set; }
    /// <summary>Do not report PRODUCT in reply headers (some Tally builds do not).</summary>
    public bool OmitProduct { get; set; }
    /// <summary>null = UTF-8. "utf-16" = UTF-16LE with BOM, "utf-16-nobom" = UTF-16LE without BOM.</summary>
    public string? ResponseEncoding { get; set; }
    /// <summary>Simulates Tally returning ALTERED for a bank-ledger create that is visible on readback.</summary>
    public bool ReportBankLedgerCreateAsAltered { get; set; }
    /// <summary>Simulates Tally persisting a stock master but returning zero create counts.</summary>
    public bool SuppressStockMasterCreateCounts { get; set; }
    /// <summary>The raw XML of the last import request received (to assert what we actually send).</summary>
    public string? LastImportBody { get; private set; }
    public string? LastExportBody { get; private set; }
    public Dictionary<string, string> Companies { get; } = new();                        // guid -> name
    public Dictionary<string, Dictionary<string, string>> Ledgers { get; } = new();       // company -> name -> parent
    public Dictionary<string, Dictionary<string, decimal>> LedgerOpeningBalances { get; } = new();
    public Dictionary<string, List<MockVoucher>> Vouchers { get; } = new();               // company -> vouchers
    /// <summary>company -> response element (GROUP, STOCKITEM ...) -> rows of upper-cased Tally field -> value. Ledgers come from Ledgers.</summary>
    public Dictionary<string, Dictionary<string, List<Dictionary<string, string>>>> Masters { get; } = new();
    public Dictionary<string, Dictionary<string, decimal>> LedgerClosingBalances { get; } = new();
    public Dictionary<string, MockVoucherExtra> VoucherExtras { get; } = new();          // voucher guid -> lines
    public int TotalRequests { get; private set; }
    public int ImportRequests { get; private set; }

    public MockTallyServer(string product = "TallyPrime 6.0", int port = 0)
    {
        Product = product;
        if (port == 0) { var t = new TcpListener(IPAddress.Loopback, 0); t.Start(); port = ((IPEndPoint)t.LocalEndpoint).Port; t.Stop(); }
        Port = port;
    }

    public void AddCompany(string guid, string name, params (string Ledger, string Parent)[] ledgers)
    {
        Companies[guid] = name; Vouchers[name] = new(); Ledgers[name] = ledgers.ToDictionary(l => l.Ledger, l => l.Parent);
        LedgerOpeningBalances[name] = ledgers.ToDictionary(l => l.Ledger, _ => 0m);
    }
    public void SeedMaster(string company, string element, params (string Field, string Value)[] fields)
    {
        lock (_lock)
        {
            if (!Masters.TryGetValue(company, out var byEl)) Masters[company] = byEl = new();
            if (!byEl.TryGetValue(element, out var rows)) byEl[element] = rows = new();
            rows.Add(fields.ToDictionary(f => f.Field.ToUpperInvariant(), f => f.Value));
        }
    }
    public string SeedVoucherWithLines(string company, string type, string number, string date, MockVoucherExtra extra, string reference = "", bool cancelled = false, string remoteId = "")
    {
        lock (_lock)
        {
            var guid = Guid.NewGuid().ToString();
            var total = (extra.Entries ?? new()).Where(e => e.Amount < 0).Sum(e => -e.Amount);
            Vouchers[company].Add(new(guid, (++_master).ToString(), type, number, date, cancelled, total, reference, remoteId));
            VoucherExtras[guid] = extra;
            return guid;
        }
    }
    public void QueueFault(Fault f) { lock (_lock) _faults.Enqueue(f); }
    public void SeedVoucher(string company, string type, string number, decimal total = 100m, string reference = "")
    { lock (_lock) Vouchers[company].Add(new(Guid.NewGuid().ToString(), (++_master).ToString(), type, number, "20261117", false, total, reference)); }
    public int VoucherCount(string company) { lock (_lock) return Vouchers[company].Count; }

    public MockTallyServer Start()
    {
        _listener = new HttpListener(); _listener.Prefixes.Add($"http://127.0.0.1:{Port}/"); _listener.Start();
        _ = Task.Run(async () =>
        {
            while (_listener is { IsListening: true })
            {
                HttpListenerContext ctx;
                try { ctx = await _listener.GetContextAsync(); } catch { break; }
                _ = Task.Run(() => HandleSafe(ctx));
            }
        });
        return this;
    }
    public void Stop() { try { _listener?.Stop(); _listener?.Close(); } catch { } _listener = null; }
    public void Dispose() => Stop();

    private async Task HandleSafe(HttpListenerContext ctx) { try { await Handle(ctx); } catch { try { ctx.Response.Abort(); } catch { } } }

    private async Task Handle(HttpListenerContext ctx)
    {
        byte[] raw; using (var ms = new MemoryStream()) { await ctx.Request.InputStream.CopyToAsync(ms); raw = ms.ToArray(); }
        var body = DecodeRequest(raw);
        XDocument doc; try { doc = XDocument.Parse(body); } catch { await Reply(ctx, "<RESPONSE>Invalid XML</RESPONSE>"); return; }
        var h = doc.Root!.Element("HEADER");
        var request = h?.Element("TALLYREQUEST")?.Value; var id = h?.Element("ID")?.Value ?? "";
        var company = doc.Descendants("SVCURRENTCOMPANY").FirstOrDefault()?.Value;
        var isImport = request is "Import" or "Import Data";
        if (isImport) LastImportBody = body;
        else LastExportBody = body;
        Fault fault = Fault.None;
        lock (_lock) { TotalRequests++; if (isImport) { ImportRequests++; if (_faults.Count > 0) fault = _faults.Dequeue(); } }

        if (fault == Fault.DropBeforeProcessing) { ctx.Response.Abort(); return; }
        string response;
        if (!isImport && ReadResponseOverride?.Invoke(id) is { } over) { await Reply(ctx, over); return; }
        response = isImport ? ProcessImport(doc, id, company) : ProcessExport(doc, id, company);

        switch (fault)
        {
            case Fault.DropAfterProcessing: ctx.Response.Abort(); return;           // Tally created it, but the answer never arrives
            case Fault.Http500AfterProcessing: ctx.Response.StatusCode = 500; ctx.Response.Close(); return;
            case Fault.MalformedAfterProcessing: response = "<ENVELOPE><BODY><DATA"; break;
            case Fault.SlowAfterProcessing: await Task.Delay(SlowMs); break;
        }
        await Reply(ctx, response);
    }

    private static string DecodeRequest(byte[] b)
    {
        if (b.Length >= 2 && b[0] == 0xFF && b[1] == 0xFE) return Encoding.Unicode.GetString(b, 2, b.Length - 2);
        if (b.Length >= 3 && b[0] == 0xEF && b[1] == 0xBB && b[2] == 0xBF) return Encoding.UTF8.GetString(b, 3, b.Length - 3);
        return Encoding.UTF8.GetString(b);
    }

    private async Task Reply(HttpListenerContext ctx, string xml)
    {
        byte[] bytes = ResponseEncoding switch
        {
            "utf-16" => Encoding.Unicode.GetPreamble().Concat(Encoding.Unicode.GetBytes(xml)).ToArray(),
            "utf-16-nobom" => Encoding.Unicode.GetBytes(xml),
            _ => Encoding.UTF8.GetBytes(xml)
        };
        ctx.Response.ContentType = ResponseEncoding != null ? "text/xml;charset=utf-16" : "text/xml"; ctx.Response.ContentLength64 = bytes.Length;
        await ctx.Response.OutputStream.WriteAsync(bytes); ctx.Response.Close();
    }

    private string Env(string inner, bool ok = true) =>
        $"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>{(ok ? 1 : 0)}</STATUS>{(OmitProduct ? "" : $"<PRODUCT>{Product}</PRODUCT>")}</HEADER><BODY><DATA>{inner}</DATA></BODY></ENVELOPE>";

    private string ProcessExport(XDocument doc, string id, string? company)
    {
        lock (_lock)
        {
            if (id is "List of Companies" or "TECompanyList")
                return Env("<COLLECTION>" + string.Concat(Companies.Select(c => ChildElementShape
                    ? $"<COMPANY NAME=\"{System.Security.SecurityElement.Escape(c.Value)}\"><GUID>{c.Key}</GUID></COMPANY>"
                    : $"<COMPANY GUID=\"{c.Key}\" NAME=\"{System.Security.SecurityElement.Escape(c.Value)}\"/>")) + "</COLLECTION>");
            if (company == null || !Companies.ContainsValue(company)) return $"<RESPONSE>Company '{company}' is not loaded</RESPONSE>";
            if (id is "All Ledgers" or "TELedgerList")
                return Env("<COLLECTION>" + string.Concat(Ledgers[company].Select(l => ChildElementShape
                    ? $"<LEDGER NAME=\"{System.Security.SecurityElement.Escape(l.Key)}\"><PARENT>{System.Security.SecurityElement.Escape(l.Value)}</PARENT><OPENINGBALANCE>{LedgerOpeningBalances[company][l.Key].ToString(CultureInfo.InvariantCulture)}</OPENINGBALANCE></LEDGER>"
                    : $"<LEDGER NAME=\"{System.Security.SecurityElement.Escape(l.Key)}\" PARENT=\"{System.Security.SecurityElement.Escape(l.Value)}\" OPENINGBALANCE=\"{LedgerOpeningBalances[company][l.Key].ToString(CultureInfo.InvariantCulture)}\"/>")) + "</COLLECTION>");
            if (id == "TELedgerGroups")
                return Env("<COLLECTION>" + string.Concat(Groups.Select(g => ChildElementShape
                    ? $"<GROUP><NAME>{System.Security.SecurityElement.Escape(g)}</NAME></GROUP>"
                    : $"<GROUP NAME=\"{System.Security.SecurityElement.Escape(g)}\"/>")) + "</COLLECTION>");
            if (id == "TEVoucherLookup")
            {
                string? V(string n) => doc.Descendants(n).FirstOrDefault()?.Value;
                // Like real Tally: only the date range is honoured; identity filtering is the caller's job.
                var q = Vouchers[company].Where(v => (V("SVFROMDATE") == null || string.CompareOrdinal(v.Date, V("SVFROMDATE")) >= 0)
                                                  && (V("SVTODATE") == null || string.CompareOrdinal(v.Date, V("SVTODATE")) <= 0));
                string E(string x) => System.Security.SecurityElement.Escape(x);
                return Env("<COLLECTION>" + string.Concat(q.Select(v => ChildElementShape
                    ? $"<VOUCHER><GUID>{v.Guid}</GUID><MASTERID>{v.MasterId}</MASTERID><REMOTEID>{E(v.RemoteId)}</REMOTEID><VCHKEY>{v.MasterId}</VCHKEY><VOUCHERTYPENAME>{v.Type}</VOUCHERTYPENAME><VOUCHERNUMBER>{E(v.Number)}</VOUCHERNUMBER><DATE>{v.Date}</DATE><REFERENCE>{E(v.Reference)}</REFERENCE><ISCANCELLED>{(v.Cancelled ? "Yes" : "No")}</ISCANCELLED></VOUCHER>"
                    : $"<VOUCHER GUID=\"{v.Guid}\" MASTERID=\"{v.MasterId}\" REMOTEID=\"{E(v.RemoteId)}\" VCHKEY=\"{v.MasterId}\" VCHTYPE=\"{v.Type}\" NUMBER=\"{E(v.Number)}\" DATE=\"{v.Date}\" REFERENCE=\"{E(v.Reference)}\" CANCELLED=\"{(v.Cancelled ? "Yes" : "No")}\"/>")) + "</COLLECTION>");
            }
            if (id.StartsWith("TEMasters")) return MastersResponse(doc, company, id["TEMasters".Length..]);
            if (id == "TEVoucherDetails") return VoucherDetailsResponse(doc, company);
            return "<RESPONSE>Unknown Request, cannot be processed</RESPONSE>";
        }
    }

    private static string Esc(string x) => System.Security.SecurityElement.Escape(x);
    private static readonly Dictionary<string, string> GroupParents = new()
    {
        ["Sundry Debtors"] = "Current Assets", ["Sundry Creditors"] = "Current Liabilities", ["Duties & Taxes"] = "Current Liabilities",
        ["Cash-in-Hand"] = "Current Assets", ["Bank Accounts"] = "Current Assets", ["Sales Accounts"] = "", ["Purchase Accounts"] = ""
    };

    private string MastersResponse(XDocument doc, string company, string element)
    {
        var fields = (doc.Descendants("FETCH").FirstOrDefault()?.Value ?? "").Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries);
        var rows = new List<Dictionary<string, string>>();
        if (element == "LEDGER")
            foreach (var l in Ledgers[company])
            {
                var opening = LedgerOpeningBalances[company].GetValueOrDefault(l.Key);
                var closing = LedgerClosingBalances.TryGetValue(company, out var cb) && cb.TryGetValue(l.Key, out var c) ? c : opening;
                rows.Add(new() { ["NAME"] = l.Key, ["PARENT"] = l.Value, ["OPENINGBALANCE"] = opening.ToString(CultureInfo.InvariantCulture), ["CLOSINGBALANCE"] = closing.ToString(CultureInfo.InvariantCulture) });
            }
        else if (Masters.TryGetValue(company, out var byEl) && byEl.TryGetValue(element, out var seeded)) rows.AddRange(seeded);
        else if (element == "GROUP")
            rows.AddRange(Groups.Select(g => new Dictionary<string, string> { ["NAME"] = g, ["PARENT"] = GroupParents.GetValueOrDefault(g, "") }));
        var sb = new StringBuilder("<COLLECTION>");
        foreach (var r in rows)
        {
            string V(string f) => r.TryGetValue(f, out var v) ? v : "";
            sb.Append(ChildElementShape
                ? $"<{element}>" + string.Concat(fields.Select(f => $"<{f}>{Esc(V(f))}</{f}>")) + $"</{element}>"
                : $"<{element} " + string.Join(" ", fields.Select(f => $"{f}=\"{Esc(V(f))}\"")) + "/>");
        }
        return Env(sb.Append("</COLLECTION>").ToString());
    }

    private string VoucherDetailsResponse(XDocument doc, string company)
    {
        string? V(string n) => doc.Descendants(n).FirstOrDefault()?.Value;
        var q = Vouchers[company].Where(v => (V("SVFROMDATE") == null || string.CompareOrdinal(v.Date, V("SVFROMDATE")) >= 0)
                                          && (V("SVTODATE") == null || string.CompareOrdinal(v.Date, V("SVTODATE")) <= 0));
        var wantsLines = (doc.Descendants("FETCH").FirstOrDefault()?.Value ?? "").Contains("LEDGERENTRIES", StringComparison.Ordinal);
        var sb = new StringBuilder("<COLLECTION>");
        foreach (var v in q)
        {
            VoucherExtras.TryGetValue(v.Guid, out var x); x ??= new();
            sb.Append($"<VOUCHER><GUID>{v.Guid}</GUID><MASTERID>{v.MasterId}</MASTERID><REMOTEID>{Esc(v.RemoteId)}</REMOTEID><VOUCHERTYPENAME>{Esc(v.Type)}</VOUCHERTYPENAME><VOUCHERNUMBER>{Esc(v.Number)}</VOUCHERNUMBER>" +
                      $"<DATE>{v.Date}</DATE><REFERENCE>{Esc(v.Reference)}</REFERENCE><PARTYLEDGERNAME>{Esc(x.Party)}</PARTYLEDGERNAME><NARRATION>{Esc(x.Narration)}</NARRATION>" +
                      $"<ISCANCELLED>{(v.Cancelled ? "Yes" : "No")}</ISCANCELLED><ISOPTIONAL>{(x.Optional ? "Yes" : "No")}</ISOPTIONAL><AMOUNT>{v.Total.ToString("0.00", CultureInfo.InvariantCulture)}</AMOUNT>");
            if (wantsLines)
            {
                var le = x.LegacyNames ? "LEDGERENTRIES.LIST" : "ALLLEDGERENTRIES.LIST";
                var ie = x.LegacyNames ? "INVENTORYENTRIES.LIST" : "ALLINVENTORYENTRIES.LIST";
                foreach (var e in x.Entries ?? new())
                    sb.Append($"<{le}><LEDGERNAME>{Esc(e.Ledger)}</LEDGERNAME><ISDEEMEDPOSITIVE>{(e.Amount < 0 ? "Yes" : "No")}</ISDEEMEDPOSITIVE><AMOUNT>{e.Amount.ToString("0.00", CultureInfo.InvariantCulture)}</AMOUNT></{le}>");
                foreach (var s in x.Stock ?? new())
                    sb.Append($"<{ie}><STOCKITEMNAME>{Esc(s.Item)}</STOCKITEMNAME><ISDEEMEDPOSITIVE>{(s.Inward ? "Yes" : "No")}</ISDEEMEDPOSITIVE><BILLEDQTY>{s.Qty}</BILLEDQTY><RATE>{s.Rate}</RATE>" +
                              $"<AMOUNT>{s.Amount.ToString("0.00", CultureInfo.InvariantCulture)}</AMOUNT><BATCHALLOCATIONS.LIST><GODOWNNAME>{Esc(s.Godown)}</GODOWNNAME></BATCHALLOCATIONS.LIST></{ie}>");
            }
            sb.Append("</VOUCHER>");
        }
        return Env(sb.Append("</COLLECTION>").ToString());
    }

    private string ProcessImport(XDocument doc, string id, string? company)
    {
        lock (_lock)
        {
            if (company == null && Companies.Count == 1) company = Companies.Values.Single();
            if (company == null || !Companies.ContainsValue(company)) return $"<RESPONSE>Company '{company}' is not loaded</RESPONSE>";
            int created = 0, altered = 0, deleted = 0, cancelled = 0; string? last = null; var errs = new List<string>();
            foreach (var l in doc.Descendants("LEDGER"))
            {
                var action = (string?)l.Attribute("ACTION") ?? "Create";
                var sourceName = (string?)l.Attribute("NAME") ?? l.Element("NAME")?.Value ?? "";
                var name = l.Element("NAME")?.Value ?? sourceName;
                var parent = l.Element("PARENT")?.Value;
                var hasOpening = decimal.TryParse(l.Element("OPENINGBALANCE")?.Value, NumberStyles.Number, CultureInfo.InvariantCulture, out var opening);
                if (action == "Delete")
                {
                    if (!Ledgers[company].Remove(sourceName)) errs.Add($"Ledger '{sourceName}' does not exist");
                    else { LedgerOpeningBalances[company].Remove(sourceName); deleted++; }
                }
                else if (action == "Alter")
                {
                    if (!Ledgers[company].TryGetValue(sourceName, out var oldParent)) errs.Add($"Ledger '{sourceName}' does not exist");
                    else if (name != sourceName && Ledgers[company].ContainsKey(name)) errs.Add($"Ledger '{name}' already exists");
                    else if (parent != null && !Groups.Contains(parent) && !Ledgers[company].ContainsValue(parent)) errs.Add($"Group '{parent}' does not exist");
                    else
                    {
                        Ledgers[company].Remove(sourceName);
                        Ledgers[company][name] = parent ?? oldParent;
                        var oldOpening = LedgerOpeningBalances[company].GetValueOrDefault(sourceName);
                        LedgerOpeningBalances[company].Remove(sourceName);
                        LedgerOpeningBalances[company][name] = hasOpening ? opening : oldOpening;
                        altered++;
                    }
                }
                else if (Ledgers[company].ContainsKey(name)) errs.Add($"Ledger '{name}' already exists");
                else if (parent == null || (!Groups.Contains(parent) && !Ledgers[company].ContainsValue(parent))) errs.Add($"Group '{parent}' does not exist");
                else
                {
                    Ledgers[company][name] = parent;
                    LedgerOpeningBalances[company][name] = hasOpening ? opening : 0m;
                    if (ReportBankLedgerCreateAsAltered && l.Element("BANKDETAILS.LIST") != null) altered++;
                    else created++;
                }
            }
            foreach (var master in doc.Descendants().Where(e => e.Name.LocalName is "STOCKGROUP" or "STOCKCATEGORY" or "STOCKITEM" or "GODOWN"))
            {
                var element = master.Name.LocalName;
                var action = (string?)master.Attribute("ACTION") ?? (string?)master.Attribute("Action") ?? "Create";
                var name = master.Element("NAME")?.Value ?? (string?)master.Attribute("NAME") ?? "";
                var parent = master.Element("PARENT")?.Value ?? "";
                var baseUnits = master.Element("BASEUNITS")?.Value ?? "";
                var rows = Masters.GetValueOrDefault(company)?.GetValueOrDefault(element);
                var existing = rows?.FirstOrDefault(row => string.Equals(row.GetValueOrDefault("NAME"), name, StringComparison.OrdinalIgnoreCase));
                if (action == "Create" && existing != null)
                {
                    altered++;
                    continue;
                }
                if (action != "Create" || string.IsNullOrWhiteSpace(name))
                {
                    errs.Add($"Invalid {element} import");
                    continue;
                }
                var row = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
                {
                    ["NAME"] = name,
                    ["PARENT"] = parent,
                    ["BASEUNITS"] = baseUnits,
                };
                if (!Masters.TryGetValue(company, out var byElement)) Masters[company] = byElement = new();
                if (!byElement.TryGetValue(element, out rows)) byElement[element] = rows = new();
                rows.Add(row);
                if (!SuppressStockMasterCreateCounts) created++;
            }
            foreach (var v in doc.Descendants("VOUCHER"))
            {
                var action = (string?)v.Attribute("ACTION"); var type = (string?)v.Attribute("VCHTYPE") ?? "";
                if (action == "Cancel")
                {
                    var g = v.Element("GUID")?.Value; var idx = Vouchers[company].FindIndex(x => x.Guid == g && x.Type == type);
                    if (idx < 0) errs.Add("Voucher to cancel not found"); else { Vouchers[company][idx] = Vouchers[company][idx] with { Cancelled = true }; cancelled++; }
                    continue;
                }
                var givenNumber = v.Element("VOUCHERNUMBER")?.Value; var reference = v.Element("REFERENCE")?.Value ?? "";
                var number = givenNumber ?? (Vouchers[company].Count(x => x.Type == type) + 1).ToString();   // auto-numbering when no number is sent
                var entries = v.Elements().Where(e => e.Name.LocalName is "ALLLEDGERENTRIES.LIST" or "LEDGERENTRIES.LIST").ToList();
                var accountingEntries = v.Descendants("ACCOUNTINGALLOCATIONS.LIST").ToList();
                var allEntries = entries.Concat(accountingEntries).ToList();
                var missing = allEntries.Select(e => e.Element("LEDGERNAME")?.Value ?? "").FirstOrDefault(n => !Ledgers[company].ContainsKey(n));
                decimal sum = allEntries.Sum(e => decimal.Parse(e.Element("AMOUNT")!.Value, CultureInfo.InvariantCulture));
                if (missing != null) errs.Add($"Ledger '{missing}' does not exist");
                else if (sum != 0m) errs.Add("Voucher totals do not match");
                else if (action == "Alter")
                {
                    var tagName = (string?)v.Attribute("TAGNAME");
                    var tagValue = (string?)v.Attribute("TAGVALUE");
                    var origDate = (string?)v.Attribute("DATE");
                    var idx = string.Equals(tagName, "MASTERID", StringComparison.OrdinalIgnoreCase) && !string.IsNullOrWhiteSpace(tagValue)
                        ? Vouchers[company].FindIndex(x => x.MasterId == tagValue && x.Type == type && (string.IsNullOrWhiteSpace(origDate) || x.Date == origDate))
                        : -1;
                    if (idx < 0) errs.Add("Voucher to alter not found by MASTERID and DATE");
                    else
                    {
                        var current = Vouchers[company][idx];
                        var newType = v.Element("VOUCHERTYPENAME")?.Value ?? current.Type;
                        var amount = allEntries.Where(e => decimal.Parse(e.Element("AMOUNT")!.Value, CultureInfo.InvariantCulture) < 0)
                            .Sum(e => -decimal.Parse(e.Element("AMOUNT")!.Value, CultureInfo.InvariantCulture));
                        Vouchers[company][idx] = current with {
                            Type = newType,
                            Date = v.Element("DATE")?.Value ?? current.Date,
                            Reference = reference,
                            Total = amount
                        };
                        VoucherExtras[current.Guid] = new(v.Element("PARTYLEDGERNAME")?.Value ?? "", v.Element("NARRATION")?.Value ?? "",
                            false, false, allEntries.Select(e => (e.Element("LEDGERNAME")!.Value,
                                decimal.Parse(e.Element("AMOUNT")!.Value, CultureInfo.InvariantCulture))).ToList());
                        altered++;
                    }
                }
                else if (givenNumber != null && Vouchers[company].Any(x => x.Type == type && x.Number == number && !x.Cancelled)) errs.Add($"Voucher number '{number}' already exists");
                else
                {
                    var mid = (++_master).ToString();
                    var newGuid = Guid.NewGuid().ToString();
                    Vouchers[company].Add(new(newGuid, mid, type, number, v.Element("DATE")?.Value ?? "", false,
                        allEntries.Where(e => decimal.Parse(e.Element("AMOUNT")!.Value, CultureInfo.InvariantCulture) > 0)
                            .Sum(e => decimal.Parse(e.Element("AMOUNT")!.Value, CultureInfo.InvariantCulture)),
                        reference, (string?)v.Attribute("REMOTEID") ?? ""));
                    VoucherExtras[newGuid] = new(v.Element("PARTYLEDGERNAME")?.Value ?? "", v.Element("NARRATION")?.Value ?? "", false, false,
                    allEntries.Select(e => (e.Element("LEDGERNAME")!.Value, decimal.Parse(e.Element("AMOUNT")!.Value, CultureInfo.InvariantCulture))).ToList());
                    created++; last = mid;
                }
            }
            var lineErr = string.Concat(errs.Select(e => $"<LINEERROR>{System.Security.SecurityElement.Escape(e)}</LINEERROR>"));
            // Like Tally: HTTP 200 + body with counts. Errors live inside the body.
            if (ImportAsResponseRoot)
                return $"<RESPONSE><CREATED>{created}</CREATED><ALTERED>{altered}</ALTERED><DELETED>{deleted}</DELETED><CANCELLED>{cancelled}</CANCELLED>{(last != null ? $"<LASTVCHID>{last}</LASTVCHID>" : "")}<ERRORS>{errs.Count}</ERRORS>{lineErr}</RESPONSE>";
            return Env($"<IMPORTRESULT><CREATED>{created}</CREATED><ALTERED>{altered}</ALTERED><DELETED>{deleted}</DELETED><CANCELLED>{cancelled}</CANCELLED><ERRORS>{errs.Count}</ERRORS>{(last != null ? $"<LASTVCHID>{last}</LASTVCHID>" : "")}</IMPORTRESULT>{lineErr}");
        }
    }
}
