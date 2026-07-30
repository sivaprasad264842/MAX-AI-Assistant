using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading.Tasks;

namespace MAX.Automation.Windows
{
    public class WindowsAutomationRunner
    {
        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        public async Task<bool> LaunchApplicationAsync(string exeOrPath)
        {
            try
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = exeOrPath,
                    UseShellExecute = true
                });
                return true;
            }
            catch (Exception ex)
            {
                Console.WriteLine($"Error launching app '{exeOrPath}': {ex.Message}");
                return false;
            }
        }

        public async Task<string> RunPowerShellCommandAsync(string commandScript)
        {
            return await Task.Run(() =>
            {
                try
                {
                    var psi = new ProcessStartInfo
                    {
                        FileName = "powershell.exe",
                        Arguments = $"-NoProfile -ExecutionPolicy Bypass -Command \"{commandScript}\"",
                        RedirectStandardOutput = true,
                        RedirectStandardError = true,
                        UseShellExecute = false,
                        CreateNoWindow = true
                    };

                    using (var process = Process.Start(psi))
                    {
                        if (process == null) return "Failed to start PowerShell process.";
                        string output = process.StandardOutput.ReadToEnd();
                        string error = process.StandardError.ReadToEnd();
                        process.WaitForExit();

                        return string.IsNullOrEmpty(error) ? output : $"Error: {error}";
                    }
                }
                catch (Exception ex)
                {
                    return $"Execution Exception: {ex.Message}";
                }
            });
        }
    }
}
