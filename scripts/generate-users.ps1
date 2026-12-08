param(
    [Parameter(Mandatory)][string[]]$Usernames,
    [string]$EnvFile = (Join-Path $PSScriptRoot '../.env')
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'private-output.ps1')
$count = Get-FelixSetting $EnvFile 'INITIAL_USERS' '5'
if ($count -notmatch '^[1-9][0-9]*$' -or $count -ne [string]$Usernames.Count) {
    throw 'Supply exactly INITIAL_USERS distinct usernames.'
}
$directory = New-FelixPrivateDirectory (Join-Path $PSScriptRoot "../secrets/users-$([guid]::NewGuid())")
$helper = Join-Path $PSScriptRoot 'accounts.py'
& python $helper init (Join-Path $directory 'users.json') $count @Usernames
if ($LASTEXITCODE) { throw 'Account generation failed.' }
