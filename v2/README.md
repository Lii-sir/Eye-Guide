# EyeGuide V2

V2 是独立 Python 项目与 Android 客户端。安装、推理、启动、测试和构建均不读取 V1 的 Python 环境或应用代码；模型通过本项目的资产入口配置。

现有功能包括 OIDC Code+PKCE 登录、设备归属、HTTPS/WSS 辅助会话、真实三模型融合、中文语音、手动步行导航、数据库迁移、诊断与备份恢复。识别结果只作辅助，不能承诺可通行。手机采集到声音的实际时延及真实紧急语音抢占仍待专项验收。

## 安装独立环境

需要已安装的 Python 3.10/3.11 和 uv；不修改系统 Python、PATH 或驱动。以下从 `v2/` 执行：

```powershell
# 完整后端+AI依赖，使用本目录的锁文件
.\scripts\prepare_service_runtime.ps1 -Python 3.10
# 仅后端/测试可加 -BackendOnly，环境名为.venv-backend，不影响AI环境
```

等价的跨平台方式：指定 `UV_PROJECT_ENVIRONMENT=.venv-runtime`，运行 `uv sync --all-extras --frozen --python 3.10`。所有包安装进独立环境，不附加其他项目的site-packages。仅运行Fake时可用 `uv sync --extra test`。

默认CUDA依赖使用已锁定的PyTorch/cu118索引；GPU须有兼容的现有驱动，工具不自动安装驱动。CPU运行可显式选设备cpu。`pyproject.toml`声明可选组，`uv.lock`固定本次版本；不要借用旧解释器来绕过缺依赖。

## 模型与第三方资源

默认私有布局：

```text
.local/assets/
  assets.json                         # 权重/样本大小、SHA256及第三方来源版本
  models/obstacles/yolo26n.pt
  models/blind-road/model.pdparams
  models/blind-road/inference.yml
  models/depth-anything-v2/{config.json,preprocessor_config.json,model.safetensors}
  vendor/PaddleSeg/{LICENSE,paddleseg/}
  samples/{obstacle.jpg,blind-road.jpg} # 可选、明确批准的回放输入
```

可用 `EYEGUIDE_ASSET_DIR`指定其他批准的资产根；相对值按V2项目目录解析。生产也可逐项显式配置模型路径，见 [生产配置](deploy/production.env.example)。不会自动下载模型、寻找历史目录或复制大权重。

已有合法本地模型可一次登记，以下参数必须替换为明确的现有路径：

```powershell
.\.venv-runtime\Scripts\python.exe -B scripts/register_model_assets.py --obstacles <YOLO权重> --blind-weights <盲道权重> --blind-config <配套完整YAML> --depth-dir <深度模型目录> --paddleseg-root <批准的PaddleSeg源码目录>
```

工具在同一磁盘创建权重硬链接，不移动/改写源文件；不支持硬链接时明确失败，不悄悄复制。推理配置单独生成，移除训练数据路径和远程预训练下载项。两个样本可通过 `--obstacle-sample`/`--blind-sample`明确登记。

PaddleSeg是Apache-2.0第三方依赖，不是旧版EyeGuide代码。当前核实源码版本为 `3c4db66de1d9d59d0628ed87590b6308a2f4aa2a`，来自[官方仓库](https://github.com/PaddlePaddle/PaddleSeg)；登记包目录和LICENSE后，运行时只读取V2自己的vendor路径。权重始终只读使用，更新模型应登记到新资产目录，不改写共享硬链接。

## 启动

```powershell
# 本机显式Fake：真实鉴权合约、模拟感知，不代表真实识别
.\.venv-runtime\Scripts\python.exe -B scripts/run_fake_demo.py --state-dir .local/fake
# 本机真实三模型，仍使用明确标识的本机测试身份
.\.venv-runtime\Scripts\python.exe -B scripts/run_real_demo.py --device cuda:0 --state-dir .local/real
```

本机入口只监听回环地址。测试凭据仅在私有运行目录；Fake/本机签名身份不能当作生产登录。模型加载预热后以 `/readyz`判断可用；500ms有效期不因部署而放宽。

生产/真实身份部署使用统一入口，私有配置必须包含真实数据库、OIDC、TLS和模型路径：

```powershell
.\.venv-runtime\Scripts\python.exe -B scripts/run_service.py --profile production --config <私有配置> --check
.\.venv-runtime\Scripts\python.exe -B scripts/run_service.py --profile production --config <私有配置>
```

预检不自动迁移或覆盖数据库。迁移、备份/独立目标恢复和回退见 [操作说明](deploy/release-operations.example)。组合PG/Keycloak候选见 [候选说明](deploy/candidate-operator.example)，所有工具和运行数据均在V2自己的.local边界，不依赖历史项目。

从独立源码包部署到单机Linux GPU服务器，使用[受控试用部署方案](deploy/linux/README.md)：包含Nginx双域名TLS/WSS、systemd就绪门控、PG/IdP角色、外部模型资产登记与回退。不依赖本地docs或Windows准备脚本；当前只验证模板，真实服务器/域名/证书仍需所有者提供。

## 验证与交付

- HTTP/WSS 2.0契约在 `contracts/`，由 `python -m eyeguide.contracts.export`生成；旧未鉴权原型API和V1消息夹具已经退役。
- 轻量检查可运行 `python -m unittest discover -s tests -p test_runtime.py`、`test_contracts.py`及独立化检查；真实推理只对明确提供的本地样本进行。
- Android 构建见 [Android README](android/README.md)。用户授权的高对比度主题、组件、三标签布局和图标保留。
- 所有README、源码、锁文件、迁移和示例配置可随独立V2目录交付；.local、虚拟环境、权重、图像、凭据、日志、数据库、APK及构建输出禁止提交。
- Git仓库中的历史说明见[仓库说明](../README.md)，最终旧版快照为`0794258893cd997e34f2d3e32df0af35a66d6fb3`。本地旧私人文件留在原位置并忽略，不是V2运行依赖。

## 独立源码交付包

从Git仓库根目录可生成只含V2的源码包（输出目录先由操作者创建）：

```text
git archive --format=zip --prefix=eyeguide-v2/ --output=<输出目录>/eyeguide-v2-source.zip rebuild/v2-foundation:v2
```

包内包含src、脚本、锁文件、迁移、契约、配置示例和Android工程；不会带V1、虚拟环境、模型或私人配置。解压后直接在eyeguide-v2目录按本说明安装/运行，服务不要求Git。采用源码目录加独立环境交付，不能只拷贝site-packages而漏掉脚本或迁移。
