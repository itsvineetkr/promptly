"""Proxy integration test: python3 tests/test_nginx_rate_limit.py (requires Docker)."""
import concurrent.futures
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def request(port, path="/api/test", headers=None):
    try:
        response = urllib.request.urlopen(
            urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {}),
            timeout=5,
        )
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, response.headers


def check(short_timers=False):
    config = "worker_processes 2;\n" + (ROOT / "nginx.conf").read_text()
    # A local stub upstream makes successful proxying observable without app services.
    config = config.replace("http {", "http {\n    server { listen 8000; location / { return 204; } }")
    if short_timers:
        config = config.replace("$api_window_seconds 3600", "$api_window_seconds 2")
        config = config.replace("$api_block_seconds 14400", "$api_block_seconds 4")
    with tempfile.TemporaryDirectory(prefix="promptly-rate-test-") as directory:
        conf = Path(directory) / "nginx.conf"
        conf.write_text(config)
        container = subprocess.check_output([
            "docker", "run", "--rm", "-d", "--add-host", "backend:127.0.0.1",
            "-p", "127.0.0.1::80",
            "-v", f"{conf}:/usr/local/openresty/nginx/conf/nginx.conf:ro",
            "-v", f"{ROOT / 'nginx/api_rate_limit.lua'}:/etc/nginx/api_rate_limit.lua:ro",
            "openresty/openresty:alpine",
        ], text=True).strip()
        try:
            port = subprocess.check_output(
                ["docker", "port", container, "80"], text=True
            ).strip().rsplit(":", 1)[1]
            for attempt in range(50):
                try:
                    request(port, "/")
                    break
                except OSError:
                    time.sleep(0.1)
            subprocess.run(["docker", "exec", container, "nginx", "-t"], check=True)
            # Parallel requests must allow exactly 20, even with multiple workers.
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                statuses = list(pool.map(lambda _: request(port)[0], range(25)))
            assert statuses.count(204) == 20, statuses
            assert statuses.count(429) == 5, statuses
            status, headers = request(port, "/api/widget.js", {
                "X-Forwarded-For": "198.51.100.42", "X-Real-IP": "198.51.100.42",
                "Cookie": "session=new",
            })
            assert status == 429, status
            remaining = int(headers["Retry-After"])
            assert 0 < remaining <= (4 if short_timers else 14400), remaining
            assert request(port, "/")[0] != 429
            if short_timers:
                time.sleep(2.1)
                status, headers = request(port)
                assert status == 429  # Hourly window expiry does not lift the block.
                assert int(headers["Retry-After"]) < remaining
                time.sleep(2.1)
                assert request(port)[0] == 204  # Attempts did not extend the block.
                for _ in range(18):
                    assert request(port)[0] == 204
                time.sleep(2.1)
                for _ in range(20):
                    assert request(port)[0] == 204  # Unexceeded window resets normally.
                assert request(port)[0] == 429
        finally:
            subprocess.run(["docker", "rm", "-f", container], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    check()
    check(short_timers=True)
    print("Passed: 20-request allowance, concurrency, 429/Retry-After, spoofed headers, "
          "widget routing, timed unblock, and hourly reset.")
