"""Two-way Telegram bot bridge (python-telegram-bot v21+ async polling)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

from backend.config import Settings, get_settings
from backend.state_machine import AssistantState

logger = logging.getLogger(__name__)


class TelegramBridge:
    """Async Telegram bot bridge integrated into the FastAPI event loop."""

    def __init__(
        self,
        settings: Settings | None = None,
        router: Any | None = None,
        stt: Any | None = None,
        safety_gate: Any | None = None,
        ws_broadcast_fn: Any | None = None,
        state_machine: Any | None = None,
        turn_lock: asyncio.Lock | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.router = router
        self.stt = stt
        self.safety_gate = safety_gate
        self.ws_broadcast_fn = ws_broadcast_fn
        self.state_machine = state_machine
        self.turn_lock = turn_lock
        self._app: Any | None = None
        self._started = False
        self._message_lock = asyncio.Lock()

    def _is_authorized_chat(self, chat_id: int | None) -> bool:
        allowed = self.settings.TELEGRAM_ALLOWED_CHAT_ID
        return allowed is not None and chat_id is not None and int(chat_id) == int(allowed)

    async def start(self) -> None:
        """Build and start the async Telegram bot polling loop."""
        if not self.settings.telegram_enabled:
            logger.info("TelegramBridge skipped (token or allowed chat ID not configured).")
            return

        from telegram import Update
        from telegram.ext import (
            ApplicationBuilder,
            CallbackQueryHandler,
            CommandHandler,
            ContextTypes,
            MessageHandler,
            filters,
        )

        app = ApplicationBuilder().token(self.settings.TELEGRAM_BOT_TOKEN).build()

        async def _handle_start(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
            chat_id = update.effective_chat.id if update.effective_chat else None
            if not self._is_authorized_chat(chat_id):
                return
            if update.message:
                await update.message.reply_text("J.A.R.V.I.S. online and connected to your laptop, Sir.")

        async def _run_router_turn(
            user_text: str,
            stt_meta: dict[str, Any] | None = None,
            *,
            source: str = "telegram",
        ) -> dict[str, Any]:
            assert self.router is not None
            sm = self.state_machine
            lock = self.turn_lock
            if sm is not None and (lock is None or not lock.locked()) and sm.state == AssistantState.IDLE:
                lock_cm = lock if lock is not None else contextlib.nullcontext()
                async with lock_cm:
                    if sm.state == AssistantState.IDLE:
                        await sm.transition_to(AssistantState.THINKING, {"source": source})
                        try:
                            return await self.router.process_turn(
                                user_text,
                                stt_meta,
                                source=source,
                                ws_broadcast_fn=self.ws_broadcast_fn,
                                telegram_notify_fn=self.notify_confirmation,
                                emit_hud_state=True,
                            )
                        finally:
                            if sm.state in (
                                AssistantState.THINKING,
                                AssistantState.EXECUTING_TOOL,
                                AssistantState.PRE_EXECUTION_CONFIRM,
                            ):
                                await sm.reset_to_idle(f"{source}_done")
            return await self.router.process_turn(
                user_text,
                stt_meta,
                source=source,
                ws_broadcast_fn=self.ws_broadcast_fn,
                telegram_notify_fn=self.notify_confirmation,
                emit_hud_state=False,
            )

        async def _handle_text(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
            chat_id = update.effective_chat.id if update.effective_chat else None
            if not self._is_authorized_chat(chat_id) or not update.message:
                return
            text = (update.message.text or "").strip()
            if not text:
                return
            if self.router is None:
                await update.message.reply_text("Router is still initializing, Sir.")
                return
            try:
                async with self._message_lock:  # messages are answered in the order they were sent
                    res = await _run_router_turn(text, source="telegram")
                reply = str(res.get("spoken_response") or "Done, Sir.")
                await update.message.reply_text(reply)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Telegram text turn failed: %s", exc)
                await update.message.reply_text(f"Error processing command: {exc}")

        async def _handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            chat_id = update.effective_chat.id if update.effective_chat else None
            if not self._is_authorized_chat(chat_id) or not update.message or not update.message.voice:
                return
            if self.stt is None or self.router is None:
                await update.message.reply_text("Speech pipeline is unavailable right now, Sir.")
                return
            try:
                tg_file = await context.bot.get_file(update.message.voice.file_id)
                audio_bytes = bytes(await tg_file.download_as_bytearray())
                stt_meta = await self.stt.transcribe_audio_bytes_async(audio_bytes, input_format="ogg")
                transcript = (stt_meta.get("text") or "").strip()
                if not transcript:
                    await update.message.reply_text("I could not hear speech in that voice note, Sir.")
                    return
                async with self._message_lock:
                    res = await _run_router_turn(transcript, stt_meta, source="telegram_voice")
                reply = str(res.get("spoken_response") or "Done, Sir.")
                await update.message.reply_text(f"Heard: {transcript}\n\n{reply}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Telegram voice turn failed: %s", exc)
                await update.message.reply_text(f"Voice processing error: {exc}")

        async def _handle_callback(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
            query = update.callback_query
            if query is None:
                return
            chat_id = update.effective_chat.id if update.effective_chat else None
            if not self._is_authorized_chat(chat_id):
                await query.answer("Unauthorized.", show_alert=True)
                return
            data = str(query.data or "")
            if ":" not in data:
                await query.answer()
                return
            decision, req_id = data.split(":", 1)
            approved = decision == "approve"
            resolved = self.safety_gate.resolve(req_id, approved) if self.safety_gate else False
            await query.answer("Approved" if approved else "Rejected")
            status_text = (
                f"{'APPROVED' if approved else 'REJECTED'} (request {req_id})"
                if resolved
                else f"Request {req_id} already expired or resolved."
            )
            await query.edit_message_text(status_text)

        app.add_handler(CommandHandler("start", _handle_start))
        # block=False: a command can wait for approval, and the Approve tap arrives as another update.
        # Handling updates one at a time would leave that tap stuck behind the command waiting for it.
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _handle_text, block=False))
        app.add_handler(MessageHandler(filters.VOICE, _handle_voice, block=False))
        app.add_handler(CallbackQueryHandler(_handle_callback))

        await app.initialize()
        await app.start()
        if app.updater is not None:
            await app.updater.start_polling(drop_pending_updates=True)
        self._app = app
        self._started = True
        logger.info("TelegramBridge started for chat_id=%s.", self.settings.TELEGRAM_ALLOWED_CHAT_ID)

    async def stop(self) -> None:
        """Stop Telegram polling and shut down the Application cleanly."""
        if self._app is None:
            return
        try:
            if self._app.updater is not None and self._app.updater.running:
                await self._app.updater.stop()
            if self._started:
                await self._app.stop()
            await self._app.shutdown()
        finally:
            self._app = None
            self._started = False

    async def notify_confirmation(self, payload: dict[str, Any]) -> None:
        """Send an inline Approve/Reject confirmation prompt to the authorized Telegram chat."""
        if self._app is None or not self.settings.TELEGRAM_ALLOWED_CHAT_ID:
            return
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        req_id = str(payload.get("request_id") or "")
        tool_name = str(payload.get("tool_name") or "tool")
        args_pretty = json.dumps(payload.get("arguments") or {}, indent=2)[:800]
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Approve", callback_data=f"approve:{req_id}"),
                    InlineKeyboardButton("Reject", callback_data=f"reject:{req_id}"),
                ]
            ]
        )
        await self._app.bot.send_message(
            chat_id=self.settings.TELEGRAM_ALLOWED_CHAT_ID,
            text=f"Security Intercept ({req_id})\nTool: {tool_name}\nArgs:\n{args_pretty}",
            reply_markup=keyboard,
        )
