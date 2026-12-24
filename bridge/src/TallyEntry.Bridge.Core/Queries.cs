using System.Collections.Concurrent;
using System.Text.Json;

namespace TallyEntry.Bridge.Core;

/// <summary>A company the cloud may use: loaded in Tally AND assigned to this connector by the local admin.</summary>
public sealed record DiscoveredCompany(string Guid, string Name, string Version);

/// <summary>
/// Read-only questions the cloud can ask (company discovery, ledger list/get). Reads never create jobs and never write to Tally.
/// They obey the same local policy as jobs: only approved endpoints, only assigned companies, and the loaded company's name must
/// still match the assignment. The cloud cannot read a company the local admin did not assign.
/// </summary>
public sealed class BridgeQueries(ConnectorConfig config, AdapterFactory factory, TrustPolicy policy)
{
    private static readonly TimeSpan LedgerStatementCacheLifetime = TimeSpan.FromMinutes(2);
    private const int MaxLedgerStatementSnapshots = 4;
    private readonly ConcurrentDictionary<string, VoucherSnapshot> _ledgerStatementSnapshots = new();

    private sealed record VoucherSnapshot(DateTimeOffset CreatedAt, IReadOnlyList<VoucherDetail> Rows);

    /// <summary>Companies that are both loaded in a reachable approved Tally and assigned locally (so a discovered company is always writable).</summary>
    public async Task<IReadOnlyList<DiscoveredCompany>> ListCompaniesAsync(CancellationToken ct)
    {
        var found = new List<DiscoveredCompany>();
        BridgeException? firstError = null;
        var endpoints = config.AutoDiscoverCompanies
            ? config.ApprovedEndpoints
            : config.Companies.Select(c => c.Endpoint).Distinct().ToList();
        foreach (var ep in endpoints.Distinct())
        {
            try
            {
                policy.EnsureHost(ep);
                factory.EnsureReadAvailable(ep);
                var (_, info) = await factory.ResolveAsync(ep, ct);
                if (config.AutoDiscoverCompanies)
                {
                    foreach (var company in info.Companies
                        .Where(c => !string.IsNullOrWhiteSpace(c.Guid) && !string.IsNullOrWhiteSpace(c.Name)))
                    {
                        if (!found.Any(c => c.Guid == company.Guid))
                            found.Add(new(company.Guid, company.Name, info.Product.Raw));
                    }
                    continue;
                }
                foreach (var a in config.Companies.Where(c => c.Endpoint == ep))
                {
                    var loaded = info.Companies.FirstOrDefault(c => c.Guid == a.CompanyGuid);
                    if (loaded != null && string.Equals(loaded.Name.Trim(), a.CompanyName.Trim(), StringComparison.OrdinalIgnoreCase))
                        found.Add(new(a.CompanyGuid, loaded.Name, info.Product.Raw));
                }
            }
            catch (BridgeException ex) { firstError ??= ex; }
        }
        // Nothing found AND something failed: report the failure instead of pretending the PC simply has no companies.
        if (found.Count == 0 && firstError != null) throw firstError;
        return found;
    }

    public async Task<IReadOnlyList<LedgerInfo>> ListLedgersAsync(string companyGuid, CancellationToken ct)
    {
        if (config.AutoDiscoverCompanies)
        {
            BridgeException? lastError = null;
            foreach (var ep in config.ApprovedEndpoints)
            {
                try
                {
                    policy.EnsureHost(ep);
                    factory.EnsureReadAvailable(ep);
                    var (adapter, info) = await factory.ResolveAsync(ep, ct);
                    var loaded = info.Companies.FirstOrDefault(c => c.Guid == companyGuid);
                    if (loaded != null)
                        return await adapter.ListLedgersAsync(ep, loaded.Name, ct);
                }
                catch (BridgeException ex) { lastError ??= ex; }
            }
            if (lastError != null) throw lastError;
            throw new CompanyException("COMPANY_NOT_LOADED", $"Company '{companyGuid}' is not open in Tally.");
        }

        var assign = config.Companies.FirstOrDefault(c => c.CompanyGuid == companyGuid)
            ?? throw new CompanyException("COMPANY_NOT_ASSIGNED", "Company is not assigned to this connector.");
        policy.EnsureHost(assign.Endpoint);
        factory.EnsureReadAvailable(assign.Endpoint);
        var (adapter2, info2) = await factory.ResolveAsync(assign.Endpoint, ct);
        var loaded2 = info2.Companies.FirstOrDefault(c => c.Guid == assign.CompanyGuid)
            ?? throw new CompanyException("COMPANY_NOT_LOADED", $"Company '{assign.CompanyName}' is not open in Tally.");
        if (!string.Equals(loaded2.Name.Trim(), assign.CompanyName.Trim(), StringComparison.OrdinalIgnoreCase))
            throw new CompanyException("COMPANY_MISMATCH", "The company loaded under this GUID has a different name than assigned.");
        return await adapter2.ListLedgersAsync(assign.Endpoint, assign.CompanyName, ct);
    }

    public async Task<IReadOnlyList<string>> ListLedgerGroupsAsync(string companyGuid, CancellationToken ct)
    {
        if (config.AutoDiscoverCompanies)
        {
            BridgeException? lastError = null;
            foreach (var ep in config.ApprovedEndpoints)
            {
                try
                {
                    policy.EnsureHost(ep);
                    factory.EnsureReadAvailable(ep);
                    var (adapter, info) = await factory.ResolveAsync(ep, ct);
                    var loaded = info.Companies.FirstOrDefault(c => c.Guid == companyGuid);
                    if (loaded != null) return await adapter.ListLedgerGroupsAsync(ep, loaded.Name, ct);
                }
                catch (BridgeException ex) { lastError ??= ex; }
            }
            if (lastError != null) throw lastError;
            throw new CompanyException("COMPANY_NOT_LOADED", $"Company '{companyGuid}' is not open in Tally.");
        }

        var assign = config.Companies.FirstOrDefault(c => c.CompanyGuid == companyGuid)
            ?? throw new CompanyException("COMPANY_NOT_ASSIGNED", "Company is not assigned to this connector.");
        policy.EnsureHost(assign.Endpoint);
        factory.EnsureReadAvailable(assign.Endpoint);
        var (adapter2, info2) = await factory.ResolveAsync(assign.Endpoint, ct);
        var loaded2 = info2.Companies.FirstOrDefault(c => c.Guid == assign.CompanyGuid)
            ?? throw new CompanyException("COMPANY_NOT_LOADED", $"Company '{assign.CompanyName}' is not open in Tally.");
        if (!string.Equals(loaded2.Name.Trim(), assign.CompanyName.Trim(), StringComparison.OrdinalIgnoreCase))
            throw new CompanyException("COMPANY_MISMATCH", "The company loaded under this GUID has a different name than assigned.");
        return await adapter2.ListLedgerGroupsAsync(assign.Endpoint, assign.CompanyName, ct);
    }

    public async Task<LedgerInfo> GetLedgerAsync(string companyGuid, string name, CancellationToken ct) =>
        (await ListLedgersAsync(companyGuid, ct)).FirstOrDefault(l => string.Equals(l.Name, name, StringComparison.OrdinalIgnoreCase))
        ?? throw new BridgeException("NOT_FOUND", $"Ledger '{name}' was not found.");

    // ---- generic reads: masters and vouchers ----

    public const int MaxPageSize = 500;

    /// <summary>Same trust checks as every other read: approved host, company assigned locally, loaded name still matches the assignment.</summary>
    private async Task<(ITallyProtocolAdapter Adapter, TallyEndpoint Endpoint, string Name)> ResolveCompanyAsync(string companyGuid, CancellationToken ct)
    {
        if (config.AutoDiscoverCompanies)
        {
            BridgeException? lastError = null;
            foreach (var ep in config.ApprovedEndpoints)
            {
                try
                {
                    policy.EnsureHost(ep);
                    factory.EnsureReadAvailable(ep);
                    var (adapter, info) = await factory.ResolveAsync(ep, ct);
                    var loaded = info.Companies.FirstOrDefault(c => c.Guid == companyGuid);
                    if (loaded != null) return (adapter, ep, loaded.Name);
                }
                catch (OperationCanceledException) { factory.RecordReadTimeout(ep); throw; }
                catch (BridgeException ex) { lastError ??= ex; }
            }
            if (lastError != null) throw lastError;
            throw new CompanyException("COMPANY_NOT_LOADED", $"Company '{companyGuid}' is not open in Tally.");
        }
        var assign = config.Companies.FirstOrDefault(c => c.CompanyGuid == companyGuid)
            ?? throw new CompanyException("COMPANY_NOT_ASSIGNED", "Company is not assigned to this connector.");
        policy.EnsureHost(assign.Endpoint);
        factory.EnsureReadAvailable(assign.Endpoint);
        (ITallyProtocolAdapter Adapter, ConnectionInfo Info) resolved;
        try { resolved = await factory.ResolveAsync(assign.Endpoint, ct); }
        catch (OperationCanceledException) { factory.RecordReadTimeout(assign.Endpoint); throw; }
        var (adapter2, info2) = resolved;
        var loaded2 = info2.Companies.FirstOrDefault(c => c.Guid == assign.CompanyGuid)
            ?? throw new CompanyException("COMPANY_NOT_LOADED", $"Company '{assign.CompanyName}' is not open in Tally.");
        if (!string.Equals(loaded2.Name.Trim(), assign.CompanyName.Trim(), StringComparison.OrdinalIgnoreCase))
            throw new CompanyException("COMPANY_MISMATCH", "The company loaded under this GUID has a different name than assigned.");
        return (adapter2, assign.Endpoint, assign.CompanyName);
    }

    public async Task<IReadOnlyList<IReadOnlyDictionary<string, string>>> ListMastersAsync(string companyGuid, string kind, DateOnly? from, DateOnly? to, CancellationToken ct)
    {
        var info = MasterKinds.Find(kind) ?? throw new ValidationException("QUERY_INVALID", $"Unknown master kind '{kind}'.");
        if (from > to) throw new ValidationException("QUERY_INVALID", "'from' must not be after 'to'.");
        var (adapter, ep, name) = await ResolveCompanyAsync(companyGuid, ct);
        try { return await adapter.ListMastersAsync(ep, name, info, from, to, ct); }
        catch (OperationCanceledException) { factory.RecordReadTimeout(ep); throw; }
    }

    public async Task<VoucherPage> ListVouchersAsync(string companyGuid, VoucherListQuery q, int limit, int offset, CancellationToken ct)
    {
        if (q.From > q.To) throw new ValidationException("QUERY_INVALID", "'from' must not be after 'to'.");
        if (offset < 0) throw new ValidationException("QUERY_INVALID", "'offset' must not be negative.");
        limit = Math.Clamp(limit, 1, MaxPageSize);
        var (adapter, ep, name) = await ResolveCompanyAsync(companyGuid, ct);

        var cacheKey = q.LedgerStatement ? LedgerStatementKey(companyGuid, q) : null;
        IReadOnlyList<VoucherDetail> cachedRows = [];
        var foundSnapshot = cacheKey != null && offset > 0 && TryGetLedgerStatement(cacheKey, out cachedRows);
        IReadOnlyList<VoucherDetail> ordered;
        if (foundSnapshot)
        {
            ordered = cachedRows!;
        }
        else
        {
            // Summary lists avoid exporting allocations and inventory batches. Only fetch compact
            // ledger/stock names when the caller needs to filter by one of those fields.
            var includeFilterLines = !q.IncludeEntries && (q.Ledger != null || q.StockItem != null);
            IReadOnlyList<VoucherDetail> rows;
            try
            {
                rows = await adapter.ListVoucherDetailsAsync(
                    ep, name, q with { IncludeFilterLines = includeFilterLines }, ct);
                if (!q.IncludeEntries && !includeFilterLines && rows.Any(v => v.Total is null))
                {
                    rows = await adapter.ListVoucherDetailsAsync(ep, name, q with { IncludeEntries = true }, ct);
                }
            }
            catch (OperationCanceledException)
            {
                factory.RecordReadTimeout(ep);
                throw;
            }

            bool Eq(string a, string? b) => string.Equals(a.Trim(), b?.Trim(), StringComparison.OrdinalIgnoreCase);
            IEnumerable<VoucherDetail> f = rows;
            if (q.From is { } fromDate)
            {
                var fromIso = fromDate.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture);
                f = f.Where(v => v.Date.Length >= 10 && string.Compare(v.Date, fromIso, StringComparison.Ordinal) >= 0);
            }
            if (q.To is { } toDate)
            {
                var toIso = toDate.ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture);
                f = f.Where(v => v.Date.Length >= 10 && string.Compare(v.Date, toIso, StringComparison.Ordinal) <= 0);
            }
            if (q.Types is { Count: > 0 }) f = f.Where(v => q.Types.Any(t => Eq(v.VoucherType, t)));
            if (q.Ledger != null) f = f.Where(v => v.Entries.Any(e => Eq(e.Ledger, q.Ledger)) || Eq(v.Party, q.Ledger));
            if (q.StockItem != null) f = f.Where(v => v.Inventory.Any(i => Eq(i.StockItem, q.StockItem)));
            if (q.Guid != null) f = f.Where(v => Eq(v.Guid, q.Guid));
            ordered = f
                .OrderByDescending(v => v.Date, StringComparer.Ordinal)
                .ThenByDescending(v => VoucherOrderNumber(v.Number))
                .ThenByDescending(v => v.Number, StringComparer.OrdinalIgnoreCase)
                .ThenByDescending(v => VoucherOrderNumber(v.MasterId))
                .ToList();
            if (cacheKey != null) StoreLedgerStatement(cacheKey, ordered);
        }

        var page = ordered.Skip(offset).Take(limit)
            .Select(v => q.IncludeEntries ? v : v with { Total = v.Amount, Entries = [], Inventory = [] }).ToList();
        if (cacheKey != null && offset + page.Count >= ordered.Count)
            _ledgerStatementSnapshots.TryRemove(cacheKey, out _);
        return new VoucherPage(page, ordered.Count, limit, offset);
    }

    private static long VoucherOrderNumber(string? raw)
    {
        var trimmed = (raw ?? "").Trim();
        if (long.TryParse(trimmed, out var n)) return n;
        var match = System.Text.RegularExpressions.Regex.Match(trimmed, @"(\d+)$");
        return match.Success && long.TryParse(match.Groups[1].Value, out var tail) ? tail : -1L;
    }

    private static string LedgerStatementKey(string companyGuid, VoucherListQuery q) =>
        JsonSerializer.Serialize(new
        {
            companyGuid,
            q.From,
            q.To,
            q.Types,
            Ledger = q.Ledger?.Trim(),
            StockItem = q.StockItem?.Trim(),
            q.Guid
        });

    private bool TryGetLedgerStatement(string key, out IReadOnlyList<VoucherDetail> rows)
    {
        if (_ledgerStatementSnapshots.TryGetValue(key, out var snapshot))
        {
            if (DateTimeOffset.UtcNow - snapshot.CreatedAt <= LedgerStatementCacheLifetime)
            {
                rows = snapshot.Rows;
                return true;
            }
            _ledgerStatementSnapshots.TryRemove(key, out _);
        }
        rows = [];
        return false;
    }

    private void StoreLedgerStatement(string key, IReadOnlyList<VoucherDetail> rows)
    {
        var now = DateTimeOffset.UtcNow;
        foreach (var (cachedKey, snapshot) in _ledgerStatementSnapshots)
            if (now - snapshot.CreatedAt > LedgerStatementCacheLifetime)
                _ledgerStatementSnapshots.TryRemove(cachedKey, out _);

        if (!_ledgerStatementSnapshots.ContainsKey(key) && _ledgerStatementSnapshots.Count >= MaxLedgerStatementSnapshots)
        {
            var oldest = _ledgerStatementSnapshots.OrderBy(entry => entry.Value.CreatedAt).FirstOrDefault();
            if (oldest.Key != null) _ledgerStatementSnapshots.TryRemove(oldest.Key, out _);
        }
        _ledgerStatementSnapshots[key] = new VoucherSnapshot(now, rows);
    }
}
