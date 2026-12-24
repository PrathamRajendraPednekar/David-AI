"""David AI entry point.

    python Backend/Main.py              desktop app
    python Backend/Main.py --demo       simulated responses, no external calls
    python Backend/Main.py --headless   backend only, for the Tauri frontend
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Backend.Assistant import AssistantService
from Backend.Config import get_settings, start_demo
from Backend.Logger import get_logger, setup_logging

log = get_logger("main")


def _start_server():
    try:
        from Backend.Server import WebSocketServer
    except ImportError as e:
        log.warning("WebSocket server unavailable: %s", e)
        return None
    server = WebSocketServer()
    server.start()
    return server


def _run_headless() -> int:
    log.info("Running without a window. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        return 0


def _log_configuration() -> None:
    s = get_settings()
    if s.demo_mode:
        log.info("DEMO MODE: responses are simulated; no external services are used")
        return
    for name, key in (("Groq", s.groq_api_key), ("Gemini", s.gemini_api_key),
                      ("SerpApi", s.serp_api_key)):
        log.info("%s: %s", name, "configured" if key else "not configured")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="David AI desktop assistant")
    parser.add_argument("--demo", action="store_true", help="simulate all responses")
    parser.add_argument("--headless", action="store_true", help="run without the PyQt5 window")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if args.demo:
        start_demo()
    setup_logging()
    _log_configuration()
    if get_settings().demo_mode:
        from Backend.DemoData import seed
        seed()

    run = _run_headless
    if not args.headless:
        try:
            from Frontend.GUI import GraphicalUserInterface
            run = GraphicalUserInterface
        except ImportError as e:
            log.error("PyQt5 is unavailable (%s); continuing without a window", e)

    service, server = AssistantService(), _start_server()
    service.start()
    try:
        return run()
    finally:
        log.info("Shutting down")
        if server:
            server.stop()
        service.stop()


if __name__ == "__main__":
    sys.exit(main())
