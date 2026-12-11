param(
    [Parameter(Mandatory=$true)][string]$Runtime,
    [Parameter(Mandatory=$true)][string]$SelectorPython,
    [string]$Repo = "presaint-OvO/portrait-sticker-qa",
    [string]$Gh = "gh",
    [string]$Git = "git"
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$runtimeDir = (Resolve-Path -LiteralPath $Runtime).Path
$pythonPath = (Resolve-Path -LiteralPath $SelectorPython).Path
$pythonWindowless = Join-Path (Split-Path -Parent $pythonPath) "pythonw.exe"
$worker = Join-Path $PSScriptRoot "supervise.py"
$configDir = Join-Path $root ".work"
$null = New-Item -ItemType Directory -Path $configDir -Force
$hash = [Security.Cryptography.SHA256]::Create()
try {
    $bytes = $hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($root))
    $id = [BitConverter]::ToString($bytes, 0, 6).Replace("-","")
} finally { $hash.Dispose() }
$name = "PortraitStickerQA-$id"
$parts = $Repo.Split("/")
if ($parts.Count -ne 2) { throw "Repo must have the form owner/name" }
$cfg = [ordered]@{
    runtime = $runtimeDir
    selector_python = $pythonPath
    repo = $Repo
    pages = "https://$($parts[0].ToLower()).github.io/$($parts[1])/"
    tool_dirs = @((Split-Path -Parent (Get-Command $Git).Source),(Split-Path -Parent (Get-Command $Gh).Source))
    task_name = $name
}
$cfg | ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $configDir "host.json")
if (Test-Path -LiteralPath (Join-Path $configDir "finished.json")) { return }
$arguments = '-u "' + $worker + '"'
try {
    $action = New-ScheduledTaskAction -Execute $pythonWindowless -Argument $arguments -WorkingDirectory $root
    $repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $logon = New-ScheduledTaskTrigger -AtLogOn -User ([Security.Principal.WindowsIdentity]::GetCurrent().Name)
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
    Register-ScheduledTask -TaskName $name -Action $action -Trigger @($repeat,$logon) -Settings $settings -Description "Resume the active portrait QA batch until verified publication." -Force | Out-Null
    Start-ScheduledTask -TaskName $name
    Write-Output "Resume task: $name"
} catch {
    $startup = [Environment]::GetFolderPath("Startup")
    $linkPath = Join-Path $startup ($name + ".lnk")
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($linkPath)
    $link.TargetPath = $pythonWindowless
    $link.Arguments = $arguments
    $link.WorkingDirectory = $root
    $link.WindowStyle = 7
    $link.Save()
    $cfg.startup_link = $linkPath
    $cfg | ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $configDir "host.json")
    Start-Process $pythonWindowless -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden
    Write-Output "Resume on user logon: $linkPath"
}
