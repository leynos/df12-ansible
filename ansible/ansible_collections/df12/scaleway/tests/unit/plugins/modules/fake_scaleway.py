"""A stateful stand-in for the parts of the Scaleway API the module uses.

A volume in transition finishes when it is read more than ``reads_until_ready``
times. The default finishes on the first read, so the module never sleeps.
"""

from __future__ import annotations

import http.server
import json
import typing as typ
import urllib.parse

TOKEN = "fake-token"  # ruff: ignore[hardcoded-password-string] - fixture value.
BLOCK = "/block/v1/zones/fr-par-1/volumes"
SERVERS = "/instance/v1/zones/fr-par-1/servers/"

type Json = dict[str, typ.Any]


class FakeScaleway(http.server.ThreadingHTTPServer):
    """Hold volumes and record every request that is not a read."""

    def __init__(self) -> None:
        """Start with no volumes, on a free port."""
        super().__init__(("127.0.0.1", 0), _Handler)
        self.volumes: dict[str, Json] = {}
        self.changes: list[tuple[str, Json]] = []
        self.reads_until_ready = 0
        self.refuse_attach = False
        self.garble = False
        self.listing: Json | None = None

    @property
    def url(self) -> str:
        """The base URL."""
        return f"http://127.0.0.1:{self.server_address[1]}"

    def add_volume(self, name: str, **fields: object) -> Json:
        """Store a volume that already exists.

        Returns
        -------
        dict[str, Any]
            The stored volume.
        """
        volume: Json = {
            "id": f"volume-{len(self.volumes)}",
            "name": name,
            "size": 10_000_000_000,
            "project_id": "project-1",
            "status": "available",
            "references": [],
            **fields,
        }
        self.volumes[volume["id"]] = volume
        return volume


class _Handler(http.server.BaseHTTPRequestHandler):
    """Answer requests from the server's state."""

    server: FakeScaleway

    def do_GET(self) -> None:
        """List volumes, or advance one's state and return it."""
        if not self._is_authorized():
            return
        url = urllib.parse.urlsplit(self.path)
        if url.path == BLOCK:
            self._list(dict(urllib.parse.parse_qsl(url.query)))
            return
        volume = self.server.volumes[url.path.removeprefix(f"{BLOCK}/")]
        self._advance(volume)
        self._answer(200, volume)

    def do_POST(self) -> None:
        """Create a volume or attach one."""
        if not self._is_authorized():
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.changes.append((self.path, body))
        if self.path == BLOCK:
            fields = {key: body[key] for key in ("project_id", "perf_iops", "tags")}
            volume = self.server.add_volume(
                body["name"],
                size=body["from_empty"]["size"],
                status="creating",
                **fields,
            )
            self._answer(200, volume)
            return
        self._attach(body)

    def send_error(
        self, code: int, message: str | None = None, explain: str | None = None
    ) -> None:
        """Record and refuse a method that has no handler, such as DELETE."""
        self.server.changes.append((f"{self.command} {self.path}", {}))
        super().send_error(code, message, explain)

    def _attach(self, body: Json) -> None:
        """Attach an available volume, or refuse as the API does."""
        volume = self.server.volumes[body["volume_id"]]
        if self.server.refuse_attach or volume["status"] != "available":
            self._answer(400, {"message": "volume cannot be attached"})
            return
        server_id = self.path.removeprefix(SERVERS).removesuffix("/attach-volume")
        volume["status"] = "updating"
        reference = {"product_resource_id": server_id, "status": "attaching"}
        volume["references"] = [reference]
        self._answer(200, {"server": {"id": server_id}})

    def _advance(self, volume: Json) -> None:
        """Finish a transition once it has been read often enough."""
        final = {"creating": "available", "updating": "in_use"}
        if volume["status"] not in final:
            return
        volume["reads"] = volume.get("reads", 0) + 1
        if volume["reads"] > self.server.reads_until_ready:
            volume["status"] = final[volume["status"]]
            volume["reads"] = 0
            for reference in volume["references"]:
                reference["status"] = "attached"

    def _list(self, query: dict[str, str]) -> None:
        """Return one page of the project's volumes, or the scripted listing."""
        if self.server.listing is not None:
            self._answer(200, self.server.listing)
            return
        owned = [
            volume
            for volume in self.server.volumes.values()
            if volume["project_id"] == query["project_id"]
        ]
        size = int(query["page_size"])
        start = (int(query["page"]) - 1) * size
        page = owned[start : start + size]
        self._answer(200, {"volumes": page, "total_count": len(owned)})

    def _is_authorized(self) -> bool:
        """Refuse a request without the expected token.

        Returns
        -------
        bool
            Whether the request may proceed.
        """
        if self.headers.get("X-Auth-Token") == TOKEN:
            return True
        self._answer(401, {"message": "authentication is denied"})
        return False

    def _answer(self, status: int, body: Json) -> None:
        """Send a JSON response."""
        payload = b"<html>" if self.server.garble else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # ruff: ignore[builtin-argument-shadowing] - inherited name.
        """Keep test output quiet."""
