param(
    [Parameter(Mandatory)][string]$Database,
    [string]$User,
    [string]$EnvFile = (Join-Path $PSScriptRoot '../.env')
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../scripts/private-output.ps1')
$databasePath = (Resolve-Path -LiteralPath $Database).Path
$domain = Get-FelixSetting $EnvFile 'NODE_DOMAIN' 'jp01.example.net'
$directory = New-FelixPrivateDirectory (Join-Path $PSScriptRoot "../secrets/profiles-$([guid]::NewGuid())")
$arguments = @((Join-Path $PSScriptRoot '../scripts/accounts.py'), 'profiles', $databasePath,
    $directory, (Join-Path $PSScriptRoot 'mihomo-template.yaml'), $domain)
if ($User) { $arguments += @('--user', $User) }
& python @arguments
if ($LASTEXITCODE) { throw 'Profile generation failed.' }
