"""t-007: `drift serve` lifecycle through the real CLI: --status contract, lock-gated --stop, SIGKILL recovery."""

import json
import os
import signal
import subprocess
import sys
import time

from tests.test_server_startup import REPO, _ServeCase, _free_port


class ServeLifecycleTest(_ServeCase):
    def cli(self, project, *argv: str, json_mode: bool = False) -> subprocess.CompletedProcess:
        cmd = [sys.executable, "-m", "drift.cli"] + (["--json"] if json_mode else []) + list(argv)
        return subprocess.run(cmd, cwd=project, env=self.env, capture_output=True, text=True,
                              timeout=60)

    def test_status_reports_running_then_not_running_with_exit_codes(self) -> None:
        # d-016: owner-facing --status is a sentence + JSON {state,port,pid}; exit 0 only when running.
        project = self.new_project()
        proc = self.spawn(project, _free_port())
        port = self.wait_info(project, proc)["port"]
        plain = self.cli(project, "serve", "--status")
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(plain.stdout.strip(),
                         f"drift server running at http://127.0.0.1:{port} (PID {proc.pid}).")
        data = json.loads(self.cli(project, "serve", "--status", json_mode=True).stdout)
        self.assertEqual(data, {"state": "running", "port": port, "pid": proc.pid})
        proc.send_signal(signal.SIGTERM)
        proc.wait(10)
        gone = self.cli(project, "serve", "--status")
        self.assertEqual(gone.returncode, 1)
        self.assertEqual(gone.stdout.strip(), "drift server not running.")
        gone_json = self.cli(project, "serve", "--status", json_mode=True)
        self.assertEqual(json.loads(gone_json.stdout),
                         {"state": "stopped", "port": None, "pid": None})

    def test_stop_never_signals_pid_without_lock_holder(self) -> None:
        # A server.pid naming an unrelated live process (pid reuse) must never be signalled: no lock, no kill.
        project = self.new_project()
        bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        (project / ".drift" / "server.pid").write_text(str(bystander.pid))
        res = self.cli(project, "serve", "--stop")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "drift server not running.")
        time.sleep(0.3)
        self.assertIsNone(bystander.poll(), "bystander process was signalled")

    def test_serve_after_sigkill_starts_new_server_without_cleanup(self) -> None:
        # SIGKILL leaves server.pid/server.json behind; the next `drift serve` must start fresh, not say "already running".
        project = self.new_project()
        port = _free_port()
        first = self.spawn(project, port)
        old = self.wait_info(project, first)
        first.kill()
        first.wait(10)
        info_file = project / ".drift" / "server.json"
        wrapper = subprocess.Popen(
            [sys.executable, "-m", "drift.cli", "serve", "--port", str(port)], cwd=project,
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(wrapper.stdout.close)
        self.addCleanup(wrapper.wait)

        def stop_new_server() -> None:
            try:
                os.kill(json.loads(info_file.read_text())["pid"], signal.SIGTERM)
            except (FileNotFoundError, ValueError, ProcessLookupError, KeyError):
                pass
            try:
                wrapper.wait(10)
            except subprocess.TimeoutExpired:
                wrapper.kill()
        self.addCleanup(stop_new_server)

        deadline = time.monotonic() + 20
        new = None
        while time.monotonic() < deadline and new is None:
            if wrapper.poll() is not None:
                break
            try:
                info = json.loads(info_file.read_text())
                if info["pid"] != old["pid"]:
                    new = info
            except (FileNotFoundError, ValueError, KeyError):
                pass
            time.sleep(0.1)
        self.assertIsNotNone(new, f"no new server started (wrapper rc={wrapper.poll()})")
        status = self.cli(project, "serve", "--status", json_mode=True)
        self.assertEqual(json.loads(status.stdout)["state"], "running")
