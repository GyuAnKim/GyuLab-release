import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import core, platform_config


def text(path):
    try:return Path(path).read_text().strip()
    except OSError:return ""


def cpu_sample():
    values=[int(v) for v in text("/proc/stat").splitlines()[0].split()[1:9]]
    return sum(values),values[3]+values[4]


def cpu_percent():
    a,b=cpu_sample();time.sleep(.15);c,d=cpu_sample()
    return round(100*(1-(d-b)/max(1,c-a)),1)


def phase9():
    directory=Path("/var/lib/gyulab/phase9-runs")
    for path in sorted(directory.glob("closeout-*/state.json"),key=lambda p:p.stat().st_mtime,reverse=True):
        try:
            data=json.loads(path.read_text())
            if data.get("stage")=="finished":return sum(r["result"]=="PASS" for r in data["checks"]),len(data["checks"])
        except (OSError,ValueError,KeyError):continue
    return 0,0


def crl_days():
    r=core.command(["openssl","crl","-in","/var/www/gyulab-pki/gyulab-root.crl","-inform","DER","-noout","-nextupdate"],required=False)
    try:return (datetime.strptime(r.stdout.strip().split("=",1)[1],"%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)-datetime.now(timezone.utc)).days
    except (ValueError,IndexError):return -1


def server():
    def collect():
        memory={key:int(val.split()[0])*1024 for key,val in (line.split(":",1) for line in text("/proc/meminfo").splitlines()) if val.strip() and val.strip().split()[0].isdigit()}
        disk=shutil.disk_usage("/");inventory=core.containers();passed,total=phase9()
        os_name=next((line.split("=",1)[1].strip('"') for line in text("/etc/os-release").splitlines() if line.startswith("PRETTY_NAME=")),"Linux")
        model=next((line.split(":",1)[1].strip() for line in text("/proc/cpuinfo").splitlines() if line.startswith("model name")),"CPU")
        temps=[]
        for path in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
            try:
                value=int(text(path))/1000
                if 0<value<150:temps.append(value)
            except ValueError:pass
        powers=[];battery=None
        for path in Path("/sys/class/power_supply").glob("*"):
            if text(path/"type")=="Mains":powers.append(text(path/"online")=="1")
            if text(path/"type")=="Battery":battery=text(path/"capacity")
        tail=core.command(["tailscale","ip","-4"],required=False).stdout.strip().splitlines()
        lan=core.command(["hostname","-I"],required=False).stdout.split()
        lan=next((x for x in lan if re.match(r"^(192\.168\.|10\.|172\.(1[6-9]|2[0-9]|3[01])\.)",x)), "")
        volume_names=core.command(["docker","volume","ls","--format","{{.Name}}"],required=False).stdout.splitlines()
        return {"id":platform_config.SERVER_ID,"hostname":platform_config.SERVER_NAME or os.uname().nodename,"os":os_name,"kernel":os.uname().release,"architecture":os.uname().machine,"tailscaleIp":tail[0] if tail else "","lanIp":lan,"status":"healthy" if tail else "degraded","cpuCores":os.cpu_count() or 1,"cpuModel":model,"cpuPercent":cpu_percent(),"memoryUsedGb":round((memory["MemTotal"]-memory.get("MemAvailable",0))/2**30,2),"memoryTotalGb":round(memory["MemTotal"]/2**30,2),"diskUsedGb":round(disk.used/2**30,1),"diskTotalGb":round(disk.total/2**30,1),"uptimeSeconds":int(float(text("/proc/uptime").split()[0])),"dockerVersion":core.command(["docker","version","--format","{{.Server.Version}}"],required=False).stdout.strip(),"runningContainers":sum(c["state"]=="running" for c in inventory),"totalContainers":len(inventory),"phase9ChecksPassed":passed,"phase9ChecksTotal":total,"crlExpiresInDays":crl_days(),"loadAverage":[round(v,2) for v in os.getloadavg()],"cpuTemperature":round(max(temps),1) if temps else None,"power":"AC Connected" if any(powers) else "Battery" if battery else "Unknown","batteryPercent":int(battery) if battery and battery.isdigit() else None,"volumes":[{"name":v,"mount":"Docker-managed","usage":None,"policy":"Managed"} for v in volume_names if v.startswith(("database","gyulab"))]}
    return core.cached("server",15,collect)


def infrastructure():
    result=[]
    for name,category,service in [("Nginx","proxy","nginx"),("BIND9","dns","named"),("Tailscale","network","tailscaled"),("Docker","runtime","docker"),("Chrony","time","chrony"),("Management API","runtime","gyulab-management-api"),("Management Worker","security","gyulab-management-worker")]:
        status=core.command(["systemctl","is-active",service],required=False).stdout.strip()
        result.append({"id":service,"name":name,"category":category,"status":"healthy" if status=="active" else "down","version":"","uptime":"","detail":status})
    for c in core.containers():
        if c["name"] in core.ENGINE_VERSIONS:result.append({"id":c["name"],"name":c["name"],"category":"database","status":c["health"],"version":core.ENGINE_VERSIONS[c["name"]],"uptime":c["uptime"],"detail":c["state"]})
    return result


def security():
    ufw=core.command(["ufw","status","verbose"],required=False).stdout
    ntp=core.command(["timedatectl","show","-p","NTPSynchronized","--value"],required=False).stdout.strip();days=crl_days();passed,total=phase9()
    return [{"name":"Firewall default-deny ingress","status":"healthy" if "Status: active" in ufw and "deny (incoming)" in ufw else "degraded","detail":"UFW policy (live)"},{"name":"Tailscale internal mesh","status":"healthy" if server()["tailscaleIp"] else "down","detail":"Private network"},{"name":"Clock synchronization","status":"healthy" if ntp=="yes" else "degraded","detail":"Chrony: "+ntp},{"name":"Root CA / manual CRL renewal","status":"healthy" if days>7 else "degraded" if days>=0 else "down","detail":f"CRL next update in {days} days"},{"name":"Phase 9 closeout","status":"healthy" if total>0 and passed==total else "degraded","detail":f"{passed}/{total} checks passed"}]


def alerts():
    result=[]
    for check in security():
        if check["status"]!="healthy":result.append({"id":check["name"],"severity":"critical" if check["status"]=="down" else "warning","title":check["name"],"message":check["detail"],"source":"security","timestamp":core.iso(),"acknowledged":False})
    from . import retention
    disk=retention.disk_status()
    if disk["warningStage"] or disk["targetFreeBreached"]:
        result.append({"id":"storage-retention-pressure","severity":"critical" if disk["warningStage"]>=3 else "warning","title":"Storage pressure","message":f"Disk usage {disk['usedPercent']}%; available {disk['availableBytes']//(1024**3)} GiB; storage stage {disk['warningStage']}","source":"storage","timestamp":core.iso(),"acknowledged":False})
    return result


def network_counters():
    total_in=total_out=0
    for line in text("/proc/net/dev").splitlines()[2:]:
        iface,stats=line.split(":",1)
        if iface.strip()=="lo":continue
        values=stats.split();total_in+=int(values[0]);total_out+=int(values[8])
    return total_in,total_out
