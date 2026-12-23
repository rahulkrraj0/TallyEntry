using System.Collections.Concurrent;
using System.Globalization;
using System.Net;
using System.Net.Http.Json;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace TallyEntry.Bridge.Core;

#if NET6_0
internal static class JsonNodeCompatibilityExtensions
{
    public static JsonNode? DeepClone(this JsonNode? node) =>
        node is null ? null : JsonNode.Parse(node.ToJsonString());
}
#endif

/// <summary>Lets the worker wake up as soon as the cloud pushes a job instead of waiting out the poll interval.</summary>
public interface IJobSignal
{
    Task WaitAsync(TimeSpan max, CancellationToken ct);
}

public sealed class CloudTransportOptions
{
#if NET8_0_OR_GREATER
    public required Uri BaseUrl { get; init; }
#else
    public Uri BaseUrl { get; init; } = null!;
#endif
    /// <summary>Largest frame accepted from, or sent to, the cloud. Must not exceed the API's ws_max_message_bytes.</summary>
    public int MaxMessageBytes { get; init; } = 1_000_000;
    /// <summary>Jobs held in memory between arrival and the worker's next poll. Beyond this the cloud is told the job was NOT accepted.</summary>
    public int MaxQueuedJobs { get; init; } = 1000;
    public int ConnectTimeoutSeconds { get; init; } = 10;
    public int PairingTimeoutSeconds { get; init; } = 10;
    public int MaxConcurrentQueries { get; init; } = 2;

    /// <summary>The device token travels in a header, so only TLS is allowed (plain http/ws only for a loopback dev server).</summary>
    public static string? Validate(string? url, out Uri? uri)
    {
        uri = null;
        if (string.IsNullOrWhiteSpace(url)) return "CloudBaseUrl is required (the address of the TallyEntry API, e.g. https://api.yourdomain.com).";
        if (!Uri.TryCreate(url.Trim(), UriKind.Absolute, out var u)) return $"CloudBaseUrl '{url}' is not a valid absolute URL.";
        if (u.Scheme != Uri.UriSchemeHttps && !(u.Scheme == Uri.UriSchemeHttp && u.IsLoopback))
            return "CloudBaseUrl must use https (http is only accepted for localhost development).";
        if (!string.IsNullOrEmpty(u.UserInfo) || !string.IsNullOrEmpty(u.Query) || !string.IsNullOrEmpty(u.Fragment))
            return "CloudBaseUrl must not contain credentials, a query string or a fragment.";
        uri = new Uri(u.GetLeftPart(UriPartial.Path).TrimEnd('/') + "/");
        return null;
    }
}

/// <summary>
/// The Bridge's wire format with the TallyEntry cloud (documented in INTEGRATION.md). Every cloud message is untrusted input:
/// it is parsed field by field, never deserialized into arbitrary types, and an invalid job is rejected without being executed.
/// </summary>
public static class CloudWire
{
    private static readonly IReadOnlyDictionary<string, (JobOperation Operation, string Kind)> MasterOperations = new Dictionary<string, (JobOperation, string)>
    {
        ["create_group"] = (JobOperation.CreateMaster, "group"), ["update_group"] = (JobOperation.UpdateMaster, "group"), ["delete_group"] = (JobOperation.DeleteMaster, "group"),
        ["create_stock_group"] = (JobOperation.CreateMaster, "stock_group"), ["update_stock_group"] = (JobOperation.UpdateMaster, "stock_group"), ["delete_stock_group"] = (JobOperation.DeleteMaster, "stock_group"),
        ["create_stock_item"] = (JobOperation.CreateMaster, "stock_item"), ["update_stock_item"] = (JobOperation.UpdateMaster, "stock_item"), ["delete_stock_item"] = (JobOperation.DeleteMaster, "stock_item"),
        ["create_stock_category"] = (JobOperation.CreateMaster, "stock_category"),
        ["create_unit"] = (JobOperation.CreateMaster, "unit"), ["update_unit"] = (JobOperation.UpdateMaster, "unit"), ["delete_unit"] = (JobOperation.DeleteMaster, "unit"),
        ["create_godown"] = (JobOperation.CreateMaster, "godown"), ["update_godown"] = (JobOperation.UpdateMaster, "godown"), ["delete_godown"] = (JobOperation.DeleteMaster, "godown"),
        ["create_cost_centre"] = (JobOperation.CreateMaster, "cost_centre"), ["update_cost_centre"] = (JobOperation.UpdateMaster, "cost_centre"), ["delete_cost_centre"] = (JobOperation.DeleteMaster, "cost_centre"),
        ["create_cost_category"] = (JobOperation.CreateMaster, "cost_category"), ["update_cost_category"] = (JobOperation.UpdateMaster, "cost_category"), ["delete_cost_category"] = (JobOperation.DeleteMaster, "cost_category"),
    };
    private static readonly string[] Ops =
        new[] { "create_ledger", "update_ledger", "delete_ledger", "create_voucher", "update_voucher", "cancel_voucher" }
            .Concat(MasterOperations.Keys).ToArray();

    public static JobEnvelope ParseJob(JsonElement j)
    {
        if (j.ValueKind != JsonValueKind.Object) throw new ValidationException("JOB_INVALID", "job is not an object");
        string Req(JsonElement o, string name)
        {
            if (!o.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.String || string.IsNullOrWhiteSpace(v.GetString()))
                throw new ValidationException("JOB_INVALID", $"'{name}' is required");
            return v.GetString()!;
        }
        string? Opt(JsonElement o, string name) => o.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

        var id = Req(j, "id");
        var key = Req(j, "idempotency_key");
        var opName = Req(j, "operation");
        if (Array.IndexOf(Ops, opName) < 0) throw new ValidationException("OPERATION_NOT_ALLOWED", $"operation '{opName}' is not supported");
        var op = opName switch
        {
            "create_ledger" => JobOperation.CreateLedger,
            "update_ledger" => JobOperation.UpdateLedger,
            "delete_ledger" => JobOperation.DeleteLedger,
            "create_voucher" => JobOperation.CreateVoucher,
            "update_voucher" => JobOperation.UpdateVoucher,
            "cancel_voucher" => JobOperation.CancelVoucher,
            _ when MasterOperations.ContainsKey(opName) => MasterOperations[opName].Operation,
            _ => throw new ValidationException("OPERATION_NOT_ALLOWED", $"operation '{opName}' is not supported")
        };
        var guid = Req(j, "company_guid");
        var companyName = Opt(j, "company_name");

        decimal DecimalField(JsonElement obj, string field, decimal fallback = 0)
        {
            if (!obj.TryGetProperty(field, out var value)) return fallback;
            if (value.ValueKind == JsonValueKind.String &&
                decimal.TryParse(value.GetString(), NumberStyles.AllowLeadingSign | NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var parsedString))
                return parsedString;
            if (value.ValueKind == JsonValueKind.Number && value.TryGetDecimal(out var parsedNumber)) return parsedNumber;
            throw new ValidationException("JOB_INVALID", $"'{field}' is not a decimal");
        }
        int? OptionalInt(JsonElement obj, string field)
        {
            if (!obj.TryGetProperty(field, out var value) || value.ValueKind == JsonValueKind.Null) return null;
            if (value.TryGetInt32(out var parsed)) return parsed;
            throw new ValidationException("JOB_INVALID", $"'{field}' must be an integer");
        }
        decimal? OptionalDecimal(JsonElement obj, string field)
        {
            if (!obj.TryGetProperty(field, out var value) || value.ValueKind == JsonValueKind.Null) return null;
            return DecimalField(obj, field);
        }

        LedgerSpec? ledger = null; LedgerUpdateSpec? ledgerUpdate = null; string? ledgerName = null;
        VoucherSpec? voucher = null; string? vType = null, vGuid = null; MasterMutationSpec? master = null;
        switch (op)
        {
            case JobOperation.CreateLedger:
                if (!j.TryGetProperty("ledger", out var l)) throw new ValidationException("JOB_INVALID", "'ledger' is required");
                ledger = new LedgerSpec(Req(l, "name"), Req(l, "parent"), DecimalField(l, "opening_balance"), Opt(l, "bank_account_number"));
                break;
            case JobOperation.UpdateLedger:
                if (!j.TryGetProperty("ledger_update", out var u)) throw new ValidationException("JOB_INVALID", "'ledger_update' is required");
                decimal? balance = u.TryGetProperty("opening_balance", out _) ? DecimalField(u, "opening_balance") : null;
                ledgerUpdate = new LedgerUpdateSpec(Req(u, "target_name"), Opt(u, "name"), Opt(u, "parent"), balance);
                break;
            case JobOperation.DeleteLedger:
                ledgerName = Req(j, "ledger_name");
                break;
            case JobOperation.CreateVoucher:
            case JobOperation.UpdateVoucher:
                if (!j.TryGetProperty("voucher", out var v)) throw new ValidationException("JOB_INVALID", "'voucher' is required");
                voucher = ParseVoucher(v, Req, Opt, (obj, field) => DecimalField(obj, field));
                if (op == JobOperation.UpdateVoucher) vGuid = Req(j, "voucher_guid");
                break;
            case JobOperation.CancelVoucher:
                vType = Req(j, "voucher_type"); vGuid = Req(j, "voucher_guid");
                break;
            case JobOperation.CreateMaster:
            case JobOperation.UpdateMaster:
            case JobOperation.DeleteMaster:
                var descriptor = MasterOperations[opName];
                if (op == JobOperation.DeleteMaster)
                {
                    var targetName = j.TryGetProperty("target_name", out var targetValue) && targetValue.ValueKind == JsonValueKind.String
                        ? targetValue.GetString()
                        : j.TryGetProperty(descriptor.Kind + "_name", out var namedValue) && namedValue.ValueKind == JsonValueKind.String
                            ? namedValue.GetString()
                            : null;
                    master = new MasterMutationSpec(descriptor.Kind, TargetName: targetName);
                    break;
                }
                var jobKey = descriptor.Operation switch
                {
                    JobOperation.CreateMaster => descriptor.Kind,
                    JobOperation.UpdateMaster => descriptor.Kind + "_update",
                    _ => descriptor.Kind + "_name",
                };
                if (!j.TryGetProperty(jobKey, out var m))
                    throw new ValidationException("JOB_INVALID", $"'{jobKey}' is required");
                var target = Opt(m, "target_name");
                master = new MasterMutationSpec(
                    descriptor.Kind,
                    Opt(m, "name"),
                    target,
                    Opt(m, "parent"),
                    Opt(m, "unit"),
                    Opt(m, "category"),
                    m.TryGetProperty("opening_balance", out _) ? DecimalField(m, "opening_balance") : null,
                    m.TryGetProperty("opening_rate", out _) ? DecimalField(m, "opening_rate") : null,
                    m.TryGetProperty("is_simple", out var simple) && simple.ValueKind is JsonValueKind.True or JsonValueKind.False ? simple.GetBoolean() : null,
                    Opt(m, "base_unit"),
                    m.TryGetProperty("allocate_revenue", out var revenue) && revenue.ValueKind is JsonValueKind.True or JsonValueKind.False ? revenue.GetBoolean() : null,
                    m.TryGetProperty("allocate_non_revenue", out var nonRevenue) && nonRevenue.ValueKind is JsonValueKind.True or JsonValueKind.False ? nonRevenue.GetBoolean() : null,
                    Opt(m, "original_name"),
                    Opt(m, "additional_unit"),
                    OptionalDecimal(m, "conversion"),
                    OptionalInt(m, "decimal_places"),
                    Opt(m, "product_code"),
                    Opt(m, "hsn_code"));
                break;
        }
        return new JobEnvelope(id, key, op, guid, ledger, voucher, vType, vGuid, companyName, ledgerUpdate, ledgerName, master);
    }

    private static VoucherSpec ParseVoucher(
        JsonElement v,
        Func<JsonElement, string, string> req,
        Func<JsonElement, string, string?> opt,
        Func<JsonElement, string, decimal> decimalField)
    {
        if (!DateOnly.TryParseExact(req(v, "date"), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date))
            throw new ValidationException("JOB_INVALID", "voucher.date must be yyyy-MM-dd");
        if (!v.TryGetProperty("lines", out var ls) || ls.ValueKind != JsonValueKind.Array || ls.GetArrayLength() == 0 || ls.GetArrayLength() > 200)
            throw new ValidationException("JOB_INVALID", "voucher.lines must be a non-empty array (max 200)");
        var lines = new List<VoucherLine>();
        foreach (var l in ls.EnumerateArray())
        {
            // Amounts are decimal STRINGS so no float ever touches money; a JSON number is accepted only if it is exact.
            decimal amount;
            if (!l.TryGetProperty("amount", out var a)) throw new ValidationException("JOB_INVALID", "line.amount is required");
            if (a.ValueKind == JsonValueKind.String) { if (!decimal.TryParse(a.GetString(), NumberStyles.Number, CultureInfo.InvariantCulture, out amount)) throw new ValidationException("JOB_INVALID", "line.amount is not a decimal"); }
            else if (a.ValueKind == JsonValueKind.Number) { if (!a.TryGetDecimal(out amount)) throw new ValidationException("JOB_INVALID", "line.amount is not a decimal"); }
            else throw new ValidationException("JOB_INVALID", "line.amount is not a decimal");
            var isDebit = l.TryGetProperty("is_debit", out var d) && d.ValueKind == JsonValueKind.True;
            var isParty = l.TryGetProperty("is_party", out var p) && p.ValueKind == JsonValueKind.True;
            var isInventoryAccounting = l.TryGetProperty("is_inventory_accounting", out var ia) && ia.ValueKind == JsonValueKind.True;
            var allocations = new List<VoucherBillAllocation>();
            if (l.TryGetProperty("bill_allocations", out var billAllocations) && billAllocations.ValueKind == JsonValueKind.Array)
            {
                foreach (var allocation in billAllocations.EnumerateArray())
                {
                    var allocationAmount = decimalField(allocation, "amount");
                    allocations.Add(new VoucherBillAllocation(req(allocation, "name"), req(allocation, "bill_type"), allocationAmount));
                }
            }
            lines.Add(new VoucherLine(req(l, "ledger"), amount, isDebit, isParty, opt(l, "bill_ref"), allocations, isInventoryAccounting));
        }
        var autoNumber = v.TryGetProperty("auto_number", out var an) && an.ValueKind == JsonValueKind.True;
        var inventory = new List<VoucherInventoryLine>();
        if (v.TryGetProperty("inventory", out var inventoryLines) && inventoryLines.ValueKind == JsonValueKind.Array)
        {
            foreach (var line in inventoryLines.EnumerateArray())
            {
                inventory.Add(new VoucherInventoryLine(
                    req(line, "stock_item"),
                    opt(line, "godown") ?? "",
                    decimalField(line, "quantity"),
                    opt(line, "unit") ?? "",
                    decimalField(line, "rate"),
                    decimalField(line, "amount"),
                    string.Equals(opt(line, "direction"), "in", StringComparison.OrdinalIgnoreCase),
                    opt(line, "batch_name") ?? "",
                    opt(line, "accounting_ledger")));
            }
        }
        return new VoucherSpec(
            req(v, "voucher_type"),
            date,
            req(v, "reference"),
            opt(v, "narration") ?? "",
            lines,
            autoNumber,
            opt(v, "voucher_number"),
            opt(v, "supplier_reference"),
            inventory);
    }

    public static JsonObject EventToJson(JobEvent e, string? correlationId)
    {
        var o = new JsonObject { ["type"] = "job.event", ["event"] = e.Event, ["job_id"] = e.JobId, ["status"] = e.Status };
        if (correlationId != null) o["correlation_id"] = correlationId;
        if (e.ErrorCode != null) o["error_code"] = e.ErrorCode;
        if (e.ErrorMessage != null) o["error_message"] = e.ErrorMessage;
        if (e.VoucherId != null) o["voucher_id"] = e.VoucherId;
        o["reconciled"] = e.Reconciled;
        return o;
    }

    public static JsonObject QueryResult(string? correlationId, string query, JsonObject body)
    {
        var o = new JsonObject { ["type"] = "query.result", ["correlation_id"] = correlationId, ["query"] = query, ["ok"] = true };
        foreach (var kv in body) o[kv.Key] = kv.Value?.DeepClone();
        return o;
    }

    public static JsonObject QueryError(string? correlationId, string query, string code, string message) =>
        new() { ["type"] = "query.result", ["correlation_id"] = correlationId, ["query"] = query, ["ok"] = false, ["error_code"] = code, ["error_message"] = message };
}

/// <summary>
/// Outbound-only WebSocket to the TallyEntry cloud (no inbound firewall port on the customer's PC). The cloud PUSHES jobs; this class
/// queues them for the agent's existing poll loop (so the whole job state machine, idempotency and reconciliation are reused unchanged),
/// answers read-only queries immediately, and maps the agent's events back onto the cloud's correlation ids.
/// Connections are made lazily and re-made on the next call after any failure; the worker's backoff paces the retries.
/// </summary>
public sealed class WebSocketCloudTransport : ICloudTransport, IJobSignal, IDisposable
{
    private const int MaxInitialConnectAttempts = 3;

    private readonly CloudTransportOptions _opt;
    private readonly DeviceCredentialStore _creds;
    private readonly BridgeQueries _queries;
    private readonly HttpClient _http;
    private readonly string _deviceName, _agentVersion;
    private readonly Action<string>? _log;
    private readonly Uri _wsUri, _pairUri;

    private readonly SemaphoreSlim _connectLock = new(1, 1), _sendLock = new(1, 1), _querySlots, _jobSignal = new(0);
    private readonly ConcurrentQueue<JobEnvelope> _jobs = new();
    private readonly ConcurrentDictionary<string, string> _correlation = new();   // job id -> cloud correlation id
    private ClientWebSocket? _ws;
    private CancellationTokenSource? _recvCts;

    public WebSocketCloudTransport(CloudTransportOptions options, DeviceCredentialStore creds, BridgeQueries queries,
        string deviceName, string agentVersion, HttpClient? http = null, Action<string>? log = null)
    {
        _opt = options; _creds = creds; _queries = queries; _deviceName = deviceName; _agentVersion = agentVersion; _log = log;
        _http = http ?? new HttpClient { Timeout = TimeSpan.FromSeconds(options.PairingTimeoutSeconds) };
        _querySlots = new SemaphoreSlim(options.MaxConcurrentQueries);
        var b = options.BaseUrl;
        _pairUri = new Uri(b, "api/v1/connectors/pair");
        _wsUri = new UriBuilder(b) { Scheme = b.Scheme == Uri.UriSchemeHttps ? "wss" : "ws", Path = b.AbsolutePath.TrimEnd('/') + "/ws/connectors" }.Uri;
    }

    // ------------------------------------------------------------------ pairing (HTTPS)

    public async Task<PairingResult> ExchangePairingCodeAsync(string code, string deviceId, string deviceName, CancellationToken ct)
    {
        var machineFingerprints = MachineFingerprint.GetAdapterFingerprints();
        using var resp = await _http.PostAsJsonAsync(
            _pairUri,
            new { code, device_id = deviceId, device_name = deviceName, machine_fingerprints = machineFingerprints },
            ct);
        switch (resp.StatusCode)
        {
            case HttpStatusCode.OK:
                var body = await resp.Content.ReadFromJsonAsync<JsonElement>(cancellationToken: ct);
                var id = body.TryGetProperty("connector_id", out var c) ? c.GetString() : null;
                var token = body.TryGetProperty("device_token", out var t) ? t.GetString() : null;
                if (string.IsNullOrEmpty(id) || string.IsNullOrEmpty(token)) throw new BridgeException("PAIRING_BAD_RESPONSE", "The cloud's pairing reply was incomplete.");
                return new PairingResult(id, token);
            case HttpStatusCode.Unauthorized or HttpStatusCode.BadRequest or HttpStatusCode.UnprocessableEntity:
                throw new BridgeException("PAIRING_CODE_INVALID", "The pairing code is invalid, expired or already used. Create a new one in the TallyEntry web app.");
            case HttpStatusCode.TooManyRequests:
                throw new BridgeException("PAIRING_RATE_LIMITED", "Too many pairing attempts. Wait a few minutes.");
            default:   // 5xx etc: transient, let the worker back off and retry
                throw new HttpRequestException($"Pairing request failed with HTTP {(int)resp.StatusCode}.");
        }
    }

    // ------------------------------------------------------------------ ICloudTransport

    public async Task ConnectAsync(CancellationToken ct)
    {
        _ = await EnsureConnectedAsync(ct);
    }

    public async Task SendHeartbeatAsync(HeartbeatPayload payload, CancellationToken ct)
    {
        var ws = await EnsureConnectedAsync(ct);
        var node = JsonSerializer.SerializeToNode(payload)!.AsObject();
        var o = new JsonObject { ["type"] = "heartbeat" };
        foreach (var kv in node) o[kv.Key] = kv.Value?.DeepClone();
        await SendAsync(ws, o, ct);
    }

    public async Task<IReadOnlyList<JobEnvelope>> PollJobsAsync(CancellationToken ct)
    {
        await EnsureConnectedAsync(ct);   // being connected is what lets jobs arrive at all
        var list = new List<JobEnvelope>();
        while (_jobs.TryDequeue(out var j)) list.Add(j);
        return list;
    }

    public async Task ReportAsync(JobEvent evt, CancellationToken ct)
    {
        var ws = await EnsureConnectedAsync(ct);
        _correlation.TryGetValue(evt.JobId, out var corr);
        await SendAsync(ws, CloudWire.EventToJson(evt, corr), ct);
        if (evt.Event is "job.completed" or "job.failed") _correlation.TryRemove(evt.JobId, out _);   // only after a successful send
    }

    public async Task WaitAsync(TimeSpan max, CancellationToken ct)
    {
        await _jobSignal.WaitAsync(max, ct);
        while (_jobSignal.CurrentCount > 0) _jobSignal.Wait(0);
    }

    // ------------------------------------------------------------------ connection

    private async Task<ClientWebSocket> EnsureConnectedAsync(CancellationToken ct)
    {
        if (_ws is { State: WebSocketState.Open } open) return open;
        await _connectLock.WaitAsync(ct);
        try
        {
            if (_ws is { State: WebSocketState.Open } again) return again;
            Teardown();
            var creds = _creds.Load() ?? throw new BridgeException("NOT_PAIRED", "Not paired.");
            var ws = await ConnectWebSocketAsync(creds.DeviceToken, ct);
            _ws = ws;
            var receiveCancellation = new CancellationTokenSource();
            _recvCts = receiveCancellation;
            _ = Task.Run(() => ReceiveLoopAsync(ws, receiveCancellation));
            await SendAsync(ws, new JsonObject
            {
                ["type"] = "register",
                ["agent_version"] = _agentVersion,
                ["device_name"] = _deviceName,
                ["machine_fingerprints"] = new JsonArray(
                    MachineFingerprint.GetAdapterFingerprints()
                        .Select(fingerprint => (JsonNode?)JsonValue.Create(fingerprint))
                        .ToArray())
            }, ct);
            _log?.Invoke("Connected to the TallyEntry cloud.");
            return ws;
        }
        finally { _connectLock.Release(); }
    }

    private async Task<ClientWebSocket> ConnectWebSocketAsync(string deviceToken, CancellationToken ct)
    {
        for (var attempt = 1; ; attempt++)
        {
            var ws = new ClientWebSocket();
            ws.Options.SetRequestHeader("Authorization", "Bearer " + deviceToken);
            ws.Options.KeepAliveInterval = TimeSpan.FromSeconds(20);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(TimeSpan.FromSeconds(_opt.ConnectTimeoutSeconds));
            try
            {
                await ws.ConnectAsync(_wsUri, timeout.Token);
                return ws;
            }
            catch (WebSocketException ex) when (ex.Message.Contains("403") || ex.Message.Contains("401"))
            {
                ws.Dispose();
                throw new BridgeException("DEVICE_TOKEN_REJECTED", "The cloud rejected this device's credentials (revoked or replaced). Create a new pairing code and re-pair.");
            }
            catch (WebSocketException)
            {
                ws.Dispose();
                if (attempt >= MaxInitialConnectAttempts) throw;
                _log?.Invoke($"Cloud connection attempt {attempt} failed; retrying.");
                await Task.Delay(TimeSpan.FromMilliseconds(250 * attempt), ct);
            }
            catch (OperationCanceledException) when (!ct.IsCancellationRequested)
            {
                ws.Dispose();
                if (attempt >= MaxInitialConnectAttempts) throw;
                _log?.Invoke($"Cloud connection attempt {attempt} timed out; retrying.");
                await Task.Delay(TimeSpan.FromMilliseconds(250 * attempt), ct);
            }
            catch
            {
                ws.Dispose();
                throw;
            }
        }
    }

    private void Teardown()
    {
        var receiveCancellation = Interlocked.Exchange(ref _recvCts, null);
        try { receiveCancellation?.Cancel(); } catch (ObjectDisposedException) { }
        Interlocked.Exchange(ref _ws, null)?.Dispose();
    }

    private async Task SendAsync(ClientWebSocket ws, JsonNode node, CancellationToken ct)
    {
        var bytes = Encoding.UTF8.GetBytes(node.ToJsonString());
        if (bytes.Length > _opt.MaxMessageBytes) throw new BridgeException("MESSAGE_TOO_LARGE", "Message exceeds the cloud's size limit.");
        await _sendLock.WaitAsync(ct);
        try { await ws.SendAsync(bytes, WebSocketMessageType.Text, true, ct); }
        finally { _sendLock.Release(); }
    }

    // ------------------------------------------------------------------ inbound

    private async Task ReceiveLoopAsync(ClientWebSocket ws, CancellationTokenSource receiveCancellation)
    {
        var ct = receiveCancellation.Token;
        var buffer = new byte[16 * 1024];
        try
        {
            while (ws.State == WebSocketState.Open && !ct.IsCancellationRequested)
            {
                using var ms = new MemoryStream();
                WebSocketReceiveResult r;
                do
                {
                    r = await ws.ReceiveAsync(buffer, ct);
                    if (r.MessageType == WebSocketMessageType.Close)
                    {
                        _log?.Invoke($"Cloud closed the connection ({r.CloseStatus}).");
                        try { await ws.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "bye", CancellationToken.None); } catch { }
                        return;
                    }
                    ms.Write(buffer, 0, r.Count);
                    if (ms.Length > _opt.MaxMessageBytes)
                    {
                        try { await ws.CloseOutputAsync(WebSocketCloseStatus.MessageTooBig, "too big", CancellationToken.None); } catch { }
                        return;
                    }
                } while (!r.EndOfMessage);
                if (r.MessageType == WebSocketMessageType.Text) HandleMessage(ws, Encoding.UTF8.GetString(ms.GetBuffer(), 0, (int)ms.Length));
            }
        }
        catch (Exception ex) when (ex is OperationCanceledException or WebSocketException or ObjectDisposedException or IOException)
        {
            _log?.Invoke("Connection to the cloud was lost; it will be re-established.");
        }
        finally
        {
            if (ReferenceEquals(Interlocked.CompareExchange(ref _ws, null, ws), ws))
            {
                Interlocked.CompareExchange(ref _recvCts, null, receiveCancellation);
                ws.Dispose();
                _log?.Invoke("Cloud connection closed; reconnecting.");
                try { _jobSignal.Release(); } catch (ObjectDisposedException) { }
            }
            receiveCancellation.Dispose();
        }
    }

    private void HandleMessage(ClientWebSocket ws, string text)
    {
        JsonDocument doc;
        try { doc = JsonDocument.Parse(text); } catch (JsonException) { return; }   // not JSON: ignore
        using (doc)
        {
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("type", out var t)) return;
            var corr = root.TryGetProperty("correlation_id", out var c) && c.ValueKind == JsonValueKind.String ? c.GetString() : null;
            switch (t.GetString())
            {
                case "job": HandleJob(ws, root, corr); break;
                case "query": { var snapshot = root.Clone(); _ = Task.Run(() => HandleQueryAsync(ws, snapshot, corr)); break; }
            }
        }
    }

    private void HandleJob(ClientWebSocket ws, JsonElement root, string? corr)
    {
        if (!root.TryGetProperty("job", out var j) || j.ValueKind != JsonValueKind.Object) return;
        string? id = j.TryGetProperty("id", out var i) && i.ValueKind == JsonValueKind.String ? i.GetString() : null;
        JobEnvelope env;
        try { env = CloudWire.ParseJob(j); }
        catch (BridgeException ex)
        {   // Rejected without executing anything, so a definitive failure the cloud can record.
            if (id != null) Fire(ws, CloudWire.EventToJson(new JobEvent("job.failed", id, "failed", ex.Code, ex.Message), corr));
            return;
        }
        if (_jobs.Count >= _opt.MaxQueuedJobs)
        {
            Fire(ws, CloudWire.EventToJson(new JobEvent("job.failed", env.Id, "failed", "BRIDGE_QUEUE_FULL", "The connector is too busy; nothing was applied."), corr));
            return;
        }
        if (corr != null) _correlation[env.Id] = corr;
        _jobs.Enqueue(env);
        _jobSignal.Release();
    }

    private async Task HandleQueryAsync(ClientWebSocket ws, JsonElement q, string? corr)
    {
        var kind = q.TryGetProperty("query", out var k) ? k.GetString() ?? "" : "";
        string? Str(string n) => q.TryGetProperty(n, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
        JsonObject reply;
        if (!await _querySlots.WaitAsync(TimeSpan.FromSeconds(5)))
        {
            Fire(ws, CloudWire.QueryError(corr, kind, "TALLY_BUSY", "Tally is busy or not responding to an earlier request. Try again shortly."));
            return;
        }
        try
        {
            using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(30));
            reply = kind switch
            {
                "companies" => CloudWire.QueryResult(corr, kind, new JsonObject
                {
                    ["companies"] = new JsonArray((await _queries.ListCompaniesAsync(cts.Token)).Select(c =>
                        (JsonNode)new JsonObject { ["guid"] = c.Guid, ["name"] = c.Name, ["version"] = c.Version }).ToArray())
                }),
                "ledgers" => CloudWire.QueryResult(corr, kind, new JsonObject
                {
                    ["ledgers"] = new JsonArray((await _queries.ListLedgersAsync(Need(Str("company_guid")), cts.Token)).Select(l =>
                        (JsonNode)new JsonObject { ["name"] = l.Name, ["parent"] = l.Parent, ["opening_balance"] = l.OpeningBalance.ToString(CultureInfo.InvariantCulture) }).ToArray())
                }),
                "ledger_groups" => CloudWire.QueryResult(corr, kind, new JsonObject
                {
                    ["groups"] = new JsonArray((await _queries.ListLedgerGroupsAsync(Need(Str("company_guid")), cts.Token))
                        .Select(g => (JsonNode)JsonValue.Create(g)!).ToArray())
                }),
                "ledger" => await GetLedgerReplyAsync(corr, Need(Str("company_guid")), Need(Str("name")), cts.Token),
                "masters" => await MastersReplyAsync(corr, q, cts.Token),
                "vouchers" => await VouchersReplyAsync(corr, q, cts.Token),
                _ => CloudWire.QueryError(corr, kind, "QUERY_UNSUPPORTED", $"Unknown query '{kind}'.")
            };
        }
        catch (BridgeException ex) { reply = CloudWire.QueryError(corr, kind, ex.Code, ex.Message); }
        catch (OperationCanceledException) { reply = CloudWire.QueryError(corr, kind, "TALLY_TIMEOUT", "Tally did not answer in time."); }
        catch (Exception) { reply = CloudWire.QueryError(corr, kind, "INTERNAL_ERROR", "The connector could not answer this request."); }   // details stay in the local log, not sent to the cloud
        finally { _querySlots.Release(); }

        if (reply.ToJsonString().Length > _opt.MaxMessageBytes - 1024)
            reply = CloudWire.QueryError(corr, kind, "RESULT_TOO_LARGE", "The result is larger than the connection allows.");
        Fire(ws, reply);
    }

    private async Task<JsonObject> GetLedgerReplyAsync(string? corr, string guid, string name, CancellationToken ct)
    {
        var l = await _queries.GetLedgerAsync(guid, name, ct);
        return CloudWire.QueryResult(corr, "ledger", new JsonObject { ["ledger"] = new JsonObject { ["name"] = l.Name, ["parent"] = l.Parent, ["opening_balance"] = l.OpeningBalance.ToString(CultureInfo.InvariantCulture) } });
    }

    private static DateOnly? QDate(JsonElement q, string name)
    {
        if (!q.TryGetProperty(name, out var v) || v.ValueKind == JsonValueKind.Null) return null;
        if (v.ValueKind == JsonValueKind.String && DateOnly.TryParseExact(v.GetString(), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var d)) return d;
        throw new ValidationException("QUERY_INVALID", $"'{name}' must be a date formatted yyyy-MM-dd.");
    }
    private static string? QStr(JsonElement q, string name) =>
        q.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String && !string.IsNullOrWhiteSpace(v.GetString()) ? v.GetString() : null;
    private static int QInt(JsonElement q, string name, int fallback) =>
        q.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out var i) ? i : fallback;
    private static string Num(decimal d) => d.ToString(CultureInfo.InvariantCulture);

    private async Task<JsonObject> MastersReplyAsync(string? corr, JsonElement q, CancellationToken ct)
    {
        var kind = Need(QStr(q, "kind"));
        var rows = await _queries.ListMastersAsync(Need(QStr(q, "company_guid")), kind, QDate(q, "from"), QDate(q, "to"), ct);
        return CloudWire.QueryResult(corr, "masters", new JsonObject
        {
            ["kind"] = kind.ToLowerInvariant(),
            ["rows"] = new JsonArray(rows.Select(r =>
            {
                var o = new JsonObject();
                foreach (var (k, v) in r) o[k] = v;
                return (JsonNode)o;
            }).ToArray())
        });
    }

    private async Task<JsonObject> VouchersReplyAsync(string? corr, JsonElement q, CancellationToken ct)
    {
        var types = q.TryGetProperty("voucher_types", out var t) && t.ValueKind == JsonValueKind.Array
            ? t.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString()!).Take(50).ToList() : null;
        var include = q.TryGetProperty("include_entries", out var ie) && ie.ValueKind == JsonValueKind.True;
        var ledgerStatement = q.TryGetProperty("ledger_statement", out var ls) && ls.ValueKind == JsonValueKind.True;
        var query = new VoucherListQuery(QDate(q, "from"), QDate(q, "to"), types, QStr(q, "ledger"), QStr(q, "stock_item"), QStr(q, "guid"), include, ledgerStatement);
        var page = await _queries.ListVouchersAsync(Need(QStr(q, "company_guid")), query, QInt(q, "limit", 100), QInt(q, "offset", 0), ct);
        return CloudWire.QueryResult(corr, "vouchers", new JsonObject
        {
            ["total"] = page.Total, ["limit"] = page.Limit, ["offset"] = page.Offset,
            ["vouchers"] = new JsonArray(page.Vouchers.Select(v => (JsonNode)new JsonObject
            {
                ["guid"] = v.Guid, ["master_id"] = v.MasterId, ["remote_id"] = v.RemoteId, ["voucher_type"] = v.VoucherType, ["number"] = v.Number, ["date"] = v.Date,
                ["reference"] = v.Reference, ["party"] = v.Party, ["narration"] = v.Narration, ["cancelled"] = v.Cancelled, ["optional"] = v.Optional,
                ["amount"] = Num(v.Amount),
                ["entries"] = new JsonArray(v.Entries.Select(e => (JsonNode)new JsonObject
                {
                    ["ledger"] = e.Ledger, ["amount"] = Num(e.Amount), ["is_debit"] = e.IsDebit,
                    ["has_bill_allocation"] = e.HasBillAllocation,
                    ["bill_allocations"] = new JsonArray((e.BillAllocations ?? []).Select(a => (JsonNode)new JsonObject
                    {
                        ["name"] = a.Name, ["bill_type"] = a.BillType, ["amount"] = Num(a.Amount)
                    }).ToArray())
                }).ToArray()),
                ["inventory"] = new JsonArray(v.Inventory.Select(i => (JsonNode)new JsonObject
                {
                    ["stock_item"] = i.StockItem, ["godown"] = i.Godown, ["batch_name"] = i.BatchName,
                    ["accounting_ledger"] = i.AccountingLedger,
                    ["quantity"] = Num(i.Quantity), ["unit"] = i.Unit,
                    ["rate"] = Num(i.Rate), ["amount"] = Num(i.Amount), ["is_inward"] = i.IsInward
                }).ToArray())
            }).ToArray())
        });
    }

    private static string Need(string? v) => string.IsNullOrWhiteSpace(v) ? throw new ValidationException("QUERY_INVALID", "A required field is missing.") : v;

    private void Fire(ClientWebSocket ws, JsonNode node) =>
        _ = Task.Run(async () => { try { await SendAsync(ws, node, CancellationToken.None); } catch { /* connection gone; the cloud will time out or reconcile */ } });

    public void Dispose() { Teardown(); _http.Dispose(); }
}
