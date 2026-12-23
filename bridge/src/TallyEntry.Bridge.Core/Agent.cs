using System.Text.Json.Serialization;

namespace TallyEntry.Bridge.Core;

public sealed record CompanyAssignment(string CompanyGuid, string CompanyName, TallyEndpoint Endpoint);
public sealed record ConnectorConfig(string DeviceName, IReadOnlyList<TallyEndpoint> ApprovedEndpoints,
                                     IReadOnlyList<CompanyAssignment> Companies, IReadOnlyList<JobOperation>? AllowedOperations = null,
                                     bool AutoDiscoverCompanies = false);

public sealed record PairingResult(string ConnectorId, string DeviceToken);

public sealed record HeartbeatInstance([property: JsonPropertyName("host")] string Host, [property: JsonPropertyName("port")] int Port,
    [property: JsonPropertyName("version")] string Version, [property: JsonPropertyName("protocols")] string[] Protocols,
    [property: JsonPropertyName("reachable")] bool Reachable);
public sealed record HeartbeatCompany([property: JsonPropertyName("name")] string Name, [property: JsonPropertyName("company_guid")] string CompanyGuid);
public sealed record HeartbeatMetrics([property: JsonPropertyName("pending_jobs")] int PendingJobs, [property: JsonPropertyName("failed_jobs")] int FailedJobs,
    [property: JsonPropertyName("uncertain_jobs")] int UncertainJobs);
public sealed record HeartbeatPayload(
    [property: JsonPropertyName("connector_id")] string ConnectorId, [property: JsonPropertyName("agent_version")] string AgentVersion,
    [property: JsonPropertyName("status")] string Status, [property: JsonPropertyName("tally_instances")] IReadOnlyList<HeartbeatInstance> TallyInstances,
    [property: JsonPropertyName("active_companies")] IReadOnlyList<HeartbeatCompany> ActiveCompanies,
    [property: JsonPropertyName("metrics")] HeartbeatMetrics Metrics);

/// <summary>Job as sent by the cloud. Deliberately has NO host/port: the cloud can only name a company; the connector resolves the endpoint locally.</summary>
public sealed record JobEnvelope(
    [property: JsonPropertyName("id")] string Id, [property: JsonPropertyName("idempotency_key")] string IdempotencyKey,
    [property: JsonPropertyName("operation")] JobOperation Operation, [property: JsonPropertyName("company_guid")] string CompanyGuid,
    [property: JsonPropertyName("ledger")] LedgerSpec? Ledger = null, [property: JsonPropertyName("voucher")] VoucherSpec? Voucher = null,
    [property: JsonPropertyName("voucher_type")] string? VoucherType = null, [property: JsonPropertyName("voucher_guid")] string? VoucherGuid = null,
    [property: JsonPropertyName("company_name")] string? CompanyName = null,
    [property: JsonPropertyName("ledger_update")] LedgerUpdateSpec? LedgerUpdate = null,
    [property: JsonPropertyName("ledger_name")] string? LedgerName = null,
    [property: JsonPropertyName("master")] MasterMutationSpec? Master = null);

public sealed record JobEvent(string Event, string JobId, string Status, string? ErrorCode = null, string? ErrorMessage = null,
                              string? VoucherId = null, bool Reconciled = false);

/// <summary>Durable queue of job events not yet acknowledged by the cloud (at-least-once delivery; the cloud must treat events as idempotent).</summary>
public interface IEventOutbox { void Add(JobEvent e); IReadOnlyList<JobEvent> Pending(); void RemoveFirst(int count); }

public sealed class JsonFileEventOutbox : IEventOutbox
{
    private readonly string? _path; private readonly object _lock = new(); private readonly List<JobEvent> _q = new();
    public JsonFileEventOutbox(string? path)
    {
        _path = path;
        if (path != null && File.Exists(path)) _q.AddRange(System.Text.Json.JsonSerializer.Deserialize<List<JobEvent>>(File.ReadAllText(path)) ?? new());
    }
    public void Add(JobEvent e) { lock (_lock) { _q.Add(e); Persist(); } }
    public IReadOnlyList<JobEvent> Pending() { lock (_lock) return _q.ToList(); }
    public void RemoveFirst(int count) { lock (_lock) { _q.RemoveRange(0, Math.Min(count, _q.Count)); Persist(); } }
    private void Persist() { if (_path != null) DurableFile.WriteAtomic(_path, System.Text.Json.JsonSerializer.Serialize(_q)); }
}

public interface ICloudTransport
{
    Task ConnectAsync(CancellationToken ct) => Task.CompletedTask;
    Task<PairingResult> ExchangePairingCodeAsync(string code, string deviceId, string deviceName, CancellationToken ct);
    Task SendHeartbeatAsync(HeartbeatPayload payload, CancellationToken ct);
    Task<IReadOnlyList<JobEnvelope>> PollJobsAsync(CancellationToken ct);
    Task ReportAsync(JobEvent evt, CancellationToken ct);
}

public sealed class ConnectorAgent(ConnectorConfig config, ICloudTransport cloud, DeviceCredentialStore creds,
                                   AdapterFactory factory, JobProcessor processor, IJobStore store, string agentVersion = "1.0.0", IEventOutbox? outbox = null,
                                   TimeSpan? tallyDiscoveryCacheDuration = null, TimeSpan? tallyHeartbeatProbeTimeout = null, TimeProvider? timeProvider = null)
{
    private readonly IEventOutbox _outbox = outbox ?? new JsonFileEventOutbox(null);
    private readonly TimeSpan _tallyDiscoveryCacheDuration = tallyDiscoveryCacheDuration ?? TimeSpan.FromMinutes(5);
    private readonly TimeSpan _tallyHeartbeatProbeTimeout = tallyHeartbeatProbeTimeout ?? TimeSpan.FromSeconds(10);
    private readonly TimeProvider _timeProvider = timeProvider ?? TimeProvider.System;
    private readonly SemaphoreSlim _heartbeatDiscoveryLock = new(1, 1);
    private TallyHeartbeatSnapshot? _heartbeatSnapshot;
    private DateTimeOffset _heartbeatSnapshotAt;

    private sealed record TallyHeartbeatSnapshot(
        IReadOnlyList<HeartbeatInstance> Instances,
        IReadOnlyList<HeartbeatCompany> Companies);

    public async Task<DeviceCredentials> EnsurePairedAsync(string? pairingCode, CancellationToken ct)
    {
        var existing = creds.Load();
        if (existing != null) return existing;
        if (string.IsNullOrWhiteSpace(pairingCode)) throw new BridgeException("NOT_PAIRED", "Connector is not paired; a one-time pairing code is required.");
        var deviceId = Guid.NewGuid().ToString("N");
        var res = await cloud.ExchangePairingCodeAsync(pairingCode, deviceId, config.DeviceName, ct);
        var c = new DeviceCredentials(res.ConnectorId, res.DeviceToken);
        creds.Save(c); // stored encrypted; never embedded in the installer
        return c;
    }

    public void ForgetCredentials() => creds.Delete();

    public Task ConnectAsync(CancellationToken ct) => cloud.ConnectAsync(ct);

    public async Task<HeartbeatPayload> SendHeartbeatAsync(CancellationToken ct)
    {
        var c = creds.Load() ?? throw new BridgeException("NOT_PAIRED", "Not paired.");
        var snapshot = await GetHeartbeatTallySnapshotAsync(ct);
        var all = store.All();
        var hb = new HeartbeatPayload(c.ConnectorId, agentVersion, "online", snapshot.Instances, snapshot.Companies,
            new(all.Count(j => j.State is JobState.Queued or JobState.Accepted or JobState.Processing), all.Count(j => j.State == JobState.Failed),
                all.Count(j => j.State is JobState.Uncertain or JobState.ManualReview)));
        await cloud.SendHeartbeatAsync(hb, ct);
        return hb;
    }

    private async Task<TallyHeartbeatSnapshot> GetHeartbeatTallySnapshotAsync(CancellationToken ct)
    {
        await _heartbeatDiscoveryLock.WaitAsync(ct);
        try
        {
            var now = _timeProvider.GetUtcNow();
            if (_heartbeatSnapshot is not null && now - _heartbeatSnapshotAt < _tallyDiscoveryCacheDuration)
                return _heartbeatSnapshot;

            var instances = new List<HeartbeatInstance>();
            var companies = new List<HeartbeatCompany>();
            foreach (var ep in config.ApprovedEndpoints)
            {
                if (factory.IsCoolingDown(ep))
                {
                    instances.Add(new(ep.Host, ep.Port, "unknown", [], false));
                    continue;
                }
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
                timeout.CancelAfter(_tallyHeartbeatProbeTimeout);
                try
                {
                    var (_, info) = await factory.ResolveAsync(ep, timeout.Token);
                    instances.Add(new(ep.Host, ep.Port, info.Product.Raw, info.Capabilities.Json ? ["xml", "json"] : ["xml"], true));
                    companies.AddRange(info.Companies.Select(x => new HeartbeatCompany(x.Name, x.Guid)));
                }
                catch (BridgeException)
                {
                    instances.Add(new(ep.Host, ep.Port, "unknown", [], false));
                }
                catch (OperationCanceledException) when (!ct.IsCancellationRequested)
                {
                    factory.RecordReadTimeout(ep);
                    instances.Add(new(ep.Host, ep.Port, "unknown", [], false));
                }
            }

            _heartbeatSnapshot = new(instances, companies);
            _heartbeatSnapshotAt = _timeProvider.GetUtcNow();
            return _heartbeatSnapshot;
        }
        finally
        {
            _heartbeatDiscoveryLock.Release();
        }
    }

    /// <summary>Send queued events in order; stop at the first failure and keep the rest for the next tick.</summary>
    public async Task<int> FlushOutboxAsync(CancellationToken ct)
    {
        var sent = 0;
        foreach (var e in _outbox.Pending())
        {
            try { await cloud.ReportAsync(e, ct); }
            catch (Exception ex) when (ex is not OperationCanceledException) { break; }
            _outbox.RemoveFirst(1); sent++;
        }
        return sent;
    }

    private Task Emit(JobEvent e, CancellationToken ct) { _outbox.Add(e); return FlushOutboxAsync(ct); }

    private static JobEvent ToEvent(BridgeJob done, string id) => done.State switch
    {
        JobState.Succeeded => new JobEvent("job.completed", id, "success", null, null, done.ResultVoucherId, done.Reconciled),
        JobState.Failed => new JobEvent("job.failed", id, "failed", done.ErrorCode, done.ErrorMessage),
        _ => new JobEvent("job.uncertain", id, done.State.ToString().ToLowerInvariant(), done.ErrorCode, done.ErrorMessage)
    };

    public async Task<int> RunOnceAsync(CancellationToken ct)
    {
        await FlushOutboxAsync(ct); // deliver anything left over from a previous tick or crash before taking new work
        var n = 0;
        foreach (var env in await cloud.PollJobsAsync(ct))
        {
            n++;
            await Emit(new("job.accepted", env.Id, "accepted"), ct);
            var assign = config.Companies.FirstOrDefault(c => c.CompanyGuid == env.CompanyGuid);
            (ITallyProtocolAdapter Adapter, ConnectionInfo Info)? preResolved = null;
            if (config.AutoDiscoverCompanies)
            {
                assign = null;
                foreach (var ep in config.ApprovedEndpoints)
                {
                    try
                    {
                        var resolved = await factory.ResolveAsync(ep, ct);
                        var live = resolved.Info.Companies.FirstOrDefault(c => c.Guid == env.CompanyGuid);
                        if (live != null)
                        {
                            assign = new CompanyAssignment(live.Guid, live.Name, ep);
                            preResolved = resolved;
                            break;
                        }
                    }
                    catch (BridgeException) { }
                }
            }
            if (assign == null)
            { await Emit(new("job.failed", env.Id, "failed", "COMPANY_NOT_ASSIGNED", "Company is not assigned to this connector."), ct); continue; }
            // The cloud may state which company NAME it believes it is writing to. If the company was renamed in Tally since
            // discovery, refuse rather than post into a company the user no longer recognises under that name.
            if (env.CompanyName != null && !string.Equals(env.CompanyName.Trim(), assign.CompanyName.Trim(), StringComparison.OrdinalIgnoreCase))
            { await Emit(new("job.failed", env.Id, "failed", "COMPANY_NAME_MISMATCH", "The company name sent by the cloud does not match this connector's assignment for that GUID."), ct); continue; }
            var job = new BridgeJob
            {
                Id = env.Id, IdempotencyKey = env.IdempotencyKey, Operation = env.Operation, CompanyGuid = assign.CompanyGuid, CompanyName = assign.CompanyName,
                Endpoint = assign.Endpoint, Ledger = env.Ledger, LedgerUpdate = env.LedgerUpdate, LedgerName = env.LedgerName,
                Voucher = env.Voucher, VoucherType = env.VoucherType, VoucherGuid = env.VoucherGuid, Master = env.Master
            };
            try { await Emit(ToEvent(await processor.ProcessAsync(job, preResolved, ct), env.Id), ct); }
            catch (BridgeException ex) { await Emit(new("job.failed", env.Id, "failed", ex.Code, ex.Message), ct); }
            catch (Exception ex) when (ex is not OperationCanceledException)
            {   // One bad job must not stop the batch. If a write may have been sent, say "uncertain", never "failed".
                var st = store.GetByKey(env.IdempotencyKey)?.State;
                await Emit(st is JobState.Processing or JobState.Uncertain
                    ? new JobEvent("job.uncertain", env.Id, "uncertain", "INTERNAL_ERROR", ex.Message)
                    : new JobEvent("job.failed", env.Id, "failed", "INTERNAL_ERROR", ex.Message), ct);
            }
        }
        // Resolve Uncertain jobs in the background (with backoff) instead of waiting for the cloud to redeliver them.
        foreach (var resolved in await processor.ReconcilePendingAsync(ct)) await Emit(ToEvent(resolved, resolved.Id), ct);
        return n;
    }
}
