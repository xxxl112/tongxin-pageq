# 自动更新（由计划任务调用，也可以手动跑）
# 只更新程序文件，绝不碰 session.json（登录态）和 shots/（已取的图）
$ErrorActionPreference = 'Stop'
$Zip  = 'https://codeload.github.com/xxxl112/tongxin-pageq/zip/refs/heads/main'
$Inst = Join-Path $env:USERPROFILE '.local\share\tongxin-pageq'
$Log  = Join-Path $Inst 'update.log'

function Log($m) {
  $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m
  Add-Content -Path $Log -Value $line -Encoding UTF8
}

try {
  $tmp = Join-Path $env:TEMP ('pageq-upd-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
  New-Item -ItemType Directory -Force -Path $tmp | Out-Null
  $zipPath = Join-Path $tmp 'main.zip'
  try {
    Invoke-WebRequest -Uri $Zip -OutFile $zipPath -UseBasicParsing -TimeoutSec 120
  } catch {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $Zip -OutFile $zipPath -UseBasicParsing -TimeoutSec 120
  }
  Expand-Archive -Path $zipPath -DestinationPath $tmp -Force
  $src = Get-ChildItem $tmp -Directory | Where-Object { $_.Name -like 'tongxin-pageq-*' } | Select-Object -First 1
  if (-not $src) { throw '压缩包内容异常' }

  $newVer = (Get-Content (Join-Path $src.FullName 'VERSION') -Raw).Trim()
  $curVer = if (Test-Path (Join-Path $Inst 'VERSION')) { (Get-Content (Join-Path $Inst 'VERSION') -Raw).Trim() } else { '' }
  if ($newVer -eq $curVer) {
    Log "已是最新 $curVer，跳过"
  } else {
    foreach ($f in @('pageq.py','routes.json','VERSION','README.md','CHANGELOG.md',
                     'update-windows.ps1','install-windows.ps1')) {
      $p = Join-Path $src.FullName $f
      if (Test-Path $p) { Copy-Item $p (Join-Path $Inst $f) -Force }
    }
    Log "已更新 $curVer -> $newVer"
  }
  Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
} catch {
  Log ("更新失败：" + $_.Exception.Message)
}