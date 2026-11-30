from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from yunwork_cloud.config import Settings

logger = logging.getLogger(__name__)

MANAGED_LABEL = "com.yundashi.yunwork.managed"
INSTANCE_LABEL = "com.yundashi.yunwork.instance"


class DockerError(RuntimeError):
    pass


@dataclass(frozen=True)
class ContainerState:
    exists: bool
    owned: bool
    running: bool = False
    status: str = "missing"
    exit_code: int | None = None
    oom_killed: bool = False
    error: str = ""
    started_at: str = ""
    finished_at: str = ""
    restart_count: int = 0


class Docker:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def _execute(self, *args: str, timeout: float = 60, log_failure: bool = True) -> str:
        logger.debug("执行 Docker 命令: %s %s", self.settings.docker_bin, " ".join(args))
        try:
            process = await asyncio.create_subprocess_exec(
                self.settings.docker_bin,
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except (OSError, TimeoutError) as exc:
            logger.error("Docker 命令无法执行: %s %s (%s)", self.settings.docker_bin, " ".join(args), exc)
            raise DockerError("Docker 命令执行失败") from exc
        if process.returncode != 0:
            detail = stderr.decode(errors="replace")[-500:].strip()
            if log_failure:
                logger.error(
                    "Docker 命令失败 (exit=%s): %s %s\nstderr: %s",
                    process.returncode,
                    self.settings.docker_bin,
                    " ".join(args),
                    detail or "(空)",
                )
            raise DockerError(detail or "Docker 命令执行失败")
        return stdout.decode(errors="replace").strip()

    async def inspect(self, container: str, instance_id: str) -> ContainerState:
        template = (
            "{{json .State}}|"
            f'{{{{index .Config.Labels "{MANAGED_LABEL}"}}}}|'
            f'{{{{index .Config.Labels "{INSTANCE_LABEL}"}}}}'
        )
        try:
            # 容器不存在是预期内的查询结果，不按 ERROR 刷日志
            output = await self._execute(
                "container", "inspect", "--format", template, container, log_failure=False
            )
        except DockerError as exc:
            if "no such" in str(exc).lower() or "not found" in str(exc).lower():
                return ContainerState(exists=False, owned=False)
            logger.error("检查容器 %s 失败: %s", container, exc)
            raise
        raw_state, managed, owner = output.split("|", 2)
        state = json.loads(raw_state)
        owned = managed == "true" and owner == instance_id
        exit_code = state.get("ExitCode")
        restart_count = state.get("RestartCount")
        return ContainerState(
            exists=True,
            owned=owned,
            running=bool(state.get("Running")),
            status=str(state.get("Status") or "unknown"),
            exit_code=int(exit_code) if isinstance(exit_code, int) else None,
            oom_killed=bool(state.get("OOMKilled")),
            error=str(state.get("Error") or ""),
            started_at=str(state.get("StartedAt") or ""),
            finished_at=str(state.get("FinishedAt") or ""),
            restart_count=int(restart_count) if isinstance(restart_count, int) else 0,
        )

    async def tail_logs(self, container: str, *, lines: int = 60) -> str:
        """抓取容器最近日志用于排障；失败时返回空串，不影响主流程。"""
        try:
            process = await asyncio.create_subprocess_exec(
                self.settings.docker_bin,
                "logs",
                "--tail",
                str(lines),
                container,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=15)
        except (OSError, TimeoutError) as exc:
            logger.warning("抓取容器 %s 日志失败: %s", container, exc)
            return ""
        if process.returncode != 0:
            logger.warning("抓取容器 %s 日志失败 (exit=%s)", container, process.returncode)
            return ""
        # docker logs 会把容器 stdout/stderr 分别转发到自身 stdout/stderr，需要合并
        combined = (stdout + stderr).decode(errors="replace").strip()
        return combined[-4000:]

    async def require_absent_or_owned(self, container: str, instance_id: str) -> ContainerState:
        state = await self.inspect(container, instance_id)
        if state.exists and not state.owned:
            raise DockerError("容器名称已被非本服务管理的实例占用")
        return state

    async def run(self, *, instance_id: str, container: str, env_file: Path, data_dir: Path) -> None:
        state = await self.require_absent_or_owned(container, instance_id)
        if state.exists:
            raise DockerError("同名容器已经存在")
        await self._execute("image", "inspect", self.settings.image)
        await self._execute(
            "run",
            "-d",
            "--name",
            container,
            "--label",
            f"{MANAGED_LABEL}=true",
            "--label",
            f"{INSTANCE_LABEL}={instance_id}",
            "--restart",
            "unless-stopped",
            "--env-file",
            str(env_file),
            "--volume",
            f"{data_dir}:/user:rw",
            "--cap-drop",
            "ALL",
            # entrypoint 以 root 起始：install -d -o / chown 需要 CHOWN+FOWNER+DAC_OVERRIDE，
            # setpriv 降权到 uid 1000 需要 SETUID+SETGID；全部 drop 会让入口脚本
            # 报 Operation not permitted 并崩溃循环（已在云主机实测验证）
            "--cap-add",
            "CHOWN",
            "--cap-add",
            "FOWNER",
            "--cap-add",
            "DAC_OVERRIDE",
            "--cap-add",
            "SETUID",
            "--cap-add",
            "SETGID",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            str(self.settings.pids_limit),
            "--memory",
            self.settings.memory,
            "--cpus",
            self.settings.cpus,
            self.settings.image,
            timeout=90,
        )
        logger.info("容器 %s 已创建 (镜像 %s, 实例 %s)", container, self.settings.image, instance_id)

    async def remove(self, *, container: str, instance_id: str) -> None:
        state = await self.require_absent_or_owned(container, instance_id)
        if state.exists:
            await self._execute("rm", "--force", container, timeout=90)
            logger.info("容器 %s 已删除 (实例 %s)", container, instance_id)
