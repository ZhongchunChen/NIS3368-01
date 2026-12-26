"""Check or provision the local Compose admin database login."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
# Release archives place the application beside scripts/.
if (ROOT / "src/compose.yaml").is_file():
    ROOT = ROOT / "src"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--create", action="store_true", help="create a missing admin_svc login")
    mode.add_argument("--sync-password", action="store_true",
                      help="reset the local admin_svc@%% password to the value in .env.admin")
    args = parser.parse_args()
    os.chdir(ROOT)
    docker = ["docker", "compose"]
    config = subprocess.check_output(docker + [
        "--env-file", ".env.admin", "-f", "compose.admin.yaml",
        "-f", "compose.admin.local.yaml", "config", "--format", "json",
    ])
    env = json.loads(config)["services"]["admin"]["environment"]
    match = re.fullmatch(r"admin_svc:([A-Za-z0-9_-]+)@tcp\(mysql:3306\)/jiaoliu", env["ADMIN_DSN"])
    if not match or env["LOCAL_ONLY"] != "true" or env["APP_ENV"] != "development":
        sys.exit("仅支持本地开发环境的 admin_svc 和字母、数字、下划线、连字符密码。")

    def mysql(sql):
        return subprocess.check_output(docker + [
            "--env-file", ".env", "-f", "compose.yaml", "exec", "-T", "mysql",
            "sh", "-ec", 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot -BN jiaoliu',
        ], input=sql, text=True).strip()

    if mysql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='jl_management' AND table_name='admin_accounts';") != "1":
        sys.exit("缺少 jl_management.admin_accounts，请先检查数据库迁移。")
    hosts = mysql("SELECT Host FROM mysql.user WHERE User='admin_svc';")
    if args.sync_password:
        if hosts != "%":
            sys.exit("仅支持唯一的 admin_svc@% 账号，请核对 MySQL 账号及主机范围。")
        if mysql("SELECT CONCAT(account_locked, ':', ssl_type) FROM mysql.user WHERE User='admin_svc';") != "N:":
            sys.exit("账号已锁定或要求 TLS，请检查账号策略。未修改密码。")
        mysql(f"ALTER USER 'admin_svc'@'%' IDENTIFIED BY '{match[1]}';")
        print("已同步 admin_svc 密码，正在通过 jiaoliu-net 验证登录。", flush=True)
        subprocess.run([
            "docker", "run", "--rm", "-i", "--network", "jiaoliu-net",
            "--entrypoint", "sh", "mysql:8.4", "-ec",
            'IFS= read -r MYSQL_PWD; export MYSQL_PWD; '
            'exec mysql --ssl-mode=DISABLED --get-server-public-key -hmysql -uadmin_svc '
            'jiaoliu -e "SELECT CURRENT_USER(), CURRENT_ROLE(); '
            'SELECT 1 FROM jl_management.admin_accounts LIMIT 0"',
        ], input=match[1] + "\n", text=True, check=True)
        print("登录及管理表读取权限验证通过。")
        return
    if hosts:
        print("admin_svc 已存在，未修改。主机范围", hosts)
        print("默认角色", mysql("SELECT HOST, DEFAULT_ROLE_USER FROM mysql.default_roles WHERE USER='admin_svc';") or "无")
        return
    if not args.create:
        sys.exit("缺少 admin_svc。使用 --create 初始化本地账号和角色。")

    files = ["roles", "math_admin", "micro_admin", "bio_admin", "rankings_roles", "governance", "governance_roles"]
    for name in files:
        mysql((ROOT / "database" / (name + ".sql")).read_text())
    mysql(f"CREATE USER 'admin_svc'@'%' IDENTIFIED BY '{match[1]}';\n"
          "GRANT jl_admin TO 'admin_svc'@'%';\n"
          "SET DEFAULT ROLE jl_admin TO 'admin_svc'@'%';")
    print("已创建 admin_svc 并设置默认角色 jl_admin。")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
