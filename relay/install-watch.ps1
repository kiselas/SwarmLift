param([Parameter(Mandatory)][ValidatePattern('^[a-z][a-z0-9_-]{0,30}$')][string]$ProfileName,
      [switch]$Monitor)
$ErrorActionPreference = 'Stop'
if ($ProfileName -eq 'owner') { throw 'Agent profiles only' }
$name = "KiselIT-AgentMail-$ProfileName"
$instance = Split-Path (Split-Path $PSScriptRoot) -Leaf
if ($instance -match '^[a-f0-9]{20}$') { $name = "SwarmLift-$instance-$ProfileName" }
$existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
$script = Join-Path $PSScriptRoot 'watch.py'
$arguments = '-B "{0}" {1}' -f $script,$ProfileName
$minutes = if ($Monitor) { 1 } else { 5 }
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes($minutes) -RepetitionInterval (New-TimeSpan -Minutes $minutes)
if ($existing) {
    if ($existing.Actions.Count -ne 1 -or $existing.Actions[0].Arguments -ne $arguments) {
        throw 'Another mail task uses this name. Check its path before continuing.'
    }
    if ($Monitor -or !(Test-Path -LiteralPath (Join-Path (Split-Path $PSScriptRoot) "$ProfileName.monitor"))) {
        $settings = $existing.Settings
        $settings.ExecutionTimeLimit = 'PT45M'
        Set-ScheduledTask -TaskName $name -Trigger $trigger -Settings $settings | Out-Null
    }
    Write-Output 'Reused existing mail task'
    return
}
$runtime = (& python -c "import sys; print(sys.executable)").Trim()
$windowless = Join-Path (Split-Path $runtime) 'pythonw.exe'
if (!(Test-Path -LiteralPath $windowless)) { throw 'Python for Windows is required' }
& $runtime -B $script $ProfileName --init
if ($LASTEXITCODE) { throw 'Check the mailbox profile and Windows notification support' }
$action = New-ScheduledTaskAction -Execute $windowless -Argument $arguments
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 45)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Kisel IT agent mail and optional resource monitoring.'
