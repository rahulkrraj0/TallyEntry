using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("TallyEntry Bridge Setup")]
[assembly: AssemblyCompany("TallyEntry")]
[assembly: AssemblyProduct("TallyEntry Bridge")]
[assembly: AssemblyVersion("1.0.3.0")]
[assembly: AssemblyFileVersion("1.0.3.0")]

internal static class Program
{
    private const string BridgeResourceName = "TallyEntryBridge-Setup.exe";
    private const string SettingsResourceName = "appsettings.json";

    [STAThread]
    private static int Main()
    {
        string workDirectory = null;
        bool rebootRequired = false;
        try
        {
            if (!Environment.Is64BitOperatingSystem)
                throw new InvalidOperationException("TallyEntry Bridge requires 64-bit Windows.");

            Version windowsVersion = GetWindowsVersion();
            if (!IsSupportedWindowsVersion(windowsVersion))
                throw new InvalidOperationException("This installer supports Windows 8.1 and Windows 10. Windows 8.0 is not supported.");

            workDirectory = Path.Combine(Path.GetTempPath(), "TallyEntryBridge-Setup-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(workDirectory);

            string redistributable = ExtractResource("vc_redist.x64.exe", workDirectory);
            string bridgeSetup = ExtractResource(BridgeResourceName, workDirectory);
            ExtractResource(SettingsResourceName, workDirectory);

            using (Process prerequisite = Process.Start(new ProcessStartInfo
            {
                FileName = redistributable,
                Arguments = "/install /quiet /norestart",
                UseShellExecute = false,
                CreateNoWindow = true
            }))
            {
                if (prerequisite == null)
                    throw new InvalidOperationException("Could not start the Visual C++ runtime installer.");
                prerequisite.WaitForExit();
                if (prerequisite.ExitCode == 3010)
                {
                    rebootRequired = true;
                }
                if (prerequisite.ExitCode != 0 && prerequisite.ExitCode != 1638)
                    throw new InvalidOperationException("The Visual C++ runtime installer failed with code " + prerequisite.ExitCode + ".");
            }

            using (Process setup = Process.Start(new ProcessStartInfo
            {
                FileName = bridgeSetup,
                WorkingDirectory = workDirectory,
                UseShellExecute = false
            }))
            {
                if (setup == null)
                    throw new InvalidOperationException("Could not start TallyEntry Bridge setup.");
                setup.WaitForExit();
                if (setup.ExitCode == 0 && rebootRequired)
                    MessageBox.Show("TallyEntry Bridge is installed. Restart Windows to finish applying the Microsoft Visual C++ runtime update.",
                        "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return setup.ExitCode;
            }
        }
        catch (Exception ex)
        {
            MessageBox.Show(ex.Message, "TallyEntry Bridge setup failed", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            if (!String.IsNullOrEmpty(workDirectory))
            {
                try
                {
                    if (Directory.Exists(workDirectory))
                        Directory.Delete(workDirectory, true);
                }
                catch (Exception ex)
                {
                    MessageBox.Show("Temporary setup files could not be removed from " + workDirectory + ": " + ex.Message,
                        "TallyEntry Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            }
        }
    }

    private static Version GetWindowsVersion()
    {
        using (RegistryKey key = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion"))
        {
            string version = key == null ? null : key.GetValue("CurrentVersion") as string;
            Version parsed;
            if (Version.TryParse(version, out parsed))
                return parsed;
        }
        throw new InvalidOperationException("Could not identify the Windows version. Setup has stopped to avoid installing on an unsupported system.");
    }

    private static bool IsSupportedWindowsVersion(Version version)
    {
        return version >= new Version(6, 3);
    }

    private static string ExtractResource(string resourceName, string directory)
    {
        string path = Path.Combine(directory, resourceName);
        using (Stream input = Assembly.GetExecutingAssembly().GetManifestResourceStream(resourceName))
        {
            if (input == null)
                throw new InvalidOperationException("Installer payload is missing: " + resourceName);
            using (FileStream output = new FileStream(path, FileMode.CreateNew, FileAccess.Write))
                input.CopyTo(output);
        }
        return path;
    }
}
