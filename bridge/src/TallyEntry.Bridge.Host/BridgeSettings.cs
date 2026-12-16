namespace TallyEntry.Bridge.Host;

public sealed class EndpointSetting
{
    public string Host { get; set; } = ""; public int Port { get; set; }
    /// <summary>Optional. Only used when this Tally does not report its product in replies, e.g. "Tally.ERP 9" or "TallyPrime 6.0".</summary>
    public string? Product { get; set; }
}
public sealed class CompanySetting
{
    public string CompanyGuid { get; set; } = ""; public string CompanyName { get; set; } = "";
    /// <summary>Which approved Tally endpoint this company lives on (Host + Port must match an entry in ApprovedEndpoints).</summary>
    public string Host { get; set; } = ""; public int Port { get; set; }
}

/// <summary>
/// Local, admin-controlled configuration (section "TallyEntryBridge"). The cloud can never change the endpoint list or company
/// assignments: they are read from this machine only. The one-time pairing code is read live from "TallyEntryBridge:PairingCode".
/// </summary>
public sealed class BridgeSettings
{
    public const string Section = "TallyEntryBridge";
    public string DataDir { get; set; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "TallyEntry", "Bridge");
    /// <summary>Address of the TallyEntry API, e.g. https://api.yourdomain.com. Required by the real cloud transport (AddTallyEntryCloudTransport).</summary>
    public string? CloudBaseUrl { get; set; }
    public string DeviceName { get; set; } = Environment.MachineName;
    public int PollIntervalSeconds { get; set; } = 5;
    public int HeartbeatIntervalSeconds { get; set; } = 30;
    public int TallyDiscoveryCacheSeconds { get; set; } = 300;
    public int TallyHeartbeatProbeTimeoutSeconds { get; set; } = 10;
    public int MaxBackoffSeconds { get; set; } = 120;
    public int TallyRequestTimeoutSeconds { get; set; } = 60;
    public int TallyConnectTimeoutSeconds { get; set; } = 5;
    public int TallyFreezeCooldownSeconds { get; set; } = 15;
    public int MaxTallyResponseMb { get; set; } = 8;
    /// <summary>Discover and allow every open company in approved Tally endpoints without a local GUID/name entry.</summary>
    public bool AutoDiscoverCompanies { get; set; } = true;
    /// <summary>Send requests to Tally as UTF-16 instead of UTF-8 (replies are auto-detected either way).</summary>
    public bool TallyUtf16Requests { get; set; }
    public List<EndpointSetting> ApprovedEndpoints { get; set; } = new();
    public List<CompanySetting> Companies { get; set; } = new();
    public List<TallyEntry.Bridge.Core.JobOperation>? AllowedOperations { get; set; }

    /// <summary>All problems at once, so an admin fixes the file in one pass.</summary>
    public IReadOnlyList<string> Validate()
    {
        var e = new List<string>();
        if (!string.IsNullOrWhiteSpace(CloudBaseUrl) && TallyEntry.Bridge.Core.CloudTransportOptions.Validate(CloudBaseUrl, out _) is { } urlProblem) e.Add(urlProblem);
        if (string.IsNullOrWhiteSpace(DataDir)) e.Add("DataDir is required.");
        if (string.IsNullOrWhiteSpace(DeviceName)) e.Add("DeviceName is required.");
        if (PollIntervalSeconds < 1) e.Add("PollIntervalSeconds must be at least 1.");
        if (HeartbeatIntervalSeconds < 1) e.Add("HeartbeatIntervalSeconds must be at least 1.");
        if (TallyDiscoveryCacheSeconds < 1) e.Add("TallyDiscoveryCacheSeconds must be at least 1.");
        if (TallyHeartbeatProbeTimeoutSeconds < 1) e.Add("TallyHeartbeatProbeTimeoutSeconds must be at least 1.");
        if (MaxBackoffSeconds < PollIntervalSeconds) e.Add("MaxBackoffSeconds must be >= PollIntervalSeconds.");
        if (TallyRequestTimeoutSeconds < 1 || TallyConnectTimeoutSeconds < 1) e.Add("Tally timeouts must be at least 1 second.");
        if (TallyFreezeCooldownSeconds < 0) e.Add("TallyFreezeCooldownSeconds cannot be negative.");
        if (MaxTallyResponseMb < 1) e.Add("MaxTallyResponseMb must be at least 1.");
        if (ApprovedEndpoints.Count == 0) e.Add("ApprovedEndpoints must list at least one Tally host/port.");

        static bool ValidHost(string h) => !string.IsNullOrWhiteSpace(h) && h.Trim() == h && !h.Contains('/') && !h.Contains(':') && Uri.CheckHostName(h) != UriHostNameType.Unknown;
        var seen = new HashSet<(string, int)>();
        foreach (var ep in ApprovedEndpoints)
        {
            if (!ValidHost(ep.Host)) e.Add($"ApprovedEndpoints: '{ep.Host}' is not a plain host name or IP address (no scheme, path or port).");
            if (ep.Port is < 1 or > 65535) e.Add($"ApprovedEndpoints: port {ep.Port} is out of range for host '{ep.Host}'.");
            if (ep.Product != null && TallyEntry.Bridge.Core.ProductParser.Parse(ep.Product).Family == TallyEntry.Bridge.Core.TallyFamily.Unknown)
                e.Add($"ApprovedEndpoints: Product '{ep.Product}' for {ep.Host}:{ep.Port} is not recognised (use e.g. 'Tally.ERP 9' or 'TallyPrime 6.0').");
            if (!seen.Add((ep.Host.ToLowerInvariant(), ep.Port))) e.Add($"ApprovedEndpoints: {ep.Host}:{ep.Port} is listed twice.");
        }
        var guids = new HashSet<string>();
        foreach (var c in Companies)
        {
            if (string.IsNullOrWhiteSpace(c.CompanyGuid)) e.Add("Companies: every company needs a CompanyGuid.");
            else if (!guids.Add(c.CompanyGuid)) e.Add($"Companies: GUID '{c.CompanyGuid}' is assigned twice.");
            if (string.IsNullOrWhiteSpace(c.CompanyName)) e.Add($"Companies: company '{c.CompanyGuid}' needs a CompanyName.");
            if (!seen.Contains((c.Host.ToLowerInvariant(), c.Port)))
                e.Add($"Companies: '{c.CompanyName}' points at {c.Host}:{c.Port}, which is not in ApprovedEndpoints.");
        }
        return e;
    }
}
