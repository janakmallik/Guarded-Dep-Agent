"""Docker sandbox for execute_node.

One container per task. No host filesystem mount, no credentials.
Network enabled only during `pip install`, disabled during pytest.

Usage:
    with Sandbox(image="python:3.11-slim") as sb:
        sb.write_file("requirements.txt", "...")
        r = sb.exec(["pip", "install", "-r", "requirements.txt"], network=True, timeout=120)
        r = sb.exec(["pytest", "-q"], network=False, timeout=180)
"""

from __future__ import annotations

import io
import tarfile
from dataclasses import dataclass

import docker
from docker.errors import APIError, ContainerError, ImageNotFound
from docker.models.containers import Container

from ..config import get_settings


@dataclass
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False


class SandboxError(RuntimeError):
    pass


class Sandbox:
    def __init__(self, image: str | None = None):
        s = get_settings()
        self.image = image or s.sandbox_image
        self.whitelist = s.network_whitelist
        self._client = docker.from_env()
        self._container: Container | None = None
        self._network = None

    def __enter__(self) -> "Sandbox":
        try:
            self._client.images.get(self.image)
        except ImageNotFound:
            raise SandboxError(
                f"Image {self.image} not found locally. `docker pull {self.image}` first."
            )

        # Custom network so we can toggle connectivity via disconnect/connect.
        # (network_mode="none" locks the container: Docker refuses to attach it to any network later.)
        net_name = "guarded-dep-agent-sandbox"
        try:
            self._network = self._client.networks.get(net_name)
        except docker.errors.NotFound:
            self._network = self._client.networks.create(net_name, driver="bridge")

        try:
            self._container = self._client.containers.run(
                self.image,
                command=["sleep", "infinity"],
                detach=True,
                network=net_name,
                mem_limit="1g",
                cpu_quota=50_000,
                auto_remove=False,
                labels={"guarded-dep-agent": "sandbox"},
            )
        except APIError as e:
            raise SandboxError(f"container start failed: {e}") from e

        # Start with network DISCONNECTED (equivalent to network=None behavior)
        try:
            self._network.disconnect(self._container, force=True)
        except Exception:
            pass  # already disconnected or edge case; harmless

        mk = self._container.exec_run(["mkdir", "-p", "/workspace"])
        if mk.exit_code != 0:
            self._container.remove(force=True)
            raise SandboxError(f"mkdir /workspace failed: {mk.output!r}")
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._container is not None:
            try:
                self._container.remove(force=True)
            except Exception:
                pass
            self._container = None
        self._client.close()
        return False

    def write_file(self, path: str, content: str) -> None:
        if self._container is None:
            raise SandboxError("sandbox not started")
        data = content.encode("utf-8")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            info = tarfile.TarInfo(name=path)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        buf.seek(0)
        ok = self._container.put_archive("/workspace", buf.getvalue())
        if not ok:
            raise SandboxError(f"put_archive failed for {path}")

    def read_file(self, path: str) -> str:
        if self._container is None:
            raise SandboxError("sandbox not started")
        try:
            bits, _ = self._container.get_archive(f"/workspace/{path}")
        except APIError as e:
            raise SandboxError(f"read_file {path}: {e}") from e
        buf = io.BytesIO()
        for chunk in bits:
            buf.write(chunk)
        buf.seek(0)
        with tarfile.open(fileobj=buf, mode="r") as tar:
            member = tar.next()
            if member is None:
                raise SandboxError(f"empty archive for {path}")
            f = tar.extractfile(member)
            if f is None:
                raise SandboxError(f"could not extract {path}")
            return f.read().decode("utf-8")

    def exec(
        self,
        cmd: list[str],
        *,
        network: bool = False,
        timeout: int = 180,
        workdir: str = "/workspace",
    ) -> SandboxResult:
        """Run cmd. If network=True, reconnects the container to the bridge network first."""
        if self._container is None:
            raise SandboxError("sandbox not started")
        self._set_network(network)
        try:
            exit_code, output = self._container.exec_run(
                cmd=cmd,
                workdir=workdir,
                demux=True,
            )
        except ContainerError as e:
            return SandboxResult(exit_code=e.exit_status, stdout="", stderr=str(e))
        except Exception as e:
            return SandboxResult(exit_code=-1, stdout="", stderr=str(e), timed_out=False)
        stdout_b, stderr_b = output if isinstance(output, tuple) else (output, b"")
        stdout = (stdout_b or b"").decode("utf-8", errors="replace")
        stderr = (stderr_b or b"").decode("utf-8", errors="replace")
        return SandboxResult(exit_code=exit_code, stdout=stdout, stderr=stderr)

    def _set_network(self, enable: bool) -> None:
        if self._container is None or self._network is None:
            return
        self._container.reload()
        connected = self._network.name in (
            self._container.attrs["NetworkSettings"]["Networks"] or {}
        )
        if enable and not connected:
            self._network.connect(self._container)
        elif not enable and connected:
            self._network.disconnect(self._container, force=True)
