# The one Scheduled Task XML builder, shared by scripts/PcWorker.psm1 (logon trigger, ADR 0059) and
# scripts/backup-review-task.ps1 (weekly trigger, ADR 0060). Pure: no scheduler, no filesystem, so pytest can run it
# under PowerShell 5.1 and 7. Callers supply only what differs: the trigger, the settings and the script arguments.
Set-StrictMode -Version Latest

function ConvertTo-TaskXmlText {
    <# Escapes one value for use as XML text. Everything that varies (paths, user names) goes through this. #>
    param([AllowNull()][AllowEmptyString()][string]$Text)
    [System.Security.SecurityElement]::Escape($Text)
}

function New-FleetTaskXml {
    <#
    A Scheduled Task definition (Task Scheduler schema): runs as the signed-in user with an interactive token (only
    while logged on; no password is stored) at LeastPrivilege (no admin), and runs `<Shell> <ArgsBeforeFile> -File
    "<ScriptPath>" <ArgsAfterFile>` in the script's folder.
    TriggerXml and SettingsXml are XML fragments the caller builds (escape values with ConvertTo-TaskXmlText).
    UserId, when given, pins the principal to that user.
    #>
    param(
        [Parameter(Mandatory)][string]$Description,
        [Parameter(Mandatory)][string]$Shell,
        [Parameter(Mandatory)][string]$ScriptPath,
        [Parameter(Mandatory)][string]$ArgsBeforeFile,
        [string]$ArgsAfterFile = '',
        [Parameter(Mandatory)][string]$TriggerXml,
        [Parameter(Mandatory)][string]$SettingsXml,
        [string]$UserId = '',
        [string]$Version = '1.2'
    )
    $arguments = $ArgsBeforeFile + ' -File "' + $ScriptPath + '"'
    if ($ArgsAfterFile) { $arguments += ' ' + $ArgsAfterFile }
    # The task is a Windows artifact: take the folder by string, since Split-Path on a Linux host (CI) rewrites
    # the backslashes to slashes.
    $cut = $ScriptPath.LastIndexOfAny([char[]]'\/')
    $workDir = if ($cut -gt 0) { $ScriptPath.Substring(0, $cut) } else { $ScriptPath }
    $principalUser = if ($UserId) { "`n      <UserId>$(ConvertTo-TaskXmlText $UserId)</UserId>" } else { '' }
    @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="$Version" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>$(ConvertTo-TaskXmlText $Description)</Description>
  </RegistrationInfo>
  <Triggers>
$TriggerXml
  </Triggers>
  <Principals>
    <Principal id="Author">$principalUser
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
$SettingsXml
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$(ConvertTo-TaskXmlText $Shell)</Command>
      <Arguments>$(ConvertTo-TaskXmlText $arguments)</Arguments>
      <WorkingDirectory>$(ConvertTo-TaskXmlText $workDir)</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
}

Export-ModuleMember -Function ConvertTo-TaskXmlText, New-FleetTaskXml
