using System.Text.Json;

namespace TallyEntry.Bridge.Host;

public sealed record BridgeConnectionStatus(bool Connected, DateTimeOffset UpdatedAt, string Message);

public sealed class BridgeConnectionStatusStore(string path)
{
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);

    public void Write(bool connected, string message)
    {
        var directory = Path.GetDirectoryName(path)
            ?? throw new InvalidOperationException("The Bridge status path must include a directory.");
        Directory.CreateDirectory(directory);
        var temporaryPath = path + ".tmp";
        File.WriteAllText(
            temporaryPath,
            JsonSerializer.Serialize(new BridgeConnectionStatus(connected, DateTimeOffset.UtcNow, message), JsonOptions));
        File.Move(temporaryPath, path, overwrite: true);
    }

    public BridgeConnectionStatus? Read()
    {
        if (!File.Exists(path))
            return null;
        return JsonSerializer.Deserialize<BridgeConnectionStatus>(File.ReadAllText(path), JsonOptions);
    }
}
