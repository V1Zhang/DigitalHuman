"""Private FLUX.2 worker API carried over a local Unix socket."""

import asyncio
from io import BytesIO
import logging
import re

from aiohttp import web
from PIL import Image, ImageOps

from .model import FluxUnavailable


MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000
LOGGER = logging.getLogger(__name__)


def _generate_jpeg(generator, photo, age):
    try:
        with Image.open(BytesIO(photo), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise ValueError("Portrait too large")
            reference = ImageOps.exif_transpose(source).convert("RGB")
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise web.HTTPBadRequest() from exc

    output = BytesIO()
    generator.generate(reference, age).convert("RGB").save(output, format="JPEG", quality=92)
    return output.getvalue()


def create_app(generator):
    app = web.Application(client_max_size=MAX_IMAGE_BYTES + 1)
    in_flight = None

    def generation_finished(future):
        nonlocal in_flight
        in_flight = None
        if not future.cancelled():
            future.exception()

    async def create_portrait(request):
        nonlocal in_flight
        age = request.match_info["age"]
        if not re.fullmatch(r"[0-9]{1,3}", age) or not 1 <= int(age) <= 120:
            raise web.HTTPBadRequest()
        photo = await request.read()
        if in_flight is not None:
            raise web.HTTPTooManyRequests()
        try:
            in_flight = asyncio.get_running_loop().run_in_executor(
                None, _generate_jpeg, generator, photo, int(age),
            )
            in_flight.add_done_callback(generation_finished)
            result = await asyncio.shield(in_flight)
        except web.HTTPException:
            raise
        except FluxUnavailable:
            LOGGER.exception("FLUX.2 could not load its model")
            raise web.HTTPServiceUnavailable()
        except Exception:
            LOGGER.exception("FLUX.2 portrait generation failed")
            raise web.HTTPInternalServerError()

        return web.Response(
            body=result, content_type="image/jpeg", headers={"Cache-Control": "no-store"},
        )

    app.router.add_post("/portrait/{age}", create_portrait)
    return app
