"""Read committed chat text from the original DSH v4 session log."""

import io
import json
from pathlib import Path

from zstandard import ZstdDecompressor

from ...domain.definitions import fingerprint


def read_timeline(home: Path, native_id: str, session_id: str) -> list[dict]:
    """Read one validated native session and project its messages in log order."""
    if not native_id or Path(native_id).name != native_id or native_id in {".", ".."}:
        raise ValueError("Invalid DSH session identifier")
    root = (home / "sessions").resolve()
    if not root.is_dir():
        return []
    for workspace in root.iterdir():
        path = workspace / native_id / "session.v4.jsonl.zstd"
        if not path.is_file() or not path.resolve().is_relative_to(root):
            continue
        with path.open("rb") as compressed, ZstdDecompressor().stream_reader(
            compressed, read_across_frames=True
        ) as reader, io.TextIOWrapper(reader, encoding="utf-8") as stream:
            header = json.loads(next(stream, "{}"))
            if header.get("type") != "session" or header.get("id") != native_id:
                continue
            items = []
            for line in stream:
                # The desktop may still be appending the final record.
                if not line.endswith("\n"):
                    break
                event = json.loads(line)
                kind = event.get("type")
                if kind not in {"user/message", "assistant/message"}:
                    continue
                role = kind.split("/", 1)[0]
                message = event["data"] if role == "user" else event["data"]["message"]
                if role == "user" and (message.get("source") or {}).get("kind") == "runtime-context":
                    continue
                blocks = message.get("content", [])
                body = blocks if isinstance(blocks, str) else "".join(
                    block["text"] for block in blocks
                    if isinstance(block, dict) and block.get("type") == "text"
                    and isinstance(block.get("text"), str)
                )
                if not body:
                    continue
                source = {"runtime": "dsh-acp", "nativeSessionId": native_id, "event": kind}
                content = {"kind": "markdown", "format": "markdown", "text": body}
                items.append({
                    "id": fingerprint([session_id, native_id, event["seq"]]),
                    "sessionId": session_id, "type": "message", "role": role,
                    "status": "done", "content": content, "source": source,
                    "orderSeq": len(items) + 1, "revision": 1,
                    "contentHash": "sha256:" + fingerprint(
                        {"type": "message", "role": role, "status": "done",
                         "content": content, "source": source}
                    ),
                })
            return items
    return []
