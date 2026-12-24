using System.Globalization;
using System.Text.RegularExpressions;
using System.Xml;
using System.Xml.Linq;

namespace TallyEntry.Bridge.Core;

public static class Validators
{
    private static void Text(string? v, string field)
    {
        if (string.IsNullOrWhiteSpace(v)) throw new ValidationException("VALIDATION_REQUIRED", $"{field} is required.");
        try { XmlConvert.VerifyXmlChars(v); } catch (XmlException) { throw new ValidationException("VALIDATION_BAD_CHARS", $"{field} contains invalid characters."); }
    }
    public static void LedgerName(string name) => Text(name, "Ledger name");
    public static void Ledger(LedgerSpec s)
    {
        LedgerName(s.Name);
        Text(s.Parent, "Parent group");
        if (s.BankAccountNumber != null && !Regex.IsMatch(s.BankAccountNumber, @"^\d{6,20}$"))
            throw new ValidationException("VALIDATION_ACCOUNT_NUMBER", "Bank account number must contain 6 to 20 digits.");
    }
    public static void LedgerUpdate(LedgerUpdateSpec s)
    {
        LedgerName(s.TargetName);
        if (s.Name != null) LedgerName(s.Name);
        if (s.Parent != null) Text(s.Parent, "Parent group");
        if (s.Name == null && s.Parent == null && s.OpeningBalance == null)
            throw new ValidationException("VALIDATION_REQUIRED", "At least one ledger field must be changed.");
    }
    public static void Voucher(VoucherSpec v)
    {
        Text(v.VoucherType, "Voucher type");
        Text(v.Reference, "Reference (needed for idempotent reconciliation)");
        if (v.VoucherNumber != null) Text(v.VoucherNumber, "Voucher number");
        if (v.SupplierReference != null) Text(v.SupplierReference, "Supplier reference");
        if (v.AutoNumber && v.VoucherNumber != null)
            throw new ValidationException("VALIDATION_VOUCHER_NUMBER", "A manual voucher number cannot be supplied when Tally auto-numbering is enabled.");
        if (v.Narration != null) try { XmlConvert.VerifyXmlChars(v.Narration); } catch (XmlException) { throw new ValidationException("VALIDATION_BAD_CHARS", "Narration contains invalid characters."); }
        if (v.Lines.Count < 2) throw new ValidationException("VALIDATION_LINES", "A voucher needs at least two ledger lines.");
        foreach (var l in v.Lines)
        {
            Text(l.Ledger, "Ledger name");
            if (l.Amount <= 0) throw new ValidationException("VALIDATION_AMOUNT", "Line amounts must be positive.");
            if (decimal.Round(l.Amount, 2) != l.Amount) throw new ValidationException("VALIDATION_PRECISION", "Amounts support at most 2 decimals.");
        }
        if (v.Lines.Count(l => l.IsParty) > 1) throw new ValidationException("VALIDATION_PARTY", "A voucher can have only one party ledger line.");
        if (v.Lines.Any(l => l.IsInventoryAccounting && l.IsParty))
            throw new ValidationException("VALIDATION_INVENTORY_ACCOUNTING", "An inventory accounting ledger cannot be the party ledger.");
        foreach (var l in v.Lines.Where(l => l.BillRef != null || l.BillAllocations?.Count > 0))
        {
            if (!l.IsParty) throw new ValidationException("VALIDATION_BILLREF", "A bill reference is only allowed on the party ledger line.");
            if (l.BillRef != null) Text(l.BillRef, "Bill reference");
            foreach (var allocation in l.BillAllocations ?? [])
            {
                Text(allocation.Name, "Bill reference");
                Text(allocation.BillType, "Bill type");
                if (allocation.Amount <= 0 || decimal.Round(allocation.Amount, 2) != allocation.Amount)
                    throw new ValidationException("VALIDATION_BILLREF", "Bill allocation amounts must be positive and support at most 2 decimals.");
            }
            if (l.BillAllocations is { Count: > 0 } && l.BillAllocations.Sum(a => a.Amount) != l.Amount)
                throw new ValidationException("VALIDATION_BILLREF", "Bill allocation amounts must equal the party ledger line amount.");
        }
        foreach (var line in v.Inventory ?? [])
        {
            Text(line.StockItem, "Stock item");
            if (!string.IsNullOrWhiteSpace(line.Godown)) Text(line.Godown, "Godown");
            if (!string.IsNullOrWhiteSpace(line.BatchName)) Text(line.BatchName, "Batch name");
            if (!string.IsNullOrWhiteSpace(line.Unit)) Text(line.Unit, "Unit");
            if (!string.IsNullOrWhiteSpace(line.AccountingLedger)) Text(line.AccountingLedger, "Inventory accounting ledger");
            if (line.Quantity <= 0 || line.Rate < 0 || line.Amount <= 0)
                throw new ValidationException("VALIDATION_INVENTORY", "Inventory quantity and amount must be positive and rate cannot be negative.");
            if (decimal.Round(line.Quantity, 4) != line.Quantity || decimal.Round(line.Rate, 4) != line.Rate)
                throw new ValidationException("VALIDATION_PRECISION", "Inventory quantities and rates support at most 4 decimals.");
            if (decimal.Round(line.Amount, 2) != line.Amount) throw new ValidationException("VALIDATION_PRECISION", "Inventory amounts support at most 2 decimals.");
        }
        var dr = v.Lines.Where(l => l.IsDebit).Sum(l => l.Amount);
        var cr = v.Lines.Where(l => !l.IsDebit).Sum(l => l.Amount);
        if (dr != cr) throw new ValidationException("VALIDATION_UNBALANCED", $"Debit {dr:0.00} does not equal credit {cr:0.00}.");
    }
    public static void VoucherUpdate(string guid, VoucherSpec v)
    {
        Text(guid, "Voucher GUID");
        Voucher(v);
    }
    public static void Master(MasterMutationSpec s, bool create)
    {
        Text(s.Name ?? (create ? null : s.TargetName), "Master name");
        if (!create) Text(s.TargetName, "Target master name");
        var supported = s.Kind is "group" or "stock_group" or "stock_item" or "stock_category" or "unit" or "godown" or "cost_centre" or "cost_category";
        if (!supported) throw new ValidationException("MASTER_KIND_NOT_SUPPORTED", $"Master kind '{s.Kind}' cannot be changed.");
        var rootGroup = create && s.Kind == "group" && string.IsNullOrWhiteSpace(s.Parent);
        var rootStockGroup = create && s.Kind == "stock_group" &&
            (string.IsNullOrWhiteSpace(s.Parent) || string.Equals(s.Parent.Trim(), "Primary", StringComparison.OrdinalIgnoreCase));
        var rootStockCategory = create && s.Kind == "stock_category" &&
            (string.IsNullOrWhiteSpace(s.Parent) || string.Equals(s.Parent.Trim(), "Primary", StringComparison.OrdinalIgnoreCase));
        var rootStockItem = create && s.Kind == "stock_item" &&
            (string.IsNullOrWhiteSpace(s.Parent) || string.Equals(s.Parent.Trim(), "Primary", StringComparison.OrdinalIgnoreCase));
        if (s.Name != null) Text(s.Name, "Master name");
        if (s.Parent != null && !rootGroup && !rootStockGroup && !rootStockCategory && !rootStockItem)
            Text(s.Parent, "Parent");
        if (s.Unit != null) Text(s.Unit, "Unit");
        if (!string.IsNullOrWhiteSpace(s.Category)) Text(s.Category, "Category");
        if (!string.IsNullOrWhiteSpace(s.ProductCode))
        {
            if (s.Kind != "stock_item")
                throw new ValidationException("VALIDATION_PRODUCT_CODE", "Product code is only supported for stock items.");
            Text(s.ProductCode, "Product code");
        }
        if (!string.IsNullOrWhiteSpace(s.HsnCode))
        {
            if (s.Kind != "stock_item")
                throw new ValidationException("VALIDATION_HSN_CODE", "HSN code is only supported for stock items.");
            Text(s.HsnCode, "HSN code");
        }
        if (s.BaseUnit != null && !(create && s.Kind == "unit" && s.IsSimple != false))
            Text(s.BaseUnit, "Base unit");
        if (s.Kind == "unit" && !string.IsNullOrWhiteSpace(s.OriginalName)) Text(s.OriginalName, "Original unit name");
        if (s.Kind == "unit" && s.AdditionalUnit != null && !(create && s.IsSimple != false))
            Text(s.AdditionalUnit, "Additional unit");
        if (create && s.Kind == "unit")
        {
            if (s.IsSimple == false)
            {
                Text(s.BaseUnit, "Base unit");
                Text(s.AdditionalUnit, "Additional unit");
                if (s.Conversion is null or <= 0)
                    throw new ValidationException("VALIDATION_AMOUNT", "Conversion must be greater than zero for a compound unit.");
            }
            else if (s.DecimalPlaces is < 0)
                throw new ValidationException("VALIDATION_PRECISION", "Decimal places cannot be negative.");
        }
        if (create && s.Kind is not ("unit" or "cost_category" or "stock_group" or "stock_category" or "stock_item") && !rootGroup && string.IsNullOrWhiteSpace(s.Parent))
            throw new ValidationException("VALIDATION_REQUIRED", "Parent is required for this master.");
        if (create && s.Kind == "stock_item" && string.IsNullOrWhiteSpace(s.Unit))
            throw new ValidationException("VALIDATION_REQUIRED", "Unit is required for a stock item.");
        if (!create && s.Name == null && s.Parent == null && s.Unit == null && s.Category == null &&
            s.OpeningBalance == null && s.OpeningRate == null && s.IsSimple == null && s.BaseUnit == null &&
            s.OriginalName == null && s.AdditionalUnit == null && s.Conversion == null && s.DecimalPlaces == null && s.ProductCode == null && s.HsnCode == null)
            throw new ValidationException("VALIDATION_REQUIRED", "At least one master field must be changed.");
        if (s.OpeningRate < 0) throw new ValidationException("VALIDATION_AMOUNT", "Opening rate cannot be negative.");
    }
    public static void MasterDelete(MasterMutationSpec s)
    {
        if (s.Kind is not ("group" or "stock_group" or "stock_category" or "stock_item" or "unit" or "godown" or "cost_centre" or "cost_category"))
            throw new ValidationException("MASTER_KIND_NOT_SUPPORTED", $"Master kind '{s.Kind}' cannot be deleted.");
        Text(s.TargetName, "Target master name");
    }
}

public static class TallyXmlBuilder
{
    private static string BuildVoucherImport(string company, XElement voucher)
    {
        return Build("Import", "Data", "Vouchers", company, null, voucher, udfNamespace: true, includeExportFormat: false);
    }

    private static string Build(string request, string type, string id, string? company,
                                IEnumerable<(string, string)>? vars = null, XElement? message = null, XElement? tdl = null,
                                bool udfNamespace = false, bool includeExportFormat = true)
    {
        var statics = new XElement("STATICVARIABLES");
        if (includeExportFormat) statics.Add(new XElement("SVEXPORTFORMAT", "$$SysName:XML"));
        if (company != null) statics.Add(new XElement("SVCURRENTCOMPANY", company));
        if (vars != null) foreach (var (k, v) in vars) statics.Add(new XElement(k, v));
        var desc = new XElement("DESC", statics); if (tdl != null) desc.Add(tdl);
        var body = new XElement("BODY", desc);
        if (message != null)
        {
            var tallyMessage = new XElement("TALLYMESSAGE");
            if (udfNamespace) tallyMessage.Add(new XAttribute(XNamespace.Xmlns + "UDF", "TallyUDF"));
            tallyMessage.Add(new XElement(message));
            body.Add(new XElement("DATA", tallyMessage));
        }
        var doc = new XDocument(new XElement("ENVELOPE",
            new XElement("HEADER", new XElement("VERSION", "1"), new XElement("TALLYREQUEST", request), new XElement("TYPE", type), new XElement("ID", id)),
            body));
        return doc.ToString(SaveOptions.DisableFormatting);
    }

    /// <summary>
    /// Lists the companies currently loaded in Tally with NAME and GUID. Real Tally's built-in "List of Companies" collection returns
    /// only NAME, no GUID, so the inline TDL collection FETCHes both fields explicitly.
    /// </summary>
    public static string CompanyList()
    {
        var tdl = new XElement("TDL", new XElement("TDLMESSAGE",
            new XElement("COLLECTION", new XAttribute("NAME", "TECompanyList"), new XAttribute("ISMODIFY", "No"),
                new XElement("TYPE", "Company"),
                new XElement("FETCH", "NAME, GUID"))));
        return Build("Export", "Collection", "TECompanyList", null, null, null, tdl);
    }
    public static string Ledgers(string company)
    {
        var tdl = new XElement("TDL", new XElement("TDLMESSAGE",
            new XElement("COLLECTION", new XAttribute("NAME", "TELedgerList"), new XAttribute("ISMODIFY", "No"),
                new XElement("TYPE", "Ledger"),
                new XElement("FETCH", "NAME, PARENT, OPENINGBALANCE"))));
        return Build("Export", "Collection", "TELedgerList", company, null, null, tdl);
    }
    public static string LedgerGroups(string company)
    {
        var tdl = new XElement("TDL", new XElement("TDLMESSAGE",
            new XElement("COLLECTION", new XAttribute("NAME", "TELedgerGroups"), new XAttribute("ISMODIFY", "No"),
                new XElement("TYPE", "Group"),
                new XElement("FETCH", "NAME"))));
        return Build("Export", "Collection", "TELedgerGroups", company, null, null, tdl);
    }

    public static string CreateLedger(string company, LedgerSpec s)
    {
        var ledger = new XElement("LEDGER", new XAttribute("NAME", s.Name), new XAttribute("ACTION", "Create"),
            new XElement("NAME", s.Name), new XElement("PARENT", s.Parent));
        if (s.OpeningBalance != 0)
            ledger.Add(new XElement("OPENINGBALANCE", s.OpeningBalance.ToString(CultureInfo.InvariantCulture)));
        if (!string.IsNullOrWhiteSpace(s.BankAccountNumber))
            ledger.Add(new XElement("BANKDETAILS.LIST", new XElement("BANKACCOUNTNUMBER", s.BankAccountNumber)));
        return Build("Import", "Data", "All Masters", company, null, ledger);
    }
    public static string UpdateLedger(string company, LedgerUpdateSpec s)
    {
        var ledger = new XElement("LEDGER", new XAttribute("NAME", s.TargetName), new XAttribute("ACTION", "Alter"),
            new XElement("NAME", s.Name ?? s.TargetName));
        if (s.Parent != null) ledger.Add(new XElement("PARENT", s.Parent));
        if (s.OpeningBalance != null)
            ledger.Add(new XElement("OPENINGBALANCE", s.OpeningBalance.Value.ToString(CultureInfo.InvariantCulture)));
        return Build("Import", "Data", "All Masters", company, null, ledger);
    }
    public static string DeleteLedger(string company, string name) =>
        Build("Import", "Data", "All Masters", company, null,
            new XElement("LEDGER", new XAttribute("NAME", name), new XAttribute("ACTION", "Delete"),
                new XElement("NAME", name)));

    private static readonly IReadOnlyDictionary<string, string> MasterElements = new Dictionary<string, string>
    {
        ["group"] = "GROUP",
        ["stock_group"] = "STOCKGROUP",
        ["stock_item"] = "STOCKITEM",
        ["stock_category"] = "STOCKCATEGORY",
        ["unit"] = "UNIT",
        ["godown"] = "GODOWN",
        ["cost_centre"] = "COSTCENTRE",
        ["cost_category"] = "COSTCATEGORY",
    };

    private static XElement MasterMessage(MasterMutationSpec s, string action)
    {
        if (!MasterElements.TryGetValue(s.Kind, out var element))
            throw new ValidationException("MASTER_KIND_NOT_SUPPORTED", $"Master kind '{s.Kind}' cannot be changed.");
        var target = action == "Create" ? s.Name! : s.TargetName!;
        var message = new XElement(element, new XAttribute("NAME", target), new XAttribute("ACTION", action));
        if (action == "Delete")
        {
            message.Add(new XElement("NAME", target));
            return message;
        }
        if (action == "Create" || s.Name != null) message.Add(new XElement("NAME", s.Name ?? target));
        var primaryGroup = s.Kind == "group" && string.Equals(s.Parent?.Trim(), "Primary", StringComparison.OrdinalIgnoreCase);
        if (primaryGroup || (s.Kind == "group" && action == "Create" && string.IsNullOrWhiteSpace(s.Parent)))
            message.Add(new XElement("PARENT"));
        else if (s.Kind == "stock_item" && action == "Create")
            message.Add(new XElement("PARENT",
                string.IsNullOrWhiteSpace(s.Parent) || string.Equals(s.Parent.Trim(), "Primary", StringComparison.OrdinalIgnoreCase)
                    ? ""
                    : s.Parent));
        else if (s.Parent != null && !(s.Kind is "stock_group" or "stock_item" && action == "Create" && (string.IsNullOrWhiteSpace(s.Parent) || string.Equals(s.Parent.Trim(), "Primary", StringComparison.OrdinalIgnoreCase))))
            message.Add(new XElement("PARENT", s.Parent));
        if (!string.IsNullOrWhiteSpace(s.Category)) message.Add(new XElement("CATEGORY", s.Category));
        if (s.Kind == "stock_item")
        {
            if (!string.IsNullOrWhiteSpace(s.ProductCode)) message.Add(new XElement("PARTNO", s.ProductCode.Trim()));
            if (!string.IsNullOrWhiteSpace(s.HsnCode))
                message.Add(new XElement("HSNDETAILS.LIST",
                    new XElement("APPLICABLEFROM", "20250401"),
                    new XElement("HSNCODE", s.HsnCode.Trim()),
                    new XElement("SRCOFHSNDETAILS", "Specify Details Here")));
            if (s.Unit != null) message.Add(new XElement("BASEUNITS", s.Unit));
            if (s.OpeningBalance != null && (action != "Create" || s.OpeningBalance.Value != 0m))
            {
                var quantity = s.OpeningBalance.Value.ToString(CultureInfo.InvariantCulture);
                message.Add(new XElement("OPENINGBALANCE", s.Unit is { Length: > 0 } ? $"{quantity} {s.Unit}" : quantity));
                if (s.OpeningRate is not null)
                {
                    var value = (s.OpeningBalance.Value * s.OpeningRate.Value).ToString(CultureInfo.InvariantCulture);
                    message.Add(new XElement("OPENINGVALUE", value));
                    message.Add(new XElement("OPENINGRATE", $"{s.OpeningRate.Value.ToString(CultureInfo.InvariantCulture)}/{s.Unit}"));
                }
            }
        }
        if (s.Kind == "unit")
        {
            if (s.IsSimple is not null) message.Add(new XElement("ISSIMPLEUNIT", s.IsSimple.Value ? "Yes" : "No"));
            if (s.BaseUnit != null) message.Add(new XElement("BASEUNITS", s.BaseUnit));
            if (s.AdditionalUnit != null) message.Add(new XElement("ADDITIONALUNITS", s.AdditionalUnit));
            if (s.Conversion != null) message.Add(new XElement("CONVERSION", s.Conversion.Value.ToString(CultureInfo.InvariantCulture)));
            if (s.DecimalPlaces != null) message.Add(new XElement("DECIMALPLACES", s.DecimalPlaces.Value.ToString(CultureInfo.InvariantCulture)));
            if (s.OriginalName != null) message.Add(new XElement("ORIGINALNAME", s.OriginalName));
        }
        if (s.Kind == "cost_category")
        {
            if (s.AllocateRevenue is not null) message.Add(new XElement("ALLOCATEREVENUE", s.AllocateRevenue.Value ? "Yes" : "No"));
            if (s.AllocateNonRevenue is not null) message.Add(new XElement("ALLOCATENONREVENUE", s.AllocateNonRevenue.Value ? "Yes" : "No"));
        }
        return message;
    }

    public static string CreateMaster(string company, MasterMutationSpec s) =>
        s.Kind == "group"
            ? BuildGroupCreate(s)
            : s.Kind == "stock_group"
                ? BuildStockGroupCreate(s)
            : s.Kind == "stock_category"
                ? BuildStockCategoryCreate(s)
            : s.Kind == "unit"
                ? BuildUnitCreate(s)
            : Build("Import", "Data", "All Masters", company, null, MasterMessage(s, "Create"));

    private static string BuildStockGroupCreate(MasterMutationSpec s)
    {
        var stockGroup = new XElement("STOCKGROUP", new XAttribute("Action", "Create"),
            new XElement("NAME", s.Name));
        if (!string.IsNullOrWhiteSpace(s.Parent) &&
            !string.Equals(s.Parent.Trim(), "Primary", StringComparison.OrdinalIgnoreCase))
            stockGroup.Add(new XElement("PARENT", s.Parent));
        var request = new XElement("IMPORTDATA",
            new XElement("REQUESTDESC", new XElement("REPORTNAME", "All Masters")),
            new XElement("REQUESTDATA",
                new XElement("TALLYMESSAGE", new XAttribute(XNamespace.Xmlns + "UDF", "TallyUDF"), stockGroup)));
        return new XDocument(new XElement("ENVELOPE",
            new XElement("HEADER", new XElement("TALLYREQUEST", "Import Data")),
            new XElement("BODY", request))).ToString(SaveOptions.DisableFormatting);
    }

    private static string BuildStockCategoryCreate(MasterMutationSpec s)
    {
        var category = new XElement("STOCKCATEGORY", new XAttribute("Action", "Create"),
            new XElement("NAME", s.Name),
            new XElement("PARENT",
                string.Equals(s.Parent?.Trim(), "Primary", StringComparison.OrdinalIgnoreCase) ? "" : s.Parent ?? ""));
        var request = new XElement("IMPORTDATA",
            new XElement("REQUESTDESC", new XElement("REPORTNAME", "All Masters")),
            new XElement("REQUESTDATA",
                new XElement("TALLYMESSAGE", new XAttribute(XNamespace.Xmlns + "UDF", "TallyUDF"), category)));
        return new XDocument(new XElement("ENVELOPE",
            new XElement("HEADER", new XElement("TALLYREQUEST", "Import Data")),
            new XElement("BODY", request))).ToString(SaveOptions.DisableFormatting);
    }

    private static string BuildUnitCreate(MasterMutationSpec s)
    {
        var isSimple = s.IsSimple != false;
        var unit = new XElement("UNIT", new XAttribute("NAME", s.Name!), new XAttribute("Action", "Create"),
            new XElement("NAME", s.Name),
            new XElement("ISSIMPLEUNIT", isSimple ? "Yes" : "No"));
        if (isSimple)
        {
            if (!string.IsNullOrWhiteSpace(s.OriginalName))
                unit.Add(new XElement("ORIGINALNAME", s.OriginalName.Trim()));
            unit.Add(new XElement("DECIMALPLACES", (s.DecimalPlaces ?? 0).ToString(CultureInfo.InvariantCulture)));
        }
        else
        {
            unit.Add(new XElement("BASEUNITS", s.BaseUnit));
            unit.Add(new XElement("ADDITIONALUNITS", s.AdditionalUnit));
            unit.Add(new XElement("CONVERSION", s.Conversion!.Value.ToString(CultureInfo.InvariantCulture)));
        }
        var request = new XElement("IMPORTDATA",
            new XElement("REQUESTDESC", new XElement("REPORTNAME", "All Masters")),
            new XElement("REQUESTDATA",
                new XElement("TALLYMESSAGE", new XAttribute(XNamespace.Xmlns + "UDF", "TallyUDF"), unit)));
        return new XDocument(new XElement("ENVELOPE",
            new XElement("HEADER", new XElement("TALLYREQUEST", "Import Data")),
            new XElement("BODY", request))).ToString(SaveOptions.DisableFormatting);
    }

    private static string BuildGroupCreate(MasterMutationSpec s)
    {
        var group = new XElement("GROUP", new XAttribute("Action", "Create"),
            new XElement("NAME", s.Name),
            new XElement("PARENT", string.Equals(s.Parent?.Trim(), "Primary", StringComparison.OrdinalIgnoreCase) ? "" : s.Parent ?? ""));
        var request = new XElement("IMPORTDATA",
            new XElement("REQUESTDESC",
                new XElement("REPORTNAME", "All Masters")),
            new XElement("REQUESTDATA",
                new XElement("TALLYMESSAGE",
                    new XAttribute(XNamespace.Xmlns + "UDF", "TallyUDF"),
                    group)));
        return new XDocument(new XElement("ENVELOPE",
            new XElement("HEADER", new XElement("TALLYREQUEST", "Import Data")),
            new XElement("BODY", request))).ToString(SaveOptions.DisableFormatting);
    }

    public static string UpdateMaster(string company, MasterMutationSpec s) =>
        Build("Import", "Data", "All Masters", company, null, MasterMessage(s, "Alter"));

    public static string DeleteMaster(string company, MasterMutationSpec s) =>
        Build("Import", "Data", "All Masters", company, null, MasterMessage(s, "Delete"));

    public static string CreateVoucher(string company, VoucherSpec s, string? remoteId = null)
    {
        var hasInventory = s.Inventory is { Count: > 0 };
        var voucherView = hasInventory ? "Invoice Voucher View" : "Accounting Voucher View";
        var v = new XElement("VOUCHER", new XAttribute("VCHTYPE", s.VoucherType), new XAttribute("ACTION", "Create"),
            new XAttribute("OBJVIEW", voucherView),
            new XElement("DATE", s.Date.ToString("yyyyMMdd", CultureInfo.InvariantCulture)),
            new XElement("EFFECTIVEDATE", s.Date.ToString("yyyyMMdd", CultureInfo.InvariantCulture)),
            new XElement("VOUCHERTYPENAME", s.VoucherType));
        if (!string.IsNullOrWhiteSpace(remoteId)) v.SetAttributeValue("REMOTEID", remoteId);
        // The voucher number is ours; REFERENCE on a purchase is the seller's invoice/reference number.
        if (!s.AutoNumber) v.Add(new XElement("VOUCHERNUMBER", s.VoucherNumber ?? s.Reference));
        v.Add(new XElement("REFERENCE", s.SupplierReference ?? s.Reference));
        var party = s.Lines.FirstOrDefault(l => l.IsParty);
        if (party != null) v.Add(new XElement("PARTYLEDGERNAME", party.Ledger));
        v.Add(new XElement("PERSISTEDVIEW", voucherView));
        if (hasInventory) v.Add(new XElement("ISINVOICE", "Yes"));
        v.Add(new XElement("NARRATION", s.Narration ?? ""));
        var inventory = s.Inventory ?? [];
        var ledgerElement = hasInventory ? "LEDGERENTRIES.LIST" : "ALLLEDGERENTRIES.LIST";
        var inventoryAccountingTotals = inventory
            .Where(line => !string.IsNullOrWhiteSpace(line.AccountingLedger))
            .GroupBy(line => (Ledger: line.AccountingLedger!.Trim().ToUpperInvariant(), Debit: line.IsInward))
            .ToDictionary(group => group.Key, group => group.Sum(line => line.Amount));
        var sourceAccountingTotals = s.Lines
            .Where(line => line.IsInventoryAccounting)
            .GroupBy(line => (Ledger: line.Ledger.Trim().ToUpperInvariant(), Debit: line.IsDebit))
            .ToDictionary(group => group.Key, group => group.Sum(line => line.Amount));
        if (inventoryAccountingTotals.Count != sourceAccountingTotals.Count ||
            inventoryAccountingTotals.Any(pair => !sourceAccountingTotals.TryGetValue(pair.Key, out var amount) || amount != pair.Value))
            throw new ValidationException("VALIDATION_INVENTORY_ACCOUNTING",
                "Inventory accounting allocations must match the marked ledger lines in amount and debit/credit direction.");
        // In Tally's Invoice Voucher View, the party ledger must lead LEDGERENTRIES.LIST or Tally replaces the first ledger with the party total and drops PARTYLEDGERNAME.
        foreach (var l in s.Lines.Where(line => !line.IsInventoryAccounting).OrderByDescending(line => line.IsParty))
        {
            // Tally convention: debit amounts negative, credit positive. Decimal formatting is culture-invariant.
            var amount = (l.IsDebit ? -l.Amount : l.Amount).ToString("0.00", CultureInfo.InvariantCulture);
            var e = new XElement(ledgerElement,
                new XElement("LEDGERNAME", l.Ledger),
                new XElement("ISDEEMEDPOSITIVE", l.IsDebit ? "Yes" : "No"),
                new XElement("ISPARTYLEDGER", l.IsParty ? "Yes" : "No"),
                new XElement("AMOUNT", amount));
            if (l.BillAllocations is { Count: > 0 })
            {
                foreach (var allocation in l.BillAllocations)
                {
                    var allocationAmount = (l.IsDebit ? -allocation.Amount : allocation.Amount).ToString("0.00", CultureInfo.InvariantCulture);
                    e.Add(new XElement("BILLALLOCATIONS.LIST",
                        new XElement("NAME", allocation.Name),
                        new XElement("BILLTYPE", allocation.BillType),
                        new XElement("AMOUNT", allocationAmount)));
                }
            }
            else if (l.BillRef != null)
                e.Add(new XElement("BILLALLOCATIONS.LIST", new XElement("NAME", l.BillRef), new XElement("BILLTYPE", "New Ref"), new XElement("AMOUNT", amount)));
            v.Add(e);
        }
        foreach (var line in inventory)
        {
            var amount = (line.IsInward ? -line.Amount : line.Amount).ToString("0.00", CultureInfo.InvariantCulture);
            var quantity = line.Quantity.ToString("0.####", CultureInfo.InvariantCulture) + (string.IsNullOrWhiteSpace(line.Unit) ? "" : $" {line.Unit}");
            var entry = new XElement("ALLINVENTORYENTRIES.LIST",
                new XElement("STOCKITEMNAME", line.StockItem),
                new XElement("ISDEEMEDPOSITIVE", line.IsInward ? "Yes" : "No"),
                new XElement("BILLEDQTY", quantity),
                new XElement("ACTUALQTY", quantity),
                new XElement("RATE", line.Rate.ToString("0.####", CultureInfo.InvariantCulture) + (string.IsNullOrWhiteSpace(line.Unit) ? "" : $"/{line.Unit}")),
                new XElement("AMOUNT", amount));
            var godown = string.IsNullOrWhiteSpace(line.Godown) ? "Main Location" : line.Godown;
            var batchName = string.IsNullOrWhiteSpace(line.BatchName) ? "Primary Batch" : line.BatchName;
            entry.Add(new XElement("BATCHALLOCATIONS.LIST",
                new XElement("GODOWNNAME", godown),
                new XElement("BATCHNAME", batchName),
                new XElement("AMOUNT", amount),
                new XElement("ACTUALQTY", quantity),
                new XElement("BILLEDQTY", quantity)));
            if (!string.IsNullOrWhiteSpace(line.AccountingLedger))
                entry.Add(new XElement("ACCOUNTINGALLOCATIONS.LIST",
                    new XElement("LEDGERNAME", line.AccountingLedger),
                    new XElement("ISDEEMEDPOSITIVE", line.IsInward ? "Yes" : "No"),
                    new XElement("AMOUNT", amount)));
            v.Add(entry);
        }
        return BuildVoucherImport(company, v);
    }

    public static string UpdateVoucher(string company, VoucherInfo existing, VoucherSpec s)
    {
        var masterId = (existing.MasterId ?? "").Trim();
        if (string.IsNullOrWhiteSpace(masterId))
            throw new ValidationException("VOUCHER_UPDATE_KEY_MISSING", "Tally did not return the voucher MASTERID required to safely alter it.");
        var origDate = (existing.Date ?? "").Trim().Replace("-", "");
        if (origDate.Length != 8)
            throw new ValidationException("VOUCHER_UPDATE_KEY_MISSING", "Tally did not return the voucher date required to safely alter it.");
        var v = XElement.Parse(CreateVoucher(company, s)).Descendants("VOUCHER").Single();
        v.SetAttributeValue("ACTION", "Alter");
        v.SetAttributeValue("TAGNAME", "MASTERID");
        v.SetAttributeValue("TAGVALUE", masterId);
        v.SetAttributeValue("DATE", origDate);
        v.SetAttributeValue("VCHTYPE", existing.VoucherType);
        // Do NOT send REMOTEID on Alter: TallyPrime 7.2 switches to remote-sync matching and creates a duplicate voucher instead of altering by MASTERID.
        v.Attribute("REMOTEID")?.Remove();
        if (!string.IsNullOrWhiteSpace(existing.VchKey))
            v.SetAttributeValue("VCHKEY", existing.VchKey);
        if (!string.IsNullOrWhiteSpace(existing.Guid))
            v.AddFirst(new XElement("GUID", existing.Guid));
        v.AddFirst(new XElement("MASTERID", masterId));
        return BuildVoucherImport(company, v);
    }

    /// <summary>
    /// Voucher lookup through an inline TDL collection that FETCHes exactly the identity fields we match on, bounded by SVFROMDATE/SVTODATE
    /// when the query has a date. The server is NOT asked to filter by number/reference/guid: callers must match the returned rows themselves.
    /// UNVERIFIED against real Tally: replace with a fixture captured from a test company.
    /// </summary>
    public static string FindVouchers(string company, VoucherQuery q)
    {
        var vars = new List<(string, string)>();
        if (q.Date is { } d) { var ds = d.ToString("yyyyMMdd", CultureInfo.InvariantCulture); vars.Add(("SVFROMDATE", ds)); vars.Add(("SVTODATE", ds)); }
        var coll = new XElement("COLLECTION", new XAttribute("NAME", "TEVoucherLookup"), new XAttribute("ISMODIFY", "No"),
            new XElement("TYPE", "Voucher"),
            new XElement("FETCH", "GUID, MASTERID, REMOTEID, VCHKEY, VOUCHERTYPENAME, VOUCHERNUMBER, DATE, REFERENCE, ISCANCELLED"));
        var msg = new XElement("TDLMESSAGE", coll);
        if (q.Guid != null && SafeGuid.IsMatch(q.Guid))
        {
            coll.Add(new XElement("FILTER", "TEVoucherLookupGuidMatch"));
            msg.Add(new XElement("SYSTEM", new XAttribute("TYPE", "Formulae"), new XAttribute("NAME", "TEVoucherLookupGuidMatch"),
                "$GUID = \"" + q.Guid + "\""));
        }
        var tdl = new XElement("TDL", msg);
        return Build("Export", "Collection", "TEVoucherLookup", company, vars, null, tdl);
    }

    private static string Ymd(DateOnly d) => d.ToString("yyyyMMdd", CultureInfo.InvariantCulture);

    /// <summary>Generic read of one master type. The period (when given) sets SVFROMDATE/SVTODATE so balances are evaluated for it.
    /// UNVERIFIED against real Tally, like every collection here: capture a fixture from a test company before relying on the field list.</summary>
    public static string Masters(string company, MasterKindInfo kind, DateOnly? from, DateOnly? to)
    {
        var vars = new List<(string, string)>();
        if (from is { } f) vars.Add(("SVFROMDATE", Ymd(f)));
        if (to is { } t) vars.Add(("SVTODATE", Ymd(t)));
        var id = "TEMasters" + kind.Element;
        var tdl = new XElement("TDL", new XElement("TDLMESSAGE",
            new XElement("COLLECTION", new XAttribute("NAME", id), new XAttribute("ISMODIFY", "No"),
                new XElement("TYPE", kind.TallyType),
                new XElement("FETCH", string.Join(", ", kind.Fields)))));
        return Build("Export", "Collection", id, company, vars, null, tdl);
    }

    private static readonly Regex SafeGuid = new("^[A-Za-z0-9-]{1,80}$", RegexOptions.Compiled);

    /// <summary>Vouchers with ledger and stock lines for a period. A GUID filter is sent to Tally only when it is plain hex/dashes (it goes into
    /// a TDL formula); callers must still match the returned rows themselves. Ledger statements are filtered inside Tally before export.</summary>
    public static string VoucherDetails(string company, VoucherListQuery q)
    {
        if (q.LedgerStatement && string.IsNullOrWhiteSpace(q.Ledger))
            throw new ValidationException("QUERY_INVALID", "A ledger name is required for a ledger statement.");
        if (q.LedgerStatement && (q.Ledger!.Contains('"') || q.Ledger.Contains('\\')))
            throw new ValidationException("QUERY_INVALID", "Ledger names containing quotes or backslashes cannot be safely filtered by Tally.");
        var vars = new List<(string, string)>();
        if (q.From is { } f) vars.Add(("SVFROMDATE", Ymd(f)));
        if (q.To is { } t) vars.Add(("SVTODATE", Ymd(t)));
        var fetch = "GUID, MASTERID, REMOTEID, VOUCHERTYPENAME, VOUCHERNUMBER, DATE, REFERENCE, PARTYLEDGERNAME, NARRATION, ISCANCELLED, ISOPTIONAL, AMOUNT";
        if (q.IncludeEntries)
        {
            fetch += ", ALLLEDGERENTRIES.LEDGERNAME, ALLLEDGERENTRIES.AMOUNT, ALLLEDGERENTRIES.ISDEEMEDPOSITIVE" +
                     ", LEDGERENTRIES.LEDGERNAME, LEDGERENTRIES.AMOUNT, LEDGERENTRIES.ISDEEMEDPOSITIVE";
            if (!q.LedgerStatement)
                fetch += ", ALLLEDGERENTRIES.BILLALLOCATIONS.NAME, ALLLEDGERENTRIES.BILLALLOCATIONS.BILLTYPE, ALLLEDGERENTRIES.BILLALLOCATIONS.AMOUNT" +
                         ", ALLINVENTORYENTRIES.STOCKITEMNAME, ALLINVENTORYENTRIES.ISDEEMEDPOSITIVE, ALLINVENTORYENTRIES.BILLEDQTY, ALLINVENTORYENTRIES.RATE, ALLINVENTORYENTRIES.AMOUNT, ALLINVENTORYENTRIES.ACCOUNTINGALLOCATIONS.LEDGERNAME, ALLINVENTORYENTRIES.ACCOUNTINGALLOCATIONS.AMOUNT, ALLINVENTORYENTRIES.ACCOUNTINGALLOCATIONS.ISDEEMEDPOSITIVE, ALLINVENTORYENTRIES.BATCHALLOCATIONS.GODOWNNAME, ALLINVENTORYENTRIES.BATCHALLOCATIONS.BATCHNAME, ALLINVENTORYENTRIES.BATCHALLOCATIONS.BILLEDQTY, ALLINVENTORYENTRIES.BATCHALLOCATIONS.ACTUALQTY, ALLINVENTORYENTRIES.BATCHALLOCATIONS.AMOUNT" +
                         ", INVENTORYENTRIES.STOCKITEMNAME, INVENTORYENTRIES.ISDEEMEDPOSITIVE, INVENTORYENTRIES.BILLEDQTY, INVENTORYENTRIES.RATE, INVENTORYENTRIES.AMOUNT, INVENTORYENTRIES.ACCOUNTINGALLOCATIONS.LEDGERNAME, INVENTORYENTRIES.ACCOUNTINGALLOCATIONS.AMOUNT, INVENTORYENTRIES.ACCOUNTINGALLOCATIONS.ISDEEMEDPOSITIVE, INVENTORYENTRIES.BATCHALLOCATIONS.GODOWNNAME, INVENTORYENTRIES.BATCHALLOCATIONS.BATCHNAME, INVENTORYENTRIES.BATCHALLOCATIONS.BILLEDQTY, INVENTORYENTRIES.BATCHALLOCATIONS.ACTUALQTY, INVENTORYENTRIES.BATCHALLOCATIONS.AMOUNT";
        }
        else if (q.IncludeFilterLines)
        {
            fetch += ", ALLLEDGERENTRIES.LEDGERNAME, ALLLEDGERENTRIES.AMOUNT, ALLLEDGERENTRIES.ISDEEMEDPOSITIVE" +
                     ", LEDGERENTRIES.LEDGERNAME, LEDGERENTRIES.AMOUNT, LEDGERENTRIES.ISDEEMEDPOSITIVE" +
                     ", ALLINVENTORYENTRIES.STOCKITEMNAME, INVENTORYENTRIES.STOCKITEMNAME";
        }
        var coll = new XElement("COLLECTION", new XAttribute("NAME", "TEVoucherDetails"), new XAttribute("ISMODIFY", "No"),
            new XElement("TYPE", "Voucher"), new XElement("FETCH", fetch));
        var msg = new XElement("TDLMESSAGE", coll);
        var filters = new List<string>();
        if (q.LedgerStatement)
        {
            filters.Add("TELedgerStatementMatch");
            filters.Add("TELedgerStatementNotCancelled");
            filters.Add("TELedgerStatementNotOptional");
            msg.Add(
                new XElement("SYSTEM", new XAttribute("TYPE", "Formulae"), new XAttribute("NAME", "TELedgerStatementMatch"),
                    "NOT $$IsEmpty:$AllLedgerEntries[1,@@TELedgerStatementLedgerEqual].LedgerName"),
                new XElement("SYSTEM", new XAttribute("TYPE", "Formulae"), new XAttribute("NAME", "TELedgerStatementLedgerEqual"),
                    "$LedgerName = \"" + q.Ledger + "\""),
                new XElement("SYSTEM", new XAttribute("TYPE", "Formulae"), new XAttribute("NAME", "TELedgerStatementNotCancelled"), "NOT $IsCancelled"),
                new XElement("SYSTEM", new XAttribute("TYPE", "Formulae"), new XAttribute("NAME", "TELedgerStatementNotOptional"), "NOT $IsOptional"));
        }
        if (q.Types is { Count: > 0 } && q.Types.All(t => !string.IsNullOrWhiteSpace(t) && !t.Contains('"') && !t.Contains('\\')))
        {
            var expr = string.Join(" OR ", q.Types.Select(t => "$VoucherTypeName = \"" + t.Trim() + "\""));
            filters.Add("TEVTypeMatch");
            msg.Add(new XElement("SYSTEM", new XAttribute("TYPE", "Formulae"), new XAttribute("NAME", "TEVTypeMatch"), expr));
        }
        if (q.From is not null || q.To is not null)
        {
            // Use numeric YYYYMMDD arithmetic instead of $$Date:"..." because TallyPrime 7.2 mis-parses some dates (e.g. 20261224, 20261130) to empty date.
            const string numDate = "($$YearOfDate:$Date * 10000 + $$MonthOfDate:$Date * 100 + $$DayOfDate:$Date)";
            var clauses = new List<string>();
            if (q.From is { } df) clauses.Add($"{numDate} >= {Ymd(df)}");
            if (q.To is { } dt) clauses.Add($"{numDate} <= {Ymd(dt)}");
            filters.Add("TEDateRange");
            msg.Add(new XElement("SYSTEM", new XAttribute("TYPE", "Formulae"), new XAttribute("NAME", "TEDateRange"),
                string.Join(" AND ", clauses)));
        }
        if (q.Guid != null && SafeGuid.IsMatch(q.Guid))
        {
            filters.Add("TEGuidMatch");
            msg.Add(new XElement("SYSTEM", new XAttribute("TYPE", "Formulae"), new XAttribute("NAME", "TEGuidMatch"), "$GUID = \"" + q.Guid + "\""));
        }
        if (filters.Count > 0)
            coll.Add(new XElement("FILTER", string.Join(",", filters)));
        return Build("Export", "Collection", "TEVoucherDetails", company, vars, null, new XElement("TDL", msg));
    }

    public static string CancelVoucher(string company, string voucherType, string guid, string? dateYmd = null)
    {
        var voucher = new XElement("VOUCHER", new XAttribute("VCHTYPE", voucherType), new XAttribute("ACTION", "Cancel"));
        if (!string.IsNullOrWhiteSpace(dateYmd))
        {
            var normalizedDate = dateYmd.Trim().Replace("-", "");
            voucher.SetAttributeValue("DATE", normalizedDate);
            voucher.SetAttributeValue("TAGNAME", "GUID");
            voucher.SetAttributeValue("TAGVALUE", guid);
            voucher.Add(new XElement("DATE", normalizedDate));
        }
        voucher.Add(new XElement("GUID", guid));
        return BuildVoucherImport(company, voucher);
    }
}

public static class TallyResponseParser
{
    private static string RemoveInvalidXmlCharacterReferences(string xml) =>
        Regex.Replace(xml, @"&#(?:x([0-9A-Fa-f]+)|([0-9]+));", match =>
        {
            var hex = match.Groups[1].Success;
            var digits = hex ? match.Groups[1].Value : match.Groups[2].Value;
            var style = hex ? NumberStyles.AllowHexSpecifier : NumberStyles.None;
            if (!int.TryParse(digits, style, CultureInfo.InvariantCulture, out var codePoint))
                return match.Value;

            var valid = codePoint is 0x9 or 0xA or 0xD
                || codePoint is >= 0x20 and <= 0xD7FF
                || codePoint is >= 0xE000 and <= 0xFFFD
                || codePoint is >= 0x10000 and <= 0x10FFFF;
            return valid ? match.Value : "";
        });

    public static XDocument Load(string xml)
    {
        try
        {
            var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null, MaxCharactersInDocument = 20_000_000, IgnoreComments = true };
            using var sr = new StringReader(RemoveInvalidXmlCharacterReferences(xml)); using var r = XmlReader.Create(sr, settings);
            return XDocument.Load(r);
        }
        catch (XmlException ex) { throw new TallyProtocolException("TALLY_INVALID_XML", "Tally response is not valid/safe XML.", ex); }
    }

    private static void ThrowIfPlainError(XDocument d)
    {
        var resp = d.Root?.Name == "RESPONSE" ? d.Root : null;
        if (resp != null) throw new TallyRejectedException("TALLY_ERROR", resp.Value.Trim());
    }

    public static string? ParseProduct(XDocument d) => d.Descendants("PRODUCT").FirstOrDefault()?.Value.Trim();

    private static readonly string[] CountNames = ["CREATED", "ALTERED", "DELETED", "CANCELLED", "ERRORS", "IGNORED", "EXCEPTIONS", "LASTVCHID"];

    /// <summary>
    /// Import counts may arrive as ENVELOPE/.../IMPORTRESULT or directly under a RESPONSE root (a shape Tally builds commonly use).
    /// A RESPONSE root is only an error message when it carries no count fields.
    /// </summary>
    private static XElement? CountsContainer(XDocument d)
    {
        var ir = d.Descendants("IMPORTRESULT").FirstOrDefault();
        if (ir != null) return ir;
        var root = d.Root;
        return root?.Name == "RESPONSE" && CountNames.Any(n => root.Element(n) != null) ? root : null;
    }

    public static ImportResult ParseImport(string xml)
    {
        var d = Load(xml);
        var ir = CountsContainer(d);
        if (ir == null) ThrowIfPlainError(d);
        var lineErrors = d.Descendants("LINEERROR").Select(e => e.Value.Trim()).ToList();
        if (d.Descendants("STATUS").FirstOrDefault()?.Value.Trim() == "0") lineErrors.Add("Tally returned STATUS 0.");
        if (ir == null)
        {
            if (lineErrors.Count > 0) return new ImportResult(0, 0, 0, 0, lineErrors.Count, null, lineErrors);
            throw new TallyProtocolException("TALLY_NO_IMPORT_RESULT", "Response contains no import result; outcome unknown.");
        }
        int I(string n) => int.TryParse(ir.Element(n)?.Value.Trim(), out var v) ? v : 0;
        if (I("IGNORED") > 0) lineErrors.Add($"Tally ignored {I("IGNORED")} item(s).");
        if (I("EXCEPTIONS") > 0)
            lineErrors.Add($"Tally reported {I("EXCEPTIONS")} import exception(s). Check Tally's Import > Exceptions or tally.imp for details.");
        var last = ir.Element("LASTVCHID")?.Value.Trim();
        return new ImportResult(I("CREATED"), I("ALTERED"), I("DELETED"), I("CANCELLED"), I("ERRORS"), string.IsNullOrEmpty(last) ? null : last, lineErrors);
    }

    private static IEnumerable<XElement> Items(string xml, string name, out XDocument doc)
    {
        doc = Load(xml); ThrowIfPlainError(doc);
        return doc.Descendants("COLLECTION").Elements(name).ToList();
    }
    /// <summary>Reads a field from an attribute or a child element (collections come back in either shape); first non-empty name wins.</summary>
    private static string F(XElement e, params string[] names)
    {
        foreach (var n in names)
        {
            var v = (string?)e.Attribute(n) ?? e.Element(n)?.Value.Trim();
            if (!string.IsNullOrEmpty(v)) return v;
        }
        return "";
    }
    public static IReadOnlyList<CompanyInfo> ParseCompanies(string xml) =>
        Items(xml, "COMPANY", out _).Select(e => new CompanyInfo(F(e, "GUID"), F(e, "NAME"))).ToList();
    public static IReadOnlyList<LedgerInfo> ParseLedgers(string xml) =>
        Items(xml, "LEDGER", out _).Select(e => new LedgerInfo(F(e, "NAME"), F(e, "PARENT"),
            decimal.TryParse(F(e, "OPENINGBALANCE"), NumberStyles.Number, CultureInfo.InvariantCulture, out var balance) ? balance : 0)).ToList();
    public static IReadOnlyList<string> ParseGroups(string xml) =>
        Items(xml, "GROUP", out _).Select(e => F(e, "NAME")).Where(n => n.Length > 0).Distinct(StringComparer.OrdinalIgnoreCase).ToList();
    public static IReadOnlyList<VoucherInfo> ParseVouchers(string xml) =>
        Items(xml, "VOUCHER", out _).Select(e => new VoucherInfo(F(e, "GUID"), F(e, "MASTERID"),
            F(e, "VCHTYPE", "VOUCHERTYPENAME"), F(e, "NUMBER", "VOUCHERNUMBER"), F(e, "DATE"),
            string.Equals(F(e, "CANCELLED", "ISCANCELLED"), "Yes", StringComparison.OrdinalIgnoreCase), F(e, "REFERENCE"), F(e, "VCHKEY"), F(e, "REMOTEID"))).ToList();

    // ---- generic reads (masters, voucher details) ----

    /// <summary>One dictionary per master, keyed by the lower-cased field names of the kind (missing fields are empty strings).</summary>
    public static IReadOnlyList<IReadOnlyDictionary<string, string>> ParseMasters(string xml, MasterKindInfo kind) =>
        Items(xml, kind.Element, out _)
            .Select(e => (IReadOnlyDictionary<string, string>)kind.Fields.ToDictionary(f => f.ToLowerInvariant(), f => MasterField(e, f)))
            .Where(r => r["name"].Length > 0).ToList();

    private static string MasterField(XElement e, string field)
    {
        var direct = F(e, field);
        if (direct.Length > 0) return direct;
        if (field.Equals("MAILINGNAME", StringComparison.OrdinalIgnoreCase) ||
            field.Equals("PARTNO", StringComparison.OrdinalIgnoreCase))
            return e.Elements().FirstOrDefault(x => x.Name.LocalName == "MAILINGNAME.LIST")?
                .Element("MAILINGNAME")?.Value.Trim() ?? "";
        if (field.Equals("HSNDETAILS.HSNCODE", StringComparison.OrdinalIgnoreCase))
            return e.Elements().Where(x => x.Name.LocalName == "HSNDETAILS.LIST")
                .LastOrDefault(x => !string.IsNullOrWhiteSpace(x.Element("HSNCODE")?.Value))?
                .Element("HSNCODE")?.Value.Trim() ?? "";
        return "";
    }

    private static decimal Dec(string? v) =>
        decimal.TryParse(v?.Trim().Replace(",", ""), NumberStyles.Number | NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var d) ? d : 0m;

    private static bool Yes(string? v) => string.Equals(v?.Trim(), "Yes", StringComparison.OrdinalIgnoreCase);

    /// <summary>Tally dates are yyyyMMdd; the cloud wants ISO. Anything else is passed through unchanged.</summary>
    public static string IsoDate(string raw) =>
        DateOnly.TryParseExact(raw?.Trim(), "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var d) ? d.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) : (raw ?? "");

    /// <summary>"10 Nos", " 12.500 Kg", "5" -> (number, unit).</summary>
    private static (decimal Qty, string Unit) Qty(string? raw)
    {
        var m = Regex.Match(raw ?? "", @"^\s*(-?[\d.,]+)\s*(.*)$");
        return m.Success ? (Dec(m.Groups[1].Value), m.Groups[2].Value.Trim()) : (0m, "");
    }

    public static IReadOnlyList<VoucherDetail> ParseVoucherDetails(string xml) =>
        Items(xml, "VOUCHER", out _).Select(e =>
        {
            var entries = new List<VoucherEntry>();
            var ledgerEntries = e.Elements().Where(x => x.Name.LocalName == "ALLLEDGERENTRIES.LIST").ToList();
            if (ledgerEntries.Count == 0)
                ledgerEntries = e.Elements().Where(x => x.Name.LocalName == "LEDGERENTRIES.LIST").ToList();
            var inventoryEntries = e.Elements().Where(x => x.Name.LocalName == "ALLINVENTORYENTRIES.LIST").ToList();
            if (inventoryEntries.Count == 0)
                inventoryEntries = e.Elements().Where(x => x.Name.LocalName == "INVENTORYENTRIES.LIST").ToList();
            var inventoryAccountingTotals = new Dictionary<(string Ledger, bool IsDebit), decimal>();
            foreach (var inventoryEntry in inventoryEntries)
            {
                foreach (var allocation in inventoryEntry.Elements().Where(x => x.Name.LocalName == "ACCOUNTINGALLOCATIONS.LIST"))
                {
                    var ledger = allocation.Element("LEDGERNAME")?.Value.Trim() ?? "";
                    var allocationAmount = Dec(allocation.Element("AMOUNT")?.Value);
                    if (ledger.Length == 0 || allocationAmount == 0m) continue;
                    var deemed = allocation.Element("ISDEEMEDPOSITIVE")?.Value;
                    var isDebit = allocationAmount < 0m || (!string.IsNullOrWhiteSpace(deemed) && Yes(deemed));
                    var key = (ledger.ToUpperInvariant(), isDebit);
                    inventoryAccountingTotals[key] = inventoryAccountingTotals.GetValueOrDefault(key) + Math.Abs(allocationAmount);
                }
            }
            foreach (var l in ledgerEntries)
            {
                var amount = Dec(l.Element("AMOUNT")?.Value);
                if (amount == 0m) continue;
                // Tally convention: debit amounts are negative. A bare positive amount flagged deemed-positive is treated as debit.
                var isDebit = amount < 0;
                var allocations = l.Elements().Where(x => x.Name.LocalName == "BILLALLOCATIONS.LIST")
                    .Select(x => new VoucherBillAllocation(
                        x.Element("NAME")?.Value.Trim() ?? "",
                        x.Element("BILLTYPE")?.Value.Trim() ?? "",
                        Math.Abs(Dec(x.Element("AMOUNT")?.Value))))
                    .Where(x => x.Name.Length > 0 && x.Amount > 0)
                    .ToList();
                entries.Add(new VoucherEntry(
                    l.Element("LEDGERNAME")?.Value.Trim() ?? "",
                    Math.Abs(amount),
                    isDebit,
                    allocations.Count > 0,
                    allocations));
            }
            var debitTotal = entries.Where(x => x.IsDebit).Sum(x => x.Amount);
            if (inventoryAccountingTotals.Count > 0)
            {
                var adjustedEntries = new List<VoucherEntry>();
                foreach (var group in entries.GroupBy(entry => (entry.Ledger.Trim().ToUpperInvariant(), entry.IsDebit)))
                {
                    var allocationKey = (group.Key.Item1, group.Key.IsDebit);
                    var allocationAmount = inventoryAccountingTotals.GetValueOrDefault(allocationKey);
                    var groupEntries = group.ToList();
                    if (allocationAmount <= 0m || groupEntries.Sum(entry => entry.Amount) < allocationAmount)
                    {
                        adjustedEntries.AddRange(groupEntries);
                        continue;
                    }

                    foreach (var entry in groupEntries)
                    {
                        var removed = Math.Min(entry.Amount, allocationAmount);
                        allocationAmount -= removed;
                        var remaining = entry.Amount - removed;
                        if (remaining > 0m)
                            adjustedEntries.Add(entry with { Amount = remaining });
                    }
                }
                entries = adjustedEntries;
            }
            var stock = new List<InventoryEntry>();
            foreach (var i in inventoryEntries)
            {
                var name = i.Element("STOCKITEMNAME")?.Value.Trim() ?? "";
                if (name.Length == 0) continue;
                var (qty, unit) = Qty(i.Element("BILLEDQTY")?.Value ?? i.Element("ACTUALQTY")?.Value);
                var amount = Dec(i.Element("AMOUNT")?.Value);
                var rateRaw = i.Element("RATE")?.Value ?? "";
                var rate = Dec(Regex.Match(rateRaw, @"^\s*-?[\d.,]+").Value);
                var deemed = i.Element("ISDEEMEDPOSITIVE")?.Value;
                var inward = string.IsNullOrWhiteSpace(deemed) ? amount < 0 : Yes(deemed);
                var accountingLedger = i.Elements()
                    .FirstOrDefault(x => x.Name.LocalName == "ACCOUNTINGALLOCATIONS.LIST")?
                    .Element("LEDGERNAME")?.Value.Trim() ?? "";
                var batches = i.Elements().Where(x => x.Name.LocalName == "BATCHALLOCATIONS.LIST").ToList();
                var detailedBatches = batches.Where(batch =>
                    batch.Element("BATCHNAME") != null || batch.Element("BILLEDQTY") != null || batch.Element("AMOUNT") != null).ToList();
                if (detailedBatches.Count > 0)
                {
                    foreach (var batch in detailedBatches)
                    {
                        var (batchQty, batchUnit) = Qty(batch.Element("BILLEDQTY")?.Value ?? batch.Element("ACTUALQTY")?.Value);
                        var batchAmount = Dec(batch.Element("AMOUNT")?.Value);
                        stock.Add(new InventoryEntry(
                            name,
                            batch.Element("GODOWNNAME")?.Value.Trim() ?? "",
                            Math.Abs(batchQty),
                            string.IsNullOrWhiteSpace(batchUnit) ? unit : batchUnit,
                            Math.Abs(rate),
                            Math.Abs(batchAmount == 0 ? amount : batchAmount),
                            inward,
                            batch.Element("BATCHNAME")?.Value.Trim() ?? "",
                            accountingLedger));
                    }
                }
                else
                {
                    var godown = i.Descendants("GODOWNNAME").FirstOrDefault()?.Value.Trim() ?? "";
                    stock.Add(new InventoryEntry(name, godown, Math.Abs(qty), unit, Math.Abs(rate), Math.Abs(amount), inward,
                        AccountingLedger: accountingLedger));
                }
            }
            var totalText = F(e, "AMOUNT");
            decimal? total = string.IsNullOrWhiteSpace(totalText) ? null : Math.Abs(Dec(totalText));
            return new VoucherDetail(F(e, "GUID"), F(e, "MASTERID"), F(e, "VCHTYPE", "VOUCHERTYPENAME"), F(e, "NUMBER", "VOUCHERNUMBER"),
                IsoDate(F(e, "DATE")), F(e, "REFERENCE"), F(e, "PARTYLEDGERNAME"), F(e, "NARRATION"),
                Yes(F(e, "CANCELLED", "ISCANCELLED")), Yes(F(e, "ISOPTIONAL")), entries, stock,
                Total: entries.Count == 0 ? total : (inventoryAccountingTotals.Count > 0 ? debitTotal : null), RemoteId: F(e, "REMOTEID"));
        }).ToList();
}

public static class ProductParser
{
    public static TallyProductInfo Parse(string? raw)
    {
        raw ??= "";
        var m = Regex.Match(raw, @"\d+(\.\d+){0,3}");
        Version? ver = m.Success ? (Version.TryParse(m.Value.Contains('.') ? m.Value : m.Value + ".0", out var v) ? v : null) : null;
        if (Regex.IsMatch(raw, @"ERP\s*9", RegexOptions.IgnoreCase))
        {
            var rel = Regex.Match(raw, @"Release\s+(\d+(\.\d+){0,3})", RegexOptions.IgnoreCase);
            return new(raw, TallyFamily.Erp9, rel.Success && Version.TryParse(rel.Groups[1].Value.Contains('.') ? rel.Groups[1].Value : rel.Groups[1].Value + ".0", out var rv) ? rv : ver);
        }
        if (Regex.IsMatch(raw, @"TallyPrime|Tally\s*Prime", RegexOptions.IgnoreCase)) return new(raw, TallyFamily.Prime, ver);
        return new(raw, TallyFamily.Unknown, ver);
    }
}

public static class CapabilityRegistry
{
    public static Capabilities Resolve(TallyProductInfo p) => p.Family switch
    {
        TallyFamily.Erp9 => new(true, false, nameof(TallyErp9XmlAdapter)),
        TallyFamily.Prime when p.Version is { Major: >= 7 } => new(true, true, nameof(TallyPrimeXmlAdapter)), // JSON exists, XML stays the baseline
        TallyFamily.Prime => new(true, false, nameof(TallyPrimeXmlAdapter)),
        _ => new(false, false, "None") // unknown product is not trusted
    };
}
