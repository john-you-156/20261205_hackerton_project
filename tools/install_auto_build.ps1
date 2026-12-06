# L540: 작업 스케줄러에 'GateGuardAutoBuild' 등록 (창 없이 상주하며 20초마다 새 코드 확인 → 자동 빌드 → 구글 드라이브로 전달)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$pyw = Join-Path $repo '.venv\Scripts\pythonw.exe'
$script = Join-Path $repo 'tools\auto_build.py'
Write-Host ''
Write-Host '=== GateGuard 자동 빌드 설치 ===' -ForegroundColor Cyan
try {
    $action = New-ScheduledTaskAction -Execute $pyw -Argument ('"' + $script + '"') -WorkingDirectory $repo
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
    Register-ScheduledTask -TaskName 'GateGuardAutoBuild' -Action $action -Trigger $trigger -Settings $settings `
        -Description 'GateGuard: 새 코드가 있으면 자동 빌드 후 구글 드라이브/OneDrive 로 전달' -Force | Out-Null
} catch {
    Write-Host "등록 실패: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'install_auto_build.bat 을 마우스 오른쪽 클릭 → [관리자 권한으로 실행] 해 보세요.'
    exit 1
}
Write-Host '설치 완료: 20초마다 새 코드를 확인해 바로 빌드하고, 시작하자마자 Victus 에 "새 버전 준비 중"을 알립니다. (창은 뜨지 않습니다)' -ForegroundColor Green
Write-Host "기록 파일: $(Join-Path $repo 'auto_build.log')"
$dest = @()
foreach ($v in @($env:OneDrive)) { if ($v -and (Test-Path -LiteralPath $v)) { $dest += $v } }
foreach ($d in Get-PSDrive -PSProvider FileSystem) {
    foreach ($n in @('내 드라이브', 'My Drive')) {
        if ($d.Root -and (Test-Path -LiteralPath (Join-Path $d.Root $n))) { $dest += (Join-Path $d.Root $n) }
    }
}
foreach ($n in @('내 드라이브', 'My Drive')) {
    $p = Join-Path $env:USERPROFILE $n
    if (Test-Path -LiteralPath $p) { $dest += $p }
}
if ($dest.Count -gt 0) {
    Write-Host "빌드한 ZIP 은 여기로 보냅니다: $($dest -join ', ') \GateGuard_release" -ForegroundColor Green
} else {
    Write-Host '주의: 구글 드라이브/OneDrive 동기화 폴더를 찾지 못했습니다.' -ForegroundColor Yellow
    Write-Host '      데스크톱용 Google Drive 를 설치하고 Victus 와 같은 계정으로 로그인하세요.'
}
