# 单机 Linux GPU 受控试用候选

目标为中国大陆优先、两名已授权用户的小范围试用。只使用独立 V2 源码包，不需要仓库根目录、V1、Windows、Docker、Redis或额外监控服务。以下是维护者准备资源并审核后手工执行的步骤，**本交付不会购买资源、开放端口或部署到外部服务器**。

当前环境只做模板、入口和少量针对性检查；Linux GPU、真实公网 TLS、反代、systemd及正式用户登录必须在资源到位后验收。已有本机PG/IdP/两小时结果不能替代这些验收。

## 1. 先由所有者提供的最小资源

| 资源 | 首个候选建议及理由 |
| --- | --- |
| 单机 | Ubuntu 22.04 LTS x86_64；8 vCPU、16GB RAM、1张≥12GB显存NVIDIA GPU、100GB SSD作为试用起点。CPU盲道与GPU检测/深度共享机器，不能只按显存选型；这是待实测的预算基线，不是两用户500ms保证 |
| 驱动/工具 | 供应商已配置可运行锁定PyTorch cu118的NVIDIA驱动；系统Python3.10及venv、uv、Nginx、PG17客户端/服务端、OpenSSL。不要复制Windows虚拟环境，不由脚本安装驱动 |
| 域名/网络 | 两个所有者可控的域名：API与身份服务；固定公网IP。由本人确认该地域适用的域名实名/备案等前置条件，配置DNS和受控测试机的访问范围 |
| 公网证书 | 两域名的公开可信完整证书链/私钥及续期安排。Android/浏览器用系统信任，不用本机Debug CA替代公网证书 |
| 本机上游TLS | 一个离线管理的内部CA；三套不同叶证书/私钥：API、IdP、PG。只将CA证书和叶证书/私钥放服务器，CA私钥留在维护端 |
| 身份与账号 | 本例Keycloak26.8.4、受支持JDK21及独立PG库；或复用合适的真实OIDC服务。准备两名非管理员试用账户，注册关闭，客户端无内嵌密钥 |
| 模型 | 已批准可部署的三个权重、配套配置、PaddleSeg源码和许可。复用已有合法模型，不自动下载/训练。外部资产目录需要明确登记 |
| 地图 | 高德Web服务Key及POI2.0/步行/坐标转换权限、配额和新服务器IP白名单；只填服务器私有配置。未准备好可disabled，不以Demo代替真实导航 |
| 运维 | SSH维护账户、私有备份位置/容量、明确的恢复与回退负责人。正式Android分发另需私有Release签名材料，不提交到仓库 |

仅Nginx的443是计划中的公网入口；SSH仅维护来源。80仅在证书所有者采用HTTP-01时另行批准，本方案可用DNS验证不开放80。5432、8443、8444、Keycloak管理端口不对外开放。不要运行来源不明的防火墙/云安全组脚本；本说明不自动修改它们。

## 2. 固定边界与账户

```text
/srv/eyeguide/releases/REV/      解压的V2源码+本版本.venv-runtime，只读运行
/srv/eyeguide/current           维护者切换的版本软链接
/srv/eyeguide/assets/MODELREV/   独立模型登记；assets/current指向批准版本
/var/lib/eyeguide/              API账户唯一可写状态/缓存/诊断目录
/etc/eyeguide/                  root管理的私有配置和证书
/opt/eyeguide/keycloak/         已构建的官方Linux发行物；只允许IdP写data
/opt/eyeguide/jdk-21/           官方完整Linux JDK21
/var/backups/eyeguide/          维护账户私有备份，不在Nginx目录
```

维护者手工创建Linux系统用户`eyeguide`、`eyeguide-idp`、`eyeguide-maint`，均不提供交互登录；可信部署账户负责代码版本。API加入实际GPU设备所需的video/render组，若镜像没有这些组由所有者先处理。应用不取得sudo、数据库管理员或IdP管理员权限。

首次新服务器可由维护者逐条创建（已存在时先核对，不重复创建）：

```sh
sudo useradd --system --user-group --home-dir /var/lib/eyeguide --shell /usr/sbin/nologin eyeguide
sudo useradd --system --user-group --home-dir /var/lib/eyeguide-idp --shell /usr/sbin/nologin eyeguide-idp
sudo useradd --system --user-group --home-dir /var/lib/eyeguide-maint --shell /usr/sbin/nologin eyeguide-maint
```

- 源码/虚拟环境目录只含非秘密内容，可0755/0644供服务执行读取，维护者可写，服务账户不可写。
- `service.env`及`api.key`：root:eyeguide 0640；`idp.env`及`idp.key`：root:eyeguide-idp 0640。
- 迁移/备份/恢复配置：root:eyeguide-maint 0640；私有pg_service.conf/.pgpass为维护账户0600。
- 公网TLS私钥仅root读取；PG私钥按PG17要求为postgres 0600或root:postgres 0640；CA公证书可0644。
- API状态目录eyeguide 0700；Keycloak的data归IdP；备份目录维护账户0700。API/IdP不能读取维护凭据或备份。

systemd模板启用只读系统、私有tmp、禁止提权；API不启用PrivateDevices，以免隐藏CUDA设备。驱动和设备节点必须先由所有者准备好。

## 3. 从源码包安装依赖和模型

为每个版本使用新的空发布目录，解压`eyeguide-v2-source-REV.zip`。目录内容应直接包含pyproject.toml、src、scripts、migrations、deploy，不是额外的v2/v2层。下例变量由维护者填入实际值，不包含任何密钥：

```sh
release=/srv/eyeguide/releases/REV
# 进入解压的源码目录；UV_BIN指向所有者已准备的uv，不执行网络安装脚本。
cd "$release"
umask 022
UV_PROJECT_ENVIRONMENT="$release/.venv-runtime" "$UV_BIN" sync --all-extras --frozen --python /usr/bin/python3.10 --no-python-downloads --link-mode copy
```

使用系统Python基底而不是/home目录的解释器，以适配ProtectHome。依赖可以复用uv缓存；copy模式只针对Python包，避免维护者私有缓存权限导致服务无法读取。模型权重不走此复制流程。

新资产目录可由维护者创建为空的2750目录、组eyeguide；登记进程umask027。源模型须在同一文件系统、由登记者拥有且已允许API组只读。执行现有登记器，明确选择外部生产路径：

```sh
umask 027
"$release/.venv-runtime/bin/python" -B scripts/register_model_assets.py --target /srv/eyeguide/assets/MODELREV --allow-external-target --obstacles /approved/yolo.pt --blind-weights /approved/blind.pdparams --blind-config /approved/blind.yml --depth-dir /approved/depth --paddleseg-root /approved/PaddleSeg
```

按实际路径替换/approved。工具仍不覆盖已有文件、不移动源文件；跨文件系统硬链接失败时明确报错，由所有者选择合适存储路径，不自动复制权重。**不要对硬链接权重执行递归chown/chmod或改写内容**，那会影响同一源文件；先准备正确源权限，再登记。运行账户仅从只读资产目录加载，模型更新使用新目录和新版本指针。

核对assets.json、权重SHA256和PaddleSeg许可/版本，设置assets/current。模型配置移除训练目录和远程pretrained项。无需原仓库、原环境或Git。

首次链接应指向刚核对的新目录，目标已存在时先停下核查，不强行覆盖：

```sh
sudo ln -s /srv/eyeguide/releases/REV /srv/eyeguide/current
sudo ln -s /srv/eyeguide/assets/MODELREV /srv/eyeguide/assets/current
```

## 4. TLS：公网与本机上游分开

Nginx用正式公网证书。API/IdP保留TLS，反代使用内部CA验证；PG与JDBC/libpq使用verify-full。上游证书需要serverAuth用途、CA:false以及以下SAN：

| 叶证书 | SAN | 安装位置 |
| --- | --- | --- |
| API | DNS:eyeguide-api.internal、IP:127.0.0.1 | /etc/eyeguide/upstream/api.crt、api.key |
| IdP | DNS:eyeguide-idp.internal、IP:127.0.0.1 | /etc/eyeguide/upstream/idp.crt、idp.key |
| PG | IP:127.0.0.1 | /etc/eyeguide/postgres/server.crt、server.key |

CA公证书放`/etc/eyeguide/upstream/internal-ca.crt`。维护者可用已有CA或离线OpenSSL签发；不在服务器存CA私钥，不复用Debug联调CA，不用`-k`、trust-all或`proxy_ssl_verify off`。

如没有组织CA，维护者可在**新的离线私有维护目录**用OpenSSL创建CA与三套叶证书；以下不在服务器或本工具中自动执行：

```sh
umask 077
openssl genpkey -algorithm RSA -aes-256-cbc -pkeyopt rsa_keygen_bits:3072 -out internal-ca.key
openssl req -new -x509 -sha256 -days 3650 -key internal-ca.key -out internal-ca.crt -subj '/CN=EyeGuide internal CA' -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' -addext 'keyUsage=critical,keyCertSign,cRLSign'
for role in api idp postgres; do
  openssl req -new -newkey rsa:2048 -nodes -keyout "$role.key" -out "$role.csr" -subj "/CN=eyeguide-$role.internal"
  printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature,keyEncipherment' 'extendedKeyUsage=serverAuth' "subjectAltName=DNS:eyeguide-$role.internal,IP:127.0.0.1" > "$role.ext"
  openssl x509 -req -sha256 -days 90 -in "$role.csr" -CA internal-ca.crt -CAkey internal-ca.key -CAcreateserial -out "$role.crt" -extfile "$role.ext"
done
```

CA口令由维护者在终端输入，不放命令行。只转交CA公证书和对应叶证书/私钥；postgres.crt/key安装为表中的server.crt/key，CA私钥留离线。证书到期前续期；公网证书更新后先nginx -t再reload。上游叶证书/CA轮换需维护窗口和明确服务重启/验证，不假设Python进程会自动重载证书。配置中的IP/SNI、文件权限和链都必须一致。

## 5. PG、身份服务与迁移

只对新PG17集群合并postgresql.conf.example、pg_hba.conf.example；保留Unix socket管理员规则，host规则须先于已有宽松规则。由管理员运行postgres-bootstrap.sql.example，四个口令通过psql的password交互命令输入，不进历史/源文件。

- eyeguide_migrate拥有业务库，可迁移但无建角色/超级用户权限；API不用它。
- eyeguide_app只有CONNECT、schema USAGE及项目表DML，alembic_version只读，无DDL。
- eyeguide_backup只有项目表读取；只供维护脚本。
- eyeguide_idp只拥有独立身份库/自身DDL，不能访问EyeGuide业务库。

复制migration.env.example到私有文件，填写URL编码口令与TLS根证书。使用systemd的字面EnvironmentFile，不通过shell source解释私密配置；以维护账户显式迁移，**API启动不自动迁移**：

```sh
sudo systemd-run --unit=eyeguide-migration --wait --pipe --collect --property=User=eyeguide-maint --property=EnvironmentFile=/etc/eyeguide/migration.env --property=WorkingDirectory=/srv/eyeguide/current /srv/eyeguide/current/.venv-runtime/bin/python -B -m alembic -c /srv/eyeguide/current/alembic.ini upgrade head
```

然后用维护者私有PGSERVICEFILE/PGPASSFILE（TLS配置见pg_service.conf.example）以migrate角色执行postgres-app-grants.sql.example，重新收紧alembic_version权限。上述命令只在维护者选定的库执行；升级前先停止试用并备份。

Keycloak使用官方Linux发行物/JDK21，校验发布来源/摘要并保留许可，不运行Windows准备脚本。维护者先执行`kc.sh build --db=postgres`，再安装现有`../keycloak.conf.example`为/etc/eyeguide/keycloak.conf；使用idp.env.example填写独立PG口令。把`../oidc-realm.example`的私有副本放入Keycloak data/import，realm名eyeguide。配置PKCE S256、RS256、API audience和RFC9068 client_id映射，关闭password grant/公开注册。

两名试用账户和管理员由所有者通过官方管理工具或首次私有realm导入准备，不使用仓库测试口令。若临时设置KC_BOOTSTRAP_ADMIN_*，首次初始化成功后从私有文件移除。私有导入副本若含初始口令，初始化后由所有者安全移出运行目录；已存在realm不会靠反复import更新，不能覆盖其生产状态。管理接口不经公网反代，维护者经受控SSH/官方管理CLI并验证内部TLS。

公开issuer为`https://identity.实际域名/realms/eyeguide`；API的JWKS固定走已验证本机8444，issuer校验仍用公开值，避免公网回环路由依赖。不修改Android的issuer为内部IP。

若复用外部真实OIDC，需删除API单元对eyeguide-idp.service的After/Requires，不启用本机IdP反代/库/单元；将issuer/JWKS改为该服务的正式HTTPS地址，系统信任链足够时移除OIDC_CA_FILE。仍须满足PKCE、audience和当前RFC9068 access token合约，不能把本机私有JWKS地址留在配置中。

## 6. 私有配置、systemd和反代

复制`../production.env.example`到/etc/eyeguide/service.env，替换域名、口令、模型版本/路径、RELEASE_REVISION等占位值。生产默认地图disabled；有真实Web Key/权限/配额/IP白名单后才改amap并在此私有文件加入EYEGUIDE_AMAP_WEB_API_KEY（若启用签名再加SIGNING_SECRET）。Key不进入Android或日志，全球地图仍通过WalkingMap适配。

用eyeguide-idp.service.example与eyeguide-api.service.example安装对应.service；PG单元名若发行版不同需手工调整Requires/After。代码/虚拟环境须可由IdP读取以运行无秘密的就绪脚本，但不得因此将IdP加入API秘密组。逐项替换IdP单元中公开issuer。Nginx模板复制到http{}上下文，替换两个域名并提供两套公网证书。

```sh
# 在解压的V2目录中，仅离线核对模板一致性；它不会声明生产就绪。
.venv-runtime/bin/python -B scripts/check_linux_candidate.py
# 在实际服务器，由维护者核对资源之后执行真实语法/权限检查。
sudo nginx -t
sudo systemd-analyze verify /etc/systemd/system/eyeguide-idp.service /etc/systemd/system/eyeguide-api.service
sudo systemctl daemon-reload
sudo systemctl start eyeguide-idp
sudo systemctl start eyeguide-api
```

先确认IdP发现文档、API预检和模型ready成功，再由所有者批准启动/重载Nginx以及公网443访问。这里不给自动开放端口的脚本。ExecStartPost会在验证上游TLS后等待就绪；active不等于模型已就绪。失败10秒后重试、300秒内最多3次；修正原因后由维护者reset-failed/restart，不无限重启。

就绪门控用于启动阶段。运行中工作器按原有预算恢复，预算耗尽而API仍存活时保持ready503，不能把systemd active当作自愈成功；维护者需检查原因与本机诊断后再决定重启，不另加无限重启循环。

API只运行1个Uvicorn进程、1个共享推理工作器，默认总连接2，保留公平/有界队列及500ms结果有效期。不得盲目workers=2或多副本，避免重复模型与配额失真。Nginx转发HTTP/1.1 Upgrade/Connection，60秒读写空闲期限；应用心跳/租约仍负责更早识别失效。HTTP body 4MiB不等于WS帧限制：WSS由Uvicorn 4MiB及既有图像/尺寸校验限制。

API只代理/api/v2/及healthz，readyz仅本机，Swagger/私有目录不公开；IdP只开放realm和resources，管理API不公开。访问日志只含状态与耗时；站点error log禁用以免OIDC参数随错误请求行落盘。诊断看服务journal、受限本机快照和状态码，不记录图像、GPS、token、Cookie、原始URL或密码。

维护检查示例：

```sh
sudo -u eyeguide /srv/eyeguide/current/.venv-runtime/bin/python -B /srv/eyeguide/current/scripts/diagnose_service.py --base-url https://127.0.0.1:8443 --ca /etc/eyeguide/upstream/internal-ca.crt --snapshot-file /var/lib/eyeguide/runtime-diagnostics.json
# 测公网代理时可在服务器用curl --resolve将实际API域名443解析到127.0.0.1，仍验证公网证书；不使用-k。
```

## 7. 安全停止、备份和回退

维护前请两名用户停止辅助；确认无活动会话再`systemctl stop eyeguide-api`。KillMode=mixed先向父进程发SIGTERM，给Uvicorn最多10秒排空、总45秒收尾，超时才清理残留进程组；不会先杀推理子进程。检查inactive、本机快照停止更新及资源清理。异常退出的旧租约仍按原30秒边界恢复，不能继承旧结果或保证零中断。

以下均从已安装V2目录执行，使用维护账户的私有backup.env与PG17工具；不在命令行放URI：

```sh
sudo -u eyeguide-maint /srv/eyeguide/current/.venv-runtime/bin/python -B /srv/eyeguide/current/scripts/database_admin.py --config /etc/eyeguide/backup.env backup --output /var/backups/eyeguide/NEW --pg-bin /usr/lib/postgresql/17/bin
sudo -u eyeguide-maint /srv/eyeguide/current/.venv-runtime/bin/python -B /srv/eyeguide/current/scripts/database_admin.py inspect --backup-dir /var/backups/eyeguide/NEW --pg-bin /usr/lib/postgresql/17/bin
```

备份目录必须新建、仅维护账户可读，按现有脚本记录迁移/代码/锁版本及摘要。另备份IdP自己的PG库、私有配置/证书及模型版本记录；业务备份**不包含IdP、角色、模型或TLS私钥**。容量、保留与离线副本由所有者提供，不自动上传。

恢复只到新文件/新库。PG使用受限维护窗口的临时CREATEDB角色，私有配置名EYEGUIDE_RESTORE_ADMIN_URL；不提升app权限。运行`database_admin.py --config 私有恢复配置 restore --backup-dir 备份目录 --new-database eyeguide_restore_NEW --pg-bin 工具目录`，核对摘要后由管理员将新库对象所有权交给eyeguide_migrate并按grants示例重新授权，再撤掉临时恢复角色的登录/建库能力。检查通过不自动切换源库。

版本回退：停API→新完整备份→在独立release目录安装已知版本及锁依赖→核对该版本SCHEMA_REVISION与数据库。相同迁移才可选择继续用当前库；不同则从升级前备份独立恢复并评估新增数据，禁止原库自动downgrade。经负责人明确批准后更换current、资产版本和必要私有DB配置，再依次预检/ready/正常登录验证。失败停候选、恢复原指针及原配置/库；旧目录和备份保留，不强推或删历史。

同时核对旧版本的启动入口、systemd模板和就绪脚本。本轮以前的版本没有wait_service_ready.py，不能直接沿用本版ExecStartPost；应使用该版本已验收的启动流程。若这是首个服务器发布、尚无已验收旧release，就没有可声称已通过的生产回退目标，只能保留切换前状态并安排实际演练。

## 8. Android正式地址与验收退出条件

设置API根地址`https://api.实际域名`（不加/api/v2），issuer填完整公开realm URL；通过系统浏览器Code+PKCE登录，WSS自动派生，客户端不保存地图Key或client_secret。公信证书链正确时无需手动安装内部CA，正式APK不使用Debug候选CA参数。

两台受控测试机可暂用已准备Debug APK经本人授权安装；当前Release签名仍需所有者提供私有材料，不能把未签名产物当作正式分发。确认一次真实公网登录/设备归属、两用户隔离、模型结果/未知降级、停止/断网恢复后，才标为该环境候选通过。公网证书/反代、PG/IdP和LinuxGPU仍未实测；手机语音时延、真实紧急抢占及TalkBack也仍单列，不用服务端耗时代替。

## 依据

- [Nginx WebSocket反代](https://nginx.org/en/docs/http/websocket.html)、[上游TLS验证](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_ssl_verify)
- [Keycloak生产配置](https://www.keycloak.org/server/configuration-production)、[反代](https://www.keycloak.org/server/reverseproxy)、[支持平台/JDK](https://www.keycloak.org/server/supported-configurations)、[realm导入](https://www.keycloak.org/server/importExport)
- [systemd启动后检查](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html)、[mixed停止](https://www.freedesktop.org/software/systemd/man/latest/systemd.kill.html)、[PG17访问控制](https://www.postgresql.org/docs/17/auth-pg-hba-conf.html)
