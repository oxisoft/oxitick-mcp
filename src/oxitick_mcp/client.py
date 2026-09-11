"""HTTP client for the OxiTick personal API.

Thin on purpose. Every limit that matters — lists being read-only, one id per
write, the batch cap, hidden lists being invisible — is enforced by the server,
so this file is not where the safety lives. It is where the errors are turned
into sentences a model can act on.
"""

from __future__ import annotations

from typing import Any

import httpx

from .config import Config

MAX_BATCH_ITEMS = 25
"""Mirrors the server's cap. Checked here too so a caller gets a clear message
instead of a 400, but the server's copy is the one that is authoritative."""


class OxiTickError(Exception):
    """Something the assistant should tell the user about, in plain words.

    [status] carries the HTTP status when there was one, so a caller can branch
    on it instead of matching against the message — which would break the moment
    someone improves the wording.
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class Client:
    def __init__(self, config: Config, http: httpx.AsyncClient | None = None) -> None:
        self._config = config
        self._http = http or httpx.AsyncClient(
            base_url=f"{config.server_url}/api/v1/personal",
            # The header, and only ever the header. A credential in a query
            # string is written to the server's access log and to every proxy in
            # front of it — a leak that leaves no trace of having happened.
            headers={
                "Authorization": f"Bearer {config.token}",
                "User-Agent": "oxitick-mcp",
            },
            timeout=config.timeout,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        if self._config.read_only and method != "GET":
            # Belt to the server's braces: a read-only token would be refused
            # anyway, but OXITICK_READ_ONLY also covers a write-scoped token the
            # user wants to keep read-only for one client.
            raise OxiTickError(
                "This OxiTick connection is configured read-only, so nothing can be changed."
            )

        clean = {k: v for k, v in (params or {}).items() if v is not None}

        try:
            response = await self._http.request(method, path, params=clean, json=json)
        except httpx.TimeoutException:
            raise OxiTickError(
                "The OxiTick server did not respond in time. It may be starting up or unreachable."
            ) from None
        except httpx.HTTPError as error:
            raise OxiTickError(f"Could not reach the OxiTick server: {error}") from None

        if response.is_success:
            if not response.content:
                return None
            try:
                return response.json()
            except ValueError:
                raise OxiTickError(
                    "The OxiTick server sent a response that was not JSON."
                ) from None

        raise self._error_for(response)

    def _error_for(self, response: httpx.Response) -> OxiTickError:
        """Turn a refusal into something that says what to do next.

        Each message names the fix, because the model will otherwise retry the
        same call — which for 429 in particular makes the problem worse.

        Worded for either audience. Most of these reach a model, which relays
        them to a person; the credential ones also reach a person directly, in
        the setup wizard. So they say what to do rather than telling the reader
        to tell someone else — "ask the user to..." is nonsense when the user is
        the one reading it.
        """
        try:
            body = response.json()
            code = body.get("code", "")
            message = body.get("error", "")
        except ValueError:
            code, message = "", response.text[:200]

        status = response.status_code

        if status == 401:
            return OxiTickError(
                "The OxiTick app token is not valid — it may have been revoked. "
                "A new one can be created in OxiTick under Settings, Accounts.",
                status,
            )
        if status == 403:
            if code == "scope_insufficient":
                return OxiTickError(
                    f"This OxiTick token does not have permission for that. {message} "
                    "A token's scope cannot be widened — this needs a new token "
                    "created with wider access.",
                    status,
                )
            return OxiTickError(f"OxiTick refused that: {message}", status)
        if status == 404:
            # Deliberately ambiguous on the server's side, and repeated as such
            # here: a task can be absent, someone else's, deleted, or in a list
            # the user has hidden from assistants. Guessing which would be wrong
            # as often as right.
            return OxiTickError(
                "Not found. It may not exist, may have been deleted, or may be in a "
                "list the user has hidden from apps and AI assistants.",
                status,
            )
        if status == 429:
            wait = response.headers.get("Retry-After", "a few")
            return OxiTickError(
                f"Too many OxiTick requests. Wait {wait} seconds before trying again, "
                "and make fewer, larger calls.",
                status,
            )
        if status == 503 and code == "app_api_disabled":
            return OxiTickError(
                "App tokens are switched off on this OxiTick server by its administrator. "
                "Nothing is wrong with the token; it will work again if they turn it back on.",
                status,
            )
        detail = message or response.text[:200]
        return OxiTickError(f"OxiTick returned {status}: {detail}", status)

    # --- reads ---------------------------------------------------------------

    async def token_info(self) -> Any:
        """What this token may do, from the server rather than by guesswork."""
        return await self.request("GET", "/me")

    async def lists(self, include_archived: bool = False) -> Any:
        return await self.request(
            "GET", "/lists", params={"include_archived": _flag(include_archived)}
        )

    async def get_list(self, list_id: str) -> Any:
        return await self.request("GET", f"/lists/{list_id}")

    async def list_items(self, list_id: str, **filters: Any) -> Any:
        return await self.request("GET", f"/lists/{list_id}/items", params=filters)

    async def search(self, **filters: Any) -> Any:
        return await self.request("GET", "/items", params=filters)

    async def get_item(self, item_id: str) -> Any:
        return await self.request("GET", f"/items/{item_id}")

    async def tags(self, list_id: str | None = None) -> Any:
        """The catalogue. Read-only on the server: nothing here creates a tag."""
        return await self.request("GET", "/tags", params={"list_id": list_id})

    # --- writes --------------------------------------------------------------

    async def create_item(self, list_id: str, **fields: Any) -> Any:
        return await self.request("POST", f"/lists/{list_id}/items", json=_present(fields))

    async def update_item(self, item_id: str, **fields: Any) -> Any:
        body = _present(fields)
        if not body:
            raise OxiTickError("Nothing to change — say which field to update.")
        return await self.request("PATCH", f"/items/{item_id}", json=body)

    def _completion_body(self, completed: bool) -> dict[str, Any]:
        # The zone lets the server put a repeating task's next occurrence on
        # the user's calendar day, not the server's.
        body: dict[str, Any] = {"completed": completed}
        if self._config.timezone:
            body["tz"] = self._config.timezone
        return body

    async def set_item_completion(self, item_id: str, completed: bool) -> Any:
        return await self.request(
            "POST", f"/items/{item_id}/completion", json=self._completion_body(completed)
        )

    async def set_items_completion(self, ids: list[str], completed: bool) -> Any:
        if not ids:
            raise OxiTickError("No task ids given.")
        if len(ids) > MAX_BATCH_ITEMS:
            raise OxiTickError(
                f"{len(ids)} tasks is too many for one call — at most {MAX_BATCH_ITEMS}. "
                "Split it, and check with the user first if this is more than they expected."
            )
        return await self.request(
            "POST", "/items/completion", json={"ids": ids, **self._completion_body(completed)}
        )

    async def create_subitem(self, item_id: str, title: str) -> Any:
        return await self.request("POST", f"/items/{item_id}/subitems", json={"title": title})

    async def set_subitem_completion(self, subitem_id: str, completed: bool) -> Any:
        return await self.request(
            "POST", f"/subitems/{subitem_id}/completion", json={"completed": completed}
        )

    async def delete_item(self, item_id: str) -> Any:
        return await self.request("DELETE", f"/items/{item_id}")

    # --- tags ----------------------------------------------------------------
    # Both are edits to the task and need the write scope. Neither can create a
    # tag: an unknown name is a 404 from the server, relayed as such.

    async def tag_item(
        self, item_id: str, *, tag_id: str | None = None, name: str | None = None
    ) -> Any:
        body = _present({"tag_id": tag_id, "name": name})
        if not body:
            raise OxiTickError("Name the tag — by tag_id or by name.")
        return await self.request("POST", f"/items/{item_id}/tags", json=body)

    async def untag_item(self, item_id: str, tag_id: str) -> Any:
        # DELETE on the link, not on the tag. The tag definition has no
        # delete route on this API at any scope.
        return await self.request("DELETE", f"/items/{item_id}/tags/{tag_id}")


def _flag(value: bool) -> str | None:
    """Only send a boolean query parameter when it is true.

    The server's defaults are the safe ones, and an explicit "false" is just
    noise in a log.
    """
    return "true" if value else None


def _present(fields: dict[str, Any]) -> dict[str, Any]:
    """Drop unset fields.

    A PATCH names only what changes; sending `null` for everything else would
    blank a note the assistant never looked at.
    """
    return {k: v for k, v in fields.items() if v is not None}
