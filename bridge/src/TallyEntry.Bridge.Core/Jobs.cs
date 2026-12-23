using System.Collections.Concurrent;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace TallyEntry.Bridge.Core;

public sealed class BridgeJob
{
    public string Id { get; set; } = "";
    public string IdempotencyKey { get; set; } = "";
    public JobOperation Operation { get; set; }
    public string CompanyGuid { get; set; } = "";
    public string CompanyName { get; set; } = "";
    public TallyEndpoint? Endpoint { get; set; }
    public LedgerSpec? Ledger { get; set; }
    public LedgerUpdateSpec? LedgerUpdate { get; set; }
    public string? LedgerName { get; set; }
    public VoucherSpec? Voucher { get; set; }
    public string? VoucherType { get; set; }
    public string? VoucherGuid { get; set; }
    public string? VoucherRemoteId { get; set; }
    public string UpdateStrategy { get; set; } = "";
    public MasterMutationSpec? Master { get; set; }
    public JobState State { get; set; } = JobState.Queued;
    public int Attempts { get; set; }
    public string? ErrorCode { get; set; }
    public string? ErrorMessage { get; set; }
    public bool Reconciled { get; set; }
    public string? ResultVoucherId { get; set; }
    public string? ResultVoucherGuid { get; set; }
    public int ReconcileAttempts { get; set; }
    public DateTimeOffset? NextReconcileAt { get; set; }
    public List<string> History { get; set; } = new();
}

public static class JobProcessorStrategy
{
    // Bump when UpdateVoucher XML matching changes so duplicates caused by an older broken strategy do not permanently lock vouchers.
    public const string CurrentVoucherUpdate = "masterid_no_remoteid_v2";
}

public static class JobStateMachine
{
    private static readonly Dictionary<JobState, JobState[]> Allowed = new()
    {
        [JobState.Queued] = [JobState.Dispatched, JobState.Accepted, JobState.Failed],
        [JobState.Dispatched] = [JobState.Accepted, JobState.Failed, JobState.Queued],
        [JobState.Accepted] = [JobState.Processing, JobState.Failed, JobState.Uncertain, JobState.ManualReview, JobState.Queued],
        [JobState.Processing] = [JobState.Succeeded, JobState.Failed, JobState.Uncertain, JobState.ManualReview],
        [JobState.Uncertain] = [JobState.Succeeded, JobState.Failed, JobState.ManualReview],
        [JobState.Failed] = [JobState.Queued],
        [JobState.ManualReview] = [JobState.Succeeded, JobState.Failed],
        [JobState.Succeeded] = [],
    };
    public static void Move(BridgeJob job, JobState to, string? note = null)
    {
        if (!Allowed[job.State].Contains(to))
            throw new InvalidOperationException($"Illegal job transition {job.State} -> {to}.");
        job.History.Add($"{job.State}->{to}" + (note != null ? $": {note}" : ""));
        job.State = to;
    }
}

public interface IJobStore
{
    BridgeJob? GetByKey(string key);
    void Save(BridgeJob job);
    IReadOnlyList<BridgeJob> All();
}

/// <summary>
/// Durable job store (JSON file). Each save is flushed to disk before the atomic replace, so "persisted before the write is sent"
/// holds across power loss. Per-job snapshots are serialized by the thread that owns the job, so a save never walks a job that
/// another thread is mutating. Pass null path for memory-only.
/// </summary>
public sealed class JsonFileJobStore : IJobStore
{
    private static readonly JsonSerializerOptions Opt = new() { WriteIndented = false, Converters = { new JsonStringEnumConverter() } };
    private readonly string? _path; private readonly object _lock = new();
    private readonly Dictionary<string, BridgeJob> _jobs = new();
    private readonly Dictionary<string, string> _json = new();

    public JsonFileJobStore(string? path)
    {
        _path = path;
        if (path != null && File.Exists(path))
            foreach (var j in JsonSerializer.Deserialize<List<BridgeJob>>(File.ReadAllText(path), Opt) ?? new())
            { _jobs[j.IdempotencyKey] = j; _json[j.IdempotencyKey] = JsonSerializer.Serialize(j, Opt); }
    }
    public BridgeJob? GetByKey(string key) { lock (_lock) return _jobs.GetValueOrDefault(key); }
    public IReadOnlyList<BridgeJob> All() { lock (_lock) return _jobs.Values.ToList(); }
    public void Save(BridgeJob job)
    {
        lock (_lock)
        {
            _jobs[job.IdempotencyKey] = job;
            _json[job.IdempotencyKey] = JsonSerializer.Serialize(job, Opt);
            if (_path == null) return;
            DurableFile.WriteAtomic(_path, "[" + string.Join(",", _json.Values) + "]");
        }
    }
}

public static class DurableFile
{
    /// <summary>Write to a temp file, flush it to disk, then atomically replace the target.</summary>
    public static void WriteAtomic(string path, string content)
    {
        var tmp = path + ".tmp";
        using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
        {
            var bytes = System.Text.Encoding.UTF8.GetBytes(content);
            fs.Write(bytes, 0, bytes.Length);
            fs.Flush(flushToDisk: true);
        }
        File.Move(tmp, path, overwrite: true);
    }
}

public sealed class JobProcessor(IJobStore store, AdapterFactory factory, TrustPolicy policy, TimeProvider? time = null, TimeSpan? settleDelay = null)
{
    private readonly TimeProvider _time = time ?? TimeProvider.System;
    /// <summary>Per company+matching-mode: set once a voucher lookup has returned rows we could actually identify. Until then an empty result
    /// proves nothing (it could be a broken query), so "not found" is not trusted.</summary>
    private readonly System.Collections.Concurrent.ConcurrentDictionary<string, bool> _lookupProven = new();
    /// <summary>After a job turns Uncertain, the background sweep waits this long before asking Tally: a slow request may still be processing,
    /// and "not found" read too early would wrongly look safe to retry.</summary>
    private readonly TimeSpan _settle = settleDelay ?? TimeSpan.FromSeconds(30);
    private readonly ConcurrentDictionary<string, SemaphoreSlim> _keyLocks = new();
    private readonly ConcurrentDictionary<string, SemaphoreSlim> _endpointGates = new();

    private void Move(BridgeJob j, JobState to, string? note = null)
    {
        JobStateMachine.Move(j, to, note);
        if (to == JobState.Uncertain) j.NextReconcileAt = _time.GetUtcNow() + _settle;
        store.Save(j);
    }

    /// <summary>On startup: a job caught mid-send is UNCERTAIN (never blindly resent); a job only accepted goes back to the queue.</summary>
    public void RecoverInterrupted()
    {
        foreach (var j in store.All())
        {
            if (j.State == JobState.Processing) Move(j, JobState.Uncertain, "connector restarted while processing");
            else if (j.State is JobState.Accepted or JobState.Dispatched) Move(j, JobState.Queued, "recovered after restart");
        }
    }

    public Task<BridgeJob> ProcessAsync(BridgeJob incoming, CancellationToken ct) =>
        ProcessAsync(incoming, null, ct);

    public async Task<BridgeJob> ProcessAsync(BridgeJob incoming, (ITallyProtocolAdapter Adapter, ConnectionInfo Info)? preResolved, CancellationToken ct)
    {
        var gate = _keyLocks.GetOrAdd(incoming.IdempotencyKey, _ => new SemaphoreSlim(1, 1));
        await gate.WaitAsync(ct);
        try
        {
            var job = store.GetByKey(incoming.IdempotencyKey);
            if (job == null) { job = incoming; job.State = JobState.Queued; store.Save(job); }
            else if (job.Operation != incoming.Operation || job.CompanyGuid != incoming.CompanyGuid)
                throw new ValidationException("IDEMPOTENCY_KEY_REUSE", "Idempotency key was already used for a different operation/company.");

            switch (job.State)
            {
                case JobState.Succeeded or JobState.Failed or JobState.ManualReview: return job; // duplicate dispatch: return stored outcome, never resend
                case JobState.Uncertain: return await ReconcileAsync(job, ct);
                case JobState.Processing: Move(job, JobState.Uncertain, "found in Processing"); return await ReconcileAsync(job, ct);
                case JobState.Accepted or JobState.Dispatched:
                    Move(job, JobState.Queued, "redelivered; nothing was sent yet"); return await ExecuteAsync(job, ct, preResolved);
                default: return await ExecuteAsync(job, ct, preResolved);
            }
        }
        finally { gate.Release(); }
    }

    /// <summary>Explicit retry of a FAILED job (re-validates company, re-sends). Uncertain jobs cannot be retried until reconciled.</summary>
    public async Task<BridgeJob> RetryAsync(string idempotencyKey, CancellationToken ct)
    {
        var gate = _keyLocks.GetOrAdd(idempotencyKey, _ => new SemaphoreSlim(1, 1));
        await gate.WaitAsync(ct);
        try
        {
            var job = store.GetByKey(idempotencyKey) ?? throw new ValidationException("JOB_NOT_FOUND", "Unknown job.");
            if (job.State != JobState.Failed) throw new ValidationException("RETRY_NOT_ALLOWED", $"Only Failed jobs can be retried (state is {job.State}).");
            if (job.ErrorCode is "TALLY_UPDATE_CREATED_DUPLICATE" or "VOUCHER_UPDATE_BLOCKED_AFTER_DUPLICATE"
                or "VOUCHER_UPDATE_DISABLED_UNVERIFIED")
                throw new ValidationException("RETRY_NOT_ALLOWED", "This voucher update caused or may cause a duplicate. Verify the voucher in Tally before any further update attempt.");
            Move(job, JobState.Queued, "manual retry");
            return await ExecuteAsync(job, ct);
        }
        finally { gate.Release(); }
    }

    private BridgeJob Fail(BridgeJob j, BridgeException ex)
    {
        j.ErrorCode = ex.Code; j.ErrorMessage = ex.Message;
        var state = ex.Code is "TALLY_UPDATE_CREATED_DUPLICATE" or "VOUCHER_UPDATE_BLOCKED_AFTER_DUPLICATE"
            ? JobState.ManualReview
            : JobState.Failed;
        Move(j, state, ex.Code);
        return j;
    }

    private async Task<BridgeJob> ExecuteAsync(BridgeJob job, CancellationToken ct, (ITallyProtocolAdapter Adapter, ConnectionInfo Info)? preResolved = null)
    {
        job.Attempts++; job.ErrorCode = null; job.ErrorMessage = null;
        Move(job, JobState.Accepted);
        ITallyProtocolAdapter adapter; ConnectionInfo info;
        try
        {
            policy.EnsureOperation(job.Operation);
            if (job.Operation == JobOperation.DeleteVoucher) throw new PolicyException("OPERATION_NOT_ALLOWED", "Voucher deletion is not implemented.");
            if (job.Endpoint == null) throw new PolicyException("NO_ENDPOINT", "Job has no resolved Tally endpoint.");
            policy.EnsureHost(job.Endpoint);
            PreValidate(job); // validate BEFORE touching Tally
            if (job.Operation == JobOperation.UpdateVoucher)
                job.UpdateStrategy = JobProcessorStrategy.CurrentVoucherUpdate;
            if (job.Operation == JobOperation.UpdateVoucher
                && store.All().Any(previous => previous.Operation == JobOperation.UpdateVoucher
                    && previous.CompanyGuid == job.CompanyGuid
                    && string.Equals(previous.VoucherGuid, job.VoucherGuid, StringComparison.OrdinalIgnoreCase)
                    && previous.ErrorCode == "TALLY_UPDATE_CREATED_DUPLICATE"
                    && previous.UpdateStrategy == JobProcessorStrategy.CurrentVoucherUpdate))
                throw new TallyRejectedException("VOUCHER_UPDATE_BLOCKED_AFTER_DUPLICATE",
                    "A previous update for this voucher created a duplicate. Verify the voucher in Tally; no update was sent.");
        }
        catch (BridgeException ex) { return Fail(job, ex); }

        var ep = job.Endpoint!;
        var epGate = _endpointGates.GetOrAdd(ep.ToString(), _ => new SemaphoreSlim(1, 1));
        await epGate.WaitAsync(ct);
        try
        {
            try
            {
                (adapter, info) = preResolved is { } r && r.Info.Endpoint == ep ? r : await factory.ResolveAsync(ep, ct);
                EnsureCompany(info, job);
                if (job.Operation is JobOperation.CreateLedger or JobOperation.UpdateLedger)
                {
                    var parent = job.Operation == JobOperation.CreateLedger ? job.Ledger!.Parent : job.LedgerUpdate!.Parent;
                    if (parent != null)
                    {
                        var groups = await adapter.ListLedgerGroupsAsync(ep, job.CompanyName, ct);
                        if (!groups.Contains(parent, StringComparer.OrdinalIgnoreCase))
                            throw new TallyRejectedException("TALLY_VALIDATION_ERROR", $"Group '{parent}' does not exist in this Tally company. Select an existing group.");
                    }
                }
                if (job.Operation is JobOperation.UpdateLedger or JobOperation.DeleteLedger)
                {
                    var targetName = job.Operation == JobOperation.UpdateLedger ? job.LedgerUpdate!.TargetName : job.LedgerName!;
                    var ledgers = await adapter.ListLedgersAsync(ep, job.CompanyName, ct);
                    if (!ledgers.Any(l => string.Equals(l.Name, targetName, StringComparison.OrdinalIgnoreCase)))
                        throw new BridgeException("NOT_FOUND", $"Ledger '{targetName}' was not found.");
                }
                if (job.Operation is JobOperation.UpdateMaster or JobOperation.DeleteMaster)
                {
                    var targetName = job.Master!.TargetName!;
                    var kind = MasterKinds.Find(job.Master.Kind)!;
                    var masters = await adapter.ListMastersAsync(ep, job.CompanyName, kind, null, null, ct);
                    if (!masters.Any(m => m.TryGetValue("name", out var name) && string.Equals(name, targetName, StringComparison.OrdinalIgnoreCase)))
                        throw new BridgeException("NOT_FOUND", $"{kind.TallyType} '{targetName}' was not found.");
                }
            }
            catch (BridgeException ex) { return Fail(job, ex); } // nothing was written yet

            Move(job, JobState.Processing); // persisted BEFORE the write is sent
            try
            {
                switch (job.Operation)
                {
                    case JobOperation.CreateLedger:
                        await adapter.CreateLedgerAsync(ep, job.CompanyName, job.Ledger!, ct); break;
                    case JobOperation.UpdateLedger:
                        await adapter.UpdateLedgerAsync(ep, job.CompanyName, job.LedgerUpdate!, ct); break;
                    case JobOperation.DeleteLedger:
                        await adapter.DeleteLedgerAsync(ep, job.CompanyName, job.LedgerName!, ct); break;
                    case JobOperation.CreateVoucher:
                        var remoteId = job.VoucherRemoteId ??= Guid.NewGuid().ToString("N");
                        store.Save(job);
                        var r = await adapter.CreateVoucherAsync(ep, job.CompanyName, job.Voucher!, remoteId, ct); job.ResultVoucherId = r.LastVoucherId; break;
                    case JobOperation.UpdateVoucher:
                        await adapter.UpdateVoucherAsync(ep, job.CompanyName, job.VoucherGuid!, job.Voucher!, ct); break;
                    case JobOperation.CancelVoucher:
                        await adapter.CancelVoucherAsync(ep, job.CompanyName, job.VoucherType!, job.VoucherGuid!, ct); break;
                    case JobOperation.CreateMaster:
                        await adapter.CreateMasterAsync(ep, job.CompanyName, job.Master!, ct); break;
                    case JobOperation.UpdateMaster:
                        await adapter.UpdateMasterAsync(ep, job.CompanyName, job.Master!, ct); break;
                    case JobOperation.DeleteMaster:
                        await adapter.DeleteMasterAsync(ep, job.CompanyName, job.Master!, ct); break;
                }
                Move(job, JobState.Succeeded); return job;
            }
            catch (TallyTransportException ex) when (ex.RequestMaybeDelivered)
            { job.ErrorCode = ex.Code; job.ErrorMessage = ex.Message; Move(job, JobState.Uncertain, ex.Code); return job; }
            catch (TallyProtocolException ex)
            { job.ErrorCode = ex.Code; job.ErrorMessage = ex.Message; Move(job, JobState.Uncertain, ex.Code); return job; } // got a reply we cannot trust
            catch (BridgeException ex) { return Fail(job, ex); } // explicit rejection or connect failure: not processed
            catch (Exception ex) when (ex is not OperationCanceledException && job.State == JobState.Processing)
            {   // Unexpected failure after the write may have been sent: never assume it failed.
                job.ErrorCode = "INTERNAL_ERROR"; job.ErrorMessage = ex.Message; Move(job, JobState.Uncertain, "INTERNAL_ERROR"); return job;
            }
        }
        finally { epGate.Release(); }
    }

    private static void PreValidate(BridgeJob j)
    {
        switch (j.Operation)
        {
            case JobOperation.CreateLedger: Validators.Ledger(j.Ledger ?? throw new ValidationException("VALIDATION_REQUIRED", "Ledger payload missing.")); break;
            case JobOperation.UpdateLedger: Validators.LedgerUpdate(j.LedgerUpdate ?? throw new ValidationException("VALIDATION_REQUIRED", "Ledger update payload missing.")); break;
            case JobOperation.DeleteLedger: Validators.LedgerName(j.LedgerName ?? throw new ValidationException("VALIDATION_REQUIRED", "Ledger name is required.")); break;
            case JobOperation.CreateVoucher: Validators.Voucher(j.Voucher ?? throw new ValidationException("VALIDATION_REQUIRED", "Voucher payload missing.")); break;
            case JobOperation.UpdateVoucher:
                Validators.VoucherUpdate(j.VoucherGuid ?? "", j.Voucher ?? throw new ValidationException("VALIDATION_REQUIRED", "Voucher payload missing."));
                break;
            case JobOperation.CancelVoucher:
                if (string.IsNullOrWhiteSpace(j.VoucherGuid) || string.IsNullOrWhiteSpace(j.VoucherType))
                    throw new ValidationException("VALIDATION_REQUIRED", "Cancel needs voucher type and GUID (never voucher number alone)."); break;
            case JobOperation.CreateMaster:
                Validators.Master(j.Master ?? throw new ValidationException("VALIDATION_REQUIRED", "Master payload missing."), create: true); break;
            case JobOperation.UpdateMaster:
                Validators.Master(j.Master ?? throw new ValidationException("VALIDATION_REQUIRED", "Master payload missing."), create: false); break;
            case JobOperation.DeleteMaster:
                Validators.MasterDelete(j.Master ?? throw new ValidationException("VALIDATION_REQUIRED", "Master payload missing.")); break;
        }
    }

    private static void EnsureCompany(ConnectionInfo info, BridgeJob j)
    {
        var byGuid = info.Companies.FirstOrDefault(c => c.Guid == j.CompanyGuid);
        if (byGuid == null) throw new CompanyException("COMPANY_NOT_LOADED", $"Company {j.CompanyGuid} is not loaded in Tally.");
        if (byGuid.Name != j.CompanyName) throw new CompanyException("COMPANY_MISMATCH", "Loaded company name differs from the registered company; revalidate.");
    }

    /// <summary>Resolve an UNCERTAIN job by asking Tally what actually happened. Never resends.</summary>
    public async Task<BridgeJob> ReconcileAsync(BridgeJob job, CancellationToken ct)
    {
        if (job.State != JobState.Uncertain) throw new ValidationException("RECONCILE_NOT_ALLOWED", "Only Uncertain jobs are reconciled.");
        var ep = job.Endpoint!;
        var epGate = _endpointGates.GetOrAdd(ep.ToString(), _ => new SemaphoreSlim(1, 1));
        await epGate.WaitAsync(ct);
        try
        {
            policy.EnsureHost(ep);
            var (adapter, info) = await factory.ResolveAsync(ep, ct);
            EnsureCompany(info, job);
            job.NextReconcileAt = null;
            switch (job.Operation)
            {
                case JobOperation.CreateVoucher:
                    var vs = job.Voucher!; var auto = vs.AutoNumber;
                    var expectedIdentity = auto ? vs.SupplierReference ?? vs.Reference : vs.VoucherNumber ?? vs.Reference;
                    string Ident(VoucherInfo v) => auto ? v.Reference : v.Number;   // what identifies OUR voucher in Tally
                    var found = await adapter.FindVouchersAsync(ep, job.CompanyName, new VoucherQuery(vs.VoucherType, vs.Reference, null, vs.Date), ct);
                    // Never trust the server-side filter: if we cannot read what identifies a voucher, we cannot prove anything.
                    if (found.Any(v => v.VoucherType.Length == 0 || (!auto && v.Number.Length == 0)))
                    { job.ErrorCode = "CANNOT_VERIFY"; Move(job, JobState.ManualReview, "returned vouchers lack number/type; cannot verify identity"); break; }
                    var proofKey = $"{ep}|{job.CompanyName}|{(auto ? "ref" : "num")}";
                    var sawIdentifiable = found.Any(v => Ident(v).Length > 0);
                    if (sawIdentifiable) _lookupProven[proofKey] = true;
                    var live = found.Where(v => !v.Cancelled && Ident(v) == expectedIdentity
                                                && string.Equals(v.VoucherType, vs.VoucherType, StringComparison.OrdinalIgnoreCase)).ToList();
                    if (live.Count == 1) { job.Reconciled = true; job.ResultVoucherId = live[0].MasterId; job.ResultVoucherGuid = live[0].Guid; Move(job, JobState.Succeeded, "reconciled: voucher exists in Tally"); }
                    else if (live.Count > 1) { job.ErrorCode = "AMBIGUOUS_MATCH"; Move(job, JobState.ManualReview, $"{live.Count} vouchers share the reference"); }
                    else if (sawIdentifiable || _lookupProven.ContainsKey(proofKey))
                    { job.ErrorCode = "NOT_FOUND_SAFE_TO_RETRY"; job.ErrorMessage = "Voucher not found in Tally; safe to retry."; Move(job, JobState.Failed, "reconciled: not in Tally"); }
                    else
                    {   // Empty/unreadable result and no earlier proof that this lookup can see vouchers: "not found" could be a blind query.
                        job.ErrorCode = "NOT_FOUND_UNPROVEN"; job.ErrorMessage = "Voucher not found, but the lookup has not been shown to work for this company; check Tally manually before retrying.";
                        Move(job, JobState.ManualReview, "not found, lookup unproven");
                    }
                    break;
                case JobOperation.CreateLedger:
                    var ledgers = await adapter.ListLedgersAsync(ep, job.CompanyName, ct);
                    if (ledgers.Any(l => l.Name == job.Ledger!.Name)) { job.Reconciled = true; Move(job, JobState.Succeeded, "reconciled: ledger exists"); }
                    else { job.ErrorCode = "NOT_FOUND_SAFE_TO_RETRY"; Move(job, JobState.Failed, "reconciled: ledger absent"); }
                    break;
                case JobOperation.UpdateLedger:
                    var changed = job.LedgerUpdate!;
                    var afterName = changed.Name ?? changed.TargetName;
                    var updateLedgers = await adapter.ListLedgersAsync(ep, job.CompanyName, ct);
                    var after = updateLedgers.FirstOrDefault(l => string.Equals(l.Name, afterName, StringComparison.OrdinalIgnoreCase));
                    if (after != null
                        && (changed.Parent == null || string.Equals(after.Parent, changed.Parent, StringComparison.OrdinalIgnoreCase))
                        && (changed.OpeningBalance == null || after.OpeningBalance == changed.OpeningBalance))
                    {
                        job.Reconciled = true; Move(job, JobState.Succeeded, "reconciled: ledger update is present");
                    }
                    else
                    {
                        job.ErrorCode = "UPDATE_OUTCOME_UNKNOWN";
                        job.ErrorMessage = "Tally did not confirm the ledger update. Check the ledger in Tally before retrying.";
                        Move(job, JobState.ManualReview, "ledger update could not be proven");
                    }
                    break;
                case JobOperation.DeleteLedger:
                    var remaining = await adapter.ListLedgersAsync(ep, job.CompanyName, ct);
                    if (!remaining.Any(l => string.Equals(l.Name, job.LedgerName, StringComparison.OrdinalIgnoreCase)))
                    { job.Reconciled = true; Move(job, JobState.Succeeded, "reconciled: ledger is absent"); }
                    else { job.ErrorCode = "NOT_FOUND_SAFE_TO_RETRY"; job.ErrorMessage = "Ledger still exists in Tally; retry is safe."; Move(job, JobState.Failed, "reconciled: ledger still exists"); }
                    break;
                case JobOperation.CancelVoucher:
                    var v2 = await adapter.FindVouchersAsync(ep, job.CompanyName, new VoucherQuery(job.VoucherType, null, job.VoucherGuid), ct);
                    var target = v2.FirstOrDefault(v => v.Guid == job.VoucherGuid);   // the server does not filter: match the GUID ourselves
                    if (target == null) { job.ErrorCode = "VOUCHER_NOT_FOUND"; Move(job, JobState.ManualReview, "voucher missing"); }
                    else if (target.Cancelled) { job.Reconciled = true; Move(job, JobState.Succeeded, "reconciled: already cancelled"); }
                    else { job.ErrorCode = "NOT_FOUND_SAFE_TO_RETRY"; Move(job, JobState.Failed, "reconciled: still active"); }
                    break;
                default: Move(job, JobState.ManualReview, "no reconcile strategy"); break;
            }
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {   // Tally unreachable, or something unexpected: stay Uncertain (the safe state) and try again later.
            var code = ex is BridgeException be ? be.Code : "INTERNAL_ERROR";
            job.ReconcileAttempts++;
            job.NextReconcileAt = _time.GetUtcNow() + TimeSpan.FromSeconds(Math.Min(5 * Math.Pow(2, job.ReconcileAttempts - 1), 900));
            job.History.Add($"reconcile attempt {job.ReconcileAttempts} failed: {code}"); store.Save(job);
        }
        finally { epGate.Release(); }
        return job;
    }

    /// <summary>
    /// Background sweep: try to resolve every Uncertain job whose backoff has elapsed, under the same per-key lock as normal processing.
    /// Returns the jobs whose state changed so the caller can report them. Never resends anything.
    /// </summary>
    public async Task<IReadOnlyList<BridgeJob>> ReconcilePendingAsync(CancellationToken ct)
    {
        var changed = new List<BridgeJob>(); var now = _time.GetUtcNow();
        var keys = store.All().Where(j => j.State == JobState.Uncertain && (j.NextReconcileAt == null || j.NextReconcileAt <= now))
                              .Select(j => j.IdempotencyKey).ToList();
        foreach (var key in keys)
        {
            var gate = _keyLocks.GetOrAdd(key, _ => new SemaphoreSlim(1, 1));
            await gate.WaitAsync(ct);
            try
            {
                var job = store.GetByKey(key);
                if (job is not { State: JobState.Uncertain }) continue;
                await ReconcileAsync(job, ct);
                if (job.State != JobState.Uncertain) changed.Add(job);
            }
            finally { gate.Release(); }
        }
        return changed;
    }
}
