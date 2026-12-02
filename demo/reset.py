"""Reset EdgeSim's dedicated PostgreSQL database and owned journal directory."""
import argparse
import os
from pathlib import Path
import shutil

from .store import Store

from .journal_recovery import atomic_write

RESET_MARKER = ".edgesim-resetting"
MARKER = ".edgesim-directory"
SIGNATURE = "EdgeSim local demo journal v1\n"


def prepare_directory(path):
    """Claim a new or empty directory; refuse to claim existing unrelated files."""
    path = Path(path).absolute()
    if path.is_symlink() or path == Path.home() or path == Path(path.anchor):
        raise ValueError("Choose a dedicated journal directory")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = path / MARKER
    if marker.is_symlink():
        raise ValueError("Journal marker cannot be a symlink")
    if marker.exists():
        if marker.read_text() != SIGNATURE:
            raise ValueError("Journal marker belongs to another application")
    elif any(path.iterdir()):
        raise ValueError("Existing journal directory has no EdgeSim ownership marker")
    else:
        marker.write_text(SIGNATURE)
    return path


def reset_demo(store, path):
    """Call with both workers stopped and the previous journal closed."""
    from .journal import Journal
    path = prepare_directory(path)
    with store.transaction() as conn:
        db = conn.execute("SELECT current_database() AS name").fetchone()["name"]
        if db not in {"edgesim", "nedb_demo"} and not db.startswith("edgesim_test_"):
            raise ValueError("Reset requires a dedicated edgesim or nedb_demo database")
        atomic_write(path / RESET_MARKER, SIGNATURE.encode())
        conn.execute("TRUNCATE public.shadow_outbox, public.readings, public.alerts, "
                     "public.operator_actions, public.devices RESTART IDENTITY")
    for child in path.iterdir():
        if child.name not in (MARKER, RESET_MARKER):
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    store.seed()
    journal = Journal(path)
    while store.backlog():
        journal.drain(store)
    (path / RESET_MARKER).unlink()
    return journal


def main():
    parser = argparse.ArgumentParser(description="Reset a stopped EdgeSim demo and reseed 24 devices")
    parser.add_argument("--journal", default=os.getenv("EDGESIM_JOURNAL", ".edgesim/journal"))
    args = parser.parse_args()
    store = Store()
    store.init_schema()
    journal = reset_demo(store, args.journal)
    print(f"Registered 24 devices. Journal head {journal.head}. Backlog {store.backlog()}.")
    journal.close()


if __name__ == "__main__":
    main()
