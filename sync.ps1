# 晨報同步：雲端沒有今天的晨報就補跑 workflow，再同步到 D:\晨報
$ErrorActionPreference = 'Continue'
$repo = 'marspaul/morning-digest'
$remote = 'gdrive:晨報'
$local_dir = 'D:\晨報'
$log_file = Join-Path $PSScriptRoot 'logs\sync.log'
$gh = 'C:\Program Files\GitHub CLI\gh.exe'
$rclone = "$env:LOCALAPPDATA\Microsoft\WinGet\Links\rclone.exe"

New-Item -ItemType Directory -Force (Split-Path $log_file) | Out-Null
function Write-Log($msg) {
    Add-Content -Path $log_file -Encoding utf8 -Value "$(Get-Date -Format 'yyyy/MM/dd HH:mm:ss') [check] $msg"
}

$today = Get-Date -Format 'yyyyMMdd'
$found = & $rclone lsf $remote --files-only --max-depth 1 --include "digest-$today*.epub"

if ($found) {
    Write-Log "雲端已有今天的晨報：$($found -join ', ')"
} else {
    $running = & $gh run list -R $repo --workflow digest.yml --status in_progress -L 1 --json databaseId --jq '.[0].databaseId'
    if (-not $running) {
        $running = & $gh run list -R $repo --workflow digest.yml --status queued -L 1 --json databaseId --jq '.[0].databaseId'
    }
    if ($running) {
        Write-Log "雲端沒有今天的晨報，已有執行中的 run $running，等它跑完"
    } else {
        Write-Log '雲端沒有今天的晨報，補跑 workflow'
        & $gh workflow run digest.yml -R $repo
        Start-Sleep -Seconds 15
        $running = & $gh run list -R $repo --workflow digest.yml -L 1 --json databaseId --jq '.[0].databaseId'
    }
    if ($running) {
        & $gh run watch $running -R $repo --exit-status --interval 30 | Out-Null
        if ($LASTEXITCODE -eq 0) { Write-Log "run $running 成功" } else { Write-Log "run $running 失敗（exit $LASTEXITCODE），照樣同步現有檔案" }
    } else {
        Write-Log '找不到 run，照樣同步現有檔案'
    }
}

& $rclone sync $remote $local_dir --exclude '.state/**' --log-file $log_file --log-level INFO
Write-Log "rclone sync 結束（exit $LASTEXITCODE）"
exit $LASTEXITCODE
