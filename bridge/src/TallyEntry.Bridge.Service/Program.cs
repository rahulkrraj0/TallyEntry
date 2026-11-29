using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Hosting.WindowsServices;
using TallyEntry.Bridge.Core;
using TallyEntry.Bridge.Host;
using TallyEntry.Bridge.Service;
using System.Windows.Forms;

if (args.Contains("--service", StringComparer.OrdinalIgnoreCase) || WindowsServiceHelpers.IsWindowsService())
{
    await RunServiceAsync(args.Where(arg => !string.Equals(arg, "--service", StringComparison.OrdinalIgnoreCase)).ToArray());
}
else
{
    if (!OperatingSystem.IsWindows())
        throw new PlatformNotSupportedException("The TallyEntry Bridge setup requires Windows.");

    ApplicationConfiguration.Initialize();
    Application.Run(new BridgeManagerForm());
}

static async Task RunServiceAsync(string[] serviceArgs)
{
#if NET8_0_OR_GREATER
    // A Windows service starts with the system folder as its working directory.
    var builder = Host.CreateApplicationBuilder(new HostApplicationBuilderSettings
    {
        Args = serviceArgs,
        ContentRootPath = AppContext.BaseDirectory
    });
    builder.Services.AddWindowsService(options => options.ServiceName = "TallyEntryBridge");

    var version = typeof(Program).Assembly.GetName().Version?.ToString(3) ?? "1.0.0";
    builder.Services.AddTallyEntryBridge(builder.Configuration, version);
    builder.Services.AddTallyEntryCloudTransport(builder.Configuration, version);
    await builder.Build().RunAsync();
#else
    var version = typeof(Program).Assembly.GetName().Version?.ToString(3) ?? "1.0.0";
    await Host.CreateDefaultBuilder(serviceArgs)
        .UseContentRoot(AppContext.BaseDirectory)
        .UseWindowsService(options => options.ServiceName = "TallyEntryBridge")
        .ConfigureServices((context, services) =>
        {
            services.AddTallyEntryBridge(context.Configuration, version);
            services.AddTallyEntryCloudTransport(context.Configuration, version);
        })
        .Build()
        .RunAsync();
#endif
}
