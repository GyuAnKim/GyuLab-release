"""Mongo Express identity scoped to registered project databases."""
import fcntl
import json
import re
from pathlib import Path

from . import core

ENV=Path("/opt/gyulab-db-admin/mongo-express.env")
USERNAME="gyulab_mongo_console"
STATS_ROLE="gyulab_mongo_console_stats"


def roles():
    databases=core.registry("SELECT DISTINCT database_name FROM databases WHERE engine='mongodb' AND status='active'")
    allowed=[row["database_name"] for row in databases if re.fullmatch(r"[a-zA-Z0-9_-]+",row["database_name"])
             and row["database_name"].lower() not in ("admin","local","config")]
    return [{"role":STATS_ROLE,"db":"admin"},*({"role":"readWrite","db":name} for name in allowed)]


def _manage_user(password=None):
    prefix='''
const conn = new Mongo("mongodb://127.0.0.1:27017");
const admin = conn.getDB("admin");
const auth = admin.auth(process.env.MONGO_INITDB_ROOT_USERNAME,process.env.MONGO_INITDB_ROOT_PASSWORD);
if (auth !== 1 && auth?.ok !== 1) throw new Error("MongoDB admin authentication failed");
const role = admin.getRole("gyulab_mongo_console_stats",{showPrivileges:true});
if (!role) {
  admin.createRole({role:"gyulab_mongo_console_stats",privileges:[{resource:{cluster:true},actions:["serverStatus"]}],roles:[]});
}
else if (role.roles.length !== 0 || role.privileges.length !== 1 ||
         role.privileges[0].resource.cluster !== true ||
         role.privileges[0].actions.length !== 1 || role.privileges[0].actions[0] !== "serverStatus") {
  throw new Error("Console statistics role differs from the managed definition");
}
'''
    user=json.dumps(USERNAME)
    scoped=json.dumps(roles())
    if password is None:
        action=f'''
const user=admin.getUser({user});
if (!user || user.customData?.gyulabManaged !== true) throw new Error("Protected console account not found");
admin.updateUser({user},{{roles:{scoped}}});
'''
    else:
        action=f'''
if (admin.getUser({user})) throw new Error("Console username already exists");
admin.createUser({{user:{user},pwd:{json.dumps(password)},roles:{scoped},customData:{{gyulabManaged:true}}}});
'''
    result=core.command(["docker","exec","-i","mongodb","mongosh","--nodb","--quiet","--file","/dev/stdin"],
                        data=prefix+action,timeout=60,required=False)
    if result.returncode:
        raise core.CoreError("MongoDB console account configuration failed")


def manage_user(password=None):
    # Serialize registry-derived grants with Core database operations.
    with open('/run/lock/gyulab-provision.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _manage_user(password)


def sync():
    if not ENV.is_file():
        return
    try:
        manage_user()
    except core.CoreError:
        print("Mongo Express project role synchronization failed; administrator attention required",flush=True)
