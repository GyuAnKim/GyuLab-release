"""Temporarily remove only the managed Mongo Express grant for a destructive target.

Callers hold the Core provisioning lock for the full operation. The existing
database safety guard still inspects every user, custom role and active session.
"""
import json
import syslog
from contextlib import contextmanager
from pathlib import Path

from database_safety import credentials_for, mongo_query

CONSOLE_ENV = Path("/opt/gyulab-db-admin/mongo-express.env")
CONSOLE_USER = "gyulab_mongo_console"
STATS_ROLE = "gyulab_mongo_console_stats"


def registered_names(conn):
    return [r[0] for r in conn.execute("SELECT DISTINCT database_name FROM databases WHERE engine='mongodb'")]


def role_action(conn, target, action):
    database = target["database_name"]
    script = """
const targetName = %s;
const registered = new Set(%s);
const consoleName = %s;
const statsName = %s;
const account = admin.getUser(consoleName);
if (!account) { print("ABSENT"); }
else {
  const stats = admin.getRole(statsName, {showPrivileges: true});
  const safeStats = stats && stats.roles.length === 0 && stats.privileges.length === 1 &&
    stats.privileges[0].resource.cluster === true && stats.privileges[0].actions.length === 1 &&
    stats.privileges[0].actions[0] === "serverStatus";
  const expectedRoles = account.roles.every(r => (r.role === statsName && r.db === "admin") ||
    (r.role === "readWrite" && registered.has(r.db)));
  const managed = account.customData?.gyulabManaged === true && safeStats && expectedRoles;
  const targetRole = {role: "readWrite", db: targetName};
  const assigned = account.roles.some(r => r.role === targetRole.role && r.db === targetRole.db);
  if (!managed) print("UNMANAGED");
  else if (%s === "suspend" && assigned) {
    admin.revokeRolesFromUser(consoleName, [targetRole]);
    if (admin.getUser(consoleName).roles.some(r => r.role === targetRole.role && r.db === targetRole.db))
      throw new Error("Managed console grant was not removed");
    print("CHANGED");
  } else if (%s === "restore" && !assigned) {
    admin.grantRolesToUser(consoleName, [targetRole]);
    if (!admin.getUser(consoleName).roles.some(r => r.role === targetRole.role && r.db === targetRole.db))
      throw new Error("Managed console grant was not restored");
    print("CHANGED");
  } else print("UNCHANGED");
}
""" % (json.dumps(database), json.dumps(registered_names(conn)), json.dumps(CONSOLE_USER), json.dumps(STATS_ROLE),
       json.dumps(action), json.dumps(action))
    return mongo_query(script)


@contextmanager
def suspend_console_access(conn, target):
    if target["engine"] != "mongodb" or not CONSOLE_ENV.is_file():
        yield
        return
    # Validate the actual registered identity, detached bridge and active
    # connections before altering even the managed console's scoped grant.
    from database_network import require_detached
    from database_delete_confirm import check_connections
    credentials_for(target)
    require_detached(conn, target)
    check_connections(target["engine"], target["database_name"], target["username"])
    result = role_action(conn, target, "suspend")
    if result == "UNMANAGED":
        raise RuntimeError("MongoDB console account has unexpected privileges; destructive action blocked")
    if result not in ("ABSENT", "UNCHANGED", "CHANGED"):
        raise RuntimeError("Could not validate MongoDB console account")
    changed = result == "CHANGED"
    if changed:
        syslog.syslog(syslog.LOG_AUTHPRIV | syslog.LOG_INFO, f"GyuLab MongoDB console scoped access suspended: {target['project']}/mongodb")
    try:
        yield
    finally:
        if changed:
            live = conn.execute("SELECT database_name,username,status FROM databases WHERE id=?", (target["id"],)).fetchone()
            recovery = Path("/var/lib/gyulab/databases/recovery")
            unresolved = any((recovery / f"{target['project']}-mongodb{suffix}.json").exists() for suffix in ("", "-deletion"))
            if live and live["status"] == "active" and live["database_name"] == target["database_name"] and live["username"] == target["username"] and not unresolved:
                if role_action(conn, target, "restore") not in ("CHANGED", "UNCHANGED"):
                    raise RuntimeError("Managed MongoDB console grant restoration requires administrator attention")
                syslog.syslog(syslog.LOG_AUTHPRIV | syslog.LOG_INFO, f"GyuLab MongoDB console scoped access restored: {target['project']}/mongodb")
            else:
                syslog.syslog(syslog.LOG_AUTHPRIV | syslog.LOG_INFO, f"GyuLab MongoDB console scoped access remains revoked: {target['project']}/mongodb")
