"""Read only upstream resource inventory and explicit metadata manifests."""

import asyncio
import base64
import binascii
import json
import os
import re
from pathlib import PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import quote

import httpx

GIT = "https://gitcode.com/zzx_2446/dsh-buddy-expert-hub-resource.git"
REGISTRY = "https://raw.githubusercontent.com/duhu2000/dsh-mcp-connector-registry/main/catalog.json"
LIMIT = 16 * 1024 * 1024

CONTENTS = (
    "https://gitcode.com/api/v5/repos/zzx_2446/dsh-buddy-expert-hub-resource/contents"
)
ICON_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
ICON_LIMIT = 1024 * 1024


def icon_type(path: str) -> str | None:
    """Restrict proxy reads to image paths inside the fixed public repository."""
    if not re.fullmatch(r"(?:experts|skills|connectors)/[^\s\\?#%]+", path) or any(
        part in ("", ".", "..") for part in path.split("/")
    ):
        return None
    return ICON_TYPES.get(PurePosixPath(path).suffix.lower())


def set_repo_icon(row: dict, path: str, objects: dict[str, str], commit: str) -> None:
    """Store a verified tree entry as an icon reference without fetching its blob."""
    if path in objects and icon_type(path):
        row["_repoIcon"] = {"path": path, "ref": commit}


async def load_icon(path: str, ref: str) -> bytes:
    """Read a bounded public icon through the GitCode contents API."""
    if not icon_type(path) or not re.fullmatch(r"[a-f0-9]{40}", ref):
        raise ValueError("Invalid icon reference")
    async with (
        asyncio.timeout(10),
        httpx.AsyncClient(timeout=5, trust_env=False) as client,
        client.stream(
            "GET", f"{CONTENTS}/{quote(path, safe='/')}", params={"ref": ref}
        ) as response,
    ):
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > 2 * ICON_LIMIT:
                raise ValueError("Icon response is too large")
    record = json.loads(data)
    if not isinstance(record, dict) or record.get("encoding") != "base64":
        raise ValueError("Icon content is unavailable")
    content = record.get("content")
    if not isinstance(content, str):
        raise TypeError("Invalid icon content")
    try:
        image = base64.b64decode("".join(content.split()), validate=True)
    except binascii.Error as exc:
        raise ValueError("Invalid icon content") from exc
    if not image or len(image) > ICON_LIMIT:
        raise ValueError("Invalid icon size")
    return image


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
        commit = (await git(directory, "rev-parse", "HEAD")).decode().strip()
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
            avatar = row.get("avatar")
            if isinstance(avatar, str):
                set_repo_icon(
                    row, f"experts/{slug}/{avatar.removeprefix('./')}", objects, commit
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
            for stem in ("_icon", "icon", "avatar"):
                for extension in ICON_TYPES:
                    set_repo_icon(
                        row, f"skills/{slug}/{stem}{extension}", objects, commit
                    )
                    if "_repoIcon" in row:
                        break
                if "_repoIcon" in row:
                    break
            entries.append(("skill", slug, row))
        if "connectors/connectors.json" in objects:
            catalog = json.loads(
                await git(directory, "show", "HEAD:connectors/connectors.json")
            )
            for kind, identifier, row in connectors(catalog):
                extension = row.get("iconExt")
                if isinstance(identifier, str) and isinstance(extension, str):
                    set_repo_icon(
                        row,
                        f"connectors/icons/{identifier}{extension}",
                        objects,
                        commit,
                    )
                entries.append((kind, identifier, row))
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
