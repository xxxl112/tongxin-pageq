# 同心共育页面取数（pageq）Windows 一键安装
# 用法（PowerShell 里粘这一行）：
#   irm https://cdn.jsdelivr.net/gh/xxxl112/tongxin-pageq@main/install-windows.ps1 -OutFile "$env:TEMP\ip.ps1"; powershell -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\ip.ps1"
# 注意：不要用 irm ... | iex（中文 + BOM 会被当成命令报错）
#
# 做的事：装 Python 依赖(playwright+chromium) → 放好程序 → 生成 pageq 命令 →
#        注册每天 08:30 + 开机自动更新（建不了计划任务就退成开机自启）。不需要 git。

$ErrorActionPreference = 'Stop'
$Repo    = 'https://github.com/xxxl112/tongxin-pageq'
# 按最新提交 sha 取文件：jsDelivr 的 @main 会缓存十几小时，容易装到旧版
$Sha = ''
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $rr = Invoke-WebRequest -Uri 'https://api.github.com/repos/xxxl112/tongxin-pageq/git/ref/heads/main' `
        -UseBasicParsing -TimeoutSec 20 -Headers @{ 'Accept' = 'application/vnd.github+json'; 'User-Agent' = 'pageq' }
  $Sha = ([regex]'"sha"\s*:\s*"([0-9a-f]{40})"').Match($rr.Content).Groups[1].Value
} catch { $Sha = '' }
if ($Sha) {
  $Raw = "https://cdn.jsdelivr.net/gh/xxxl112/tongxin-pageq@$Sha"
  $Zip = "https://codeload.github.com/xxxl112/tongxin-pageq/zip/$Sha"
} else {
  $Raw = 'https://cdn.jsdelivr.net/gh/xxxl112/tongxin-pageq@main'
  $Zip = 'https://codeload.github.com/xxxl112/tongxin-pageq/zip/refs/heads/main'
}
$Names   = @('pageq.py','routes.json','VERSION','README.md','CHANGELOG.md',
             'update-windows.ps1','install-windows.ps1')
$Inst    = Join-Path $env:USERPROFILE '.local\share\tongxin-pageq'
$Bin     = Join-Path $env:USERPROFILE '.local\bin'
$Task    = 'tongxin-pageq-autoupdate'

function Say($m) { Write-Host "== $m" }

# 1. Python
Say '检查 Python'
$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) { throw '没找到 python。请先装 Python 3.9+（https://www.python.org/downloads/ ，安装时勾选 Add to PATH）' }
$pyver = & python -c "import sys;print('%d.%d' % sys.version_info[:2])"
if ([version]$pyver -lt [version]'3.9') { throw "Python 版本太低（$pyver），需要 3.9+" }
Say "Python $pyver"

# 2. 目录
New-Item -ItemType Directory -Force -Path $Inst, $Bin | Out-Null

# 3. 虚拟环境 + playwright
$venvPy = Join-Path $Inst '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
  Say '创建独立运行环境（.venv）'
  & python -m venv (Join-Path $Inst '.venv')
}
Say '安装 / 检查 playwright'
& $venvPy -m pip install --quiet --upgrade pip
& $venvPy -m pip install --quiet --upgrade playwright
Say '安装 / 检查 chromium（首次约 150MB，慢一点）'
& $venvPy -m playwright install chromium

# 4. 取程序文件（优先整包 zip，不行就逐文件下；都不需要 git）
Say '下载程序文件'
$tmp = Join-Path $env:TEMP ('pageq-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$zipPath = Join-Path $tmp 'main.zip'
$got = $false
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  Invoke-WebRequest -Uri $Zip -OutFile $zipPath -UseBasicParsing -TimeoutSec 120
  Expand-Archive -Path $zipPath -DestinationPath $tmp -Force
  $src = Get-ChildItem $tmp -Directory | Where-Object { $_.Name -like 'tongxin-pageq-*' } | Select-Object -First 1
  if ($src) {
    foreach ($f in $Names) {
      $p = Join-Path $src.FullName $f
      if (Test-Path $p) { Copy-Item $p (Join-Path $Inst $f) -Force }
    }
    $got = $true
  }
} catch { }
if (-not $got) {
  Say '整包下载不通，逐文件下（jsDelivr）'
  foreach ($f in $Names) {
    Invoke-WebRequest -Uri "$Raw/$f" -OutFile (Join-Path $Inst $f) -UseBasicParsing -TimeoutSec 60
  }
}
if (-not (Test-Path (Join-Path $Inst 'pageq.py'))) { throw '程序文件没下下来，检查网络后重跑' }
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
$ver = if (Test-Path (Join-Path $Inst 'VERSION')) { (Get-Content (Join-Path $Inst 'VERSION') -Raw).Trim() } else { '?' }
Say "程序就位，版本 $ver"

# 5. pageq 命令
$cmd = Join-Path $Bin 'pageq.cmd'
@"
@echo off
"$Inst\.venv\Scripts\python.exe" "$Inst\pageq.py" %*
"@ | Set-Content -Path $cmd -Encoding ASCII
Say "生成命令：$cmd"

# 6. 加进 PATH（用户级，不动系统 PATH）
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not $userPath) { $userPath = '' }
if (($userPath -split ';') -notcontains $Bin) {
  $newPath = if ($userPath.TrimEnd(';')) { $userPath.TrimEnd(';') + ';' + $Bin } else { $Bin }
  [Environment]::SetEnvironmentVariable('Path', $newPath, 'User')
  Say '已把命令目录加进用户 PATH（重开一个终端才生效）'
}
$env:Path = "$env:Path;$Bin"

# 7. 自动更新：每天 08:30 + 开机登录时各查一次
Say '注册自动更新任务'
$upd = Join-Path $Inst 'update-windows.ps1'
$ps  = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$upd`""
$scheduled = $false
try {
  $action   = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$upd`""
  $tDaily   = New-ScheduledTaskTrigger -Daily -At 08:30
  $tLogon   = New-ScheduledTaskTrigger -AtLogOn
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
  Register-ScheduledTask -TaskName $Task -Action $action -Trigger @($tDaily, $tLogon) `
    -Settings $settings -Description '同心共育 pageq 自动更新（每天 8:30 + 开机）' -Force | Out-Null
  $scheduled = $true
} catch {
  Say "计划任务注册被系统拒绝（$($_.Exception.Message)），改用开机自启"
}
if (-not $scheduled) {
  # 退路：开机/登录时跑一次（放启动文件夹，不需要管理员权限）
  $startup = [Environment]::GetFolderPath('Startup')
  $lnk = Join-Path $startup 'tongxin-pageq-更新.cmd'
  @"
@echo off
"$ps"
"@ | Set-Content -Path $lnk -Encoding ASCII
  $scheduled = $false
  Say "已放进启动文件夹：$lnk（每次开机自动更新）"
}
if ($scheduled) {
  Say '自动更新已就位：计划任务每天 08:30 + 开机各查一次（关机/睡过头下次开机补跑）'
} else {
  Say '自动更新已就位：每次开机跑一次（这台机器不许建计划任务，所以没有每天 8:30 那一趟）'
}

Say '装好了。用法：'
Write-Host ''
Write-Host '  pageq --list                     # 看能取哪些应用'
Write-Host '  pageq --manual --app 值周管理      # 第一次：开浏览器扫码/输密码登录，之后自动记住'
Write-Host '  pageq --app 值周管理 考勤 宿舍管理  # 批量取数（截图 + 文字）'
Write-Host '  pageq --relogin --app 点评         # 换账号/换学校时强制重登'
Write-Host ''
Write-Host "  结果在 $Inst\shots   登录态在 $Inst\session.json（别外传）"
Write-Host "  更新日志 $Inst\update.log"