param(
    [string]$AiPython = '',
    [switch]$PlanOnly
)

# 只创建 V2 专用服务环境；AI 包留在原环境，只在运行时只读引用。
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$repository = Split-Path -Parent $project
if (-not $AiPython) { $AiPython = Join-Path $repository 'v1/.venv/Scripts/python.exe' }
$AiPython = (Resolve-Path -LiteralPath $AiPython).Path
$runtime = Join-Path $project '.venv-service'
$manifest = Join-Path $project '.local/service-runtime'
New-Item -ItemType Directory -Force -Path $manifest | Out-Null
$requirements = Join-Path $manifest 'backend-requirements.txt'

& uv --cache-dir (Join-Path $project '.uv-cache') export --project $project --locked --no-default-groups --no-emit-project --format requirements-txt --output-file $requirements | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Unable to export locked backend dependencies' }
if (Select-String -LiteralPath $requirements -Pattern '^(torch|torchvision|paddlepaddle|ultralytics|transformers|numpy|opencv-python|safetensors)==') {
    throw 'Backend-only export unexpectedly includes AI dependencies; installation stopped'
}
$info = & $AiPython -B -c 'import json,sys; print(json.dumps(dict(version=list(sys.version_info[:2]),prefix=sys.prefix)))'
if ($LASTEXITCODE -ne 0) { throw 'AI interpreter is unavailable' }
$info = $info | ConvertFrom-Json
if ($info.version[0] -ne 3 -or $info.version[1] -notin @(10,11)) { throw 'V2 requires Python 3.10 or 3.11' }
Write-Output "Runtime: $runtime"
Write-Output "Locked backend requirements: $requirements"
Write-Output "AI interpreter (read-only): $AiPython"
if ($PlanOnly) { return }

$marker = Join-Path $runtime 'eyeguide-runtime.json'
if ((Test-Path -LiteralPath $runtime) -and -not (Test-Path -LiteralPath $marker)) {
    throw 'Existing runtime directory is not owned by this helper; leave it untouched'
}
if (-not (Test-Path -LiteralPath $runtime)) {
    & uv venv --no-python-downloads --python $AiPython $runtime
    if ($LASTEXITCODE -ne 0) { throw 'Unable to create project runtime' }
    @{ ai_python=$AiPython; python_version=$info.version } | ConvertTo-Json | Set-Content -LiteralPath $marker -Encoding utf8
}
$python = Join-Path $runtime 'Scripts/python.exe'
$actual = & $python -B -c 'import json,sys; print(json.dumps(list(sys.version_info[:2])))'
$actualVersion = (($actual | ConvertFrom-Json) -join '.')
$expectedVersion = ($info.version -join '.')
if ($actualVersion -ne $expectedVersion) { throw 'Runtime and AI interpreter ABI differ' }
# 安装只作用于上述 V2 专用环境，不执行 vision/depth/blind-road extra，不触碰 V1。
& uv --cache-dir (Join-Path $project '.uv-cache') pip install --python $python --require-hashes -r $requirements
if ($LASTEXITCODE -ne 0) { throw 'Backend dependency installation failed' }
Write-Output "Ready: $python"
