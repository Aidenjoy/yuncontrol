"""Read only upstream resource inventory and explicit metadata manifests."""

import asyncio
import json
import os
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote

import httpx

GIT = "https://gitcode.com/zzx_2446/dsh-buddy-expert-hub-resource.git"
REGISTRY = "https://raw.githubusercontent.com/duhu2000/dsh-mcp-connector-registry/main/catalog.json"
LIMIT = 16 * 1024 * 1024


async def git(directory: str, *args: str, stdin: bytes | None = None) -> bytes:
    """Run a fixed Git command with bounded wait and no interactive login."""
    proc = await asyncio.create_subprocess_exec(
        "git",
        "-c",
        "credential.helper=",
        "-C",
        directory,
        *args,
        stdin=asyncio.subprocess.PIPE
        if stdin is not None
        else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={
            "PATH": os.defpath,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(stdin), 45)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    if proc.returncode or len(output) > LIMIT:
        raise ValueError("GitCode metadata command failed")
    return output


def connectors(document):
    """Extract connector entries from the upstream directory envelope."""
    rows = document.get("connectors") if isinstance(document, dict) else document
    if not isinstance(rows, list):
        raise TypeError("Invalid connectors directory")
    return [("connector", row.get("id"), row) for row in rows if isinstance(row, dict)]


async def gitcode():
    """Read the tree and manifest blobs without checking out resource bodies."""
    with TemporaryDirectory() as directory:
        await git(
            directory,
            "clone",
            "--depth=1",
            "--filter=blob:none",
            "--no-checkout",
            GIT,
            ".",
        )
        branch = (
            (await git(directory, "symbolic-ref", "--short", "HEAD")).decode().strip()
        )
        tree = (await git(directory, "ls-tree", "-rz", "HEAD")).decode()
        objects = {}
        for entry in tree.split("\0"):
            if entry:
                header, path = entry.split("\t", 1)
                mode, object_type, oid = header.split()
                if mode == "100644" and object_type == "blob":
                    objects[path] = oid
        entries = []
        manifests = sorted(
            p
            for p in objects
            if re.fullmatch(r"experts/[^/]+/\.buddy-hub-plugin/plugin\.json", p)
        )
        skill_dirs = sorted(
            p.split("/")[1]
            for p in objects
            if re.fullmatch(r"skills/[^/]+/SKILL\.md", p)
        )
        metadata_names = ("_skillhub_meta.json", "_meta.json", "skill_manifest.json")
        skill_manifests = {
            slug: next(
                (
                    f"skills/{slug}/{name}"
                    for name in metadata_names
                    if f"skills/{slug}/{name}" in objects
                ),
                None,
            )
            for slug in skill_dirs
        }
        wanted = set(manifests) | {p for p in skill_manifests.values() if p}
        if "connectors/connectors.json" in objects:
            wanted.add("connectors/connectors.json")
        if wanted:
            await git(
                directory,
                "-c",
                "fetch.negotiationAlgorithm=noop",
                "fetch",
                "origin",
                "--no-tags",
                "--no-write-fetch-head",
                "--recurse-submodules=no",
                "--filter=blob:none",
                "--stdin",
                stdin=("\n".join(sorted({objects[p] for p in wanted})) + "\n").encode(),
            )
        for path in manifests:
            slug = path.split("/")[1]
            row = json.loads(await git(directory, "show", f"HEAD:{path}"))
            row["address"] = (
                f"{GIT.removesuffix('.git')}/tree/{quote(branch, safe='')}/experts/{quote(slug, safe='')}"
            )
            entries.append(
                ("team" if row.get("expertType") == "team" else "expert", slug, row)
            )
        for slug in skill_dirs:
            path = skill_manifests[slug]
            row = (
                json.loads(await git(directory, "show", f"HEAD:{path}")) if path else {}
            )
            row.setdefault("name", slug)
            row["address"] = (
                f"{GIT.removesuffix('.git')}/tree/{quote(branch, safe='')}/skills/{quote(slug, safe='')}"
            )
            entries.append(("skill", slug, row))
        if "connectors/connectors.json" in objects:
            entries.extend(
                connectors(
                    json.loads(
                        await git(directory, "show", "HEAD:connectors/connectors.json")
                    )
                )
            )
        return entries


async def github():
    """Stream the fixed public catalog with no redirects or endpoint probing."""
    async with (
        httpx.AsyncClient(timeout=20, trust_env=False) as client,
        client.stream("GET", REGISTRY) as response,
    ):
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > LIMIT:
                raise ValueError("Connector catalog exceeds size limit")
    return connectors(json.loads(data))
