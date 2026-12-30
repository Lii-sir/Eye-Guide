"""离线核对Linux交付模板与真实入口；不会连接DB/IdP、签证书、开启服务或声明部署就绪。"""

import argparse
import ast
import configparser
import json
from pathlib import Path
import shlex

PROJECT = Path(__file__).resolve().parents[1]


def env_values(path):
    result = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"): continue
        key, separator, value = line.partition("=")
        if not separator or key.strip() in result: raise ValueError("invalid template environment")
        result[key.strip()] = value.strip()
    return result


def inspect_templates(project=PROJECT):
    directory = project/"deploy/linux"
    checks = []
    def check(name, operation):
        try: valid = bool(operation())
        except Exception: valid = False
        checks.append({"name": name, "ok": valid})
    env = env_values(project/"deploy/production.env.example")
    keycloak = env_values(project/"deploy/keycloak.conf.example")
    realm = json.loads((project/"deploy/oidc-realm.example").read_text(encoding="utf-8"))
    nginx = (directory/"nginx.conf").read_text(encoding="utf-8")
    units = {}
    for name in ("api", "idp"):
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        parser.optionxform = str
        parser.read(directory/("eyeguide-"+name+".service.example"), encoding="utf-8")
        units[name] = parser
    entry = ast.parse((project/"scripts/run_service.py").read_text(encoding="utf-8-sig"))
    calls = [node for node in ast.walk(entry) if isinstance(node, ast.Call) and node.args
             and isinstance(node.args[0], ast.Constant) and node.args[0].value == "eyeguide.entrypoints.api.v2_app:create_app"]
    keywords = {k.arg: k.value for k in calls[0].keywords} if len(calls) == 1 else {}
    check("real_entry_single_worker_tls_bounded_shutdown", lambda: ast.literal_eval(keywords["workers"]) == 1
        and ast.literal_eval(keywords["ws_max_size"]) == 4_194_304
        and ast.literal_eval(keywords["timeout_graceful_shutdown"]) == 10
        and ast.literal_eval(keywords["proxy_headers"]) is False and "ssl_certfile" in keywords and "ssl_keyfile" in keywords)
    check("loopback_real_three_models", lambda: env["EYEGUIDE_HOST"] == "127.0.0.1" and env["EYEGUIDE_PORT"] == "8443"
        and env["EYEGUIDE_VISION_BACKEND"] == "yolo"
        and all(env["EYEGUIDE_"+key] == "true" for key in ("BLIND_ROAD_ENABLED", "DEPTH_ENABLED", "FUSION_ENABLED")))
    check("registered_asset_layout", lambda: env["EYEGUIDE_YOLO_WEIGHTS"] == env["EYEGUIDE_ASSET_DIR"]+"/models/obstacles/yolo26n.pt"
        and env["EYEGUIDE_BLIND_ROAD_CONFIG"] == env["EYEGUIDE_ASSET_DIR"]+"/models/blind-road/inference.yml"
        and env["EYEGUIDE_PADDLESEG_ROOT"] == env["EYEGUIDE_ASSET_DIR"]+"/vendor/PaddleSeg")
    check("private_pg_and_jwks_tls", lambda: "127.0.0.1:5432/eyeguide?sslmode=verify-full" in env["EYEGUIDE_DATABASE_URL"]
        and env["EYEGUIDE_OIDC_JWKS_URL"] == "https://127.0.0.1:8444/realms/eyeguide/protocol/openid-connect/certs"
        and env["EYEGUIDE_OIDC_CA_FILE"] == "/etc/eyeguide/upstream/internal-ca.crt")
    check("public_issuer_proxy_consistency", lambda: env["EYEGUIDE_OIDC_ISSUER"] == keycloak["hostname"]+"/realms/"+realm["realm"]
        and "server_name identity.example.invalid;" in nginx and "proxy-headers" in keycloak
        and keycloak["proxy-trusted-addresses"] == "127.0.0.1/32" and keycloak["http-enabled"] == "false")
    android = next(c for c in realm["clients"] if c["clientId"] == "eyeguide-android")
    check("native_pkce_no_embedded_secret", lambda: android["publicClient"] is True and "secret" not in android
        and android["directAccessGrantsEnabled"] is False and android["attributes"]["pkce.code.challenge.method"] == "S256"
        and android["redirectUris"] == ["com.eyeguide.android:/oauth2redirect"])
    check("nginx_wss_and_verified_upstreams", lambda: "proxy_http_version 1.1;" in nginx
        and "proxy_set_header Upgrade $http_upgrade;" in nginx and "proxy_set_header Connection $eyeguide_upgrade;" in nginx
        and nginx.count("proxy_ssl_verify on;") == 2 and "proxy_ssl_verify off" not in nginx
        and "proxy_ssl_name eyeguide-api.internal;" in nginx and "proxy_ssl_name eyeguide-idp.internal;" in nginx
        and "client_max_body_size 4m;" in nginx and "proxy_read_timeout 60s;" in nginx)
    check("no_request_or_identity_logging", lambda: "log_format eyeguide_safe '$status $request_time $upstream_status $upstream_response_time';" in nginx
        and "$request_uri" not in nginx and "$args" not in nginx and "$http_authorization" not in nginx
        and "error_log /dev/null;" in nginx and "location / { return 404; }" in nginx)
    for name, unit in units.items():
        service = unit["Service"]
        check(name+"_bounded_restart_and_safe_stop", lambda s=service, u=unit: s["User"] != "root"
            and s["Restart"] == "on-failure" and s["KillMode"] == "mixed" and int(s["TimeoutStopSec"]) >= 30
            and int(u["Unit"]["StartLimitBurst"]) <= 3 and s["NoNewPrivileges"] == "true"
            and "wait_service_ready.py" in s["ExecStartPost"] and "--ca" in s["ExecStartPost"])
        command = shlex.split(service["ExecStartPost"])
        check(name+"_postcheck_entry_exists", lambda c=command: (project/"scripts/wait_service_ready.py").is_file()
            and "--base-url" in c and "--timeout-seconds" in c)
    check("gpu_devices_not_hidden", lambda: units["api"]["Service"]["PrivateDevices"] == "false")
    sql = (directory/"postgres-bootstrap.sql.example").read_text(encoding="utf-8")
    grants = (directory/"postgres-app-grants.sql.example").read_text(encoding="utf-8")
    check("distinct_database_roles_no_app_ddl", lambda: all("CREATE ROLE "+name+" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;" in sql
        for name in ("eyeguide_migrate", "eyeguide_app", "eyeguide_backup", "eyeguide_idp"))
        and "REVOKE CREATE ON SCHEMA public FROM PUBLIC;" in sql
        and "REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM eyeguide_app;" in grants)
    return {"template_valid": all(c["ok"] for c in checks), "deployment_ready": False,
            "runtime_network_checks_run": False, "linux_services_started": False, "checks": checks}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try: result = inspect_templates()
    except Exception as error:
        result = {"template_valid": False, "deployment_ready": False, "error_type": type(error).__name__}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["template_valid"] else 1)
