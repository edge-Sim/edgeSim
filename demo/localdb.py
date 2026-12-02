"""Run pgserver's packaged Postgres binaries over authenticated loopback TCP."""
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory

import psycopg
from psycopg.conninfo import make_conninfo

from .terminal import isolated_process


@dataclass(frozen=True)
class LocalInstance:
    dsn: str
    postmaster: tuple
    attached: bool


_managed_clusters = {}


def _postmaster_identity(cluster):
    from .fresh_store import checked_path
    fields = checked_path(cluster / "postmaster.pid").read_text().splitlines()
    if len(fields) < 4:
        raise ValueError("PostgreSQL has not published its complete instance identity")
    return tuple(fields[:4])  # PID, data directory, start time, and port


def managed_instance(cluster, dsn):
    instance = _managed_clusters.get(cluster)
    if not instance or instance.dsn != dsn or instance.postmaster != _postmaster_identity(cluster):
        raise ValueError("The running PostgreSQL instance does not match the launcher's local demo connection")
    return instance


@contextmanager
def launcher_lease(root):
    """Keep the local launcher exclusive through worker restarts and PGDATA replacement."""
    from fasteners import InterProcessLock
    from .fresh_store import checked_path
    root = checked_path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = InterProcessLock(str(checked_path(root / "launcher.lock")))
    if not lock.acquire(blocking=False):
        raise ValueError("Another EdgeSim launcher is using this demo directory")
    try:
        yield
    finally:
        lock.release()


def pg_command(name, *args, **options):
    try:
        import pgserver
    except ImportError:
        raise SystemExit("Install requirements-local.txt or set DEMO_DATABASE_URL to your local demo database.")
    binaries = Path(pgserver.__file__).parent / "pginstall" / "bin"
    executable = binaries / (name + (".exe" if os.name == "nt" else ""))
    return subprocess.run([str(executable), *map(str, args)], stdin=subprocess.DEVNULL,
                          **isolated_process(), **options)


def available_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextmanager
def local_database(root, *, temporary_port=False, launcher=False):
    from .fresh_store import checked_path
    root = checked_path(root)
    root.mkdir(mode=0o700, exist_ok=True)
    cluster = checked_path(root / "postgres")
    password_file = checked_path(root / "postgres.password")
    checked_path(root / "postgres.log")
    checked_path(cluster / "PG_VERSION")
    command = pg_command

    if not (cluster / "PG_VERSION").exists():
        if not password_file.exists():
            fd = os.open(password_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as handle:
                handle.write(secrets.token_urlsafe(32) + "\n")
        if cluster.exists() and any(cluster.iterdir()):
            raise ValueError("PostgreSQL directory is nonempty but has no PG_VERSION")
        # Publish only a fully initialized cluster. An interrupted initdb leaves
        # the final path absent so startup can be safely retried.
        with TemporaryDirectory(prefix="pg-init-", dir=root) as staging:
            candidate = Path(staging) / "data"
            command("initdb", "-D", candidate, "-U", "edgesim", "--pwfile", password_file,
                    "--auth=scram-sha-256", "--encoding=UTF8", "--no-locale", check=True, stdout=subprocess.DEVNULL)
            if cluster.exists():
                cluster.rmdir()
            candidate.rename(cluster)
    password = password_file.read_text().strip()
    port = available_port() if temporary_port else int(os.environ.get("EDGESIM_PG_PORT","55432"))
    if not 1 <= port <= 65535:
        raise ValueError("EDGESIM_PG_PORT must be between 1 and 65535")
    running = command("pg_ctl","-D",cluster,"status",capture_output=True).returncode == 0
    if running:
        attached_identity = _postmaster_identity(cluster)
        port = int(attached_identity[3])
    else:
        log = root / "postgres.log"
        options = "-h 127.0.0.1"
        if os.name != "nt":
            options += " -c unix_socket_directories="
        for attempt in range(2):
            offset = log.stat().st_size if log.exists() else 0
            started = command("pg_ctl", "-D", cluster, "-l", log, "-w", "-o",
                              f"{options} -p {port}", "start")
            if started.returncode == 0:
                break
            details = ""
            if log.is_file():
                with log.open("rb") as stream:
                    stream.seek(max(offset, log.stat().st_size - 8192))
                    details = stream.read().decode(errors="replace").strip()
            # On Windows an excluded TCP port can fail with access denied.
            # Retry only an implicit port and only for a diagnosed bind failure.
            if (attempt == 0 and (temporary_port or "EDGESIM_PG_PORT" not in os.environ)
                    and "could not bind" in details.lower()):
                port = available_port()
                continue
            raise SystemExit(f"PostgreSQL startup failed on 127.0.0.1:{port}. Log: {log}\n"
                             + (details or "PostgreSQL did not append a diagnostic to the log."))
    try:
        admin_dsn = make_conninfo(host="127.0.0.1",port=port,user="edgesim",password=password,dbname="postgres")
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            if not admin.execute("SELECT 1 FROM pg_database WHERE datname='edgesim'").fetchone():
                admin.execute("CREATE DATABASE edgesim")
        dsn = make_conninfo(admin_dsn, dbname="edgesim")
        if launcher or not running:
            identity = attached_identity if running else _postmaster_identity(cluster)
            _managed_clusters[cluster] = LocalInstance(dsn, identity, running)
        yield dsn
    finally:
        if launcher or not running:
            _managed_clusters.pop(cluster, None)
        if not running:
            command("pg_ctl","-D",cluster,"-m","fast","-w","stop",check=True)
