"""Check the board in two independent browsers using temporary credentials and a local database."""
import base64
import hashlib
import hmac
import subprocess
import json
import os
import secrets
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from cryptography.hazmat.primitives.asymmetric import ec
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from build import publish
from feeds import TODAY, eligible
from check_cloud import postgres_tracker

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
def check_deployed_sync_settings():
    if os.environ.get("GITHUB_EVENT_NAME") != "push":
        return
    config = json.loads(Path("site/sync-config.json").read_text())
    if not config.get("url"):
        return
    # A database-level denial proves the public key reached the live tracker RPC.
    probe = Request(config["url"] + "/rest/v1/rpc/sfcc_tracker_sync",
                    data=json.dumps({"proof": secrets.token_urlsafe(32)}).encode(),
                    headers={"apikey": config["key"], "Content-Type": "application/json"})
    try:
        with urlopen(probe, timeout=20):
            raise AssertionError("The deployed tracker accepted an unknown credential")
    except HTTPError as error:
        if error.code == 429 or error.code >= 500:
            print(f"Live Supabase endpoint check deferred (HTTP {error.code}).")
            return
        body = json.load(error)
        assert error.code in (401, 403) and body.get("code") == "42501" and body.get("message") == "Tracker access denied", "Check project URL, key and database setup"
    except (URLError, TimeoutError):
        print("Live Supabase endpoint check deferred (network unavailable).")
        return
    print("Live Supabase sync endpoint reached with its publishable key; unrecognized credential denied.")


check_deployed_sync_settings()

def card(driver, index, part):
    link = driver.find_element(By.CSS_SELECTOR, f'article.job-card a[href="https://example.org/job/{index}"]')
    return link.find_element(By.XPATH, 'ancestor::article').find_element(By.CSS_SELECTOR, f'[data-part="{part}"]')

def test_device(url):
    driver = browser()
    # Keep the production HTTPS-only project validator. Route its RPC to our local test database.
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": """
        const nativeFetch = window.fetch.bind(window);
        window.fetch = (input, init) => {
          if (input === 'https://board-test.supabase.co/rest/v1/rpc/sfcc_tracker_sync') {
            if (window.simulateOffline) return Promise.reject(new TypeError('Offline'));
            return nativeFetch('/test-rpc', init);
          }
          if (String(input).startsWith("https://old-test.supabase.co/")) throw Error("Used obsolete project settings");
          return nativeFetch(input, init);
        };
    """})
    driver.get(url)
    return driver

def sync_now(driver):
    driver.execute_script("document.getElementById('retry').click()")

def synced(driver):
    wait(driver,lambda d:elt(d,"cloud-status").text=="Synced to Supabase")

with tempfile.TemporaryDirectory() as tmp, postgres_tracker(Path(tmp)) as (sql, exchange):
    root = Path(tmp) / "public"
    password = secrets.token_urlsafe(20)
    reader = json.loads(Path("site/reader.json").read_text())
    def derive(salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), reader["rounds"])
    point = ec.derive_private_key(int.from_bytes(derive(reader["salt"]),"big"),ec.SECP256R1()).public_key().public_numbers()
    reader.update(x=f"{point.x:064x}",y=f"{point.y:064x}")
    project = "https://board-test.supabase.co"
    digest = hmac.digest(derive(reader["salt"]+"/tracker-sync-v1"), ("sfcc-tracker-sync-v1/"+project).encode(), "sha256")
    proof = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    setup = Path("site/tracker.sql").read_text().replace("__SFCC_VERIFIER__", hashlib.sha256(proof.encode()).hexdigest())
    sql(setup)
    read = {"proof":proof,"expected_version":None,"payload":None}
    def must_deny(action):
        try: action()
        except subprocess.CalledProcessError: return
        raise AssertionError("Unauthorized tracker access succeeded")
    must_deny(lambda: exchange({**read, "proof":"x"*43}))
    assert sql("set role anon; select count(*) from sfcc_jobboard_private.tracker") == "0"
    fixture = {"format":"sfcc-private-tracker-v1","iv":"iv","data":"encrypted test"}
    write = {**read,"expected_version":0,"payload":fixture}
    assert exchange(write)["accepted"]
    assert not exchange(write)["accepted"]
    sql(setup)
    assert exchange(read)["box"] == fixture
    # Reset just this disposable fixture before the browser exercise.
    sql("update sfcc_jobboard_private.tracker set version=0, box=null")
    jobs = [dict(url=f"https://example.org/job/{n}",company="Test employer",title=f"Test SFCC role {n}",
                 location="Bengaluru",status="Employer listing") for n in range(2)]
    jobs[0]["firstSeen"] = TODAY
    jobs[1]["firstSeen"] = "2020-01-01"
    publish(root,jobs,reader)
    # The disposable browser test must never contact the deployment project.
    (root/"sync-config.json").write_text("{}")
    assert "Test employer" not in (root/"board.json").read_text()
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_POST(self):
            if self.path != "/test-rpc":
                self.send_error(404)
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                result = exchange(body)
            except (ValueError,KeyError,subprocess.CalledProcessError):
                self.send_error(403)
                return
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())
    server = ThreadingHTTPServer(("127.0.0.1",0), partial(Handler,directory=str(root)))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    a = test_device(url)
    try:
        assert a.title=="SFCC jobs" and not elt(a,"app").is_displayed()
        elt(a,"pass").send_keys("wrong")
        elt(a,"unlock").click()
        wait(a,lambda d:"Incorrect" in elt(d,"message").text)
        elt(a,"pass").clear()
        login(a,password)
        assert elt(a,"position").text=="2 jobs"
        assert card(a,0,"recent").is_displayed() and not card(a,1,"recent").is_displayed()
        assert a.execute_script("return newlyAdded('2026-11-30','2026-12-01') && !newlyAdded('2026-11-29','2026-12-01')")
        for width in (390,1280):
            a.set_window_size(width,844)
            first, second = [node.rect for node in a.find_elements(By.CSS_SELECTOR,"article.job-card")]
            assert first["x"]==second["x"] and second["y"]>=first["y"]+first["height"]-1
        card(a,1,"notes").send_keys("Private follow-up")
        card(a,0,"applied").click()
        wait(a,lambda d:"Saved on this device" in elt(d,"feedback").text)
        assert not card(a,1,"applied").is_selected() and not card(a,0,"notes").get_attribute("value")
        elt(a,"lock").click()
        wait(a,lambda d:elt(d,"gate").is_displayed())
        login(a,password)
        assert card(a,1,"notes").get_attribute("value")=="Private follow-up" and card(a,0,"applied").is_selected()
        titles = a.find_elements(By.CSS_SELECTOR, 'article.job-card [data-part="title"]')
        assert [t.text for t in titles] == ["Test SFCC role 1", "Test SFCC role 0"]
        data=a.execute_script("return localStorage.getItem(dataKey)")
        assert "Private follow-up" not in data
        token=base64.urlsafe_b64encode(data.encode()).decode().rstrip("=")
        # Enable deployment-wide sync after local-only data already exists.
        (root/"sync-config.json").write_text(json.dumps({"url":project,"key":"sb_publishable_test"}))
        a.execute_script("localStorage.setItem(dataKey+'/supabase', JSON.stringify({url:'https://old-test.supabase.co',key:'sb_publishable_old'}))")
        a.refresh()
        login(a,password)
        synced(a)
        b = test_device(url)
        try:
            login(b,password)
            synced(b)
            assert card(b,1,"notes").get_attribute("value")=="Private follow-up"
            assert card(b,0,"applied").is_selected()
            b.execute_script("window.simulateOffline=true")
            card(b,1,"saved").click()
            card(a,0,"notes").send_keys("Laptop update")
            synced(a)
            b.execute_script("window.simulateOffline=false")
            sync_now(b)
            synced(b)
            wait(b,lambda d:card(d,0,"notes").get_attribute("value")=="Laptop update")
            sync_now(a)
            wait(a,lambda d:card(d,1,"saved").get_attribute("aria-pressed")=="true")
            assert "Private follow-up" not in json.dumps(exchange(read))
            assert "Laptop update" not in json.dumps(exchange(read))
            b.get(url+"#tracker="+token)
            b.refresh()
            if elt(b,"gate").is_displayed(): login(b,password)
            synced(b)
            assert "#" not in b.current_url and card(b,1,"saved").get_attribute("aria-pressed")=="true"
            # Dismiss a bookmarked job without changing its bookmark, note or Applied mark.
            card(b,1,"applied").click()
            card(b,1,"dismiss").click()
            assert card(b,1,"saved").text == "Save N/A"
            card(b,1,"saved").click()
            wait(b,lambda d:elt(d,"position").text=="1 job")
            synced(b)
            sync_now(a)
            wait(a,lambda d:elt(d,"position").text=="1 job")
            # The public feed drops the role, then republishes it under a tracking URL.
            publish(root,[jobs[0]],reader)
            (root/"sync-config.json").write_text(json.dumps({"url":project,"key":"sb_publishable_test"}))
            b.refresh()
            login(b,password)
            synced(b)
            b.execute_script("document.getElementById('view').value='na'; draw()")
            assert card(b,1,"applied").is_selected()
            assert card(b,1,"notes").get_attribute("value")=="Private follow-up"
            publish(root,[jobs[0],dict(jobs[1],url=jobs[1]["url"]+"?utm_source=feed")],reader)
            (root/"sync-config.json").write_text(json.dumps({"url":project,"key":"sb_publishable_test"}))
            b.refresh()
            login(b,password)
            synced(b)
            assert elt(b,"position").text=="1 job"
            b.execute_script("document.getElementById('view').value='na'; draw()")
            assert elt(b,"position").text=="1 job"
            b.find_element(By.CSS_SELECTOR,'article [data-part="saved"]').click()
            b.execute_script("document.getElementById('view').value='open'; draw()")
            assert elt(b,"position").text=="2 jobs"
            assert b.execute_script("const r=session.records['https://example.org/job/1']; return r.saved.value && r.applied.value && r.note.value==='Private follow-up'")
        finally: b.quit()
    finally:
        a.quit()
        server.shutdown()
print("Passed stacked layout, device persistence, password, encrypted cloud sync, offline merge and access checks.")
