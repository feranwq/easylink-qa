# Only a disposable hosted Windows x64 runner, never a user's machine.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:RUNNER_OS -ne 'Windows' -or $env:RUNNER_ARCH -ne 'X64') {
    throw 'BLOCKED: disposable GitHub-hosted Windows x64 runner required'
}
$root = Join-Path $env:RUNNER_TEMP ('easyqa-' + [guid]::NewGuid().ToString('N'))
$group = 'EasyLink public QA ' + [guid]::NewGuid().ToString('N')
$restore = @()
function Restrict-Product([string]$Path) {
    $rule = New-NetFirewallRule -DisplayName $group -Group $group -Enabled True -Profile Any -Direction Outbound -Action Block -Program $Path -RemoteAddress '0.0.0.0/2','64.0.0.0/3','96.0.0.0/4','112.0.0.0/5','120.0.0.0/6','124.0.0.0/7','126.0.0.0/8','128.0.0.0/1','::/1','8000::/1'
    if (-not (Get-NetFirewallRule -PolicyStore ActiveStore -Name $rule.Name -ErrorAction SilentlyContinue)) {
        throw 'BLOCKED: loopback-only product rule is not active'
    }
}
function Assert-Signature([string]$Path, [string]$Kind) {
    $state = (Get-AuthenticodeSignature -LiteralPath $Path).Status
    Write-Host "INFO: $Kind Authenticode: $state"
    # A pinned public unsigned artifact is distinguishable from an invalid signature.
    # Do not unblock files, relax OS trust policy or ignore an invalid signature.
    if ($state -notin @('Valid','NotSigned')) { throw 'BLOCKED: signature was present but not trusted' }
}
try {
    New-Item -ItemType Directory -Path $root | Out-Null
    $dotnet = (Get-Command dotnet.exe -CommandType Application).Source
    if (-not ((& $dotnet --list-runtimes) -match '^Microsoft\.AspNetCore\.App 10\.')) {
        throw 'BLOCKED: Windows runner does not have ASP.NET Core 10'
    }
    Write-Host "INFO: interactive window station: $([Environment]::UserInteractive); runner session: $((Get-Process -Id $PID).SessionId)"
    python -B -m qa.windows_public_e2e.stage $root
    if ($LASTEXITCODE -ne 0) { throw 'Published Windows inputs were not staged' }
    $setup = Join-Path $root 'Setup.exe'
    $install = Join-Path $root 'installed'
    Assert-Signature $setup 'installer'
    $restore = @(Get-NetFirewallProfile | Where-Object { "$($_.Enabled)" -eq 'False' } | Select-Object -ExpandProperty Name)
    foreach ($profile in $restore) { Set-NetFirewallProfile -Profile $profile -Enabled True }
    if (@(Get-NetFirewallProfile -PolicyStore ActiveStore | Where-Object { "$($_.Enabled)" -ne 'True' }).Count -ne 0) {
        throw 'BLOCKED: Windows runner firewall profiles are not active'
    }
    Restrict-Product $dotnet
    Restrict-Product $setup
    $names = @('EasyLink.exe','EasyLink.WinUI.exe','EasyLink.Desktop.exe','SyncClipboard.exe')
    foreach ($exe in $names) { Restrict-Product (Join-Path $install $exe) }
    $options = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/NOICONS', '/TASKS=""', "/DIR=""$install""")
    $installProc = Start-Process -FilePath $setup -ArgumentList $options -PassThru
    if (-not $installProc.WaitForExit(120000)) {
        Stop-Process -Id $installProc.Id -Force -ErrorAction SilentlyContinue
        throw 'BLOCKED: published installer did not finish silently'
    }
    if ($installProc.ExitCode -ne 0) { throw "FAIL: installer exit code $($installProc.ExitCode)" }
    if (-not (Test-Path -LiteralPath $install -PathType Container)) {
        throw 'FAIL: installer did not honor the disposable target'
    }
    $candidates = @(Get-ChildItem -LiteralPath $install -Filter '*.exe' -File -Recurse | Where-Object { $_.Name -in $names })
    Write-Host "INFO: found $($candidates.Count) recognized installed client executable(s)"
    if ($candidates.Count -ne 1) { throw 'BLOCKED: expected exactly one installed client executable' }
    $client = $candidates[0].FullName
    Restrict-Product $client
    Assert-Signature $client 'client'
    foreach ($process in @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $client })) {
        Stop-Process -Id $process.Id -Force
        throw 'BLOCKED: installer unexpectedly launched the app'
    }
    Write-Host 'PASS: published Windows x64 v1.0.24 installed silently in a disposable directory'
    python -B -m qa.windows_public_e2e.probe $root $dotnet $client
    if ($LASTEXITCODE -ne 0) { throw 'Windows client E2E did not pass' }
} finally {
    Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    foreach ($profile in $restore) { Set-NetFirewallProfile -Profile $profile -Enabled False }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}
