<#
.SYNOPSIS
    Manages JARVIS Windows interactive logon Scheduled Task (disabled by default).
.DESCRIPTION
    Supports -Status, registration (enable), and -Unregister (disable) for the
    JarvisPersonalAssistant scheduled task in the current user's interactive session.
#>

param(
    [switch]$Unregister,
    [switch]$Status
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$TaskName = "JarvisPersonalAssistant"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$LauncherPath = Join-Path $PSScriptRoot "start_jarvis.bat"

if ($Status) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Output "ENABLED"
    } else {
        Write-Output "DISABLED"
    }
    exit 0
}

if ($Unregister) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[JARVIS] Disabled autostart scheduled task '$TaskName'."
    } else {
        Write-Host "[JARVIS] Scheduled task '$TaskName' is already disabled."
    }
    exit 0
}

if (-not (Test-Path $LauncherPath)) {
    throw "Launcher not found at $LauncherPath"
}

$CurrentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$IsAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
$RunLevel = if ($IsAdmin) { "Highest" } else { "Limited" }

$Action = New-ScheduledTaskAction `
    -Execute "cmd.exe" `
    -Argument "/c `"$LauncherPath`"" `
    -WorkingDirectory $ProjectRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser
$Principal = New-ScheduledTaskPrincipal `
    -UserId $CurrentUser `
    -LogonType Interactive `
    -RunLevel $RunLevel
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

Write-Host "[JARVIS] Enabled autostart scheduled task '$TaskName' ($RunLevel) for $CurrentUser -> $LauncherPath"
