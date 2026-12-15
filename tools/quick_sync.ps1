param(
    [string]$Mode = "",
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repoRoot

function Invoke-Botc {
    param([string[]]$CommandArgs)
    & (Join-Path $repoRoot "tools\botc.cmd") @CommandArgs
    if ($LASTEXITCODE -ne 0) {
        throw "botc 命令失败（退出码 $LASTEXITCODE）"
    }
}

function Remove-StaleTestMaps {
    param([string]$Directory, [string]$Prefix)
    $today = Get-Date -Format "yyyyMMdd"
    $pattern = "^$([Regex]::Escape($Prefix))_(\d{8})-\d{6}\.SC2Map$"
    Get-ChildItem -LiteralPath $Directory -File |
        Where-Object { $_.Name -match $pattern -and $Matches[1] -lt $today } |
        ForEach-Object {
            try {
                [IO.File]::Delete($_.FullName)
                Write-Host "已清理旧测试地图：$($_.Name)" -ForegroundColor DarkGray
            }
            catch {
                Write-Host "旧测试地图正被占用，暂未清理：$($_.Name)" -ForegroundColor Yellow
            }
        }
}

try {
    $output = $null
    Write-Host "== BOTC 一键同步与构建 ==" -ForegroundColor Cyan
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw "找不到 Git。请先安装 Git。"
    }

    $dirty = @(git status --porcelain)
    if ($dirty.Count -gt 0) {
        Write-Host "检测到未提交的本地修改，为避免覆盖已停止：" -ForegroundColor Yellow
        $dirty | ForEach-Object { Write-Host "  $_" }
        throw "请先提交或处理本地修改，再运行一键同步。"
    }

    Write-Host "[1/5] 切换并更新 main..."
    git switch main
    if ($LASTEXITCODE -ne 0) { throw "切换 main 失败" }
    git pull --ff-only origin main
    if ($LASTEXITCODE -ne 0) { throw "同步 GitHub 失败" }
    git lfs pull
    if ($LASTEXITCODE -ne 0) { throw "拉取 Git LFS 资源失败" }

    Write-Host "[2/5] 检查构建环境..."
    Invoke-Botc @("doctor")
    Invoke-Botc @("check", "scripts\BOTC.galaxy")

    Write-Host "[3/5] 运行自动测试..."
    Invoke-Botc @("selftest")

    $scriptPath = "scripts\BOTC.galaxy"
    $prefix = "BOTC_sync"
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $documents = [Environment]::GetFolderPath("MyDocuments")
    $outputDir = if ($env:BOTC_SYNC_OUTPUT_DIR) {
        $env:BOTC_SYNC_OUTPUT_DIR
    }
    else {
        Join-Path $documents "StarCraft II\Maps\Test"
    }
    New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
    $output = Join-Path $outputDir "$prefix`_$stamp.SC2Map"

    Remove-StaleTestMaps -Directory $outputDir -Prefix $prefix
    $driveName = [IO.Path]::GetPathRoot($outputDir).Substring(0, 1)
    $drive = Get-PSDrive -Name $driveName
    $minimumFreeBytes = 250MB
    if ($drive.Free -lt $minimumFreeBytes) {
        throw "输出磁盘 $driveName`: 可用空间不足 250 MB，请先清理旧测试地图。"
    }

    Write-Host "[4/5] 构建地图..."
    Invoke-Botc @(
        "build",
        "--script", $scriptPath,
        "--out", $output,
        "--split-script"
    )
    Invoke-Botc @("inspect", $output)

    Write-Host "[5/5] 完成" -ForegroundColor Green
    Write-Host "测试地图：$output" -ForegroundColor Green
    if (-not $NoPause) {
        Start-Process -FilePath "explorer.exe" -ArgumentList "/select,`"$output`""
    }
}
catch {
    Write-Host ""
    Write-Host "失败：$($_.Exception.Message)" -ForegroundColor Red
    if ($output) {
        foreach ($failedOutput in @($output, "$output.tmp")) {
            try {
                [IO.File]::Delete($failedOutput)
                if (Test-Path -LiteralPath $failedOutput) {
                    Write-Host "已清理失败产物：$failedOutput" -ForegroundColor DarkGray
                }
            }
            catch {
                Write-Host "失败产物正被占用，未清理：$failedOutput" -ForegroundColor Yellow
            }
        }
    }
    exit 1
}
finally {
    if (-not $NoPause) {
        Write-Host ""
        Read-Host "按 Enter 关闭窗口"
    }
}
