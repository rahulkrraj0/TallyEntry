using System.Diagnostics;
using System.ComponentModel;
using System.Net.Http;
using System.Net.Sockets;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Runtime.InteropServices;
using TallyEntry.Bridge.Core;

namespace TallyEntry.Bridge.Service;

internal sealed class BridgeManagerForm : Form
{
    private const string ServiceName = "TallyEntryBridge";
    private const string ExecutableName = "TallyEntryBridge-Setup.exe";
    private static readonly string InstallDirectory = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "TallyEntry", "Bridge");
    private static readonly HttpClient CloudHealthClient = new() { Timeout = TimeSpan.FromSeconds(15) };

    private readonly TextBox _cloudUrl = new();
    private readonly TextBox _tallyHost = new();
    private readonly NumericUpDown _tallyPort = new();
    private readonly TextBox _pairingCode = new();
    private readonly Label _serviceStatus = new();
    private readonly Label _cloudStatus = new();
    private readonly Label _connectorStatus = new();
    private readonly Label _tallyStatus = new();
    private readonly Label _dotnetStatus = new();
    private readonly Button _saveButton = new();
    private readonly Button _startButton = new();
    private readonly Button _stopButton = new();
    private readonly Button _dotnetButton = new();
    private readonly Label _startupStatus = new() { Text = "Checking Bridge status..." };
    private readonly ProgressBar _startupProgress = new()
    {
        Style = ProgressBarStyle.Marquee,
        MarqueeAnimationSpeed = 30,
        Width = 160,
        Height = 18
    };
    private readonly System.Windows.Forms.Timer _statusTimer = new();
    private readonly ToolTip _statusToolTip = new();
    private bool _checkingStatus;
    private bool _serviceOperationInProgress;
    private ServiceState _serviceState;

    public BridgeManagerForm()
    {
        Text = "TallyEntry Bridge";
        Width = 620;
        Height = 720;
        MinimumSize = new Size(580, 700);
        StartPosition = FormStartPosition.CenterScreen;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath) ?? SystemIcons.Application;
        Font = new Font("Segoe UI", 9F);

        BuildLayout();
        LoadSettings();
        _serviceState = ServiceState.NotInstalled;
        UpdateServiceButtons();

        _statusTimer.Interval = 5000;
        _statusTimer.Tick += async (_, _) => await RefreshStatusAsync();
        Shown += async (_, _) =>
        {
            try
            {
                await Task.WhenAll(RefreshStatusAsync(), UpdateDotnetStatusAsync());
            }
            finally
            {
                _startupStatus.Visible = false;
                _startupProgress.Visible = false;
            }
            _statusTimer.Start();
        };
        FormClosed += (_, _) => _statusTimer.Stop();
    }

    private void BuildLayout()
    {
        var root = new TableLayoutPanel
        {
            Dock = DockStyle.Fill,
            Padding = new Padding(20),
            ColumnCount = 2,
            RowCount = 14,
            AutoSize = false
        };
        root.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 155));
        root.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 44));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 50));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 58));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 50));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 58));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 50));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 28));
        var title = new Label
        {
            Text = "TallyEntry Bridge",
            Font = new Font(Font, FontStyle.Bold),
            Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleLeft
        };
        root.Controls.Add(title, 0, 0);
        root.SetColumnSpan(title, 2);

        AddField(root, "TallyEntry API URL", _cloudUrl, 1);
        AddField(root, "Tally host / IP", _tallyHost, 2);
        _tallyPort.Minimum = 1;
        _tallyPort.Maximum = 65535;
        _tallyPort.Dock = DockStyle.Left;
        _tallyPort.Width = 130;
        AddField(root, "Tally port", _tallyPort, 3);
        _pairingCode.UseSystemPasswordChar = true;
        AddField(root, "Website connector code", _pairingCode, 4);

        root.Controls.Add(CreateCaption("Cloud API"), 0, 5);
        _cloudStatus.Dock = DockStyle.Fill;
        _cloudStatus.TextAlign = ContentAlignment.MiddleLeft;
        root.Controls.Add(_cloudStatus, 1, 5);

        root.Controls.Add(CreateCaption("Website connector"), 0, 6);
        _connectorStatus.Dock = DockStyle.Fill;
        _connectorStatus.TextAlign = ContentAlignment.MiddleLeft;
        _connectorStatus.AutoEllipsis = true;
        root.Controls.Add(_connectorStatus, 1, 6);

        var serviceCaption = CreateCaption("Bridge service");
        root.Controls.Add(serviceCaption, 0, 7);
        _serviceStatus.Dock = DockStyle.Fill;
        _serviceStatus.TextAlign = ContentAlignment.MiddleLeft;
        root.Controls.Add(_serviceStatus, 1, 7);

        var tallyCaption = CreateCaption("Tally connection");
        root.Controls.Add(tallyCaption, 0, 8);
        _tallyStatus.Dock = DockStyle.Fill;
        _tallyStatus.TextAlign = ContentAlignment.MiddleLeft;
        root.Controls.Add(_tallyStatus, 1, 8);

        root.Controls.Add(CreateCaption(".NET 8 SDK"), 0, 9);
        var dotnetActions = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.LeftToRight };
        _dotnetStatus.AutoSize = true;
        _dotnetStatus.TextAlign = ContentAlignment.MiddleLeft;
        _dotnetButton.Text = "Download and install";
        _dotnetButton.AutoSize = true;
        _dotnetButton.Click += async (_, _) => await InstallDotnetSdkAsync();
        dotnetActions.Controls.Add(_dotnetStatus);
        dotnetActions.Controls.Add(_dotnetButton);
        root.Controls.Add(dotnetActions, 1, 9);

        var actions = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.LeftToRight };
        _saveButton.Text = "Install to this PC / Save and Connect";
        _saveButton.AutoSize = true;
        _saveButton.Click += async (_, _) => await SaveAndStartAsync();
        var checkButton = new Button { Text = "Check connections now", AutoSize = true };
        checkButton.Click += async (_, _) => await RefreshStatusAsync();
        actions.Controls.Add(_saveButton);
        actions.Controls.Add(checkButton);
        root.Controls.Add(actions, 0, 10);
        root.SetColumnSpan(actions, 2);

        var serviceActions = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.LeftToRight };
        _startButton.Text = "Start / Restart";
        _startButton.AutoSize = true;
        _startButton.Click += async (_, _) => await StartServiceAsync();
        _stopButton.Text = "Stop";
        _stopButton.AutoSize = true;
        _stopButton.Click += async (_, _) => await StopServiceAsync();
        serviceActions.Controls.Add(_startButton);
        serviceActions.Controls.Add(_stopButton);
        root.Controls.Add(serviceActions, 0, 11);
        root.SetColumnSpan(serviceActions, 2);

        var note = new Label
        {
            Text = "The Bridge runs quietly in the background and reconnects automatically. Stop disables it until you choose Start / Restart.",
            Dock = DockStyle.Fill,
            ForeColor = SystemColors.GrayText,
            TextAlign = ContentAlignment.MiddleLeft
        };
        root.Controls.Add(note, 0, 12);
        root.SetColumnSpan(note, 2);

        var startupPanel = new FlowLayoutPanel
        {
            Dock = DockStyle.Fill,
            FlowDirection = FlowDirection.LeftToRight,
            WrapContents = false,
            Visible = true
        };
        _startupStatus.AutoSize = true;
        _startupStatus.TextAlign = ContentAlignment.MiddleLeft;
        startupPanel.Controls.Add(_startupStatus);
        startupPanel.Controls.Add(_startupProgress);
        root.Controls.Add(startupPanel, 0, 13);
        root.SetColumnSpan(startupPanel, 2);

        Controls.Add(root);
    }

    private static void AddField(TableLayoutPanel layout, string caption, Control input, int row)
    {
        layout.Controls.Add(CreateCaption(caption), 0, row);
        input.Dock = DockStyle.Fill;
        layout.Controls.Add(input, 1, row);
    }

    private static Label CreateCaption(string text) => new()
    {
        Text = text,
        Dock = DockStyle.Fill,
        TextAlign = ContentAlignment.MiddleLeft
    };

    private void LoadSettings()
    {
        try
        {
            var configPath = ExistingConfigPath();
            var json = File.Exists(configPath) ? File.ReadAllText(configPath) : ReadEmbeddedDefaults();
            var root = JsonNode.Parse(json) ?? throw new InvalidDataException("The bridge configuration is empty.");
            var section = root["TallyEntryBridge"] ?? throw new InvalidDataException("TallyEntryBridge settings are missing.");
            var endpoint = section["ApprovedEndpoints"]?.AsArray().FirstOrDefault();

            _cloudUrl.Text = section["CloudBaseUrl"]?.GetValue<string>() ?? "https://api.tallyentry.com";
            _tallyHost.Text = endpoint?["Host"]?.GetValue<string>() ?? "127.0.0.1";
            _tallyPort.Value = Math.Clamp(endpoint?["Port"]?.GetValue<int>() ?? 9000, 1, 65535);
            _pairingCode.Text = section["PairingCode"]?.GetValue<string>() ?? "";
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException)
        {
            MessageBox.Show(this, $"Could not load bridge settings: {ex.Message}", "TallyEntry Bridge",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    private async Task SaveAndStartAsync()
    {
        if (CloudTransportOptions.Validate(_cloudUrl.Text.Trim(), out _) is { } urlError)
        {
            MessageBox.Show(this, urlError, "Invalid cloud URL", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }
        var host = _tallyHost.Text.Trim();
        if (Uri.CheckHostName(host) == UriHostNameType.Unknown || host.Contains('/') || host.Contains(':'))
        {
            MessageBox.Show(this, "Enter a Tally host name or IP address without a scheme or port.", "Invalid Tally host",
                MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }

        SetBusy(true);
        try
        {
            var installExe = Path.Combine(InstallDirectory, ExecutableName);
            Directory.CreateDirectory(InstallDirectory);

            var service = QueryServiceState();
            if (service is ServiceState.StartPending or ServiceState.StopPending)
                service = await WaitForServiceToSettleAsync();
            if (service == ServiceState.Running)
            {
                await RunScAsync("stop", ServiceName);
                await WaitForServiceStateAsync(ServiceState.Stopped);
            }

            var runningExe = Environment.ProcessPath ?? throw new InvalidOperationException("Could not locate the running setup executable.");
            if (!Path.GetFullPath(runningExe).Equals(Path.GetFullPath(installExe), StringComparison.OrdinalIgnoreCase))
                File.Copy(runningExe, installExe, overwrite: true);

            var installConfig = Path.Combine(InstallDirectory, "appsettings.json");
            var sourceConfig = ExistingConfigPath();
            var json = File.Exists(installConfig)
                ? File.ReadAllText(installConfig)
                : File.Exists(sourceConfig)
                    ? File.ReadAllText(sourceConfig)
                    : ReadEmbeddedDefaults();
            var root = JsonNode.Parse(json) ?? throw new InvalidDataException("The bridge configuration is empty.");
            var section = root["TallyEntryBridge"] as JsonObject
                ?? throw new InvalidDataException("TallyEntryBridge settings are missing.");
            var oldPairingCode = section["PairingCode"]?.GetValue<string>() ?? "";
            section["CloudBaseUrl"] = _cloudUrl.Text.Trim();
            var pairingCode = _pairingCode.Text.Trim();
            var rePairing = !string.IsNullOrWhiteSpace(pairingCode)
                && !string.Equals(oldPairingCode, pairingCode, StringComparison.Ordinal);
            section["PairingCode"] = pairingCode;
            var endpoints = section["ApprovedEndpoints"] as JsonArray ?? new JsonArray();
            if (section["ApprovedEndpoints"] is null)
                section["ApprovedEndpoints"] = endpoints;
            if (endpoints.Count == 0)
                endpoints.Add(new JsonObject());
            var firstEndpoint = endpoints[0] as JsonObject ?? throw new InvalidDataException("The first Tally endpoint must be an object.");
            firstEndpoint["Host"] = host;
            firstEndpoint["Port"] = (int)_tallyPort.Value;

            if (rePairing)
            {
                var dataDirectory = section["DataDir"]?.GetValue<string>();
                if (string.IsNullOrWhiteSpace(dataDirectory))
                    dataDirectory = Path.Combine(
                        Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                        "TallyEntry",
                        "Bridge");
                if (!Path.IsPathRooted(dataDirectory))
                    dataDirectory = Path.GetFullPath(dataDirectory, InstallDirectory);
                var credentialsFile = Path.Combine(dataDirectory, "device.cred");
                if (File.Exists(credentialsFile))
                    File.Delete(credentialsFile);
            }

            var configTemp = installConfig + ".tmp";
            await File.WriteAllTextAsync(configTemp, root.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
            File.Move(configTemp, installConfig, overwrite: true);
            var savedRoot = JsonNode.Parse(await File.ReadAllTextAsync(installConfig));
            var savedPairingCode = savedRoot?["TallyEntryBridge"]?["PairingCode"]?.GetValue<string>();
            if (!string.Equals(savedPairingCode, pairingCode, StringComparison.Ordinal))
                throw new IOException($"The pairing code was not saved to {installConfig}.");

            if (service == ServiceState.NotInstalled)
            {
                await RunScAsync("create", ServiceName,
                    "binPath=", $"\"{installExe}\" --service",
                    "start=", "delayed-auto",
                    "obj=", $"NT SERVICE\\{ServiceName}",
                    "DisplayName=", "TallyEntry Bridge");
            }
            else
            {
                await RunScAsync("config", ServiceName, "binPath=", $"\"{installExe}\" --service", "start=", "delayed-auto");
            }

            await RunScAsync("description", ServiceName, "Connects TallyEntry to TallyPrime / Tally.ERP 9.");
            await RunScAsync("failure", ServiceName, "reset=", "86400", "actions=", "restart/5000/restart/30000/restart/60000");
            await RunScAsync("failureflag", ServiceName, "1");
            await SetDataDirectoryPermissionsAsync(root);
            await RunScAsync("start", ServiceName);
            await WaitForServiceStateAsync(ServiceState.Running);

            try
            {
                CreateDesktopShortcut(installExe);
            }
            catch (Exception ex) when (ex is COMException or IOException or UnauthorizedAccessException or InvalidOperationException)
            {
                MessageBox.Show(this, $"The Bridge is installed and running, but its desktop or Start menu shortcut could not be created: {ex.Message}",
                    "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }

            MessageBox.Show(this, $"Bridge settings, including the pairing code, were saved to:\r\n{installConfig}\r\n\r\nThe service is set to start automatically with Windows."
                    + (rePairing ? "\r\n\r\nThe new connector code will replace this PC's saved credentials. Existing Bridge job history is preserved." : ""),
                "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException or Win32Exception or JsonException)
        {
            MessageBox.Show(this, $"Could not install or start the Bridge: {ex.Message}", "TallyEntry Bridge",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            SetBusy(false);
            await RefreshStatusAsync();
        }
    }

    private async Task StartServiceAsync()
    {
        SetBusy(true);
        try
        {
            var state = await WaitForServiceToSettleAsync();
            if (state == ServiceState.NotInstalled)
            {
                MessageBox.Show(this, "Save the settings first to install the Bridge service.", "TallyEntry Bridge",
                    MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }
            if (state == ServiceState.Running)
            {
                await RunScAsync("stop", ServiceName);
                await WaitForServiceStateAsync(ServiceState.Stopped);
            }
            else if (state != ServiceState.Stopped)
            {
                throw new InvalidOperationException("The Bridge service is not in a state that can be started.");
            }
            await RunScAsync("config", ServiceName, "start=", "delayed-auto");
            await RunScAsync("failure", ServiceName, "reset=", "86400", "actions=", "restart/5000/restart/30000/restart/60000");
            await RunScAsync("failureflag", ServiceName, "1");
            await RunScAsync("start", ServiceName);
            await WaitForServiceStateAsync(ServiceState.Running);
        }
        catch (Exception ex) when (ex is InvalidOperationException or Win32Exception)
        {
            MessageBox.Show(this, $"Could not start the Bridge: {ex.Message}", "TallyEntry Bridge",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            SetBusy(false);
            await RefreshStatusAsync();
        }
    }

    private async Task StopServiceAsync()
    {
        SetBusy(true);
        try
        {
            var state = await WaitForServiceToSettleAsync();
            if (state == ServiceState.Running)
            {
                await RunScAsync("stop", ServiceName);
                await WaitForServiceStateAsync(ServiceState.Stopped);
            }
            if (state != ServiceState.NotInstalled)
                await RunScAsync("config", ServiceName, "start=", "disabled");
        }
        catch (Exception ex) when (ex is InvalidOperationException or Win32Exception)
        {
            MessageBox.Show(this, $"Could not stop the Bridge: {ex.Message}", "TallyEntry Bridge",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            SetBusy(false);
            await RefreshStatusAsync();
        }
    }

    private async Task RefreshStatusAsync()
    {
        if (_checkingStatus || IsDisposed)
            return;
        _checkingStatus = true;
        try
        {
            var state = QueryServiceState();
            _serviceState = state;
            _serviceStatus.Text = state switch
            {
                ServiceState.Running => "Running in the background",
                ServiceState.Stopped => "Installed, but stopped — click Start / Restart",
                ServiceState.StartPending => "Starting",
                ServiceState.StopPending => "Stopping",
                ServiceState.NotInstalled => "Not installed",
                _ => "Service state unavailable"
            };
            _serviceStatus.ForeColor = state == ServiceState.Running ? Color.DarkGreen : Color.DarkOrange;
            UpdateServiceButtons();
            await Task.WhenAll(CheckCloudApiAsync(), CheckTallyAsync());
            RefreshWebsiteConnectorStatus(state);
        }
        catch (Exception ex) when (ex is InvalidOperationException or Win32Exception)
        {
            _serviceStatus.Text = $"Status unavailable: {ex.Message}";
            _serviceStatus.ForeColor = Color.DarkRed;
            _cloudStatus.Text = "Status unavailable";
            _cloudStatus.ForeColor = Color.DarkRed;
            _connectorStatus.Text = "Status unavailable";
            _connectorStatus.ForeColor = Color.DarkRed;
            _tallyStatus.Text = "Not connected";
            _tallyStatus.ForeColor = Color.DarkRed;
        }
        finally
        {
            _checkingStatus = false;
        }
    }

    private void RefreshWebsiteConnectorStatus(ServiceState serviceState)
    {
        if (serviceState != ServiceState.Running)
        {
            _connectorStatus.Text = "Bridge service is not running";
            _connectorStatus.ForeColor = Color.DarkOrange;
            _statusToolTip.SetToolTip(_connectorStatus, "Start the Bridge service to connect this PC to the website.");
            return;
        }

        try
        {
            var config = JsonNode.Parse(File.ReadAllText(ExistingConfigPath()))
                ?? throw new InvalidDataException("The Bridge settings are empty.");
            var configuredDirectory = config["TallyEntryBridge"]?["DataDir"]?.GetValue<string>();
            var dataDirectory = string.IsNullOrWhiteSpace(configuredDirectory)
                ? Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                    "TallyEntry",
                    "Bridge")
                : configuredDirectory;
            if (!Path.IsPathRooted(dataDirectory))
                dataDirectory = Path.GetFullPath(dataDirectory, InstallDirectory);
            var statusPath = Path.Combine(dataDirectory, "connection-status.json");
            if (!File.Exists(statusPath))
            {
                _connectorStatus.Text = "Waiting for the Bridge connection report";
                _connectorStatus.ForeColor = Color.DarkOrange;
                _statusToolTip.SetToolTip(_connectorStatus, "Update the Bridge installer if this message remains.");
                return;
            }

            using var document = JsonDocument.Parse(File.ReadAllText(statusPath));
            var root = document.RootElement;
            var connected = root.GetProperty("connected").GetBoolean();
            var updatedAt = root.GetProperty("updatedAt").GetDateTimeOffset();
            var message = root.GetProperty("message").GetString() ?? "No connection details were reported.";
            if (DateTimeOffset.UtcNow - updatedAt > TimeSpan.FromSeconds(90))
            {
                _connectorStatus.Text = "No recent website connection";
                _connectorStatus.ForeColor = Color.DarkRed;
                _statusToolTip.SetToolTip(_connectorStatus, "The Bridge has not reported an authenticated connection recently. " + message);
                return;
            }

            _connectorStatus.Text = connected ? "Online (authenticated)" : message;
            _connectorStatus.ForeColor = connected ? Color.DarkGreen : Color.DarkRed;
            _statusToolTip.SetToolTip(_connectorStatus, message);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException)
        {
            _connectorStatus.Text = "Connection status unavailable";
            _connectorStatus.ForeColor = Color.DarkRed;
            _statusToolTip.SetToolTip(_connectorStatus, ex.Message);
        }
    }

    private async Task CheckCloudApiAsync()
    {
        var cloudUrl = _cloudUrl.Text.Trim();
        if (CloudTransportOptions.Validate(cloudUrl, out var baseUri) is { } validationError)
        {
            _cloudStatus.Text = validationError;
            _cloudStatus.ForeColor = Color.DarkRed;
            return;
        }

        _cloudStatus.Text = "Checking API...";
        _cloudStatus.ForeColor = SystemColors.ControlText;
        try
        {
            var healthUri = new Uri(baseUri!, "health");
            using var response = await CloudHealthClient.GetAsync(healthUri);
            _cloudStatus.Text = response.IsSuccessStatusCode
                ? "API reachable"
                : $"API returned HTTP {(int)response.StatusCode}";
            _cloudStatus.ForeColor = response.IsSuccessStatusCode ? Color.DarkGreen : Color.DarkRed;
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or UriFormatException)
        {
            _cloudStatus.Text = ex is TaskCanceledException
                ? $"API health check timed out after 15 seconds. Check DNS/firewall access to {_cloudUrl.Text.Trim()}."
                : ex is HttpRequestException
                    ? $"Cannot reach API: {ex.Message}"
                    : $"Invalid API address: {ex.Message}";
            _cloudStatus.ForeColor = Color.DarkRed;
        }
    }

    private async Task CheckTallyAsync()
    {
        var host = _tallyHost.Text.Trim();
        var port = (int)_tallyPort.Value;
        _tallyStatus.Text = "Checking...";
        _tallyStatus.ForeColor = SystemColors.ControlText;
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(3));
            using var client = new TcpClient();
            await client.ConnectAsync(host, port, timeout.Token);
            _tallyStatus.Text = $"Connected to {host}:{port}";
            _tallyStatus.ForeColor = Color.DarkGreen;
            _statusToolTip.SetToolTip(_tallyStatus, $"Tally is accepting connections at {host}:{port}.");
        }
        catch (SocketException ex)
        {
            _tallyStatus.Text = ex.SocketErrorCode == SocketError.ConnectionRefused
                ? $"Tally refused {host}:{port}. Start TallyPrime and enable HTTP/XML in F1 > Settings > Connectivity."
                : $"Cannot reach Tally at {host}:{port} — {ex.Message}";
            _tallyStatus.ForeColor = Color.DarkRed;
            _statusToolTip.SetToolTip(_tallyStatus, ex.Message);
        }
        catch (Exception ex) when (ex is OperationCanceledException or ArgumentException)
        {
            _tallyStatus.Text = $"Not connected to {host}:{port} — {ex.Message}";
            _tallyStatus.ForeColor = Color.DarkRed;
            _statusToolTip.SetToolTip(_tallyStatus, ex.Message);
        }
    }

    private void UpdateServiceButtons()
    {
        var installed = _serviceState != ServiceState.NotInstalled;
        _startButton.Enabled = installed && !_serviceOperationInProgress;
        _stopButton.Enabled = installed && !_serviceOperationInProgress;
    }

    private async Task UpdateDotnetStatusAsync()
    {
        UpdateDotnetStatus(await Task.Run(GetInstalledDotnetSdkVersion));
    }

    private void UpdateDotnetStatus(string? sdkVersion)
    {
        _dotnetStatus.Text = sdkVersion is null ? "Not installed" : $"Installed ({sdkVersion})";
        _dotnetStatus.ForeColor = sdkVersion is null ? Color.DarkOrange : Color.DarkGreen;
        _dotnetButton.Enabled = sdkVersion is null;
        _dotnetButton.Text = sdkVersion is null ? "Download and install" : "Already installed";
    }

    private async Task InstallDotnetSdkAsync()
    {
        if (GetInstalledDotnetSdkVersion() is { } installedVersion)
        {
            UpdateDotnetStatus(installedVersion);
            MessageBox.Show(this, $".NET 8 SDK {installedVersion} is already installed.", "TallyEntry Bridge",
                MessageBoxButtons.OK, MessageBoxIcon.Information);
            return;
        }

        _dotnetButton.Enabled = false;
        _dotnetStatus.Text = "Finding the latest .NET 8 SDK...";
        _dotnetStatus.ForeColor = SystemColors.ControlText;
        string? installerPath = null;
        try
        {
            using var http = new HttpClient { Timeout = TimeSpan.FromMinutes(10) };
            using var releaseDocument = await LoadSdkReleaseMetadataAsync(http);
            var installer = FindLatestSdkInstaller(releaseDocument.RootElement);

            installerPath = Path.Combine(Path.GetTempPath(), $"dotnet-sdk-{Guid.NewGuid():N}.exe");
            _dotnetStatus.Text = $"Downloading .NET SDK {installer.Version}...";
            using var response = await http.GetAsync(installer.Url, HttpCompletionOption.ResponseHeadersRead);
            response.EnsureSuccessStatusCode();
            await using (var output = File.Create(installerPath))
                await response.Content.CopyToAsync(output);

            string actualHash;
            await using (var installerStream = File.OpenRead(installerPath))
#if NET8_0_OR_GREATER
                actualHash = Convert.ToHexString(await SHA512.HashDataAsync(installerStream));
#else
            {
                using var sha512 = SHA512.Create();
                actualHash = Convert.ToHexString(sha512.ComputeHash(installerStream));
            }
#endif
            if (!actualHash.Equals(installer.Sha512, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("The downloaded .NET SDK installer did not match Microsoft's published SHA-512 hash.");

            _dotnetStatus.Text = "Installing .NET 8 SDK...";
            var result = await RunCommandAsync(installerPath, "/install", "/quiet", "/norestart");
            if (result.ExitCode is not (0 or 3010))
                throw new InvalidOperationException($"The .NET SDK installer failed with exit code {result.ExitCode}: {result.Output.Trim()}");

            ConfigureDotnetEnvironment();
            var verifiedVersion = GetInstalledDotnetSdkVersion();
            UpdateDotnetStatus(verifiedVersion);
            if (verifiedVersion is null)
                throw new InvalidOperationException("The installer completed, but .NET 8 SDK could not be found. Restart Windows and check again.");

            MessageBox.Show(this, "The .NET 8 SDK is installed and DOTNET_ROOT/PATH are configured. Open terminals will need to be reopened to see the updated PATH.",
                "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }
        catch (Exception ex) when (ex is HttpRequestException or IOException or UnauthorizedAccessException or JsonException or InvalidDataException or InvalidOperationException or Win32Exception or TaskCanceledException)
        {
            _dotnetStatus.Text = "Installation failed";
            _dotnetStatus.ForeColor = Color.DarkRed;
            MessageBox.Show(this, $"Could not install .NET 8 SDK: {ex.Message}", "TallyEntry Bridge",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            if (installerPath is not null && File.Exists(installerPath))
            {
                try
                {
                    File.Delete(installerPath);
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    MessageBox.Show(this, $"The SDK installer could not be removed from the temporary folder: {ex.Message}",
                        "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            }
            await UpdateDotnetStatusAsync();
        }
    }

    private static async Task<JsonDocument> LoadSdkReleaseMetadataAsync(HttpClient http)
    {
        var metadataUrls = new[]
        {
            "https://dotnetcli.blob.core.windows.net/dotnet/release-metadata/8.0/releases.json",
            "https://builds.dotnet.microsoft.com/dotnet/release-metadata/8.0/releases.json"
        };
        var failures = new List<string>();
        foreach (var metadataUrl in metadataUrls)
        {
            try
            {
                using var response = await http.GetAsync(metadataUrl, HttpCompletionOption.ResponseHeadersRead);
                response.EnsureSuccessStatusCode();
                await using var content = await response.Content.ReadAsStreamAsync();
                return await JsonDocument.ParseAsync(content);
            }
            catch (Exception ex) when (ex is HttpRequestException or IOException or JsonException or TaskCanceledException)
            {
                failures.Add($"{new Uri(metadataUrl).Host}: {ex.Message}");
            }
        }

        throw new HttpRequestException(
            "Could not reach Microsoft's .NET SDK download metadata. Check that this PC has internet access and that DNS, firewall, or proxy settings allow HTTPS to Microsoft download servers. " +
            string.Join(" | ", failures));
    }

    private static (string Version, string Url, string Sha512) FindLatestSdkInstaller(JsonElement metadata)
    {
        if (!metadata.TryGetProperty("releases", out var releases) || releases.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("Microsoft's .NET release metadata has no releases list.");
        foreach (var release in releases.EnumerateArray())
        {
            if (!release.TryGetProperty("sdk", out var sdk) || sdk.ValueKind != JsonValueKind.Object)
                continue;
            if (!sdk.TryGetProperty("version", out var versionElement) ||
                versionElement.ValueKind != JsonValueKind.String ||
                !sdk.TryGetProperty("files", out var files) ||
                files.ValueKind != JsonValueKind.Array)
                continue;
            var version = versionElement.GetString()!;
            foreach (var file in files.EnumerateArray())
            {
                if (file.ValueKind != JsonValueKind.Object ||
                    !file.TryGetProperty("rid", out var rid) || rid.GetString() != "win-x64" ||
                    !file.TryGetProperty("name", out var fileName) || fileName.ValueKind != JsonValueKind.String)
                    continue;
                var name = fileName.GetString();
                if (name is null || !name.StartsWith("dotnet-sdk-", StringComparison.OrdinalIgnoreCase) ||
                    !name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
                    continue;
                if (!file.TryGetProperty("url", out var urlElement) || urlElement.ValueKind != JsonValueKind.String ||
                    !file.TryGetProperty("hash", out var hashElement) || hashElement.ValueKind != JsonValueKind.String)
                    continue;
                var url = urlElement.GetString();
                var hash = hashElement.GetString();
                if (Uri.TryCreate(url, UriKind.Absolute, out var installerUri) &&
                    installerUri.Scheme == Uri.UriSchemeHttps &&
                    hash is { Length: 128 } && hash.All(Uri.IsHexDigit))
                    return (version, installerUri.AbsoluteUri, hash);
            }
        }
        throw new InvalidDataException("Microsoft's release metadata did not contain a .NET 8 SDK installer for Windows x64.");
    }

    private static string? GetInstalledDotnetSdkVersion()
    {
        var dotnetPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "dotnet", "dotnet.exe");
        var executable = File.Exists(dotnetPath) ? dotnetPath : "dotnet.exe";
        try
        {
            using var process = new Process
            {
                StartInfo = new ProcessStartInfo(executable, "--list-sdks")
                {
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    CreateNoWindow = true
                }
            };
            process.Start();
            var output = process.StandardOutput.ReadToEnd();
            process.WaitForExit(10000);
            if (!process.HasExited || process.ExitCode != 0)
                return null;
            return output.Split(Environment.NewLine, StringSplitOptions.RemoveEmptyEntries)
                .Select(line => line.Split(' ', StringSplitOptions.RemoveEmptyEntries).FirstOrDefault())
                .FirstOrDefault(version => version?.StartsWith("8.", StringComparison.Ordinal) == true);
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException)
        {
            return null;
        }
    }

    private static void ConfigureDotnetEnvironment()
    {
        var dotnetDirectory = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "dotnet");
        Environment.SetEnvironmentVariable("DOTNET_ROOT", dotnetDirectory, EnvironmentVariableTarget.Machine);
        var machinePath = Environment.GetEnvironmentVariable("Path", EnvironmentVariableTarget.Machine) ?? "";
        var paths = machinePath.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        if (!paths.Any(path => Path.GetFullPath(path).Equals(Path.GetFullPath(dotnetDirectory), StringComparison.OrdinalIgnoreCase)))
            Environment.SetEnvironmentVariable("Path", string.Join(Path.PathSeparator, paths.Append(dotnetDirectory)), EnvironmentVariableTarget.Machine);

        SendMessageTimeout(new IntPtr(0xffff), 0x001A, IntPtr.Zero, "Environment", 0x0002, 5000, out _);
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr SendMessageTimeout(IntPtr window, uint message, IntPtr wParam, string lParam,
        uint flags, uint timeout, out IntPtr result);

    private void SetBusy(bool busy)
    {
        _serviceOperationInProgress = busy;
        _saveButton.Enabled = !busy;
        UpdateServiceButtons();
    }

    private static async Task SetDataDirectoryPermissionsAsync(JsonNode root)
    {
        var configured = root["TallyEntryBridge"]?["DataDir"]?.GetValue<string>();
        var dataDirectory = string.IsNullOrWhiteSpace(configured)
            ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "TallyEntry", "Bridge")
            : configured;
        Directory.CreateDirectory(dataDirectory);
        var result = await RunCommandAsync("icacls.exe",
            dataDirectory,
            "/inheritance:r",
            "/grant:r",
            "SYSTEM:(OI)(CI)F",
            "Administrators:(OI)(CI)F",
            $"NT SERVICE\\{ServiceName}:(OI)(CI)M");
        if (result.ExitCode != 0)
            throw new InvalidOperationException($"Could not set permissions on '{dataDirectory}': {result.Output.Trim()}");
    }

    private static async Task RunScAsync(params string[] args)
    {
        var result = await RunCommandAsync("sc.exe", args);
        if (result.ExitCode != 0)
            throw new InvalidOperationException($"Windows service command failed: {result.Output.Trim()}");
    }

    private static async Task<(int ExitCode, string Output)> RunCommandAsync(string executable, params string[] args)
    {
        using var process = new Process
        {
            StartInfo = new ProcessStartInfo(executable)
            {
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true
            }
        };
        foreach (var arg in args)
            process.StartInfo.ArgumentList.Add(arg);
        process.Start();
        var stdout = process.StandardOutput.ReadToEndAsync();
        var stderr = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();
        return (process.ExitCode, $"{await stdout}{await stderr}");
    }

    private static ServiceState QueryServiceState()
    {
        using var process = new Process
        {
            StartInfo = new ProcessStartInfo("sc.exe", $"query {ServiceName}")
            {
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true
            }
        };
        process.Start();
        var output = process.StandardOutput.ReadToEnd() + process.StandardError.ReadToEnd();
        process.WaitForExit();
        if (output.Contains("1060", StringComparison.OrdinalIgnoreCase))
            return ServiceState.NotInstalled;
        var stateLine = output.Split(Environment.NewLine, StringSplitOptions.RemoveEmptyEntries)
            .FirstOrDefault(line => line.TrimStart().StartsWith("STATE", StringComparison.OrdinalIgnoreCase));
        var stateValue = stateLine?.Split(':', 2).LastOrDefault()?.Trim().Split(' ', StringSplitOptions.RemoveEmptyEntries).FirstOrDefault();
        if (int.TryParse(stateValue, out var stateCode))
        {
            return stateCode switch
            {
                1 => ServiceState.Stopped,
                2 => ServiceState.StartPending,
                3 => ServiceState.StopPending,
                4 => ServiceState.Running,
                _ => ServiceState.Pending
            };
        }
        if (process.ExitCode != 0)
            throw new InvalidOperationException($"Could not query service state: {output.Trim()}");
        return ServiceState.Pending;
    }

    private static async Task WaitForServiceStateAsync(ServiceState expected)
    {
        var until = DateTime.UtcNow.AddSeconds(30);
        while (DateTime.UtcNow < until)
        {
            var state = QueryServiceState();
            if (state == expected)
                return;
            if (expected == ServiceState.Running && state == ServiceState.Stopped)
            {
                var details = await RunCommandAsync("sc.exe", "queryex", ServiceName);
                throw new InvalidOperationException($"The Bridge service stopped before it could start. {details.Output.Trim()}");
            }
            if (state == ServiceState.NotInstalled)
                throw new InvalidOperationException("The Bridge service is no longer installed.");
            await Task.Delay(500);
        }
        throw new InvalidOperationException($"The Bridge service did not reach the {expected.ToString().ToLowerInvariant()} state in time.");
    }

    private static async Task<ServiceState> WaitForServiceToSettleAsync()
    {
        var until = DateTime.UtcNow.AddSeconds(30);
        while (DateTime.UtcNow < until)
        {
            var state = QueryServiceState();
            if (state is not (ServiceState.StartPending or ServiceState.StopPending))
                return state;
            await Task.Delay(500);
        }
        throw new InvalidOperationException("The Bridge service remained in a starting or stopping state for too long.");
    }

    private static string ExistingConfigPath()
    {
        var installedConfig = Path.Combine(InstallDirectory, "appsettings.json");
        if (File.Exists(installedConfig))
            return installedConfig;
        return Path.Combine(AppContext.BaseDirectory, "appsettings.json");
    }

    private static void CreateDesktopShortcut(string targetPath)
    {
        var desktopDirectory = Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory);
        const string shortcutName = "TallyEntry Bridge.lnk";
        Directory.CreateDirectory(desktopDirectory);
        CreateShortcut(Path.Combine(desktopDirectory, shortcutName), targetPath);

        var startMenuDirectory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms),
            "TallyEntry");
        Directory.CreateDirectory(startMenuDirectory);
        CreateShortcut(Path.Combine(startMenuDirectory, shortcutName), targetPath);
    }

    private static void CreateShortcut(string shortcutPath, string targetPath)
    {
        var shellType = Type.GetTypeFromProgID("WScript.Shell")
            ?? throw new InvalidOperationException("Windows Script Host is unavailable.");
        object? shell = null;
        object? shortcut = null;
        try
        {
            shell = Activator.CreateInstance(shellType)
                ?? throw new InvalidOperationException("Could not create the Windows shortcut service.");
            shortcut = shellType.InvokeMember(
                "CreateShortcut",
                BindingFlags.InvokeMethod,
                binder: null,
                target: shell,
                args: [shortcutPath]);
            if (shortcut is null)
                throw new InvalidOperationException("Windows did not create the shortcut.");
            var shortcutType = shortcut.GetType();
            shortcutType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, [targetPath]);
            shortcutType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, [InstallDirectory]);
            shortcutType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, shortcut, [$"{targetPath},0"]);
            shortcutType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, ["Open TallyEntry Bridge settings"]);
            shortcutType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, []);
            if (!File.Exists(shortcutPath))
                throw new IOException($"Windows did not save the shortcut at {shortcutPath}.");
        }
        catch (TargetInvocationException ex)
        {
            throw new InvalidOperationException($"Windows could not create the shortcut at {shortcutPath}.", ex.InnerException ?? ex);
        }
        finally
        {
            if (shortcut is not null && Marshal.IsComObject(shortcut))
                Marshal.FinalReleaseComObject(shortcut);
            if (shell is not null && Marshal.IsComObject(shell))
                Marshal.FinalReleaseComObject(shell);
        }
    }

    private static string ReadEmbeddedDefaults()
    {
        using var stream = typeof(BridgeManagerForm).Assembly
            .GetManifestResourceStream("TallyEntry.Bridge.Service.appsettings.json")
            ?? throw new InvalidOperationException("The default bridge settings are missing from this executable.");
        using var reader = new StreamReader(stream);
        return reader.ReadToEnd();
    }

    private enum ServiceState
    {
        NotInstalled,
        Stopped,
        Running,
        StartPending,
        StopPending,
        Pending
    }
}
