"""Tells the voice agent in a live call what happened outside it: a tap in WhatsApp, or a person who took over."""

import json
import logging

from livekit import api as livekit

from pakka.settings import Settings

log = logging.getLogger("pakka.room")
TOPIC = "pakka.inbox"  # the voice agent believes this topic only when it comes from the server, never from a participant


async def tell_room(settings: Settings, room: str, message: dict) -> None:
    """The case is already saved. If the voice has gone, nothing is lost but the spoken line."""
    if not settings.livekit_url:
        return
    try:
        async with livekit.LiveKitAPI(settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret) as lk:
            await lk.room.send_data(
                livekit.SendDataRequest(
                    room=room,
                    topic=TOPIC,
                    kind=livekit.DataPacket.Kind.RELIABLE,
                    data=json.dumps(message, ensure_ascii=False).encode(),
                )
            )
    except Exception as error:  # noqa: BLE001
        log.warning("could not tell room %s: %s", room, type(error).__name__)
