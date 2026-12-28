"""Unprivileged private SSH and HTTPS package proxy; never a generic tunnel."""
import asyncio
import ipaddress
import json
import socket
from pathlib import Path

CONFIG=Path("/run/gyulab-workspaces/routes.json")
ALLOWED={"pypi.org","files.pythonhosted.org","registry.npmjs.org","registry.yarnpkg.com","github.com","api.github.com","codeload.github.com","objects.githubusercontent.com"}
LIMIT=asyncio.Semaphore(32)


async def copy(source,target):
    while data:=await asyncio.wait_for(source.read(65536),timeout=600):
        target.write(data)
        await target.drain()
    if target.can_write_eof(): target.write_eof()


async def relay(reader,writer,remote_reader,remote_writer):
    tasks=[asyncio.create_task(copy(reader,remote_writer)),asyncio.create_task(copy(remote_reader,writer))]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks: task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        remote_writer.close()
        writer.close()


async def ssh(reader,writer,target):
    try:
        peer=ipaddress.ip_address(writer.get_extra_info("peername")[0])
        if peer not in ipaddress.ip_network("100.64.0.0/10"): return
        if LIMIT.locked(): return
        async with LIMIT:
            remote=await asyncio.wait_for(asyncio.open_connection(target,2222),timeout=10)
            await relay(reader,writer,*remote)
    except (OSError,TimeoutError,ValueError): pass
    finally: writer.close()


async def proxy(reader,writer,target):
    try:
        if writer.get_extra_info("peername")[0]!=target or LIMIT.locked(): return
        async with LIMIT:
            headers=await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"),timeout=10)
            if len(headers)>8192: return
            method,address,version=headers.split(b"\r\n",1)[0].decode("ascii").split()
            host,port=address.lower().rsplit(":",1)
            if method!="CONNECT" or host not in ALLOWED or port!="443":
                writer.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            infos=await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host,443,family=socket.AF_INET,type=socket.SOCK_STREAM),timeout=10)
            for info in infos:
                ip=ipaddress.ip_address(info[4][0])
                if not ip.is_global: continue
                try:
                    remote=await asyncio.wait_for(asyncio.open_connection(str(ip),443),timeout=10)
                    break
                except OSError: continue
            else: return
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            await relay(reader,writer,*remote)
    except (OSError,TimeoutError,ValueError,UnicodeError,asyncio.IncompleteReadError,asyncio.LimitOverrunError): pass
    finally: writer.close()


async def main():
    listeners={}
    while True:
        desired={}
        try:
            config=json.loads(CONFIG.read_text())
            tailscale=ipaddress.ip_address(config["tailscale"])
            for route in config["routes"]:
                target=str(ipaddress.ip_address(route["ip"]))
                if tailscale in ipaddress.ip_network("100.64.0.0/10"):
                    desired[(str(tailscale),int(route["port"]))]=(ssh,target)
                desired[(str(ipaddress.ip_address(route["gateway"])),18080)]=(proxy,target)
        except (OSError,ValueError,KeyError): pass
        for address,(server,handler) in list(listeners.items()):
            if desired.get(address)!=handler:
                server.close()
                await server.wait_closed()
                del listeners[address]
        for address,handler in desired.items():
            if address in listeners: continue
            fn,target=handler
            try:
                server=await asyncio.start_server(lambda r,w,fn=fn,target=target: fn(r,w,target),*address,limit=16384)
                listeners[address]=(server,handler)
            except OSError: pass
        await asyncio.sleep(2)


if __name__=="__main__":
    asyncio.run(main())
