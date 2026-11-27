<#
OANDA-Bots-CtrlC.ps1 <pid> - send Ctrl-C to the (hidden) console that process <pid> runs in.
Used by OANDA-Bots.ps1 stop. Runs as its own process because it has to leave its own console
to attach to the bot's.
#>
param([Parameter(Mandatory = $true)][uint32]$ProcessId)
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class ConsoleCtrl {
    [DllImport("kernel32.dll")] static extern bool FreeConsole();
    [DllImport("kernel32.dll")] static extern bool AttachConsole(uint pid);
    [DllImport("kernel32.dll")] static extern bool SetConsoleCtrlHandler(IntPtr h, bool add);
    [DllImport("kernel32.dll")] static extern bool GenerateConsoleCtrlEvent(uint ev, uint group);
    public static bool Send(uint pid) {
        FreeConsole();
        if (!AttachConsole(pid)) return false;
        SetConsoleCtrlHandler(IntPtr.Zero, true);      // ignore the Ctrl-C ourselves
        bool ok = GenerateConsoleCtrlEvent(0, 0);
        System.Threading.Thread.Sleep(500);
        FreeConsole();
        return ok;
    }
}
'@
if ([ConsoleCtrl]::Send($ProcessId)) { exit 0 } else { exit 1 }
