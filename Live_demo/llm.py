import time
from typing import TYPE_CHECKING

from llm_registry import api_key, resolve
from utils.logger import logger

if TYPE_CHECKING:
    from avatars.base_avatar import BaseAvatar

def llm_response(message, avatar_session: "BaseAvatar", datainfo: dict = {}):
    try:
        start = time.perf_counter()
        from openai import OpenAI

        provider_id = getattr(avatar_session.opt, "llm_provider", "")
        model_id = getattr(avatar_session.opt, "llm_model", "")
        provider, model_config = resolve(provider_id, model_id)
        secret = api_key(provider_id)
        if not secret:
            logger.warning("LLM secret is not configured for provider %s; skip response.", provider_id)
            return False

        client = OpenAI(
            api_key=secret,
            base_url=provider.get("base_url", ""),
        )

        end = time.perf_counter()
        logger.info(f"llm Time init: {end-start}s,{message}")

        completion = client.chat.completions.create(
            model=model_config["id"],
            messages=[
                {
                    "role": "system",
                    "content": "你是一个简洁、自然、适合口语播报的中文数字人助手，请直接回答用户问题。",
                },
                {"role": "user", "content": message},
            ],
            stream=True,
            stream_options={"include_usage": True},
        )

        result = ""
        spoke = False
        first = True
        for chunk in completion:
            if len(chunk.choices) > 0:
                if first:
                    end = time.perf_counter()
                    logger.info(f"llm Time to first chunk: {end-start}s")
                    first = False

                msg = chunk.choices[0].delta.content
                if msg is None:
                    continue

                lastpos = 0
                for i, char in enumerate(msg):
                    if char in ",.!;:，。！？：?":
                        result = result + msg[lastpos : i + 1]
                        lastpos = i + 1
                        if len(result) > 10:
                            logger.info(result)
                            avatar_session.put_msg_txt(result, datainfo)
                            spoke = True
                            result = ""
                result = result + msg[lastpos:]

        end = time.perf_counter()
        logger.info(f"llm Time to last chunk: {end-start}s")
        if result:
            avatar_session.put_msg_txt(result, datainfo)
            spoke = True
        return spoke

    except Exception:
        logger.exception("llm exception:")
        return False
