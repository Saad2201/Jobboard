"""Build a self-contained, mobile-friendly board with usable links even without JS."""
import argparse
from collections import Counter
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
from feeds import DATA, IST, SOURCES, TODAY, key, load_json, merge, refresh

ROOT = Path(__file__).resolve().parents[1]
STATUSES = ("Employer listing", "Portal listing", "Unverified", "Closed")

def safe_link(value):
    if urlsplit(value).scheme != "https" or not urlsplit(value).netloc:
        raise ValueError(f"Invalid listing URL: {value}")
    return escape(value, quote=True)

def card(job):
    status = job["status"]
    title = escape(job["title"])
    company = escape(job["company"])
    location = escape(job.get("location") or "Location to confirm")
    note = escape(job.get("note") or "Open the original listing to confirm the role, location and application route.")
    date = escape(job.get("posted") or "Not stated")
    checked = escape(job.get("checked") or "Pending")
    url = safe_link(job["url"])
    source = escape(urlsplit(job["url"]).hostname.removeprefix("www."))
    label = {"Employer listing":"Apply on employer site","Portal listing":"Apply on job portal","Unverified":"Check listing","Closed":"View source"}[status]
    return f"""<article class="card" data-status="{escape(status)}" data-place="{location}" data-id="{url}">
    <header><span>{company}</span><span class="place">{location}</span></header>
    <h3>{title}</h3><p class="note">{note}</p>
    <p class="meta">{escape(status)} · {source}</p>
    <details><summary>Listing dates</summary><p>Posted: {date}<br>First seen: {escape(job["firstSeen"])}<br>Last checked: {checked}</p></details>
    <footer><a href="{url}" target="_blank" rel="noopener noreferrer">{label} ↗</a>
    <button type="button" class="save" aria-label="Save {title} at {company}" aria-pressed="false" hidden>Save</button></footer></article>"""

def publish(jobs, health):
    output = ROOT / "public"
    output.mkdir(exist_ok=True)
    counted = Counter(job["status"] for job in jobs)
    groups = []
    for label, states in (("Open listings", STATUSES[:2]), ("Needs verification", ("Unverified",)), ("Closed listings", ("Closed",))):
        section = "".join(card(j) for j in jobs if j["status"] in states)
        groups.append(f'<section class="group"><h2>{label}</h2><div class="grid">{section}</div></section>')
    active = sum(counted[x] for x in STATUSES[:2])
    stamp = datetime.now(IST).strftime("%d %b %Y, %H:%M IST")
    sources = " · ".join(escape(name) + ": " + escape(health.get(name, "Pending")) for name in SOURCES)
    template = (ROOT / "site/template.html").read_text(encoding="utf-8")
    values = dict(CARDS="".join(groups), COUNT=str(active), STAMP=stamp, SOURCES=sources)
    for name, value in values.items():
        marker = "{{" + name + "}}"
        if marker not in template:
            raise ValueError(f"Missing template marker {marker}")
        template = template.replace(marker, value)
    (output / "index.html").write_text(template, encoding="utf-8")
    (output / ".nojekyll").touch()

    lines = ["# SFCC India openings", "", "[Open the interactive board](https://saad2201.github.io/Jobboard/)", ""]
    for status in STATUSES:
        lines.extend(["## " + status, ""])
        for job in jobs:
            if job["status"] == status:
                title = job["title"].replace("[", "").replace("]", "")
                place = job.get("location") or "Location to confirm"
                lines.append(f'- **{job["company"]}** · [{title}](<{job["url"]}>) · {place}')
        lines.append("")
    (ROOT / "OPENINGS.md").write_text("\n".join(lines), encoding="utf-8")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    curated = load_json(DATA / "curated.json")
    if not isinstance(curated, list) or not curated:
        raise ValueError("Missing curated listings")
    if len({key(j["url"]) for j in curated}) != len(curated):
        raise ValueError("Duplicate curated listing")
    for job in curated:
        safe_link(job["url"])
        if job["status"] not in STATUSES:
            raise ValueError("Unknown listing status")
    if args.offline:
        state, health = load_json(DATA / "feeds.json", {}), {}
    else:
        state, health = refresh(curated)
        from feeds import write_json
        write_json(DATA / "health.json", health)
    jobs = merge(curated, state, health)
    publish(jobs, health)
    print(f"Built {len(jobs)} unique listings on {TODAY}")
    if health and all(s == "Unavailable" for s in health.values()):
        print("::warning::All live feeds were unavailable. The site identifies the failed checks.")

if __name__ == "__main__":
    main()
