param(
    [string]$Python = '3.10',
    [switch]$BackendOnly,
    [switch]$PlanOnly
)

# 只安装本项目锁定依赖，不附加别的环境，不修改全局Python/PATH或安装系统组件。
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$runtime = Join-Path $project $(if ($BackendOnly) { '.venv-backend' } else { '.venv-runtime' })
$previous = $env:UV_PROJECT_ENVIRONMENT
try {
    $env:UV_PROJECT_ENVIRONMENT = $runtime
    $arguments = @('sync', '--project', $project, '--frozen', '--no-python-downloads', '--python', $Python,
                   '--cache-dir', (Join-Path $project '.uv-cache'))
    if ($BackendOnly) { $arguments += @('--extra', 'test') } else { $arguments += '--all-extras' }
    if ($PlanOnly) { $arguments += '--dry-run' }
    & uv @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Independent V2 dependency installation failed; inspect approved package/cache availability' }
    Write-Output "V2 environment: $runtime"
} finally { $env:UV_PROJECT_ENVIRONMENT = $previous }
