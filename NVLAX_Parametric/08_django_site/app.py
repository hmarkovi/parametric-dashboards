"""WSGI bridge for IIS wfastcgi (WSGI_HANDLER = app.application).

Writes logs/startup_error.log and shows a diagnostic page if Django cannot start.
"""
import os
import sys
import traceback

current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

# Vendored packages when the site venv cannot be pip-installed into (see skill, Phase 2).
_vendor = os.path.join(current_dir, "pylibs")
if os.path.isdir(_vendor) and _vendor not in sys.path:
    sys.path.append(_vendor)

# Force, do NOT setdefault - IIS may already set this at server level.
os.environ["DJANGO_SETTINGS_MODULE"] = "nvlaxsite.settings"

try:
    from django.core.wsgi import get_wsgi_application

    application = get_wsgi_application()
except Exception as exc:  # noqa: BLE001
    _err = f"{type(exc).__name__}: {exc}"
    _tb = traceback.format_exc()
    try:
        log_dir = os.path.join(current_dir, "logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "startup_error.log"), "w", encoding="utf-8") as fh:
            fh.write(f"Python: {sys.version}\nExecutable: {sys.executable}\n")
            fh.write(f"sys.path: {sys.path}\n\n{_tb}")
    except Exception:  # noqa: BLE001
        pass

    def application(environ, start_response):
        body = (
            f"Error loading Django application: {_err}\n\n"
            f"Python: {sys.version}\nExecutable: {sys.executable}\n"
            f"DJANGO_SETTINGS_MODULE: {os.environ.get('DJANGO_SETTINGS_MODULE')}\n"
            f"PYTHONPATH: {os.environ.get('PYTHONPATH')}\n\n{_tb}"
        ).encode("utf-8")
        start_response("500 Internal Server Error", [
            ("Content-Type", "text/plain; charset=utf-8"),
            ("Content-Length", str(len(body))),
        ])
        return [body]

app = application
