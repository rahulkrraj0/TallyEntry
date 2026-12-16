using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Logging;
using TallyEntry.Bridge.Core;

namespace TallyEntry.Bridge.Host;

public static class ServiceCollectionExtensions
{
    /// <summary>
    /// Wires the bridge from configuration section "TallyEntryBridge". Validates eagerly and throws one exception listing every problem.
    /// You must also register an <see cref="ICloudTransport"/>.
    /// </summary>
    public static IServiceCollection AddTallyEntryBridge(this IServiceCollection services, IConfiguration configuration, string agentVersion = "1.0.0")
    {
        var section = configuration.GetSection(BridgeSettings.Section);
        var settings = section.Get<BridgeSettings>() ?? new BridgeSettings();
        var errors = settings.Validate();
        if (errors.Count > 0)
            throw new InvalidOperationException("Invalid TallyEntryBridge configuration:" + string.Concat(errors.Select(e => "\n  - " + e)));

        Directory.CreateDirectory(settings.DataDir);
        string P(string f) => Path.Combine(settings.DataDir, f);
        services.AddSingleton(new BridgeConnectionStatusStore(P("connection-status.json")));
        var endpoints = settings.ApprovedEndpoints.Select(e => new TallyEndpoint(e.Host, e.Port)).ToList();
        var companies = settings.Companies.Select(c => new CompanyAssignment(c.CompanyGuid, c.CompanyName, new TallyEndpoint(c.Host, c.Port))).ToList();

        services.TryAddSingleton(TimeProvider.System);
        services.AddSingleton(settings);
        services.AddSingleton(new TrustPolicy(endpoints, settings.AllowedOperations));
        services.AddSingleton(sp => new TallyHttpClient(sp.GetRequiredService<TrustPolicy>(), TimeSpan.FromSeconds(settings.TallyRequestTimeoutSeconds),
            settings.MaxTallyResponseMb * 1024 * 1024, TimeSpan.FromSeconds(settings.TallyConnectTimeoutSeconds), settings.TallyUtf16Requests,
            TimeSpan.FromSeconds(settings.TallyFreezeCooldownSeconds), sp.GetRequiredService<TimeProvider>()));
        var hints = settings.ApprovedEndpoints.Where(e => !string.IsNullOrWhiteSpace(e.Product))
            .ToDictionary(e => new TallyEndpoint(e.Host, e.Port), e => e.Product!);
        services.AddSingleton(sp => new AdapterFactory(sp.GetRequiredService<TallyHttpClient>(), hints));
        services.AddSingleton<IJobStore>(_ => new JsonFileJobStore(P("jobs.json")));
        services.AddSingleton(sp => new JobProcessor(sp.GetRequiredService<IJobStore>(), sp.GetRequiredService<AdapterFactory>(),
            sp.GetRequiredService<TrustPolicy>(), sp.GetRequiredService<TimeProvider>()));
        services.AddSingleton<ICredentialProtector>(_ => CredentialProtectors.Create(P("device.key")));   // DPAPI on Windows
        services.AddSingleton(sp => new DeviceCredentialStore(P("device.cred"), sp.GetRequiredService<ICredentialProtector>()));
        services.AddSingleton<IEventOutbox>(_ => new JsonFileEventOutbox(P("outbox.json")));
        var connectorConfig = new ConnectorConfig(settings.DeviceName, endpoints, companies, settings.AllowedOperations, settings.AutoDiscoverCompanies);
        services.AddSingleton(connectorConfig);
        services.AddSingleton(sp => new ConnectorAgent(connectorConfig,
            sp.GetRequiredService<ICloudTransport>(), sp.GetRequiredService<DeviceCredentialStore>(), sp.GetRequiredService<AdapterFactory>(),
            sp.GetRequiredService<JobProcessor>(), sp.GetRequiredService<IJobStore>(), agentVersion, sp.GetRequiredService<IEventOutbox>(),
            TimeSpan.FromSeconds(settings.TallyDiscoveryCacheSeconds), TimeSpan.FromSeconds(settings.TallyHeartbeatProbeTimeoutSeconds),
            sp.GetRequiredService<TimeProvider>()));
        services.AddSingleton<PairingCodeProvider>(() => configuration[$"{BridgeSettings.Section}:PairingCode"]);
        services.AddSingleton<BridgeWorker>();
        services.AddHostedService(sp => sp.GetRequiredService<BridgeWorker>());
        return services;
    }

    /// <summary>
    /// Registers the real cloud transport: an outbound WebSocket to the TallyEntry API (settings: TallyEntryBridge:CloudBaseUrl).
    /// Call it in addition to <see cref="AddTallyEntryBridge"/>. Throws one exception listing the problem if the URL is missing or insecure.
    /// </summary>
    public static IServiceCollection AddTallyEntryCloudTransport(this IServiceCollection services, IConfiguration configuration, string agentVersion = "1.0.0")
    {
        var settings = configuration.GetSection(BridgeSettings.Section).Get<BridgeSettings>() ?? new BridgeSettings();
        if (CloudTransportOptions.Validate(settings.CloudBaseUrl, out var baseUrl) is { } problem)
            throw new InvalidOperationException("Invalid TallyEntryBridge configuration:\n  - " + problem);

        services.AddSingleton(sp => new BridgeQueries(sp.GetRequiredService<ConnectorConfig>(), sp.GetRequiredService<AdapterFactory>(), sp.GetRequiredService<TrustPolicy>()));
        services.AddSingleton(sp => new WebSocketCloudTransport(new CloudTransportOptions { BaseUrl = baseUrl! }, sp.GetRequiredService<DeviceCredentialStore>(),
            sp.GetRequiredService<BridgeQueries>(), settings.DeviceName, agentVersion,
            log: msg => sp.GetRequiredService<Microsoft.Extensions.Logging.ILoggerFactory>().CreateLogger("TallyEntry.Bridge.Cloud").LogInformation("{Message}", msg)));
        services.AddSingleton<ICloudTransport>(sp => sp.GetRequiredService<WebSocketCloudTransport>());
        services.AddSingleton<IJobSignal>(sp => sp.GetRequiredService<WebSocketCloudTransport>());
        return services;
    }
}
