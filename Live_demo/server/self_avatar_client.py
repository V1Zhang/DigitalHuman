"""Send avatar requests to the local FLUX.2 worker."""

import asyncio
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, UnixConnector


MAX_PORTRAIT_BYTES = 8 * 1024 * 1024


class SelfAvatarError(RuntimeError):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.code = code
        self.status = status


async def generate_self_avatar(socket_path: Path, photo: bytes, age: int) -> bytes:
    try:
        timeout = ClientTimeout(total=120, connect=3)
        async with ClientSession(connector=UnixConnector(path=str(socket_path)), timeout=timeout) as client:
            async with client.post(f"http://localhost/portrait/{age}", data=photo) as response:
                if response.status == 429:
                    raise SelfAvatarError("flux_busy", 429)
                if response.status == 503:
                    raise SelfAvatarError("flux_unavailable", 503)
                if response.status != 200 or response.content_type != "image/jpeg":
                    raise SelfAvatarError("flux_generation_failed", 502)
                result = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    result.extend(chunk)
                    if len(result) > MAX_PORTRAIT_BYTES:
                        raise SelfAvatarError("flux_generation_failed", 502)
                return bytes(result)
    except asyncio.TimeoutError as exc:
        raise SelfAvatarError("flux_timeout", 504) from exc
    except ClientError as exc:
        raise SelfAvatarError("flux_unavailable", 503) from exc
