using System.Net;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Xml.Linq;
using TallyEntry.Bridge.Core;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using TallyEntry.Bridge.Host;
using TallyEntry.Bridge.MockTally;
using static H;

var ct = CancellationToken.None;
var tmp = Directory.CreateTempSubdirectory("tallyentry-smoke").FullName;
string P(string n) => Path.Combine(tmp, n);

Console.WriteLine("\n== 1. Version detection and capability registry ==");
await T("TallyPrime 6 -> Prime XML adapter, no JSON", async () => { using var e = new Env("TallyPrime 6.0"); var (a, i) = await e.Factory.ResolveAsync(e.Ep, ct); Eq(a.Name, "TallyPrimeXmlAdapter", "adapter"); Is(!i.Capabilities.Json, "json should be off"); });
await T("TallyPrime 7 -> JSON capability reported, XML stays baseline", async () => { using var e = new Env("TallyPrime 7.0"); var (a, i) = await e.Factory.ResolveAsync(e.Ep, ct); Is(i.Capabilities.Json && i.Capabilities.Xml, "caps"); Eq(a.Name, "TallyPrimeXmlAdapter", "adapter"); });
await T("Tally.ERP 9 -> ERP9 XML adapter, XML only", async () => { using var e = new Env("Tally.ERP 9 Release 6.6.3"); var (a, i) = await e.Factory.ResolveAsync(e.Ep, ct); Eq(a.Name, "TallyErp9XmlAdapter", "adapter"); Is(!i.Capabilities.Json, "no json"); Eq(i.Product.Version?.ToString(), "6.6.3", "version"); });
await T("Unknown product is rejected (not blindly trusted)", async () => { using var e = new Env("SomeOtherServer 1.0"); await Throws<BridgeException>(() => e.Factory.ResolveAsync(e.Ep, ct), "TALLY_UNSUPPORTED_PRODUCT"); });
await T("Cloud wire parses catalog create into a constrained Bridge master operation", async () =>
{
    using var json = JsonDocument.Parse("""{"id":"job-1","idempotency_key":"key-1","operation":"create_stock_item","company_guid":"guid-demo","company_name":"Demo Co","stock_item":{"name":"Widget","parent":"Finished Goods","unit":"Nos","category":"Hardware","product_code":"SKU-1","hsn_code":"620429","opening_balance":"2","opening_rate":"5.25"}}""");
    var job = CloudWire.ParseJob(json.RootElement);
    Eq(job.Operation, JobOperation.CreateMaster, "operation");
    Eq(job.Master?.Kind, "stock_item", "kind");
    Eq(job.Master?.OpeningBalance, 2m, "opening quantity");
    Eq(job.Master?.ProductCode, "SKU-1", "product code");
    Eq(job.Master?.HsnCode, "620429", "hsn code");
    await Task.CompletedTask;
});
await T("Cloud wire parses top-level stock category creation", async () =>
{
    using var json = JsonDocument.Parse("""{"id":"job-2","idempotency_key":"key-2","operation":"create_stock_category","company_guid":"guid-demo","stock_category":{"name":"Color","parent":""}}""");
    var job = CloudWire.ParseJob(json.RootElement);
    Eq(job.Operation, JobOperation.CreateMaster, "operation");
    Eq(job.Master?.Kind, "stock_category", "kind");
    Eq(job.Master?.Parent, "", "parent");
    await Task.CompletedTask;
});
await T("Master import XML uses only the fixed stock item element and expected fields", async () =>
{
    var body = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", new("stock_item", Name: "Widget", Parent: "Finished Goods", Unit: "Nos", OpeningBalance: 2m, OpeningRate: 5.25m, ProductCode: "SKU-1", HsnCode: "620429")));
    var item = body.Descendants("STOCKITEM").Single();
    Eq((string?)item.Attribute("ACTION"), "Create", "action");
    Eq(item.Element("PARENT")?.Value, "Finished Goods", "stock group parent");
    Eq(item.Element("BASEUNITS")?.Value, "Nos", "base unit");
    Eq(item.Element("PARTNO")?.Value, "SKU-1", "product code");
    Eq(item.Element("HSNDETAILS.LIST")?.Element("HSNCODE")?.Value, "620429", "hsn code");
    Eq(item.Element("HSNDETAILS.LIST")?.Element("APPLICABLEFROM")?.Value, "20250401", "hsn applicable from");
    Eq(item.Element("HSNDETAILS.LIST")?.Element("SRCOFHSNDETAILS")?.Value, "Specify Details Here", "hsn source");
    Eq(item.Element("OPENINGVALUE")?.Value, "10.50", "opening value");
    var hsnOnly = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", new("stock_item", Name: "SOCKS IN DOZ", Parent: "", Unit: "DOZ", HsnCode: "6115"))).Descendants("STOCKITEM").Single();
    Is(hsnOnly.Element("PARTNO") is null, "hsn-only stock item must not write PARTNO");
    Eq(hsnOnly.Element("HSNDETAILS.LIST")?.Element("HSNCODE")?.Value, "6115", "hsn-only stock item writes HSNCODE");
    await Task.CompletedTask;
});
await T("Stock category creation uses an empty parent for a top-level category", async () =>
{
    var spec = new MasterMutationSpec("stock_category", Name: "Color", Parent: "");
    Validators.Master(spec, create: true);
    var body = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", spec));
    Eq(body.Root?.Element("HEADER")?.Element("TALLYREQUEST")?.Value, "Import Data", "request type");
    Eq(body.Root?.Element("BODY")?.Element("IMPORTDATA")?.Element("REQUESTDESC")?.Element("REPORTNAME")?.Value, "All Masters", "report");
    var category = body.Descendants("STOCKCATEGORY").Single();
    Eq((string?)category.Attribute("Action"), "Create", "action");
    Eq(category.Element("NAME")?.Value, "Color", "category name");
    Is(category.Element("PARENT") is { Value.Length: 0 }, "top-level stock categories must use an empty parent instead of Primary");
    var primarySpec = spec with { Name = "Another Color", Parent = "Primary" };
    var primaryCategory = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", primarySpec)).Descendants("STOCKCATEGORY").Single();
    Is(primaryCategory.Element("PARENT") is { Value.Length: 0 }, "Primary must normalize to an empty stock-category parent");
    await Task.CompletedTask;
});
await T("Stock category create is confirmed by readback when Tally reports zero counts", async () =>
{
    using var e = new Env();
    e.Mock.SuppressStockMasterCreateCounts = true;
    var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct);
    await adapter.CreateMasterAsync(e.Ep, Env.Co.Name, new("stock_category", Name: "Color", Parent: ""), ct);
    var categories = await adapter.ListMastersAsync(e.Ep, Env.Co.Name, MasterKinds.Find("stock_category")!, null, null, ct);
    Eq(categories.Single()["name"], "Color", "category readback");
    Eq(e.Mock.ImportRequests, 1, "import count");
});
await T("Stock group create is confirmed by readback when Tally reports zero counts", async () =>
{
    using var e = new Env();
    e.Mock.SuppressStockMasterCreateCounts = true;
    var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct);
    await adapter.CreateMasterAsync(e.Ep, Env.Co.Name, new("stock_group", Name: "Finished Goods", Parent: ""), ct);
    var groups = await adapter.ListMastersAsync(e.Ep, Env.Co.Name, MasterKinds.Find("stock_group")!, null, null, ct);
    Eq(groups.Single()["name"], "Finished Goods", "stock-group readback");
    Eq(groups.Single()["parent"], "", "top-level stock-group parent");
    Eq(e.Mock.ImportRequests, 1, "import count");
});
await T("Stock master duplicate is rejected before import", async () =>
{
    using var e = new Env();
    e.Mock.SeedMaster(Env.Co.Name, "STOCKCATEGORY", ("NAME", "Color"));
    var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct);
    await Throws<TallyRejectedException>(
        () => adapter.CreateMasterAsync(e.Ep, Env.Co.Name, new("stock_category", Name: "Color", Parent: ""), ct),
        "TALLY_MASTER_ALREADY_EXISTS");
    Eq(e.Mock.ImportRequests, 0, "duplicate create must not be sent");
});
await T("Stock item create is confirmed by readback when Tally reports zero or altered counts", async () =>
{
    using var e = new Env();
    e.Mock.SuppressStockMasterCreateCounts = true;
    var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct);
    await adapter.CreateMasterAsync(e.Ep, Env.Co.Name, new("stock_item", Name: "DAPNFL", Parent: "", Unit: "BAG", ProductCode: "31053000"), ct);
    var items = await adapter.ListMastersAsync(e.Ep, Env.Co.Name, MasterKinds.Find("stock_item")!, null, null, ct);
    Eq(items.Single()["name"], "DAPNFL", "stock item readback");
    Eq(items.Single()["baseunits"], "BAG", "stock item unit");
    Eq(e.Mock.ImportRequests, 1, "import count");
});
await T("Stock item duplicate is rejected before import", async () =>
{
    using var e = new Env();
    e.Mock.SeedMaster(Env.Co.Name, "STOCKITEM", ("NAME", "DAPNFL"), ("PARENT", "Primary"), ("BASEUNITS", "BAG"));
    var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct);
    await Throws<TallyRejectedException>(
        () => adapter.CreateMasterAsync(e.Ep, Env.Co.Name, new("stock_item", Name: "DAPNFL", Parent: "", Unit: "BAG"), ct),
        "TALLY_MASTER_ALREADY_EXISTS");
    Eq(e.Mock.ImportRequests, 0, "duplicate stock item create must not be sent");
});
await T("Stock item duplicate PARTNO is rejected clearly before import (including MAILINGNAME.LIST)", async () =>
{
    const string existingXml = """
        <ENVELOPE><BODY><DATA><COLLECTION>
          <STOCKITEM NAME="Socks">
            <MAILINGNAME.LIST TYPE="String"><MAILINGNAME TYPE="String">6115</MAILINGNAME></MAILINGNAME.LIST>
            <BASEUNITS>box</BASEUNITS>
            <HSNDETAILS.LIST><APPLICABLEFROM>20250401</APPLICABLEFROM><HSNCODE>6115</HSNCODE></HSNDETAILS.LIST>
          </STOCKITEM>
        </COLLECTION></DATA></BODY></ENVELOPE>
        """;
    var parsed = TallyResponseParser.ParseMasters(existingXml, MasterKinds.Find("stock_item")!).Single();
    Eq(parsed["partno"], "6115", "MAILINGNAME fallback for PARTNO");
    Eq(parsed["mailingname"], "6115", "MAILINGNAME parsed from list");
    Eq(parsed["hsndetails.hsncode"], "6115", "HSNCODE parsed from HSNDETAILS.LIST");

    using var e = new Env();
    e.Mock.SeedMaster(Env.Co.Name, "STOCKITEM", ("NAME", "Socks"), ("BASEUNITS", "box"), ("PARTNO", "6115"));
    var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct);
    var err = await Throws<TallyRejectedException>(
        () => adapter.CreateMasterAsync(e.Ep, Env.Co.Name, new("stock_item", Name: "SOCKS IN DOZ", Parent: "", Unit: "DOZ", ProductCode: "6115"), ct),
        "TALLY_STOCK_PARTNO_DUPLICATE");
    Is(err.Message.Contains("Socks") && err.Message.Contains("6115"), "error message should name conflicting stock item and code");
    Eq(e.Mock.ImportRequests, 0, "duplicate PARTNO create must not be sent");
    // Same HSN code in HsnCode (without ProductCode) must be allowed.
    await adapter.CreateMasterAsync(e.Ep, Env.Co.Name, new("stock_item", Name: "SOCKS IN DOZ", Parent: "", Unit: "DOZ", HsnCode: "6115"), ct);
    Eq(e.Mock.ImportRequests, 1, "shared HSN code must succeed");
});
await T("Top-level stock group creation does not require the nonexistent Primary stock group", async () =>
{
    var spec = new MasterMutationSpec("stock_group", Name: "Finished Goods", Parent: "");
    Validators.Master(spec, create: true);
    var body = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", spec));
    Eq(body.Root?.Element("HEADER")?.Element("TALLYREQUEST")?.Value, "Import Data", "request type");
    Eq(body.Root?.Element("BODY")?.Element("IMPORTDATA")?.Element("REQUESTDESC")?.Element("REPORTNAME")?.Value, "All Masters", "report");
    Is(!body.Descendants("SVCURRENTCOMPANY").Any(), "stock group create should use the active company");
    var group = body.Descendants("STOCKGROUP").Single();
    Eq((string?)group.Attribute("Action"), "Create", "action");
    Eq(group.Element("NAME")?.Value, "Finished Goods", "stock group name");
    Is(group.Element("PARENT") is null, "top-level stock groups must omit the nonexistent Primary parent");
    var primarySpec = spec with { Name = "Primary Alias Child", Parent = "Primary" };
    Validators.Master(primarySpec, create: true);
    var primaryGroup = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", primarySpec)).Descendants("STOCKGROUP").Single();
    Is(primaryGroup.Element("PARENT") is null, "Primary must be normalized to an omitted stock-group parent");
    var nestedSpec = spec with { Name = "Nested Goods", Parent = "Finished Goods" };
    Validators.Master(nestedSpec, create: true);
    var nestedGroup = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", nestedSpec)).Descendants("STOCKGROUP").Single();
    Eq(nestedGroup.Element("PARENT")?.Value, "Finished Goods", "nested stock group parent");
    await Task.CompletedTask;
});
await T("Primary is represented as a root group without a literal parent", async () =>
{
    var spec = new MasterMutationSpec("group", Name: "Regional Sales", Parent: "Primary");
    Validators.Master(spec, create: true);
    var doc = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", spec));
    Eq(doc.Root?.Element("HEADER")?.Element("TALLYREQUEST")?.Value, "Import Data", "request type");
    Eq(doc.Root?.Element("BODY")?.Element("IMPORTDATA")?.Element("REQUESTDESC")?.Element("REPORTNAME")?.Value, "All Masters", "report");
    Is(!doc.Descendants("SVCURRENTCOMPANY").Any(), "group create should use the active company, matching the supplied request");
    var group = doc.Descendants("GROUP").Single();
    Eq((string?)group.Attribute("Action"), "Create", "action");
    Eq(group.Element("NAME")?.Value, "Regional Sales", "name");
    Is(group.Element("PARENT") is { Value.Length: 0 }, "Primary should map to an empty root parent");
    var rootSpec = new MasterMutationSpec("group", Name: "Top Level");
    Validators.Master(rootSpec, create: true);
    var rootGroup = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", rootSpec)).Descendants("GROUP").Single();
    Is(rootGroup.Element("PARENT") is { Value.Length: 0 }, "an empty parent should create a root group");
    var emptyParentSpec = rootSpec with { Name = "Another Top Level", Parent = "" };
    Validators.Master(emptyParentSpec, create: true);
    var emptyParentGroup = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", emptyParentSpec)).Descendants("GROUP").Single();
    Is(emptyParentGroup.Element("PARENT") is { Value.Length: 0 }, "an explicitly empty parent should create a root group");
    var nested = new MasterMutationSpec("group", Name: "Online Sales", Parent: "Regional Sales");
    var nestedGroup = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", nested)).Descendants("GROUP").Single();
    Eq(nestedGroup.Element("PARENT")?.Value, "Regional Sales", "nested group parent");
    await Task.CompletedTask;
});
await T("Simple and compound units use the Tally Import Data XML shapes", async () =>
{
    var simple = new MasterMutationSpec("unit", Name: "Pcs", IsSimple: true, OriginalName: "Pieces", DecimalPlaces: 0);
    Validators.Master(simple, create: true);
    var simpleDoc = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", simple));
    Eq(simpleDoc.Root?.Element("HEADER")?.Element("TALLYREQUEST")?.Value, "Import Data", "request type");
    Is(!simpleDoc.Descendants("SVCURRENTCOMPANY").Any(), "unit create should use the active company");
    var simpleUnit = simpleDoc.Descendants("UNIT").Single();
    Eq((string?)simpleUnit.Attribute("NAME"), "Pcs", "simple unit attribute name");
    Eq((string?)simpleUnit.Attribute("Action"), "Create", "simple unit action");
    Eq(simpleUnit.Element("NAME")?.Value, "Pcs", "simple unit name");
    Eq(simpleUnit.Element("ORIGINALNAME")?.Value, "Pieces", "simple unit original name");
    Eq(simpleUnit.Element("ISSIMPLEUNIT")?.Value, "Yes", "simple unit flag");
    Eq(simpleUnit.Element("DECIMALPLACES")?.Value, "0", "simple unit decimal places");
    var shorthand = new MasterMutationSpec("unit", Name: "Nos", IsSimple: true);
    Validators.Master(shorthand, create: true);
    var shorthandUnit = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", shorthand)).Descendants("UNIT").Single();
    Eq(shorthandUnit.Element("ORIGINALNAME")?.Value, null, "omit blank original name so Tally does not reject it as duplicate");

    var compound = new MasterMutationSpec("unit", Name: "Doz", IsSimple: false, BaseUnit: "Doz", AdditionalUnit: "Pcs", Conversion: 12m);
    Validators.Master(compound, create: true);
    var compoundDoc = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", compound));
    var compoundUnit = compoundDoc.Descendants("UNIT").Single();
    Eq((string?)compoundUnit.Attribute("NAME"), "Doz", "compound unit attribute name");
    Eq(compoundUnit.Element("ISSIMPLEUNIT")?.Value, "No", "compound unit flag");
    Eq(compoundUnit.Element("BASEUNITS")?.Value, "Doz", "compound base unit");
    Eq(compoundUnit.Element("ADDITIONALUNITS")?.Value, "Pcs", "compound additional unit");
    Eq(compoundUnit.Element("CONVERSION")?.Value, "12", "compound conversion");
    await Throws<ValidationException>(() => { Validators.Master(compound with { Conversion = 0 }, create: true); return Task.CompletedTask; }, "VALIDATION_AMOUNT");
});
await T("Cloud wire preserves unit creation fields", async () =>
{
    using var json = JsonDocument.Parse("""{"id":"job-unit","idempotency_key":"key-unit","operation":"create_unit","company_guid":"guid-demo","company_name":"Demo Co","unit":{"name":"Doz","is_simple":false,"base_unit":"Doz","additional_unit":"Pcs","conversion":"12"}}""");
    var job = CloudWire.ParseJob(json.RootElement);
    Eq(job.Master?.Kind, "unit", "master kind");
    Eq(job.Master?.BaseUnit, "Doz", "base unit");
    Eq(job.Master?.AdditionalUnit, "Pcs", "additional unit");
    Eq(job.Master?.Conversion, 12m, "conversion");

    using var simpleJson = JsonDocument.Parse("""{"id":"job-simple-unit","idempotency_key":"key-simple-unit","operation":"create_unit","company_guid":"guid-demo","company_name":"Demo Co","unit":{"name":"ddd","is_simple":true,"base_unit":"","original_name":"Dozens","additional_unit":"","conversion":null,"decimal_places":0}}""");
    var simpleJob = CloudWire.ParseJob(simpleJson.RootElement);
    Is(simpleJob.Master?.Conversion is null, "null conversion should be omitted for simple units");
    Validators.Master(simpleJob.Master!, create: true);
    var simpleUnit = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", simpleJob.Master!)).Descendants("UNIT").Single();
    Eq(simpleUnit.Element("ISSIMPLEUNIT")?.Value, "Yes", "simple unit flag through cloud payload");
    Eq(simpleUnit.Element("ORIGINALNAME")?.Value, "Dozens", "simple unit original name through cloud payload");
    await Task.CompletedTask;
});
await T("Duplicate or self-matching simple-unit original name is rejected before Tally import", async () =>
{
    using var e = new Env();
    e.Mock.SeedMaster("Demo Co", "UNIT", ("NAME", "Pieces"), ("ORIGINALNAME", "ddd"), ("ISSIMPLEUNIT", "Yes"));
    var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct);
    await Throws<TallyRejectedException>(
        () => adapter.CreateMasterAsync(e.Ep, "Demo Co", new("unit", Name: "Pcs", IsSimple: true, OriginalName: "Pcs"), ct),
        "TALLY_UNIT_ORIGINAL_NAME_DUPLICATE");
    await Throws<TallyRejectedException>(
        () => adapter.CreateMasterAsync(e.Ep, "Demo Co", new("unit", Name: "Box", IsSimple: true, OriginalName: "ddd"), ct),
        "TALLY_UNIT_ORIGINAL_NAME_DUPLICATE");
    await Throws<TallyRejectedException>(
        () => adapter.CreateMasterAsync(e.Ep, "Demo Co", new("unit", Name: "ddd", IsSimple: true, OriginalName: ""), ct),
        "TALLY_UNIT_ORIGINAL_NAME_DUPLICATE");
    Eq(e.Mock.ImportRequests, 0, "duplicate unit create must not be sent to Tally");
});
await T("Bank ledger creation includes the reviewed account number", async () =>
{
    using var json = JsonDocument.Parse("""{"id":"job-bank","idempotency_key":"key-bank","operation":"create_ledger","company_guid":"guid-demo","company_name":"Demo Co","ledger":{"name":"HDFC Bank - A/c ending 9012","parent":"Bank Accounts","opening_balance":"0","bank_account_number":"123456789012"}}""");
    var job = CloudWire.ParseJob(json.RootElement);
    Eq(job.Ledger?.BankAccountNumber, "123456789012", "account number");
    var body = XDocument.Parse(TallyXmlBuilder.CreateLedger("Demo Co", job.Ledger!));
    Eq(body.Descendants("BANKACCOUNTNUMBER").Single().Value, "123456789012", "bank details XML");
    await Task.CompletedTask;
});
await T("Purchase voucher keeps our voucher number separate from the seller reference", async () =>
{
    var lines = new[] { new VoucherLine("ABC Traders", 100m, true, true), new VoucherLine("Sales Account", 100m, false) };
    var manual = new VoucherSpec("Purchase", new DateOnly(2026, 11, 20), "job-marker", "Test purchase", lines,
        AutoNumber: false, VoucherNumber: "MY-PO-17", SupplierReference: "SELLER-INV-42");
    var manualRequest = XDocument.Parse(TallyXmlBuilder.CreateVoucher("Demo Co", manual, "stable-remote-id"));
    Eq(manualRequest.Root?.Element("HEADER")?.Element("TALLYREQUEST")?.Value, "Import", "request type");
    Eq(manualRequest.Root?.Element("HEADER")?.Element("TYPE")?.Value, "Data", "request type");
    Eq(manualRequest.Root?.Element("HEADER")?.Element("ID")?.Value, "Vouchers", "report");
    Eq(manualRequest.Root?.Element("BODY")?.Element("DESC")?.Element("STATICVARIABLES")?.Element("SVCURRENTCOMPANY")?.Value, "Demo Co", "company");
    Is(manualRequest.Root?.Element("BODY")?.Element("DESC")?.Descendants("SVEXPORTFORMAT").Any() == false, "voucher import must not include export-only settings");
    Eq(manualRequest.Root?.Element("BODY")?.Element("DATA")?.Element("TALLYMESSAGE")?.Elements().Single().Name.LocalName, "VOUCHER", "voucher import shape");
    Eq((string?)manualRequest.Descendants("TALLYMESSAGE").Single().Attribute(XNamespace.Xmlns + "UDF"), "TallyUDF", "UDF namespace");
    var manualXml = manualRequest.Descendants("VOUCHER").Single();
    Eq((string?)manualXml.Attribute("REMOTEID"), "stable-remote-id", "stable import identity");
    Eq((string?)manualXml.Attribute("OBJVIEW"), "Accounting Voucher View", "view");
    Eq(manualXml.Element("DATE")?.Value, "20261120", "date");
    Is(manualXml.Elements().Select(e => e.Name.LocalName).Take(3).SequenceEqual(["DATE", "EFFECTIVEDATE", "VOUCHERTYPENAME"]), "date fields must lead the voucher in Tally import order");
    Eq(manualXml.Element("EFFECTIVEDATE")?.Value, "20261120", "effective date");
    Eq(manualXml.Element("PERSISTEDVIEW")?.Value, "Accounting Voucher View", "persisted view");
    Eq(manualXml.Element("VOUCHERNUMBER")?.Value, "MY-PO-17", "our voucher number");
    Eq(manualXml.Element("REFERENCE")?.Value, "SELLER-INV-42", "seller reference");
    var automatic = manual with { AutoNumber = true, VoucherNumber = null };
    var automaticXml = XDocument.Parse(TallyXmlBuilder.CreateVoucher("Demo Co", automatic)).Descendants("VOUCHER").Single();
    Is(automaticXml.Element("VOUCHERNUMBER") is null, "Tally should assign the number");
    Eq(automaticXml.Element("REFERENCE")?.Value, "SELLER-INV-42", "seller reference");
    await Task.CompletedTask;
});
await T("Cloud wire carries inventory accounting allocations into Tally voucher XML", async () =>
{
    using var json = JsonDocument.Parse("""{"id":"job-inventory","idempotency_key":"inventory-key","operation":"create_voucher","company_guid":"guid-demo","company_name":"Demo Co","voucher":{"voucher_type":"Purchase","date":"2026-11-22","reference":"636","auto_number":true,"lines":[{"ledger":"M/S Supplier","amount":"100.00","is_debit":false,"is_party":true,"bill_ref":"636"},{"ledger":"Purchase Account","amount":"100.00","is_debit":true,"is_inventory_accounting":true}],"inventory":[{"stock_item":"Widget","quantity":"2","unit":"Nos","rate":"50","amount":"100","direction":"in","accounting_ledger":"Purchase Account"}]}}""");
    var job = CloudWire.ParseJob(json.RootElement);
    var voucher = XDocument.Parse(TallyXmlBuilder.CreateVoucher("Demo Co", job.Voucher!)).Descendants("VOUCHER").Single();
    Eq(voucher.Element("ISINVOICE")?.Value, "Yes", "invoice flag");
    Is(!voucher.Elements("LEDGERENTRIES.LIST").Any(entry => entry.Element("LEDGERNAME")?.Value == "Purchase Account"),
        "accounting ledger remained duplicated");
    Eq(voucher.Element("ALLINVENTORYENTRIES.LIST")?.Element("BATCHALLOCATIONS.LIST")?.Element("GODOWNNAME")?.Value,
        "Main Location", "default godown");
    Eq(voucher.Element("ALLINVENTORYENTRIES.LIST")?.Element("BATCHALLOCATIONS.LIST")?.Element("BATCHNAME")?.Value,
        "Primary Batch", "default batch");
    Eq(voucher.Element("ALLINVENTORYENTRIES.LIST")?.Element("ACCOUNTINGALLOCATIONS.LIST")?.Element("LEDGERNAME")?.Value,
        "Purchase Account", "accounting allocation ledger");
    var partyEntry = voucher.Elements("LEDGERENTRIES.LIST")
        .Single(entry => entry.Element("ISPARTYLEDGER")?.Value == "Yes");
    Eq(partyEntry.Element("BILLALLOCATIONS.LIST")?.Element("NAME")?.Value, "636", "supplier bill reference");
    await Task.CompletedTask;
});
await T("Inventory vouchers use the invoice view and preserve their date", async () =>
{
    var spec = new VoucherSpec("Sales", new DateOnly(2026, 11, 23), "INV-2607", "Sales invoice",
        [new VoucherLine("TEZAS GARMENTS", 100m, true, true), new VoucherLine("Sales Account", 100m, false)],
        Inventory: [new VoucherInventoryLine("SALWAR SUIT", "", 1m, "Pcs", 100m, 100m, false)]);
    var voucher = XDocument.Parse(TallyXmlBuilder.CreateVoucher("Demo Co", spec)).Descendants("VOUCHER").Single();
    Eq((string?)voucher.Attribute("OBJVIEW"), "Invoice Voucher View", "invoice view attribute");
    Eq(voucher.Element("PERSISTEDVIEW")?.Value, "Invoice Voucher View", "invoice persisted view");
    Eq(voucher.Element("ISINVOICE")?.Value, "Yes", "invoice flag");
    Eq(voucher.Element("DATE")?.Value, "20261123", "invoice date");
    Eq(voucher.Element("EFFECTIVEDATE")?.Value, "20261123", "invoice effective date");
    await Task.CompletedTask;
});
await T("Invoice XML puts party ledger first before CGST/SGST and allows optional stock group", async () =>
{
    var stockItem = new MasterMutationSpec("stock_item", Name: "BABY SUIT", Parent: "", Unit: "Pcs", Category: "", OpeningBalance: 0m, OpeningRate: 0m);
    Validators.Master(stockItem, create: true);
    var stockDoc = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", stockItem)).Descendants("STOCKITEM").Single();
    Eq(stockDoc.Element("PARENT")?.Value, "", "an unselected stock group must send empty PARENT for TallyPrime");
    Is(stockDoc.Element("CATEGORY") is null, "optional stock category omits CATEGORY");
    Is(stockDoc.Element("OPENINGBALANCE") is null, "zero opening balance on create omits OPENINGBALANCE");
    Is(stockDoc.Element("OPENINGVALUE") is null, "zero opening balance on create omits OPENINGVALUE");
    Is(stockDoc.Element("OPENINGRATE") is null, "zero opening balance on create omits OPENINGRATE");
    Eq(stockDoc.Element("BASEUNITS")?.Value, "Pcs", "base unit");
    var explicitPrimary = stockItem with { Name = "ANOTHER ITEM", Parent = "Primary" };
    var primaryDoc = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", explicitPrimary)).Descendants("STOCKITEM").Single();
    Eq(primaryDoc.Element("PARENT")?.Value, "", "an explicit Primary parent must send empty PARENT for TallyPrime");
    var fetchXml = TallyXmlBuilder.VoucherDetails("Demo Co", new VoucherListQuery(new DateOnly(2026, 11, 1), new DateOnly(2026, 11, 30), IncludeEntries: true));
    Is(fetchXml.Contains("ALLINVENTORYENTRIES.ACCOUNTINGALLOCATIONS.LEDGERNAME"), "voucher fetch must include ALLINVENTORYENTRIES accounting allocations");
    Is(fetchXml.Contains("INVENTORYENTRIES.ACCOUNTINGALLOCATIONS.LEDGERNAME"), "voucher fetch must include INVENTORYENTRIES accounting allocations");

    var salesSpec = new VoucherSpec("Sales", new DateOnly(2026, 11, 23), "637", "Sales invoice 637",
        [
            new("Sales Account", 38160m, false, IsInventoryAccounting: true),
            new("CGST", 954m, false),
            new("SGST", 954m, false),
            new("Aarti Vastralay", 40068m, true, IsParty: true, BillRef: "637"),
        ],
        Inventory:
        [
            new("BABY SUIT", "", 150m, "Pcs", 118m, 17700m, false, AccountingLedger: "Sales Account"),
            new("T.SHIRT ART NO.101/DAUNSHOLDER", "", 124m, "Pcs", 165m, 20460m, false, AccountingLedger: "Sales Account"),
        ]);
    var voucher = XDocument.Parse(TallyXmlBuilder.CreateVoucher("Demo Co", salesSpec)).Descendants("VOUCHER").Single();
    Eq(voucher.Element("PARTYLEDGERNAME")?.Value, "Aarti Vastralay", "party ledger name");
    var ledgerNames = voucher.Elements("LEDGERENTRIES.LIST").Select(entry => entry.Element("LEDGERNAME")?.Value).ToArray();
    Eq(string.Join(",", ledgerNames), "Aarti Vastralay,CGST,SGST", "party ledger must lead LEDGERENTRIES.LIST");
    await Task.CompletedTask;
});
await T("Inventory invoice assigns item amounts to the marked accounting ledger", async () =>
{
    var spec = new VoucherSpec("Purchase", new DateOnly(2026, 11, 22), "INV-636", "Test purchase",
        [
            new("M/S RADHEY KISHAN TRADERS", 40081m, false, true, BillRef: "636"),
            new("Purchase Account", 38172m, true, IsInventoryAccounting: true),
            new("Input CGST", 954.30m, true),
            new("Input SGST", 954.30m, true),
            new("Round Off", 0.40m, true)
        ],
        Inventory:
        [
            new("BABY SUIT", "", 154m, "Pcs", 118m, 18172m, true, AccountingLedger: "Purchase Account"),
            new("ART NO 7500 LADY COTTY", "", 160m, "Pcs", 125m, 20000m, true, AccountingLedger: "Purchase Account")
        ]);
    var voucher = XDocument.Parse(TallyXmlBuilder.CreateVoucher("Demo Co", spec)).Descendants("VOUCHER").Single();
    Is(!voucher.Elements("LEDGERENTRIES.LIST").Any(entry => entry.Element("LEDGERNAME")?.Value == "Purchase Account"),
        "inventory accounting ledger must not also be imported as a standalone ledger entry");
    var allocations = voucher.Elements("ALLINVENTORYENTRIES.LIST")
        .Select(entry => entry.Element("ACCOUNTINGALLOCATIONS.LIST")!).ToList();
    Eq(string.Join(",", allocations.Select(allocation => allocation.Element("LEDGERNAME")?.Value)), "Purchase Account,Purchase Account", "allocation ledgers");
    Eq(string.Join(",", allocations.Select(allocation => allocation.Element("AMOUNT")?.Value)), "-18172.00,-20000.00", "allocation amounts");
    await Task.CompletedTask;
});
await T("Sales invoice includes the buyer party and allocates stock to the sales ledger", async () =>
{
    const string buyer = "Rahman Undergarments";
    var spec = new VoucherSpec("Sales", new DateOnly(2026, 11, 15), "89", "Sales invoice 89",
        [
            new(buyer, 35910m, true, true, BillRef: "89"),
            new("Sales Account", 34200m, false, IsInventoryAccounting: true),
            new("Output CGST", 855m, false),
            new("Output SGST", 855m, false)
        ],
        AutoNumber: true,
        Inventory: [new("Socks in Dozn", "", 300m, "doz", 114m, 34200m, false, AccountingLedger: "Sales Account")]);
    var voucher = XDocument.Parse(TallyXmlBuilder.CreateVoucher("Demo Co", spec)).Descendants("VOUCHER").Single();
    Eq(voucher.Element("PARTYLEDGERNAME")?.Value, buyer, "buyer party ledger");
    var partyEntry = voucher.Elements("LEDGERENTRIES.LIST")
        .Single(entry => entry.Element("ISPARTYLEDGER")?.Value == "Yes");
    Eq(partyEntry.Element("BILLALLOCATIONS.LIST")?.Element("NAME")?.Value, "89", "customer bill reference");
    Eq(partyEntry.Element("BILLALLOCATIONS.LIST")?.Element("AMOUNT")?.Value, "-35910.00", "customer bill amount");
    Is(!voucher.Elements("LEDGERENTRIES.LIST").Any(entry => entry.Element("LEDGERNAME")?.Value == "Sales Account"),
        "sales ledger must be allocated under the stock item rather than duplicated");
    var allocation = voucher.Element("ALLINVENTORYENTRIES.LIST")?.Element("ACCOUNTINGALLOCATIONS.LIST");
    Eq(allocation?.Element("LEDGERNAME")?.Value, "Sales Account", "sales accounting ledger");
    Eq(allocation?.Element("ISDEEMEDPOSITIVE")?.Value, "No", "sales allocation direction");
    Eq(allocation?.Element("AMOUNT")?.Value, "34200.00", "sales allocation amount");
    var exceptionResult = TallyResponseParser.ParseImport("<ENVELOPE><BODY><DATA><IMPORTRESULT><CREATED>0</CREATED><ERRORS>0</ERRORS><EXCEPTIONS>1</EXCEPTIONS></IMPORTRESULT></DATA></BODY></ENVELOPE>");
    Is(exceptionResult.HasErrors && exceptionResult.LineErrors.Single().Contains("exception"), "import exceptions must surface as errors");
    await Task.CompletedTask;
});
await T("Cloud wire and XML support cost-category mutations", async () =>
{
    using var json = JsonDocument.Parse("""{"id":"job-2","idempotency_key":"key-2","operation":"create_cost_category","company_guid":"guid-demo","company_name":"Demo Co","cost_category":{"name":"Departments","allocate_revenue":true,"allocate_non_revenue":false}}""");
    var job = CloudWire.ParseJob(json.RootElement);
    Eq(job.Operation, JobOperation.CreateMaster, "operation");
    Eq(job.Master?.Kind, "cost_category", "kind");
    var body = XDocument.Parse(TallyXmlBuilder.CreateMaster("Demo Co", job.Master!));
    var category = body.Descendants("COSTCATEGORY").Single();
    Eq(category.Element("ALLOCATEREVENUE")?.Value, "Yes", "revenue allocation");
    Eq(category.Element("ALLOCATENONREVENUE")?.Value, "No", "non-revenue allocation");
    await Task.CompletedTask;
});
await T("Voucher update XML identifies the voucher by MASTERID + DATE and alters instead of creating", async () =>
{
    var existing = new VoucherInfo("voucher-guid", "42", "Sales", "S-42", "20261117", false, "WEB-0001", "vch-key-42", "original-remote-id");
    var body = XDocument.Parse(TallyXmlBuilder.UpdateVoucher("Demo Co", existing, Env.Sales("WEB-0001")));
    Eq(body.Root?.Element("HEADER")?.Element("TALLYREQUEST")?.Value, "Import", "request type");
    Eq(body.Root?.Element("HEADER")?.Element("TYPE")?.Value, "Data", "request type");
    var voucher = body.Descendants("VOUCHER").Single();
    Eq((string?)voucher.Attribute("ACTION"), "Alter", "action");
    Eq((string?)voucher.Attribute("TAGNAME"), "MASTERID", "tag name");
    Eq((string?)voucher.Attribute("TAGVALUE"), "42", "tag value");
    Eq((string?)voucher.Attribute("DATE"), "20261117", "original date");
    Eq(voucher.Attribute("REMOTEID"), null, "must omit REMOTEID on Alter or TallyPrime 7.2 creates a duplicate");
    Eq((string?)voucher.Attribute("VCHKEY"), "vch-key-42", "Tally voucher key");
    Eq((string?)voucher.Attribute("OBJVIEW"), "Accounting Voucher View", "view");
    Eq(voucher.Element("GUID")?.Value, "voucher-guid", "guid");
    Eq(voucher.Element("MASTERID")?.Value, "42", "master id");
    Eq(voucher.Element("DATE")?.Value, "20261117", "date");
    var trimmed = XDocument.Parse(TallyXmlBuilder.UpdateVoucher("Demo Co", existing with { MasterId = " 42 ", RemoteId = "x", VchKey = "" }, Env.Sales("WEB-0001"))).Descendants("VOUCHER").Single();
    Eq((string?)trimmed.Attribute("TAGNAME"), "MASTERID", "still uses MASTERID without REMOTEID");
    Eq((string?)trimmed.Attribute("TAGVALUE"), "42", "trims MASTERID whitespace");
    Eq(trimmed.Element("MASTERID")?.Value, "42", "trims MASTERID element whitespace");
    Eq(trimmed.Attribute("REMOTEID"), null, "omits REMOTEID even when existing voucher has one");
    await Throws<ValidationException>(() => Task.Run(() => TallyXmlBuilder.UpdateVoucher("Demo Co",
        existing with { MasterId = "" }, Env.Sales("WEB-0001"))), "VOUCHER_UPDATE_KEY_MISSING");
    await Throws<ValidationException>(() => Task.Run(() => TallyXmlBuilder.UpdateVoucher("Demo Co",
        existing with { Date = "" }, Env.Sales("WEB-0001"))), "VOUCHER_UPDATE_KEY_MISSING");
    await Task.CompletedTask;
});
await T("Voucher update preserves bill allocations and inventory lines through the cloud wire and XML", async () =>
{
    using var json = JsonDocument.Parse("""{"id":"job-edit","idempotency_key":"key-edit","operation":"update_voucher","company_guid":"guid-demo","company_name":"Demo Co","voucher_guid":"voucher-guid","voucher":{"voucher_type":"Sales","date":"2026-11-17","reference":"WEB-EDIT","narration":"Updated","auto_number":true,"lines":[{"ledger":"ABC Traders","amount":"100.00","is_debit":true,"is_party":true,"bill_allocations":[{"name":"INV-1","bill_type":"Agst Ref","amount":"100.00"}]},{"ledger":"Sales Account","amount":"100.00","is_debit":false,"is_party":false}],"inventory":[{"stock_item":"Widget","godown":"Main Location","batch_name":"LOT-1","quantity":"2","unit":"Nos","rate":"50","amount":"100.00","direction":"out"}]}}""");
    var job = CloudWire.ParseJob(json.RootElement);
    var spec = job.Voucher!;
    Eq(spec.Lines[0].BillAllocations?.Single().BillType, "Agst Ref", "bill type");
    Eq(spec.Inventory?.Single().StockItem, "Widget", "stock item");
    var existing = new VoucherInfo("voucher-guid", "42", "Sales", "S-42", "20261117", false, "WEB-EDIT", "vch-key-42", "original-remote-id");
    var xml = XDocument.Parse(TallyXmlBuilder.UpdateVoucher("Demo Co", existing, spec));
    var voucher = xml.Descendants("VOUCHER").Single();
    var allocation = voucher.Descendants("BILLALLOCATIONS.LIST").Single();
    Eq(allocation.Element("NAME")?.Value, "INV-1", "bill reference");
    Eq(allocation.Element("BILLTYPE")?.Value, "Agst Ref", "bill type");
    Eq(allocation.Element("AMOUNT")?.Value, "-100.00", "bill amount sign");
    var inventory = voucher.Element("ALLINVENTORYENTRIES.LIST")!;
    Eq(inventory.Element("STOCKITEMNAME")?.Value, "Widget", "stock item");
    Eq(inventory.Element("ISDEEMEDPOSITIVE")?.Value, "No", "stock direction");
    Eq(inventory.Element("BILLEDQTY")?.Value, "2 Nos", "stock quantity");
    Eq(inventory.Element("BATCHALLOCATIONS.LIST")?.Element("GODOWNNAME")?.Value, "Main Location", "godown");
    Eq(inventory.Element("BATCHALLOCATIONS.LIST")?.Element("BATCHNAME")?.Value, "LOT-1", "batch name");
    await Task.CompletedTask;
});
await T("Voucher detail parser detects bill allocations on ledger entries", async () =>
{
    const string response = "<ENVELOPE><BODY><DATA><COLLECTION><VOUCHER><GUID>g1</GUID><MASTERID>1</MASTERID><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME><VOUCHERNUMBER>S-1</VOUCHERNUMBER><DATE>20260101</DATE><ALLLEDGERENTRIES.LIST><LEDGERNAME>ABC Traders</LEDGERNAME><AMOUNT>-10.00</AMOUNT><BILLALLOCATIONS.LIST><NAME>INV-1</NAME><BILLTYPE>Agst Ref</BILLTYPE><AMOUNT>-10.00</AMOUNT></BILLALLOCATIONS.LIST><BILLALLOCATIONS.LIST><NAME></NAME><BILLTYPE>New Ref</BILLTYPE><AMOUNT>0.00</AMOUNT></BILLALLOCATIONS.LIST></ALLLEDGERENTRIES.LIST><ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>Widget</STOCKITEMNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><BILLEDQTY>2 Nos</BILLEDQTY><RATE>5/Nos</RATE><AMOUNT>10.00</AMOUNT><BATCHALLOCATIONS.LIST><GODOWNNAME>Main Location</GODOWNNAME><BATCHNAME>LOT-1</BATCHNAME><BILLEDQTY>2 Nos</BILLEDQTY><AMOUNT>10.00</AMOUNT></BATCHALLOCATIONS.LIST></ALLINVENTORYENTRIES.LIST></VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>";
    var detail = TallyResponseParser.ParseVoucherDetails(response).Single();
    Is(detail.Entries.Single().HasBillAllocation, "bill allocation was not detected");
    Eq(detail.Entries.Single().BillAllocations?.Single().BillType, "Agst Ref", "bill allocation details");
    Eq(detail.Entries.Single().BillAllocations?.Count, 1, "empty bill allocation was exposed");
    Eq(detail.Inventory.Single().BatchName, "LOT-1", "batch name");
    var request = XDocument.Parse(TallyXmlBuilder.VoucherDetails("Demo Co", new(null, null, IncludeEntries: true)));
    Is(request.Descendants("FETCH").Any(fetch => fetch.Value.Contains("ALLLEDGERENTRIES.BILLALLOCATIONS.NAME") &&
        fetch.Value.Contains("ALLLEDGERENTRIES.BILLALLOCATIONS.BILLTYPE") && fetch.Value.Contains("ALLLEDGERENTRIES.BILLALLOCATIONS.AMOUNT")),
        "bill allocation details were not requested");
    Is(request.Descendants("FETCH").Any(fetch => fetch.Value.Contains("ALLINVENTORYENTRIES.BATCHALLOCATIONS.BATCHNAME") &&
        fetch.Value.Contains("ALLINVENTORYENTRIES.BATCHALLOCATIONS.AMOUNT")), "batch allocation details were not requested");
    var summaryRequest = XDocument.Parse(TallyXmlBuilder.VoucherDetails("Demo Co", new(null, null)));
    var summaryFetch = summaryRequest.Descendants("FETCH").Single().Value;
    Is(summaryFetch.Contains("AMOUNT") && !summaryFetch.Contains("LEDGERENTRIES") &&
        !summaryFetch.Contains("BILLALLOCATIONS") && !summaryFetch.Contains("INVENTORYENTRIES"),
        "voucher summaries requested detailed lines");
    var filterRequest = XDocument.Parse(TallyXmlBuilder.VoucherDetails("Demo Co",
        new(null, null, Ledger: "ABC Traders", IncludeFilterLines: true)));
    var filterFetch = filterRequest.Descendants("FETCH").Single().Value;
    Is(filterFetch.Contains("LEDGERENTRIES.LEDGERNAME") && filterFetch.Contains("INVENTORYENTRIES.STOCKITEMNAME") &&
        !filterFetch.Contains("BILLALLOCATIONS") && !filterFetch.Contains("BATCHALLOCATIONS"),
        "summary filters requested unnecessary detail fields");
    var statementRequest = XDocument.Parse(TallyXmlBuilder.VoucherDetails("Demo Co",
        new(null, null, Ledger: "ABC Traders", IncludeEntries: true, LedgerStatement: true)));
    var statementFetch = statementRequest.Descendants("FETCH").Single().Value;
    Is(statementFetch.Contains("ALLLEDGERENTRIES.LEDGERNAME") && statementFetch.Contains("LEDGERENTRIES.ISDEEMEDPOSITIVE"),
        "ledger statement fields were not requested");
    Is(!statementFetch.Contains("BILLALLOCATIONS") && !statementFetch.Contains("INVENTORYENTRIES"),
        "ledger statement requested unrelated detail fields");
    Is(statementRequest.Descendants("COLLECTION").Single().Element("FILTER")?.Value.Contains("TELedgerStatementMatch") == true,
        "ledger statement was not filtered inside Tally");
    Is(statementRequest.Descendants("SYSTEM").Any(formula =>
        (string?)formula.Attribute("NAME") == "TELedgerStatementLedgerEqual" && formula.Value == "$LedgerName = \"ABC Traders\""),
        "ledger equality formula was not emitted");
    Is(statementRequest.Descendants("SYSTEM").Any(formula =>
        (string?)formula.Attribute("NAME") == "TELedgerStatementNotCancelled" && formula.Value == "NOT $IsCancelled"),
        "cancelled vouchers were not filtered inside Tally");
    await Task.CompletedTask;
});

Console.WriteLine("\n== 2. Company discovery and ledger CRUD (create + read back) ==");
await T("Company discovery returns GUID + name", async () => { using var e = new Env(); var (_, i) = await e.Factory.ResolveAsync(e.Ep, ct); Is(i.Companies.Any(c => c.Guid == "guid-demo" && c.Name == "Demo Co"), "company missing"); });
await T("Ledger listing uses an inline TDL collection and reads opening balances", async () => { using var e = new Env(); e.Mock.LedgerOpeningBalances["Demo Co"]["ABC Traders"] = 42.5m; var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct); var ledgers = await adapter.ListLedgersAsync(e.Ep, "Demo Co", ct); Is(ledgers.Any(l => l.Name == "ABC Traders" && l.OpeningBalance == 42.5m), "ledger/balance missing"); var request = XDocument.Parse(e.Mock.LastExportBody!); Eq(request.Root!.Element("HEADER")!.Element("ID")!.Value, "TELedgerList", "collection id"); Is(request.Descendants("COLLECTION").Any(c => (string?)c.Attribute("NAME") == "TELedgerList" && c.Element("TYPE")?.Value == "Ledger" && c.Element("FETCH")?.Value == "NAME, PARENT, OPENINGBALANCE"), "TDL collection description"); });
await T("Ledger groups are fetched from Tally instead of inferred from existing ledgers", async () => { using var e = new Env(); var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct); var groups = await adapter.ListLedgerGroupsAsync(e.Ep, "Demo Co", ct); Is(groups.Contains("Sundry Debtors") && groups.Contains("Bank Accounts"), "groups missing"); var request = XDocument.Parse(e.Mock.LastExportBody!); Eq(request.Root!.Element("HEADER")!.Element("ID")!.Value, "TELedgerGroups", "collection id"); });
await T("Ledger list removes Tally's invalid XML control reference from the built-in Primary group", async () => { using var e = new Env(); e.Mock.ReadResponseOverride = id => id == "TELedgerList" ? "<ENVELOPE><BODY><DATA><COLLECTION><LEDGER NAME=\"Profit &amp; Loss A/c\"><PARENT>&#4; Primary</PARENT></LEDGER></COLLECTION></DATA></BODY></ENVELOPE>" : null; var (adapter, _) = await e.Factory.ResolveAsync(e.Ep, ct); var ledgers = await adapter.ListLedgersAsync(e.Ep, "Demo Co", ct); Eq(ledgers.Single().Name, "Profit & Loss A/c", "ledger name"); Eq(ledgers.Single().Parent, "Primary", "sanitized parent"); });
await T("Create ledger -> Succeeded, readable from Tally", async () => { using var e = new Env(); var j = await e.Proc.ProcessAsync(e.LJob("l1", "XYZ Suppliers", "Sundry Creditors"), ct); Eq(j.State, JobState.Succeeded, "state"); var (a, _) = await e.Factory.ResolveAsync(e.Ep, ct); Is((await a.ListLedgersAsync(e.Ep, "Demo Co", ct)).Any(l => l.Name == "XYZ Suppliers"), "not readable"); });
await T("Bank ledger create reported as altered succeeds only after exact ledger readback", async () =>
{
    using var e = new Env();
    e.Mock.ReportBankLedgerCreateAsAltered = true;
    var job = e.LJob("bank-ledger-altered", "HDFC Bank - A/c ending 9012", "Bank Accounts");
    job.Ledger = new(job.Ledger!.Name, job.Ledger.Parent, BankAccountNumber: "123456789012");
    Eq((await e.Proc.ProcessAsync(job, ct)).State, JobState.Succeeded, "state");
    Is(e.Mock.Ledgers["Demo Co"].ContainsKey("HDFC Bank - A/c ending 9012"), "bank ledger missing");
});
await T("Bank ledger create reported as altered without exact readback remains failed", async () =>
{
    using var e = new Env();
    e.Mock.ReportBankLedgerCreateAsAltered = true;
    e.Mock.ReadResponseOverride = id => id == "TELedgerList" ? "<COLLECTION/>" : null;
    var job = e.LJob("bank-ledger-no-readback", "HDFC Bank - A/c ending 9012", "Bank Accounts");
    job.Ledger = new(job.Ledger!.Name, job.Ledger.Parent, BankAccountNumber: "123456789012");
    var result = await e.Proc.ProcessAsync(job, ct);
    Eq(result.State, JobState.Failed, "state");
    Eq(result.ErrorCode, "TALLY_NO_EFFECT", "code");
});
await T("Create ledger carries positive and negative opening balances to Tally", async () => { using var e = new Env(); var debit = e.LJob("lb1", "Opening Debit", "Sundry Debtors"); debit.Ledger = new("Opening Debit", "Sundry Debtors", 1250.75m); Eq((await e.Proc.ProcessAsync(debit, ct)).State, JobState.Succeeded, "debit state"); Eq(e.Mock.LedgerOpeningBalances["Demo Co"]["Opening Debit"], 1250.75m, "debit balance"); Is(e.Mock.LastImportBody!.Contains("<OPENINGBALANCE>1250.75</OPENINGBALANCE>"), "debit XML"); var credit = e.LJob("lb2", "Opening Credit", "Sundry Creditors"); credit.Ledger = new("Opening Credit", "Sundry Creditors", -300.25m); Eq((await e.Proc.ProcessAsync(credit, ct)).State, JobState.Succeeded, "credit state"); Eq(e.Mock.LedgerOpeningBalances["Demo Co"]["Opening Credit"], -300.25m, "credit balance"); Is(e.Mock.LastImportBody!.Contains("<OPENINGBALANCE>-300.25</OPENINGBALANCE>"), "credit XML"); });
await T("Update ledger alters parent, name, and opening balance in Tally", async () => { using var e = new Env(); var j = new BridgeJob { Id = "job-lu1", IdempotencyKey = "lu1", Operation = JobOperation.UpdateLedger, CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, LedgerUpdate = new("ABC Traders", "ABC Traders Renamed", "Sundry Creditors", 99.25m) }; Eq((await e.Proc.ProcessAsync(j, ct)).State, JobState.Succeeded, "state"); Is(!e.Mock.Ledgers["Demo Co"].ContainsKey("ABC Traders") && e.Mock.Ledgers["Demo Co"]["ABC Traders Renamed"] == "Sundry Creditors", "ledger not altered"); Eq(e.Mock.LedgerOpeningBalances["Demo Co"]["ABC Traders Renamed"], 99.25m, "opening balance"); Is(e.Mock.LastImportBody!.Contains("ACTION=\"Alter\""), "alter XML missing"); });
await T("Delete ledger includes its target name and removes it from Tally", async () =>
{
    using var e = new Env();
    var j = new BridgeJob { Id = "job-ld1", IdempotencyKey = "ld1", Operation = JobOperation.DeleteLedger, CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, LedgerName = "ABC Traders" };
    Eq((await e.Proc.ProcessAsync(j, ct)).State, JobState.Succeeded, "state");
    Is(!e.Mock.Ledgers["Demo Co"].ContainsKey("ABC Traders"), "ledger still exists");
    var delete = XDocument.Parse(e.Mock.LastImportBody!).Descendants("LEDGER").Single();
    Eq((string?)delete.Attribute("ACTION"), "Delete", "delete action");
    Eq((string?)delete.Attribute("NAME"), "ABC Traders", "target attribute");
    Eq(delete.Element("NAME")?.Value, "ABC Traders", "target element");
});
await T("Uncertain ledger update reconciles from Tally without resending", async () => { using var e = new Env(); var j = new BridgeJob { Id = "job-lu2", IdempotencyKey = "lu2", Operation = JobOperation.UpdateLedger, CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, LedgerUpdate = new("ABC Traders", "Renamed", "Sundry Creditors", 20m) }; e.Mock.QueueFault(Fault.MalformedAfterProcessing); Eq((await e.Proc.ProcessAsync(j, ct)).State, JobState.Uncertain, "uncertain state"); Eq((await e.Proc.ReconcileAsync(j, ct)).State, JobState.Succeeded, "reconciled state"); Eq(e.Mock.ImportRequests, 1, "no resend"); });
await T("Uncertain ledger deletion reconciles from Tally without resending", async () => { using var e = new Env(); var j = new BridgeJob { Id = "job-ld2", IdempotencyKey = "ld2", Operation = JobOperation.DeleteLedger, CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, LedgerName = "ABC Traders" }; e.Mock.QueueFault(Fault.MalformedAfterProcessing); Eq((await e.Proc.ProcessAsync(j, ct)).State, JobState.Uncertain, "uncertain state"); Eq((await e.Proc.ReconcileAsync(j, ct)).State, JobState.Succeeded, "reconciled state"); Eq(e.Mock.ImportRequests, 1, "no resend"); });
await T("Duplicate ledger: HTTP 200 but LINEERROR -> Failed (not success)", async () => { using var e = new Env(); var j = await e.Proc.ProcessAsync(e.LJob("l2", "ABC Traders", "Sundry Debtors"), ct); Eq(j.State, JobState.Failed, "state"); Eq(j.ErrorCode, "TALLY_VALIDATION_ERROR", "code"); Is(j.ErrorMessage!.Contains("already exists"), "msg"); });
await T("Ledger with missing parent group -> Failed", async () => { using var e = new Env(); var j = await e.Proc.ProcessAsync(e.LJob("l3", "New", "No Such Group"), ct); Eq(j.State, JobState.Failed, "state"); Is(j.ErrorMessage!.Contains("does not exist"), "msg"); });
await T("XML-special characters in names are escaped and round-trip", async () => { using var e = new Env(); const string n = "Evil <&\"'> & Sons"; var j = await e.Proc.ProcessAsync(e.LJob("l4", n, "Sundry Debtors"), ct); Eq(j.State, JobState.Succeeded, "state"); Is(e.Mock.Ledgers["Demo Co"].ContainsKey(n), "name mangled"); });

Console.WriteLine("\n== 3. Sales voucher: create + verify ==");
await T("Sales voucher posts and preserves its date in Tally", async () => { using var e = new Env(); var j = await e.Proc.ProcessAsync(e.VJob("v1", "WEB-0001"), ct); Eq(j.State, JobState.Succeeded, "state"); Is(j.ResultVoucherId != null, "no voucher id"); Eq(e.Mock.Vouchers["Demo Co"].Single(v => v.Type == "Sales").Date, "20261117", "posted date"); var (a, _) = await e.Factory.ResolveAsync(e.Ep, ct); Eq((await a.FindVouchersAsync(e.Ep, "Demo Co", new("Sales", "WEB-0001", null), ct)).Count, 1, "found"); });
await T("Purchase invoice imports inventory accounting allocations without duplicating purchase ledger", async () =>
{
    using var e = new Env();
    foreach (var ledger in new[] { "M/S RADHEY KISHAN TRADERS", "Purchase Account", "Input CGST", "Input SGST", "Round Off" })
        e.Mock.Ledgers["Demo Co"][ledger] = "Duties & Taxes";
    var spec = new VoucherSpec("Purchase", new DateOnly(2026, 11, 22), "INV-636", "Purchase invoice 636",
        [
            new("M/S RADHEY KISHAN TRADERS", 40081m, false, true, BillRef: "636"),
            new("Purchase Account", 38172m, true, IsInventoryAccounting: true),
            new("Input CGST", 954.30m, true),
            new("Input SGST", 954.30m, true),
            new("Round Off", 0.40m, true)
        ],
        AutoNumber: true,
        SupplierReference: "636",
        Inventory:
        [
            new("BABY SUIT", "", 154m, "Pcs", 118m, 18172m, true, AccountingLedger: "Purchase Account"),
            new("ART NO 7500 LADY COTTY", "", 160m, "Pcs", 125m, 20000m, true, AccountingLedger: "Purchase Account")
        ]);
    var job = await e.Proc.ProcessAsync(e.VJob("inventory-purchase", "INV-636", spec), ct);
    Eq(job.State, JobState.Succeeded, "state");
    Eq(e.Mock.VoucherCount("Demo Co"), 1, "voucher count");
    var imported = XDocument.Parse(e.Mock.LastImportBody!).Descendants("VOUCHER").Single();
    Is(!imported.Elements("LEDGERENTRIES.LIST").Any(entry => entry.Element("LEDGERNAME")?.Value == "Purchase Account"),
        "purchase ledger was duplicated outside inventory allocation");
    Eq(imported.Descendants("ACCOUNTINGALLOCATIONS.LIST").Count(), 2, "inventory allocations");
    var partyEntry = imported.Elements("LEDGERENTRIES.LIST")
        .Single(entry => entry.Element("ISPARTYLEDGER")?.Value == "Yes");
    Eq(partyEntry.Element("BILLALLOCATIONS.LIST")?.Element("NAME")?.Value, "636", "supplier bill reference");
    Eq(partyEntry.Element("BILLALLOCATIONS.LIST")?.Element("BILLTYPE")?.Value, "New Ref", "supplier bill type");
    Eq(partyEntry.Element("BILLALLOCATIONS.LIST")?.Element("AMOUNT")?.Value, "40081.00", "supplier bill amount");
});
await T("Auto-numbered purchase reconciles by seller reference", async () =>
{
    using var e = new Env();
    var spec = new VoucherSpec("Purchase", new DateOnly(2026, 11, 17), "INTERNAL-JOB-1", "Purchase",
        [new("ABC Traders", 100m, true, true), new("Sales Account", 100m, false)],
        AutoNumber: true, SupplierReference: "SELLER-INV-9");
    var job = new BridgeJob
    {
        Id = "job-purchase-reconcile", IdempotencyKey = "purchase-reconcile", Operation = JobOperation.CreateVoucher,
        CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, Voucher = spec
    };
    e.Mock.QueueFault(Fault.DropAfterProcessing);
    Eq((await e.Proc.ProcessAsync(job, ct)).State, JobState.Uncertain, "initial state");
    Eq((await e.Proc.ReconcileAsync(job, ct)).State, JobState.Succeeded, "reconciled state");
    Eq(e.Mock.Vouchers["Demo Co"].Single(v => v.Type == "Purchase").Reference, "SELLER-INV-9", "seller reference stored");
});
await T("Unbalanced voucher blocked BEFORE any Tally call", async () => { using var e = new Env(); var j = await e.Proc.ProcessAsync(e.VJob("v2", "WEB-0002", Env.Sales("WEB-0002", 1000m, 900m, 50m)), ct); Eq(j.State, JobState.Failed, "state"); Eq(j.ErrorCode, "VALIDATION_UNBALANCED", "code"); Eq(e.Mock.TotalRequests, 0, "requests"); });
await T("3-decimal amount rejected locally", async () => { using var e = new Env(); var j = await e.Proc.ProcessAsync(e.VJob("v3", "WEB-0003", Env.Sales("WEB-0003", 1180.005m, 1000.005m, 180m)), ct); Eq(j.ErrorCode, "VALIDATION_PRECISION", "code"); });
await T("Voucher with unknown ledger -> Failed, nothing created", async () => { using var e = new Env(); var s = new VoucherSpec("Sales", new(2026, 11, 17), "WEB-0004", "", [new("Ghost Ltd", 100m, true), new("Sales Account", 100m, false)]); var j = await e.Proc.ProcessAsync(e.VJob("v4", "WEB-0004", s), ct); Eq(j.State, JobState.Failed, "state"); Eq(e.Mock.VoucherCount("Demo Co"), 0, "vouchers"); });
await T("Duplicate voucher number in Tally -> Failed (LINEERROR detected)", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "WEB-0005"); var j = await e.Proc.ProcessAsync(e.VJob("v5", "WEB-0005"), ct); Eq(j.State, JobState.Failed, "state"); Is(j.ErrorMessage!.Contains("already exists"), "msg"); });
await T("Missing reference rejected (needed for reconciliation)", async () => { using var e = new Env(); var j = await e.Proc.ProcessAsync(e.VJob("v6", "", Env.Sales(" ")), ct); Eq(j.ErrorCode, "VALIDATION_REQUIRED", "code"); });

Console.WriteLine("\n== 4. Idempotency and persistence ==");
await T("Same key dispatched twice -> exactly one voucher, one import request", async () => { using var e = new Env(); await e.Proc.ProcessAsync(e.VJob("dup", "WEB-0010"), ct); var j2 = await e.Proc.ProcessAsync(e.VJob("dup", "WEB-0010"), ct); Eq(j2.State, JobState.Succeeded, "state"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "vouchers"); Eq(e.Mock.ImportRequests, 1, "imports"); });
await T("Idempotency key reused for a different operation is refused", async () => { using var e = new Env(); await e.Proc.ProcessAsync(e.VJob("kx", "WEB-0011"), ct); await Throws<ValidationException>(() => e.Proc.ProcessAsync(e.LJob("kx", "Z", "Sundry Debtors"), ct), "IDEMPOTENCY_KEY_REUSE"); });
await T("Succeeded job survives restart; duplicate after restart is NOT resent", async () => { using var e = new Env(storePath: P("s1.json")); await e.Proc.ProcessAsync(e.VJob("p1", "WEB-0012"), ct); e.Restart(); var j = await e.Proc.ProcessAsync(e.VJob("p1", "WEB-0012"), ct); Eq(j.State, JobState.Succeeded, "state"); Eq(e.Mock.ImportRequests, 1, "imports"); Is(j.History.Count > 0, "history lost"); });
await T("Concurrency: 20 distinct + 20 duplicates of one key -> 21 vouchers", async () => { using var e = new Env(); var tasks = new List<Task>(); for (int i = 0; i < 20; i++) { var n = i; tasks.Add(Task.Run(() => e.Proc.ProcessAsync(e.VJob("c" + n, "CC-" + n), ct))); } for (int i = 0; i < 20; i++) tasks.Add(Task.Run(() => e.Proc.ProcessAsync(e.VJob("same", "CC-SAME"), ct))); await Task.WhenAll(tasks); Eq(e.Mock.VoucherCount("Demo Co"), 21, "vouchers"); Eq(e.Mock.ImportRequests, 21, "imports"); });

Console.WriteLine("\n== 5. UNCERTAIN handling and reconciliation (no duplicate postings) ==");
await T("Response lost AFTER Tally created voucher -> Uncertain, NOT resent, reconcile finds it", async () => { using var e = new Env(); e.Mock.QueueFault(Fault.DropAfterProcessing); var j = await e.Proc.ProcessAsync(e.VJob("u1", "WEB-0020"), ct); Eq(j.State, JobState.Uncertain, "state"); Eq(e.Mock.ImportRequests, 1, "no hidden retry"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "created"); var r = await e.Proc.ProcessAsync(e.VJob("u1", "WEB-0020"), ct); Eq(r.State, JobState.Succeeded, "reconciled"); Is(r.Reconciled, "flag"); Eq(e.Mock.ImportRequests, 1, "still one import"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "still one voucher"); });
await T("Voucher update alters the existing voucher in place via MASTERID + DATE without duplicating", async () =>
{
    using var e = new Env();
    var guid = e.Mock.SeedVoucherWithLines("Demo Co", "Sales", "S-EDIT", "20261117",
        new MockVoucherExtra(Party: "ABC Traders", Entries: [("ABC Traders", -1180m), ("Sales Account", 1000m), ("Output GST", 180m)]),
        reference: "OLD-REF", remoteId: "original-remote-id");
    var job = new BridgeJob
    {
        Id = "job-update-voucher", IdempotencyKey = "update-voucher", Operation = JobOperation.UpdateVoucher,
        CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, VoucherGuid = guid,
        Voucher = Env.Sales("UPDATED-REF") with { Narration = "Updated voucher" }
    };
    var result = await e.Proc.ProcessAsync(job, ct);
    Eq(result.State, JobState.Succeeded, "job state");
    Eq(e.Mock.VoucherCount("Demo Co"), 1, "no duplicate voucher");
    Eq(e.Mock.ImportRequests, 1, "single alter import was sent");
    Eq(e.Mock.VoucherExtras[guid].Narration, "Updated voucher", "narration updated in place");
});
await T("Voucher update without Tally MASTERID fails before sending an import", async () =>
{
    using var e = new Env();
    var guid = e.Mock.SeedVoucherWithLines("Demo Co", "Sales", "S-EDIT", "20261117",
        new MockVoucherExtra(Entries: [("ABC Traders", -1180m), ("Sales Account", 1000m), ("Output GST", 180m)]));
    e.Mock.ReadResponseOverride = id => id == "TEVoucherLookup"
        ? "<ENVELOPE><BODY><DATA><COLLECTION><VOUCHER GUID=\"" + guid + "\" VCHTYPE=\"Sales\" NUMBER=\"S-EDIT\" DATE=\"20261117\"/></COLLECTION></DATA></BODY></ENVELOPE>"
        : null;
    var job = new BridgeJob
    {
        Id = "job-update-no-key", IdempotencyKey = "update-no-key", Operation = JobOperation.UpdateVoucher,
        CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, VoucherGuid = guid, Voucher = Env.Sales("UPDATED-REF")
    };
    var result = await e.Proc.ProcessAsync(job, ct);
    Eq(result.State, JobState.Failed, "job state");
    Eq(result.ErrorCode, "VOUCHER_UPDATE_KEY_MISSING", "error code");
    Eq(e.Mock.ImportRequests, 0, "no import was sent");
    Eq(e.Mock.VoucherCount("Demo Co"), 1, "no duplicate voucher");
});
await T("Voucher update without an original REMOTEID succeeds via MASTERID + DATE", async () =>
{
    using var e = new Env();
    var guid = e.Mock.SeedVoucherWithLines("Demo Co", "Sales", "S-EDIT", "20261117",
        new MockVoucherExtra(Entries: [("ABC Traders", -1180m), ("Sales Account", 1000m), ("Output GST", 180m)]));
    var job = new BridgeJob
    {
        Id = "job-update-no-remote-id", IdempotencyKey = "update-no-remote-id", Operation = JobOperation.UpdateVoucher,
        CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, VoucherGuid = guid, Voucher = Env.Sales("UPDATED-REF")
    };
    var result = await e.Proc.ProcessAsync(job, ct);
    Eq(result.State, JobState.Succeeded, "job state");
    Eq(e.Mock.ImportRequests, 1, "alter import sent");
    Eq(e.Mock.VoucherCount("Demo Co"), 1, "no duplicate voucher");
});
await T("Voucher with a prior duplicate-producing update is blocked under new idempotency keys", async () =>
{
    using var e = new Env();
    var guid = e.Mock.SeedVoucherWithLines("Demo Co", "Sales", "S-EDIT", "20261117",
        new MockVoucherExtra(Entries: [("ABC Traders", -1180m), ("Sales Account", 1000m), ("Output GST", 180m)]),
        remoteId: "original-remote-id");
    e.Store.Save(new BridgeJob
    {
        Id = "prior-duplicate", IdempotencyKey = "prior-duplicate", Operation = JobOperation.UpdateVoucher,
        CompanyGuid = Env.Co.Guid, VoucherGuid = guid, ErrorCode = "TALLY_UPDATE_CREATED_DUPLICATE",
        UpdateStrategy = JobProcessorStrategy.CurrentVoucherUpdate,
        State = JobState.ManualReview
    });
    var job = new BridgeJob
    {
        Id = "job-update-blocked", IdempotencyKey = "update-blocked", Operation = JobOperation.UpdateVoucher,
        CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, VoucherGuid = guid, Voucher = Env.Sales("UPDATED-REF")
    };
    var result = await e.Proc.ProcessAsync(job, ct);
    Eq(result.State, JobState.ManualReview, "job state");
    Eq(result.ErrorCode, "VOUCHER_UPDATE_BLOCKED_AFTER_DUPLICATE", "error code");
    Eq(e.Mock.ImportRequests, 0, "no import was sent");
});
await T("Voucher blocked by a legacy pre-v1.0.15 REMOTEID duplicate can be updated with the current strategy", async () =>
{
    using var e = new Env();
    var guid = e.Mock.SeedVoucherWithLines("Demo Co", "Sales", "S-LEGACY", "20261117",
        new MockVoucherExtra(Entries: [("ABC Traders", -1180m), ("Sales Account", 1000m), ("Output GST", 180m)]),
        remoteId: "original-remote-id");
    e.Store.Save(new BridgeJob
    {
        Id = "legacy-dup", IdempotencyKey = "legacy-dup", Operation = JobOperation.UpdateVoucher,
        CompanyGuid = Env.Co.Guid, VoucherGuid = guid, ErrorCode = "TALLY_UPDATE_CREATED_DUPLICATE",
        UpdateStrategy = "",
        State = JobState.ManualReview
    });
    var job = new BridgeJob
    {
        Id = "job-update-unblocked", IdempotencyKey = "update-unblocked", Operation = JobOperation.UpdateVoucher,
        CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, VoucherGuid = guid, Voucher = Env.Sales("UNBLOCKED-REF")
    };
    var result = await e.Proc.ProcessAsync(job, ct);
    Eq(result.State, JobState.Succeeded, "legacy duplicate block lifted for fixed strategy");
    Eq(e.Mock.ImportRequests, 1, "one alter sent");
    Eq(e.Mock.VoucherCount("Demo Co"), 1, "no duplicate created");
});
await T("Connection dropped BEFORE processing -> Uncertain -> not found -> Failed -> retry -> exactly one voucher", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "UNRELATED-1"); e.Mock.QueueFault(Fault.DropBeforeProcessing); var j = await e.Proc.ProcessAsync(e.VJob("u2", "WEB-0021"), ct); Eq(j.State, JobState.Uncertain, "state"); var r = await e.Proc.ProcessAsync(e.VJob("u2", "WEB-0021"), ct); Eq(r.State, JobState.Failed, "after reconcile"); Eq(r.ErrorCode, "NOT_FOUND_SAFE_TO_RETRY", "code"); var rr = await e.Proc.RetryAsync("u2", ct); Eq(rr.State, JobState.Succeeded, "retry"); Eq(e.Mock.VoucherCount("Demo Co"), 2, "vouchers"); });
await T("Request timeout -> Uncertain, later reconciled (voucher did exist)", async () => { using var e = new Env(timeoutSec: 1); e.Mock.SlowMs = 2500; e.Mock.QueueFault(Fault.SlowAfterProcessing); var j = await e.Proc.ProcessAsync(e.VJob("u3", "WEB-0022"), ct); Eq(j.State, JobState.Uncertain, "state"); Eq(j.ErrorCode, "TRANSPORT_TIMEOUT", "code"); var r = await e.Proc.ProcessAsync(e.VJob("u3", "WEB-0022"), ct); Eq(r.State, JobState.Succeeded, "reconciled"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "vouchers"); });
await T("HTTP 500 after processing -> Uncertain (never assumed failed)", async () => { using var e = new Env(); e.Mock.QueueFault(Fault.Http500AfterProcessing); var j = await e.Proc.ProcessAsync(e.VJob("u4", "WEB-0023"), ct); Eq(j.State, JobState.Uncertain, "state"); var r = await e.Proc.ProcessAsync(e.VJob("u4", "WEB-0023"), ct); Eq(r.State, JobState.Succeeded, "reconciled"); });
await T("Malformed 200 response to a write -> Uncertain (untrusted reply)", async () => { using var e = new Env(); e.Mock.QueueFault(Fault.MalformedAfterProcessing); var j = await e.Proc.ProcessAsync(e.VJob("u5", "WEB-0024"), ct); Eq(j.State, JobState.Uncertain, "state"); });
await T("Ambiguous match in Tally -> ManualReview, no auto action", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "WEB-0025"); e.Mock.SeedVoucher("Demo Co", "Sales", "WEB-0025"); e.Mock.QueueFault(Fault.DropBeforeProcessing); await e.Proc.ProcessAsync(e.VJob("u6", "WEB-0025"), ct); var r = await e.Proc.ProcessAsync(e.VJob("u6", "WEB-0025"), ct); Eq(r.State, JobState.ManualReview, "state"); });
await T("Uncertain job cannot be retried before reconciliation", async () => { using var e = new Env(); e.Mock.QueueFault(Fault.DropAfterProcessing); await e.Proc.ProcessAsync(e.VJob("u7", "WEB-0026"), ct); await Throws<ValidationException>(() => e.Proc.RetryAsync("u7", ct), "RETRY_NOT_ALLOWED"); });
await T("Tally down at connect time -> Failed (not Uncertain); retry works once Tally is back", async () => { using var e = new Env(); e.Mock.Stop(); var j = await e.Proc.ProcessAsync(e.VJob("d1", "WEB-0027"), ct); Eq(j.State, JobState.Failed, "state"); Eq(j.ErrorCode, "TRANSPORT_CONNECTFAILED", "code"); e.Mock.Start(); var r = await e.Proc.RetryAsync("d1", ct); Eq(r.State, JobState.Succeeded, "retry"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "vouchers"); });
await T("Reconcile while Tally still unreachable -> stays Uncertain", async () => { using var e = new Env(); e.Mock.QueueFault(Fault.DropAfterProcessing); await e.Proc.ProcessAsync(e.VJob("d2", "WEB-0028"), ct); e.Mock.Stop(); var r = await e.Proc.ProcessAsync(e.VJob("d2", "WEB-0028"), ct); Eq(r.State, JobState.Uncertain, "state"); e.Mock.Start(); var r2 = await e.Proc.ProcessAsync(e.VJob("d2", "WEB-0028"), ct); Eq(r2.State, JobState.Succeeded, "state2"); });
await T("Ledger create with lost response -> reconciled by name", async () => { using var e = new Env(); e.Mock.QueueFault(Fault.DropAfterProcessing); var j = await e.Proc.ProcessAsync(e.LJob("ul", "Lost Resp Ltd", "Sundry Debtors"), ct); Eq(j.State, JobState.Uncertain, "state"); var r = await e.Proc.ProcessAsync(e.LJob("ul", "Lost Resp Ltd", "Sundry Debtors"), ct); Eq(r.State, JobState.Succeeded, "reconciled"); });

Console.WriteLine("\n== 6. Crash recovery and state machine ==");
await T("Restart while Processing -> Uncertain; restart while Accepted -> Queued; Uncertain survives on disk", async () => { using var e = new Env(storePath: P("s2.json")); e.Mock.SeedVoucher("Demo Co", "Sales", "UNRELATED-2"); var a = e.VJob("r1", "WEB-0030"); a.State = JobState.Processing; e.Store.Save(a); var b = e.VJob("r2", "WEB-0031"); b.State = JobState.Accepted; e.Store.Save(b); e.Restart(); Eq(e.Store.GetByKey("r1")!.State, JobState.Uncertain, "r1"); Eq(e.Store.GetByKey("r2")!.State, JobState.Queued, "r2"); e.Restart(); Eq(e.Store.GetByKey("r1")!.State, JobState.Uncertain, "r1 persisted"); var r = await e.Proc.ProcessAsync(e.VJob("r1", "WEB-0030"), ct); Eq(r.State, JobState.Failed, "reconciled: not in Tally"); Eq(r.ErrorCode, "NOT_FOUND_SAFE_TO_RETRY", "code"); });
await T("Illegal state transitions are rejected", () => { var j = new BridgeJob { State = JobState.Succeeded }; try { JobStateMachine.Move(j, JobState.Queued); } catch (InvalidOperationException) { var k = new BridgeJob { State = JobState.Failed }; try { JobStateMachine.Move(k, JobState.Succeeded); } catch (InvalidOperationException) { return Task.CompletedTask; } } throw new Exception("illegal transition allowed"); });

Console.WriteLine("\n== 7. Cancel voucher ==");
await T("Cancel by GUID succeeds; cancel with lost response reconciles as already cancelled", async () => { using var e = new Env(); await e.Proc.ProcessAsync(e.VJob("x1", "WEB-0040"), ct); var (a, _) = await e.Factory.ResolveAsync(e.Ep, ct); var v = (await a.FindVouchersAsync(e.Ep, "Demo Co", new("Sales", "WEB-0040", null), ct))[0]; var c = new BridgeJob { Id = "c", IdempotencyKey = "x1-cancel", Operation = JobOperation.CancelVoucher, CompanyGuid = Env.Co.Guid, CompanyName = "Demo Co", Endpoint = e.Ep, VoucherType = "Sales", VoucherGuid = v.Guid }; e.Mock.QueueFault(Fault.DropAfterProcessing); var j = await e.Proc.ProcessAsync(c, ct); Eq(j.State, JobState.Uncertain, "state"); var r = await e.Proc.ProcessAsync(c, ct); Eq(r.State, JobState.Succeeded, "reconciled"); Is(r.Reconciled, "flag"); Is(e.Mock.Vouchers["Demo Co"][0].Cancelled, "not cancelled"); });
await T("Cancel without GUID (number only) refused", async () => { using var e = new Env(); var c = new BridgeJob { IdempotencyKey = "x2", Operation = JobOperation.CancelVoucher, CompanyGuid = Env.Co.Guid, CompanyName = "Demo Co", Endpoint = e.Ep, VoucherType = "Sales" }; var j = await e.Proc.ProcessAsync(c, ct); Eq(j.ErrorCode, "VALIDATION_REQUIRED", "code"); });

Console.WriteLine("\n== 8. Company safety ==");
await T("Company not loaded in Tally -> Failed, no write sent", async () => { using var e = new Env(); var j = e.VJob("co1", "WEB-0050"); j.CompanyGuid = "guid-other"; var r = await e.Proc.ProcessAsync(j, ct); Eq(r.ErrorCode, "COMPANY_NOT_LOADED", "code"); Eq(e.Mock.ImportRequests, 0, "imports"); });
await T("Same GUID but renamed company -> COMPANY_MISMATCH, no write sent", async () => { using var e = new Env(); var j = e.VJob("co2", "WEB-0051"); j.CompanyName = "Old Name"; var r = await e.Proc.ProcessAsync(j, ct); Eq(r.ErrorCode, "COMPANY_MISMATCH", "code"); Eq(e.Mock.ImportRequests, 0, "imports"); });

Console.WriteLine("\n== 9. Security: host trust, operation policy, XML safety ==");
await T("Unapproved Tally host blocked; zero network traffic to it", async () => { using var e = new Env(); using var rogue = new MockTallyServer(); rogue.AddCompany("g", "Rogue"); rogue.Start(); var j = e.VJob("s1", "WEB-0060"); j.Endpoint = new("127.0.0.1", rogue.Port); var r = await e.Proc.ProcessAsync(j, ct); Eq(r.ErrorCode, "HOST_NOT_APPROVED", "code"); Eq(rogue.TotalRequests, 0, "rogue traffic"); });
await T("DeleteVoucher denied by default policy", async () => { using var e = new Env(); var j = new BridgeJob { IdempotencyKey = "s2", Operation = JobOperation.DeleteVoucher, CompanyGuid = Env.Co.Guid, CompanyName = "Demo Co", Endpoint = e.Ep, VoucherGuid = "g", VoucherType = "Sales" }; var r = await e.Proc.ProcessAsync(j, ct); Eq(r.ErrorCode, "OPERATION_NOT_ALLOWED", "code"); Eq(e.Mock.TotalRequests, 0, "requests"); });
await T("Malicious DOCTYPE/XXE response is rejected, not parsed", async () => { using var e = new Env(); e.Mock.ReadResponseOverride = _ => "<?xml version=\"1.0\"?><!DOCTYPE x [<!ENTITY a SYSTEM \"file:///etc/passwd\">]><ENVELOPE>&a;</ENVELOPE>"; await Throws<TallyProtocolException>(() => e.Factory.ResolveAsync(e.Ep, ct), "TALLY_INVALID_XML"); });
await T("Oversized response is cut off at the limit", async () => { using var e = new Env(maxBytes: 1 << 20); e.Mock.ReadResponseOverride = _ => new string('A', 3_000_000); var ex = await Throws<TallyTransportException>(() => e.Factory.ResolveAsync(e.Ep, ct)); Eq(ex.Failure, TransportFailure.ResponseTooLarge, "failure"); });
await T("Plain-text Tally error body (RESPONSE) is treated as rejection", async () => { using var e = new Env(); var (a, _) = await e.Factory.ResolveAsync(e.Ep, ct); await Throws<TallyRejectedException>(() => a.ListLedgersAsync(e.Ep, "Not Loaded Co", ct)); });
await T("Concurrent Bridge reads are serialized per Tally endpoint", async () =>
{
    using var portProbe = new TcpListener(IPAddress.Loopback, 0);
    portProbe.Start();
    var endpoint = new TallyEndpoint("127.0.0.1", ((IPEndPoint)portProbe.LocalEndpoint).Port);
    portProbe.Stop();
    using var listener = new HttpListener();
    listener.Prefixes.Add($"http://127.0.0.1:{endpoint.Port}/");
    listener.Start();
    var active = 0;
    var maximum = 0;
    var server = Task.Run(async () =>
    {
        var handlers = new List<Task>();
        for (var i = 0; i < 4; i++)
        {
            var request = await listener.GetContextAsync();
            handlers.Add(Task.Run(async () =>
            {
                var now = Interlocked.Increment(ref active);
                int observed;
                while (now > (observed = Volatile.Read(ref maximum))
                    && Interlocked.CompareExchange(ref maximum, now, observed) != observed) { }
                await request.Request.InputStream.CopyToAsync(Stream.Null);
                await Task.Delay(50);
                var bytes = Encoding.UTF8.GetBytes("<RESPONSE>OK</RESPONSE>");
                request.Response.ContentType = "text/xml";
                request.Response.ContentLength64 = bytes.Length;
                await request.Response.OutputStream.WriteAsync(bytes);
                request.Response.Close();
                Interlocked.Decrement(ref active);
            }));
        }
        await Task.WhenAll(handlers);
    });
    var client = new TallyHttpClient(new TrustPolicy([endpoint]), TimeSpan.FromSeconds(5));
    await Task.WhenAll(Enumerable.Range(0, 4).Select(_ => client.SendAsync(endpoint, "<ENVELOPE />", ct)));
    await server;
    Eq(maximum, 1, "overlapping Tally requests");
});

Console.WriteLine("\n== 10. Pairing, credentials, heartbeat, job protocol ==");
var jsonOpt = new JsonSerializerOptions { PropertyNameCaseInsensitive = true, Converters = { new JsonStringEnumConverter() } };
ConnectorAgent MakeAgent(Env e, FakeCloud cloud, string credFile, string keyFile, IEnumerable<TallyEndpoint>? extra = null) =>
    new(new ConnectorConfig("Office PC 01", new[] { e.Ep }.Concat(extra ?? []).ToList(), [new(Env.Co.Guid, Env.Co.Name, e.Ep)]), cloud,
        new DeviceCredentialStore(credFile, new AesGcmProtector(keyFile)), e.Factory, e.Proc, e.Store);
await T("One-time pairing: credentials stored encrypted; code cannot be reused", async () => { using var e = new Env(); var cloud = new FakeCloud { Codes = { "PAIR-123" } }; var cf = P("cred.bin"); var ag = MakeAgent(e, cloud, cf, P("key.bin")); var c = await ag.EnsurePairedAsync("PAIR-123", ct); Eq(c.ConnectorId, "conn-001", "id"); Is(!System.Text.Encoding.UTF8.GetString(File.ReadAllBytes(cf)).Contains("SECRET-DEVICE-TOKEN"), "token stored in plaintext!"); var c2 = await ag.EnsurePairedAsync(null, ct); Eq(c2.DeviceToken, c.DeviceToken, "reload"); var ag2 = MakeAgent(e, cloud, P("cred2.bin"), P("key2.bin")); await Throws<BridgeException>(() => ag2.EnsurePairedAsync("PAIR-123", ct), "PAIRING_CODE_INVALID"); });
await T("Unpaired connector refuses to run without a pairing code", async () => { using var e = new Env(); var ag = MakeAgent(e, new FakeCloud(), P("cred3.bin"), P("key3.bin")); await Throws<BridgeException>(() => ag.EnsurePairedAsync(null, ct), "NOT_PAIRED"); });
await T("Heartbeat matches blueprint shape incl. unreachable host + metrics", async () => { using var e = new Env(); var dead = new TallyEndpoint("127.0.0.1", FreePort()); var cloud = new FakeCloud { Codes = { "H1" } }; var ag = MakeAgent(e, cloud, P("cred4.bin"), P("key4.bin"), [dead]); var envx = new Env(extraApproved: [dead]); await ag.EnsurePairedAsync("H1", ct); var agent = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep, dead], [new(Env.Co.Guid, "Demo Co", e.Ep)]), cloud, new DeviceCredentialStore(P("cred4.bin"), new AesGcmProtector(P("key4.bin"))), new AdapterFactory(new TallyHttpClient(new TrustPolicy([e.Ep, dead]), TimeSpan.FromSeconds(3), 1 << 20, TimeSpan.FromSeconds(2))), e.Proc, e.Store); var hb = await agent.SendHeartbeatAsync(ct); envx.Dispose(); Eq(hb.ConnectorId, "conn-001", "id"); Eq(hb.TallyInstances.Count, 2, "instances"); Is(hb.TallyInstances[0].Reachable && hb.TallyInstances[0].Version == "TallyPrime 6.0", "live instance"); Is(!hb.TallyInstances[1].Reachable, "dead instance"); Is(hb.ActiveCompanies.Any(c => c.CompanyGuid == "guid-demo"), "companies"); var json = JsonSerializer.Serialize(hb); Is(json.Contains("\"connector_id\"") && json.Contains("\"active_companies\"") && json.Contains("\"pending_jobs\""), "json shape"); });
await T("Heartbeat reuses Tally discovery between refreshes", async () =>
{
    using var e = new Env();
    var cloud = new FakeCloud { Codes = { "CACHE" } };
    var clock = new FakeClock();
    var credentials = new DeviceCredentialStore(P("heartbeat-cache.cred"), new AesGcmProtector(P("heartbeat-cache.key")));
    var agent = new ConnectorAgent(
        new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]),
        cloud, credentials, e.Factory, e.Proc, e.Store, timeProvider: clock);
    await agent.EnsurePairedAsync("CACHE", ct);

    await agent.SendHeartbeatAsync(ct);
    var firstProbeRequestCount = e.Mock.TotalRequests;
    await agent.SendHeartbeatAsync(ct);
    Eq(e.Mock.TotalRequests, firstProbeRequestCount, "discovery request during cache lifetime");

    clock.Advance(TimeSpan.FromMinutes(5));
    await agent.SendHeartbeatAsync(ct);
    Eq(e.Mock.TotalRequests, firstProbeRequestCount + 1, "discovery request after cache expiration");
});
await T("Frozen Tally read cooldown skips hammering timed-out endpoints for heartbeat and read queries", async () =>
{
    using var e = new Env();
    var clock = new FakeClock();
    var http = new TallyHttpClient(e.Policy, TimeSpan.FromMilliseconds(200), freezeCooldown: TimeSpan.FromSeconds(15), timeProvider: clock);
    var factory = new AdapterFactory(http);
    var q = new BridgeQueries(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]), factory, e.Policy);
    var cloud = new FakeCloud { Codes = { "FRZ" } };
    var credentials = new DeviceCredentialStore(P("freeze-guard.cred"), new AesGcmProtector(P("freeze-guard.key")));
    var agent = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]),
        cloud, credentials, factory, new JobProcessor(e.Store, factory, e.Policy, clock), e.Store,
        tallyDiscoveryCacheDuration: TimeSpan.FromSeconds(1), tallyHeartbeatProbeTimeout: TimeSpan.FromSeconds(5), timeProvider: clock);
    await agent.EnsurePairedAsync("FRZ", ct);

    e.Mock.SlowMs = 800;
    e.Mock.QueueFault(Fault.SlowAfterProcessing);
    var timedOutJob = await new JobProcessor(e.Store, factory, e.Policy, clock).ProcessAsync(e.VJob("frz-1", "WEB-FRZ"), ct);
    Eq(timedOutJob.State, JobState.Uncertain, "frozen write turns Uncertain");
    Is(http.IsCoolingDown(e.Ep), "cooldown must activate after Tally timeout");

    var requestsDuringFreeze = e.Mock.TotalRequests;
    await Throws<TallyTransportException>(() => q.ListMastersAsync(Env.Co.Guid, "unit", null, null, ct), "TRANSPORT_TIMEOUT");
    Eq(e.Mock.TotalRequests, requestsDuringFreeze, "read query during freeze cooldown must fail fast without hitting Tally");

    var hbFrozen = await agent.SendHeartbeatAsync(ct);
    Is(!hbFrozen.TallyInstances.Single().Reachable, "heartbeat during cooldown marks endpoint unreachable without probing");
    Eq(e.Mock.TotalRequests, requestsDuringFreeze, "heartbeat during freeze cooldown must not probe Tally");

    clock.Advance(TimeSpan.FromSeconds(16));
    Is(!http.IsCoolingDown(e.Ep), "cooldown expires after 15s");
    var ledgers = await q.ListLedgersAsync(Env.Co.Guid, ct);
    Is(ledgers.Count > 0, "reads recover automatically after cooldown");
});
await T("Agent: cloud job -> accepted + completed events, voucher in Tally; host fields from cloud are ignored", async () => { using var e = new Env(); var cloud = new FakeCloud(); var ag = MakeAgent(e, cloud, P("c5.bin"), P("k5.bin")); var raw = """{"id":"j1","idempotency_key":"agent-1","operation":"CreateVoucher","company_guid":"guid-demo","tally_host":"10.9.9.9","tally_port":9000,"voucher":{"VoucherType":"Sales","Date":"2026-11-17","Reference":"WEB-0070","Narration":"x","Lines":[{"Ledger":"ABC Traders","Amount":1180.00,"IsDebit":true},{"Ledger":"Sales Account","Amount":1000.00,"IsDebit":false},{"Ledger":"Output GST","Amount":180.00,"IsDebit":false}]}}"""; cloud.Jobs.Enqueue(JsonSerializer.Deserialize<JobEnvelope>(raw, jsonOpt)!); Eq(await ag.RunOnceAsync(ct), 1, "jobs"); Eq(cloud.Events.Select(x => x.Event).ToArray().Length, 2, "events"); Eq(cloud.Events[0].Event, "job.accepted", "first"); Eq(cloud.Events[1].Event, "job.completed", "second"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "voucher"); });
await T("Agent: job for a company not assigned to this connector -> failed event", async () => { using var e = new Env(); var cloud = new FakeCloud(); var ag = MakeAgent(e, cloud, P("c6.bin"), P("k6.bin")); cloud.Jobs.Enqueue(new("j2", "agent-2", JobOperation.CreateVoucher, "guid-not-mine", null, Env.Sales("X"))); await ag.RunOnceAsync(ct); Eq(cloud.Events.Last().ErrorCode, "COMPANY_NOT_ASSIGNED", "code"); Eq(e.Mock.TotalRequests, 0, "traffic"); });
await T("Agent: cloud re-delivers same job twice -> one voucher, both reported", async () => { using var e = new Env(); var cloud = new FakeCloud(); var ag = MakeAgent(e, cloud, P("c7.bin"), P("k7.bin")); var env1 = new JobEnvelope("j3", "agent-3", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0071")); cloud.Jobs.Enqueue(env1); cloud.Jobs.Enqueue(env1); await ag.RunOnceAsync(ct); Eq(e.Mock.VoucherCount("Demo Co"), 1, "vouchers"); Eq(cloud.Events.Count(x => x.Event == "job.completed"), 2, "completions"); });
await T("Agent: lost response is reported as job.uncertain (never as success)", async () => { using var e = new Env(); var cloud = new FakeCloud(); var ag = MakeAgent(e, cloud, P("c8.bin"), P("k8.bin")); e.Mock.QueueFault(Fault.DropAfterProcessing); cloud.Jobs.Enqueue(new("j4", "agent-4", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0072"))); await ag.RunOnceAsync(ct); Eq(cloud.Events.Last().Event, "job.uncertain", "event"); });

Console.WriteLine("\n== 11. Review hardening: response shapes, safe reconcile, outbox, sweep ==");
await T("Import answered with bare RESPONSE root + counts is accepted (not mistaken for an error)", async () => { using var e = new Env(); e.Mock.ImportAsResponseRoot = true; var j = await e.Proc.ProcessAsync(e.VJob("h1", "WEB-0100"), ct); Eq(j.State, JobState.Succeeded, "state"); Is(j.ResultVoucherId != null, "voucher id"); var l = await e.Proc.ProcessAsync(e.LJob("h1l", "New Ledger", "Sundry Debtors"), ct); Eq(l.State, JobState.Succeeded, "ledger"); });
await T("RESPONSE-root shape: LINEERROR inside it still fails the job", async () => { using var e = new Env(); e.Mock.ImportAsResponseRoot = true; e.Mock.SeedVoucher("Demo Co", "Sales", "WEB-0101"); var j = await e.Proc.ProcessAsync(e.VJob("h2", "WEB-0101"), ct); Eq(j.State, JobState.Failed, "state"); Is(j.ErrorMessage!.Contains("already exists"), "msg"); });
await T("Plain-text RESPONSE to an import is still a rejection", async () => { Throws<TallyRejectedException>(() => { TallyResponseParser.ParseImport("<RESPONSE>Company 'X' is not loaded</RESPONSE>"); return Task.CompletedTask; }).GetAwaiter().GetResult(); await Task.CompletedTask; });
await T("IGNORED items in an import reply are treated as failure", async () => { var r = TallyResponseParser.ParseImport("<RESPONSE><CREATED>0</CREATED><IGNORED>1</IGNORED><ERRORS>0</ERRORS></RESPONSE>"); Is(r.HasErrors, "ignored not flagged"); await Task.CompletedTask; });
await T("Collections returned as child elements parse (discovery, ledgers, vouchers)", async () => { using var e = new Env(); e.Mock.ChildElementShape = true; var (a, i) = await e.Factory.ResolveAsync(e.Ep, ct); Is(i.Companies.Any(c => c.Guid == "guid-demo" && c.Name == "Demo Co"), "company"); Is((await a.ListLedgersAsync(e.Ep, "Demo Co", ct)).Any(l => l.Name == "ABC Traders" && l.Parent == "Sundry Debtors"), "ledger"); var j = await e.Proc.ProcessAsync(e.VJob("h3", "WEB-0102"), ct); Eq(j.State, JobState.Succeeded, "post"); var v = await a.FindVouchersAsync(e.Ep, "Demo Co", new("Sales", "WEB-0102", null), ct); Eq(v.Count, 1, "found"); Eq(v[0].Number, "WEB-0102", "number"); });
await T("Child-element shape: lost response is still reconciled to Succeeded", async () => { using var e = new Env(); e.Mock.ChildElementShape = true; e.Mock.QueueFault(Fault.DropAfterProcessing); await e.Proc.ProcessAsync(e.VJob("h4", "WEB-0103"), ct); var r = await e.Proc.ProcessAsync(e.VJob("h4", "WEB-0103"), ct); Eq(r.State, JobState.Succeeded, "state"); Is(r.Reconciled, "flag"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "vouchers"); });
await T("Server ignores our filter and returns unrelated vouchers -> still 'not found' (client-side check)", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "OTHER-1"); e.Mock.SeedVoucher("Demo Co", "Sales", "OTHER-2"); e.Mock.QueueFault(Fault.DropBeforeProcessing); await e.Proc.ProcessAsync(e.VJob("h5", "WEB-0104"), ct); var r = await e.Proc.ProcessAsync(e.VJob("h5", "WEB-0104"), ct); Eq(r.State, JobState.Failed, "state"); Eq(r.ErrorCode, "NOT_FOUND_SAFE_TO_RETRY", "code"); });
await T("Server ignores filter, returns everything incl. ours -> exactly one exact match -> Succeeded", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "OTHER-3"); e.Mock.QueueFault(Fault.DropAfterProcessing); await e.Proc.ProcessAsync(e.VJob("h6", "WEB-0105"), ct); var r = await e.Proc.ProcessAsync(e.VJob("h6", "WEB-0105"), ct); Eq(r.State, JobState.Succeeded, "state"); Eq(e.Mock.VoucherCount("Demo Co"), 2, "vouchers"); });
await T("Reconcile that cannot read voucher number/type -> ManualReview (never 'safe to retry')", async () => { using var e = new Env(); e.Mock.QueueFault(Fault.DropBeforeProcessing); await e.Proc.ProcessAsync(e.VJob("h7", "WEB-0106"), ct); e.Mock.ReadResponseOverride = id => id == "TEVoucherLookup" ? "<ENVELOPE><BODY><DATA><COLLECTION><VOUCHER><GUID>g1</GUID></VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>" : null; var r = await e.Proc.ProcessAsync(e.VJob("h7", "WEB-0106"), ct); Eq(r.State, JobState.ManualReview, "state"); Eq(r.ErrorCode, "CANNOT_VERIFY", "code"); });
await T("Redelivery of a job stuck in Accepted (no restart) is processed, not an illegal transition", async () => { using var e = new Env(); var stuck = e.VJob("h8", "WEB-0107"); stuck.State = JobState.Accepted; e.Store.Save(stuck); var r = await e.Proc.ProcessAsync(e.VJob("h8", "WEB-0107"), ct); Eq(r.State, JobState.Succeeded, "state"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "vouchers"); });
await T("Unexpected exception after the write was sent -> Uncertain/INTERNAL_ERROR (never Failed)", async () => { using var e = new Env(); var proc = new JobProcessor(e.Store, new ExplodingFactory(e.Http), e.Policy); var j = await proc.ProcessAsync(e.VJob("h9", "WEB-0108"), ct); Eq(j.State, JobState.Uncertain, "state"); Eq(j.ErrorCode, "INTERNAL_ERROR", "code"); await Throws<ValidationException>(() => proc.RetryAsync("h9", ct), "RETRY_NOT_ALLOWED"); });
await T("Background sweep: stays Uncertain while Tally is down, honours backoff, then reconciles", async () => { using var e = new Env(); var clock = new FakeClock(); var proc = new JobProcessor(e.Store, e.Factory, e.Policy, clock); e.Mock.QueueFault(Fault.DropAfterProcessing); await proc.ProcessAsync(e.VJob("s1", "WEB-0110"), ct); var t0 = e.Mock.TotalRequests; Eq((await proc.ReconcilePendingAsync(ct)).Count, 0, "settle delay: too early to ask Tally"); Eq(e.Mock.TotalRequests, t0, "no traffic during settle"); clock.Advance(TimeSpan.FromSeconds(31)); e.Mock.Stop(); Eq((await proc.ReconcilePendingAsync(ct)).Count, 0, "down: nothing resolved"); var jb = e.Store.GetByKey("s1")!; Eq(jb.State, JobState.Uncertain, "still uncertain"); Eq(jb.ReconcileAttempts, 1, "attempts"); Is(jb.NextReconcileAt > clock.GetUtcNow(), "backoff set"); e.Mock.Start(); var before = e.Mock.TotalRequests; Eq((await proc.ReconcilePendingAsync(ct)).Count, 0, "backoff: skipped"); Eq(e.Mock.TotalRequests, before, "no traffic during backoff"); clock.Advance(TimeSpan.FromSeconds(10)); var done = await proc.ReconcilePendingAsync(ct); Eq(done.Count, 1, "resolved"); Eq(done[0].State, JobState.Succeeded, "state"); Is(done[0].Reconciled, "flag"); Eq(e.Mock.ImportRequests, 1, "never resent"); });
await T("Agent: uncertain job is resolved by a later tick (after settle delay) and reported job.completed (reconciled)", async () => { using var e = new Env(); var clock = new FakeClock(); var cloud = new FakeCloud(); var ag = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]), cloud, new DeviceCredentialStore(P("o1.bin"), new AesGcmProtector(P("ok1.bin"))), e.Factory, new JobProcessor(e.Store, e.Factory, e.Policy, clock), e.Store); e.Mock.QueueFault(Fault.DropAfterProcessing); cloud.Jobs.Enqueue(new("jo1", "agent-o1", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0120"))); await ag.RunOnceAsync(ct); Eq(cloud.Events.Last().Event, "job.uncertain", "first"); await ag.RunOnceAsync(ct); Eq(cloud.Events.Last().Event, "job.uncertain", "still settling: no premature verdict"); clock.Advance(TimeSpan.FromSeconds(31)); await ag.RunOnceAsync(ct); Eq(cloud.Events.Last().Event, "job.completed", "after sweep"); Is(cloud.Events.Last().Reconciled, "reconciled flag"); Eq(cloud.Events.Last().JobId, "jo1", "job id"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "one voucher"); Eq(e.Mock.ImportRequests, 1, "one import"); });
await T("Agent outbox: results survive a cloud outage (and a restart) and are delivered in order", async () => { using var e = new Env(); var cloud = new FakeCloud { FailReports = true }; var obPath = P("outbox.json"); var outbox = new JsonFileEventOutbox(obPath); var ag = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]), cloud, new DeviceCredentialStore(P("o2.bin"), new AesGcmProtector(P("ok2.bin"))), e.Factory, e.Proc, e.Store, "1.0.0", outbox); cloud.Jobs.Enqueue(new("jo2", "agent-o2", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0121"))); await ag.RunOnceAsync(ct); Eq(cloud.Events.Count, 0, "nothing delivered"); Eq(outbox.Pending().Count, 2, "queued: accepted+completed"); var reloaded = new JsonFileEventOutbox(obPath); Eq(reloaded.Pending().Count, 2, "persisted"); cloud.FailReports = false; var ag2 = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]), cloud, new DeviceCredentialStore(P("o2.bin"), new AesGcmProtector(P("ok2.bin"))), e.Factory, e.Proc, e.Store, "1.0.0", reloaded); await ag2.RunOnceAsync(ct); Eq(cloud.Events.Select(x => x.Event).ToArray().Length, 2, "delivered"); Eq(cloud.Events[0].Event, "job.accepted", "order 1"); Eq(cloud.Events[1].Event, "job.completed", "order 2"); Eq(reloaded.Pending().Count, 0, "drained"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "voucher once"); });
await T("Agent: an unexpected exception in one job does not stop the batch, and a broken reconcile does not crash the tick", async () => { using var e = new Env(); var clock = new FakeClock(); var cloud = new FakeCloud(); var ag = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]), cloud, new DeviceCredentialStore(P("o3.bin"), new AesGcmProtector(P("ok3.bin"))), e.Factory, new JobProcessor(e.Store, new ExplodingFactory(e.Http), e.Policy, clock), e.Store); cloud.Jobs.Enqueue(new("jo3", "agent-o3", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0122"))); cloud.Jobs.Enqueue(new("jo4", "agent-o4", JobOperation.CreateVoucher, "guid-not-mine", null, Env.Sales("WEB-0123"))); Eq(await ag.RunOnceAsync(ct), 2, "both handled"); Is(cloud.Events.Any(x => x.JobId == "jo3" && x.Event == "job.uncertain" && x.ErrorCode == "INTERNAL_ERROR"), "uncertain reported"); Is(cloud.Events.Any(x => x.JobId == "jo4" && x.ErrorCode == "COMPANY_NOT_ASSIGNED"), "second job still processed"); clock.Advance(TimeSpan.FromSeconds(31)); await ag.RunOnceAsync(ct); var st = e.Store.GetByKey("agent-o3")!; Eq(st.State, JobState.Uncertain, "stays uncertain"); Eq(st.ReconcileAttempts, 1, "attempt recorded"); });
await T("File store: 60 concurrent jobs persist cleanly; reload shows all Succeeded; no temp file left", async () => { using var e = new Env(storePath: P("big.json")); var tasks = Enumerable.Range(0, 60).Select(i => Task.Run(() => e.Proc.ProcessAsync(e.VJob("f" + i, "FS-" + i), ct))).ToArray(); await Task.WhenAll(tasks); var reloaded = new JsonFileJobStore(P("big.json")); Eq(reloaded.All().Count, 60, "jobs"); Eq(reloaded.All().Count(j => j.State == JobState.Succeeded), 60, "succeeded"); Is(!File.Exists(P("big.json") + ".tmp"), "tmp left behind"); });

Console.WriteLine("\n== 12. Host: settings, worker loop, DI wiring, real start/stop ==");
BridgeWorker MkWorker(Env e, FakeCloud cloud, FakeClock clock, BridgeSettings st, Func<string?> code, string tag)
{
    var creds = new DeviceCredentialStore(P(tag + ".cred"), new AesGcmProtector(P(tag + ".key")));
    var proc = new JobProcessor(e.Store, e.Factory, e.Policy, clock);
    var ag = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]), cloud, creds, e.Factory, proc, e.Store);
    return new BridgeWorker(ag, proc, st, () => code(), Microsoft.Extensions.Logging.Abstractions.NullLogger<BridgeWorker>.Instance, clock, () => 0.5);
}
BridgeSettings GoodSettings() => new() { ApprovedEndpoints = [new() { Host = "127.0.0.1", Port = 9000 }], Companies = [new() { CompanyGuid = "g1", CompanyName = "Demo Co", Host = "127.0.0.1", Port = 9000 }] };
await T("Settings: a minimal valid configuration has no problems", async () => { Eq(GoodSettings().Validate().Count, 0, "problems"); await Task.CompletedTask; });
await T("Settings: every problem is reported in one pass (no endpoints, URL as host, bad port, unapproved company endpoint, duplicates)", async () => { var bad = new BridgeSettings { PollIntervalSeconds = 0, ApprovedEndpoints = [new() { Host = "http://10.0.0.5", Port = 9000 }, new() { Host = "10.0.0.6", Port = 0 }, new() { Host = "10.0.0.7", Port = 9000 }, new() { Host = "10.0.0.7", Port = 9000 }], Companies = [new() { CompanyGuid = "g1", CompanyName = "A", Host = "10.9.9.9", Port = 9000 }, new() { CompanyGuid = "g1", CompanyName = "B", Host = "10.0.0.7", Port = 9000 }] }; var errs = bad.Validate(); Is(errs.Any(x => x.Contains("PollIntervalSeconds")), "poll"); Is(errs.Any(x => x.Contains("plain host name")), "host url"); Is(errs.Any(x => x.Contains("out of range")), "port"); Is(errs.Any(x => x.Contains("listed twice")), "dup endpoint"); Is(errs.Any(x => x.Contains("not in ApprovedEndpoints")), "unapproved"); Is(errs.Any(x => x.Contains("assigned twice")), "dup guid"); Is(new BridgeSettings().Validate().Any(x => x.Contains("at least one Tally")), "empty endpoints"); await Task.CompletedTask; });
await T("Worker: not paired and no code -> no heartbeat, no polling, retries promptly; code added later (live) -> pairs and works", async () => { using var e = new Env(); var cloud = new FakeCloud(); var clock = new FakeClock(); string? code = null; var w = MkWorker(e, cloud, clock, GoodSettings(), () => code, "w1"); var d1 = await w.TickAsync(ct); Eq(cloud.Beats.Count, 0, "no heartbeat"); Eq(d1, TimeSpan.FromSeconds(5), "first retry"); cloud.Codes.Add("ONE-TIME"); cloud.Jobs.Enqueue(new("wj1", "w-1", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0200"))); code = "ONE-TIME"; var d2 = await w.TickAsync(ct); Eq(d2, TimeSpan.FromSeconds(5), "normal poll interval"); Eq(cloud.Beats.Count, 1, "heartbeat"); Is(cloud.Events.Any(x => x.JobId == "wj1" && x.Event == "job.completed"), "job done"); Eq(e.Mock.VoucherCount("Demo Co"), 1, "one voucher"); Eq(w.ConsecutiveFailures, 0, "failures reset"); });
await T("Worker: rejected device token is cleared and a fresh pairing code can recover the connector", async () =>
{
    using var e = new Env();
    var cloud = new FakeCloud { RejectNextHeartbeat = true };
    var clock = new FakeClock();
    string? code = "OLD-CODE";
    var credentialsPath = P("reauth.cred");
    var agent = new ConnectorAgent(
        new ConnectorConfig("Office PC", [e.Ep], []),
        cloud,
        new DeviceCredentialStore(credentialsPath, new AesGcmProtector(P("reauth.key"))),
        e.Factory,
        e.Proc,
        e.Store);
    cloud.Codes.Add("OLD-CODE");
    var worker = new BridgeWorker(
        agent,
        e.Proc,
        GoodSettings(),
        () => code,
        Microsoft.Extensions.Logging.Abstractions.NullLogger<BridgeWorker>.Instance,
        clock,
        () => 0.5);

    await worker.TickAsync(ct);
    Is(!File.Exists(credentialsPath), "rejected device credentials were retained");

    code = "NEW-CODE";
    cloud.Codes.Add("NEW-CODE");
    await worker.TickAsync(ct);
    Is(File.Exists(credentialsPath), "fresh device credentials were not saved");
    Eq(cloud.Beats.Count, 1, "reconnected heartbeat");
});
await T("Worker authenticates to the cloud immediately after pairing, before checking local Tally", async () =>
{
    using var e = new Env();
    var cloud = new FakeCloud();
    cloud.Codes.Add("FAST-PAIR");
    var worker = MkWorker(e, cloud, new FakeClock(), GoodSettings(), () => "FAST-PAIR", "fast-pair");

    Is(await worker.InitializeAsync(ct), "pair succeeded");
    Eq(cloud.ConnectCalls, 1, "authenticated connection opened immediately");
    Eq(cloud.Beats.Count, 0, "Tally check has not delayed first authentication");
    Eq(e.Mock.TotalRequests, 0, "no local Tally request before authentication");
});
await T("Worker clears rejected saved credentials during initial authentication and accepts a fresh code", async () =>
{
    using var e = new Env();
    var cloud = new FakeCloud { RejectNextConnection = true };
    var credentialPath = P("initial-auth-rejection.cred");
    var credentials = new DeviceCredentialStore(credentialPath, new AesGcmProtector(P("initial-auth-rejection.key")));
    credentials.Save(new DeviceCredentials("connector", "rejected-token"));
    cloud.Codes.Add("FRESH-AUTH-CODE");
    string? code = "FRESH-AUTH-CODE";
    var agent = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], []), cloud, credentials, e.Factory, e.Proc, e.Store);
    var worker = new BridgeWorker(agent, e.Proc, GoodSettings(), () => code,
        Microsoft.Extensions.Logging.Abstractions.NullLogger<BridgeWorker>.Instance);

    Is(!await worker.TryPairAsync(ct), "the revoked token was accepted");
    Is(!File.Exists(credentialPath), "the rejected token was retained");
    Is(await worker.TryPairAsync(ct), "fresh pairing code was rejected");
    Is(File.Exists(credentialPath), "credentials from the fresh pairing code were not saved");
    Eq(cloud.ConnectCalls, 2, "one rejected and one successful connection");
});
await T("Worker: heartbeat is sent on its own cadence, not every tick", async () => { using var e = new Env(); var cloud = new FakeCloud(); var clock = new FakeClock(); cloud.Codes.Add("C"); var w = MkWorker(e, cloud, clock, GoodSettings(), () => "C", "w2"); await w.TickAsync(ct); await w.TickAsync(ct); Eq(cloud.Beats.Count, 1, "second tick within 30s"); clock.Advance(TimeSpan.FromSeconds(31)); await w.TickAsync(ct); Eq(cloud.Beats.Count, 2, "after interval"); });
await T("Worker: cloud outage retries promptly, backs off exponentially, never throws, and resets on recovery", async () => { using var e = new Env(); var cloud = new FakeCloud(); var clock = new FakeClock(); cloud.Codes.Add("C"); var w = MkWorker(e, cloud, clock, GoodSettings(), () => "C", "w3"); await w.TickAsync(ct); cloud.FailPoll = true; var d = new List<double>(); for (var i = 0; i < 7; i++) d.Add((await w.TickAsync(ct)).TotalSeconds); Eq(string.Join(",", d), "5,10,20,40,80,120,120", "backoff sequence"); Eq(w.ConsecutiveFailures, 7, "failures"); cloud.FailPoll = false; cloud.Jobs.Enqueue(new("wj3", "w-3", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0201"))); Eq((await w.TickAsync(ct)).TotalSeconds, 5.0, "recovered interval"); Is(cloud.Events.Any(x => x.JobId == "wj3" && x.Event == "job.completed"), "job done after recovery"); Eq(w.ConsecutiveFailures, 0, "reset"); });
await T("Worker: retry jitter stays within +/-20% and under the cap", async () => { using var e = new Env(); var cloud = new FakeCloud { FailPoll = true }; var clock = new FakeClock(); cloud.Codes.Add("C"); foreach (var j in new[] { 0.0, 1.0 }) { var creds = new DeviceCredentialStore(P("wj" + j + ".cred"), new AesGcmProtector(P("wj" + j + ".key"))); var proc = new JobProcessor(e.Store, e.Factory, e.Policy, clock); var ag = new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], []), cloud, creds, e.Factory, proc, e.Store); var w = new BridgeWorker(ag, proc, GoodSettings(), () => "C", Microsoft.Extensions.Logging.Abstractions.NullLogger<BridgeWorker>.Instance, clock, () => j); cloud.Codes.Add("C"); await w.TickAsync(ct); var s = (await w.TickAsync(ct)).TotalSeconds; Is(s >= 0.8 * 10 - 0.01 && s <= 1.2 * 10 + 0.01, "10s +/-20%: " + s); } });
await T("Worker startup: a job caught mid-send by a crash is recovered as Uncertain, then reconciled once the settle delay passes", async () => { using var e = new Env(); var cloud = new FakeCloud(); var clock = new FakeClock(); cloud.Codes.Add("C"); e.Mock.QueueFault(Fault.DropAfterProcessing); var boot = new JobProcessor(e.Store, e.Factory, e.Policy, clock); var j = e.VJob("crash1", "WEB-0210"); await boot.ProcessAsync(j, ct); var stored = e.Store.GetByKey("crash1")!; stored.State = JobState.Processing; e.Store.Save(stored); var w = MkWorker(e, cloud, clock, GoodSettings(), () => "C", "w4"); await w.InitializeAsync(ct); Eq(e.Store.GetByKey("crash1")!.State, JobState.Uncertain, "recovered"); clock.Advance(TimeSpan.FromSeconds(31)); await w.TickAsync(ct); Eq(e.Store.GetByKey("crash1")!.State, JobState.Succeeded, "reconciled"); Is(cloud.Events.Any(x => x.JobId == "job-crash1" && x.Event == "job.completed" && x.Reconciled), "reported"); Eq(e.Mock.ImportRequests, 1, "never resent"); });
await T("DI wiring: AddTallyEntryBridge builds a working worker from configuration; state files land in DataDir", async () => { using var e = new Env(); var cloud = new FakeCloud(); cloud.Codes.Add("WIRE-CODE"); var dir = P("wired-data"); var cfg = new Microsoft.Extensions.Configuration.ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string, string?> { ["TallyEntryBridge:DataDir"] = dir, ["TallyEntryBridge:DeviceName"] = "Office PC 01", ["TallyEntryBridge:PairingCode"] = "WIRE-CODE", ["TallyEntryBridge:ApprovedEndpoints:0:Host"] = "127.0.0.1", ["TallyEntryBridge:ApprovedEndpoints:0:Port"] = e.Mock.Port.ToString(), ["TallyEntryBridge:Companies:0:CompanyGuid"] = Env.Co.Guid, ["TallyEntryBridge:Companies:0:CompanyName"] = Env.Co.Name, ["TallyEntryBridge:Companies:0:Host"] = "127.0.0.1", ["TallyEntryBridge:Companies:0:Port"] = e.Mock.Port.ToString() }).Build(); var sc = new Microsoft.Extensions.DependencyInjection.ServiceCollection(); sc.AddLogging(); sc.AddSingleton<ICloudTransport>(cloud); sc.AddTallyEntryBridge(cfg); using var sp = sc.BuildServiceProvider(); var w = sp.GetRequiredService<BridgeWorker>(); Is(await w.InitializeAsync(ct), "paired"); cloud.Jobs.Enqueue(new("dj1", "d-1", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0220"))); await w.TickAsync(ct); Is(cloud.Events.Any(x => x.JobId == "dj1" && x.Event == "job.completed"), "job processed"); Eq(cloud.Beats[0].ConnectorId, "conn-001", "heartbeat"); Is(File.Exists(Path.Combine(dir, "connection-status.json")), "connection status file");
    var connectionStatus = new BridgeConnectionStatusStore(Path.Combine(dir, "connection-status.json")).Read();
    Is(connectionStatus is { Connected: true }, "authenticated online status");
    Is(File.Exists(Path.Combine(dir, "jobs.json")) && File.Exists(Path.Combine(dir, "device.cred")) &&
   (OperatingSystem.IsWindows() ? !File.Exists(Path.Combine(dir, "device.key")) : File.Exists(Path.Combine(dir, "device.key"))), "state files"); Is(!File.ReadAllText(Path.Combine(dir, "device.cred")).Contains("SECRET-DEVICE-TOKEN"), "credentials encrypted at rest"); });
await T("DI wiring: invalid configuration fails at startup with every problem listed", async () => { var cfg = new Microsoft.Extensions.Configuration.ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string, string?> { ["TallyEntryBridge:DataDir"] = P("bad-data"), ["TallyEntryBridge:ApprovedEndpoints:0:Host"] = "http://evil", ["TallyEntryBridge:ApprovedEndpoints:0:Port"] = "9000" }).Build(); InvalidOperationException? ex = null; try { new ServiceCollection().AddTallyEntryBridge(cfg); } catch (InvalidOperationException x) { ex = x; } Is(ex != null, "should throw"); Is(ex!.Message.Contains("plain host name") && ex.Message.Contains("at least one") == false, "lists host problem"); await Task.CompletedTask; });
await T("Real run: hosted worker starts, pairs, processes a job on its own, and stops cleanly", async () => { using var e = new Env(); var cloud = new FakeCloud(); cloud.Codes.Add("RUN"); var st = GoodSettings(); st.PollIntervalSeconds = 1; var w = MkWorker(e, cloud, new FakeClock(), st, () => "RUN", "w5"); using var realTime = new CancellationTokenSource(TimeSpan.FromSeconds(20)); var real = new BridgeWorker(new ConnectorAgent(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, Env.Co.Name, e.Ep)]), cloud, new DeviceCredentialStore(P("w6.cred"), new AesGcmProtector(P("w6.key"))), e.Factory, new JobProcessor(e.Store, e.Factory, e.Policy), e.Store), new JobProcessor(e.Store, e.Factory, e.Policy), st, () => "RUN", Microsoft.Extensions.Logging.Abstractions.NullLogger<BridgeWorker>.Instance); await real.StartAsync(realTime.Token); cloud.Jobs.Enqueue(new("rj1", "r-1", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0230"))); var deadline = DateTime.UtcNow.AddSeconds(15); while (!cloud.Events.Any(x => x.JobId == "rj1" && x.Event == "job.completed") && DateTime.UtcNow < deadline) await Task.Delay(100); Is(cloud.Events.Any(x => x.JobId == "rj1" && x.Event == "job.completed"), "job completed by the loop"); await real.StopAsync(CancellationToken.None); Eq(e.Mock.VoucherCount("Demo Co"), 1, "voucher once"); });

Console.WriteLine("\n== 13. Remaining review items: proof of lookup, numbering, party/bill, encoding, product hint, DPAPI ==");
BridgeJob CancelJob(Env e, string key, string guid) => new() { Id = "job-" + key, IdempotencyKey = key, Operation = JobOperation.CancelVoucher, CompanyGuid = Env.Co.Guid, CompanyName = Env.Co.Name, Endpoint = e.Ep, VoucherType = "Sales", VoucherGuid = guid };
await T("Not found in an EMPTY lookup is not trusted -> ManualReview NOT_FOUND_UNPROVEN, nothing resent", async () => { using var e = new Env(); e.Mock.QueueFault(Fault.DropBeforeProcessing); await e.Proc.ProcessAsync(e.VJob("p1", "WEB-0300"), ct); var r = await e.Proc.ProcessAsync(e.VJob("p1", "WEB-0300"), ct); Eq(r.State, JobState.ManualReview, "state"); Eq(r.ErrorCode, "NOT_FOUND_UNPROVEN", "code"); Eq(e.Mock.ImportRequests, 1, "never resent"); await Throws<ValidationException>(() => e.Proc.RetryAsync("p1", ct), "RETRY_NOT_ALLOWED"); });
await T("Once the lookup has been seen to work for a company, a later empty day is trusted (proof is remembered)", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "UNRELATED-3"); e.Mock.QueueFault(Fault.DropBeforeProcessing); await e.Proc.ProcessAsync(e.VJob("p2", "WEB-0301"), ct); var a = await e.Proc.ProcessAsync(e.VJob("p2", "WEB-0301"), ct); Eq(a.State, JobState.Failed, "first (same-day evidence)"); e.Mock.QueueFault(Fault.DropBeforeProcessing); var other = Env.Sales("WEB-0302") with { Date = new DateOnly(2026, 11, 20) }; await e.Proc.ProcessAsync(e.VJob("p3", "WEB-0302", other), ct); var b = await e.Proc.ProcessAsync(e.VJob("p3", "WEB-0302", other), ct); Eq(b.State, JobState.Failed, "second (empty day, but lookup proven)"); Eq(b.ErrorCode, "NOT_FOUND_SAFE_TO_RETRY", "code"); });
await T("Voucher lookup fetches REMOTEID and VCHKEY and filters by GUID", async () => { var x = XDocument.Parse(TallyXmlBuilder.FindVouchers("Demo Co", new("Sales", "WEB-1", "12345678-abcd", new DateOnly(2026, 11, 17)))); Is(x.ToString().Contains("<SVFROMDATE>20261117</SVFROMDATE>") && x.ToString().Contains("<SVTODATE>20261117</SVTODATE>"), "date bounds"); Is(x.Descendants("FETCH").Any(fetch => fetch.Value.Contains("VOUCHERNUMBER") && fetch.Value.Contains("REFERENCE") && fetch.Value.Contains("GUID") && fetch.Value.Contains("REMOTEID") && fetch.Value.Contains("VCHKEY")), "fetch fields"); Is(x.Descendants("FILTER").Any(filter => filter.Value == "TEVoucherLookupGuidMatch") && x.Descendants("SYSTEM").Any(formula => formula.Value == "$GUID = \"12345678-abcd\""), "GUID filter"); Is(!x.ToString().Contains("SVREFERENCE") && !x.ToString().Contains("SVGUID") && !x.ToString().Contains("SVVOUCHERTYPE"), "invented variables gone"); await Task.CompletedTask; });
await T("Auto numbering: no VOUCHERNUMBER sent, Tally assigns it, REFERENCE carries ours; two jobs get distinct numbers", async () => { using var e = new Env(); var a = await e.Proc.ProcessAsync(e.VJob("a1", "REF-A", Env.Sales("REF-A") with { AutoNumber = true }), ct); Eq(a.State, JobState.Succeeded, "a"); Is(!e.Mock.LastImportBody!.Contains("VOUCHERNUMBER") && e.Mock.LastImportBody.Contains("<REFERENCE>REF-A</REFERENCE>"), "request shape"); await e.Proc.ProcessAsync(e.VJob("a2", "REF-B", Env.Sales("REF-B") with { AutoNumber = true }), ct); var nums = e.Mock.Vouchers["Demo Co"].Select(v => v.Number).ToArray(); Eq(string.Join(",", nums), "1,2", "tally-assigned numbers"); Eq(e.Mock.Vouchers["Demo Co"][0].Reference, "REF-A", "reference stored"); });
await T("Manual numbering still sends VOUCHERNUMBER = Reference", async () => { using var e = new Env(); await e.Proc.ProcessAsync(e.VJob("m1", "WEB-0310"), ct); Is(e.Mock.LastImportBody!.Contains("<VOUCHERNUMBER>WEB-0310</VOUCHERNUMBER>"), "manual number"); });
await T("Auto numbering: lost response is reconciled by REFERENCE (not by number) -> exactly one voucher", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "1", reference: "SOMEONE-ELSE"); e.Mock.QueueFault(Fault.DropAfterProcessing); var spec = Env.Sales("REF-C") with { AutoNumber = true }; await e.Proc.ProcessAsync(e.VJob("a3", "REF-C", spec), ct); var r = await e.Proc.ProcessAsync(e.VJob("a3", "REF-C", spec), ct); Eq(r.State, JobState.Succeeded, "state"); Is(r.Reconciled, "reconciled"); Eq(e.Mock.VoucherCount("Demo Co"), 2, "one new voucher only"); Eq(e.Mock.ImportRequests, 1, "not resent"); });
await T("Auto numbering: a voucher whose NUMBER equals our reference but has a different REFERENCE is NOT our voucher", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "REF-D", reference: ""); e.Mock.QueueFault(Fault.DropBeforeProcessing); var spec = Env.Sales("REF-D") with { AutoNumber = true }; await e.Proc.ProcessAsync(e.VJob("a4", "REF-D", spec), ct); var r = await e.Proc.ProcessAsync(e.VJob("a4", "REF-D", spec), ct); Is(r.State != JobState.Succeeded, "must not claim success"); Eq(r.State, JobState.ManualReview, "unproven (no identifiable references seen)"); Eq(r.ErrorCode, "NOT_FOUND_UNPROVEN", "code"); });
await T("Auto numbering: not-found IS trusted once other vouchers' REFERENCE fields are readable", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "1", reference: "OTHER-REF"); e.Mock.QueueFault(Fault.DropBeforeProcessing); var spec = Env.Sales("REF-E") with { AutoNumber = true }; await e.Proc.ProcessAsync(e.VJob("a5", "REF-E", spec), ct); var r = await e.Proc.ProcessAsync(e.VJob("a5", "REF-E", spec), ct); Eq(r.State, JobState.Failed, "state"); Eq(r.ErrorCode, "NOT_FOUND_SAFE_TO_RETRY", "code"); var rr = await e.Proc.RetryAsync("a5", ct); Eq(rr.State, JobState.Succeeded, "retry"); });
await T("Party ledger + bill allocation: PARTYLEDGERNAME, ISPARTYLEDGER on the party line only, BILLALLOCATIONS with correct sign; Tally accepts it", async () => { using var e = new Env(); var spec = new VoucherSpec("Sales", new DateOnly(2026, 11, 17), "WEB-0320", "x", [new("ABC Traders", 1180m, true, IsParty: true, BillRef: "INV-320"), new("Sales Account", 1000m, false), new("Output GST", 180m, false)]); var x = System.Xml.Linq.XDocument.Parse(TallyXmlBuilder.CreateVoucher("Demo Co", spec)); var v = x.Descendants("VOUCHER").Single(); Eq(v.Element("PARTYLEDGERNAME")!.Value, "ABC Traders", "party"); var lines = v.Elements("ALLLEDGERENTRIES.LIST").ToList(); Eq(string.Join(",", lines.Select(l => l.Element("ISPARTYLEDGER")!.Value)), "Yes,No,No", "flags"); var ba = lines[0].Element("BILLALLOCATIONS.LIST")!; Eq(ba.Element("NAME")!.Value, "INV-320", "bill name"); Eq(ba.Element("BILLTYPE")!.Value, "New Ref", "bill type"); Eq(ba.Element("AMOUNT")!.Value, "-1180.00", "bill amount sign"); Is(lines[1].Element("BILLALLOCATIONS.LIST") == null, "no bill alloc on other lines"); var j = await e.Proc.ProcessAsync(e.VJob("pl1", "WEB-0320", spec), ct); Eq(j.State, JobState.Succeeded, "accepted"); });
await T("Party/bill validation: two party lines and bill reference on a non-party line are rejected", async () => { using var e = new Env(); await Throws<ValidationException>(() => Task.Run(() => Validators.Voucher(new("Sales", new DateOnly(2026, 11, 17), "R", "", [new("A", 10m, true, IsParty: true), new("B", 10m, false, IsParty: true)]))), "VALIDATION_PARTY"); await Throws<ValidationException>(() => Task.Run(() => Validators.Voucher(new("Sales", new DateOnly(2026, 11, 17), "R", "", [new("A", 10m, true), new("B", 10m, false, BillRef: "X")]))), "VALIDATION_BILLREF"); });
await T("Cancel reconcile matches the GUID itself among many vouchers (server does not filter)", async () => { using var e = new Env(); e.Mock.SeedVoucher("Demo Co", "Sales", "S-1"); e.Mock.SeedVoucher("Demo Co", "Sales", "S-2"); e.Mock.SeedVoucher("Demo Co", "Sales", "S-3"); var g = e.Mock.Vouchers["Demo Co"][1].Guid; e.Mock.QueueFault(Fault.DropAfterProcessing); await e.Proc.ProcessAsync(CancelJob(e, "c1", g), ct); var r = await e.Proc.ProcessAsync(CancelJob(e, "c1", g), ct); Eq(r.State, JobState.Succeeded, "state"); Is(r.Reconciled, "reconciled"); Eq(e.Mock.Vouchers["Demo Co"].Count(v => v.Cancelled), 1, "only the target cancelled"); Is(e.Mock.Vouchers["Demo Co"][1].Cancelled, "right one"); });
await T("Encoding: Tally replying in UTF-16 (with BOM) is decoded; discovery and writes work", async () => { using var e = new Env(); e.Mock.ResponseEncoding = "utf-16"; var (a, i) = await e.Factory.ResolveAsync(e.Ep, ct); Eq(i.Companies[0].Name, "Demo Co", "company"); var j = await e.Proc.ProcessAsync(e.VJob("e1", "WEB-0330"), ct); Eq(j.State, JobState.Succeeded, "write"); });
await T("Encoding: Tally replying in UTF-16 WITHOUT a BOM is detected", async () => { using var e = new Env(); e.Mock.ResponseEncoding = "utf-16-nobom"; var j = await e.Proc.ProcessAsync(e.VJob("e2", "WEB-0331"), ct); Eq(j.State, JobState.Succeeded, "write"); });
await T("Encoding: TallyText.Decode handles UTF-8, UTF-8 BOM, UTF-16 LE/BE with and without BOM", async () => { const string x = "<A>भारत ₹</A>"; Eq(TallyText.Decode(System.Text.Encoding.UTF8.GetBytes(x)), x, "utf8"); Eq(TallyText.Decode(System.Text.Encoding.UTF8.GetPreamble().Concat(System.Text.Encoding.UTF8.GetBytes(x)).ToArray()), x, "utf8 bom"); Eq(TallyText.Decode(System.Text.Encoding.Unicode.GetPreamble().Concat(System.Text.Encoding.Unicode.GetBytes(x)).ToArray()), x, "le bom"); Eq(TallyText.Decode(System.Text.Encoding.Unicode.GetBytes(x)), x, "le nobom"); Eq(TallyText.Decode(System.Text.Encoding.BigEndianUnicode.GetPreamble().Concat(System.Text.Encoding.BigEndianUnicode.GetBytes(x)).ToArray()), x, "be bom"); Eq(TallyText.Decode(System.Text.Encoding.BigEndianUnicode.GetBytes(x)), x, "be nobom"); await Task.CompletedTask; });
await T("Encoding: non-ASCII ledger name (Hindi + rupee sign) round-trips over UTF-8 requests", async () => { using var e = new Env(); var name = "भारत ट्रेडर्स ₹"; var j = await e.Proc.ProcessAsync(e.LJob("e3", name, "Sundry Debtors"), ct); Eq(j.State, JobState.Succeeded, "create"); var (a, _) = await e.Factory.ResolveAsync(e.Ep, ct); Is((await a.ListLedgersAsync(e.Ep, "Demo Co", ct)).Any(l => l.Name == name), "read back"); });
await T("Encoding: non-ASCII ledger name round-trips over UTF-16 requests (declared + BOM) and UTF-16 replies", async () => { using var e = new Env(); e.Mock.ResponseEncoding = "utf-16"; var http16 = new TallyHttpClient(e.Policy, TimeSpan.FromSeconds(5), 1 << 20, TimeSpan.FromSeconds(3), utf16Requests: true); var proc = new JobProcessor(new JsonFileJobStore(null), new AdapterFactory(http16), e.Policy); var name = "भारत ट्रेडर्स ₹"; var j = await proc.ProcessAsync(e.LJob("e4", name, "Sundry Debtors"), ct); Eq(j.State, JobState.Succeeded, "create"); Is(e.Mock.LastImportBody!.Contains(name), "server decoded the UTF-16 request"); var (a, _) = await new AdapterFactory(http16).ResolveAsync(e.Ep, ct); Is((await a.ListLedgersAsync(e.Ep, "Demo Co", ct)).Any(l => l.Name == name), "read back"); });
await T("Product hint: endpoint that reports no product is rejected without a hint, and works with the declared product", async () => { using var e = new Env(); e.Mock.OmitProduct = true; var ex = await Throws<BridgeException>(() => e.Factory.ResolveAsync(e.Ep, ct), "TALLY_UNSUPPORTED_PRODUCT"); Is(ex.Message.Contains("Product"), "message tells the admin what to do"); var hinted = new AdapterFactory(e.Http, new Dictionary<TallyEndpoint, string> { [e.Ep] = "Tally.ERP 9 Release 6.6.3" }); var (a, i) = await hinted.ResolveAsync(e.Ep, ct); Eq(i.Product.Family, TallyFamily.Erp9, "family"); Eq(a.Name, "TallyErp9XmlAdapter", "adapter"); });
await T("Product hint: a product the endpoint DOES report wins over the declared one", async () => { using var e = new Env("TallyPrime 6.0"); var hinted = new AdapterFactory(e.Http, new Dictionary<TallyEndpoint, string> { [e.Ep] = "Tally.ERP 9" }); var (_, i) = await hinted.ResolveAsync(e.Ep, ct); Eq(i.Product.Family, TallyFamily.Prime, "reported product wins"); });
await T("Settings: unrecognised Product hint is a configuration error; known ones are accepted", async () => { var s1 = new BridgeSettings { ApprovedEndpoints = [new() { Host = "127.0.0.1", Port = 9000, Product = "Tallyish 5" }] }; Is(s1.Validate().Any(x => x.Contains("not recognised")), "bad hint"); var s2 = new BridgeSettings { ApprovedEndpoints = [new() { Host = "127.0.0.1", Port = 9000, Product = "Tally.ERP 9" }] }; Eq(s2.Validate().Count, 0, "good hint"); await Task.CompletedTask; });
await T("DPAPI: protector selection is platform-aware; DPAPI refuses to run off Windows (runtime behaviour on Windows is UNTESTED)", async () => { var prot = CredentialProtectors.Create(P("dp.key")); if (OperatingSystem.IsWindows()) Is(prot is DpapiProtector, "windows -> DPAPI"); else { Is(prot is AesGcmProtector, "non-windows -> AES-GCM dev fallback"); await Throws<PlatformNotSupportedException>(() => Task.Run(() => new DpapiProtector().Protect(new byte[] { 1 }))); } });


Console.WriteLine("\n== 14. Cloud wire format and transport safety (untrusted cloud input) ==");
JsonElement J(string s) => JsonDocument.Parse(s).RootElement.Clone();
Task Parse(string s) { CloudWire.ParseJob(J(s)); return Task.CompletedTask; }
const string okVoucher = """{"id":"j1","idempotency_key":"j1","operation":"create_voucher","company_guid":"guid-demo","company_name":"Demo Co","voucher":{"voucher_type":"Payment","date":"2026-04-01","reference":"TEAB12CD34-00001","narration":"n","auto_number":true,"lines":[{"ledger":"Office Rent","amount":"200.00","is_debit":true},{"ledger":"HDFC Bank","amount":"200.00","is_debit":false}]}}""";
await T("Wire: voucher job parses exactly (decimal-string amounts, no float, company name carried)", async () => { var j = CloudWire.ParseJob(J(okVoucher)); Eq(j.Operation, JobOperation.CreateVoucher, "op"); Eq(j.Voucher!.Lines[0].Amount, 200.00m, "amount"); Is(j.Voucher.Lines[0].IsDebit && !j.Voucher.Lines[1].IsDebit, "sides"); Eq(j.Voucher.Date, new DateOnly(2026, 4, 1), "date"); Is(j.Voucher.AutoNumber, "auto"); Eq(j.CompanyName, "Demo Co", "company"); await Task.CompletedTask; });
await T("Wire: purchase voucher parses its own number and seller reference separately", async () =>
{
    var job = CloudWire.ParseJob(J("""{"id":"jp1","idempotency_key":"jp1","operation":"create_voucher","company_guid":"guid-demo","voucher":{"voucher_type":"Purchase","date":"2026-04-01","reference":"internal-marker","voucher_number":"MY-PUR-17","supplier_reference":"SELLER-INV-42","auto_number":false,"lines":[{"ledger":"Supplier","amount":"100.00","is_debit":true},{"ledger":"Purchase Account","amount":"100.00","is_debit":false}]}}"""));
    Eq(job.Voucher!.VoucherNumber, "MY-PUR-17", "our voucher number");
    Eq(job.Voucher.SupplierReference, "SELLER-INV-42", "seller reference");
    await Task.CompletedTask;
});
await T("Wire: ledger job parses a decimal opening balance", async () => { var j = CloudWire.ParseJob(J("""{"id":"l1","idempotency_key":"l1","operation":"create_ledger","company_guid":"g","ledger":{"name":"A","parent":"Sundry Debtors","opening_balance":"-42.50"}}""")); Eq(j.Ledger!.Name, "A", "name"); Eq(j.Ledger.Parent, "Sundry Debtors", "parent"); Eq(j.Ledger.OpeningBalance, -42.50m, "opening balance"); await Task.CompletedTask; });
await T("Wire: ledger update and delete jobs parse the intended target", async () => { var update = CloudWire.ParseJob(J("""{"id":"u1","idempotency_key":"u1","operation":"update_ledger","company_guid":"g","ledger_update":{"target_name":"Cash","name":"Petty Cash","parent":"Cash-in-Hand","opening_balance":"15.25"}}""")); Eq(update.Operation, JobOperation.UpdateLedger, "update op"); Eq(update.LedgerUpdate!.TargetName, "Cash", "target"); Eq(update.LedgerUpdate.Name, "Petty Cash", "new name"); Eq(update.LedgerUpdate.OpeningBalance, 15.25m, "balance"); var delete = CloudWire.ParseJob(J("""{"id":"d1","idempotency_key":"d1","operation":"delete_ledger","company_guid":"g","ledger_name":"Petty Cash"}""")); Eq(delete.Operation, JobOperation.DeleteLedger, "delete op"); Eq(delete.LedgerName, "Petty Cash", "delete target"); await Task.CompletedTask; });
await T("Wire: operations the Bridge forbids are rejected at the door (delete_voucher, anything unknown)", async () => { await Throws<ValidationException>(() => Parse("""{"id":"x","idempotency_key":"x","operation":"delete_voucher","company_guid":"g"}"""), "OPERATION_NOT_ALLOWED"); await Throws<ValidationException>(() => Parse("""{"id":"x","idempotency_key":"x","operation":"drop_database","company_guid":"g"}"""), "OPERATION_NOT_ALLOWED"); });
await T("Wire: malformed jobs are rejected (no key, bad date, no lines, bad amount, 201 lines, not an object)", async () => {
    await Throws<ValidationException>(() => Parse(okVoucher.Replace("\"idempotency_key\":\"j1\",", "")), "JOB_INVALID");
    await Throws<ValidationException>(() => Parse(okVoucher.Replace("2026-04-01", "01/04/2026")), "JOB_INVALID");
    await Throws<ValidationException>(() => Parse(okVoucher.Replace("\"200.00\"", "\"two hundred\"")), "JOB_INVALID");
    await Throws<ValidationException>(() => Parse("""{"id":"j","idempotency_key":"j","operation":"create_voucher","company_guid":"g","voucher":{"voucher_type":"Payment","date":"2026-04-01","reference":"r","lines":[]}}"""), "JOB_INVALID");
    var many = string.Join(",", Enumerable.Repeat("""{"ledger":"L","amount":"1","is_debit":true}""", 201));
    await Throws<ValidationException>(() => Parse("""{"id":"j","idempotency_key":"j","operation":"create_voucher","company_guid":"g","voucher":{"voucher_type":"Payment","date":"2026-04-01","reference":"r","lines":[LINES]}}""".Replace("LINES", many)), "JOB_INVALID");
    await Throws<ValidationException>(() => Parse("[1,2]"), "JOB_INVALID");
});
await T("Wire: extra/unknown fields (e.g. a host to connect to) are simply never read", async () => { var j = CloudWire.ParseJob(J(okVoucher.Replace("\"operation\"", "\"tally_host\":\"10.9.9.9\",\"operation\""))); Eq(j.Id, "j1", "id"); await Task.CompletedTask; });
await T("Wire: events map to snake_case JSON with the cloud's correlation id", async () => { var o = CloudWire.EventToJson(new JobEvent("job.completed", "j1", "success", null, null, "vid", true), "corr-9"); Eq(o["type"]!.ToString(), "job.event", "type"); Eq(o["job_id"]!.ToString(), "j1", "job"); Eq(o["correlation_id"]!.ToString(), "corr-9", "corr"); Eq((bool)o["reconciled"]!, true, "reconciled"); Eq(o["voucher_id"]!.ToString(), "vid", "voucher"); await Task.CompletedTask; });
await T("CloudBaseUrl: https accepted; plain http only for loopback; credentials/query/garbage refused", async () => {
    Is(CloudTransportOptions.Validate("https://api.example.com", out var u) == null && u!.ToString() == "https://api.example.com/", "https ok");
    Is(CloudTransportOptions.Validate("http://127.0.0.1:8000", out _) == null, "loopback http ok");
    Is(CloudTransportOptions.Validate("http://api.example.com", out _) != null, "remote http must be refused (token would travel in clear)");
    Is(CloudTransportOptions.Validate("https://user:pw@api.example.com", out _) != null, "credentials");
    Is(CloudTransportOptions.Validate("https://api.example.com/?x=1", out _) != null, "query");
    Is(CloudTransportOptions.Validate("", out _) != null && CloudTransportOptions.Validate("not a url", out _) != null, "empty/garbage");
    await Task.CompletedTask; });
await T("Settings: an insecure CloudBaseUrl is a configuration error", async () => { var s = new BridgeSettings { CloudBaseUrl = "http://evil.example.com" }; Is(s.Validate().Any(x => x.Contains("https")), "should flag"); await Task.CompletedTask; });
await T("Agent: cloud-stated company name that differs from the assignment -> failed COMPANY_NAME_MISMATCH, Tally untouched", async () => { using var e = new Env(); var cloud = new FakeCloud(); var ag = MakeAgent(e, cloud, P("cn1.bin"), P("cnk1.bin")); cloud.Jobs.Enqueue(new("n1", "k-n1", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0090"), CompanyName: "Some Other Company")); await ag.RunOnceAsync(ct); Eq(cloud.Events.Last().ErrorCode, "COMPANY_NAME_MISMATCH", "code"); Eq(e.Mock.TotalRequests, 0, "traffic"); });
await T("Agent: matching company name (case-insensitive) or none at all is accepted", async () => { using var e = new Env(); var cloud = new FakeCloud(); var ag = MakeAgent(e, cloud, P("cn2.bin"), P("cnk2.bin")); cloud.Jobs.Enqueue(new("n2", "k-n2", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0091"), CompanyName: "demo co")); cloud.Jobs.Enqueue(new("n3", "k-n3", JobOperation.CreateVoucher, Env.Co.Guid, null, Env.Sales("WEB-0092"))); await ag.RunOnceAsync(ct); Eq(e.Mock.VoucherCount("Demo Co"), 2, "vouchers"); });
await T("Queries: discovery returns only companies that are loaded AND assigned (never one the admin did not assign)", async () => {
    using var e = new Env(); e.Mock.AddCompany("guid-other", "Other Co");
    var q = new BridgeQueries(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, "Demo Co", e.Ep)]), e.Factory, e.Policy);
    var found = await q.ListCompaniesAsync(ct); Eq(found.Count, 1, "count"); Eq(found[0].Guid, "guid-demo", "guid"); Eq(found[0].Version, "TallyPrime 6.0", "version"); });
await T("Queries: auto-discovery connects to every configured approved endpoint", async () => {
    using var e = new Env();
    using var second = new MockTallyServer("TallyPrime 7.0");
    second.AddCompany("guid-second", "Second Co");
    second.Start();
    var ep2 = new TallyEndpoint("127.0.0.1", second.Port);
    var policy = new TrustPolicy([e.Ep, ep2]);
    var factory = new AdapterFactory(new TallyHttpClient(policy, TimeSpan.FromSeconds(3), 1 << 20, TimeSpan.FromSeconds(2)));
    var q = new BridgeQueries(new ConnectorConfig("PC", [e.Ep, ep2], [], AutoDiscoverCompanies: true), factory, policy);
    var companies = await q.ListCompaniesAsync(ct);
    Is(companies.Any(c => c.Guid == "guid-demo") && companies.Any(c => c.Guid == "guid-second"), "company from a configured endpoint missing");
    var ledgers = await q.ListLedgersAsync("guid-second", ct);
    Is(ledgers.Count == 0, "second endpoint ledger result should be empty");
});
await T("Queries: renamed company is not offered; unassigned company's ledgers cannot be read", async () => {
    using var e = new Env(); var q = new BridgeQueries(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, "Old Name", e.Ep)]), e.Factory, e.Policy);
    Eq((await q.ListCompaniesAsync(ct)).Count, 0, "renamed not offered");
    await Throws<CompanyException>(() => q.ListLedgersAsync("guid-not-mine", ct), "COMPANY_NOT_ASSIGNED");
    await Throws<CompanyException>(() => q.ListLedgersAsync(Env.Co.Guid, ct), "COMPANY_MISMATCH"); });
await T("Queries: ledger list/get work; unknown ledger -> NOT_FOUND; unreachable Tally is an error, not 'no companies'", async () => {
    using var e = new Env(); var q = new BridgeQueries(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, "Demo Co", e.Ep)]), e.Factory, e.Policy);
    Is((await q.ListLedgersAsync(Env.Co.Guid, ct)).Any(l => l.Name == "ABC Traders"), "list");
    Eq((await q.GetLedgerAsync(Env.Co.Guid, "abc traders", ct)).Parent, "Sundry Debtors", "get (case-insensitive)");
    await Throws<BridgeException>(() => q.GetLedgerAsync(Env.Co.Guid, "Nope", ct), "NOT_FOUND");
    e.Mock.ReadResponseOverride = id => id == "TELedgerList" ? "<RESPONSE>Tally could not resolve the ledger collection</RESPONSE>" : null;
    await Throws<TallyRejectedException>(() => q.ListLedgersAsync(Env.Co.Guid, ct), "TALLY_ERROR");
    var dead = new TallyEndpoint("127.0.0.1", FreePort());
    var q2 = new BridgeQueries(new ConnectorConfig("PC", [dead], [new(Env.Co.Guid, "Demo Co", dead)]), new AdapterFactory(new TallyHttpClient(new TrustPolicy([dead]), TimeSpan.FromSeconds(2), 1 << 20, TimeSpan.FromSeconds(1))), new TrustPolicy([dead]));
    await Throws<BridgeException>(() => q2.ListCompaniesAsync(ct)); });
WebSocketCloudTransport PairTransport(Func<HttpRequestMessage, HttpResponseMessage> h, Env e) =>
    new(new CloudTransportOptions { BaseUrl = new Uri("https://api.example.com/") }, new DeviceCredentialStore(P("pt.bin"), new AesGcmProtector(P("ptk.bin"))),
        new BridgeQueries(new ConnectorConfig("PC", [e.Ep], []), e.Factory, e.Policy), "PC", "1", new HttpClient(new StubHandler(h)));
await T("Pairing over HTTPS: 200 -> credentials; 401 -> PAIRING_CODE_INVALID; 429 -> PAIRING_RATE_LIMITED; 500 -> transient (retried, not fatal)", async () => {
    using var e = new Env();
    HttpRequestMessage? seen = null;
    using var ok = PairTransport(r => { seen = r; return new(System.Net.HttpStatusCode.OK) { Content = new StringContent("""{"connector_id":"c-1","device_token":"tok-xyz"}""", System.Text.Encoding.UTF8, "application/json") }; }, e);
    var res = await ok.ExchangePairingCodeAsync("AAAA-BBBB-CCCC", "dev-1", "PC", ct); Eq(res.ConnectorId, "c-1", "id"); Eq(res.DeviceToken, "tok-xyz", "token");
    Eq(seen!.RequestUri!.ToString(), "https://api.example.com/api/v1/connectors/pair", "url");
    using var pairBody = JsonDocument.Parse(await seen.Content!.ReadAsStringAsync(ct));
    var fingerprints = pairBody.RootElement.GetProperty("machine_fingerprints").EnumerateArray().Select(value => value.GetString()!).ToArray();
    Is(fingerprints.Length <= 16 && fingerprints.All(value => value.Length == 64 && value.All(Uri.IsHexDigit)), "device identifiers must be sent only as SHA-256 fingerprints");
    using var bad = PairTransport(_ => new(System.Net.HttpStatusCode.Unauthorized), e); await Throws<BridgeException>(() => bad.ExchangePairingCodeAsync("x", "d", "n", ct), "PAIRING_CODE_INVALID");
    using var rl = PairTransport(_ => new(System.Net.HttpStatusCode.TooManyRequests), e); await Throws<BridgeException>(() => rl.ExchangePairingCodeAsync("x", "d", "n", ct), "PAIRING_RATE_LIMITED");
    using var srv = PairTransport(_ => new(System.Net.HttpStatusCode.BadGateway), e); await Throws<HttpRequestException>(() => srv.ExchangePairingCodeAsync("x", "d", "n", ct)); });

await T("Cloud transport reconnects after its receive loop closes", async () =>
{
    using var e = new Env();
    var port = H.FreePort();
    using var listener = new HttpListener();
    listener.Prefixes.Add($"http://127.0.0.1:{port}/");
    listener.Start();
    var accepted = 0;
    var server = Task.Run(async () =>
    {
        while (Interlocked.Increment(ref accepted) <= 2)
        {
            var context = await listener.GetContextAsync();
            var socket = (await context.AcceptWebSocketAsync(null)).WebSocket;
            var buffer = new byte[4096];
            await socket.ReceiveAsync(buffer, CancellationToken.None);
            await socket.CloseAsync(WebSocketCloseStatus.NormalClosure, "rotate", CancellationToken.None);
            socket.Dispose();
        }
    });
    var creds = new DeviceCredentialStore(P("cloud-reconnect.cred"), new AesGcmProtector(P("cloud-reconnect.key")));
    creds.Save(new DeviceCredentials("connector", "device-token"));
    using var transport = new WebSocketCloudTransport(
        new CloudTransportOptions { BaseUrl = new Uri($"http://127.0.0.1:{port}/"), ConnectTimeoutSeconds = 3 },
        creds,
        new BridgeQueries(new ConnectorConfig("PC", [e.Ep], []), e.Factory, e.Policy),
        "PC",
        "1");

    await transport.PollJobsAsync(ct);
    await transport.WaitAsync(TimeSpan.FromSeconds(5), ct);
    await transport.PollJobsAsync(ct);
    await server.WaitAsync(TimeSpan.FromSeconds(5), ct);
    Eq(Volatile.Read(ref accepted), 3, "two successive cloud connections were accepted");
});

await T("Cloud transport retries transient WebSocket handshake failures", async () =>
{
    using var e = new Env();
    var port = H.FreePort();
    using var listener = new HttpListener();
    listener.Prefixes.Add($"http://127.0.0.1:{port}/");
    listener.Start();
    var attempts = 0;
    var server = Task.Run(async () =>
    {
        for (var attempt = 1; attempt <= 2; attempt++)
        {
            var context = await listener.GetContextAsync();
            Interlocked.Increment(ref attempts);
            if (attempt == 1)
            {
                context.Response.StatusCode = 503;
                context.Response.Close();
                continue;
            }

            var socket = (await context.AcceptWebSocketAsync(null)).WebSocket;
            var buffer = new byte[4096];
            await socket.ReceiveAsync(buffer, CancellationToken.None);
            await socket.CloseAsync(WebSocketCloseStatus.NormalClosure, "done", CancellationToken.None);
            socket.Dispose();
        }
    });
    var creds = new DeviceCredentialStore(P("cloud-first-retry.cred"), new AesGcmProtector(P("cloud-first-retry.key")));
    creds.Save(new DeviceCredentials("connector", "device-token"));
    using var transport = new WebSocketCloudTransport(
        new CloudTransportOptions { BaseUrl = new Uri($"http://127.0.0.1:{port}/"), ConnectTimeoutSeconds = 3 },
        creds,
        new BridgeQueries(new ConnectorConfig("PC", [e.Ep], []), e.Factory, e.Policy),
        "PC",
        "1");

    await transport.PollJobsAsync(ct);
    await server.WaitAsync(TimeSpan.FromSeconds(5), ct);
    Eq(Volatile.Read(ref attempts), 2, "one failed and one successful WebSocket handshake");
});


// ---------------- generic reads: masters + vouchers ----------------
BridgeQueries Rq(Env e) => new(new ConnectorConfig("PC", [e.Ep], [new(Env.Co.Guid, "Demo Co", e.Ep)]), e.Factory, e.Policy);
await T("Masters: every kind is readable in both Tally response shapes, with the requested fields lower-cased", async () => {
    foreach (var childShape in new[] { false, true })
    {
        using var e = new Env(); e.Mock.ChildElementShape = childShape; var q = Rq(e);
        e.Mock.SeedMaster("Demo Co", "STOCKITEM", ("NAME", "Widget"), ("PARENT", "Hardware"), ("BASEUNITS", "Nos"), ("CLOSINGBALANCE", "40 Nos"), ("CLOSINGVALUE", "4000.00"), ("CLOSINGRATE", "100.00/Nos"));
        e.Mock.SeedMaster("Demo Co", "UNIT", ("NAME", "Nos"), ("ISSIMPLEUNIT", "Yes"));
        e.Mock.SeedMaster("Demo Co", "GODOWN", ("NAME", "Main Location"), ("PARENT", ""));
        e.Mock.SeedMaster("Demo Co", "COSTCENTRE", ("NAME", "Delhi"), ("CATEGORY", "Primary Cost Category"));
        e.Mock.SeedMaster("Demo Co", "COSTCATEGORY", ("NAME", "Primary Cost Category"));
        e.Mock.SeedMaster("Demo Co", "STOCKGROUP", ("NAME", "Hardware"), ("PARENT", ""));
        e.Mock.SeedMaster("Demo Co", "STOCKCATEGORY", ("NAME", "Clothing"));
        e.Mock.SeedMaster("Demo Co", "VOUCHERTYPE", ("NAME", "Sales"), ("PARENT", ""), ("NUMBERINGMETHOD", "Automatic"));
        var item = (await q.ListMastersAsync(Env.Co.Guid, "stock_item", null, null, ct)).Single();
        Eq(item["name"], "Widget", "name"); Eq(item["parent"], "Hardware", "parent"); Eq(item["closingvalue"], "4000.00", "value"); Eq(item["category"], "", "missing field is empty");
        Eq((await q.ListMastersAsync(Env.Co.Guid, "unit", null, null, ct)).Single()["issimpleunit"], "Yes", "unit");
        Eq((await q.ListMastersAsync(Env.Co.Guid, "godown", null, null, ct)).Single()["name"], "Main Location", "godown");
        Eq((await q.ListMastersAsync(Env.Co.Guid, "cost_centre", null, null, ct)).Single()["category"], "Primary Cost Category", "cost centre");
        Eq((await q.ListMastersAsync(Env.Co.Guid, "cost_category", null, null, ct)).Single()["name"], "Primary Cost Category", "cost category");
        Eq((await q.ListMastersAsync(Env.Co.Guid, "stock_group", null, null, ct)).Single()["name"], "Hardware", "stock group");
        Eq((await q.ListMastersAsync(Env.Co.Guid, "stock_category", null, null, ct)).Single()["name"], "Clothing", "stock category");
        Eq((await q.ListMastersAsync(Env.Co.Guid, "voucher_type", null, null, ct)).Single()["numberingmethod"], "Automatic", "voucher type");
        var groups = await q.ListMastersAsync(Env.Co.Guid, "group", null, null, ct);
        Is(groups.Any(g => g["name"] == "Sundry Debtors" && g["parent"] == "Current Assets"), "groups carry their parent");
        var ledgers = await q.ListMastersAsync(Env.Co.Guid, "LEDGER", null, null, ct);
        Is(ledgers.Any(l => l["name"] == "ABC Traders" && l["parent"] == "Sundry Debtors" && l.ContainsKey("closingbalance")), "ledger kind (case-insensitive) has balances");
    }
    await Task.CompletedTask; });
await T("Masters: period is sent to Tally as SVFROMDATE/SVTODATE; bad kind, bad range and unassigned company are refused", async () => {
    using var e = new Env(); var q = Rq(e);
    await q.ListMastersAsync(Env.Co.Guid, "ledger", new DateOnly(2026, 4, 1), new DateOnly(2026, 11, 30), ct);
    Is(e.Mock.LastExportBody!.Contains("<SVFROMDATE>20260401</SVFROMDATE>") && e.Mock.LastExportBody.Contains("<SVTODATE>20261130</SVTODATE>"), "period variables");
    Is(e.Mock.LastExportBody.Contains("<SVCURRENTCOMPANY>Demo Co</SVCURRENTCOMPANY>"), "company pinned");
    await Throws<ValidationException>(() => q.ListMastersAsync(Env.Co.Guid, "payroll", null, null, ct), "QUERY_INVALID");
    await Throws<ValidationException>(() => q.ListMastersAsync(Env.Co.Guid, "ledger", new DateOnly(2026, 5, 1), new DateOnly(2026, 4, 1), ct), "QUERY_INVALID");
    var before = e.Mock.TotalRequests;
    await Throws<CompanyException>(() => q.ListMastersAsync("guid-not-mine", "group", null, null, ct), "COMPANY_NOT_ASSIGNED");
    Eq(e.Mock.TotalRequests, before + 0, "no Tally traffic for a company that is not assigned"); });
await T("Vouchers: lines are normalised (debit negative -> IsDebit, positive amounts), dates ISO, legacy element names and stock lines parsed", async () => {
    using var e = new Env(); var q = Rq(e);
    e.Mock.SeedVoucherWithLines("Demo Co", "Sales", "S-1", "20261105", new("ABC Traders", "Invoice 1", false, false,
        [("ABC Traders", -1180m), ("Sales Account", 1000m), ("Output GST", 180m)],
        [("Widget", "Main Location", "10 Nos", "100.00/Nos", 1000m, false)]), "REF-1");
    e.Mock.SeedVoucherWithLines("Demo Co", "Purchase", "P-1", "20261106", new("ABC Traders", "", true, true,
        [("Purchase Account", -500m), ("ABC Traders", 500m)], [("Widget", "Main Location", " 5.500 Kg", "90.91/Kg", 500m, true)]));
    var page = await q.ListVouchersAsync(Env.Co.Guid, new(null, null, IncludeEntries: true), 100, 0, ct);
    Eq(page.Total, 2, "total"); var s1 = page.Vouchers.Single(v => v.Number == "S-1");
    Eq(s1.Date, "2026-11-05", "ISO date"); Eq(s1.Party, "ABC Traders", "party"); Eq(s1.Narration, "Invoice 1", "narration"); Eq(s1.Reference, "REF-1", "reference");
    Eq(s1.Amount, 1180m, "voucher amount = debit side"); Is(s1.Entries.Single(x => x.Ledger == "ABC Traders").IsDebit && !s1.Entries.Single(x => x.Ledger == "Sales Account").IsDebit, "sides");
    Is(s1.Entries.All(x => x.Amount > 0), "amounts positive");
    var inv = s1.Inventory.Single(); Eq(inv.Quantity, 10m, "qty"); Eq(inv.Unit, "Nos", "unit"); Eq(inv.Rate, 100m, "rate"); Eq(inv.Godown, "Main Location", "godown"); Is(!inv.IsInward, "sales is outward");
    var p1 = page.Vouchers.Single(v => v.Number == "P-1"); Is(p1.Optional, "optional flag");
    Eq(p1.Entries.Count, 2, "legacy LEDGERENTRIES.LIST parsed"); var pi = p1.Inventory.Single(); Eq(pi.Quantity, 5.5m, "fractional qty"); Eq(pi.Unit, "Kg", "kg"); Is(pi.IsInward, "purchase is inward");
    await Task.CompletedTask; });
await T("Voucher detail prefers ALL* entries over duplicate legacy aliases", async () =>
{
    const string response = """
        <ENVELOPE><BODY><DATA><COLLECTION><VOUCHER>
          <GUID>both-shapes</GUID><MASTERID>1</MASTERID><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>
          <VOUCHERNUMBER>S-69</VOUCHERNUMBER><DATE>20261020</DATE><AMOUNT>8978.00</AMOUNT>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Maaz Hosiery</LEDGERNAME><AMOUNT>-8978.00</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Sales Account</LEDGERNAME><AMOUNT>8550.00</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Output IGST</LEDGERNAME><AMOUNT>427.50</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Round Off</LEDGERNAME><AMOUNT>0.50</AMOUNT></ALLLEDGERENTRIES.LIST>
          <LEDGERENTRIES.LIST><LEDGERNAME>Maaz Hosiery</LEDGERNAME><AMOUNT>-8978.00</AMOUNT></LEDGERENTRIES.LIST>
          <LEDGERENTRIES.LIST><LEDGERNAME>Output IGST</LEDGERNAME><AMOUNT>427.50</AMOUNT></LEDGERENTRIES.LIST>
          <LEDGERENTRIES.LIST><LEDGERNAME>Round Off</LEDGERNAME><AMOUNT>0.50</AMOUNT></LEDGERENTRIES.LIST>
          <ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>Girlsvest V03</STOCKITEMNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
            <BILLEDQTY>190 Pcs</BILLEDQTY><RATE>45/Pcs</RATE><AMOUNT>8550.00</AMOUNT>
            <ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>Sales Account</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
              <AMOUNT>8550.00</AMOUNT></ACCOUNTINGALLOCATIONS.LIST>
          </ALLINVENTORYENTRIES.LIST>
          <INVENTORYENTRIES.LIST><STOCKITEMNAME>Girlsvest V03</STOCKITEMNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
            <BILLEDQTY>190 Pcs</BILLEDQTY><RATE>45/Pcs</RATE><AMOUNT>8550.00</AMOUNT></INVENTORYENTRIES.LIST>
        </VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>
        """;
    var voucher = TallyResponseParser.ParseVoucherDetails(response).Single();
    Eq(voucher.Entries.Count, 3, "entries should not be duplicated or repeat the inventory accounting allocation");
    Is(voucher.Entries.All(entry => entry.Ledger != "Sales Account"), "inventory accounting ledger should remain on the stock line");
    Eq(voucher.Amount, 8978m, "debit total should match the invoice");
    Eq(voucher.Inventory.Count, 1, "inventory line should not be duplicated across aliases");
    Eq(voucher.Inventory.Single().Quantity, 190m, "inventory quantity");
    Eq(voucher.Inventory.Single().AccountingLedger, "Sales Account", "inventory accounting ledger");
    await Task.CompletedTask;
});
await T("Voucher detail separates inventory allocations from the remaining ledger amount", async () =>
{
    const string response = """
        <ENVELOPE><BODY><DATA><COLLECTION><VOUCHER>
          <GUID>inventory-allocation</GUID><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>
          <VOUCHERNUMBER>S-70</VOUCHERNUMBER><DATE>20261021</DATE><AMOUNT>500.00</AMOUNT>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME><AMOUNT>-500.00</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Sales Account</LEDGERNAME><AMOUNT>500.00</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>Bra Cam</STOCKITEMNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
            <BILLEDQTY>1 doz</BILLEDQTY><RATE>400/doz</RATE><AMOUNT>400.00</AMOUNT>
            <ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>Sales Account</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
              <AMOUNT>400.00</AMOUNT></ACCOUNTINGALLOCATIONS.LIST>
          </ALLINVENTORYENTRIES.LIST>
        </VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>
        """;
    var voucher = TallyResponseParser.ParseVoucherDetails(response).Single();
    Eq(voucher.Entries.Single(entry => entry.Ledger == "Sales Account").Amount, 100m, "unallocated sales ledger remainder");
    Eq(voucher.Inventory.Single().Amount, 400m, "allocated inventory value");
    Eq(voucher.Inventory.Single().AccountingLedger, "Sales Account", "allocated ledger mapping");
    await Task.CompletedTask;
});
await T("Purchase voucher detail preserves full invoice total after subtracting inventory allocation", async () =>
{
    const string response = """
        <ENVELOPE><BODY><DATA><COLLECTION><VOUCHER>
          <GUID>purchase-allocation</GUID><VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME>
          <VOUCHERNUMBER>P-636</VOUCHERNUMBER><DATE>20261122</DATE><AMOUNT>40081.00</AMOUNT>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Supplier</LEDGERNAME><AMOUNT>40081.00</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Purchase Account</LEDGERNAME><AMOUNT>-38172.00</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Input CGST</LEDGERNAME><AMOUNT>-954.30</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Input SGST</LEDGERNAME><AMOUNT>-954.30</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST><LEDGERNAME>Round Off</LEDGERNAME><AMOUNT>-0.40</AMOUNT></ALLLEDGERENTRIES.LIST>
          <ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>BABY SUIT</STOCKITEMNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>
            <BILLEDQTY>154 Pcs</BILLEDQTY><RATE>247.87/Pcs</RATE><AMOUNT>-38172.00</AMOUNT>
            <ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>Purchase Account</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>
              <AMOUNT>-38172.00</AMOUNT></ACCOUNTINGALLOCATIONS.LIST>
          </ALLINVENTORYENTRIES.LIST>
        </VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>
        """;
    var voucher = TallyResponseParser.ParseVoucherDetails(response).Single();
    Eq(voucher.Amount, 40081m, "purchase total must include mapped inventory amount");
    Is(voucher.Entries.All(entry => entry.Ledger != "Purchase Account"), "purchase accounting allocation stays on stock line");
    Eq(voucher.Inventory.Single().AccountingLedger, "Purchase Account", "purchase inventory accounting ledger");
    await Task.CompletedTask;
});
await T("Vouchers: filter by type / ledger / stock item / guid / period, ordered, paged, and lines dropped unless asked for", async () => {
    using var e = new Env(); var q = Rq(e);
    string Seed(string type, string no, string date, string ledger, string item) => e.Mock.SeedVoucherWithLines("Demo Co", type, no, date,
        new(ledger, "", false, false, [(ledger, -100m), ("Sales Account", 100m)], item == "" ? null : [(item, "Main", "1 Nos", "100/Nos", 100m, false)]));
    Seed("Sales", "S-2", "20261110", "ABC Traders", "Widget"); var g1 = Seed("Sales", "S-1", "20261101", "ABC Traders", ""); Seed("Receipt", "R-1", "20261120", "Cash", ""); Seed("Sales", "S-3", "20261115", "ABC Traders", "Gadget");
    var all = await q.ListVouchersAsync(Env.Co.Guid, new(null, null), 100, 0, ct);
    Eq(string.Join(",", all.Vouchers.Select(v => v.Number)), "R-1,S-3,S-2,S-1", "ordered newest first"); Is(all.Vouchers.All(v => v.Entries.Count == 0 && v.Inventory.Count == 0), "lines dropped when not requested");
    Is(all.Vouchers.All(v => v.Amount == 100m), "but the voucher amount survives (a daybook of zeros would be useless)");
    var summaryFetch = XDocument.Parse(e.Mock.LastExportBody!).Descendants("FETCH").Single().Value;
    Is(!summaryFetch.Contains("LEDGERENTRIES") && !summaryFetch.Contains("INVENTORYENTRIES") &&
        !summaryFetch.Contains("BILLALLOCATIONS"), "summary list asked Tally for detail rows");
    Eq((await q.ListVouchersAsync(Env.Co.Guid, new(null, null, ["sales"]), 100, 0, ct)).Total, 3, "type filter is case-insensitive");
    Eq((await q.ListVouchersAsync(Env.Co.Guid, new(null, null, ["Sales", "Receipt"]), 100, 0, ct)).Total, 4, "several types");
    Eq((await q.ListVouchersAsync(Env.Co.Guid, new(null, null, Ledger: "cash"), 100, 0, ct)).Vouchers.Single().Number, "R-1", "ledger filter works without returning lines");
    var ledgerFilterFetch = XDocument.Parse(e.Mock.LastExportBody!).Descendants("FETCH").Single().Value;
    Is(ledgerFilterFetch.Contains("LEDGERENTRIES.LEDGERNAME") && !ledgerFilterFetch.Contains("BILLALLOCATIONS"),
        "ledger filter should request only compact filter fields");
    Eq((await q.ListVouchersAsync(Env.Co.Guid, new(null, null, StockItem: "Gadget"), 100, 0, ct)).Vouchers.Single().Number, "S-3", "stock item filter");
    Eq((await q.ListVouchersAsync(Env.Co.Guid, new(null, null, Guid: g1), 100, 0, ct)).Vouchers.Single().Number, "S-1", "guid filter (mock ignores it: matched client-side)");
    Is(e.Mock.LastExportBody!.Contains("TEGuidMatch"), "guid filter is also offered to Tally");
    var win = await q.ListVouchersAsync(Env.Co.Guid, new(new DateOnly(2026, 11, 5), new DateOnly(2026, 11, 16)), 100, 0, ct); Eq(string.Join(",", win.Vouchers.Select(v => v.Number)), "S-3,S-2", "period");
    var dateFormula = XDocument.Parse(TallyXmlBuilder.VoucherDetails("Demo Co", new(new DateOnly(2026, 10, 28), new DateOnly(2026, 10, 31))))
        .Descendants("SYSTEM").Single(x => (string?)x.Attribute("NAME") == "TEDateRange").Value;
    Is(dateFormula.Contains("$$YearOfDate:$Date") && dateFormula.Contains(">= 20261028") && dateFormula.Contains("<= 20261031"), "numeric TDL date range filter must be emitted for TallyPrime");
    Is(!dateFormula.Contains("$$Date:\""), "must not use $$Date string parsing which breaks on valid dates in TallyPrime 7.2");
    var fromOnlyFormula = XDocument.Parse(TallyXmlBuilder.VoucherDetails("Demo Co", new(new DateOnly(2026, 10, 28), null)))
        .Descendants("SYSTEM").Single(x => (string?)x.Attribute("NAME") == "TEDateRange").Value;
    Is(fromOnlyFormula.Contains(">= 20261028") && !fromOnlyFormula.Contains("<="), "from-only numeric TDL date filter");
    var toOnlyFormula = XDocument.Parse(TallyXmlBuilder.VoucherDetails("Demo Co", new(null, new DateOnly(2026, 10, 31))))
        .Descendants("SYSTEM").Single(x => (string?)x.Attribute("NAME") == "TEDateRange").Value;
    Is(toOnlyFormula.Contains("<= 20261031") && !toOnlyFormula.Contains(">="), "to-only numeric TDL date filter");
    // Even if Tally ignores SVFROMDATE/SVTODATE and returns out-of-range vouchers, client-side filtering must exclude them.
    e.Mock.ReadResponseOverride = id => id == "TEVoucherDetails"
        ? "<ENVELOPE><BODY><DATA><COLLECTION>" +
          "<VOUCHER><GUID>g-in</GUID><MASTERID>1</MASTERID><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME><VOUCHERNUMBER>IN-1</VOUCHERNUMBER><DATE>20261029</DATE><AMOUNT>-100.00</AMOUNT></VOUCHER>" +
          "<VOUCHER><GUID>g-old</GUID><MASTERID>2</MASTERID><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME><VOUCHERNUMBER>OLD-1</VOUCHERNUMBER><DATE>20260401</DATE><AMOUNT>-100.00</AMOUNT></VOUCHER>" +
          "<VOUCHER><GUID>g-new</GUID><MASTERID>3</MASTERID><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME><VOUCHERNUMBER>NEW-1</VOUCHERNUMBER><DATE>20261223</DATE><AMOUNT>-100.00</AMOUNT></VOUCHER>" +
          "</COLLECTION></DATA></BODY></ENVELOPE>"
        : null;
    var filtered = await q.ListVouchersAsync(Env.Co.Guid, new(new DateOnly(2026, 10, 28), new DateOnly(2026, 10, 31)), 100, 0, ct);
    Eq(string.Join(",", filtered.Vouchers.Select(v => v.Number)), "IN-1", "client-side date filter excludes out-of-range vouchers");
    e.Mock.ReadResponseOverride = null;
    var p2 = await q.ListVouchersAsync(Env.Co.Guid, new(null, null), 2, 2, ct); Eq(p2.Total, 4, "total ignores paging"); Eq(string.Join(",", p2.Vouchers.Select(v => v.Number)), "S-2,S-1", "page 2");
    Eq((await q.ListVouchersAsync(Env.Co.Guid, new(null, null), 100000, 0, ct)).Limit, 500, "limit capped");
    await Throws<ValidationException>(() => q.ListVouchersAsync(Env.Co.Guid, new(null, null), 10, -1, ct), "QUERY_INVALID"); });
await T("Ledger statement pages reuse one filtered Tally export", async () => {
    using var e = new Env(); var q = Rq(e);
    for (var i = 1; i <= 3; i++)
        e.Mock.SeedVoucherWithLines("Demo Co", "Sales", $"S-{i}", $"2026110{i}",
            new("ABC Traders", "", false, false, [("ABC Traders", -100m), ("Sales Account", 100m)]));
    var query = new VoucherListQuery(null, null, Ledger: "ABC Traders", IncludeEntries: true, LedgerStatement: true);
    var beforeFirst = e.Mock.TotalRequests;
    var first = await q.ListVouchersAsync(Env.Co.Guid, query, 2, 0, ct);
    Eq(first.Total, 3, "filtered total");
    Eq(e.Mock.TotalRequests - beforeFirst, 2, "one company check and one voucher export");
    var beforeSecond = e.Mock.TotalRequests;
    var second = await q.ListVouchersAsync(Env.Co.Guid, query, 2, 2, ct);
    Eq(second.Total, 3, "total retained across pages");
    Eq(second.Vouchers.Single().Number, "S-1", "second page contents");
    Eq(e.Mock.TotalRequests - beforeSecond, 1, "only company check on cached page");
});
await T("Voucher summaries fall back to lines when Tally omits the summary amount", async () => {
    using var e = new Env(); var q = Rq(e);
    e.Mock.SeedVoucherWithLines("Demo Co", "Sales", "S-1", "20261105",
        new("ABC Traders", "", false, false, [("ABC Traders", -100m), ("Sales Account", 100m)]));
    e.Mock.ReadResponseOverride = id => id == "TEVoucherDetails"
        ? "<ENVELOPE><BODY><DATA><COLLECTION><VOUCHER><GUID>fallback-guid</GUID><MASTERID>1</MASTERID><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME><VOUCHERNUMBER>S-1</VOUCHERNUMBER><DATE>20261105</DATE><ALLLEDGERENTRIES.LIST><LEDGERNAME>ABC Traders</LEDGERNAME><AMOUNT>-100.00</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>"
        : null;
    var before = e.Mock.TotalRequests;
    var page = await q.ListVouchersAsync(Env.Co.Guid, new(null, null), 100, 0, ct);
    Eq(page.Vouchers.Single().Amount, 100m, "summary amount fallback");
    Eq(e.Mock.TotalRequests - before, 3, "company verification plus summary and detail queries");
});
await T("Vouchers: a voucher posted through the job path is readable back with its lines (write/read round trip)", async () => {
    using var e = new Env(); var q = Rq(e); Eq((await e.Proc.ProcessAsync(e.VJob("rt1", "WEB-RT-1"), ct)).State, JobState.Succeeded, "posted");
    var v = (await q.ListVouchersAsync(Env.Co.Guid, new(null, null, ["Sales"], IncludeEntries: true), 10, 0, ct)).Vouchers.Single();
    Eq(v.Reference, "WEB-RT-1", "reference"); Eq(v.Amount, 1180m, "amount"); Eq(v.Entries.Count, 3, "lines"); await Task.CompletedTask; });

Console.WriteLine($"\n==== SMOKE RESULT: {Pass} passed, {Fail} failed ====");
if (Fail > 0) { Console.WriteLine("Failed: " + string.Join("; ", Failures)); }
try { Directory.Delete(tmp, true); } catch { }
return Fail == 0 ? 0 : 1;
