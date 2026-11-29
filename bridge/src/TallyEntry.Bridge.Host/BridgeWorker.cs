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
                                 ILogger<BridgeWorker> log, TimeProvider? time = null, Func<double>? jitter = null, IJobSignal? signal = null) : BackgroundService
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
        try { await agent.EnsurePairedAsync(pairingCode(), ct); _paired = true; return true; }
        catch (BridgeException ex) when (ex.Code == "NOT_PAIRED")
        { log.LogWarning("Connector is not paired. Set TallyEntryBridge:PairingCode to the one-time code shown in the TallyEntry web app."); return false; }
        catch (BridgeException ex) { log.LogError("Pairing failed: {Code} {Message}", ex.Code, ex.Message); return false; }
        catch (Exception ex) when (ex is not OperationCanceledException) { log.LogError("Pairing could not reach the cloud: {Message}", ex.Message); return false; }
    }

    /// <summary>One loop iteration. Returns how long to wait before the next one. Never throws except on cancellation.</summary>
    public async Task<TimeSpan> TickAsync(CancellationToken ct)
    {
        if (!_paired && !await TryPairAsync(ct)) return Backoff();

        var now = _time.GetUtcNow();
        if (now >= _nextHeartbeat)
        {
            try { await agent.SendHeartbeatAsync(ct); _nextHeartbeat = now + TimeSpan.FromSeconds(settings.HeartbeatIntervalSeconds); }
            catch (Exception ex) when (ex is not OperationCanceledException) { log.LogWarning("Heartbeat failed: {Message}", ex.Message); }
        }
        try
        {
            await agent.RunOnceAsync(ct);
            if (_failures > 0) log.LogInformation("Cloud reachable again after {Failures} failed tick(s).", _failures);
            _failures = 0;
            return TimeSpan.FromSeconds(settings.PollIntervalSeconds);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            log.LogWarning("Job poll failed: {Message}", ex.Message);
            return Backoff();
        }
    }

    /// <summary>poll * 2^failures, capped at MaxBackoffSeconds, with +/-20% jitter so many connectors don't hit a recovering cloud together.</summary>
    private TimeSpan Backoff()
    {
        _failures++;
        var cap = settings.MaxBackoffSeconds;
        var secs = Math.Min(settings.PollIntervalSeconds * Math.Pow(2, Math.Min(_failures, 20)), cap);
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
        // A job interrupted by shutdown stays Processing on disk and is recovered as UNCERTAIN, then reconciled, on next start.
        log.LogInformation("TallyEntry Bridge stopped.");
    }
}
