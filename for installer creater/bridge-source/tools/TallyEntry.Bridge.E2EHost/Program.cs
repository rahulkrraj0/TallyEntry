// End-to-end test host (NOT shipped): a mock Tally + the REAL Bridge (agent, job processor, WebSocket transport) configured the way
// the Windows service is. A tiny HTTP endpoint exposes the mock's state so an external test can see what actually landed in "Tally".
//   dotnet run -- --api http://127.0.0.1:8000 --code ABCD-EFGH-JKLM --data /tmp/bridge --guid G1 --name "Demo Co"
using System.Net;
using System.Text;
using System.Text.Json;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using TallyEntry.Bridge.Host;
using TallyEntry.Bridge.MockTally;

string Arg(string n, string d = "") { var i = Array.IndexOf(args, "--" + n); return i >= 0 && i + 1 < args.Length ? args[i + 1] : d; }
var api = Arg("api"); var code = Arg("code"); var data = Arg("data", Path.Combine(Path.GetTempPath(), "bridge-e2e"));
var guid = Arg("guid", "guid-demo"); var name = Arg("name", "Demo Co");

using var tally = new MockTallyServer("TallyPrime 6.0").Start();
tally.AddCompany(guid, name, ("HDFC Bank", "Bank Accounts"), ("Office Rent", "Indirect Expenses"), ("Sales", "Sales Accounts"), ("Suspense", "Suspense A/c"));

var cfg = new Dictionary<string, string?>
{
    ["TallyEntryBridge:CloudBaseUrl"] = api, ["TallyEntryBridge:PairingCode"] = code, ["TallyEntryBridge:DataDir"] = data,
    ["TallyEntryBridge:DeviceName"] = "E2E PC", ["TallyEntryBridge:PollIntervalSeconds"] = "1", ["TallyEntryBridge:HeartbeatIntervalSeconds"] = "5",
    ["TallyEntryBridge:ApprovedEndpoints:0:Host"] = "127.0.0.1", ["TallyEntryBridge:ApprovedEndpoints:0:Port"] = tally.Port.ToString(),
    ["TallyEntryBridge:Companies:0:CompanyGuid"] = guid, ["TallyEntryBridge:Companies:0:CompanyName"] = name,
    ["TallyEntryBridge:Companies:0:Host"] = "127.0.0.1", ["TallyEntryBridge:Companies:0:Port"] = tally.Port.ToString(),
};
var builder = Host.CreateApplicationBuilder(args);
builder.Configuration.AddInMemoryCollection(cfg);
builder.Logging.SetMinimumLevel(LogLevel.Information);
builder.Services.AddTallyEntryBridge(builder.Configuration, "e2e");
builder.Services.AddTallyEntryCloudTransport(builder.Configuration, "e2e");
var host = builder.Build();

// State + fault-injection endpoint for the external test.
var listener = new HttpListener();
var statePort = new Random().Next(20000, 40000);
listener.Prefixes.Add($"http://127.0.0.1:{statePort}/");
listener.Start();
_ = Task.Run(async () =>
{
    while (listener.IsListening)
    {
        HttpListenerContext c; try { c = await listener.GetContextAsync(); } catch { return; }
        var path = c.Request.Url!.AbsolutePath;
        if (path.StartsWith("/fault/") && Enum.TryParse<Fault>(path[7..], out var f)) tally.QueueFault(f);
        var state = new
        {
            import_requests = tally.ImportRequests,
            ledgers = tally.Ledgers.TryGetValue(name, out var l) ? l : new(),
            vouchers = tally.Vouchers.TryGetValue(name, out var v) ? v : new List<MockVoucher>(),
        };
        var bytes = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(state));
        c.Response.ContentType = "application/json"; c.Response.OutputStream.Write(bytes); c.Response.Close();
    }
});
Console.WriteLine($"E2E_READY state_port={statePort} tally_port={tally.Port}");
Console.Out.Flush();
await host.RunAsync();
