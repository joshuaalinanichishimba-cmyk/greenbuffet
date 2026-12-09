"""The server's event loop is never blocked by the database.

FastAPI runs a plain `def` route on a worker thread, but an `async def` route,
middleware or exception handler runs on the one event loop every request
shares. A database call there stalls every request until it returns. In the
load test of 3 December 2026 that turned a burst of sign-ins into a server
that stopped answering altogether: the middleware waited on the loop for a
pooled connection, while the requests holding the connections needed the loop
to finish. Nothing recovered without a restart.

These checks read the source, so they need no server. Every async function
in the application is listed here with the reason it is safe. A new one
fails this test until someone has checked it and added it.
"""
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

# file (relative to app/), function: why it is safe
REVIEWED = {
    ("main.py", "_lifespan"): "start-up, before any request",
    ("main.py", "_start_checks"): "start-up, before any request",
    ("main.py", "_off_the_loop"): "hands blocking work to a worker thread",
    ("main.py", "database_down"): "logs and answers; no database call",
    ("main.py", "unhandled"): "writes the error log through _off_the_loop",
    ("main.py", "controls_and_limits"): "database work through _off_the_loop",
    ("main.py", "demo_guard"): "compares paths only",
    ("main.py", "still_starting"): "reads an in-memory flag only (1.41.0 start-up gate)",
    ("main.py", "security_headers"): "headers only",
    ("api/v1/kitchen.py", "join"): "in-memory set of sockets",
    ("api/v1/kitchen.py", "leave"): "in-memory set of sockets",
    ("api/v1/kitchen.py", "tell_everyone"): "sends to sockets",
    ("api/v1/kitchen.py", "watch"): "the sign-in check runs in run_in_threadpool (_may_watch)",
    ("api/v1/lenco.py", "webhook"): "reads the body, then run_in_threadpool(_webhook)",
    ("core/frontend.py", "get_response"): "static files",
}


def _async_functions():
    found = set()
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                found.add((path.relative_to(APP).as_posix(), node.name))
    return found


def test_every_async_function_has_been_checked():
    new = _async_functions() - set(REVIEWED)
    assert not new, (
        f"New async functions {sorted(new)}: each runs on the shared event loop. Make it a plain def "
        "(FastAPI then runs it on a worker thread), or move its database and network work into "
        "run_in_threadpool, then add it to REVIEWED with the reason.")


def test_the_middleware_and_error_handler_keep_the_database_off_the_loop():
    source = (APP / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in ("controls_and_limits", "unhandled"):
            body = ast.get_source_segment(source, node)
            assert "SessionLocal" not in body, f"{node.name} opens a database session on the event loop"
            assert "_off_the_loop" in body


def test_password_checks_are_rationed():
    # Each argon2 check uses 64 MB; fifty at once would not fit a small server.
    from app.core import security
    assert security._slots._value >= 1
    assert "with _slots" in (APP / "core" / "security.py").read_text(encoding="utf-8")
