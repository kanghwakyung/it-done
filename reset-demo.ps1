<#
잇던 데모 초기화.
  - <Target>\STATUS.md          <- 저장소의 STATUS.example.md
  - <Target>\results\merged.csv <- 저장소의 demo\merged.csv (model-C 합계가 일부러 틀린 원본)
  - 데모 중에 생기는 산출물(results\check.md)과 대시보드 폴더(.itdone)는 지운다.
그 밖의 파일은 지우지 않고, 남아 있는 파일 목록만 알려 준다.

사용법:
  powershell -ExecutionPolicy Bypass -File .\reset-demo.ps1
  powershell -ExecutionPolicy Bypass -File .\reset-demo.ps1 -Target D:\다른\데모폴더
#>
param(
    [string]$Target = (Join-Path $env:USERPROFILE "itdone-test")
)

$ErrorActionPreference = "Stop"
$repo = $PSScriptRoot
$srcStatus = Join-Path $repo "STATUS.example.md"
$srcCsv = Join-Path $repo "demo\merged.csv"

foreach ($f in @($srcStatus, $srcCsv)) {
    if (-not (Test-Path -LiteralPath $f -PathType Leaf)) {
        Write-Error "원본 파일이 없습니다: $f"
    }
}

# 다른 세션이 STATUS.md를 고치는 중이면 멈춘다 (잇던 스크립트가 쓰는 잠금 파일)
$lock = Join-Path $Target "STATUS.md.lock"
if (Test-Path -LiteralPath $lock) {
    $age = (Get-Date) - (Get-Item -LiteralPath $lock).LastWriteTime
    if ($age.TotalSeconds -lt 30) {
        Write-Error "다른 세션이 STATUS.md를 고치는 중입니다. 잠시 후 다시 실행하세요. ($lock)"
    }
    Remove-Item -LiteralPath $lock -Force   # 비정상 종료로 남은 오래된 잠금
}
$tmp = Join-Path $Target "STATUS.md.tmp"
if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }

New-Item -ItemType Directory -Force -Path (Join-Path $Target "results") | Out-Null
Copy-Item -LiteralPath $srcStatus -Destination (Join-Path $Target "STATUS.md") -Force
Copy-Item -LiteralPath $srcCsv -Destination (Join-Path $Target "results\merged.csv") -Force

# 데모 중에 생기는 산출물 (검산 결과)
$demoOutputs = @("results\check.md")
$removed = @()
foreach ($rel in $demoOutputs) {
    $p = Join-Path $Target $rel
    if (Test-Path -LiteralPath $p -PathType Leaf) {
        Remove-Item -LiteralPath $p -Force
        $removed += $rel
    }
}
# 대시보드 폴더 (itdone.py가 STATUS.md 옆에 만드는 .itdone\dashboard.html)
$dash = Join-Path $Target ".itdone"
if (Test-Path -LiteralPath $dash -PathType Container) {
    Remove-Item -LiteralPath $dash -Recurse -Force
    $removed += ".itdone\"
}

Write-Host "데모를 초기화했습니다: $Target"
Write-Host "  STATUS.md          <- STATUS.example.md"
Write-Host "  results\merged.csv <- demo\merged.csv"
foreach ($rel in $removed) { Write-Host "  $rel 삭제" }

$others = Get-ChildItem -LiteralPath $Target -Recurse -File |
    Where-Object { $_.FullName -ne (Join-Path $Target "STATUS.md") -and
                   $_.FullName -ne (Join-Path $Target "results\merged.csv") }
if ($others) {
    Write-Host ""
    Write-Host "그 밖에 남아 있는 파일 (지우지 않음):"
    $others | ForEach-Object { Write-Host ("  " + $_.FullName.Substring($Target.Length).TrimStart('\')) }
}
