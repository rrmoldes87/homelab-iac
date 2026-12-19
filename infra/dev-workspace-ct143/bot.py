#!/usr/bin/env python3
"""Telegram long-polling bridge for Antigravity CLI (`agy`) on CT 143.

Pure Python 3 stdlib (no external packages). Enforces a strict private-chat
Telegram user allowlist, passes prompts via stdin (immune to CLI flag injection
and cmdline exposure), sanitizes secrets from all subprocess environments and
error messages, serializes turns per chat without TOCTOU races, handles signals
without deadlocks, and exits with EX_CONFIG (78) if unconfigured.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EX_CONFIG = 78
DEFAULT_MODES = ("plan", "accept-edits", "auto")
VALID_MODES = ("plan", "accept-edits", "auto", "bypass")
BYPASS_TTL_SECONDS = 900
MAX_QUEUED_PROMPTS = 5
SEND_MAX_RETRIES = 5
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$")
CONV_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
TIMEOUT_RE = re.compile(r"^(\d+)([smh])$")
NO_TIMEOUT_TOKENS = ("0", "0s", "0m", "0h", "none", "off", "unlimited")
TELEGRAM_MAX_LEN = 4000
PERM_HINT_RE = re.compile(r"(permission|soft-deny|confirmation|denied|unsandboxed|sandbox)", re.IGNORECASE)
SECRET_PATTERNS = (
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1<REDACTED>"),
    (re.compile(r"(?i)((?:api[_-]?key|token|secret|password|passwd|auth)\s*[:=]\s*[\"']?)[^\s\"',;}{]+"), r"\1<REDACTED>"),
    (re.compile(r"(https?://[^/\s:@]+:)[^/\s@]+(@)"), r"\1<REDACTED>\2"),
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "<REDACTED_PRIVATE_KEY>"),
)

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("agy-telegram-bot")


def redact_secret(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "<REDACTED>")
    return text


def sanitize_diagnostics(text: str) -> str:
    out = text
    for pattern, repl in SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def parse_timeout_seconds(spec: str) -> int:
    clean = spec.strip().lower()
    if clean in NO_TIMEOUT_TOKENS:
        return 0
    m = TIMEOUT_RE.fullmatch(clean)
    if not m:
        raise ValueError(f"Invalid timeout format: {spec!r} (expected e.g. 0s, 300s, 15m, 1h, none)")
    val = int(m.group(1))
    if val == 0:
        return 0
    mult = {"s": 1, "m": 60, "h": 3600}[m.group(2)]
    return val * mult


def split_message(text: str, limit: int = TELEGRAM_MAX_LEN) -> list[str]:
    text = text.strip() or "(sin salida)"
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = remaining.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def parse_allowed_ids(raw: str) -> set[int]:
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        uid = int(part)
        if uid <= 0:
            raise ValueError(f"User ID must be positive: {uid}")
        ids.add(uid)
    return ids


def parse_agy_json(stdout: str) -> dict[str, Any] | None:
    stdout = stdout.strip()
    if not stdout:
        return None
    try:
        obj = json.loads(stdout)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def format_agy_result(
    parsed: dict[str, Any] | None,
    rc: int,
    stdout: str,
    stderr: str,
) -> str:
    stderr_clean = sanitize_diagnostics(stderr.strip())
    stdout_clean = sanitize_diagnostics(stdout.strip())
    stderr_tail = stderr_clean[-800:]

    if parsed is not None:
        status = str(parsed.get("status") or "")
        response = str(parsed.get("response") or "").strip()
        raw_err = parsed.get("error")
        if isinstance(raw_err, (dict, list)):
            error_field = sanitize_diagnostics(json.dumps(raw_err, ensure_ascii=False))[:800]
        else:
            error_field = sanitize_diagnostics(str(raw_err or "").strip())[:800]
        if rc == 0 and status in ("", "SUCCESS"):
            if response:
                return response
            detail = error_field or stderr_tail
            if detail:
                if PERM_HINT_RE.search(detail):
                    return (
                        "⚠️ agy devolvió respuesta vacía por bloqueo de permisos en modo headless:\n"
                        f"{detail}\n\n"
                        "Si necesitas aprobar todo temporalmente (15 min), usa /mode bypass."
                    )
                return f"⚠️ agy devolvió respuesta vacía:\n{detail}"
            return "(respuesta vacía)"
        err_detail = error_field or stderr_tail
        if response and err_detail and err_detail not in response:
            return f"{response}\n\n⚠️ agy terminó con estado {status or rc}:\n{err_detail}"
        err_msg = response or err_detail or f"exit={rc} status={status}"
        return f"⚠️ agy terminó con estado {status or rc}:\n{err_msg}"

    err_tail = (stderr_clean or stdout_clean)[-800:]
    return f"❌ Error ejecutando agy (exit={rc}). Si el hilo anterior falló, usa /new.\n{err_tail}"


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.data: dict[str, Any] = {"chats": {}, "offset": 0}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data["chats"] = loaded.get("chats", {}) if isinstance(loaded.get("chats"), dict) else {}
                self.data["offset"] = int(loaded.get("offset", 0))
        except Exception as exc:
            log.warning("Failed to load state %s: %s", self.path, exc)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        tmp = self.path.with_suffix(".tmp")
        payload = json.dumps(self.data, indent=2, ensure_ascii=False).encode("utf-8")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, self.path)

    def get_offset(self) -> int:
        with self._lock:
            return int(self.data.get("offset", 0))

    def set_offset(self, offset: int) -> None:
        with self._lock:
            self.data["offset"] = int(offset)
            self._save()

    def get_chat(self, chat_id: int, default_mode: str, default_model: str) -> dict[str, str]:
        with self._lock:
            c = self.data["chats"].get(str(chat_id), {})
            conv_id = str(c.get("conversation_id", ""))
            if conv_id and not CONV_ID_RE.fullmatch(conv_id):
                conv_id = ""
            mode = str(c.get("mode", default_mode) or default_mode)
            if mode not in DEFAULT_MODES:
                mode = default_mode
            model = str(c.get("model", default_model))
            if model and not MODEL_RE.fullmatch(model):
                model = ""
            return {"conversation_id": conv_id, "mode": mode, "model": model}

    def update_chat(self, chat_id: int, **kwargs: str) -> None:
        with self._lock:
            key = str(chat_id)
            cur = self.data["chats"].setdefault(key, {})
            cur.update(kwargs)
            self._save()


def _parse_retry_after(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0:
        return None
    return num


class TelegramAPIError(RuntimeError):
    def __init__(self, message: str, http_code: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.http_code = http_code
        self.retry_after = retry_after


class TelegramClient:
    def __init__(self, token: str) -> None:
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}"

    def call(self, method: str, payload: dict[str, Any] | None = None, timeout: int = 25) -> dict[str, Any]:
        url = f"{self.base}/{method}"
        body = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw_detail = ""
            try:
                raw_detail = exc.read().decode("utf-8", errors="replace")
            except Exception as read_exc:
                raw_detail = f"<failed reading error body: {read_exc}>"
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            retry_after: float | None = None
            try:
                err_obj = json.loads(raw_detail)
                if isinstance(err_obj, dict):
                    params = err_obj.get("parameters")
                    if isinstance(params, dict):
                        retry_after = _parse_retry_after(params.get("retry_after"))
            except Exception:
                pass
            detail = redact_secret(raw_detail, self.token)[:300]
            raise TelegramAPIError(
                redact_secret(f"Telegram HTTP {exc.code} on {method}: {detail}", self.token),
                http_code=exc.code,
                retry_after=retry_after,
            ) from None
        except Exception as exc:
            raise TelegramAPIError(redact_secret(f"Telegram error on {method}: {exc}", self.token)) from None
        if not isinstance(data, dict):
            raise TelegramAPIError(
                redact_secret(f"Telegram API non-object response on {method}: {type(data).__name__}", self.token)
            )
        if not data.get("ok"):
            retry_after = None
            params = data.get("parameters")
            if isinstance(params, dict):
                retry_after = _parse_retry_after(params.get("retry_after"))
            code = data.get("error_code")
            http_code = int(code) if isinstance(code, int) and not isinstance(code, bool) else None
            raise TelegramAPIError(
                redact_secret(f"Telegram API error on {method}: {data}", self.token),
                http_code=http_code,
                retry_after=retry_after,
            )
        return data

    def send_text(
        self,
        chat_id: int,
        text: str,
        stop_event: threading.Event | None = None,
        max_retries: int = SEND_MAX_RETRIES,
    ) -> None:
        clean = redact_secret(text, self.token)
        chunks = split_message(clean)
        attempts = max(1, max_retries)
        for idx, chunk in enumerate(chunks):
            for attempt in range(1, attempts + 1):
                try:
                    self.call("sendMessage", {"chat_id": chat_id, "text": chunk})
                    break
                except TelegramAPIError as exc:
                    if exc.http_code in (400, 401, 403, 404) or attempt >= attempts:
                        raise
                    if exc.http_code == 429 and exc.retry_after is not None:
                        delay = min(max(exc.retry_after, 1.0), 30.0)
                    else:
                        delay = min(float(2 ** (attempt - 1)), 16.0)
                    log.warning(
                        "sendMessage failed (attempt %d/%d, retry in %.1fs): %s",
                        attempt,
                        attempts,
                        delay,
                        exc,
                    )
                    if stop_event is not None:
                        if stop_event.wait(delay):
                            raise
                    else:
                        time.sleep(delay)
            if idx + 1 < len(chunks):
                if stop_event is not None:
                    if stop_event.wait(0.15):
                        break
                else:
                    time.sleep(0.15)

    def send_typing(self, chat_id: int) -> None:
        try:
            self.call("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=10)
        except Exception:
            pass


class AgyBridge:
    def __init__(
        self,
        tg: TelegramClient,
        store: StateStore,
        allowed_users: set[int],
        agy_bin: str,
        workdir: str,
        default_mode: str,
        default_model: str,
        print_timeout: str,
        timeout_seconds: int,
    ) -> None:
        self.tg = tg
        self.store = store
        self.allowed_users = allowed_users
        self.agy_bin = agy_bin
        self.workdir = workdir
        self.default_mode = default_mode
        self.default_model = default_model
        self.print_timeout = print_timeout
        self.timeout_seconds = timeout_seconds

        self._stop = threading.Event()
        self._proc_lock = threading.Lock()
        self._busy_chats: set[int] = set()
        self._active_procs: dict[int, subprocess.Popen[str]] = {}
        self._cancelled_chats: set[int] = set()
        self._queued_prompts: dict[int, list[str]] = {}
        self._bypass_until: dict[int, float] = {}
        self._workers: list[threading.Thread] = []

    def _effective_mode(self, chat_id: int, stored_mode: str) -> tuple[str, int]:
        with self._proc_lock:
            exp = self._bypass_until.get(chat_id, 0.0)
            now = time.monotonic()
            if exp > now:
                return "bypass", int(exp - now)
            if exp:
                self._bypass_until.pop(chat_id, None)
                log.info("Temporary bypass mode expired for chat=%s; reverting to %s", chat_id, stored_mode)
        return stored_mode, 0

    def _clear_bypass(self, chat_id: int, reason: str) -> None:
        with self._proc_lock:
            if self._bypass_until.pop(chat_id, None) is not None:
                log.info("Disabled temporary bypass mode for chat=%s (%s)", chat_id, reason)

    def _sanitized_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env.pop("TELEGRAM_BOT_TOKEN", None)
        return env

    def _safe_send(self, chat_id: int, text: str, max_retries: int = SEND_MAX_RETRIES) -> None:
        try:
            self.tg.send_text(chat_id, text, stop_event=self._stop, max_retries=max_retries)
        except Exception as exc:
            log.warning("Failed sending Telegram message to %s: %s", chat_id, exc)

    def request_stop(self) -> None:
        """Async-signal-safe stop request: sets event only, no locks or I/O."""
        self._stop.set()

    def shutdown(self) -> None:
        self._stop.set()
        with self._proc_lock:
            for chat_id in list(self._busy_chats):
                self._kill_locked(chat_id)
            workers = list(self._workers)
        for w in workers:
            w.join(timeout=5.0)

    def _kill_locked(self, chat_id: int) -> bool:
        had_queue = bool(self._queued_prompts.pop(chat_id, None))
        if chat_id not in self._busy_chats:
            return had_queue
        self._cancelled_chats.add(chat_id)
        proc = self._active_procs.get(chat_id)
        if not proc or proc.poll() is not None:
            return True
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return True

    def _is_authorized(self, msg: dict[str, Any]) -> bool:
        from_obj = msg.get("from") or {}
        chat_obj = msg.get("chat") or {}
        if not isinstance(from_obj, dict) or not isinstance(chat_obj, dict):
            return False
        if from_obj.get("is_bot") is True:
            return False
        if chat_obj.get("type") != "private":
            return False
        user_id = from_obj.get("id")
        chat_id = chat_obj.get("id")
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            return False
        if not isinstance(chat_id, int) or isinstance(chat_id, bool):
            return False
        return user_id == chat_id and user_id in self.allowed_users

    def _agy_version(self) -> str:
        try:
            out = subprocess.check_output(
                [self.agy_bin, "--version"],
                cwd=self.workdir,
                env=self._sanitized_env(),
                stderr=subprocess.STDOUT,
                text=True,
                timeout=10,
            )
            return out.strip().splitlines()[-1]
        except Exception as exc:
            return f"error ({exc})"

    def handle_message(self, msg: dict[str, Any]) -> None:
        if not self._is_authorized(msg):
            uid = (msg.get("from") or {}).get("id")
            cid = (msg.get("chat") or {}).get("id")
            log.warning("Ignored unauthorized message from user=%s chat=%s", uid, cid)
            return

        chat_id: int = msg["chat"]["id"]
        text = (msg.get("text") or "").strip()
        if not text:
            self._safe_send(chat_id, "Solo se admiten mensajes de texto.")
            return

        if text.startswith("/"):
            self._handle_command(chat_id, text)
            return

        queued_msg = ""
        worker: threading.Thread | None = None
        with self._proc_lock:
            if chat_id in self._busy_chats:
                q = self._queued_prompts.setdefault(chat_id, [])
                if len(q) >= MAX_QUEUED_PROMPTS:
                    queued_msg = (
                        f"⏳ Cola llena ({MAX_QUEUED_PROMPTS} mensajes pendientes). "
                        "Espera a que termine el turno actual o usa /cancel."
                    )
                else:
                    q.append(text)
                    queued_msg = (
                        f"⏳ Recibido (en cola #{len(q)}). Lo procesaré al terminar el turno actual; "
                        "usa /cancel para detener."
                    )
            else:
                self._busy_chats.add(chat_id)
                self._cancelled_chats.discard(chat_id)
                worker = threading.Thread(target=self._run_prompt_loop, args=(chat_id, text), daemon=False)
                self._workers = [w for w in self._workers if w.is_alive()]
                self._workers.append(worker)

        if worker is not None:
            worker.start()
        elif queued_msg:
            self._safe_send(chat_id, queued_msg, max_retries=1)

    def _handle_command(self, chat_id: int, text: str) -> None:
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        st = self.store.get_chat(chat_id, self.default_mode, self.default_model)

        if cmd in ("/start", "/help"):
            self._safe_send(
                chat_id,
                "Antigravity CLI Bridge (CT 143)\n\n"
                "Envía cualquier texto para continuar la conversación actual.\n"
                "Comandos:\n"
                "• /new — iniciar nueva conversación\n"
                "• /status — estado actual, modo, modelo y versión\n"
                "• /mode [plan|accept-edits|auto|bypass] — ver o cambiar permisos (bypass: temporal 15m)\n"
                "• /model [nombre|default] — ver o fijar modelo\n"
                "• /models — listar modelos disponibles\n"
                "• /cancel — cancelar turno en ejecución",
            )
            return

        if cmd == "/new":
            with self._proc_lock:
                busy = chat_id in self._busy_chats
                if not busy:
                    self._queued_prompts.pop(chat_id, None)
            if busy:
                self._safe_send(chat_id, "⏳ Hay un turno activo. Usa /cancel antes de /new.", max_retries=1)
                return
            self._clear_bypass(chat_id, "/new")
            self.store.update_chat(chat_id, conversation_id="")
            self._safe_send(chat_id, "✅ Conversación reiniciada. El próximo mensaje abrirá un hilo nuevo.")
            return

        if cmd == "/status":
            with self._proc_lock:
                busy = chat_id in self._busy_chats
                queued = len(self._queued_prompts.get(chat_id, ()))
            eff_mode, bypass_rem = self._effective_mode(chat_id, st["mode"])
            mode_label = f"bypass (expira en {bypass_rem}s; base: {st['mode']})" if eff_mode == "bypass" else eff_mode
            conv = st["conversation_id"] or "(nueva)"
            model = st["model"] or "(por defecto)"
            timeout_label = "sin límite (0s)" if self.timeout_seconds == 0 else self.print_timeout
            state_label = f"ocupado ({queued} en cola)" if busy and queued else ("ocupado" if busy else "libre")
            self._safe_send(
                chat_id,
                f"Estado: {state_label}\n"
                f"agy: {self._agy_version()}\n"
                f"Modo: {mode_label}\n"
                f"Modelo: {model}\n"
                f"Conversación: {conv}\n"
                f"Timeout: {timeout_label}",
            )
            return

        if cmd == "/mode":
            eff_mode, bypass_rem = self._effective_mode(chat_id, st["mode"])
            if not arg:
                extra = f" (expira en {bypass_rem}s)" if eff_mode == "bypass" else ""
                self._safe_send(chat_id, f"Modo actual: {eff_mode}{extra}\nOpciones: {', '.join(VALID_MODES)}")
                return
            mode_arg = arg.lower()
            if mode_arg not in VALID_MODES:
                self._safe_send(chat_id, f"❌ Modo inválido. Usa uno de: {', '.join(VALID_MODES)}")
                return
            if mode_arg == "bypass":
                with self._proc_lock:
                    self._bypass_until[chat_id] = time.monotonic() + BYPASS_TTL_SECONDS
                log.warning("Enabled temporary bypass mode for chat=%s (ttl=%ss)", chat_id, BYPASS_TTL_SECONDS)
                self._safe_send(
                    chat_id,
                    f"✅ Modo bypass temporal activado ({BYPASS_TTL_SECONDS // 60} min, --dangerously-skip-permissions). "
                    "No se persiste en disco y se revierte con /mode auto, /new o al expirar.",
                )
            else:
                self._clear_bypass(chat_id, f"/mode {mode_arg}")
                self.store.update_chat(chat_id, mode=mode_arg)
                self._safe_send(chat_id, f"✅ Modo cambiado a: {mode_arg}")
            return

        if cmd == "/model":
            if not arg:
                self._safe_send(chat_id, f"Modelo actual: {st['model'] or '(por defecto)'}")
                return
            if arg.lower() in ("default", "reset", "none"):
                self.store.update_chat(chat_id, model="")
                self._safe_send(chat_id, "✅ Modelo restablecido al valor por defecto de agy.")
                return
            if not MODEL_RE.fullmatch(arg):
                self._safe_send(chat_id, "❌ Nombre de modelo no válido.")
                return
            self.store.update_chat(chat_id, model=arg)
            self._safe_send(chat_id, f"✅ Modelo fijado a: {arg}")
            return

        if cmd == "/models":
            try:
                out = subprocess.check_output(
                    [self.agy_bin, "models"],
                    cwd=self.workdir,
                    env=self._sanitized_env(),
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=20,
                )
                self._safe_send(chat_id, out.strip() or "(sin salida)")
            except Exception as exc:
                self._safe_send(chat_id, f"❌ Error listando modelos: {exc}")
            return

        if cmd == "/cancel":
            with self._proc_lock:
                killed = self._kill_locked(chat_id)
            if killed:
                self._safe_send(chat_id, "🛑 Turno cancelado.")
            else:
                self._safe_send(chat_id, "No hay ningún turno en ejecución.")
            return

        self._safe_send(chat_id, f"Comando desconocido: {cmd}. Usa /help.")

    def _build_cmd(self, st: dict[str, str]) -> list[str]:
        cmd = [
            self.agy_bin,
            "--output-format=json",
            f"--print-timeout={self.timeout_seconds}s",
        ]
        if st["mode"] == "bypass":
            cmd.append("--dangerously-skip-permissions")
        else:
            cmd.append(f"--mode={st['mode']}")
        if st["model"]:
            cmd.append(f"--model={st['model']}")
        if st["conversation_id"]:
            cmd.append(f"--conversation={st['conversation_id']}")
        return cmd

    def _run_prompt_loop(self, chat_id: int, initial_prompt: str) -> None:
        current_prompt = initial_prompt
        cleaned = False
        try:
            while True:
                cancelled = self._run_single_prompt(chat_id, current_prompt)
                with self._proc_lock:
                    if cancelled or chat_id in self._cancelled_chats or self._stop.is_set():
                        self._queued_prompts.pop(chat_id, None)
                        self._active_procs.pop(chat_id, None)
                        self._cancelled_chats.discard(chat_id)
                        self._busy_chats.discard(chat_id)
                        cleaned = True
                        return
                    queued = self._queued_prompts.pop(chat_id, None)
                    if not queued:
                        self._active_procs.pop(chat_id, None)
                        self._cancelled_chats.discard(chat_id)
                        self._busy_chats.discard(chat_id)
                        cleaned = True
                        return
                current_prompt = "\n\n".join(queued)
        except BaseException:
            with self._proc_lock:
                self._queued_prompts.pop(chat_id, None)
                self._active_procs.pop(chat_id, None)
                self._cancelled_chats.discard(chat_id)
                self._busy_chats.discard(chat_id)
                cleaned = True
            raise
        finally:
            if not cleaned:
                with self._proc_lock:
                    self._queued_prompts.pop(chat_id, None)
                    self._active_procs.pop(chat_id, None)
                    self._cancelled_chats.discard(chat_id)
                    self._busy_chats.discard(chat_id)

    def _run_single_prompt(self, chat_id: int, prompt: str) -> bool:
        st = self.store.get_chat(chat_id, self.default_mode, self.default_model)
        eff_mode, _ = self._effective_mode(chat_id, st["mode"])
        run_state = dict(st, mode=eff_mode)
        cmd = self._build_cmd(run_state)

        typing_stop = threading.Event()

        def typing_loop() -> None:
            while not typing_stop.is_set() and not self._stop.is_set():
                self.tg.send_typing(chat_id)
                typing_stop.wait(4.0)

        typer = threading.Thread(target=typing_loop, daemon=True)
        typer.start()

        proc: subprocess.Popen[str] | None = None
        hard_timeout = (self.timeout_seconds + 30) if self.timeout_seconds > 0 else None
        try:
            with self._proc_lock:
                if chat_id in self._cancelled_chats or self._stop.is_set():
                    return True
                proc = subprocess.Popen(
                    cmd,
                    cwd=self.workdir,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=self._sanitized_env(),
                    start_new_session=True,
                )
                self._active_procs[chat_id] = proc

            try:
                stdout, stderr = proc.communicate(input=prompt, timeout=hard_timeout)
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                with self._proc_lock:
                    self._kill_locked(chat_id)
                self._safe_send(chat_id, f"⏱️ Turno cancelado por watchdog ({hard_timeout}s).")
                return True
        except Exception as exc:
            log.exception("Failed launching agy")
            self._safe_send(chat_id, f"❌ Error lanzando agy: {exc}")
            return False
        finally:
            typing_stop.set()
            with self._proc_lock:
                if self._active_procs.get(chat_id) is proc:
                    self._active_procs.pop(chat_id, None)
                was_cancelled = chat_id in self._cancelled_chats

        if was_cancelled:
            return True

        parsed = parse_agy_json(stdout)
        if parsed:
            conv_id = str(parsed.get("conversation_id") or "")
            if conv_id and CONV_ID_RE.fullmatch(conv_id):
                self.store.update_chat(chat_id, conversation_id=conv_id)
        self._safe_send(chat_id, format_agy_result(parsed, rc, stdout, stderr))
        return False

    def run_forever(self) -> None:
        me = self.tg.call("getMe", timeout=15).get("result", {})
        log.info(
            "Bot online as @%s (id=%s), allowed_users=%s, default_mode=%s",
            me.get("username"),
            me.get("id"),
            sorted(self.allowed_users),
            self.default_mode,
        )
        backoff = 2
        try:
            while not self._stop.is_set():
                offset = self.store.get_offset()
                try:
                    res = self.tg.call(
                        "getUpdates",
                        {"offset": offset, "timeout": 15, "allowed_updates": ["message"]},
                        timeout=25,
                    )
                    backoff = 2
                    for upd in res.get("result", []):
                        upd_id = int(upd["update_id"])
                        self.store.set_offset(upd_id + 1)
                        msg = upd.get("message")
                        if isinstance(msg, dict):
                            try:
                                self.handle_message(msg)
                            except Exception as exc:
                                log.exception("Unhandled error processing update %s: %s", upd_id, exc)
                except Exception as exc:
                    if self._stop.is_set():
                        break
                    log.warning("Polling error (retry in %ss): %s", backoff, exc)
                    self._stop.wait(backoff)
                    backoff = min(backoff * 2, 30)
        finally:
            log.info("Shutting down bridge and active workers...")
            self.shutdown()


def main() -> int:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or token.startswith("<") or ":" not in token:
        log.error(
            "TELEGRAM_BOT_TOKEN no configurado en /etc/agy-telegram-bot.env. "
            "Edita el fichero con el token de @BotFather y ejecuta: sudo systemctl restart agy-telegram-bot"
        )
        return EX_CONFIG

    allowed_raw = os.environ.get("TELEGRAM_ALLOWED_USERS", "").strip()
    try:
        allowed_users = parse_allowed_ids(allowed_raw)
    except ValueError as exc:
        log.error("TELEGRAM_ALLOWED_USERS inválido: %s", exc)
        return EX_CONFIG
    if not allowed_users:
        log.error("TELEGRAM_ALLOWED_USERS está vacío; se requiere al menos un user_id.")
        return EX_CONFIG

    default_mode = os.environ.get("AGY_DEFAULT_MODE", "auto").strip()
    if default_mode not in DEFAULT_MODES:
        log.error("AGY_DEFAULT_MODE inválido (%r); usa uno de %s", default_mode, DEFAULT_MODES)
        return EX_CONFIG

    agy_bin = os.environ.get("AGY_BIN", "/usr/local/bin/agy").strip()
    if not os.path.isfile(agy_bin) or not os.access(agy_bin, os.X_OK):
        log.error("AGY_BIN no ejecutable: %r", agy_bin)
        return EX_CONFIG

    print_timeout = os.environ.get("AGY_PRINT_TIMEOUT", "0s").strip()
    try:
        timeout_seconds = parse_timeout_seconds(print_timeout)
    except ValueError as exc:
        log.error("%s", exc)
        return EX_CONFIG

    workdir = os.environ.get("AGY_WORKDIR", "/home/<TU_USUARIO>").strip()
    default_model = os.environ.get("AGY_DEFAULT_MODEL", "").strip()
    if default_model and not MODEL_RE.fullmatch(default_model):
        log.error("AGY_DEFAULT_MODEL inválido: %r", default_model)
        return EX_CONFIG

    state_file = Path(
        os.environ.get("AGY_STATE_FILE", "/home/<TU_USUARIO>/.local/state/agy-telegram-bot/state.json")
    )

    tg = TelegramClient(token)
    store = StateStore(state_file)
    bridge = AgyBridge(
        tg=tg,
        store=store,
        allowed_users=allowed_users,
        agy_bin=agy_bin,
        workdir=workdir,
        default_mode=default_mode,
        default_model=default_model,
        print_timeout=print_timeout,
        timeout_seconds=timeout_seconds,
    )

    def _on_signal(_signum: int, _frame: Any) -> None:
        bridge.request_stop()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    bridge.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
