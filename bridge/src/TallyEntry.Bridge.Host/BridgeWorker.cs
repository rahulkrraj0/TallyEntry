using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using TallyEntry.Bridge.Core;

namespace TallyEntry.Bridge.Host;

/// <summary>Returns the current one-time pairing code (read live so editing the config while the service waits works).</summary>
public delegate string? PairingCodeProvider();

/// <summary>
/// The service loop: recover interrupted jobs, pair if needed, then every tick heartbeat (when due) and poll/process jobs.
/// Failures back off exponentially with jitter and never stop the service. Logs job ids and error codes only, never accounting payloads.
/// </summary>
public sealed class BridgeWorker(ConnectorAgent agent, JobProcessor processor, BridgeSettings settings, PairingCodeProvider pairingCode,
                                 ILogger<BridgeWorker> log, TimeProvider? time = null, Func<double>? jitter = null, IJobSignal? signal = null,
                                 BridgeConnectionStatusStore? connectionStatus = null) : BackgroundService
{
    private readonly TimeProvider _time = time ?? TimeProvider.System;
    private readonly Func<double> _jitter = jitter ?? Random.Shared.NextDouble;
    private bool _paired; private int _failures; private DateTimeOffset _nextHeartbeat = DateTimeOffset.MinValue;
    public int ConsecutiveFailures => _failures;

    /// <summary>Startup: a job caught mid-send becomes UNCERTAIN (never resent blindly); then try to pair.</summary>
    public async Task<bool> InitializeAsync(CancellationToken ct)
    {
        processor.RecoverInterrupted();
        return await TryPairAsync(ct);
    }

    public async Task<bool> TryPairAsync(CancellationToken ct)
    {
        try
        {
            await agent.EnsurePairedAsync(pairingCode(), ct);
            await agent.ConnectAsync(ct);
            _paired = true;
            _failures = 0;
            SetConnectionStatus(true, "Authenticated connection to the website is active.");
            return true;
        }
        catch (BridgeException ex) when (ex.Code == "NOT_PAIRED")
        {
            SetConnectionStatus(false, "Not paired. Enter a new connector code from the website.");
            log.LogWarning("Connector is not paired. Set TallyEntryBridge:PairingCode to the one-time code shown in the TallyEntry web app.");
            return false;
        }
        catch (BridgeException ex) when (ex.Code == "DEVICE_TOKEN_REJECTED")
        {
            agent.ForgetCredentials();
            _paired = false;
            _nextHeartbeat = DateTimeOffset.MinValue;
            SetConnectionStatus(false, "The website rejected this device. Enter a fresh connector code to re-pair.");
            log.LogError("The website rejected the saved device credentials ({Code}). A new pairing code is required.", ex.Code);
            return false;
        }
        catch (BridgeException ex)
        {
            SetConnectionStatus(false, $"Pairing failed: {ex.Message}");
            log.LogError("Pairing failed: {Code} {Message}", ex.Code, ex.Message);
            return false;
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            SetConnectionStatus(false, $"Pairing could not reach the cloud: {ex.Message}");
            log.LogError("Pairing could not reach the cloud: {Message}", ex.Message);
            return false;
        }
    }

    /// <summary>One loop iteration. Returns how long to wait before the next one. Never throws except on cancellation.</summary>
    public async Task<TimeSpan> TickAsync(CancellationToken ct)
    {
        if (!_paired && !await TryPairAsync(ct)) return Backoff();

        var now = _time.GetUtcNow();
        if (now >= _nextHeartbeat)
        {
            try
            {
                await agent.SendHeartbeatAsync(ct);
                _nextHeartbeat = now + TimeSpan.FromSeconds(settings.HeartbeatIntervalSeconds);
                SetConnectionStatus(true, "Connected to the website with the saved device credentials.");
            }
            catch (BridgeException ex) when (ex.Code == "DEVICE_TOKEN_REJECTED")
            {
                return HandleRejectedCredentials(ex);
            }
            catch (Exception ex) when (ex is not OperationCanceledException) { log.LogWarning("Heartbeat failed: {Message}", ex.Message); }
        }
        try
        {
            await agent.RunOnceAsync(ct);
            if (_failures > 0) log.LogInformation("Cloud reachable again after {Failures} failed tick(s).", _failures);
            _failures = 0;
            SetConnectionStatus(true, "Connected to the website with the saved device credentials.");
            return TimeSpan.FromSeconds(settings.PollIntervalSeconds);
        }
        catch (BridgeException ex) when (ex.Code == "DEVICE_TOKEN_REJECTED")
        {
            return HandleRejectedCredentials(ex);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            log.LogWarning("Job poll failed: {Message}", ex.Message);
            SetConnectionStatus(false, $"Website connection failed: {ex.Message}");
            return Backoff();
        }
    }

    private TimeSpan HandleRejectedCredentials(BridgeException exception)
    {
        agent.ForgetCredentials();
        _paired = false;
        _nextHeartbeat = DateTimeOffset.MinValue;
        SetConnectionStatus(false, "The website rejected this device. Enter a fresh connector code to re-pair.");
        log.LogError("The website rejected the saved device credentials ({Code}). A new pairing code is required.", exception.Code);
        return Backoff();
    }

    private void SetConnectionStatus(bool connected, string message)
    {
        if (connectionStatus is null)
            return;
        try
        {
            connectionStatus.Write(connected, message);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            log.LogError(ex, "Could not update the Bridge connection status file.");
        }
    }

    /// <summary>poll * 2^(failures-1), capped at MaxBackoffSeconds, with +/-20% jitter so the first retry is prompt.</summary>
    private TimeSpan Backoff()
    {
        _failures++;
        var cap = settings.MaxBackoffSeconds;
        var secs = Math.Min(settings.PollIntervalSeconds * Math.Pow(2, Math.Min(_failures - 1, 20)), cap);
        secs = Math.Min(secs * (0.8 + 0.4 * _jitter()), cap);
        return TimeSpan.FromSeconds(Math.Max(1, secs));
    }

    protected override async Task ExecuteAsync(CancellationToken stop)
    {
        log.LogInformation("TallyEntry Bridge starting ({Endpoints} approved Tally endpoint(s), {Companies} company assignment(s)).",
            settings.ApprovedEndpoints.Count, settings.Companies.Count);
        try
        {
            try { await InitializeAsync(stop); }
            catch (Exception ex) when (ex is not OperationCanceledException)
            {   // e.g. unreadable job store: refuse to run rather than risk duplicate postings.
                log.LogCritical(ex, "Startup recovery failed; stopping so no job is processed against a damaged store.");
                throw;
            }
            while (!stop.IsCancellationRequested)
            {
                var wait = await TickAsync(stop);
                // With a push transport, wake the moment the cloud sends a job instead of sleeping out the whole poll interval.
                if (signal != null) await signal.WaitAsync(wait, stop);
                else
                {
#if NET8_0_OR_GREATER
                    await Task.Delay(wait, _time, stop);
#else
                    await Task.Delay(wait, stop);
#endif
                }
            }
        }
        catch (OperationCanceledException) when (stop.IsCancellationRequested) { }
        catch (Exception ex)
        {
            SetConnectionStatus(false, $"Bridge stopped after an error: {ex.Message}");
            throw;
        }
        // A job interrupted by shutdown stays Processing on disk and is recovered as UNCERTAIN, then reconciled, on next start.
        log.LogInformation("TallyEntry Bridge stopped.");
        SetConnectionStatus(false, "Bridge service stopped.");
    }
}
