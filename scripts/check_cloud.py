"""Exercise the production tracker SQL against an isolated throwaway PostgreSQL database."""
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def postgres_tracker(path):
    bindir = Path(subprocess.check_output(["pg_config", "--bindir"], text=True).strip())
    base = path / "db"
    base.mkdir()
    socket_dir = str(base.resolve())
    data = base / "data"
    subprocess.run([bindir / "initdb", "-D", data, "-A", "trust", "-U", "tester",
                    "--no-locale", "--encoding=UTF8"], check=True, stdout=subprocess.DEVNULL)
    pgctl = [bindir / "pg_ctl", "-D", data]
    subprocess.run([*pgctl, "-l", base / "postgres.log", "-o",
                    f"-k {socket_dir} -c listen_addresses=''", "-w", "start"],
                   check=True, stdout=subprocess.DEVNULL)
    def sql(statement, variables=None):
        args = [bindir / "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
                "-h", socket_dir, "-U", "tester", "-d", "postgres"]
        for name, val in (variables or {}).items():
            args += ["-v", f"{name}={val}"]
        return subprocess.run(args, input=statement, text=True, capture_output=True, check=True).stdout.strip()

    def exchange(body):
        result = sql("""set role anon;
select public.sfcc_tracker_sync(:'proof', nullif(:'revision','')::bigint, nullif(:'payload','')::jsonb);
""", {"proof":body["proof"], "revision":"" if body["expected_version"] is None else str(body["expected_version"]),
      "payload":"" if body["payload"] is None else json.dumps(body["payload"])})
        return json.loads(result)

    try:
        sql("create role anon; create role authenticated;")
        yield sql, exchange
    finally:
        subprocess.run([*pgctl, "-m", "immediate", "-w", "stop"], check=True, stdout=subprocess.DEVNULL)
