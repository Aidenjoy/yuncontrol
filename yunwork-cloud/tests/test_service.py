import asyncio
import json
from pathlib import Path

from yunwork_cloud.config import Settings
from yunwork_cloud.docker import ContainerState
from yunwork_cloud.identity import instance_id_for
from yunwork_cloud.service import CloudError, InstanceCreateRequest, InstanceManager

SECRET = "controller-secret-with-at-least-32-characters"


class FakeDocker:
    def __init__(self):
        self.containers = {}
        self.calls = []

    async def require_absent_or_owned(self, container, instance_id):
        state = self.containers.get(container, ContainerState(exists=False, owned=False))
        if state.exists and not state.owned:
            raise RuntimeError("unowned container")
        return state

    async def run(self, *, instance_id, container, env_file, data_dir):
        self.calls.append(("run", container, env_file, data_dir))
        self.containers[container] = ContainerState(exists=True, owned=True, running=True, status="running")

    async def remove(self, *, container, instance_id):
        self.calls.append(("remove", container))
        self.containers.pop(container, None)


def settings(tmp_path: Path) -> Settings:
    return Settings(control_secret=SECRET, data_root=tmp_path / "users")


def request(user_id: str, connector_id: str = "connector-1") -> InstanceCreateRequest:
    return InstanceCreateRequest(
        userId=user_id,
        displayName="中文用户 / 管理员",
        serverUrl="https://agent.example.test",
        connectorId=connector_id,
        connectorToken="connector-token-that-is-long-enough",
        yunworkApiKey="sk-test-secret-key",
        apiBaseUrl="https://token.example.test",
        authBaseUrl="https://token.example.test",
    )


def test_create_is_idempotent_and_separates_users(tmp_path):
    async def scenario():
        docker = FakeDocker()
        manager = InstanceManager(settings(tmp_path), docker)
        first = await manager.create(request("user-one/中文"))
        second = await manager.create(request("user-two"))
        assert first["instanceId"] != second["instanceId"]
        assert first["phase"] == "running"
        assert "yunworkApiKey" not in json.dumps(first)
        assert "userId" not in first
        assert len([call for call in docker.calls if call[0] == "run"]) == 2
        await manager.create(request("user-one/中文"))
        assert len([call for call in docker.calls if call[0] == "run"]) == 2
        first_root = tmp_path / "users" / first["instanceId"]
        second_root = tmp_path / "users" / second["instanceId"]
        assert first_root != second_root
        assert (first_root / "container.env").stat().st_mode & 0o777 == 0o600
        assert docker.calls[0][3] == first_root / "data"
        assert docker.calls[1][3] == second_root / "data"

    asyncio.run(scenario())


def test_delete_removes_only_the_requested_instance(tmp_path):
    async def scenario():
        docker = FakeDocker()
        manager = InstanceManager(settings(tmp_path), docker)
        first = await manager.create(request("user-one"))
        second = await manager.create(request("user-two"))
        result = await manager.delete(first["instanceId"])
        assert result["phase"] == "disabled"
        assert not (tmp_path / "users" / first["instanceId"]).exists()
        assert (tmp_path / "users" / second["instanceId"] / "instance.json").is_file()
        assert (await manager.get(second["instanceId"]))["phase"] == "running"
        assert (await manager.delete(first["instanceId"]))["phase"] == "disabled"

    asyncio.run(scenario())


def test_origins_fall_back_to_env_defaults_and_request_wins(tmp_path):
    async def scenario():
        docker = FakeDocker()
        configured = Settings(
            control_secret=SECRET,
            data_root=tmp_path / "users",
            server_url="https://agent.example.test",
            api_base_url="https://token.example.test",
            auth_base_url="https://token.example.test",
        )
        manager = InstanceManager(configured, docker)
        bare = InstanceCreateRequest(
            userId="fallback-user",
            connectorId="connector-1",
            connectorToken="connector-token-that-is-long-enough",
            yunworkApiKey="sk-test-secret-key",
        )
        created = await manager.create(bare)
        assert created["displayName"] == "云电脑"
        env = (tmp_path / "users" / created["instanceId"] / "container.env").read_text(encoding="utf-8")
        assert "AGENT_SERVER_URL=https://agent.example.test\n" in env
        assert "YUNWORK_API_BASE_URL=https://token.example.test\n" in env
        assert "YUNWORK_AUTH_BASE_URL=https://token.example.test\n" in env

        override = InstanceCreateRequest(
            userId="override-user",
            displayName="云电脑-二号",
            connectorId="connector-2",
            connectorToken="connector-token-that-is-long-enough",
            yunworkApiKey="sk-test-secret-key",
            serverUrl="https://other.example.test",
            apiBaseUrl="https://other-token.example.test",
            authBaseUrl="https://other-token.example.test",
        )
        created_override = await manager.create(override)
        assert created_override["displayName"] == "云电脑-二号"
        env_override = (tmp_path / "users" / created_override["instanceId"] / "container.env").read_text(
            encoding="utf-8"
        )
        assert "AGENT_SERVER_URL=https://other.example.test\n" in env_override
        assert "YUNWORK_API_BASE_URL=https://other-token.example.test\n" in env_override

        unconfigured = InstanceManager(
            Settings(control_secret=SECRET, data_root=tmp_path / "empty-users"), docker
        )
        try:
            await unconfigured.create(bare)
        except CloudError as exc:
            assert exc.status_code == 422
        else:
            raise AssertionError("expected CloudError when origins are missing everywhere")

    asyncio.run(scenario())


def test_restart_recovers_state_from_metadata_and_docker(tmp_path):
    async def scenario():
        docker = FakeDocker()
        first_manager = InstanceManager(settings(tmp_path), docker)
        created = await first_manager.create(request("stable-user"))
        restarted_manager = InstanceManager(settings(tmp_path), docker)
        recovered = await restarted_manager.get(created["instanceId"])
        assert recovered["connectorId"] == "connector-1"
        assert recovered["phase"] == "running"
        assert recovered["instanceId"] == instance_id_for("stable-user", SECRET)

    asyncio.run(scenario())


class CrashLoopDocker(FakeDocker):
    """run 之后容器进入崩溃循环；Docker 实测会报 Running=true + Status=restarting。"""

    def __init__(self):
        super().__init__()
        self.tail_calls = []

    async def run(self, *, instance_id, container, env_file, data_dir):
        self.calls.append(("run", container, env_file, data_dir))
        self.containers[container] = ContainerState(
            exists=True, owned=True, running=True, status="restarting", exit_code=1, restart_count=3
        )

    async def tail_logs(self, container, *, lines=60):
        self.tail_calls.append(container)
        return "install: cannot change owner and permissions of '/user': Operation not permitted"


def test_crash_loop_reports_error_and_captures_container_logs_once(tmp_path, caplog):
    async def scenario():
        docker = CrashLoopDocker()
        manager = InstanceManager(settings(tmp_path), docker)
        created = await manager.create(request("crash-user"))
        assert created["phase"] == "error"
        assert "反复重启" in created["error"]
        assert "退出码 1" in created["error"]
        assert docker.tail_calls == [f"yunwork-{created['instanceId']}"]
        # 后续轮询状态不变，不重复抓容器日志
        again = await manager.get(created["instanceId"])
        assert again["phase"] == "error"
        assert len(docker.tail_calls) == 1

    with caplog.at_level("ERROR", logger="yunwork_cloud.service"):
        asyncio.run(scenario())
    assert "Operation not permitted" in caplog.text
    assert "exit_code=1" in caplog.text


def test_crash_loop_oscillation_is_error_and_log_capture_throttled(tmp_path):
    async def scenario():
        docker = CrashLoopDocker()
        manager = InstanceManager(settings(tmp_path), docker)
        created = await manager.create(request("oscillate-user"))
        container = f"yunwork-{created['instanceId']}"
        assert created["phase"] == "error"
        assert len(docker.tail_calls) == 1
        # 崩溃间隙 Docker 短暂报 running，随后又回到 restarting；60 秒内不重复抓日志
        docker.containers[container] = ContainerState(
            exists=True, owned=True, running=True, status="running", restart_count=4
        )
        assert (await manager.get(created["instanceId"]))["phase"] == "running"
        docker.containers[container] = ContainerState(
            exists=True, owned=True, running=True, status="restarting", exit_code=1, restart_count=4
        )
        again = await manager.get(created["instanceId"])
        assert again["phase"] == "error"
        assert "反复重启" in again["error"]
        assert len(docker.tail_calls) == 1

    asyncio.run(scenario())


def test_exited_container_reports_error_with_exit_code(tmp_path):
    async def scenario():
        docker = CrashLoopDocker()
        manager = InstanceManager(settings(tmp_path), docker)
        created = await manager.create(request("exit-user"))
        container = f"yunwork-{created['instanceId']}"
        docker.containers[container] = ContainerState(
            exists=True, owned=True, running=False, status="exited", exit_code=137, oom_killed=True
        )
        result = await manager.get(created["instanceId"])
        assert result["phase"] == "error"
        assert "退出码 137" in result["error"]

    asyncio.run(scenario())
