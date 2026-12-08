function New-FelixPrivateDirectory([string]$Path) {
    $directory = New-Item -ItemType Directory -Path $Path -ErrorAction Stop
    if ($IsWindows -or $env:OS -eq 'Windows_NT') {
        $acl = Get-Acl -LiteralPath $directory.FullName
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($rule in @($acl.Access)) { $acl.RemoveAccessRuleAll($rule) }
        $owner = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
        foreach ($sid in @($owner, [System.Security.Principal.SecurityIdentifier]::new('S-1-5-18'))) {
            $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
                $sid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
            $acl.AddAccessRule($rule)
        }
        Set-Acl -LiteralPath $directory.FullName -AclObject $acl
    } else {
        chmod 700 -- $directory.FullName
        if ($LASTEXITCODE) { throw 'Could not restrict output permissions.' }
    }
    return $directory.FullName
}

function Get-FelixSetting([string]$Path, [string]$Name, [string]$Default) {
    if (!(Test-Path -LiteralPath $Path)) { return $Default }
    $hits = @(Get-Content -LiteralPath $Path | Where-Object { $_ -cmatch "^\s*$Name=" })
    if ($hits.Count -gt 1) { throw "Duplicate setting $Name." }
    if (!$hits.Count) { return $Default }
    return ($hits[0] -split '=', 2)[1].Trim()
}
