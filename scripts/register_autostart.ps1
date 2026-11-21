<#
.SYNOPSIS
    Registers or unregisters JARVIS as an interactive logon Windows Scheduled Task.
.DESCRIPTION
    Registers the JarvisPersonalAssistant scheduled task in the current user's
    interactive logon session with highest privileges so WASAPI microphone capture
    and the HUD launch automatically when signing in to Windows.
#>

param(
    [switch]$Unregister
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$TaskName = "JarvisPersonalAssistant"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$LauncherPath = Join-Path $PSScriptRoot "start_jarvis.bat"

if ($Unregister) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[JARVIS] Removed scheduled task '$TaskName'."
    } else {
        Write-Host "[JARVIS] Scheduled task '$TaskName' is not registered."
    }
    exit 0
}

if (-not (Test-Path $LauncherPath)) {
    throw "Launcher not found at $LauncherPath"
}

$CurrentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Action = New-ScheduledTaskAction `
    -Execute "cmd.exe" `
    -Argument "/c `"$LauncherPath`"" `
    -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser
$Principal = New-ScheduledTaskPrincipal `
    -UserId $CurrentUser `
    -LogonType Interactive `
    -RunLevel Highest
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Principal $Principal `
    -Settings $Settings `
    -Description "Launches JARVIS Personal Assistant backend and HUD at interactive user logon." `
    -Force | Out-Null

Write-Host "[JARVIS] Registered scheduled task '$TaskName' for $CurrentUser -> $LauncherPath"
Write-Host "[JARVIS] To remove later: .\scripts\register_autostart.ps1 -Unregister"
