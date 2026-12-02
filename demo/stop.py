"""Request a graceful shutdown from a second terminal."""
import argparse
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8787)
    port = parser.parse_args().port
    request = Request(f"http://127.0.0.1:{port}/api/shutdown", data=b"{}",
                      headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=5) as response:
            if response.status != 202:
                raise SystemExit(f"Unexpected HTTP response {response.status}")
    except URLError as exc:
        raise SystemExit(f"Could not request EdgeSim shutdown on port {port}: {exc.reason}")
    print("EdgeSim accepted the shutdown request.")


if __name__ == "__main__":
    main()
