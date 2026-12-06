# L540: 빌드한 dist\GateGuard.zip 을 Victus 로 옮길 곳에 복사한다.
#  1) 구글 드라이브 / OneDrive 동기화 폴더가 있으면 그 안 GateGuard_release 폴더 (USB 없이 자동 전달)
#  2) USB(이동식 드라이브)
#  3) release_target.txt 에 적어 둔 폴더
# 아무 곳도 없으면 ZIP 위치를 열어 주므로 카카오톡 '나와의 채팅' 등으로 보내면 된다.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$zip = Join-Path $repo 'dist\GateGuard.zip'
if (-not (Test-Path -LiteralPath $zip)) {
    Write-Host "dist\GateGuard.zip 이 없습니다. 빌드가 끝났는지 확인하세요." -ForegroundColor Red
    exit 1
}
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

$targets = @()
$targets += Get-SyncFolders
$targets += @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=2' -ErrorAction SilentlyContinue | ForEach-Object { $_.DeviceID + '\' })
$extra = Join-Path $repo 'release_target.txt'
if (Test-Path -LiteralPath $extra) {
    $targets += (Get-Content -LiteralPath $extra -Encoding UTF8 | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
}
$ok = 0
foreach ($t in $targets) {
    try {
        if (-not (Test-Path -LiteralPath $t)) { New-Item -ItemType Directory -Path $t -Force | Out-Null }
        Copy-Item -LiteralPath $zip -Destination (Join-Path $t 'GateGuard.zip') -Force
        Write-Host "복사 완료: $(Join-Path $t 'GateGuard.zip')" -ForegroundColor Green
        $ok++
    } catch {
        Write-Host "복사 실패: $t ($($_.Exception.Message))" -ForegroundColor Yellow
    }
}
if ($ok -eq 0) {
    Write-Host ''
    Write-Host 'USB·클라우드 폴더가 없어 자동으로 옮기지 못했습니다.' -ForegroundColor Yellow
    Write-Host '방금 열린 탐색기의 GateGuard.zip 을 카카오톡 [나와의 채팅]이나 메일로 Victus 에 보내세요.'
    Write-Host 'Victus 에서 받기만 하면 GateGuard 의 [업데이트] 버튼이 찾아서 설치합니다.'
    Start-Process explorer.exe "/select,`"$zip`""
} else {
    Write-Host ''
    Write-Host '클라우드 폴더에 복사했다면 동기화(1~2분) 후 Victus 에서 [업데이트] 버튼을 누르세요.'
}
