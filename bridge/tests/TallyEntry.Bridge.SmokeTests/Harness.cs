using System.Net;
using System.Net.Sockets;
using TallyEntry.Bridge.Core;
using TallyEntry.Bridge.MockTally;

static class H
{
    public static int Pass, Fail; public static List<string> Failures = new();
    public static async Task T(string name, Func<Task> body)
    {
        try { await body(); Pass++; Console.WriteLine($"  PASS  {name}"); }
        catch (Exception ex) { Fail++; Failures.Add(name); Console.WriteLine($"  FAIL  {name}\n        -> {ex.GetType().Name}: {ex.Message}"); }
    }
    public static void Is(bool c, string msg) { if (!c) throw new Exception(msg); }
    public static void Eq<T>(T actual, T expected, string what) { if (!EqualityComparer<T>.Default.Equals(actual, expected)) throw new Exception($"{what}: expected '{expected}', got '{actual}'"); }
    public static async Task<TEx> Throws<TEx>(Func<Task> f, string? code = null) where TEx : Exception
    {
        try { await f(); } catch (TEx ex) { if (code != null && ex is BridgeException be && be.Code != code) throw new Exception($"expected code {code} got {be.Code}"); return ex; }
        throw new Exception($"expected {typeof(TEx).Name} but nothing was thrown");
    }
    public static int FreePort() { var t = new TcpListener(IPAddress.Loopback, 0); t.Start(); var p = ((IPEndPoint)t.LocalEndpoint).Port; t.Stop(); return p; }
}

sealed class Env : IDisposable
{
    public static readonly CompanyInfo Co = new("guid-demo", "Demo Co");
    public MockTallyServer Mock; public TallyEndpoint Ep; public TrustPolicy Policy; public TallyHttpClient Http; public AdapterFactory Factory;
    public IJobStore Store; public JobProcessor Proc; public string? StorePath;

    public Env(string product = "TallyPrime 6.0", string? storePath = null, double timeoutSec = 5, int maxBytes = 1 << 20,
               IEnumerable<JobOperation>? ops = null, IEnumerable<TallyEndpoint>? extraApproved = null)
    {
        Mock = new MockTallyServer(product);
        Mock.AddCompany(Co.Guid, Co.Name, ("ABC Traders", "Sundry Debtors"), ("Sales Account", "Sales Accounts"), ("Output GST", "Duties & Taxes"));
        Mock.Start();
        Ep = new TallyEndpoint("127.0.0.1", Mock.Port); StorePath = storePath;
        Policy = new TrustPolicy(new[] { Ep }.Concat(extraApproved ?? []), ops);
        Http = new TallyHttpClient(Policy, TimeSpan.FromSeconds(timeoutSec), maxBytes, TimeSpan.FromSeconds(3));
        Factory = new AdapterFactory(Http);
        Store = new JsonFileJobStore(storePath); Proc = new JobProcessor(Store, Factory, Policy);
    }
    /// <summary>Simulates a connector restart: new store loaded from disk, new processor, recovery run.</summary>
    public void Restart() { Store = new JsonFileJobStore(StorePath); Proc = new JobProcessor(Store, Factory, Policy); Proc.RecoverInterrupted(); }
    public void Dispose() => Mock.Dispose();

    public static VoucherSpec Sales(string reference, decimal dr = 1180m, decimal cr1 = 1000m, decimal cr2 = 180m) =>
        new("Sales", new DateOnly(2026, 11, 17), reference, "Created through TallyEntry",
            [new("ABC Traders", dr, true), new("Sales Account", cr1, false), new("Output GST", cr2, false)]);
    public BridgeJob VJob(string key, string reference, VoucherSpec? spec = null) => new()
    { Id = "job-" + key, IdempotencyKey = key, Operation = JobOperation.CreateVoucher, CompanyGuid = Co.Guid, CompanyName = Co.Name, Endpoint = Ep, Voucher = spec ?? Sales(reference) };
    public BridgeJob LJob(string key, string name, string parent) => new()
    { Id = "job-" + key, IdempotencyKey = key, Operation = JobOperation.CreateLedger, CompanyGuid = Co.Guid, CompanyName = Co.Name, Endpoint = Ep, Ledger = new(name, parent) };
}

sealed class FakeCloud : ICloudTransport
{
    public bool FailReports, FailPoll, RejectNextHeartbeat, RejectNextConnection; public int ConnectCalls; public HashSet<string> Codes = new(); public List<JobEvent> Events = new(); public List<HeartbeatPayload> Beats = new(); public Queue<JobEnvelope> Jobs = new();
    public Task ConnectAsync(CancellationToken ct)
    {
        ConnectCalls++;
        if (RejectNextConnection) { RejectNextConnection = false; throw new BridgeException("DEVICE_TOKEN_REJECTED", "Saved credentials rejected."); }
        return Task.CompletedTask;
    }
    public Task<PairingResult> ExchangePairingCodeAsync(string code, string deviceId, string deviceName, CancellationToken ct)
    { if (!Codes.Remove(code)) throw new BridgeException("PAIRING_CODE_INVALID", "Invalid or used pairing code."); return Task.FromResult(new PairingResult("conn-001", "SECRET-DEVICE-TOKEN-xyz789")); }
    public Task SendHeartbeatAsync(HeartbeatPayload p, CancellationToken ct)
    { if (RejectNextHeartbeat) { RejectNextHeartbeat = false; throw new BridgeException("DEVICE_TOKEN_REJECTED", "Saved credentials rejected."); } Beats.Add(p); return Task.CompletedTask; }
    public Task<IReadOnlyList<JobEnvelope>> PollJobsAsync(CancellationToken ct) { if (FailPoll) throw new IOException("cloud unreachable"); var l = Jobs.ToList(); Jobs.Clear(); return Task.FromResult<IReadOnlyList<JobEnvelope>>(l); }
    public Task ReportAsync(JobEvent e, CancellationToken ct) { if (FailReports) throw new IOException("cloud unreachable"); Events.Add(e); return Task.CompletedTask; }
}

sealed class FakeClock : TimeProvider
{
    private DateTimeOffset _now = new(2026, 11, 17, 9, 0, 0, TimeSpan.Zero);
    public override DateTimeOffset GetUtcNow() => _now;
    public void Advance(TimeSpan t) => _now += t;
}

/// <summary>Adapter whose write "was sent" and then blows up with an unexpected (non-Bridge) exception.</summary>
sealed class ExplodingAdapter : ITallyProtocolAdapter
{
    public string Name => "Exploding";
    public Task<IReadOnlyList<CompanyInfo>> ListCompaniesAsync(TallyEndpoint ep, CancellationToken ct) => throw new NotSupportedException();
    public Task<IReadOnlyList<LedgerInfo>> ListLedgersAsync(TallyEndpoint ep, string company, CancellationToken ct) => throw new NotSupportedException();
    public Task<IReadOnlyList<string>> ListLedgerGroupsAsync(TallyEndpoint ep, string company, CancellationToken ct) => throw new NotSupportedException();
    public Task<ImportResult> CreateLedgerAsync(TallyEndpoint ep, string company, LedgerSpec spec, CancellationToken ct) => throw new NotSupportedException();
    public Task<ImportResult> UpdateLedgerAsync(TallyEndpoint ep, string company, LedgerUpdateSpec spec, CancellationToken ct) => throw new NotSupportedException();
    public Task<ImportResult> DeleteLedgerAsync(TallyEndpoint ep, string company, string name, CancellationToken ct) => throw new NotSupportedException();
    public Task<ImportResult> CreateVoucherAsync(TallyEndpoint ep, string company, VoucherSpec spec, string remoteId, CancellationToken ct) => throw new InvalidOperationException("boom after send");
    public Task<ImportResult> UpdateVoucherAsync(TallyEndpoint ep, string company, string guid, VoucherSpec spec, CancellationToken ct) => throw new NotSupportedException();
    public Task<IReadOnlyList<VoucherInfo>> FindVouchersAsync(TallyEndpoint ep, string company, VoucherQuery q, CancellationToken ct) => throw new NotSupportedException();
    public Task<ImportResult> CancelVoucherAsync(TallyEndpoint ep, string company, string voucherType, string guid, CancellationToken ct) => throw new NotSupportedException();
    public Task<ImportResult> CreateMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct) => throw new NotSupportedException();
    public Task<ImportResult> UpdateMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct) => throw new NotSupportedException();
    public Task<ImportResult> DeleteMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct) => throw new NotSupportedException();
    public Task<IReadOnlyList<IReadOnlyDictionary<string, string>>> ListMastersAsync(TallyEndpoint ep, string company, MasterKindInfo kind, DateOnly? from, DateOnly? to, CancellationToken ct) => throw new NotSupportedException();
    public Task<IReadOnlyList<VoucherDetail>> ListVoucherDetailsAsync(TallyEndpoint ep, string company, VoucherListQuery q, CancellationToken ct) => throw new NotSupportedException();
}
sealed class ExplodingFactory(TallyHttpClient http) : AdapterFactory(http)
{
    public override Task<(ITallyProtocolAdapter Adapter, ConnectionInfo Info)> ResolveAsync(TallyEndpoint ep, CancellationToken ct) =>
        Task.FromResult<(ITallyProtocolAdapter, ConnectionInfo)>((new ExplodingAdapter(),
            new ConnectionInfo(ep, new TallyProductInfo("stub", TallyFamily.Prime, null), new Capabilities(true, false, "stub"), [Env.Co])));
}

sealed class StubHandler(Func<HttpRequestMessage, HttpResponseMessage> f) : HttpMessageHandler
{
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage r, CancellationToken ct) => Task.FromResult(f(r));
}
