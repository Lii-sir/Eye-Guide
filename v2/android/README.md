# EyeGuide Android

独立 Kotlin/Jetpack Compose 工程，使用V2的HTTPS/WSS 2.0契约、外部浏览器OIDC Code+PKCE和本机TTS；不依赖Python源码或旧版资源。

用户授权的高对比度主题、组件库、图标、可选预览和“避障 / 导航 / 设置”三标签界面保留。相机仅在前台辅助中采集；后台停止与旧结果隔离沿用会话控制器。

## 构建

固定Gradle Wrapper、AGP/Kotlin版本保留在工程文件中。需要完整JDK17/21（含javac/jlink）、SDK35、Build Tools34.0.0及已批准的SDK许可；不自动修改系统设置。

在本目录执行：

```powershell
$env:JAVA_HOME=<完整JDK目录>
$env:ANDROID_HOME=<项目Android SDK目录>
$env:GRADLE_USER_HOME=(Join-Path (Get-Location) '.gradle-local')
.\gradlew.bat :app:assembleDebug --no-daemon --console=plain
```

已有项目隔离工具可直接复用，准备入口为 `../scripts/prepare_android_sdk.ps1`、`prepare_android_jdk.py`；许可与手机系统确认由用户本人完成。APK在 `app/build/outputs/apk/debug/`，不进入Git。

## 联调

先启动V2后端并检查ready，再在设置页填写HTTPS API和issuer，使用“通过浏览器登录”。正常使用无需填写开发联调令牌，不在App内收集账号密码或放入地图Key。

USB反向转发和本机CA的Debug专用构建见 [真机说明](../deploy/android-phone-debug.example)。只有显式提供项目候选目录时才为Debug生成localhost公开CA资源，正式版不使用该配置；不关闭TLS校验或绕过手机安装/权限验证。

导航主页直接点选起点、目的地；独立搜索面板中填写城市和关键词，支持键盘“搜索”。候选列表单独滚动，点选后核对类型、区县和地址；确认起点后可直接选择目的地，返回主页再预览路线。返回键从地点核对页先回候选列表，关闭面板保留已确认的选点。

定位信息仅在使用当前位置时显示；不会因打开导航或搜索面板而请求定位。预览默认只展开第一步，可查看全部步骤；开始后“下一步 / 重复指令”和“结束导航 / 停止全部辅助”固定在底部，静音开关在页首。进入预览或开始导航时内容回到顶部。地铁主点、出入口和含站名商户分开显示，路线与地图不代表无障碍通行保证。

单元测试按改动选择；端到端语音时延、真实告警抢占、TalkBack焦点和实际识别质量需分别实机验收，构建成功不能替代这些结果。

Debug设置页的“语音检查与时间戳”提供有界、脱敏的同帧诊断及明确标识的受控抢占测试。采集点是CameraX分析入口，结束点是TTS的onStart回调，均使用手机单调时钟；这不是声学延迟。真实模型、Fake后端和受控测试分开统计，见[短验收步骤](../deploy/android-speech-check.example)。
