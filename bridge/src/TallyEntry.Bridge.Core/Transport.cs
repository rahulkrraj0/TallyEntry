using System.Collections.Concurrent;
using System.Net;
using System.Text;

namespace TallyEntry.Bridge.Core;

public static class TallyText
{
    /// <summary>
    /// Decode a Tally reply of unknown encoding: honours a BOM (UTF-8/UTF-16 LE/BE), detects BOM-less UTF-16 by its zero bytes, else UTF-8.
    /// (Tally builds differ: some answer in UTF-16.)
    /// </summary>
    public static string Decode(byte[] b)
    {
        if (b.Length >= 3 && b[0] == 0xEF && b[1] == 0xBB && b[2] == 0xBF) return Encoding.UTF8.GetString(b, 3, b.Length - 3);
        if (b.Length >= 2 && b[0] == 0xFF && b[1] == 0xFE) return Encoding.Unicode.GetString(b, 2, b.Length - 2);
        if (b.Length >= 2 && b[0] == 0xFE && b[1] == 0xFF) return Encoding.BigEndianUnicode.GetString(b, 2, b.Length - 2);
        if (b.Length >= 4 && b[0] != 0 && b[1] == 0 && b[2] != 0 && b[3] == 0) return Encoding.Unicode.GetString(b);
        if (b.Length >= 4 && b[0] == 0 && b[1] != 0 && b[2] == 0 && b[3] != 0) return Encoding.BigEndianUnicode.GetString(b);
        return Encoding.UTF8.GetString(b);
    }
}

public sealed class TallyHttpClient
{
    private readonly HttpClient _http;
    private readonly TrustPolicy _policy;
    private readonly TimeSpan _requestTimeout;
    private readonly int _maxBytes;
    private readonly ConcurrentDictionary<TallyEndpoint, SemaphoreSlim> _endpointGates = new();

    private readonly bool _utf16Requests;
    private readonly TimeSpan _freezeCooldown;
    private readonly TimeProvider _time;
    private readonly ConcurrentDictionary<TallyEndpoint, DateTimeOffset> _frozenUntil = new();

    /// <param name="utf16Requests">Send requests as UTF-16 (with a matching XML declaration) for Tally builds that need it. Default UTF-8.</param>
    public TallyHttpClient(TrustPolicy policy, TimeSpan requestTimeout, int maxResponseBytes = 8 * 1024 * 1024, TimeSpan? connectTimeout = null, bool utf16Requests = false, TimeSpan? freezeCooldown = null, TimeProvider? timeProvider = null)
    {
        _utf16Requests = utf16Requests; _policy = policy; _requestTimeout = requestTimeout; _maxBytes = maxResponseBytes;
        _freezeCooldown = freezeCooldown ?? TimeSpan.Zero;
        _time = timeProvider ?? TimeProvider.System;
        _http = new HttpClient(new SocketsHttpHandler { ConnectTimeout = connectTimeout ?? TimeSpan.FromSeconds(10), UseProxy = false, AllowAutoRedirect = false })
        { Timeout = Timeout.InfiniteTimeSpan };
    }

    public bool IsCoolingDown(TallyEndpoint ep) =>
        _freezeCooldown > TimeSpan.Zero
        && _frozenUntil.TryGetValue(ep, out var until)
        && until > _time.GetUtcNow();

    public void EnsureNotCoolingDown(TallyEndpoint ep)
    {
        if (IsCoolingDown(ep))
            throw new TallyTransportException(TransportFailure.Timeout, true, $"Tally at {ep} recently timed out and is cooling down before retrying reads.");
    }

    public void RecordTimeout(TallyEndpoint ep)
    {
        if (_freezeCooldown > TimeSpan.Zero)
            _frozenUntil[ep] = _time.GetUtcNow() + _freezeCooldown;
    }

    private HttpContent BuildContent(string xml)
    {
        if (!_utf16Requests) return new StringContent(xml, Encoding.UTF8, "text/xml");
        var enc = new UnicodeEncoding(bigEndian: false, byteOrderMark: true);
        var bytes = enc.GetPreamble().Concat(enc.GetBytes("<?xml version=\"1.0\" encoding=\"utf-16\"?>" + xml)).ToArray();
        var c = new ByteArrayContent(bytes);
        c.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("text/xml") { CharSet = "utf-16" };
        return c;
    }

    public async Task<string> SendAsync(TallyEndpoint ep, string xml, CancellationToken ct)
    {
        _policy.EnsureHost(ep); // fail closed BEFORE any socket is opened
        using var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        cts.CancelAfter(_requestTimeout);
        var gate = _endpointGates.GetOrAdd(ep, static _ => new SemaphoreSlim(1, 1));
        try
        {
            await gate.WaitAsync(cts.Token);
            try
            {
            using var req = new HttpRequestMessage(HttpMethod.Post, ep.ToUri()) { Content = BuildContent(xml) };
            // Fresh connection per request: stops .NET silently re-sending a POST on a "reused" dead connection,
            // which could create a duplicate voucher.
            req.Headers.ConnectionClose = true;
            using var resp = await _http.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, cts.Token);
            if (resp.StatusCode != HttpStatusCode.OK)
                throw new TallyTransportException(TransportFailure.HttpError, true, $"Tally returned HTTP {(int)resp.StatusCode}.");
            await using var s = await resp.Content.ReadAsStreamAsync(cts.Token);
            using var ms = new MemoryStream(); var buf = new byte[16 * 1024]; int n;
            while ((n = await s.ReadAsync(buf, cts.Token)) > 0)
            {
                ms.Write(buf, 0, n);
                if (ms.Length > _maxBytes) throw new TallyTransportException(TransportFailure.ResponseTooLarge, true, $"Response exceeded {_maxBytes} bytes.");
            }
            _frozenUntil.TryRemove(ep, out _);
            return TallyText.Decode(ms.ToArray());
            }
            finally
            {
                gate.Release();
            }
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            if (_freezeCooldown > TimeSpan.Zero)
                _frozenUntil[ep] = _time.GetUtcNow() + _freezeCooldown;
            throw new TallyTransportException(TransportFailure.Timeout, true, "Tally request timed out.");
        }
#if NET8_0_OR_GREATER
        catch (HttpRequestException ex) when (ex.HttpRequestError == HttpRequestError.ConnectionError)
#else
        catch (HttpRequestException ex) when (ex.InnerException is System.Net.Sockets.SocketException)
#endif
        {
            throw new TallyTransportException(TransportFailure.ConnectFailed, false, $"Cannot connect to Tally at {ep}.", ex);
        }
        catch (HttpRequestException ex)
        {
            throw new TallyTransportException(TransportFailure.ConnectionLost, true, "Connection lost after request was sent.", ex);
        }
        catch (IOException ex)
        {
            throw new TallyTransportException(TransportFailure.ConnectionLost, true, "Connection lost while reading response.", ex);
        }
    }
}
