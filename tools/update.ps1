# GateGuard 업데이트 (Victus)
# 구글 드라이브/OneDrive 의 GateGuard_release, USB, 다운로드, 바탕화면, 카카오톡 받은 파일, 이 폴더에서
# 가장 최근 GateGuard.zip 을 찾아 이 폴더에 덮어쓰고 다시 실행한다.
# config.json(ROI·설정·학습값), learn, records, logs 는 건드리지 않는다.
$ErrorActionPreference = 'Stop'
$app = Split-Path -Parent $MyInvocation.MyCommand.Path
Write-Host ''
Write-Host '=== GateGuard 업데이트 ===' -ForegroundColor Cyan

function Get-SyncFolders {
    # 두 PC 에 같은 계정으로 켜 둔 클라우드 동기화 폴더(OneDrive, 구글 드라이브)의 GateGuard_release 폴더
    $list = @()
    foreach ($v in @($env:OneDrive, $env:OneDriveConsumer, $env:OneDriveCommercial)) {
        if ($v -and (Test-Path -LiteralPath $v)) { $list += (Join-Path $v 'GateGuard_release') }
    }
    foreach ($d in Get-PSDrive -PSProvider FileSystem) {
        if (-not $d.Root) { continue }
        foreach ($name in @('내 드라이브', 'My Drive')) {
            $p = Join-Path $d.Root $name
            if (Test-Path -LiteralPath $p) { $list += (Join-Path $p 'GateGuard_release') }
        }
    }
    foreach ($name in @('내 드라이브', 'My Drive', 'Google Drive', 'Google Drive\내 드라이브', 'Google Drive\My Drive')) {
        $p = Join-Path $env:USERPROFILE $name
        if (Test-Path -LiteralPath $p) { $list += (Join-Path $p 'GateGuard_release') }
    }
    return @($list | Select-Object -Unique)
}

function Get-Version($dir) {
    $f = Join-Path $dir 'VERSION.txt'
    if (Test-Path -LiteralPath $f) { return (Get-Content -LiteralPath $f -Raw -Encoding UTF8).Trim() }
    return '(정보 없음)'
}

$docs = [Environment]::GetFolderPath('MyDocuments')
$places = @($app, (Join-Path $env:USERPROFILE 'Downloads'), [Environment]::GetFolderPath('Desktop'),
            (Join-Path $docs '카카오톡 받은 파일'), (Join-Path $env:USERPROFILE 'Downloads\KakaoTalk'))
$places += Get-SyncFolders
foreach ($d in Get-PSDrive -PSProvider FileSystem) { if ($d.Root) { $places += $d.Root } }
$srcFile = Join-Path $app 'update_source.txt'
if (Test-Path -LiteralPath $srcFile) {
    $places += (Get-Content -LiteralPath $srcFile -Encoding UTF8 | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
}
$cands = @()
foreach ($p in $places) {
    if (-not $p) { continue }
    try {
        $cands += @(Get-ChildItem -LiteralPath $p -Filter 'GateGuard*.zip' -File -ErrorAction SilentlyContinue)
    } catch { }
}
if ($cands.Count -eq 0) {
    Write-Host 'GateGuard.zip 을 찾지 못했습니다.' -ForegroundColor Yellow
    Write-Host '카카오톡·메일로 받은 GateGuard.zip 을 [다운로드] 또는 [바탕화면]에 저장했는지 확인하세요.'
    Write-Host '(구글 드라이브/OneDrive 를 쓰면 GateGuard_release 폴더, USB 도 자동으로 찾습니다)'
    exit 1
}
$zip = $cands | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Write-Host "찾은 파일 : $($zip.FullName)"
Write-Host "만든 시각 : $($zip.LastWriteTime)"
Write-Host "현재 버전 : $(Get-Version $app)"

$tmp = Join-Path $env:TEMP ('gg_update_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
Write-Host '압축 푸는 중...'
Expand-Archive -LiteralPath $zip.FullName -DestinationPath $tmp -Force
$new = Join-Path $tmp 'GateGuard'
if (-not (Test-Path -LiteralPath (Join-Path $new 'GateGuard.exe'))) { $new = $tmp }
if (-not (Test-Path -LiteralPath (Join-Path $new 'GateGuard.exe'))) {
    Write-Host 'ZIP 안에 GateGuard.exe 가 없습니다.' -ForegroundColor Red
    exit 1
}
Write-Host "새 버전   : $(Get-Version $new)"

$running = Get-Process -Name 'GateGuard' -ErrorAction SilentlyContinue
if ($running) {
    Write-Host 'GateGuard 를 종료합니다...'
    $running | Stop-Process -Force
    Start-Sleep -Seconds 2
}

Write-Host '새 파일로 바꾸는 중... (설정·학습·녹화·로그는 그대로 둠)'
robocopy $new $app /E /R:3 /W:1 /XF config.json update.bat /XD learn records logs demo /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) {
    Write-Host "파일 복사 실패 (robocopy 코드 $LASTEXITCODE). GateGuard 가 완전히 꺼졌는지 확인 후 다시 실행하세요." -ForegroundColor Red
    exit 1
}
Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "업데이트 완료 → $(Get-Version $app)" -ForegroundColor Green
Start-Process -FilePath (Join-Path $app 'GateGuard.exe') -WorkingDirectory $app
Start-Sleep -Seconds 2
exit 0
