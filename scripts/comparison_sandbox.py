"""Linux-only isolation for the untrusted comparison candidates.

Both compiler and executable run in separate bubblewrap namespaces. The
compiler can write only its disposable build directory; the executable sees
that directory read-only. No host home, network, ambient environment or
fallback to an unsandboxed command is provided. Trusted system toolchains in
/usr remain visible. This is defense in depth, not a hardened VM.
"""
from __future__ import annotations

import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile

BWRAP = Path("/usr/bin/bwrap")
MAX_LOG = 64 * 1024
MIB = 1024 * 1024


class SandboxError(RuntimeError):
    """Isolation or output contract could not be satisfied."""


def _limits(build: bool) -> None:
    for key, value in (
        (resource.RLIMIT_CPU, 60 if build else 4),
        (resource.RLIMIT_AS, (2048 if build else 384) * MIB),
        (resource.RLIMIT_FSIZE, (32 if build else 1) * MIB),
        (resource.RLIMIT_NOFILE, 128 if build else 64),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(key, (value, value))


def isolated(folder: Path, command: list[str], *, timeout: float,
             build: bool = False, compiler_root: Path | None = None
             ) -> subprocess.CompletedProcess[str]:
    if not BWRAP.is_file():
        raise SandboxError("bubblewrap unavailable; refusing candidate execution")
    cmd = [str(BWRAP), "--die-with-parent", "--new-session", "--unshare-all",
           "--unshare-user", "--disable-userns", "--cap-drop", "ALL", "--clearenv",
           "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "LC_ALL", "C.UTF-8",
           "--setenv", "HOME", "/tmp", "--setenv", "TMPDIR", "/tmp",
           "--ro-bind", "/usr", "/usr", "--ro-bind", "/lib", "/lib",
           "--ro-bind", "/lib64", "/lib64", "--symlink", "usr/bin", "/bin",
           "--proc", "/proc", "--dev", "/dev", "--size", str(64 * MIB),
           "--tmpfs", "/tmp"]
    if build:
        cmd += ["--bind", str(folder.resolve()), "/work"]
    else:
        cmd += ["--ro-bind", str(folder.resolve()), "/input",
                "--size", str(16 * MIB), "--tmpfs", "/work"]
    if compiler_root is not None:
        if not build:
            raise SandboxError("compiler sources must not be mounted during execution")
        for name in ("compiler", "scripts"):
            cmd += ["--ro-bind", str(compiler_root / name), "/repo/" + name]
    cmd += ["--chdir", "/work", "--", "/usr/bin/prlimit", "--nproc=256:256", "--", *command]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out,
                                 stderr=err, env={}, start_new_session=True,
                                 preexec_fn=lambda: _limits(build))
        except (OSError, subprocess.SubprocessError) as exc:
            raise SandboxError(f"could not start bubblewrap: {exc}") from exc
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait(timeout=3)
            raise
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read(MAX_LOG + 1), err.read(MAX_LOG + 1)
    if len(stdout) > MAX_LOG or len(stderr) > MAX_LOG:
        raise SandboxError("candidate exceeded output limit")
    if stderr.startswith(b"bwrap:"):
        raise SandboxError("bubblewrap failed: " + stderr[:300].decode(errors="replace"))
    return subprocess.CompletedProcess(command, rc, stdout.decode(errors="replace"),
                                       stderr.decode(errors="replace"))


def probe() -> None:
    """Fail before requesting model output if the isolation cannot be used."""
    with tempfile.TemporaryDirectory(prefix="htmlk-sandbox-probe-") as directory:
        done = isolated(Path(directory), ["/usr/bin/true"], timeout=5)
        if done.returncode != 0:
            raise SandboxError(f"bubblewrap probe exited {done.returncode}")
