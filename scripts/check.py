"""Check both mobile navigation and cross-device recovery using temporary test credentials."""
import base64
import hashlib
import json
import secrets
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import ec
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from build import publish
from feeds import eligible

def elt(browser, element):
    return browser.find_element(By.ID, element)

def wait(browser, predicate):
    return WebDriverWait(browser, 18).until(predicate)

def login(browser, password):
    elt(browser,"pass").send_keys(password)
    elt(browser,"unlock").click()
    wait(browser, lambda d: elt(d,"app").is_displayed())

def browser():
    options=webdriver.ChromeOptions()
    for arg in ("--headless=new","--no-sandbox","--disable-dev-shm-usage","--window-size=390,844"):
        options.add_argument(arg)
    return webdriver.Chrome(options=options)

assert all(eligible(x) for x in ("Bengaluru · Hybrid","Karnataka","Mysuru","Remote · India"))
assert not any(eligible(x) for x in ("India","US Remote","Pune, India - hybrid","Remote, Chennai, India","Remote"))
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)
    password=secrets.token_urlsafe(20)
    r=json.loads(Path("site/reader.json").read_text())
    secret=hashlib.pbkdf2_hmac("sha256",password.encode(),r["salt"].encode(),r["rounds"])
    point=ec.derive_private_key(int.from_bytes(secret,"big"),ec.SECP256R1()).public_key().public_numbers()
    r.update(x=f"{point.x:064x}",y=f"{point.y:064x}")
    jobs=[dict(url=f"https://example.org/job/{n}",company="Test employer",title=f"Test SFCC role {n}",location="Bengaluru",status="Employer listing") for n in range(2)]
    publish(path,jobs,r)
    assert "Test employer" not in (path/"board.json").read_text()
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self,*args): pass
    server=ThreadingHTTPServer(("127.0.0.1",0),partial(Handler,directory=str(path)))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    url=f"http://127.0.0.1:{server.server_port}/"
    a=browser()
    try:
        a.get(url)
        assert a.title=="SFCC jobs" and not elt(a,"app").is_displayed()
        elt(a,"pass").send_keys("wrong")
        elt(a,"unlock").click()
        wait(a,lambda d:"Incorrect" in elt(d,"message").text)
        elt(a,"pass").clear()
        login(a,password)
        assert elt(a,"position").text=="Job 1 of 2"
        elt(a,"next").click()
        assert elt(a,"title").text=="Test SFCC role 1"
        elt(a,"prev").click()
        elt(a,"applied").click()
        elt(a,"notes").send_keys("Private follow-up")
        wait(a,lambda d:"Saved on this device" in elt(d,"feedback").text)
        elt(a,"lock").click()
        wait(a,lambda d:elt(d,"gate").is_displayed())
        login(a,password)
        assert elt(a,"notes").get_attribute("value")=="Private follow-up" and elt(a,"applied").is_selected()
        data=a.execute_script("return Object.entries(localStorage).find(([key])=>key.startsWith('sfcc-private-tracker'))[1]")
        assert "Private follow-up" not in data
        token=base64.urlsafe_b64encode(data.encode()).decode().rstrip("=")
        b=browser()
        try:
            b.get(url+"#tracker="+token)
            login(b,password)
            assert elt(b,"notes").get_attribute("value")=="Private follow-up" and elt(b,"applied").is_selected()
            assert "#" not in b.current_url
        finally:
            b.quit()
    finally:
        a.quit()
        server.shutdown()
print("Passed region, lock, single-card navigation, encrypted storage, reload and device transfer checks.")
