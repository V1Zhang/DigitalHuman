import asyncio
import json
import os
import time
from pathlib import Path

from aiohttp import BodyPartReader, web

from choice.avatar_profiles import avatar_profiles, get_avatar_profile
from choice.orchestrator import ChoiceConflict
from server.camera_capture_manager import (
    MAX_UPLOAD_BYTES,
    CameraCaptureError,
)
from server.self_avatar_client import SelfAvatarError
from server.session_manager import session_manager
from server.ssvep_trials import SsvepTrials
from llm_registry import api_key, public_options, resolve
from utils.logger import logger


VALID_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_AVATAR_ROOT = PROJECT_ROOT / "data" / "avatars"
DEFAULT_ASSET_AVATAR_ROOT = PROJECT_ROOT / "assets" / "avatars"

ASSET_AVATAR_DISPLAY = {
    "avatar1": {
        "name": "角色 1",
        "description": "董卿音色数字人",
    },
    "avatar2": {
        "name": "角色 2",
        "description": "女性音色数字人",
    },
    "avatar3": {
        "name": "角色 3",
        "description": "女性音色数字人",
    },
    "avatar4": {
        "name": "角色 4",
        "description": "撒贝宁音色数字人",
    },
    "avatar5": {
        "name": "角色 5",
        "description": "撒贝宁音色数字人",
    },
    "avatar6": {
        "name": "角色 6",
        "description": "撒贝宁增强音色数字人",
    },
    "avatar7": {
        "name": "角色 7",
        "description": "静音微呼吸数字人",
    },
}

HISTORY_AVATAR_DISPLAY = {
    "Huo_Qubing": "霍去病",
    "Li_Bai": "李白",
    "Li_Shimin": "唐太宗李世民",
    "Tao_Yuanming": "陶渊明",
    "Wu_Zetian": "武则天",
    "Xie_Lingyun": "谢灵运",
    "Zhu_Geliang": "诸葛亮",
    "Zu_Ti": "祖逖",
}


def json_ok(data=None):
    body = {"code": 0, "msg": "ok"}
    if data is not None:
        body["data"] = data
    return web.Response(content_type="application/json", text=json.dumps(body))


def json_error(msg: str, code: int = -1, status: int = 200, data=None):
    body = {"code": code, "msg": str(msg)}
    if data is not None:
        body["data"] = data
    return web.Response(
        status=status,
        content_type="application/json",
        text=json.dumps(body),
    )


def parse_json_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off", ""}:
            return False
    raise ValueError("boolean field must be true or false")


def get_session(request, sessionid: str):
    return session_manager.get_session(sessionid)


def resolve_choice_graph_id(avatar_session, params: dict) -> str:
    """Keep the registered avatar graph authoritative over stale browser assets."""
    configured = getattr(avatar_session.opt, "choice_graph_id", "")
    if configured:
        return configured
    requested = params.get("graph_id") or params.get("tree_id")
    if requested:
        return requested
    return getattr(avatar_session.opt, "choice_tree_id", "daily_chat")


def resolve_avatar_root() -> Path:
    env_root = os.environ.get("LIVETALKING_AVATAR_ROOT")
    candidates = []
    if env_root:
        candidates.append(Path(env_root))
    candidates.append(DEFAULT_AVATAR_ROOT)
    candidates.append(Path("data/avatars"))

    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return DEFAULT_AVATAR_ROOT


def natural_sort_key(value: str):
    parts = []
    current = ""
    current_is_digit = None
    for ch in value:
        is_digit = ch.isdigit()
        if current_is_digit is None or current_is_digit == is_digit:
            current += ch
        else:
            parts.append(int(current) if current_is_digit else current.lower())
            current = ch
        current_is_digit = is_digit
    if current:
        parts.append(int(current) if current_is_digit else current.lower())
    return parts


def build_preview_url(image_path: Path, avatar_root: Path) -> str:
    relative_path = image_path.relative_to(avatar_root).as_posix()
    return f"/avatar-data/{relative_path}"


def build_asset_preview_url(image_path: Path, avatar_root: Path) -> str:
    relative_path = image_path.relative_to(avatar_root).as_posix()
    return f"/avatar-assets/{relative_path}"


def list_history_asset_avatars(runtime_model: str = "") -> list[dict]:
    history_root = DEFAULT_ASSET_AVATAR_ROOT / "history"
    if not history_root.is_dir():
        return []
    result = []
    for image_path in sorted(
        [
            item
            for item in history_root.iterdir()
            if item.is_file() and item.suffix.lower() in VALID_IMAGE_EXTENSIONS
        ],
        key=lambda item: natural_sort_key(item.stem),
    ):
        name = HISTORY_AVATAR_DISPLAY.get(image_path.stem, image_path.stem)
        profile_ready = get_avatar_profile(image_path.stem, enabled_only=True) is not None
        available = runtime_model == "avatarforcing" and profile_ready
        result.append(
            {
                "id": image_path.stem,
                "name": name,
                "description": "史境寻声历史人物",
                "image": build_asset_preview_url(image_path, DEFAULT_ASSET_AVATAR_ROOT),
                "available": available,
                "reason": None if available else (
                    "请使用 AvatarForcing 模型运行" if runtime_model != "avatarforcing"
                    else "历史人物音色或模型资源尚未就绪"
                ),
                "history_avatar": True,
                "graph_id": "zhuge_liang" if image_path.stem == "Zhu_Geliang" else "daily_chat",
            }
        )
    return result


def pick_avatar_preview(avatar_dir: Path, avatar_root: Path):
    search_dirs = [
        avatar_dir / "preview",
        avatar_dir / "full_imgs",
        avatar_dir / "face_imgs",
        avatar_dir,
    ]
    for search_dir in search_dirs:
        if not search_dir.is_dir():
            continue
        image_files = sorted(
            [
                item
                for item in search_dir.iterdir()
                if item.is_file() and item.suffix.lower() in VALID_IMAGE_EXTENSIONS
            ],
            key=lambda item: natural_sort_key(item.name),
        )
        if image_files:
            return build_preview_url(image_files[0], avatar_root)
    return None


async def list_avatars(request):
    try:
        runtime_model = request.app.get("runtime_model", "")
        configured = avatar_profiles.list(model=runtime_model, enabled_only=True)
        if configured:
            avatars = []
            if runtime_model == "avatarforcing":
                avatars.append(
                    {
                        "id": "avatarforcing_camera",
                        "name": "自拍或上传图片",
                        "description": "拍摄或上传一张正面人像，使用离线男声或女声进行选项对话",
                        "image": None,
                        "available": True,
                        "camera_capture": True,
                        "graph_id": "daily_chat",
                    }
                )
            for profile in configured:
                preview_path = Path(profile.get("preview_image_path", ""))
                history_avatar = (DEFAULT_ASSET_AVATAR_ROOT / "history" / f"{profile['avatar_id']}.png").is_file()
                available = preview_path.is_file() and Path(
                    profile.get("reference_image_path", "")
                ).is_file() and Path(profile.get("voice", {}).get("ref_file_path", "")).is_file()
                avatars.append(
                    {
                        "id": profile["avatar_id"],
                        "name": HISTORY_AVATAR_DISPLAY.get(profile["avatar_id"], profile.get("display_name", profile["avatar_id"])),
                        "description": profile.get("description", "数字人角色"),
                        "image": f"/api/avatar-preview/{profile['avatar_id']}" if preview_path.is_file() else None,
                        "available": available,
                        "reason": None if available else "角色资源尚未就绪",
                        "graph_id": profile.get("choice", {}).get("graph_id"),
                        "history_avatar": history_avatar,
                    }
                )
            return json_ok(data={"avatars": avatars, "source": "avatar_profiles"})

        asset_root = DEFAULT_ASSET_AVATAR_ROOT
        if asset_root.exists():
            asset_images = sorted(
                [
                    item
                    for item in asset_root.iterdir()
                    if item.is_file() and item.suffix.lower() in VALID_IMAGE_EXTENSIONS
                ],
                key=lambda item: natural_sort_key(item.stem),
            )
            if asset_images:
                avatars = []
                for index, image_path in enumerate(asset_images, start=1):
                    display = ASSET_AVATAR_DISPLAY.get(image_path.stem, {})
                    avatars.append(
                        {
                            "id": image_path.stem,
                            "name": display.get("name", image_path.stem),
                            "description": display.get("description", f"EchoMimicV3 数字人角色 {index}"),
                            "image": build_asset_preview_url(image_path, asset_root),
                        }
                    )
                avatars.extend(list_history_asset_avatars(runtime_model))
                return json_ok(data={"avatars": avatars, "avatar_root": str(asset_root.resolve())})

        avatar_root = resolve_avatar_root()
        if not avatar_root.exists():
            return json_ok(data={"avatars": [], "avatar_root": str(avatar_root)})

        avatar_dirs = sorted(
            [item for item in avatar_root.iterdir() if item.is_dir()],
            key=lambda item: natural_sort_key(item.name),
        )

        avatars = []
        for index, avatar_dir in enumerate(avatar_dirs, start=1):
            avatars.append(
                {
                    "id": avatar_dir.name,
                    "name": avatar_dir.name,
                    "description": f"数字人角色 {index}",
                    "image": pick_avatar_preview(avatar_dir, avatar_root),
                }
            )

        avatars.extend(list_history_asset_avatars(runtime_model))
        return json_ok(data={"avatars": avatars, "avatar_root": str(avatar_root)})
    except Exception as exc:
        logger.exception("list_avatars exception:")
        return json_error(str(exc))


async def avatar_preview(request):
    avatar_id = request.match_info.get("avatar_id", "")
    profile = get_avatar_profile(avatar_id, enabled_only=True)
    if not profile:
        raise web.HTTPNotFound()
    path = Path(profile.get("preview_image_path", ""))
    if not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path)


async def list_sessions(request):
    try:
        sessions = session_manager.list_sessions()
        return json_ok(
            data={
                "sessions": sessions,
                "active_sessionid": session_manager.latest_ready_sessionid(),
            }
        )
    except Exception as exc:
        logger.exception("list_sessions exception:")
        return json_error(str(exc))


async def list_llm_options(request):
    try:
        return json_ok(data=public_options())
    except Exception as exc:
        logger.exception("list_llm_options exception:")
        return json_error(str(exc), status=500)


async def update_llm_settings(request):
    """在已经建立的会话上实时切换「是否接入大模型」以及所选模型。

    会话创建时的 opt 是运行期可变的，llm.py 每次请求都会重新读取
    opt.llm_enabled / opt.llm_provider / opt.llm_model，所以这里改完立刻生效，
    不需要重新建立 WebRTC 连接。
    """
    try:
        params = await request.json()
    except Exception:
        return json_error("invalid json")

    sessionid = str(params.get("sessionid", "")).strip()
    avatar_session = get_session(request, sessionid)
    if avatar_session is None:
        return json_error("session not found")

    if getattr(avatar_session.opt, "conversation_mode", "") == "offline_choice_only":
        avatar_session.opt.llm_enabled = False
        return json_error("offline_choice_only")

    try:
        enabled = parse_json_bool(
            params.get("enabled"), getattr(avatar_session.opt, "llm_enabled", False)
        )
    except ValueError as exc:
        return json_error(str(exc))

    try:
        provider, model_config = resolve(params.get("provider"), params.get("model"))
    except ValueError as exc:
        return json_error(str(exc))

    provider_id = str(provider.get("id", "")).strip()
    model_id = str(model_config.get("id", "")).strip()
    if not provider_id or not model_id:
        return json_error("invalid llm provider/model")

    if enabled and not api_key(provider_id):
        return json_error("llm_key_missing")

    avatar_session.opt.llm_enabled = enabled
    avatar_session.opt.llm_provider = provider_id
    avatar_session.opt.llm_model = model_id
    logger.info(
        "llm settings updated sessionid=%s enabled=%s provider=%s model=%s",
        sessionid,
        enabled,
        provider_id,
        model_id,
    )
    return json_ok(
        data={"enabled": enabled, "provider": provider_id, "model": model_id}
    )


async def human(request):
    try:
        params = await request.json()
        sessionid = params.get("sessionid", "")
        logger.info(
            "human request type=%s sessionid=%s text_len=%d interrupt=%s",
            params.get("type"),
            sessionid,
            len(params.get("text", "")),
            parse_json_bool(params.get("interrupt"), False),
        )
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            logger.warning("human request rejected: session not found, sessionid=%s", sessionid)
            return json_error("session not found")
        if getattr(avatar_session.opt, "conversation_mode", "") == "offline_choice_only":
            return json_error("offline_choice_only")

        if params["type"] == "chat" and not getattr(
            avatar_session.opt, "llm_enabled", False
        ):
            return json_error("llm_disabled")

        if parse_json_bool(params.get("interrupt"), False):
            avatar_session.flush_talk(reason="human_interrupt")

        datainfo = {}
        if params.get("tts"):
            datainfo["tts"] = params.get("tts")

        if params["type"] == "echo":
            avatar_session.put_msg_txt(params["text"], datainfo)
        elif params["type"] == "chat":
            llm_response = request.app.get("llm_response")
            if llm_response:
                asyncio.get_event_loop().run_in_executor(
                    None, llm_response, params["text"], avatar_session, datainfo
                )

        return json_ok()
    except Exception as exc:
        logger.exception("human route exception:")
        return json_error(str(exc))


async def interrupt_talk(request):
    try:
        params = await request.json()
        sessionid = params.get("sessionid", "")
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        old_playback_id = avatar_session.current_playback_token()
        playback_id = avatar_session.flush_talk(reason=params.get("reason", "user_stop"))
        return json_ok(data={"playback_id": playback_id, "interrupted_playback_id": old_playback_id})
    except Exception as exc:
        logger.exception("interrupt_talk exception:")
        return json_error(str(exc))


async def humanaudio(request):
    try:
        form = await request.post()
        sessionid = str(form.get("sessionid", ""))
        fileobj = form["file"]
        filebytes = fileobj.file.read()

        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        if getattr(avatar_session.opt, "conversation_mode", "") == "offline_choice_only":
            return json_error("offline_choice_only")
        avatar_session.put_audio_file(filebytes, {})
        return json_ok()
    except Exception as exc:
        logger.exception("humanaudio exception:")
        return json_error(str(exc))


async def set_audiotype(request):
    try:
        params = await request.json()
        sessionid = params.get("sessionid", "")
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        avatar_session.set_custom_state(params["audiotype"])
        return json_ok()
    except Exception as exc:
        logger.exception("set_audiotype exception:")
        return json_error(str(exc))


async def record(request):
    try:
        params = await request.json()
        sessionid = params.get("sessionid", "")
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        if params["type"] == "start_record":
            avatar_session.start_recording()
        elif params["type"] == "end_record":
            avatar_session.stop_recording()
        return json_ok()
    except Exception as exc:
        logger.exception("record exception:")
        return json_error(str(exc))


async def is_speaking(request):
    params = await request.json()
    sessionid = params.get("sessionid", "")
    avatar_session = get_session(request, sessionid)
    if avatar_session is None:
        return json_error("session not found")
    return json_ok(data=avatar_session.is_speaking())


async def choice_init(request):
    try:
        params = await request.json()
        sessionid = params.get("sessionid", "")
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        tree_id = resolve_choice_graph_id(avatar_session, params)
        requested_tree_id = params.get("graph_id") or params.get("tree_id")
        if requested_tree_id and requested_tree_id != tree_id:
            logger.info(
                "choice init ignored stale client graph sessionid=%s requested=%s configured=%s",
                sessionid,
                requested_tree_id,
                tree_id,
            )
        orchestrator = request.app.get("choice_orchestrator")
        if orchestrator is None:
            return json_error("choice orchestrator not configured")
        payload = orchestrator.init_session(
            avatar_session,
            tree_id,
            speak_greeting=parse_json_bool(params.get("speak_greeting"), False),
        )
        request.app["ssvep_trials"].choice_changed(str(sessionid))
        return json_ok(data=payload)
    except Exception as exc:
        logger.exception("choice_init exception:")
        return json_error(str(exc))


async def choice_select(request):
    try:
        params = await request.json()
        sessionid = params.get("sessionid", "")
        choice_id = params.get("choice_id", "")
        logger.info("choice select request sessionid=%s choice_id=%s", sessionid, choice_id)
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            logger.warning("choice select rejected: session not found, sessionid=%s", sessionid)
            return json_error("session not found")
        orchestrator = request.app.get("choice_orchestrator")
        if orchestrator is None:
            return json_error("choice orchestrator not configured")
        trials = request.app["ssvep_trials"]
        if "ssvep_token" in params or "ssvep_trial_id" in params:
            state = orchestrator.get_state(avatar_session)
            if not trials.can_select(str(sessionid), params.get("ssvep_token"),
                                     params.get("ssvep_trial_id"), choice_id, state,
                                     avatar_session.is_speaking()):
                raise ChoiceConflict("ssvep_trial_expired", state)
        payload = orchestrator.select_choice(
            avatar_session,
            choice_id=choice_id,
            interrupt=parse_json_bool(params.get("interrupt"), True),
            client_seq=(int(params["client_seq"]) if params.get("client_seq") is not None else None),
            expected_state_version=(
                int(params["expected_state_version"])
                if params.get("expected_state_version") is not None
                else None
            ),
        )
        if payload.get("selected_choice_id") == choice_id:
            trials.choice_changed(str(sessionid))
        return json_ok(data=payload)
    except ChoiceConflict as exc:
        logger.info("choice_select conflict: %s", exc)
        return json_error(str(exc), code=409, status=409, data=exc.current_state)
    except Exception as exc:
        logger.exception("choice_select exception:")
        return json_error(str(exc))


async def choice_state(request):
    try:
        params = await request.json()
        sessionid = params.get("sessionid", "")
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        orchestrator = request.app.get("choice_orchestrator")
        if orchestrator is None:
            return json_error("choice orchestrator not configured")
        payload = orchestrator.get_state(avatar_session)
        config = request.app["ssvep_trials"].config(str(sessionid), avatar_session.is_speaking())
        if config is not None:
            payload["ssvep_trial"] = config
        return json_ok(data=payload)
    except Exception as exc:
        logger.exception("choice_state exception:")
        return json_error(str(exc))


async def choice_reset(request):
    try:
        params = await request.json()
        sessionid = params.get("sessionid", "")
        avatar_session = get_session(request, sessionid)
        if avatar_session is None:
            return json_error("session not found")
        orchestrator = request.app.get("choice_orchestrator")
        if orchestrator is None:
            return json_error("choice orchestrator not configured")
        avatar_session.flush_talk(reason="choice_reset")
        payload = orchestrator.reset_session(avatar_session)
        request.app["ssvep_trials"].choice_changed(str(sessionid))
        return json_ok(data=payload)
    except Exception as exc:
        logger.exception("choice_reset exception:")
        return json_error(str(exc))


async def ssvep_config(request):
    try:
        params = await request.json()
        sessionid = str(params["sessionid"])
        trials = request.app["ssvep_trials"]
        if "stop_token" in params:
            trials.stop(sessionid, params["stop_token"])
            return json_ok(data={})
        if get_session(request, sessionid) is None:
            return json_error("session not found", status=404)
        config = trials.start(sessionid, float(params["window"]), float(params["latency"]))
        return json_ok(data=config)
    except (KeyError, TypeError, ValueError) as exc:
        return json_error(str(exc), status=400)


async def ssvep_epoch(request):
    try:
        params = await request.json()
        sessionid = str(params["sessionid"])
        avatar = get_session(request, sessionid)
        if avatar is None:
            return json_error("session not found", status=404)
        state = request.app["choice_orchestrator"].get_state(avatar)
        published = request.app["ssvep_trials"].publish(
            sessionid, state, avatar.is_speaking(), params,
        )
        return json_ok(data={"published": published})
    except (KeyError, TypeError, ValueError) as exc:
        return json_error(str(exc), status=400)


async def ssvep_poll(request):
    try:
        params = await request.json()
        sessionid = str(params["sessionid"])
        avatar = get_session(request, sessionid)
        if avatar is None:
            return json_error("session not found", status=404)
        state = request.app["choice_orchestrator"].get_state(avatar)
        epoch = request.app["ssvep_trials"].poll(
            sessionid, params["token"], state, avatar.is_speaking(),
        )
        return json_ok(data={"epoch": epoch})
    except (KeyError, TypeError, ValueError) as exc:
        return json_error(str(exc), status=409)
async def _read_capture_field(field, limit: int, error_code: str) -> bytes:
    chunks = bytearray()
    while True:
        chunk = await field.read_chunk(size=64 * 1024)
        if not chunk:
            return bytes(chunks)
        if len(chunks) + len(chunk) > limit:
            raise CameraCaptureError(error_code)
        chunks.extend(chunk)


async def _store_avatar_capture(manager, image: bytes, voice_group: str, target_age: int | None):
    job = asyncio.get_running_loop().run_in_executor(
        None, manager.create, image, voice_group, target_age
    )
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        # A running image validation thread can still finish after cancellation.
        def discard_capture(finished):
            if not finished.cancelled() and finished.exception() is None:
                manager.cancel_ready(finished.result().capture_id)

        job.add_done_callback(discard_capture)
        raise


async def create_avatar_capture(request):
    manager = request.app.get("camera_capture_manager")
    if manager is None:
        return json_error("camera_capture_unavailable", status=503)
    if request.content_length and request.content_length > MAX_UPLOAD_BYTES + 64 * 1024:
        return json_error("camera_image_too_large", status=413)
    if not request.content_type.startswith("multipart/"):
        return json_error("unsupported_image_format", status=415)

    image = None
    voice_group = ""
    target_age = None
    generation_seconds = None
    try:
        manager.check_rate_limit(request.remote or "unknown")
        reader = await request.multipart()
        async for field in reader:
            if not isinstance(field, BodyPartReader):
                raise CameraCaptureError("capture_validation_failed")
            if field.name == "voice_group":
                voice_group = (await field.text()).strip()
            elif field.name == "image":
                image = await _read_capture_field(
                    field, MAX_UPLOAD_BYTES, "camera_image_too_large"
                )
            elif field.name == "target_age":
                if target_age is not None:
                    raise CameraCaptureError("invalid_target_age")
                raw_age = await _read_capture_field(field, 3, "invalid_target_age")
                if not raw_age.isdigit() or not 1 <= int(raw_age) <= 120:
                    raise CameraCaptureError("invalid_target_age")
                target_age = int(raw_age)
        if image is None:
            raise CameraCaptureError("image_decode_failed")
        semaphore = request.app["camera_capture_semaphore"]
        if target_age is not None:
            generator = request.app.get("self_avatar_generator")
            if generator is None:
                raise SelfAvatarError("flux_unavailable", 503)
            async with semaphore:
                source = await asyncio.to_thread(
                    manager.prepare_generation_source, image, voice_group
                )
            if request.transport is None:
                return web.Response(status=499)
            started = time.perf_counter()
            try:
                image = await generator(source, target_age)
            except SelfAvatarError:
                raise
            except Exception as exc:
                logger.exception("Self-avatar FLUX.2 generation failed")
                raise SelfAvatarError("flux_generation_failed", 502) from exc
            generation_seconds = round(time.perf_counter() - started, 3)

        try:
            async with semaphore:
                if request.transport is None:
                    return web.Response(status=499)
                record = await _store_avatar_capture(manager, image, voice_group, target_age)
        except CameraCaptureError as exc:
            if target_age is None or exc.code == "capture_capacity_reached":
                raise
            logger.warning("Self-avatar FLUX.2 output rejected: %s", exc.code)
            raise SelfAvatarError("flux_generation_failed", 502) from exc

        if request.transport is None:
            manager.cancel_ready(record.capture_id)
            return web.Response(status=499)
        data = {
            "capture_id": record.capture_id,
            "width": record.width,
            "height": record.height,
            "face_ready": True,
            "expires_in": max(0, round(record.expires_at - manager.clock())),
        }
        if target_age is not None:
            data.update(
                target_age=record.target_age,
                generation_seconds=generation_seconds,
                preview_image=f"/api/avatar-captures/{record.capture_id}/preview",
            )
        return json_ok(data=data)
    except SelfAvatarError as exc:
        return json_error(exc.code, status=exc.status)
    except CameraCaptureError as exc:
        return json_error(exc.code, status=400)
    except Exception:
        logger.exception("create_avatar_capture exception:")
        return json_error("capture_validation_failed", status=400)


async def avatar_capture_preview(request):
    manager = request.app.get("camera_capture_manager")
    headers = {"Cache-Control": "no-store"}
    if manager is None:
        return web.Response(status=404, headers=headers)
    image = await asyncio.to_thread(
        manager.read_generated_preview, request.match_info["capture_id"]
    )
    if image is None:
        return web.Response(status=404, headers=headers)
    return web.Response(body=image, content_type="image/jpeg", headers=headers)


async def cancel_avatar_capture(request):
    manager = request.app.get("camera_capture_manager")
    if manager is None:
        return json_error("camera_capture_unavailable", status=503)
    try:
        params = await request.json()
        capture_id = str(params.get("capture_id", ""))
        if not capture_id:
            return json_error("capture_not_found", status=404)
        removed = manager.cancel_ready(capture_id)
        if not removed:
            return json_error("capture_not_found", status=404)
        return json_ok()
    except CameraCaptureError as exc:
        return json_error(exc.code, status=409)
    except Exception:
        logger.exception("cancel_avatar_capture exception:")
        return json_error("capture_cancel_failed", status=400)


async def close_session(request):
    try:
        params = await request.json()
        sessionid = str(params.get("sessionid", ""))
        rtc_manager = request.app.get("rtc_manager")
        if not sessionid or rtc_manager is None:
            return json_error("session not found", status=404)
        closed = await rtc_manager.close_session(sessionid)
        if not closed:
            return json_error("session not found", status=404)
        request.app["ssvep_trials"].stop(sessionid)
        return json_ok()
    except Exception:
        logger.exception("close_session exception:")
        return json_error("session_close_failed", status=400)


async def camera_capture_cleanup_context(app):
    manager = app.get("camera_capture_manager")
    if manager is None:
        yield
        return

    async def cleanup_loop():
        while True:
            await asyncio.sleep(30)
            removed = manager.cleanup_expired()
            if removed:
                logger.info("expired camera captures removed: count=%d", removed)

    task = asyncio.create_task(cleanup_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        manager.close()


def setup_routes(app):
    avatar_root = resolve_avatar_root()
    asset_avatar_root = DEFAULT_ASSET_AVATAR_ROOT
    app.cleanup_ctx.append(camera_capture_cleanup_context)
    app["camera_capture_semaphore"] = asyncio.Semaphore(2)
    app["ssvep_trials"] = SsvepTrials()

    app.router.add_post("/human", human)
    app.router.add_post("/humanaudio", humanaudio)
    app.router.add_post("/set_audiotype", set_audiotype)
    app.router.add_post("/record", record)
    app.router.add_post("/interrupt_talk", interrupt_talk)
    app.router.add_post("/is_speaking", is_speaking)
    app.router.add_post("/choice/init", choice_init)
    app.router.add_post("/choice/select", choice_select)
    app.router.add_post("/choice/state", choice_state)
    app.router.add_post("/choice/reset", choice_reset)
    app.router.add_post("/choice/ssvep/config", ssvep_config)
    app.router.add_post("/choice/ssvep/epoch", ssvep_epoch)
    app.router.add_post("/choice/ssvep/poll", ssvep_poll)
    app.router.add_get("/api/avatars", list_avatars)
    app.router.add_get("/api/avatar-preview/{avatar_id}", avatar_preview)
    app.router.add_get("/api/sessions", list_sessions)
    app.router.add_get("/api/llm/options", list_llm_options)
    app.router.add_post("/api/llm/settings", update_llm_settings)
    app.router.add_post("/api/avatar-captures", create_avatar_capture)
    app.router.add_post("/api/avatar-captures/cancel", cancel_avatar_capture)
    app.router.add_get("/api/avatar-captures/{capture_id}/preview", avatar_capture_preview)
    app.router.add_post("/api/session/close", close_session)

    if avatar_root.exists():
        app.router.add_static("/avatar-data/", path=str(avatar_root))
    if asset_avatar_root.exists():
        app.router.add_static("/avatar-assets/", path=str(asset_avatar_root))

    # 游戏 / 宣传图等静态资源（assets/*.png），供初始页 <img src="/assets/..."> 使用
    assets_root = PROJECT_ROOT / "assets"
    if assets_root.exists():
        app.router.add_static("/assets/", path=str(assets_root))

    app.router.add_static("/", path="web")
