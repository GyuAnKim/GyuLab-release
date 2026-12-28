"""MySQL console administrator scoped to registered project databases."""
import ipaddress
import json
import re
from pathlib import Path

from . import core

MARKER=Path("/opt/gyulab-db-admin/mysql-admin.json")
USERNAME="admin"
PRIVILEGES="SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, CREATE VIEW, SHOW VIEW, EXECUTE, CREATE ROUTINE, ALTER ROUTINE, TRIGGER, REFERENCES, LOCK TABLES"
SYSTEM_DATABASES={"mysql","sys","information_schema","performance_schema"}


def admin(sql):
    result=core.command(["docker","exec","-i","mysql","sh","-c",
                        'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -u root --batch --raw --skip-column-names'],
                        data=sql,timeout=60,required=False)
    if result.returncode:
        raise core.CoreError("MySQL console account operation failed")
    return result.stdout.strip()


def databases():
    rows=core.registry("SELECT DISTINCT database_name FROM databases WHERE engine='mysql'")
    names=[row["database_name"] for row in rows]
    if any(not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",name) or name.lower() in SYSTEM_DATABASES for name in names):
        raise core.CoreError("Unsafe database name in the registry")
    return names


def console_host():
    network=json.loads(core.command(["docker","network","inspect","database_network"]).stdout)[0]
    container=json.loads(core.command(["docker","inspect","--type","container","gyulab-phpmyadmin"]).stdout)[0]
    address=ipaddress.ip_address(container["NetworkSettings"]["Networks"]["database_network"]["IPAddress"])
    for definition in network["IPAM"]["Config"]:
        subnet=ipaddress.ip_network(definition["Subnet"])
        if subnet.version==4 and address in subnet:
            return str(subnet)
    raise core.CoreError("Could not determine the private phpMyAdmin network")


def account(host):
    parsed=ipaddress.ip_network(host)
    if parsed.version!=4 or parsed.prefixlen<8:
        raise core.CoreError("Unexpected database console subnet")
    return f"'{USERNAME}'@'{parsed}'"


def grant_projects(host):
    target=account(host)
    names=databases()
    partial=admin("SELECT @@GLOBAL.partial_revokes;")=="1"
    schemas=[name if partial else name.replace("_",r"\_") for name in names]
    commands=[f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM {target};"]
    commands.extend(f"GRANT {PRIVILEGES} ON `{schema}`.* TO {target};" for schema in schemas)
    admin("\n".join(commands))
    return names


def verify_grants(host):
    names=databases()
    partial=admin("SELECT @@GLOBAL.partial_revokes;")=="1"
    expected={name if partial else name.replace("_",r"\_") for name in names}
    allowed=set(PRIVILEGES.split(", "))
    seen=set()
    for line in admin(f"SHOW GRANTS FOR {account(host)};").splitlines():
        match=re.match(r"GRANT (.+) ON (.+) TO ",line)
        if not match:
            raise core.CoreError("Unexpected role or global privileges on console account")
        privileges,scope=match.groups()
        if scope=="*.*" and privileges=="USAGE":
            continue
        name=scope.removeprefix("`").removesuffix("`.*")
        if name not in expected or not set(privileges.split(", ")).issubset(allowed) or "WITH GRANT OPTION" in line:
            raise core.CoreError("Unexpected privilege scope on console account")
        seen.add(name)
    if seen!=expected:
        raise core.CoreError("Registered project grants are incomplete")
    return names


def create(password):
    if MARKER.exists():
        raise core.CoreError("Dedicated MySQL console administrator already exists")
    if not 8<=len(password)<=128 or any(ord(character)<32 for character in password):
        raise core.CoreError("Use a password of 8–128 characters")
    host=console_host()
    target=account(host)
    if admin(f"SELECT COUNT(*) FROM mysql.user WHERE User='{USERNAME}';")!="0":
        raise core.CoreError("Console username already exists; existing account preserved")
    quoted=password.replace("'","''")
    admin(f"SET SESSION sql_mode='NO_BACKSLASH_ESCAPES';\nCREATE USER {target} IDENTIFIED BY '{quoted}';")
    try:
        names=grant_projects(host)
    except Exception:
        admin(f"DROP USER {target};")
        raise
    MARKER.write_text(json.dumps({"username":USERNAME,"host":host}))
    MARKER.chmod(0o600)
    return names


def sync():
    if not MARKER.is_file():
        return
    try:
        record=json.loads(MARKER.read_text())
        if record.get("username")!=USERNAME or record["host"]!=console_host():
            raise core.CoreError("Console account network changed")
        grant_projects(record["host"])
    except (OSError,ValueError,KeyError,core.CoreError):
        print("MySQL console project privilege synchronization failed; administrator attention required",flush=True)
