"""Offline static contract and actual local HTTP entry point. No browser claim."""
from __future__ import annotations
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
import hashlib
import threading
import re
import urllib.request
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent
SITE=ROOT/"web"
class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids=[]; self.links=[]; self.assets=[]; self.tags=[];self.meta={};self.text=[]
    def handle_starttag(self,tag,attributes):
        a=dict(attributes)
        self.tags.append(tag)
        assert not any(key.startswith("on") for key in a),tag
        assert "style" not in a,tag
        if "id" in a:self.ids.append(a["id"])
        if tag=="a":self.links.append(a.get("href"))
        if tag=="img":self.assets.append(a["src"])
        if tag=="link":self.assets.append(a["href"])
        if tag=="meta":
            key=a.get("http-equiv") or a.get("name")
            if key:self.meta[key.lower()]=a.get("content")
    def handle_data(self,data):self.text.append(data)
class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*args,**kwargs):super().__init__(*args,directory=str(SITE),**kwargs)
    def log_message(self,*args):pass

def luminance(color):
    c=[int(color[i:i+2],16)/255 for i in (0,2,4)]
    v=[n/12.92 if n<=.04045 else ((n+.055)/1.055)**2.4 for n in c]
    return v[0]*.2126+v[1]*.7152+v[2]*.0722
def contrast(a,b):
    hi,lo=sorted([luminance(a),luminance(b)],reverse=True)
    return (hi+.05)/(lo+.05)

def main():
    source=(SITE/"index.html").read_text(encoding="utf-8")
    css=(SITE/"styles.css").read_text(encoding="utf-8")
    for value in (source,css):
        assert "\u2013" not in value and "\u2014" not in value
    p=Page();p.feed(source)
    assert len(p.ids)==len(set(p.ids))
    assert p.tags.count("h1")==1 and p.tags.count("main")==1
    assert p.tags.count("details")==p.tags.count("summary")==4
    for tag in ("form","input","script","iframe","video","audio","object","embed"):
        assert tag not in p.tags,tag
    assert all(link and link.startswith("#") and link[1:] in p.ids for link in p.links)
    assert set(p.assets)=={"assets/courtmonitor.png","styles.css"}
    assert p.meta["robots"]=="noindex,nofollow"
    csp=p.meta["content-security-policy"]
    for rule in ("default-src 'none'","style-src 'self'","img-src 'self'","form-action 'none'","base-uri 'none'"):
        assert rule in csp,rule
    assert not re.search(r"@import|url\s*\(",css,re.I)
    assert "@media (max-width: 760px)" in css and "@media (max-width:360px)" in css
    assert ":focus-visible" in css and "prefers-reduced-motion" in css
    text=" ".join(p.text)
    for expected in ("Судебный мониторинг - календарь юриста","2\u00a0000\u00a0₽","7 дней бесплатно","Планируемый тариф","пока не открыты","учебными записями"):
        assert expected in text,expected
    assert sum(t.strip()=="Скоро" for t in p.text)==4
    assert "mailto:" not in source and "tel:" not in source
    for foreground,background in (("39404b","ffffff"),("526371","ffffff"),("526371","ecf4f7"),("910029","ffffff"),("710020","f4e3e8"),("26313b","f7fafb")):
        assert contrast(foreground,background)>=4.5,(foreground,background,contrast(foreground,background))
    print("PASS static structure, internal anchors, local assets, CSP, pricing/platform status, contrast, responsive rules")
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    origin=f"http://127.0.0.1:{server.server_port}"
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for relative,path,mime in (("/","index.html","text/html"),("/styles.css","styles.css","text/css"),("/assets/courtmonitor.png","assets/courtmonitor.png","image/png")):
            with opener.open(origin+relative,timeout=5) as response:
                assert response.status==200 and response.headers.get_content_type()==mime
                assert response.read()==(SITE/path).read_bytes()
                assert urlsplit(response.geturl()).hostname=="127.0.0.1"
        print("PASS all three actual loopback HTTP resources: exact bytes and correct MIME")
    finally:
        server.shutdown();server.server_close();thread.join(timeout=3)
    print("SHA256:")
    for path in sorted(SITE.rglob("*")):
        if path.is_file():print(hashlib.sha256(path.read_bytes()).hexdigest(),path.relative_to(SITE))
if __name__=="__main__":main()
