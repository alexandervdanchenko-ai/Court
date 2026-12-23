"""Test-workflow-only Python socket guard. Native child processes require VM/network isolation.

Enable with COURTMON_ACCEPTANCE_OFFLINE=1 and pytest -p tools.packaging.acceptance_network_guard.
Dependencies are installed before this guard. No real court/account endpoint is needed by these tests.
"""
import ipaddress
import os
import socket


def _loopback(host):
    if host is None or host=="localhost" or host==b"localhost":
        return True
    try:
        # IPv6 scope identifiers are irrelevant to loopback.
        if isinstance(host,bytes):
            host=host.decode("ascii")
        ip=ipaddress.ip_address(str(host).split("%",1)[0])
        mapped=getattr(ip,"ipv4_mapped",None)
        return ip.is_loopback or (mapped is not None and mapped.is_loopback)
    except (UnicodeError,ValueError):
        return False


def _check(sock,address):
    # Local pipes/UNIX sockets are not IP networking.
    if sock.family in (socket.AF_INET,socket.AF_INET6):
        host=address[0] if isinstance(address,tuple) and address else None
        if not isinstance(address,tuple) or not _loopback(host):
            raise OSError("WINDOWS ACCEPTANCE: non-loopback network denied")


_original={}


def pytest_configure(config):
    if os.environ.get("COURTMON_ACCEPTANCE_OFFLINE")!="1" or _original:
        return
    original_connect=socket.socket.connect
    original_connect_ex=socket.socket.connect_ex
    original_sendto=socket.socket.sendto
    original_getaddrinfo=socket.getaddrinfo
    original_gethostbyname=socket.gethostbyname
    original_gethostbyname_ex=socket.gethostbyname_ex
    def connect(sock,address):
        _check(sock,address)
        return original_connect(sock,address)
    def connect_ex(sock,address):
        _check(sock,address)
        return original_connect_ex(sock,address)
    def sendto(sock,data,*args):
        if args:
            _check(sock,args[-1])
        return original_sendto(sock,data,*args)
    def getaddrinfo(host,*args,**kwargs):
        if not _loopback(host):
            raise OSError("WINDOWS ACCEPTANCE: non-loopback DNS denied")
        return original_getaddrinfo(host,*args,**kwargs)
    def gethostbyname(host):
        if not _loopback(host):
            raise OSError("WINDOWS ACCEPTANCE: non-loopback DNS denied")
        return original_gethostbyname(host)
    def gethostbyname_ex(host):
        if not _loopback(host):
            raise OSError("WINDOWS ACCEPTANCE: non-loopback DNS denied")
        return original_gethostbyname_ex(host)
    for obj,name,old,new in (
        (socket.socket,"connect",original_connect,connect),
        (socket.socket,"connect_ex",original_connect_ex,connect_ex),
        (socket.socket,"sendto",original_sendto,sendto),
        (socket,"getaddrinfo",original_getaddrinfo,getaddrinfo),
        (socket,"gethostbyname",original_gethostbyname,gethostbyname),
        (socket,"gethostbyname_ex",original_gethostbyname_ex,gethostbyname_ex),
    ):
        _original[(obj,name)]=old
        setattr(obj,name,new)


def pytest_unconfigure(config):
    for (obj,name),value in _original.items():
        setattr(obj,name,value)
    _original.clear()
