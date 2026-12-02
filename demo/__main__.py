"""Start a loopback console, then provision or reopen its local stores."""
from .server import main


if __name__ == "__main__":
    main(managed_database=True)
