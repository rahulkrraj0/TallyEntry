namespace TallyEntry.Bridge.Core;

public interface ITallyProtocolAdapter
{
    string Name { get; }
    Task<IReadOnlyList<CompanyInfo>> ListCompaniesAsync(TallyEndpoint ep, CancellationToken ct);
    Task<IReadOnlyList<LedgerInfo>> ListLedgersAsync(TallyEndpoint ep, string company, CancellationToken ct);
    Task<IReadOnlyList<string>> ListLedgerGroupsAsync(TallyEndpoint ep, string company, CancellationToken ct);
    Task<ImportResult> CreateLedgerAsync(TallyEndpoint ep, string company, LedgerSpec spec, CancellationToken ct);
    Task<ImportResult> UpdateLedgerAsync(TallyEndpoint ep, string company, LedgerUpdateSpec spec, CancellationToken ct);
    Task<ImportResult> DeleteLedgerAsync(TallyEndpoint ep, string company, string name, CancellationToken ct);
    Task<ImportResult> CreateVoucherAsync(TallyEndpoint ep, string company, VoucherSpec spec, string remoteId, CancellationToken ct);
    Task<ImportResult> UpdateVoucherAsync(TallyEndpoint ep, string company, string guid, VoucherSpec spec, CancellationToken ct);
    Task<IReadOnlyList<VoucherInfo>> FindVouchersAsync(TallyEndpoint ep, string company, VoucherQuery q, CancellationToken ct);
    Task<ImportResult> CancelVoucherAsync(TallyEndpoint ep, string company, string voucherType, string guid, CancellationToken ct);
    Task<ImportResult> CreateMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct);
    Task<ImportResult> UpdateMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct);
    Task<ImportResult> DeleteMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct);
    /// <summary>Read-only: every master of one kind (group, stock item, unit ...), optionally evaluated for a period.</summary>
    Task<IReadOnlyList<IReadOnlyDictionary<string, string>>> ListMastersAsync(TallyEndpoint ep, string company, MasterKindInfo kind, DateOnly? from, DateOnly? to, CancellationToken ct);
    /// <summary>Read-only: vouchers in a period with their ledger and stock lines (when asked for).</summary>
    Task<IReadOnlyList<VoucherDetail>> ListVoucherDetailsAsync(TallyEndpoint ep, string company, VoucherListQuery q, CancellationToken ct);
}

public abstract class TallyXmlAdapter(TallyHttpClient http, string name) : ITallyProtocolAdapter
{
    public string Name { get; } = name;

    public async Task<IReadOnlyList<CompanyInfo>> ListCompaniesAsync(TallyEndpoint ep, CancellationToken ct) =>
        TallyResponseParser.ParseCompanies(await http.SendAsync(ep, TallyXmlBuilder.CompanyList(), ct));

    public async Task<IReadOnlyList<LedgerInfo>> ListLedgersAsync(TallyEndpoint ep, string company, CancellationToken ct) =>
        TallyResponseParser.ParseLedgers(await http.SendAsync(ep, TallyXmlBuilder.Ledgers(company), ct));

    public async Task<IReadOnlyList<string>> ListLedgerGroupsAsync(TallyEndpoint ep, string company, CancellationToken ct) =>
        TallyResponseParser.ParseGroups(await http.SendAsync(ep, TallyXmlBuilder.LedgerGroups(company), ct));

    public async Task<ImportResult> CreateLedgerAsync(TallyEndpoint ep, string company, LedgerSpec spec, CancellationToken ct)
    {
        Validators.Ledger(spec);
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.CreateLedger(company, spec), ct));
        if (!r.HasErrors && r.Created == 0 && r.Altered == 1 && r.Deleted == 0 && r.Cancelled == 0
            && !string.IsNullOrWhiteSpace(spec.BankAccountNumber))
        {
            var ledgers = await ListLedgersAsync(ep, company, ct);
            if (ledgers.Any(l => string.Equals(l.Name, spec.Name, StringComparison.OrdinalIgnoreCase)
                                 && string.Equals(l.Parent, spec.Parent, StringComparison.OrdinalIgnoreCase)))
                return r;
        }
        return Accept(r, created: 1);
    }

    public async Task<ImportResult> UpdateLedgerAsync(TallyEndpoint ep, string company, LedgerUpdateSpec spec, CancellationToken ct)
    {
        Validators.LedgerUpdate(spec);
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.UpdateLedger(company, spec), ct));
        return Accept(r, altered: 1);
    }

    public async Task<ImportResult> DeleteLedgerAsync(TallyEndpoint ep, string company, string name, CancellationToken ct)
    {
        Validators.LedgerName(name);
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.DeleteLedger(company, name), ct));
        return Accept(r, deleted: 1);
    }

    public async Task<ImportResult> CreateVoucherAsync(TallyEndpoint ep, string company, VoucherSpec spec, string remoteId, CancellationToken ct)
    {
        Validators.Voucher(spec);
        if (string.IsNullOrWhiteSpace(remoteId))
            throw new ValidationException("VOUCHER_REMOTE_ID_MISSING", "Voucher creation requires a stable import identifier.");
        spec = await ResolveInventoryGodownsAsync(ep, company, spec, ct);
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.CreateVoucher(company, spec, remoteId), ct));
        return Accept(r, created: 1);
    }

    public async Task<ImportResult> UpdateVoucherAsync(TallyEndpoint ep, string company, string guid, VoucherSpec spec, CancellationToken ct)
    {
        Validators.VoucherUpdate(guid, spec);
        var matches = await FindVouchersAsync(ep, company, new VoucherQuery(null, null, guid), ct);
        var existing = matches.SingleOrDefault(v => string.Equals(v.Guid, guid, StringComparison.OrdinalIgnoreCase));
        if (existing == null)
            throw new TallyRejectedException("VOUCHER_NOT_FOUND", "The voucher could not be found in Tally; no update was sent.");
        if (string.IsNullOrWhiteSpace(existing.MasterId))
            throw new TallyRejectedException("VOUCHER_UPDATE_KEY_MISSING", "Tally did not provide the voucher MASTERID; no update was sent to avoid creating a duplicate.");
        var origDate = (existing.Date ?? "").Trim().Replace("-", "");
        if (origDate.Length != 8)
            throw new TallyRejectedException("VOUCHER_UPDATE_KEY_MISSING", "Tally did not provide the voucher date; no update was sent to avoid creating a duplicate.");
        spec = await ResolveInventoryGodownsAsync(ep, company, spec, ct);
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.UpdateVoucher(company, existing, spec), ct));
        if (!r.HasErrors && r.Created > 0)
            throw new TallyRejectedException("TALLY_UPDATE_CREATED_DUPLICATE",
                $"Tally created {r.Created} voucher(s) instead of altering the existing voucher. No automatic deletion was attempted; check Tally for a duplicate.");
        return Accept(r, altered: 1);
    }

    private async Task<VoucherSpec> ResolveInventoryGodownsAsync(TallyEndpoint ep, string company, VoucherSpec spec, CancellationToken ct)
    {
        if (spec.Inventory is not { Count: > 0 } || spec.Inventory.All(line => !string.IsNullOrWhiteSpace(line.Godown)))
            return spec;
        var godowns = await ListMastersAsync(ep, company, MasterKinds.Find("godown")!, null, null, ct);
        var names = godowns.Select(g => g.GetValueOrDefault("name", "").Trim()).Where(n => n.Length > 0).ToList();
        var defaultGodown = names.FirstOrDefault(n => string.Equals(n, "Main Location", StringComparison.OrdinalIgnoreCase))
                            ?? names.FirstOrDefault();
        if (string.IsNullOrWhiteSpace(defaultGodown))
            return spec;
        return spec with
        {
            Inventory = spec.Inventory
                .Select(line => string.IsNullOrWhiteSpace(line.Godown) ? line with { Godown = defaultGodown } : line)
                .ToList(),
        };
    }

    public async Task<ImportResult> CreateMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct)
    {
        Validators.Master(spec, create: true);
        IReadOnlyList<IReadOnlyDictionary<string, string>>? mastersBefore = null;
        if (spec.Kind is "stock_group" or "stock_category" or "stock_item" or "godown")
        {
            var kind = MasterKinds.Find(spec.Kind)!;
            mastersBefore = await ListMastersAsync(ep, company, kind, null, null, ct);
            if (mastersBefore.Any(master => string.Equals(master.GetValueOrDefault("name"), spec.Name, StringComparison.OrdinalIgnoreCase)))
                throw new TallyRejectedException("TALLY_MASTER_ALREADY_EXISTS",
                    $"{kind.Kind.Replace('_', ' ')} '{spec.Name}' already exists. Select it from the list instead of creating it again.");
            if (spec.Kind == "stock_item")
                EnsureUniqueStockPartNo(mastersBefore, spec);
        }
        if (spec.Kind == "unit")
        {
            var units = await ListMastersAsync(ep, company, MasterKinds.Find("unit")!, null, null, ct);
            var unitName = spec.Name!.Trim();
            var existingByName = units.FirstOrDefault(unit =>
                string.Equals(unit.GetValueOrDefault("name", "").Trim(), unitName, StringComparison.OrdinalIgnoreCase));
            if (existingByName is not null)
                throw new TallyRejectedException("TALLY_MASTER_ALREADY_EXISTS",
                    $"Unit '{existingByName.GetValueOrDefault("name", unitName)}' already exists in Tally. Select it instead of creating it again.");
            var nameConflictsWithOriginal = units.FirstOrDefault(unit =>
                string.Equals(unit.GetValueOrDefault("originalname", "").Trim(), unitName, StringComparison.OrdinalIgnoreCase));
            if (nameConflictsWithOriginal is not null)
                throw new TallyRejectedException("TALLY_UNIT_ORIGINAL_NAME_DUPLICATE",
                    $"Unit name '{unitName}' is already used as Original name by unit '{nameConflictsWithOriginal.GetValueOrDefault("name", "")}'.");

            if (spec.IsSimple != false && !string.IsNullOrWhiteSpace(spec.OriginalName))
            {
                var originalName = spec.OriginalName.Trim();
                if (string.Equals(originalName, unitName, StringComparison.OrdinalIgnoreCase))
                    throw new TallyRejectedException("TALLY_UNIT_ORIGINAL_NAME_DUPLICATE",
                        $"Original name cannot be the same as unit name '{unitName}'. Leave Original name blank or enter a unique formal name.");
                var duplicate = units.FirstOrDefault(unit =>
                    string.Equals(unit.GetValueOrDefault("name", "").Trim(), originalName, StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(unit.GetValueOrDefault("originalname", "").Trim(), originalName, StringComparison.OrdinalIgnoreCase));
                if (duplicate is not null)
                    throw new TallyRejectedException("TALLY_UNIT_ORIGINAL_NAME_DUPLICATE",
                        $"Original name '{originalName}' is already used by unit '{duplicate.GetValueOrDefault("name", "")}'. Choose a unique original name.");
            }
        }
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.CreateMaster(company, spec), ct));
        try
        {
            return Accept(r, created: 1);
        }
        catch (TallyRejectedException ex) when (ex.Code == "TALLY_NO_EFFECT" && mastersBefore is not null)
        {
            var after = await ListMastersAsync(ep, company, MasterKinds.Find(spec.Kind)!, null, null, ct);
            if (after.Any(master =>
                    string.Equals(master.GetValueOrDefault("name"), spec.Name, StringComparison.OrdinalIgnoreCase) &&
                    !mastersBefore.Any(previous => string.Equals(previous.GetValueOrDefault("name"), spec.Name, StringComparison.OrdinalIgnoreCase)) &&
                    MasterParentMatches(spec, master.GetValueOrDefault("parent", "")) &&
                    MasterUnitMatches(spec, master.GetValueOrDefault("baseunits", ""))))
                return r;
            throw;
        }
    }

    private static bool MasterParentMatches(MasterMutationSpec spec, string actualParent)
    {
        if (spec.Kind == "stock_category") return true;
        if (string.IsNullOrWhiteSpace(spec.Parent) || string.Equals(spec.Parent.Trim(), "Primary", StringComparison.OrdinalIgnoreCase))
            return string.IsNullOrWhiteSpace(actualParent) || string.Equals(actualParent.Trim(), "Primary", StringComparison.OrdinalIgnoreCase);
        return string.Equals(spec.Parent.Trim(), actualParent.Trim(), StringComparison.OrdinalIgnoreCase);
    }

    private static bool MasterUnitMatches(MasterMutationSpec spec, string actualUnit) =>
        spec.Kind != "stock_item" ||
        string.IsNullOrWhiteSpace(spec.Unit) ||
        string.Equals(spec.Unit.Trim(), actualUnit.Trim(), StringComparison.OrdinalIgnoreCase);

    public async Task<ImportResult> UpdateMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct)
    {
        Validators.Master(spec, create: false);
        if (spec.Kind == "stock_item" && !string.IsNullOrWhiteSpace(spec.ProductCode))
        {
            var existing = await ListMastersAsync(ep, company, MasterKinds.Find("stock_item")!, null, null, ct);
            EnsureUniqueStockPartNo(existing, spec);
        }
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.UpdateMaster(company, spec), ct));
        return Accept(r, altered: 1);
    }

    private static void EnsureUniqueStockPartNo(IReadOnlyList<IReadOnlyDictionary<string, string>> items, MasterMutationSpec spec)
    {
        if (string.IsNullOrWhiteSpace(spec.ProductCode)) return;
        var partNo = spec.ProductCode.Trim();
        var duplicate = items.FirstOrDefault(item =>
            (string.IsNullOrWhiteSpace(spec.TargetName) ||
             !string.Equals(item.GetValueOrDefault("name", "").Trim(), spec.TargetName.Trim(), StringComparison.OrdinalIgnoreCase)) &&
            (string.Equals(item.GetValueOrDefault("partno", "").Trim(), partNo, StringComparison.OrdinalIgnoreCase) ||
             string.Equals(item.GetValueOrDefault("mailingname", "").Trim(), partNo, StringComparison.OrdinalIgnoreCase)));
        if (duplicate is not null)
            throw new TallyRejectedException(
                "TALLY_STOCK_PARTNO_DUPLICATE",
                $"Part number / product code '{partNo}' is already used by stock item '{duplicate.GetValueOrDefault("name", "")}' in Tally. Leave Product code blank, enter a unique code, or enter it in HSN code instead.");
    }

    public async Task<ImportResult> DeleteMasterAsync(TallyEndpoint ep, string company, MasterMutationSpec spec, CancellationToken ct)
    {
        Validators.MasterDelete(spec);
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.DeleteMaster(company, spec), ct));
        return Accept(r, deleted: 1);
    }

    public async Task<IReadOnlyList<VoucherInfo>> FindVouchersAsync(TallyEndpoint ep, string company, VoucherQuery q, CancellationToken ct) =>
        TallyResponseParser.ParseVouchers(await http.SendAsync(ep, TallyXmlBuilder.FindVouchers(company, q), ct));

    public async Task<ImportResult> CancelVoucherAsync(TallyEndpoint ep, string company, string voucherType, string guid, CancellationToken ct)
    {
        var existing = (await FindVouchersAsync(ep, company, new VoucherQuery(null, null, guid), ct))
            .FirstOrDefault(v => string.Equals(v.Guid, guid, StringComparison.OrdinalIgnoreCase));
        var r = TallyResponseParser.ParseImport(await http.SendAsync(ep, TallyXmlBuilder.CancelVoucher(company, voucherType, guid, existing?.Date), ct));
        return Accept(r, cancelled: 1);
    }

    public async Task<IReadOnlyList<IReadOnlyDictionary<string, string>>> ListMastersAsync(TallyEndpoint ep, string company, MasterKindInfo kind, DateOnly? from, DateOnly? to, CancellationToken ct) =>
        TallyResponseParser.ParseMasters(await http.SendAsync(ep, TallyXmlBuilder.Masters(company, kind, from, to), ct), kind);

    public async Task<IReadOnlyList<VoucherDetail>> ListVoucherDetailsAsync(TallyEndpoint ep, string company, VoucherListQuery q, CancellationToken ct) =>
        TallyResponseParser.ParseVoucherDetails(await http.SendAsync(ep, TallyXmlBuilder.VoucherDetails(company, q), ct));

    /// <summary>HTTP 200 is not accounting success: require zero errors and the exact expected effect.</summary>
    private static ImportResult Accept(ImportResult r, int created = 0, int altered = 0, int deleted = 0, int cancelled = 0)
    {
        if (r.HasErrors)
            throw new TallyRejectedException("TALLY_VALIDATION_ERROR", r.LineErrors.Count > 0 ? string.Join("; ", r.LineErrors) : $"Tally reported {r.Errors} error(s).");
        if (r.Created != created || r.Altered != altered || r.Deleted != deleted || r.Cancelled != cancelled)
            throw new TallyRejectedException("TALLY_NO_EFFECT", $"Expected created={created}/altered={altered}/deleted={deleted}/cancelled={cancelled} but Tally reported created={r.Created}/altered={r.Altered}/deleted={r.Deleted}/cancelled={r.Cancelled}.");
        return r;
    }
}

public sealed class TallyErp9XmlAdapter(TallyHttpClient http) : TallyXmlAdapter(http, nameof(TallyErp9XmlAdapter));
public sealed class TallyPrimeXmlAdapter(TallyHttpClient http) : TallyXmlAdapter(http, nameof(TallyPrimeXmlAdapter));

/// <summary>Detects product/version/companies over XML (the common baseline) and returns the matching adapter.</summary>
public class AdapterFactory(TallyHttpClient http, IReadOnlyDictionary<TallyEndpoint, string>? productHints = null)
{
    internal bool IsCoolingDown(TallyEndpoint ep) => http.IsCoolingDown(ep);
    internal void EnsureReadAvailable(TallyEndpoint ep) => http.EnsureNotCoolingDown(ep);
    internal void RecordReadTimeout(TallyEndpoint ep) => http.RecordTimeout(ep);

    public virtual async Task<(ITallyProtocolAdapter Adapter, ConnectionInfo Info)> ResolveAsync(TallyEndpoint ep, CancellationToken ct)
    {
        var xml = await http.SendAsync(ep, TallyXmlBuilder.CompanyList(), ct);
        var doc = TallyResponseParser.Load(xml);
        var companies = TallyResponseParser.ParseCompanies(xml);
        var raw = TallyResponseParser.ParseProduct(doc);
        // Some Tally builds do not report their product in this reply: fall back to what the admin declared for this endpoint.
        if (string.IsNullOrWhiteSpace(raw) && productHints != null && productHints.TryGetValue(ep, out var hint)) raw = hint;
        var product = ProductParser.Parse(raw);
        var caps = CapabilityRegistry.Resolve(product);
        if (!caps.Xml) throw new BridgeException("TALLY_UNSUPPORTED_PRODUCT", $"Endpoint {ep} did not identify as a supported Tally product ('{product.Raw}'). If it does not report its product, declare it for this endpoint (Product setting).");
        ITallyProtocolAdapter adapter = product.Family == TallyFamily.Erp9 ? new TallyErp9XmlAdapter(http) : new TallyPrimeXmlAdapter(http);
        return (adapter, new ConnectionInfo(ep, product, caps, companies));
    }
}
