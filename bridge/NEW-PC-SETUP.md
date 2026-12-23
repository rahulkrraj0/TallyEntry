# Set up TallyEntry Bridge on a new Windows PC

The Bridge runs on the PC that can reach Tally. It connects outbound to the TallyEntry API and
connects locally to TallyPrime/Tally.ERP 9. It does not require an inbound port on the PC.

## 1. Check prerequisites

- Windows 8.1, Windows 10/11, or Windows Server with access to the Tally computer/company.
  Windows 8.0 is not supported by the .NET runtime used by this Bridge.
- Tally running with its HTTP/XML interface enabled and listening on the configured host/port
  (commonly `127.0.0.1:9000` when Tally is on this PC).
- .NET 10 SDK and the .NET Framework C# compiler on the build PC. The generated installer bundles
  the self-contained Bridge and the Microsoft Visual C++ 2015-2019 x64 Redistributable; the target PC
  does not need .NET installed.
- This combined legacy installer uses .NET 6, which is out of support. Use it only when Windows 8.1
  compatibility is required; for Windows 10 only, prefer the supported .NET 8 build.
- The API published at `https://api.tallyentry.com`, reachable from the Bridge PC.

## 2. Build the Windows installer

From the project root on a build PC, run:

```powershell
& '.\for installer creater\build-installer.ps1'
```

This builds the Bridge setup executable. The website download is versioned as
`apps\web\public\bridge\TallyEntryBridge-Setup-1.0.15.exe`.
The generated installer installs the Visual C++ runtime, then opens the Bridge setup window. It requests
administrator access, shows the default cloud URL and Tally host/port, and installs the Bridge under
`C:\Program Files\TallyEntry\Bridge` as a delayed automatic Windows service when you select
**Install to this PC / Save and Connect**. The service runs in the background after setup closes and
starts again when Windows starts. The Bridge manager creates **TallyEntry Bridge** shortcuts on the
desktop and in the Start menu after successful installation, so you can reopen its settings later.
Closing the manager does not stop the service. It retries the cloud connection automatically after
network interruptions. Selecting **Stop** disables the service from restarting at Windows startup;
choose **Start / Restart** to resume it and restore automatic startup.

The setup app also offers the .NET 8 SDK for other development and command-line tasks. This is
optional; the Bridge setup/service itself is self-contained.

Do not copy another machine's `ProgramData\TallyEntry\Bridge` data: it contains that installation's
device credentials and job state.

## 3. Configure the new PC

In the setup app, configure:

- **Cloud base URL**: defaults to `https://api.tallyentry.com`.
- **Tally host / IP** and **Tally port**: defaults to `127.0.0.1` and `9000`. Use the Tally PC's LAN
  address if Tally runs on another PC.
- **Website connector code**: enter the one-time code for the connector you registered in the
  TallyEntry web app. Selecting **Install / Save and Connect** saves the code and starts the Bridge;
  it then pairs with the website over its outbound cloud connection. Entering a fresh code replaces
  this PC's saved device credentials but preserves its job history. The code may be left blank to
  install first and pair later.

The setup app separately reports **Cloud API**, the authenticated **Website connector**, and
**Tally connection** status. If the Tally port is refused, start TallyPrime and enable its HTTP/XML
server under **F1 > Settings > Connectivity**. This checks network reachability; Tally itself must
also be running. To avoid repeatedly querying Tally while idle, heartbeat company discovery is cached
for five minutes and each discovery probe has a ten-second timeout. Opening a website page that needs
accounting data still sends a read-only query to Tally. Do not expose Tally's port to the public internet.

## 4. Install and pair

1. In the TallyEntry web app, sign in as an administrator and register a new connector. Copy its
   one-time pairing code.
2. Enter the code in the setup app and choose **Install / Save and Connect**. The Bridge reports
   whether its authenticated connection is actually online; API health alone does not mean the
   connector is paired.
3. Confirm the connector shows online in TallyEntry. After successful pairing, remove the consumed
   pairing code from `appsettings.json`; the Bridge keeps its paired device credentials in its
   protected data directory.

The service's default data directory is
`C:\ProgramData\TallyEntry\Bridge`. Back it up before replacing or uninstalling an existing Bridge
if it contains jobs that have not been reconciled.
The setup app's **Bridge service** status reports whether it is running; **Website connector** checks
the service's recent authenticated cloud connection; **Tally connection** checks the configured
Tally endpoint.

## 5. Updating or removing an older installation

To update an existing installation, launch the setup executable and choose **Install / Save and Connect**.
It stops and updates the registered service while preserving its configuration and data directory.
Resolve any pending or uncertain jobs in TallyEntry before updating.

To completely remove an old installation, first stop and remove the Windows service using an elevated
PowerShell:

```powershell
Stop-Service TallyEntryBridge
sc.exe delete TallyEntryBridge
```

This removes the service registration only; it deliberately leaves the installed files and
`C:\ProgramData\TallyEntry\Bridge` data in place. Do not delete the data directory until you have
confirmed that its device credentials and job history are no longer needed. Install the setup app
again as described above; re-pair only if you removed the data directory or need a new connector.

## Troubleshooting

- **The service is stopped or service controls appear unavailable:** use **Start / Restart** in the
  setup app. The controls remain available during status refresh; if the service exits during startup,
  the app reports its stopped state instead of claiming it started.
- **Service fails immediately:** confirm the installed `appsettings.json` is valid JSON and check
  Windows Event Viewer → Windows Logs → Application.
- **Connector stays offline:** use the setup app's **Website connector** details. If credentials
  were rejected, issue a fresh code on the website, enter it, and save again. If the cloud connection
  times out, allow outbound HTTPS/WebSocket traffic to `api.tallyentry.com` through the PC's firewall or
  proxy.
- **Tally is unreachable:** verify Tally is running, its HTTP/XML interface is enabled, and the
  configured host/port is reachable from this PC. Add only the required host/port to
  `ApprovedEndpoints`.
- The PostgreSQL hostname is not used by the Bridge. The Bridge connects to the API, not directly
  to the database.
