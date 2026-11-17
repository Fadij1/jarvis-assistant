"""Two-way Telegram bot bridge (python-telegram-bot v21+ async polling/webhook).

TODO: Implement chat allowlist filter, remote text & voice note handling,
      and PRE_EXECUTION_CONFIRM inline keyboard callbacks.
"""


class TelegramBridge:
    """Async Telegram bot bridge integrated into the FastAPI event loop."""

    async def start(self) -> None:
        raise NotImplementedError("TODO: Implement TelegramBridge.start")

    async def stop(self) -> None:
        raise NotImplementedError("TODO: Implement TelegramBridge.stop")

    async def notify_confirmation(self, payload: dict) -> None:
        raise NotImplementedError("TODO: Implement TelegramBridge.notify_confirmation")
