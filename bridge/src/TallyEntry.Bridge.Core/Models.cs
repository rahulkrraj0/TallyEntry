namespace TallyEntry.Bridge.Core;

public sealed record TallyEndpoint(string Host, int Port)
{
    public Uri ToUri() => new($"http://{Host}:{Port}/");
    public override string ToString() => $"{Host}:{Port}";
}
public sealed record CompanyInfo(string Guid, string Name);
public sealed record LedgerInfo(string Name, string Parent, decimal OpeningBalance = 0);
public sealed record VoucherInfo(string Guid, string MasterId, string VoucherType, string Number, string Date, bool Cancelled,
                                 string Reference = "", string VchKey = "", string RemoteId = "");
public sealed record VoucherQuery(string? VoucherType, string? Reference, string? Guid, DateOnly? Date = null);

/// <summary>Read model of one voucher ledger line. Amount is always positive; IsDebit carries the side (Tally exports debits as negative).</summary>
public sealed record VoucherEntry(string Ledger, decimal Amount, bool IsDebit, bool HasBillAllocation = false,
                                  IReadOnlyList<VoucherBillAllocation>? BillAllocations = null);
public sealed record VoucherBillAllocation(string Name, string BillType, decimal Amount);
/// <summary>Read model of one stock line. Quantity is positive; IsInward is true for stock coming in (purchases, receipts).</summary>
public sealed record InventoryEntry(string StockItem, string Godown, decimal Quantity, string Unit, decimal Rate, decimal Amount, bool IsInward,
                                    string BatchName = "", string AccountingLedger = "");
public sealed record VoucherInventoryLine(string StockItem, string Godown, decimal Quantity, string Unit, decimal Rate, decimal Amount, bool IsInward,
                                          string BatchName = "", string? AccountingLedger = null);
public sealed record VoucherDetail(string Guid, string MasterId, string VoucherType, string Number, string Date, string Reference, string Party,
                                   string Narration, bool Cancelled, bool Optional, IReadOnlyList<VoucherEntry> Entries, IReadOnlyList<InventoryEntry> Inventory,
                                   decimal? Total = null, string RemoteId = "")
{
    /// <summary>Voucher total = sum of the debit side. Once the lines are dropped from a summary the total is carried in <see cref="Total"/>,
    /// otherwise a list without lines would report every voucher as 0.</summary>
    public decimal Amount => Total ?? Entries.Where(e => e.IsDebit).Sum(e => e.Amount);
}
/// <summary>Read filter for voucher lists. Dates bound the Tally period; everything else is matched by the Bridge on the returned rows.</summary>
public sealed record VoucherListQuery(DateOnly? From, DateOnly? To, IReadOnlyList<string>? Types = null, string? Ledger = null,
                                      string? StockItem = null, string? Guid = null, bool IncludeEntries = false, bool LedgerStatement = false,
                                      bool IncludeFilterLines = false);
public sealed record VoucherPage(IReadOnlyList<VoucherDetail> Vouchers, int Total, int Limit, int Offset);

/// <summary>One readable Tally master type: the Tally collection TYPE, the response element and the fields we FETCH (lower-cased on the wire).</summary>
public sealed record MasterKindInfo(string Kind, string TallyType, string Element, string[] Fields);

public static class MasterKinds
{
    public static readonly IReadOnlyList<MasterKindInfo> All =
    [
        new("group", "Group", "GROUP", ["NAME", "PARENT", "ISREVENUE", "ISDEEMEDPOSITIVE", "AFFECTSGROSSPROFIT", "RESERVEDNAME"]),
        new("ledger", "Ledger", "LEDGER", ["NAME", "PARENT", "OPENINGBALANCE", "CLOSINGBALANCE"]),
        new("stock_group", "Stock Group", "STOCKGROUP", ["NAME", "PARENT"]),
        new("stock_item", "Stock Item", "STOCKITEM", ["NAME", "PARENT", "CATEGORY", "PARTNO", "MAILINGNAME", "HSNDETAILS.HSNCODE", "BASEUNITS", "OPENINGBALANCE", "OPENINGVALUE", "OPENINGRATE", "CLOSINGBALANCE", "CLOSINGVALUE", "CLOSINGRATE"]),
        new("stock_category", "Stock Category", "STOCKCATEGORY", ["NAME"]),
        new("unit", "Unit", "UNIT", ["NAME", "ORIGINALNAME", "ISSIMPLEUNIT", "BASEUNITS", "ADDITIONALUNITS", "CONVERSION", "DECIMALPLACES"]),
        new("godown", "Godown", "GODOWN", ["NAME", "PARENT"]),
        new("cost_centre", "Cost Centre", "COSTCENTRE", ["NAME", "PARENT", "CATEGORY"]),
        new("cost_category", "Cost Category", "COSTCATEGORY", ["NAME", "ALLOCATEREVENUE", "ALLOCATENONREVENUE"]),
        new("voucher_type", "Voucher Type", "VOUCHERTYPE", ["NAME", "PARENT", "NUMBERINGMETHOD", "ISACTIVE"]),
    ];
    public static MasterKindInfo? Find(string? kind) => All.FirstOrDefault(k => string.Equals(k.Kind, kind, StringComparison.OrdinalIgnoreCase));
}

public sealed record LedgerSpec(string Name, string Parent, decimal OpeningBalance = 0, string? BankAccountNumber = null);
public sealed record LedgerUpdateSpec(string TargetName, string? Name = null, string? Parent = null, decimal? OpeningBalance = null);
public sealed record MasterMutationSpec(
    string Kind,
    string? Name = null,
    string? TargetName = null,
    string? Parent = null,
    string? Unit = null,
    string? Category = null,
    decimal? OpeningBalance = null,
    decimal? OpeningRate = null,
    bool? IsSimple = null,
    string? BaseUnit = null,
    bool? AllocateRevenue = null,
    bool? AllocateNonRevenue = null,
    string? OriginalName = null,
    string? AdditionalUnit = null,
    decimal? Conversion = null,
    int? DecimalPlaces = null,
    string? ProductCode = null,
    string? HsnCode = null);
/// <summary>IsParty marks the party (debtor/creditor) line; bill allocations are only valid on that ledger line.</summary>
public sealed record VoucherLine(string Ledger, decimal Amount, bool IsDebit, bool IsParty = false, string? BillRef = null,
                                 IReadOnlyList<VoucherBillAllocation>? BillAllocations = null, bool IsInventoryAccounting = false);
/// <summary>Reference is the internal idempotency marker; purchase vouchers may separately set their voucher number and supplier reference.</summary>
public sealed record VoucherSpec(string VoucherType, DateOnly Date, string Reference, string Narration, IReadOnlyList<VoucherLine> Lines,
                                 bool AutoNumber = false, string? VoucherNumber = null, string? SupplierReference = null,
                                 IReadOnlyList<VoucherInventoryLine>? Inventory = null);

public sealed record ImportResult(int Created, int Altered, int Deleted, int Cancelled, int Errors,
                                  string? LastVoucherId, IReadOnlyList<string> LineErrors)
{
    public bool HasErrors => Errors > 0 || LineErrors.Count > 0;
}

public enum TallyFamily { Unknown, Erp9, Prime }
public sealed record TallyProductInfo(string Raw, TallyFamily Family, Version? Version);
public sealed record Capabilities(bool Xml, bool Json, string AdapterName);
public sealed record ConnectionInfo(TallyEndpoint Endpoint, TallyProductInfo Product, Capabilities Capabilities,
                                    IReadOnlyList<CompanyInfo> Companies);

public enum JobOperation { CreateLedger, UpdateLedger, DeleteLedger, CreateVoucher, UpdateVoucher, CancelVoucher, CreateMaster, UpdateMaster, DeleteMaster, DeleteVoucher }
public enum JobState { Queued, Dispatched, Accepted, Processing, Succeeded, Failed, Uncertain, ManualReview }

public class BridgeException : Exception
{
    public string Code { get; }
    public BridgeException(string code, string message, Exception? inner = null) : base(message, inner) => Code = code;
}
public sealed class TallyRejectedException(string code, string message) : BridgeException(code, message);
public sealed class TallyProtocolException(string code, string message, Exception? inner = null) : BridgeException(code, message, inner);
public sealed class PolicyException(string code, string message) : BridgeException(code, message);
public sealed class ValidationException(string code, string message) : BridgeException(code, message);
public sealed class CompanyException(string code, string message) : BridgeException(code, message);

public enum TransportFailure { ConnectFailed, Timeout, ConnectionLost, HttpError, ResponseTooLarge }
public sealed class TallyTransportException(TransportFailure failure, bool maybeDelivered, string message, Exception? inner = null)
    : BridgeException("TRANSPORT_" + failure.ToString().ToUpperInvariant(), message, inner)
{
    public TransportFailure Failure { get; } = failure;
    /// <summary>True when Tally may already have processed the request. Never auto-resend when true.</summary>
    public bool RequestMaybeDelivered { get; } = maybeDelivered;
}
