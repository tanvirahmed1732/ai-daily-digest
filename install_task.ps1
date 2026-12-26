# Installs (or updates) the "AI_Daily_Digest" scheduled task for the current
# Windows user. Start it by double-clicking install_task.bat.
# No administrator rights are needed. Run it again after moving the folder.
#
# The task starts run_auto.pyw:
#   - 2 minutes after you sign in
#   - 1 minute after the PC wakes from sleep or hibernate
#   - 1 minute after you unlock the PC
#   - every hour, as a catch-up
# run_auto.pyw exits at once when today's digest was already sent.
#
# Remove the task again with:  schtasks /delete /tn AI_Daily_Digest /f

$ErrorActionPreference = 'Stop'
$TaskName = 'AI_Daily_Digest'

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$launcher = Join-Path $here 'run_auto.pyw'
if (-not (Test-Path $launcher)) {
    throw "run_auto.pyw was not found in $here. Keep install_task.ps1 in the project folder."
}

# Find a Python that runs without opening a console window.
function Find-WindowlessPython {
    $pyw = Get-Command pyw.exe -ErrorAction SilentlyContinue
    if ($pyw) { return @{ Command = $pyw.Source; Prefix = '-3 ' } }
    foreach ($name in 'py.exe', 'python.exe', 'python3.exe') {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        try { $exe = & $cmd.Source -c "import sys; print(sys.executable)" } catch { continue }
        if (-not $exe) { continue }
        $candidate = Join-Path (Split-Path -Parent ("$exe".Trim())) 'pythonw.exe'
        if (Test-Path $candidate) { return @{ Command = $candidate; Prefix = '' } }
    }
    return $null
}

$python = Find-WindowlessPython
if (-not $python) {
    throw "Python was not found. Install Python 3 from python.org (Step 1 of the README), then run this again."
}

function Escape-Xml($text) { [System.Security.SecurityElement]::Escape($text) }

$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$command = Escape-Xml $python.Command
$arguments = Escape-Xml ($python.Prefix + '"' + $launcher + '"')
$workdir = Escape-Xml $here

# Wake trigger: the System log entry Windows writes on every resume. Wake source
# type 3 is the PC's own short wake to move from sleep to hibernate, so it is skipped.
$wakeQuery = Escape-Xml ("<QueryList><Query Id=`"0`" Path=`"System`"><Select Path=`"System`">" +
    "*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1]] and " +
    "*[EventData[Data[@Name='WakeSourceType']!=3]]</Select></Query></QueryList>")

$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Sends the AI Daily digest once per day. Starts at sign-in, on wake from sleep or hibernate, on unlock, and every hour as a catch-up. The launcher exits at once when today's digest was already sent.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$sid</UserId>
      <Delay>PT2M</Delay>
    </LogonTrigger>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>$wakeQuery</Subscription>
      <Delay>PT1M</Delay>
    </EventTrigger>
    <SessionStateChangeTrigger>
      <Enabled>true</Enabled>
      <StateChange>SessionUnlock</StateChange>
      <UserId>$sid</UserId>
      <Delay>PT1M</Delay>
    </SessionStateChangeTrigger>
    <CalendarTrigger>
      <Enabled>true</Enabled>
      <StartBoundary>2026-01-01T05:00:00</StartBoundary>
      <Repetition>
        <Interval>PT1H</Interval>
        <Duration>P1D</Duration>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$sid</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT3H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$command</Command>
      <Arguments>$arguments</Arguments>
      <WorkingDirectory>$workdir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

Register-ScheduledTask -TaskName $TaskName -Xml $xml -Force | Out-Null

Write-Host ""
Write-Host "Installed the scheduled task '$TaskName'."
Write-Host "  Runs : $($python.Command) $($python.Prefix)`"$launcher`""
Write-Host "  When : after sign-in, after wake from sleep, after unlock, and every hour."
Write-Host "  It sends at most one email per day and never before 5 AM."
Write-Host ""
Write-Host "If you added a run_startup.bat shortcut to the Startup folder earlier, remove it now"
Write-Host "(press Win+R, type shell:startup), or you may get two emails after a restart."
if (-not (Test-Path (Join-Path $here 'config.env'))) {
    Write-Host ""
    Write-Host "Note: config.env does not exist yet. Finish Step 6 of the README before the first run."
}
