
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit

import auto_update
import generate_dashboard

# =========================
# Configuration
# =========================

HOST = "0.0.0.0"
PORT = 8765

BASE_DIR = Path(__file__).resolve().parent
IMAGE_PATH = BASE_DIR / "dashboard.png"


# =========================
# HTTP Server
# =========================

class DashboardHandler(BaseHTTPRequestHandler):

    def do_GET(self):

        path = urlsplit(self.path).path

        if path != "/dashboard.png":
            self.send_error(404)
            return

        try:
            data = IMAGE_PATH.read_bytes()

        except FileNotFoundError:
            self.send_error(
                503, "Dashboard not ready"
            )
            return

        self.send_response(200)

        self.send_header(
            "Content-Type", "image/png"
        )

        self.send_header(
            "Content-Length", str(len(data))
        )

        self.send_header(
            "Cache-Control", "no-store"
        )

        self.end_headers()

        try:
            self.wfile.write(data)

        except (BrokenPipeError, ConnectionResetError):
            pass


# =========================
# Main entry
# =========================

def main():

    print("=" * 50)
    print("Kindle AI Dashboard V0.4")
    print("=" * 50)

    server = ThreadingHTTPServer(
        (HOST, PORT),
        DashboardHandler
    )

    server_thread = Thread(
        target=server.serve_forever,
        daemon=True
    )

    stop_update = Event()

    update_thread = Thread(
        target=auto_update.update_forever,
        args=(stop_update,),
        name="ai-news-updater",
    )

    server_thread.start()
    update_thread.start()

    print(f"[HTTP] Server started on port {PORT}")
    print("[HTTP] Endpoint: /dashboard.png")
    print("[System] Press Ctrl+C to stop")

    try:

        generate_dashboard.main()

    except KeyboardInterrupt:

        print("\n[System] Stopping Dashboard...")

    finally:

        stop_update.set()

        server.shutdown()
        server.server_close()
        server_thread.join()

        if update_thread.is_alive():

            print(
                "[System] 等待当前更新步骤结束...",
                flush=True
            )

        update_thread.join()

        print("[System] Stopped successfully")


if __name__ == "__main__":
    main()
