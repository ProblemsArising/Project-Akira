"""Reusable conversation orchestration for Project Akira.

The original project kept the complete voice pipeline in a module-level
``while True`` loop.  ``ConversationService`` owns that orchestration instead,
so a command-line launcher, WebUI, tests, and game integrations can all
use the same conversation flow.

The service deliberately receives its components as callables.  This keeps the
core lightweight and testable without importing CUDA, audio, TTS, or avatar
libraries.  ``from_default_components`` performs those imports lazily when the
real application starts.
"""

from __future__ import annotations

from ai.verification import verifier
from app import voice_report, proactive_controls
from app.voice_pipeline import VoicePipeline
from app.response_policy import Action, Decision, decide
from app.turns import Turns, InterruptedTurn, checkpoint, current_job, has_words, interruption_intent, missing_favorite, phrase
from config.settings import INTERRUPTION_PREFIXES, SILENCE_COMMANDS

from contextlib import nullcontext
import importlib
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence, TYPE_CHECKING, Any, Callable, Literal, Mapping, Protocol

if TYPE_CHECKING:
    from ai.llm_backend import LLMBackend

ConversationSource = Literal["voice", "text"]
Recorder = Callable[[], str | None]
Transcriber = Callable[[str], str]
Responder = Callable[[str], str]
Speaker = Callable[[str], None]
MessageCallback = Callable[[str], None]
ResultCallback = Callable[["ConversationResult"], None]
HistoryErrorCallback = Callable[[Exception], None]
RecorderControl = Callable[[], None]
ListeningStateCallback = Callable[[bool], None]
ConversationEventCallback = Callable[[str, Mapping[str, Any]], None]
ConversationContextLoader = Callable[[list[tuple[str, str]]], None]
ConversationContextResetter = Callable[[], None]


def _reply_expression_metadata(text: str) -> dict[str, object]:
    """Classify a reply for avatar clients without risking the chat turn."""

    try:
        from avatar.expression_keywords import (
            best_expression_score,
            expression_from_text,
        )

        return {
            "preset": expression_from_text(text),
            "score": best_expression_score(text),
        }
    except Exception:
        # Avatar classification is optional and must never break a reply.
        return {"preset": "soft", "score": 0}


def _create_rvc_converter(settings: Any) -> Any | None:
    """Build the selected converter without importing RVC when disabled."""

    rvc = settings.rvc
    if not rvc.enabled:
        return None

    model_path = str(rvc.model_path or "").strip()
    if not model_path:
        raise RuntimeError(
            "RVC voice conversion is enabled but no voice model is selected. "
            "Choose a model on the Audio page or disable voice conversion."
        )

    from audio.rvc import RVCConverter, RVCModelConfig

    config = RVCModelConfig(
        model_path=model_path,
        index_path=str(rvc.index_path or "").strip() or None,
        only_cpu=rvc.only_cpu,
        pitch_algorithm=rvc.pitch_algorithm,
        pitch_shift=rvc.pitch_shift,
        output_gain=rvc.output_gain,
        index_influence=rvc.index_influence,
        median_filter_radius=rvc.median_filter_radius,
        envelope_ratio=rvc.envelope_ratio,
        consonant_protection=rvc.consonant_protection,
    )
    return RVCConverter(
        config,
        hubert_path=str(rvc.hubert_path or "").strip() or None,
        rmvpe_path=str(rvc.rmvpe_path or "").strip() or None,
    )


class HistoryStore(Protocol):
    """Minimum history API required by ``ConversationService``."""

    def record_turn(
        self,
        *,
        conversation_id: int | None,
        user_text: str,
        assistant_text: str,
        source: ConversationSource,
        audio_file: str | None = None,
        spoken: bool = False,
        title: str | None = None,
    ) -> tuple[int, int]: ...

    def create_conversation(self, title: str | None = None) -> int: ...

    def get_conversation(self, conversation_id: int) -> Any | None: ...

    def get_turns(self, conversation_id: int, *, limit: int | None = None) -> list[Any]: ...


@dataclass(frozen=True, slots=True)
class ConversationResult:
    """The completed result of one user-to-Akira conversation turn."""

    user_text: str
    reply: str
    source: ConversationSource
    audio_file: str | None = None
    spoken: bool = False


class ConversationService:
    """Coordinate recording, transcription, LLM response, and speech output.

    A single turn can originate from either microphone audio or direct text.
    Calls are serialized with a lock so the WebUI cannot accidentally
    submit a typed message while a voice turn is still generating.
    """

    def __init__(
        self,
        *,
        recorder: Recorder,
        transcriber: Transcriber,
        responder: Responder,
        speaker: Speaker,
        on_user_text: MessageCallback | None = None,
        on_reply: MessageCallback | None = print,
        on_result: ResultCallback | None = None,
        history_store: HistoryStore | None = None,
        conversation_id: int | None = None,
        on_history_error: HistoryErrorCallback | None = None,
        stop_recorder: RecorderControl | None = None,
        reset_recorder: RecorderControl | None = None,
        capture_session=nullcontext,
        duplex: bool = False,
        continuation_seconds: float = 4.0,
        merge_seconds: float = 0.0,
        backchannels: bool = True,
        silence_commands: Sequence[str] = SILENCE_COMMANDS,
        interruption_prefixes: Sequence[str] = INTERRUPTION_PREFIXES,
        speech_enabled: Callable[[], bool] | None = None,
        on_listening_changed: ListeningStateCallback | None = None,
        on_event: ConversationEventCallback | None = None,
        load_conversation_context: ConversationContextLoader | None = None,
        reset_conversation_context: ConversationContextResetter | None = None,
    ) -> None:
        from app.followups import Followups
        self._followups = Followups()
        self._desktop_controls = False
        self._recorder = recorder
        self._report = voice_report.active
        if self._report is not None:
            self._report.duplex = duplex
            self._transcriber = lambda path: self._report.transcribe(transcriber, path)
        else:
            self._transcriber = transcriber
        self._responder = responder
        self._speaker = speaker
        self._speech_enabled = speech_enabled
        self._on_user_text = on_user_text
        self._on_reply = on_reply
        self._on_result = on_result
        self._history_store = history_store
        self._conversation_id = conversation_id
        self._on_history_error = on_history_error
        self._stop_recorder = stop_recorder
        self._reset_recorder = reset_recorder
        self._capture_session = capture_session
        self._duplex = duplex
        self._continuation_seconds = continuation_seconds
        self._merge_seconds = merge_seconds
        self._backchannels = backchannels
        self._silence_commands = {phrase(command) for command in silence_commands}
        self._triggers = self._silence_commands | {phrase(key) for key in interruption_prefixes}
        self._turns = Turns(self._emit_event)
        self._on_listening_changed = on_listening_changed
        self._load_conversation_context = load_conversation_context
        self._reset_conversation_context = reset_conversation_context
        self._event_callbacks: list[ConversationEventCallback] = []
        if self._report is not None:
            self._event_callbacks.append(self._report.observe)
        if on_event is not None:
            self._event_callbacks.append(on_event)

        self._turn_lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._running = False
        self._listening_active = False
        self._listener_thread: threading.Thread | None = None
        self._pipeline: VoicePipeline | None = None
        self._sustained = False
        self._candidate_job: threading.Event | None = None
        self._confirmed_text: str | None = None

    @staticmethod
    def _add_default_history(kwargs: dict[str, object]) -> None:
        """Add the default SQLite history store unless one was supplied."""

        if "history_store" not in kwargs:
            from app.history import get_history_store

            kwargs["history_store"] = get_history_store()

    @classmethod
    def from_default_components(
        cls,
        *,
        llm_backend: "LLMBackend | None" = None,
        **kwargs: object,
    ) -> "ConversationService":
        """Create the service using the complete production voice pipeline.

        Imports are intentionally local. Merely importing this service should
        not initialize Faster-Whisper, CUDA, pyttsx3, or the VMC avatar.
        """

        if llm_backend is None:
            llm_module = importlib.import_module("ai.llm")

            responder = llm_module.ask_ai
            load_short_term_context = getattr(
                llm_module,
                "load_short_term_context",
                lambda turns: None,
            )
            reset_short_term_context = getattr(
                llm_module,
                "reset_short_term_context",
                lambda: None,
            )
        else:
            responder = llm_backend.ask
            load_short_term_context = llm_backend.load_short_term_history
            reset_short_term_context = llm_backend.reset_short_term_memory
        from audio.devices import resolve_audio_device
        from audio.microphone import MicrophoneRecorder
        from audio.tts import create_speaker
        from audio.whisper_stt import transcribe
        from app.paths import user_file_path
        from config.settings import get_settings

        settings = get_settings()
        input_selection = resolve_audio_device(settings.audio.input_device, "input")
        output_selection = resolve_audio_device(settings.audio.output_device, "output")

        microphone = MicrophoneRecorder(
            output_file=user_file_path(settings.audio.recording_file),
            input_device=None if input_selection is None else input_selection.index,
            sample_rate=settings.audio.sample_rate,
            channels=settings.audio.channels,
            frame_ms=settings.audio.frame_ms,
            interruption_seconds=settings.audio.interruption_seconds,
            sustained_seconds=settings.audio.sustained_seconds,
            pre_roll_seconds=settings.audio.pre_roll_seconds,
            end_silence_seconds=settings.audio.end_silence_seconds,
            min_record_seconds=settings.audio.min_record_seconds,
            max_record_seconds=settings.audio.max_record_seconds,
            calibration_seconds=settings.audio.calibration_seconds,
            start_threshold_multiplier=settings.audio.start_threshold_multiplier,
            end_threshold_multiplier=settings.audio.end_threshold_multiplier,
            min_start_threshold=settings.audio.min_start_threshold,
            min_end_threshold=settings.audio.min_end_threshold,
        )
        speaker_options: dict[str, Any] = {
            "output_device": None if output_selection is None else output_selection.index,
            "voice_index": settings.tts.voice_index,
            "rate": settings.tts.rate,
            "volume": settings.tts.volume,
            "mouth_end_delay_seconds": settings.avatar.mouth_end_delay_seconds,
        }
        audio_converter = _create_rvc_converter(settings)
        if audio_converter is not None:
            speaker_options["audio_converter"] = audio_converter
        speaker = create_speaker(**speaker_options)
        cls._add_default_history(kwargs)

        service = cls(
            recorder=microphone.record,
            transcriber=transcribe,
            responder=responder,
            speaker=speaker,
            stop_recorder=microphone.request_stop,
            reset_recorder=microphone.reset,
            capture_session=microphone.session,
            duplex=settings.audio.duplex,
            continuation_seconds=settings.audio.continuation_seconds,
            merge_seconds=settings.audio.merge_seconds,
            backchannels=settings.audio.backchannels,
            silence_commands=settings.audio.silence_commands,
            interruption_prefixes=settings.audio.interruption_prefixes,
            load_conversation_context=load_short_term_context,
            reset_conversation_context=reset_short_term_context,
            **kwargs,
        )
        if settings.audio.duplex:
            microphone.on_speech = service._voice_activity
            microphone.confirm_speech = service._confirm_speech
            microphone.on_sustained = service._sustained_speech
            microphone.on_onset = service._turns.onset
            microphone.waiting_for_more = lambda: service._turns.state == "waiting"
            microphone.recent_seconds = lambda: (
                min(.35, service._merge_seconds) if service._turns.state == "collecting" else 0
            )
            microphone.reply_active = service._turns.reply_active
        if settings.stt.partial_transcription:
            microphone.on_partial = lambda text: service._emit_event(
                "voice.transcription.partial", {"text": text}
            )
        service._desktop_controls = True
        service._bind_speaker_events(speaker)
        return service

    @classmethod
    def from_text_components(
        cls,
        *,
        enable_speech: bool = True,
        llm_backend: "LLMBackend | None" = None,
        **kwargs: object,
    ) -> "ConversationService":
        """Create a text-only service without importing microphone or Whisper.

        When ``enable_speech`` is false, pyttsx3 and the avatar controller are
        not imported either. This gives the WebUI a lightweight typed
        chat path and lets text-only users run Akira without audio input setup.
        """

        if llm_backend is None:
            llm_module = importlib.import_module("ai.llm")

            responder = llm_module.ask_ai
            load_short_term_context = getattr(
                llm_module,
                "load_short_term_context",
                lambda turns: None,
            )
            reset_short_term_context = getattr(
                llm_module,
                "reset_short_term_context",
                lambda: None,
            )
        else:
            responder = llm_backend.ask
            load_short_term_context = llm_backend.load_short_term_history
            reset_short_term_context = llm_backend.reset_short_term_memory

        if enable_speech:
            from audio.devices import resolve_audio_device
            from audio.tts import create_speaker
            from config.settings import get_settings

            settings = get_settings()
            output_selection = resolve_audio_device(settings.audio.output_device, "output")
            speaker_options: dict[str, Any] = {
                "output_device": None if output_selection is None else output_selection.index,
                "voice_index": settings.tts.voice_index,
                "rate": settings.tts.rate,
                "volume": settings.tts.volume,
                "mouth_end_delay_seconds": settings.avatar.mouth_end_delay_seconds,
            }
            audio_converter = _create_rvc_converter(settings)
            if audio_converter is not None:
                speaker_options["audio_converter"] = audio_converter
            speaker = create_speaker(**speaker_options)
        else:
            speaker = lambda reply: None

        cls._add_default_history(kwargs)

        service = cls(
            recorder=lambda: None,
            transcriber=lambda audio_file: "",
            responder=responder,
            speaker=speaker,
            load_conversation_context=load_short_term_context,
            reset_conversation_context=reset_short_term_context,
            **kwargs,
        )
        service._bind_speaker_events(speaker)
        return service

    def _bind_speaker_events(self, speaker: Speaker) -> None:
        setter = getattr(speaker, "set_event_callback", None)
        if callable(setter):
            setter(self._emit_event)

    def add_event_listener(self, callback: ConversationEventCallback) -> None:
        """Subscribe to structured service events.

        Listeners may be called from the main thread, FastAPI worker threads,
        or the background microphone thread. Listener failures are isolated so
        a WebUI connection can never break the conversation pipeline.
        """

        with self._state_lock:
            if callback not in self._event_callbacks:
                self._event_callbacks.append(callback)

    def remove_event_listener(self, callback: ConversationEventCallback) -> None:
        with self._state_lock:
            self._event_callbacks = [
                item for item in self._event_callbacks if item != callback
            ]

    def _emit_event(
        self,
        event_type: str,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        with self._state_lock:
            callbacks = tuple(self._event_callbacks)

        payload = dict(data or {})
        for callback in callbacks:
            try:
                callback(event_type, payload)
            except Exception:
                # Live UI updates are optional. Never allow one failed client or
                # event handler to interrupt recording, LLM, history, or TTS.
                continue

    @property
    def current_conversation_id(self) -> int | None:
        """Database ID used by the current service session."""

        with self._state_lock:
            return self._conversation_id

    def start_new_conversation(self, title: str | None = None) -> int | None:
        """Start a new history conversation for subsequent turns.

        Returns the new database ID, or ``None`` when history is disabled.
        """

        with self._turn_lock:
            if self._reset_conversation_context is not None:
                self._reset_conversation_context()

            if self._history_store is None:
                with self._state_lock:
                    self._conversation_id = None
                self._emit_event(
                    "conversation.changed",
                    {"conversation_id": None, "title": title},
                )
                return None

            conversation_id = self._history_store.create_conversation(title)
            with self._state_lock:
                self._conversation_id = conversation_id
            self._emit_event(
                "conversation.changed",
                {"conversation_id": conversation_id, "title": title},
            )
            return conversation_id

    def activate_conversation(self, conversation_id: int) -> int:
        """Resume a saved conversation and restore its recent LLM context."""

        if self._history_store is None:
            raise RuntimeError("Chat history is disabled.")

        selected_id = int(conversation_id)

        with self._turn_lock:
            summary = self._history_store.get_conversation(selected_id)
            if summary is None:
                raise KeyError(f"Conversation {selected_id} does not exist")

            turns = self._history_store.get_turns(selected_id)
            context = [
                (str(turn.user_text), str(turn.assistant_text))
                for turn in turns
            ]

            if self._load_conversation_context is not None:
                self._load_conversation_context(context)

            with self._state_lock:
                self._conversation_id = selected_id

            self._emit_event(
                "conversation.changed",
                {
                    "conversation_id": selected_id,
                    "title": getattr(summary, "title", None),
                    "resumed": True,
                    "restored_turns": len(turns),
                },
            )
            return selected_id

    def detach_conversation(self, conversation_id: int | None = None) -> bool:
        """Forget the active history ID without creating another conversation.

        The history page calls this when the currently active conversation is
        deleted. The next completed turn will then create a fresh conversation
        normally instead of trying to append to a deleted SQLite row.
        """

        with self._turn_lock:
            with self._state_lock:
                current = self._conversation_id
                if current is None:
                    return False
                if conversation_id is not None and current != int(conversation_id):
                    return False
                self._conversation_id = None

            if self._reset_conversation_context is not None:
                self._reset_conversation_context()

            self._emit_event(
                "conversation.changed",
                {"conversation_id": None, "title": None},
            )
            return True

    @property
    def is_running(self) -> bool:
        """Whether the microphone worker loop is still running."""

        with self._state_lock:
            return self._running

    @property
    def is_listening(self) -> bool:
        """Whether new microphone input is currently being accepted."""

        with self._state_lock:
            return self._listening_active

    @property
    def voice_state(self) -> str:
        if not self.is_listening:
            return "idle"
        return self._turns.state if self._duplex else "listening"

    @property
    def stop_requested(self) -> bool:
        """Whether a graceful stop has been requested."""

        return self._stop_event.is_set()

    @verifier.priority()
    def process_text(
        self,
        text: str,
        *,
        speak: bool = True,
        source: ConversationSource = "text",
        audio_file: str | None = None,
        _decision: Decision | None = None,
    ) -> ConversationResult | None:
        """Process one typed or transcribed message.

        Blank input and blank model responses are ignored and return ``None``.
        The complete turn is serialized so audio and text requests cannot race
        the shared short-term LLM history.
        """

        normalized_text = str(text).strip()
        if not normalized_text:
            return None

        if self._desktop_controls:
            from app.proactive_scheduler import scheduler
            scheduler.engage()
        with self._turn_lock, self._turns.job(self._duplex and self.is_listening):
            if source == "voice" and self._duplex and self._pipeline:
                if self.stop_requested:
                    return None
                self._pipeline.resume()
            if self._speech_enabled is not None:
                speak = speak and self._speech_enabled()
            self._emit_event(
                "chat.started",
                {
                    "user_text": normalized_text,
                    "source": source,
                    "speak": bool(speak),
                    "audio_file": audio_file,
                },
            )

            try:
                if self._on_user_text is not None:
                    self._on_user_text(normalized_text)

                checkpoint()
                local_reply = proactive_controls.command(normalized_text) if self._desktop_controls else None
                followup = (self._followups.handle(normalized_text, self.current_conversation_id, self._history_store)
                            if self._desktop_controls else None)
                if followup:
                    reply = followup
                elif local_reply:
                    reply = local_reply
                    self._emit_event("settings.updated", {"changed_sections": ["proactive"]})
                elif _decision and _decision.reply:
                    reply = _decision.reply
                else:
                    reply = str(self._responder(normalized_text)).strip()
                checkpoint()
                if not reply:
                    self._emit_event(
                        "chat.failed",
                        {
                            "user_text": normalized_text,
                            "source": source,
                            "reason": "empty_reply",
                        },
                    )
                    return None

                if self._on_reply is not None:
                    self._on_reply(reply)

                # A mute during generation takes effect before TTS and RVC.
                # Unmuting never overrides a silent request already in progress.
                if self._speech_enabled is not None:
                    speak = speak and self._speech_enabled()
                self._emit_event(
                    "chat.reply_ready",
                    {
                        "user_text": normalized_text,
                        "reply": reply,
                        "source": source,
                        "will_speak": bool(speak),
                        "expression": _reply_expression_metadata(reply),
                    },
                )

                spoken = False
                if speak:
                    try:
                        if current_job.get():
                            self._turns.speaking()
                        self._speaker(reply)
                        checkpoint()
                        spoken = True
                    except InterruptedTurn:
                        # The complete text is already visible. Keep it in history.
                        spoken = False

                if current_job.get():
                    self._turns.finish()
                result = ConversationResult(
                    user_text=normalized_text,
                    reply=reply,
                    source=source,
                    audio_file=audio_file,
                    spoken=spoken,
                )

                self._save_to_history(result)

                if self._on_result is not None:
                    self._on_result(result)

                self._emit_event(
                    "chat.completed",
                    {
                        "user_text": result.user_text,
                        "reply": result.reply,
                        "source": result.source,
                        "audio_file": result.audio_file,
                        "spoken": result.spoken,
                        "conversation_id": self.current_conversation_id,
                    },
                )
                return result
            except InterruptedTurn:
                self._emit_event("chat.interrupted", {"source": source, "user_text": normalized_text})
                if source == "text":
                    raise
                return None
            except Exception as error:
                self._emit_event(
                    "chat.failed",
                    {
                        "user_text": normalized_text,
                        "source": source,
                        "reason": "exception",
                        "error": str(error),
                    },
                )
                raise

    def _save_to_history(self, result: ConversationResult) -> None:
        if self._history_store is None:
            return

        with self._state_lock:
            current_id = self._conversation_id

        try:
            conversation_id, turn_id = self._history_store.record_turn(
                conversation_id=current_id,
                user_text=result.user_text,
                assistant_text=result.reply,
                source=result.source,
                audio_file=result.audio_file,
                spoken=result.spoken,
                title=result.user_text if current_id is None else None,
            )
        except Exception as error:
            # A locked or damaged history database should not prevent Akira from
            # finishing a conversation turn. The WebUI can replace this callback
            # with a visible notification later.
            self._emit_event(
                "history.error",
                {"error": str(error), "conversation_id": current_id},
            )
            if self._on_history_error is not None:
                self._on_history_error(error)
            else:
                print(f"⚠️ Could not save chat history: {error}")
            return

        with self._state_lock:
            self._conversation_id = conversation_id
            self._followups.saved(conversation_id, turn_id)

    def process_voice_once(self) -> ConversationResult | None:
        """Record and process one microphone turn.

        Returns ``None`` when recording or transcription produces no usable
        input. This mirrors the old loop's ``continue`` behavior.
        """

        audio = self._record_voice()
        return self._process_recording(audio) if audio else None

    def _voice_activity(self) -> None:
        # Volume is sufficient for ordinary capture, but never cancels a job.
        with self._turns.lock:
            active = self._turns.active
            self._candidate_job = active if active and not active.is_set() else None
            if self._candidate_job is None:
                self._turns.speech()
            elif self._report is not None:
                self._report.activity()

    def _sustained_speech(self) -> None:
        self._sustained = True

    def _confirm_speech(self, text: str) -> bool:
        if not interruption_intent(text, sustained=self._sustained, triggers=self._triggers):
            return False
        with self._turns.lock:
            if (self._candidate_job is not None and self._candidate_job is self._turns.active
                    and not self.stop_requested):
                self._turns.speech()
        return True

    def _record_voice(self) -> str | None:
        if not self._duplex or self._turns.begin_capture():
            self._emit_event("voice.recording.started", {})
        self._candidate_job = None
        self._sustained = False
        audio_file = self._recorder()
        if not audio_file:
            if self._turns.active is None:
                self._emit_event("voice.recording.cancelled", {})
            return None

        verifier.invalidate()
        if self._candidate_job is not None:
            # The consumer may still be playing audio. Resolve short utterances
            # here so an empty recording never blocks the one-slot WAV queue.
            if self.stop_requested:
                return None
            with verifier.priority():
                text = self._transcriber(audio_file)
            # Check the final transcript even after an early interruption.
            if not text or self.stop_requested or not self._confirm_speech(text):
                if self._report is not None:
                    self._report.rejected()
                return None
            if phrase(text) in self._silence_commands:
                # No queued follow-up will take ownership of this speech flag.
                with self._turns.lock:
                    self._turns.voiced.clear()
                    if self._turns.state == "hearing":
                        self._turns.change("listening")
                self._emit_event("voice.command", {"action": "silence"})
                return None
            self._confirmed_text = text
        return audio_file

    def _transcribe_recording(self, audio_file: str) -> str:
        # The producer cannot overwrite this result until we release the WAV.
        text, self._confirmed_text = self._confirmed_text, None
        if text is not None:
            return text
        with verifier.priority():
            return self._transcriber(audio_file)

    def _process_recording(
        self, audio_file: str, *, listening: bool = False
    ) -> ConversationResult | None:
        if listening and self._duplex:
            self._turns.voiced.clear()
            self._turns.change("transcribing")
        normalized_audio_file = str(Path(audio_file))
        self._emit_event(
            "voice.recording.completed",
            {"audio_file": normalized_audio_file},
        )
        self._emit_event(
            "voice.transcription.started",
            {"audio_file": normalized_audio_file},
        )

        if listening and self._stop_event.is_set():
            self._emit_event("voice.transcription.cancelled", {"audio_file": normalized_audio_file})
            return None
        text = self._transcribe_recording(audio_file)
        if listening and self._stop_event.is_set():
            self._emit_event("voice.transcription.cancelled", {"audio_file": normalized_audio_file})
            return None
        if not text or not text.strip() or (listening and self._duplex and not has_words(text)):
            self._emit_event(
                "voice.transcription.empty",
                {"audio_file": normalized_audio_file},
            )
            return None

        normalized_text = text.strip()
        decision = None
        if listening and self._duplex and self._pipeline:
            normalized_text, decision = self._collect_turn(normalized_text, self._pipeline)
            if self.stop_requested or not normalized_text:
                event = "cancelled" if self.stop_requested else "empty"
                self._emit_event(f"voice.transcription.{event}", {"audio_file": normalized_audio_file})
                if not self.stop_requested:
                    self._turns.change("listening")
                return None
            self._emit_event("voice.policy", {"action": decision.action.value})
        self._emit_event(
            "voice.transcription.completed",
            {
                "audio_file": normalized_audio_file,
                "text": normalized_text,
            },
        )

        return self.process_text(
            normalized_text,
            speak=True,
            source="voice",
            audio_file=normalized_audio_file,
            _decision=decision,
        )

    def _collect_turn(self, text: str, pipeline: VoicePipeline) -> tuple[str, Decision]:
        """Drain the one-slot WAV queue into at most three ordered transcripts."""
        for index in range(3):
            decision = decide(text, backchannels=self._backchannels)
            waiting = decision.action == Action.WAIT
            grace = self._continuation_seconds if waiting else self._merge_seconds
            if index == 2 or grace <= 0 or self.stop_requested:
                break
            if waiting:
                self._emit_event("voice.policy", {"action": Action.WAIT.value})
                self._turns.change("waiting")
                print(f"Waiting up to {grace:g} seconds for the rest of your sentence.")
            else:
                self._turns.change("collecting")
            extra = pipeline.continuation(self._turns.voiced, grace=grace)
            if not extra or self.stop_requested:
                break
            self._turns.voiced.clear()
            self._turns.change("transcribing")
            suffix = self._transcribe_recording(extra)
            if not suffix or not has_words(suffix):
                break
            if waiting:
                text = text.rstrip(" .,?!…")
            elif not text.endswith((".", "!", "?", "…")):
                text += "."
            text += " " + suffix.strip()
            self._emit_event("voice.merged", {"parts": index + 2})
            print("Combined transcript:", text)
        if decision.action == Action.WAIT:
            if missing_favorite(text) or text.lower().strip(" .,…") in {
                "um", "uh", "hold on", "one second", "let me think", "well", ""
            }:
                return "", decision
            return text, Decision(Action.ASK_FOLLOW_UP, "What were you going to say?")
        return text, decision

    def _notify_listening_changed(self, listening: bool) -> None:
        self._emit_event(
            "listening.changed",
            {
                "is_listening": bool(listening),
                "is_running": self.is_running,
            },
        )
        callback = self._on_listening_changed
        if callback is not None:
            callback(listening)

    def _claim_listening(self, thread: threading.Thread | None) -> bool:
        with self._state_lock:
            if self._running:
                return False
            self._running = True
            self._listening_active = True
            self._listener_thread = thread
            self._stop_event.clear()

        try:
            if self._reset_recorder is not None:
                self._reset_recorder()
        except Exception:
            with self._state_lock:
                self._running = False
                self._listening_active = False
                self._listener_thread = None
            raise

        self._notify_listening_changed(True)
        return True

    def _finish_listening(self) -> None:
        with self._state_lock:
            should_notify = self._listening_active
            self._running = False
            self._listening_active = False
            self._listener_thread = None
            self._pipeline = None
            self._confirmed_text = None
        if should_notify:
            self._notify_listening_changed(False)

    def _run_claimed_voice_loop(self) -> None:
        try:
            pipeline = VoicePipeline(self._capture_session, self._record_voice, self._stop_event)
            with self._state_lock:
                self._pipeline = pipeline
            pipeline.run(
                lambda audio: self._process_recording(audio, listening=True),
                self.request_stop,
            )
        finally:
            self._turns.voiced.clear()
            self._turns.change("idle")
            self._finish_listening()

    def run_voice_loop(self) -> None:
        """Run the microphone loop in the current thread until stopped."""

        if not self._claim_listening(None):
            raise RuntimeError("ConversationService is already listening")
        self._run_claimed_voice_loop()

    def start_listening(self) -> bool:
        """Start microphone listening in a background thread.

        Returns ``True`` when a new loop starts and ``False`` if listening was
        already active. The listening start endpoint uses this method.
        """

        thread = threading.Thread(
            target=self._run_claimed_voice_loop,
            name="ProjectAkiraListening",
            daemon=True,
        )

        if not self._claim_listening(thread):
            return False

        try:
            thread.start()
        except Exception:
            self._finish_listening()
            raise
        return True

    def stop_listening(
        self,
        *,
        wait: bool = False,
        timeout: float | None = None,
    ) -> bool:
        """Stop accepting microphone input.

        The interruptible production recorder exits within roughly one audio
        frame. Set ``wait=True`` when a caller needs the background loop fully
        stopped before continuing. Returns whether listening had been active.
        """

        with self._state_lock:
            was_listening = self._listening_active
            self._listening_active = False
            thread = self._listener_thread
            if self._pipeline and self._pipeline.on_capture_thread():
                thread = None  # The processing thread waits for this capture worker.

        self._stop_event.set()
        self._turns.cancel()
        if was_listening:
            self._notify_listening_changed(False)
        if self._stop_recorder is not None:
            try:
                self._stop_recorder()
            except Exception as error:
                print(f"⚠️ Could not interrupt microphone recording: {error}")

        if (
            wait
            and thread is not None
            and thread is not threading.current_thread()
            and thread.ident is not None
        ):
            thread.join(timeout=timeout)

        return was_listening

    def wait_until_stopped(self, timeout: float | None = None) -> bool:
        """Wait for a background listening loop to finish."""

        with self._state_lock:
            thread = self._listener_thread
            if self._pipeline and self._pipeline.on_capture_thread():
                thread = None  # The processing thread waits for this capture worker.

        if (
            thread is not None
            and thread is not threading.current_thread()
            and thread.ident is not None
        ):
            thread.join(timeout=timeout)

        return not self.is_running

    def request_stop(self) -> None:
        """Backward-compatible alias for non-blocking ``stop_listening``."""

        self.stop_listening(wait=False)
