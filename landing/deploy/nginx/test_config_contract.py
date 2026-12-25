"""Static Nginx deployment contract, not nginx -t or a live server test."""
from pathlib import Path
import hashlib
import json
import shlex
import subprocess
import os

ROOT=Path(__file__).resolve().parent
LANDING=ROOT.parents[1]
DOM="courtmonitor.ru"
ACME="/.well-known/acme-challenge/"
SITE="/opt/courtmonitor-www-final-media"
EXPECTED={
          "assets/courtmonitor.png": "ddd21e17e36b6445e526c3077b8bf659b96c002eb951da0cd8b33a62f8b4d5f7",
          "index.html": "d7886468ef88ca135bc3aa50ce3acbf90ffaceaaa0bcf1759a1b7acb8dd4f368",
          "styles.css": "70bc9eb6fc0b005b6051371e8d28cd1977252d2b0915653980b54cc4bb4419ba",
          "assets/courtmonitor-win-registry.png": "b4836c40e3e34b73c2878701f97166be9d79c3a949b5764baed1327d417740c3",
          "assets/courtmonitor-win-calendar.png": "c49181a547b71692a27c2c4f6fbf66d2be1b891b301e832bb473dde026c7fff3",
          "assets/courtmonitor-android-registry.png": "83306d7afb0083e9d851c001238ac5388f75db131191b88f4a3179db7dc1c906",
          "assets/courtmonitor-android-calendar.png": "336d7f4d2ead372af8d34f60c20655c0fe4ce0bcf78080317b01869c201546f8"
}

def parse(source):
    lexer=shlex.shlex(source,posix=True,punctuation_chars="{};")
    lexer.whitespace_split=True;lexer.commenters="#"
    tokens=[]
    for token in lexer:
        if token and all(c in "{};" for c in token):tokens.extend(token)
        else:tokens.append(token)
    def block(i=0, nested=False):
        result=[];head=[]
        while i<len(tokens):
            t=tokens[i];i+=1
            if t==";":
                assert head,"empty statement"
                result.append((tuple(head),None));head=[]
            elif t=="{":
                assert head,"empty block"
                child,i=block(i,True);result.append((tuple(head),child));head=[]
            elif t=="}":
                assert nested and not head,"bad block closure"
                return result,i
            else:head.append(t)
        assert not nested and not head,"unclosed block"
        return result,i
    tree,i=block()
    assert i==len(tokens)
    return tree

def selects(nodes,name):
    return [(args,children) for args,children in nodes if args[0]==name]

def single(nodes,name):
    found=selects(nodes,name)
    assert len(found)==1,(name,len(found))
    return found[0]

def directive(nodes,name,expected):
    a,b=single(nodes,name)
    assert b is None and a[1:]==tuple(expected),(name,a)

def walk(nodes):
    for args,children in nodes:
        yield args
        if children is not None:yield from walk(children)

def server_blocks(tree):
    return [children for _,children in selects(tree,"server")]

def named(blocks,name,port):
    return next(b for b in blocks if single(b,"server_name")[0]==("server_name",name)
                and single(b,"listen")[0][1]==port)

def locations(server):
    return {args[1:]:children for args,children in selects(server,"location")}

def acme(server):
    loc=locations(server)
    assert set(loc)=={("^~",ACME),("/",)}
    block=loc[("^~",ACME)]
    directive(block,"root",["/var/lib/letsencrypt"])
    directive(block,"try_files",["$uri","=404"])
    directive(block,"default_type",["text/plain"])
    directive(block,"disable_symlinks",["on","from=$document_root"])
    return loc[("/",)]

def standard(tree,blocks):
    names={arg[0] for arg in walk(tree)}
    forbidden={"proxy_pass","fastcgi_pass","uwsgi_pass","scgi_pass","grpc_pass","auth_request",
               "alias","include","rewrite","error_page","access_log_format","ssi","perl","lua_code_cache"}
    assert not names&forbidden,names&forbidden
    for b in blocks:
        directive(b,"access_log",["off"])
        directive(b,"server_tokens",["off"])
        directive(b,"log_not_found",["off"])
        directive(b,"error_log",["/var/log/nginx/courtmonitor-error.log","error"])
    for args in walk(tree):
        assert "www.courtmonitor.ru" not in args
    for b in [x for x in blocks if single(x,"server_name")[0][1]==DOM]:
        checks=selects(b,"if")
        assert len(checks)==1
        args,body=checks[0]
        assert "request_method" in " ".join(args) and "^(GET|HEAD)$" in " ".join(args)
        directive(body,"return",["405"])
        directive(b,"autoindex",["off"])

def test_bootstrap():
    tree=parse((ROOT/"bootstrap.conf").read_text(encoding="utf-8"))
    blocks=server_blocks(tree);assert len(blocks)==2
    standard(tree,blocks)
    default=named(blocks,"_","80")
    directive(default,"listen",["80","default_server"])
    directive(default,"return",["444"])
    normal=named(blocks,DOM,"80")
    directive(acme(normal),"return",["503"])
    assert SITE not in (ROOT/"bootstrap.conf").read_text(encoding="utf-8")
    assert not selects(tree,"map")
    assert all("ssl_certificate" not in args for args in walk(tree))

def test_https():
    tree=parse((ROOT/"https.conf").read_text(encoding="utf-8"))
    blocks=server_blocks(tree);assert len(blocks)==4
    standard(tree,blocks)
    directive(named(blocks,"_","80"),"return",["444"])
    default=named(blocks,"_","443")
    directive(default,"listen",["443","ssl","default_server"])
    directive(default,"ssl_reject_handshake",["on"])
    directive(default,"ssl_protocols",["TLSv1.2","TLSv1.3"])
    directive(default,"return",["444"])
    directive(acme(named(blocks,DOM,"80")),"return",["308","https://courtmonitor.ru$request_uri"])
    tls=named(blocks,DOM,"443")
    directive(tls,"root",[SITE])
    directive(tls,"ssl_certificate",["/etc/letsencrypt/live/courtmonitor.ru/fullchain.pem"])
    directive(tls,"ssl_certificate_key",["/etc/letsencrypt/live/courtmonitor.ru/privkey.pem"])
    directive(tls,"ssl_protocols",["TLSv1.2","TLSv1.3"])
    directive(tls,"disable_symlinks",["on","from=$document_root"])
    loc=locations(tls)
    assert set(loc)=={("=","/"),("=","/index.html"),("=","/styles.css"),("=","/assets/courtmonitor.png"),("=","/assets/courtmonitor-win-registry.png"),("=","/assets/courtmonitor-win-calendar.png"),("=","/assets/courtmonitor-android-registry.png"),("=","/assets/courtmonitor-android-calendar.png"),("/",)}
    for path in ("/","/index.html","/styles.css","/assets/courtmonitor.png","/assets/courtmonitor-win-registry.png","/assets/courtmonitor-win-calendar.png","/assets/courtmonitor-android-registry.png","/assets/courtmonitor-android-calendar.png"):
        directive(loc[("=",path)],"try_files",["/index.html" if path=="/" else path,"=404"])
        assert not selects(loc[("=",path)],"add_header")
    directive(loc[("/",)],"return",["404"])
    assert all(not selects(b,"add_header") for b in loc.values())
    headers={args[1]:args[2:] for args,child in selects(tls,"add_header") if child is None}
    assert set(headers)=={"Content-Security-Policy","X-Content-Type-Options","X-Frame-Options","Referrer-Policy",
                         "Permissions-Policy","Cross-Origin-Resource-Policy","X-Robots-Tag","Cache-Control"}
    assert all(v[-1]=="always" for v in headers.values())
    for policy in ("default-src 'none'","script-src 'none'","connect-src 'none'","style-src 'self'","img-src 'self'","form-action 'none'","frame-ancestors 'none'"):
        assert policy in headers["Content-Security-Policy"][0]
    assert headers["Cache-Control"]==("$courtmonitor_static_cache","always")
    args,mapbody=single(tree,"map")
    assert args==("map","$status:$uri","$courtmonitor_static_cache")
    mapping={a[0]:a[1] for a,b in mapbody if b is None}
    assert mapping=={"default":"no-store",**{f"{code}:/{asset}":"public, max-age=600"
        for code in (200,206,304) for asset in ("styles.css","assets/courtmonitor.png","assets/courtmonitor-win-registry.png","assets/courtmonitor-win-calendar.png","assets/courtmonitor-android-registry.png","assets/courtmonitor-android-calendar.png")}}

def test_manifest_and_hook():
    manifest=json.loads((LANDING/"MANIFEST.json").read_text(encoding="utf-8"))
    assert set(manifest["files"])==set(EXPECTED)
    web=LANDING/"web"
    actual={p.relative_to(web).as_posix() for p in web.rglob("*") if p.is_file()}
    assert actual==set(EXPECTED)
    for path,h in EXPECTED.items():
        p=web/path
        assert not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==h
        assert manifest["files"][path]["sha256"]==h
    hook=ROOT/"renewal-deploy.sh"
    s=hook.read_text(encoding="utf-8")
    assert s.index('RENEWED_LINEAGE')<s.index('/usr/sbin/nginx -t')<s.index('/usr/bin/systemctl reload nginx')
    assert "set -eu" in s
    subprocess.run(["sh","-n",str(hook)],check=True)
    # Nonmatching lineage must stop before any actual service commands.
    subprocess.run(["sh",str(hook)],env={**os.environ,"RENEWED_LINEAGE":"/local-fixture.invalid"},check=True)
if __name__=="__main__":
    for t in (test_bootstrap,test_https,test_manifest_and_hook):
        t();print("PASS",t.__name__)
    print("Source-only contract. nginx -t, DNS, cert issuance, renewal and live deployment remain unexecuted.")
