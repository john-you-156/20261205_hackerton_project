# L540: dist\GateGuard.zip 을 USB(이동식 드라이브)로 복사한다.
# USB 가 없으면 드라이브 문자를 물어본다. release_target.txt 에 폴더 경로를 적어 두면 거기에도 복사한다.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$zip = Join-Path $repo 'dist\GateGuard.zip'
if (-not (Test-Path -LiteralPath $zip)) {
    Write-Host "dist\GateGuard.zip 이 없습니다. 빌드가 끝났는지 확인하세요." -ForegroundColor Red
    exit 1
}
$targets = @()
$usb = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=2' -ErrorAction SilentlyContinue | ForEach-Object { $_.DeviceID + '\' })
$targets += $usb
$extra = Join-Path $repo 'release_target.txt'
if (Test-Path -LiteralPath $extra) {
    $targets += (Get-Content -LiteralPath $extra -Encoding UTF8 | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
}
if ($targets.Count -eq 0) {
    Write-Host 'USB 를 찾지 못했습니다. (외장 SSD 는 USB 로 안 잡힐 수 있음)' -ForegroundColor Yellow
    $letter = Read-Host '복사할 드라이브 문자를 입력하세요 (예: E). 그냥 Enter 를 누르면 건너뜀'
    if ($letter) { $targets += ($letter.Trim().TrimEnd(':', '\') + ':\') }
}
$ok = 0
foreach ($t in $targets) {
    try {
        Copy-Item -LiteralPath $zip -Destination (Join-Path $t 'GateGuard.zip') -Force
        Write-Host "복사 완료: $(Join-Path $t 'GateGuard.zip')" -ForegroundColor Green
        $ok++
    } catch {
        Write-Host "복사 실패: $t ($($_.Exception.Message))" -ForegroundColor Yellow
    }
}
if ($ok -eq 0) {
    Write-Host "직접 옮겨 주세요: $zip"
    Start-Process explorer.exe "/select,`"$zip`""
}
