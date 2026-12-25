"""Offline landing-page acceptance. Serves only a new local loopback port."""
from __future__ import annotations
import hashlib
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
import threading
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parent
SITE=ROOT/"web"
OUT=ROOT/"preview"
OUT.mkdir(exist_ok=True)
class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*args,**kwargs):super().__init__(*args,directory=str(SITE),**kwargs)
    def log_message(self,*args):pass

def main():
    for path in SITE.rglob("*"):
        if path.suffix in (".html",".css"):
            text=path.read_text(encoding="utf-8")
            assert "\u2013" not in text and "\u2014" not in text
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    origin=f"http://127.0.0.1:{server.server_port}"
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking","--disable-sync","--no-first-run"])
            for width,height,scheme,name in ((1440,1000,"light","desktop"),(390,844,"light","mobile"),(390,844,"dark","mobile-dark"),(320,800,"light","compact")):
                context=browser.new_context(viewport={"width":width,"height":height},device_scale_factor=1,color_scheme=scheme,reduced_motion="reduce")
                page=context.new_page()
                external=[]; errors=[]; requests=[]
                def route(r):
                    url=r.request.url
                    if url.startswith(origin+"/"):
                        requests.append(urlsplit(url).path)
                        r.continue_()
                    else:external.append(url);r.abort()
                context.route("**/*",route)
                page.on("pageerror",lambda e: errors.append(str(e)))
                result=page.goto(origin+"/",wait_until="networkidle")
                assert result and result.status==200
                assert page.title()=="Судебный мониторинг - календарь юриста | CourtMonitor"
                assert page.locator("h1").count()==1
                assert page.locator("h1").is_visible()
                assert page.locator("img").first.evaluate("(el) => el.complete && el.naturalWidth>0")
                assert page.locator(".coming").all_text_contents()==["Скоро"]*4
                assert "2\u00a0000\u00a0₽" in page.locator(".price").inner_text()
                assert "7 дней бесплатно" in page.locator(".trial").inner_text()
                assert page.locator("form, input, script, iframe, a[href^='http'], a[download]").count()==0
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"),(name,"horizontal overflow")
                assert page.locator(".week-grid").evaluate("(el) => el.scrollWidth <= el.clientWidth")
                assert page.locator(".hero h1").evaluate("(el) => el.scrollWidth <= el.clientWidth")
                if name in ("desktop","mobile","mobile-dark"):
                    page.screenshot(path=str(OUT/f"{name}.png"),full_page=True,animations="disabled")
                    if name in ("desktop","mobile"):
                        page.screenshot(path=str(OUT/f"{name}-first.png"),animations="disabled")
                page.locator(".hero-actions .button").click()
                assert page.evaluate("location.hash")=="#product"
                assert page.locator("#product-title").is_visible()
                page.locator("nav a[href='#price']").click()
                assert page.evaluate("location.hash")=="#price"
                assert page.locator(".price-card").is_visible()
                faq=page.locator("details").first
                assert not faq.evaluate("(el)=>el.open")
                faq.locator("summary").focus();page.keyboard.press("Enter")
                assert faq.evaluate("(el)=>el.open")
                assert faq.locator("p").is_visible()
                page.keyboard.press("Enter")
                assert not faq.evaluate("(el)=>el.open")
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                assert not external and not errors,(name,external,errors)
                assert set(requests)<= {"/","/styles.css","/assets/courtmonitor.png"},requests
                print(f"PASS {name}: {width}px {scheme}; navigation, FAQ, no horizontal overflow or external requests")
                context.close()
            browser.close()
    finally:
        server.shutdown();server.server_close();thread.join(timeout=3)
    print("Web files:")
    for p in sorted(SITE.rglob("*")):
        if p.is_file():print(hashlib.sha256(p.read_bytes()).hexdigest(),p.relative_to(SITE))
if __name__=="__main__":main()
