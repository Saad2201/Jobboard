"""Read public ATS feeds and retain last-known results when a source is unavailable."""
import concurrent.futures
import datetime as dt
import html
import json
import re
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

DATA = Path("data")
UTC = dt.timezone.utc
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
TODAY = dt.datetime.now(IST).date().isoformat()
SOURCES = {
    "VML / WPP Enterprise Solutions": ("greenhouse", "vmlenterprisesolutions"),
    "DEPT®": ("greenhouse", "dept"),
    "Brillio": ("lever", "brillio-2"),
}
B2C = re.compile(r"\b(sfcc|sfra|isml|demandware|pwa\s*kit|b2c\s+commerce|commerce\s+cloud\s+b2c)\b", re.I)
KARNATAKA = re.compile(r"\b(karnataka|bengaluru|bangalore|mysuru|mysore|mangaluru|mangalore|hubballi|hubli|dharwad|belagavi|belgaum|kalaburagi|gulbarga|udupi|manipal|shivamogga|shimoga|tumakuru|tumkur|ballari|bellary|hassan|vijayapura|davangere|davanagere|raichur|bagalkot|bidar|chikkamagaluru|chikmagalur|kolar|hosapete|hospet|madikeri|kodagu|koppal|gadag|haveri|karwar|mandya|ramanagara|yadgir|chamarajanagar|chikkaballapur|chitradurga)\b", re.I)

def eligible(place):
    if KARNATAKA.search(place):
        return True
    terms = set(re.findall(r"[a-z]+", place.lower()))
    return {"remote", "india"} <= terms and terms <= {"remote","india","from","in","anywhere","fully","within","work","across","pan","nationwide","only"}

ENGINEER = re.compile(r"\b(develop(?:er|ment)|engineer(?:ing)?|technical|consultant|programmer)\b", re.I)
EXCLUDE = re.compile(r"\b(qa|quality assurance|test(?:er|ing)?|sales executive|business analyst|marketing manager|architect|project manager)\b", re.I)
SPECIFIC_TITLE = re.compile(r"\b(sfcc|sfra|demandware|b2c commerce|salesforce commerce cloud|pwa kit)\b", re.I)
SKILLS = ["SFRA", "ISML", "Page Designer", "Business Manager", "OCAPI", "SCAPI", "PWA Kit", "jQuery", "JavaScript"]

def text_only(value):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", html.unescape(value or ""))).split())

def get_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": "SFCC-India-Jobs/1.0", "Accept": "application/json"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return json.load(response)
        except (OSError, ValueError):
            if attempt:
                raise
            time.sleep(2)

def listings(kind, board):
    if kind == "greenhouse":
        data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")
        rows = data["jobs"]
        if not isinstance(rows, list) or data.get("meta", {}).get("total", len(rows)) != len(rows):
            raise ValueError("Incomplete Greenhouse response")
        for job in rows:
            yield (job["title"], job["location"]["name"], job["content"], f"https://job-boards.greenhouse.io/{board}/jobs/{job['id']}", job.get("first_published", "") or "")
        return
    seen = set()
    for start in range(0, 10000, 100):
        page = get_json(f"https://api.lever.co/v0/postings/{board}?mode=json&limit=100&skip={start}")
        if not isinstance(page, list):
            raise ValueError("Unexpected Lever response")
        for job in page:
            if job["id"] in seen:
                raise ValueError("Repeated Lever page")
            seen.add(job["id"])
            categories = job.get("categories", {})
            locations = categories.get("allLocations") or [categories.get("location", "")]
            details = " ".join(item.get("content", "") for item in job.get("lists", []))
            place = ", ".join(locations)
            if job.get("workplaceType") == "remote" and place.lower().strip() == "india":
                place = "Remote · India"
            yield (job["text"], place, job.get("descriptionPlain", "") + " " + details, job["hostedUrl"], "")
        if len(page) < 100:
            return
    raise ValueError("Lever pagination incomplete")

def key(url):
    parts = urlsplit(url)
    if "greenhouse.io" in parts.netloc and re.search(r"/jobs/\d+", parts.path):
        return "greenhouse:" + re.search(r"/jobs/(\d+)", parts.path)[1]
    return url.split("#")[0].rstrip("/")

def scan(company, spec):
    rows = {}
    for title, place, body, url, posted in listings(*spec):
        if not eligible(place) or EXCLUDE.search(title) or not ENGINEER.search(title):
            continue
        if urlsplit(url).scheme != "https":
            continue
        body = text_only(body)
        if not B2C.search(title + " " + body):
            continue
        # For generic engineering titles require several role-specific signals.
        if not SPECIFIC_TITLE.search(title) and len(set(m.group(0).lower() for m in B2C.finditer(body))) < 2:
            continue
        skills = [s for s in SKILLS if s.lower() in body.lower()]
        specific = bool(SPECIFIC_TITLE.search(title))
        row = dict(company=company, title=title, location=place, url=url, checked=TODAY,
                   status="Employer listing" if specific else "Unverified",
                   rank=2 if specific else 4, note=" · ".join(skills))
        if re.match(r"^\d{4}-\d{2}-\d{2}", posted):
            row["posted"] = posted[:10]
        rows[key(url)] = row
    return rows

def load_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default

def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

def refresh(curated):
    state_path = DATA / "feeds.json"
    state = load_json(state_path, {})
    original = {key(job["url"]): job for job in curated}
    health = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        running = {pool.submit(scan, name, spec): name for name, spec in SOURCES.items()}
        for result in concurrent.futures.as_completed(running):
            name = running[result]
            previous = state.get(name, {}).get("jobs", {})
            try:
                current = result.result()
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(f"::warning::{name} feed unavailable ({type(exc).__name__}). Keeping saved listings.")
                health[name] = "Unavailable"
                continue
            for identifier, job in current.items():
                old = previous.get(identifier, original.get(identifier, {}))
                job["firstSeen"] = old.get("firstSeen", TODAY)
            for identifier, old in previous.items():
                if identifier not in current:
                    current[identifier] = dict(old, status="Closed", checked=TODAY)
            state[name] = {"lastOK": TODAY, "jobs": current}
            health[name] = "Checked"
            print(f"{name}: {sum(j['status'] != 'Closed' for j in current.values())} current matches")
    write_json(state_path, state)
    return state, health

def merge(curated, state, health):
    jobs = {key(job["url"]): job.copy() for job in curated}
    for name, source in state.items():
        for identifier, live in source["jobs"].items():
            saved = jobs.get(identifier, {})
            row = {**saved, **live}
            if saved and saved.get("checked", "") > live.get("checked", ""):
                row.update(saved)
            elif saved and live["status"] != "Closed":
                for field in ("rank", "note", "firstSeen"):
                    if field in saved:
                        row[field] = saved[field]
            if health.get(name) == "Unavailable" and live["status"] != "Closed":
                row["status"] = "Unverified"
            jobs[identifier] = row
    cutoff = (dt.date.fromisoformat(TODAY) - dt.timedelta(days=7)).isoformat()
    for row in jobs.values():
        if row["status"] in ("Employer listing", "Portal listing") and row.get("checked", "") < cutoff:
            row["status"] = "Unverified"
    return sorted((j for j in jobs.values() if eligible(j.get("location",""))), key=lambda j: (j["rank"], 0 if re.search("bengaluru|bangalore",j.get("location",""),re.I) else 1, j["company"]))
