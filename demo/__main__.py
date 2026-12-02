"""Start the console with an existing or an automatically provisioned database."""
import os

from .server import main


if __name__ == "__main__":
    if os.getenv("DEMO_DATABASE_URL") or os.getenv("DATABASE_URL"):
        main()
    else:
        from .localdb import local_database
        with local_database(".edgesim") as dsn:
            os.environ["DEMO_DATABASE_URL"] = dsn
            main()
