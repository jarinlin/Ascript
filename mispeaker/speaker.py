from __future__ import annotations

from typing import Any

import aiohttp
from miservice import MiAccount, MiNAService

from config import TOKEN_CACHE_PATH, decrypt_password
from devices import device_id, select_pro_device


async def speak(text: str, config: dict[str, Any]) -> None:
    password = decrypt_password(config)
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        account = MiAccount(
            session,
            str(config["user_id"]),
            password,
            str(TOKEN_CACHE_PATH),
        )
        mina = MiNAService(account)
        devices = await mina.device_list()
        chosen = select_pro_device(devices, config.get("device_name"))
        did = device_id(chosen)
        if not did:
            raise RuntimeError("The selected Pro device has no device ID")
        if not await mina.text_to_speech(did, text):
            raise RuntimeError("MiNA TTS request was not accepted")
