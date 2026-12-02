"""Package the public job data for the password holder using their P-256 public key."""
import argparse
import base64
import hashlib
import json
import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from feeds import DATA, TODAY, load_json, merge, refresh, write_json

def encode(data):
    return base64.b64encode(data).decode("ascii")

def publish(directory, jobs, reader):
    directory.mkdir(exist_ok=True, parents=True)
    for src in ("index.html", "style.css", "board.js", "cloud.js", "tracker.sql", "sync-config.json"):
        shutil.copyfile(Path("site") / src, directory / src)
    (directory / ".nojekyll").touch()
    recipient = ec.EllipticCurvePublicNumbers(int(reader["x"],16), int(reader["y"],16), ec.SECP256R1()).public_key()
    sender = ec.generate_private_key(ec.SECP256R1())
    salt, iv = os.urandom(32), os.urandom(12)
    shared = sender.exchange(ec.ECDH(), recipient)
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"sfcc-listings-v1").derive(shared)
    content = json.dumps({"jobs": jobs, "checked": TODAY}, ensure_ascii=False).encode()
    box = AESGCM(key).encrypt(iv, content, b"sfcc-listings-v1")
    point = sender.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)
    write_json(directory / "board.json", dict(reader=reader, sender=encode(point), salt=encode(salt),iv=encode(iv),box=encode(box)))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    offline = parser.parse_args().offline
    curated = load_json(DATA / "curated.json")
    for row in curated:
        link = urlsplit(row["url"])
        if link.scheme != "https" or not link.hostname:
            raise ValueError("Invalid listing URL")
    if offline:
        state, health = load_json(DATA / "feeds.json", {}), load_json(DATA / "health.json", {})
    else:
        state, health = refresh(curated)
        write_json(DATA / "health.json", health)
    jobs = merge(curated, state, health)
    publish(Path("public"), jobs, load_json(Path("site/reader.json")))
    digest = hashlib.sha256(json.dumps(jobs,sort_keys=True).encode()).hexdigest()
    (DATA / "board.sha256").write_text(digest + "\n")
    print(f"Published {len(jobs)} Karnataka-eligible listings, {sum(r['status'] in ('Employer listing','Portal listing') for r in jobs)} open")

if __name__ == "__main__":
    main()
