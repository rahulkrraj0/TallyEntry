using System.Security.Cryptography;
using System.Text.Json;

namespace TallyEntry.Bridge.Core;

/// <summary>Explicit trust policy: only registered Tally hosts and allowed operations. The cloud never supplies hosts.</summary>
public sealed class TrustPolicy
{
    private readonly HashSet<(string, int)> _hosts;
    private readonly HashSet<JobOperation> _ops;
    public TrustPolicy(IEnumerable<TallyEndpoint> approved, IEnumerable<JobOperation>? allowedOps = null)
    {
        _hosts = approved.Select(e => (e.Host.ToLowerInvariant(), e.Port)).ToHashSet();
        // Voucher deletion is never allowed by default. Master writes are explicitly supported by the cloud Bridge protocol.
        _ops = (allowedOps ?? new[] {
            JobOperation.CreateLedger, JobOperation.UpdateLedger, JobOperation.DeleteLedger,
            JobOperation.CreateVoucher, JobOperation.UpdateVoucher, JobOperation.CancelVoucher,
            JobOperation.CreateMaster, JobOperation.UpdateMaster, JobOperation.DeleteMaster,
        }).ToHashSet();
    }
    public void EnsureHost(TallyEndpoint ep)
    {
        if (!_hosts.Contains((ep.Host.ToLowerInvariant(), ep.Port)))
            throw new PolicyException("HOST_NOT_APPROVED", $"Tally host {ep} is not registered/approved on this connector.");
    }
    public void EnsureOperation(JobOperation op)
    {
        if (!_ops.Contains(op)) throw new PolicyException("OPERATION_NOT_ALLOWED", $"Operation {op} is not allowed by policy.");
    }
}

public interface ICredentialProtector { byte[] Protect(byte[] data); byte[] Unprotect(byte[] data); }

/// <summary>AES-GCM protector with a local key file. On Windows production builds, swap for a DPAPI-backed implementation.</summary>
public sealed class AesGcmProtector : ICredentialProtector
{
    private readonly byte[] _key;
    public AesGcmProtector(string keyPath)
    {
        if (File.Exists(keyPath)) _key = File.ReadAllBytes(keyPath);
        else
        {
            _key = RandomNumberGenerator.GetBytes(32);
            File.WriteAllBytes(keyPath, _key);
#if NET7_0_OR_GREATER
            if (!OperatingSystem.IsWindows()) File.SetUnixFileMode(keyPath, UnixFileMode.UserRead | UnixFileMode.UserWrite);
#endif
        }
    }
    public byte[] Protect(byte[] data)
    {
        var nonce = RandomNumberGenerator.GetBytes(12); var tag = new byte[16]; var cipher = new byte[data.Length];
#if NET7_0_OR_GREATER
        using var aes = new AesGcm(_key, 16);
#else
        using var aes = new AesGcm(_key);
#endif
        aes.Encrypt(nonce, data, cipher, tag);
        return nonce.Concat(tag).Concat(cipher).ToArray();
    }
    public byte[] Unprotect(byte[] blob)
    {
        var nonce = blob[..12]; var tag = blob[12..28]; var cipher = blob[28..]; var plain = new byte[cipher.Length];
#if NET7_0_OR_GREATER
        using var aes = new AesGcm(_key, 16);
#else
        using var aes = new AesGcm(_key);
#endif
        aes.Decrypt(nonce, cipher, tag, plain);
        return plain;
    }
}

public sealed record DeviceCredentials(string ConnectorId, string DeviceToken);

public sealed class DeviceCredentialStore(string path, ICredentialProtector protector)
{
    public void Save(DeviceCredentials c) => File.WriteAllBytes(path, protector.Protect(JsonSerializer.SerializeToUtf8Bytes(c)));
    public DeviceCredentials? Load() =>
        File.Exists(path) ? JsonSerializer.Deserialize<DeviceCredentials>(protector.Unprotect(File.ReadAllBytes(path))) : null;
    public void Delete()
    {
        if (File.Exists(path))
            File.Delete(path);
    }
}

/// <summary>
/// Windows DPAPI (machine scope, so it keeps working for the service account) via crypt32 P/Invoke; no key file on disk.
/// Compiles everywhere but only runs on Windows. UNTESTED at runtime (no Windows machine was available).
/// </summary>
public sealed class DpapiProtector : ICredentialProtector
{
    private static readonly byte[] Entropy = System.Text.Encoding.UTF8.GetBytes("TallyEntry.Bridge.v1");
    private const int UiForbidden = 0x1, LocalMachine = 0x4;

    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    private struct DataBlob { public int cbData; public IntPtr pbData; }

    [System.Runtime.InteropServices.DllImport("crypt32.dll", SetLastError = true, CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    private static extern bool CryptProtectData(ref DataBlob dataIn, string? description, ref DataBlob entropy, IntPtr reserved, IntPtr prompt, int flags, out DataBlob dataOut);
    [System.Runtime.InteropServices.DllImport("crypt32.dll", SetLastError = true, CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
    private static extern bool CryptUnprotectData(ref DataBlob dataIn, IntPtr description, ref DataBlob entropy, IntPtr reserved, IntPtr prompt, int flags, out DataBlob dataOut);
    [System.Runtime.InteropServices.DllImport("kernel32.dll")] private static extern IntPtr LocalFree(IntPtr h);

    private static byte[] Run(byte[] input, bool protect)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException("DPAPI is only available on Windows.");
        IntPtr pIn = System.Runtime.InteropServices.Marshal.AllocHGlobal(Math.Max(input.Length, 1)), pEnt = System.Runtime.InteropServices.Marshal.AllocHGlobal(Entropy.Length); DataBlob outBlob = default;
        try
        {
            System.Runtime.InteropServices.Marshal.Copy(input, 0, pIn, input.Length);
            System.Runtime.InteropServices.Marshal.Copy(Entropy, 0, pEnt, Entropy.Length);
            var inB = new DataBlob { cbData = input.Length, pbData = pIn }; var entB = new DataBlob { cbData = Entropy.Length, pbData = pEnt };
            var ok = protect ? CryptProtectData(ref inB, null, ref entB, IntPtr.Zero, IntPtr.Zero, UiForbidden | LocalMachine, out outBlob)
                             : CryptUnprotectData(ref inB, IntPtr.Zero, ref entB, IntPtr.Zero, IntPtr.Zero, UiForbidden, out outBlob);
            if (!ok) throw new BridgeException("DPAPI_FAILED", $"DPAPI {(protect ? "protect" : "unprotect")} failed (Win32 error {System.Runtime.InteropServices.Marshal.GetLastWin32Error()}).");
            var result = new byte[outBlob.cbData];
            System.Runtime.InteropServices.Marshal.Copy(outBlob.pbData, result, 0, outBlob.cbData);
            return result;
        }
        finally { System.Runtime.InteropServices.Marshal.FreeHGlobal(pIn); System.Runtime.InteropServices.Marshal.FreeHGlobal(pEnt); if (outBlob.pbData != IntPtr.Zero) LocalFree(outBlob.pbData); }
    }
    public byte[] Protect(byte[] data) => Run(data, true);
    public byte[] Unprotect(byte[] data) => Run(data, false);
}

public static class CredentialProtectors
{
    /// <summary>DPAPI on Windows; the AES-GCM key-file protector elsewhere (development only).</summary>
    public static ICredentialProtector Create(string keyFilePath) => OperatingSystem.IsWindows() ? new DpapiProtector() : new AesGcmProtector(keyFilePath);
}
