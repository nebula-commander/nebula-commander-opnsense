"""
    python -m ncstandalone run [--interval SECONDS]

Runs the standalone networks saved under $NCSTANDALONE_DIR (default
$NEBULA_COMMANDER_CONFIG_DIR/standalone) until SIGTERM/SIGINT, then stops every Nebula it
started and withdraws their routing state. SIGHUP re-checks the configs right away.

Environment:
  NCSTANDALONE_DIR            where the configs live
  NCSTANDALONE_NEBULA         the nebula binary (default: nebula on PATH)
  NCSTANDALONE_NEBULA_CERT    the nebula-cert binary (default: next to nebula)
  NCCLIENT_IFGROUP, NCCLIENT_ROUTING_STATE_DIR, NCCLIENT_ROUTES_HOOK
                              read by ncclient's routing layer, as for ncclient itself
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import sys
import threading

from .runner import Runner


def default_dir() -> str:
    explicit = os.environ.get("NCSTANDALONE_DIR")
    if explicit:
        return explicit
    base = os.environ.get("NEBULA_COMMANDER_CONFIG_DIR") or "/var/db/nebula-commander"
    return os.path.join(base, "standalone")


def nebula_paths() -> tuple[str, str]:
    nebula = os.environ.get("NCSTANDALONE_NEBULA") or shutil.which("nebula") or "nebula"
    nebula_cert = os.environ.get("NCSTANDALONE_NEBULA_CERT") or os.path.join(os.path.dirname(nebula), "nebula-cert")
    return nebula, nebula_cert


def routing_module():
    """ncclient's routing layer for this platform, if it can publish a device's state."""
    try:
        from ncclient.core import platform_routing
        mod = platform_routing.module()
    except ImportError:
        return None
    if mod is None or not hasattr(mod, "withdraw") or not getattr(mod, "PUBLISHES_DEVICE", False):
        return None
    return mod


def _log(msg: str) -> None:
    print(f"ncstandalone: {msg}", flush=True)


def cmd_run(args) -> int:
    nebula, nebula_cert = nebula_paths()
    runner = Runner(default_dir(), nebula, nebula_cert, routing=routing_module(), log=_log)
    stop = threading.Event()
    wake = threading.Event()

    def on_stop(signum, frame):
        stop.set()
        wake.set()

    def on_hup(signum, frame):
        wake.set()

    signal.signal(signal.SIGTERM, on_stop)
    signal.signal(signal.SIGINT, on_stop)
    signal.signal(signal.SIGHUP, on_hup)
    _log(f"watching {runner.base}")
    try:
        while not stop.is_set():
            try:
                runner.reconcile()
            except Exception as e:  # keep supervising the others
                _log(f"reconcile failed: {e}")
            wake.wait(args.interval)
            wake.clear()
    finally:
        runner.stop_all()
    _log("stopped")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ncstandalone")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="supervise the standalone networks")
    r.add_argument("--interval", type=float, default=2.0)
    args = p.parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
