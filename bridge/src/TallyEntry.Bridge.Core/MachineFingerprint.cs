using System.Net.NetworkInformation;
using System.Security.Cryptography;

namespace TallyEntry.Bridge.Core;

internal static class MachineFingerprint
{
    public static IReadOnlyList<string> GetAdapterFingerprints()
    {
        return NetworkInterface.GetAllNetworkInterfaces()
            .Where(IsCandidate)
            .Select(network => Convert.ToHexString(SHA256.HashData(network.GetPhysicalAddress().GetAddressBytes())).ToLowerInvariant())
            .Distinct(StringComparer.Ordinal)
            .OrderBy(fingerprint => fingerprint, StringComparer.Ordinal)
            .Take(16)
            .ToArray();
    }

    private static bool IsCandidate(NetworkInterface network)
    {
        if (network.NetworkInterfaceType is not (NetworkInterfaceType.Ethernet or NetworkInterfaceType.Wireless80211))
            return false;

        var address = network.GetPhysicalAddress().GetAddressBytes();
        return address.Length == 6 &&
               address.Any(value => value != 0) &&
               (address[0] & 1) == 0;
    }
}
