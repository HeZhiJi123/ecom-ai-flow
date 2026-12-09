<#
.SYNOPSIS
  跨境电商 AI 工作台（Ecom-AI-Flow）单进程极速启停管理脚本
.EXAMPLE
  .\scripts\start_all.ps1 start
  .\scripts\start_all.ps1 restart
  .\scripts\start_all.ps1 stop
  .\scripts\start_all.ps1 status
  .\scripts\start_all.ps1 start -Auto
  .\scripts\start_all.ps1 start -WithLangflow
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "restart", "status")]
    [string]$Action = "start",

    [string]$EnvName = "ecom-flow",
    [switch]$OnlyDashboard,
    [switch]$WithLangflow,
    [switch]$Auto,
    [string]$PipIndexUrl = ""
)

$EnableLangflow = [bool]($WithLangflow -and (-not $OnlyDashboard))

$ErrorActionPreference = "Stop"

# 1. 自动切换到项目根目录（无论从哪个目录调用脚本，均准确回到项目根路径）
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$StorageDir = Join-Path $ProjectRoot "storage"
$MediaDir   = Join-Path $StorageDir "media"
$LogsDir    = Join-Path $ProjectRoot "logs"
$PidFile    = Join-Path $StorageDir "pids.json"
$EnvFile    = Join-Path $ProjectRoot ".env"
$EnvExample = Join-Path $ProjectRoot ".env.example"

$DashboardPort = 8501
$LangflowPort  = 7860

function Write-Step([string]$Msg) { Write-Host "`n==> $Msg" -ForegroundColor Cyan }
function Write-Ok([string]$Msg)   { Write-Host "  [OK] $Msg" -ForegroundColor Green }
function Write-Warn([string]$Msg) { Write-Host "  [提示] $Msg" -ForegroundColor Yellow }
function Write-Err([string]$Msg)  { Write-Host "  [错误] $Msg" -ForegroundColor Red }

# ------------------------------------------------------------------
# 工具函数：端口检测、环境变量加载、目录初始化
# ------------------------------------------------------------------
function Get-ListeningPid([int]$Port) {
    try {
        $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($conn) { return [int]$conn.OwningProcess }
    } catch {}
    return $null
}

function Load-DotEnv {
    # 清理当前 Shell 会话中可能残留的旧版业务环境变量，防止子进程继承过期配置
    $staleVars = @(
        "MOCK_MODE", "ENABLE_VIDEO_GEN",
        "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
        "IMAGE_API_KEY", "IMAGE_BASE_URL", "IMAGE_MODEL",
        "VIDEO_API_KEY", "VIDEO_BASE_URL", "VIDEO_MODEL", "VIDEO_SIZE", "VIDEO_RATIO",
        "SHOPIFY_SHOP_DOMAIN", "SHOPIFY_ACCESS_TOKEN", "SHOPIFY_API_VERSION"
    )
    foreach ($sv in $staleVars) {
        [Environment]::SetEnvironmentVariable($sv, $null, "Process")
    }

    if (-not (Test-Path $EnvFile)) {
        if (Test-Path $EnvExample) {
            Copy-Item $EnvExample $EnvFile
            Write-Warn "未检测到 .env，已自动从 .env.example 生成，后续可按需填写密钥。"
        } else {
            return
        }
    }
    # 仅将脚本和 Langflow 所需的系统级变量注入进程环境；
    # 业务侧 MOCK_MODE / LLM_* / IMAGE_* / VIDEO_* / SHOPIFY_* 由 Python 每次热读 .env
    Get-Content $EnvFile -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $idx = $line.IndexOf("=")
            $k = $line.Substring(0, $idx).Trim()
            $v = $line.Substring($idx + 1).Trim().Trim('"').Trim("'")
            if ($k -like "LANGFLOW_*" -or $k -eq "OPS_DASHBOARD_PORT") {
                if (-not [Environment]::GetEnvironmentVariable($k, "Process")) {
                    [Environment]::SetEnvironmentVariable($k, $v, "Process")
                }
            }
        }
    }
    if ($env:OPS_DASHBOARD_PORT) { $script:DashboardPort = [int]$env:OPS_DASHBOARD_PORT }
    if ($env:LANGFLOW_PORT)      { $script:LangflowPort  = [int]$env:LANGFLOW_PORT }
}

function Ensure-Directories {
    foreach ($dir in @($StorageDir, $MediaDir, $LogsDir)) {
        if (-not (Test-Path $dir)) {
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            Write-Ok "已创建目录：$dir"
        }
    }
}

# ------------------------------------------------------------------
# 步骤 1：检查 Conda 并列出/选择虚拟环境
# ------------------------------------------------------------------
function Resolve-CondaExe {
    if ($env:CONDA_EXE -and (Test-Path $env:CONDA_EXE)) { return $env:CONDA_EXE }
    $cmd = Get-Command conda -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        "$env:USERPROFILE\miniconda3\Scripts\conda.exe",
        "$env:USERPROFILE\anaconda3\Scripts\conda.exe",
        "$env:ProgramData\miniconda3\Scripts\conda.exe"
    )
    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    return $null
}

function Select-CondaEnv {
    Write-Step "检查 Conda 与本机虚拟环境（项目目录：$ProjectRoot）"
    $condaExe = Resolve-CondaExe
    if (-not $condaExe) {
        Write-Err "未检测到 Conda，请先安装 Miniconda/Anaconda 或将其加入系统 PATH。"
        exit 1
    }
    $ver = (& $condaExe --version 2>&1 | Out-String).Trim()
    Write-Ok "Conda 正常：$ver"

    $envJson = (& $condaExe info --envs --json 2>&1 | Out-String) | ConvertFrom-Json
    $rootPrefix = if ($envJson.root_prefix) { [string]$envJson.root_prefix } else { "" }
    $envList = @()
    foreach ($p in $envJson.envs) {
        $name = Split-Path -Leaf $p
        if ($rootPrefix -and ($p.TrimEnd('\') -ieq $rootPrefix.TrimEnd('\'))) {
            $name = "base"
        }
        $envList += [PSCustomObject]@{ Name = $name; Path = $p }
    }

    Write-Host "  当前本机 Conda 虚拟环境列表：" -ForegroundColor White
    $defaultIdx = -1
    for ($i = 0; $i -lt $envList.Count; $i++) {
        $mark = ""
        if ($envList[$i].Name -eq $EnvName) {
            $defaultIdx = $i
            $mark = "  <-- 推荐默认"
        }
        Write-Host ("    [{0}] {1} ({2}){3}" -f ($i + 1), $envList[$i].Name, $envList[$i].Path, $mark)
    }

    $chosen = $null
    if ($Auto) {
        if ($defaultIdx -ge 0) {
            $chosen = $envList[$defaultIdx]
            Write-Ok "自动模式已选用虚拟环境：$($chosen.Name)"
        }
    } else {
        $promptTip = if ($defaultIdx -ge 0) {
            "请选择环境序号或输入新环境名（直接回车默认 [$($defaultIdx + 1)] $EnvName）"
        } else {
            "请选择环境序号，或直接回车自动创建 [$EnvName] (Python 3.12)"
        }
        $inputVal = (Read-Host "  $promptTip").Trim()
        if (-not $inputVal) {
            if ($defaultIdx -ge 0) { $chosen = $envList[$defaultIdx] }
        } elseif ($inputVal -match '^\d+$') {
            $idx = [int]$inputVal - 1
            if ($idx -ge 0 -and $idx -lt $envList.Count) {
                $chosen = $envList[$idx]
            } else {
                Write-Err "序号超出范围。"
                exit 1
            }
        } else {
            $matched = $envList | Where-Object { $_.Name -eq $inputVal } | Select-Object -First 1
            if ($matched) { $chosen = $matched } else { $EnvName = $inputVal }
        }
    }

    # 若目标环境尚不存在，则自动创建 Python 3.12 虚拟环境
    if (-not $chosen) {
        Write-Warn "未找到虚拟环境 [$EnvName]，正在自动创建 (Python 3.12)..."
        & $condaExe create -n $EnvName python=3.12 -y
        if ($LASTEXITCODE -ne 0) {
            Write-Err "创建虚拟环境失败。"
            exit 1
        }
        $envJson2 = (& $condaExe info --envs --json 2>&1 | Out-String) | ConvertFrom-Json
        $newPath = $envJson2.envs | Where-Object { (Split-Path -Leaf $_) -eq $EnvName } | Select-Object -First 1
        $chosen = [PSCustomObject]@{ Name = $EnvName; Path = $newPath }
        Write-Ok "虚拟环境创建完成：$($chosen.Name)"
    }

    $pyExe = Join-Path $chosen.Path "python.exe"
    if (-not (Test-Path $pyExe)) {
        Write-Err "所选环境缺少 python.exe：$pyExe"
        exit 1
    }
    Write-Ok "已选中环境：$($chosen.Name) ($pyExe)"
    return [PSCustomObject]@{ Name = $chosen.Name; Path = $chosen.Path; Python = $pyExe }
}

# ------------------------------------------------------------------
# 步骤 2：检查运行所需组件与中间件依赖（有则跳过，无则自动安装）
# ------------------------------------------------------------------
function Ensure-Dependencies($EnvInfo) {
    Write-Step "检查环境依赖与运行组件"
    Ensure-Directories
    Load-DotEnv

    # 仅检测必需模块是否已安装；实际版本边界统一以项目根 requirements.txt 为单一真相源
    $requiredMods = @("fastapi", "uvicorn", "pydantic", "httpx", "bs4", "openai", "PIL")
    if ($EnableLangflow) {
        $requiredMods += "langflow"
    }

    $hasMissing = $false
    foreach ($mod in $requiredMods) {
        & $EnvInfo.Python -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('$mod') else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) {
            Write-Ok "组件已就绪：$mod"
        } else {
            Write-Warn "缺少组件：$mod"
            $hasMissing = $true
        }
    }

    if ($hasMissing) {
        $reqFile = Join-Path $ProjectRoot "requirements.txt"
        if (-not (Test-Path $reqFile)) {
            Write-Err "缺少 requirements.txt，无法自动补齐依赖。"
            exit 1
        }
        $pipArgs = @("-m", "pip", "install")
        if ($PipIndexUrl) {
            $pipArgs += @("-i", $PipIndexUrl)
        }
        if (-not $EnableLangflow) {
            $pkgs = Get-Content $reqFile -Encoding UTF8 | ForEach-Object { $_.Trim() } | Where-Object {
                $_ -and -not $_.StartsWith("#") -and $_ -notmatch '^langflow\b'
            }
            $pipArgs += $pkgs
            Write-Warn "正在按 requirements.txt 补齐轻量核心依赖..."
        } else {
            $pipArgs += @("-r", $reqFile)
            Write-Warn "正在按 requirements.txt 补齐含 Langflow 全量依赖..."
        }
        & $EnvInfo.Python @pipArgs
        if ($LASTEXITCODE -ne 0) {
            Write-Err "依赖安装失败，请检查网络连接（或通过 -PipIndexUrl 指定镜像源）后重试。"
            exit 1
        }
        Write-Ok "缺失组件全部安装完成。"
    } else {
        Write-Ok "所有必需组件均已存在，跳过安装。"
    }

    # 检查 Langflow 管理员密码（仅在显式传入 -WithLangflow 时检查）
    if ($EnableLangflow) {
        if (-not $env:LANGFLOW_SUPERUSER) { $env:LANGFLOW_SUPERUSER = "admin" }
        if (-not $env:LANGFLOW_SUPERUSER_PASSWORD -or $env:LANGFLOW_SUPERUSER_PASSWORD -eq "your_langflow_admin_password") {
            if ($Auto) {
                Write-Err "Auto 模式下需先在 .env 中设置 LANGFLOW_SUPERUSER_PASSWORD。"
                exit 1
            }
            $secPwd = Read-Host "  请输入 Langflow 本地登录密码（用于 7860 端口登录，不能为 langflow）" -AsSecureString
            $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secPwd)
            $env:LANGFLOW_SUPERUSER_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        }
    }
}

# ------------------------------------------------------------------
# 动作：stop / status / start / restart
# ------------------------------------------------------------------
function Wait-PortReady([int]$Port, [int]$TimeoutSec) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Get-ListeningPid $Port) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Stop-TargetProcess([int]$TargetPid, [string]$Label) {
    $proc = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
    if (-not $proc) { return $true }
    try {
        Stop-Process -Id $TargetPid -Force -ErrorAction Stop
        $null = $proc.WaitForExit(5000)
        if (-not (Get-Process -Id $TargetPid -ErrorAction SilentlyContinue)) {
            Write-Ok "已停止 $Label (PID: $TargetPid)"
            return $true
        }
        Write-Err "停止 $Label 超时 (PID: $TargetPid)，请手动关闭该进程。"
        return $false
    } catch {
        Write-Err "无法停止 $Label (PID: $TargetPid)：权限不足或被占用。若该进程在管理员终端启动，请切到管理员 PowerShell 执行 stop/restart。"
        return $false
    }
}

function Stop-Services {
    Write-Step "停止服务"
    Load-DotEnv
    $stoppedAny = $false
    $allOk = $true

    $pids = @{}
    if (Test-Path $PidFile) {
        try {
            $raw = Get-Content $PidFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($raw.dashboard) { $pids["dashboard"] = [int]$raw.dashboard }
            if ($raw.langflow)  { $pids["langflow"]  = [int]$raw.langflow }
        } catch {}
    }

    $hadLangflowPid = $pids.ContainsKey("langflow")
    $targets = @("dashboard")
    if ($EnableLangflow -or $hadLangflowPid) { $targets += "langflow" }

    foreach ($t in $targets) {
        if ($pids.ContainsKey($t)) {
            $hadProc = [bool](Get-Process -Id $pids[$t] -ErrorAction SilentlyContinue)
            if (Stop-TargetProcess -TargetPid $pids[$t] -Label $t) {
                if ($hadProc) { $stoppedAny = $true }
                $pids.Remove($t)
            } else {
                $allOk = $false
            }
        }
    }

    # 兜底清理监听对应端口的残留进程
    $portsToClean = @(
        @{ Name = "运营工作台与独立站"; Port = $DashboardPort }
    )
    if ($EnableLangflow -or $hadLangflowPid) {
        $portsToClean += @{ Name = "Langflow 画布"; Port = $LangflowPort }
    }

    foreach ($item in $portsToClean) {
        $lpid = Get-ListeningPid $item.Port
        if ($lpid) {
            if (Stop-TargetProcess -TargetPid $lpid -Label "$($item.Name) 端口 $($item.Port)") {
                $stoppedAny = $true
            } else {
                $allOk = $false
            }
        }
    }

    if ($pids.Count -gt 0) {
        $pids | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8
    } elseif (Test-Path $PidFile) {
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }

    if (-not $allOk) {
        exit 1
    }
    if (-not $stoppedAny) {
        Write-Warn "当前没有正在运行的目标服务。"
    } else {
        Start-Sleep -Seconds 1
    }
}

function Show-Status {
    Write-Step "服务运行状态（目录：$ProjectRoot）"
    Load-DotEnv
    $dPid = Get-ListeningPid $DashboardPort
    $lPid = Get-ListeningPid $LangflowPort

    if ($dPid) {
        Write-Ok "运营工作台     ：运行中  http://127.0.0.1:$DashboardPort       (PID: $dPid)"
        Write-Ok "自研独立站     ：运行中  http://127.0.0.1:$DashboardPort/store (单进程承载)"
    } else {
        Write-Warn "运营工作台     ：未启动  (端口 $DashboardPort)"
    }
    if ($lPid -or $EnableLangflow) {
        if ($lPid) {
            Write-Ok "Langflow 可选画布：运行中  http://127.0.0.1:$LangflowPort   (PID: $lPid)"
        } else {
            Write-Warn "Langflow 可选画布：未启动  (端口 $LangflowPort)"
        }
    }
}

function Start-Services {
    $envInfo = Select-CondaEnv
    Ensure-Dependencies $envInfo

    Write-Step "启动单进程全链路服务（原生异步 DAG 引擎已就绪）"
    $env:PYTHONPATH = $ProjectRoot
    $env:LANGFLOW_COMPONENTS_PATH = Join-Path $ProjectRoot "custom_components"

    $pidMap = @{}
    if (Test-Path $PidFile) {
        try {
            $raw = Get-Content $PidFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($raw.dashboard) { $pidMap["dashboard"] = [int]$raw.dashboard }
            if ($raw.langflow)  { $pidMap["langflow"]  = [int]$raw.langflow }
        } catch {}
    }

    # 仅在显式 -WithLangflow 时同步流程文件并拉起独立 7860 进程
    $FlowsDir = Join-Path $ProjectRoot "flows"
    $DefaultFlowFile = Join-Path $FlowsDir "ecom_full_pipeline.json"
    if ($EnableLangflow) {
        if (-not (Test-Path $DefaultFlowFile)) {
            Write-Warn "未检测到预置工作流，正在自动生成..."
            & $envInfo.Python (Join-Path $ProjectRoot "scripts\build_default_flow.py")
        }
        $env:LANGFLOW_LOAD_FLOWS_PATH = $FlowsDir
        $env:LANGFLOW_LOAD_FLOWS_OVERWRITE_ON_NAME_MATCH = "true"
    }

    # 启动核心单进程：运营工作台 + 原生 DAG + 自研独立站 + 经营沙盘 (8501)
    $existDash = Get-ListeningPid $DashboardPort
    if ($existDash) {
        Write-Warn "运营工作台已在运行 (PID: $existDash)，跳过重复启动。"
        $pidMap["dashboard"] = $existDash
    } else {
        $dashOut = Join-Path $LogsDir "dashboard.log"
        $dashErr = Join-Path $LogsDir "dashboard.err.log"
        $p1 = Start-Process -FilePath $envInfo.Python `
            -ArgumentList @("-m", "uvicorn", "ops_dashboard.app:app", "--host", "127.0.0.1", "--port", "$DashboardPort") `
            -WorkingDirectory $ProjectRoot `
            -WindowStyle Hidden `
            -RedirectStandardOutput $dashOut `
            -RedirectStandardError $dashErr `
            -PassThru
        $pidMap["dashboard"] = $p1.Id
        if (Wait-PortReady -Port $DashboardPort -TimeoutSec 20) {
            Write-Ok "运营工作台已启动：http://127.0.0.1:$DashboardPort (PID: $($p1.Id))"
            Write-Ok "自研独立站已就绪：http://127.0.0.1:$DashboardPort/store"
        } else {
            Write-Err "运营工作台启动超时，请查看日志：$dashErr"
        }
    }

    # 可选兼容：Langflow 画布 (7860)，默认不开启以节省约 600MB 内存与 30s 等待
    if ($EnableLangflow) {
        $existLf = Get-ListeningPid $LangflowPort
        if ($existLf) {
            Write-Warn "Langflow 画布已在运行 (PID: $existLf)，跳过重复启动。"
            $pidMap["langflow"] = $existLf
        } else {
            $lfOut = Join-Path $LogsDir "langflow.log"
            $lfErr = Join-Path $LogsDir "langflow.err.log"
            $p2 = Start-Process -FilePath $envInfo.Python `
                -ArgumentList @("scripts\run_langflow.py", "run", "--host", "127.0.0.1", "--port", "$LangflowPort") `
                -WorkingDirectory $ProjectRoot `
                -WindowStyle Hidden `
                -RedirectStandardOutput $lfOut `
                -RedirectStandardError $lfErr `
                -PassThru
            $pidMap["langflow"] = $p2.Id
            Write-Warn "Langflow 正在后台加载组件（通常需 15～35 秒），等待端口 $LangflowPort 就绪..."
            if (Wait-PortReady -Port $LangflowPort -TimeoutSec 60) {
                Write-Ok "Langflow 画布已启动：http://127.0.0.1:$LangflowPort/flow/e0a1f001-0000-4000-8000-000000000001 (PID: $($p2.Id))"
            } else {
                Write-Warn "Langflow 仍在初始化中 (PID: $($p2.Id))，稍后可通过 .\scripts\start_all.ps1 status 或 logs\langflow.log 查看进度。"
            }
        }
    }

    $pidMap | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8
    Write-Host "`n常用命令：.\scripts\start_all.ps1 status | restart | stop" -ForegroundColor DarkGray
}

# ------------------------------------------------------------------
# 主入口分发
# ------------------------------------------------------------------
switch ($Action) {
    "start"   { Start-Services }
    "stop"    { Stop-Services }
    "restart" { Stop-Services; Start-Services }
    "status"  { Show-Status }
}
