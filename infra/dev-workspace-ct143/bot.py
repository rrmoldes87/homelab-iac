#!/usr/bin/env python3
"""Telegram long-polling bridge for Antigravity CLI (`agy`) on CT 143.

Pure Python 3 stdlib (no external packages). Strictly enforces a Telegram user/chat
allowlist, passes prompts via stdin (immune to CLI flag injection and ps exposure),
serializes turns per chat without race windows, persists per-chat conversation IDs,
and exits with EX_CONFIG (78) if unconfigured.
"""

from __future__ import annotations

import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EX_CONFIG = 78
VALID_MODES = ("plan", "accept-edits", "auto")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$")
TELEGRAM_MAX_LEN = 4000

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("agy-telegram-bot")


def redact_secret(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "<REDACTED>")
    return text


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
        ids.add(int(part))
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
            return {
                "conversation_id": str(c.get("conversation_id", "")),
                "mode": str(c.get("mode", default_mode) or default_mode),
                "model": str(c.get("model", default_model)),
            }

    def update_chat(self, chat_id: int, **kwargs: str) -> None:
        with self._lock:
            key = str(chat_id)
            cur = self.data["chats"].setdefault(key, {})
            cur.update(kwargs)
            self._save()


class TelegramClient:
    def __init__(self, token: str) -> None:
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}"

    def call(self, method: str, payload: dict[str, Any] | None = None, timeout: int = 45) -> dict[str, Any]:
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
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(redact_secret(f"Telegram HTTP {exc.code} on {method}: {detail}", self.token)) from None
        except Exception as exc:
            raise RuntimeError(redact_secret(f"Telegram error on {method}: {exc}", self.token)) from None
        if not data.get("ok"):
            raise RuntimeError(redact_secret(f"Telegram API error on {method}: {data}", self.token))
        return data

    def send_text(self, chat_id: int, text: str) -> None:
        for chunk in split_message(text):
            self.call("sendMessage", {"chat_id": chat_id, "text": chunk})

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
    ) -> None:
        self.tg = tg
        self.store = store
        self.allowed_users = allowed_users
        self.agy_bin = agy_bin
        self.workdir = workdir
        self.default_mode = default_mode
        self.default_model = default_model
        self.print_timeout = print_timeout

        self._stop = threading.Event()
        self._proc_lock = threading.Lock()
        self._busy_chats: set[int] = set()
        self._active_procs: dict[int, subprocess.Popen[str]] = {}
        self._cancelled_chats: set[int] = set()

    def stop(self) -> None:
        self._stop.set()
        with self._proc_lock:
            for chat_id in list(self._busy_chats):
                self._kill_locked(chat_id)

    def _kill_locked(self, chat_id: int) -> bool:
        if chat_id not in self._busy_chats:
            return False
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
        user_id = msg.get("from", {}).get("id")
        chat = msg.get("chat", {})
        chat_id = chat.get("id")
        chat_type = chat.get("type")
        if chat_type != "private":
            return False
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            return False
        if not isinstance(chat_id, int) or isinstance(chat_id, bool):
            return False
        return user_id in self.allowed_users and chat_id in self.allowed_users

    def _agy_version(self) -> str:
        try:
            out = subprocess.check_output(
                [self.agy_bin, "--version"],
                cwd=self.workdir,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=10,
            )
            return out.strip().splitlines()[-1]
        except Exception as exc:
            return f"error ({exc})"

    def handle_message(self, msg: dict[str, Any]) -> None:
        if not self._is_authorized(msg):
            uid = msg.get("from", {}).get("id")
            cid = msg.get("chat", {}).get("id")
            log.warning("Ignored unauthorized message from user=%s chat=%s", uid, cid)
            return

        chat_id: int = msg["chat"]["id"]
        text = (msg.get("text") or "").strip()
        if not text:
            self.tg.send_text(chat_id, "Solo se admiten mensajes de texto.")
            return

        if text.startswith("/"):
            self._handle_command(chat_id, text)
            return

        with self._proc_lock:
            if chat_id in self._busy_chats:
                self.tg.send_text(chat_id, "⏳ Ya hay un turno de Antigravity en ejecución. Usa /cancel para detenerlo.")
                return
            self._busy_chats.add(chat_id)
            self._cancelled_chats.discard(chat_id)

        t = threading.Thread(target=self._run_prompt, args=(chat_id, text), daemon=True)
        t.start()

    def _handle_command(self, chat_id: int, text: str) -> None:
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        st = self.store.get_chat(chat_id, self.default_mode, self.default_model)

        if cmd in ("/start", "/help"):
            self.tg.send_text(
                chat_id,
                "Antigravity CLI Bridge (CT 143)\n\n"
                "Envía cualquier texto para continuar la conversación actual.\n"
                "Comandos:\n"
                "• /new — iniciar nueva conversación\n"
                "• /status — estado actual, modo, modelo y versión\n"
                "• /mode [plan|accept-edits|auto] — ver o cambiar permisos\n"
                "• /model [nombre|default] — ver o fijar modelo\n"
                "• /models — listar modelos disponibles\n"
                "• /cancel — cancelar turno en ejecución",
            )
            return

        if cmd == "/new":
            with self._proc_lock:
                if chat_id in self._busy_chats:
                    self.tg.send_text(chat_id, "⏳ Hay un turno activo. Usa /cancel antes de /new.")
                    return
            self.store.update_chat(chat_id, conversation_id="")
            self.tg.send_text(chat_id, "✅ Conversación reiniciada. El próximo mensaje abrirá un hilo nuevo.")
            return

        if cmd == "/status":
            with self._proc_lock:
                busy = chat_id in self._busy_chats
            conv = st["conversation_id"] or "(nueva)"
            model = st["model"] or "(por defecto)"
            self.tg.send_text(
                chat_id,
                f"Estado: {'ocupado' if busy else 'libre'}\n"
                f"agy: {self._agy_version()}\n"
                f"Modo: {st['mode']}\n"
                f"Modelo: {model}\n"
                f"Conversación: {conv}\n"
                f"Timeout: {self.print_timeout}",
            )
            return

        if cmd == "/mode":
            if not arg:
                self.tg.send_text(chat_id, f"Modo actual: {st['mode']}\nOpciones: {', '.join(VALID_MODES)}")
                return
            if arg not in VALID_MODES:
                self.tg.send_text(chat_id, f"❌ Modo inválido. Usa uno de: {', '.join(VALID_MODES)}")
                return
            self.store.update_chat(chat_id, mode=arg)
            self.tg.send_text(chat_id, f"✅ Modo cambiado a: {arg}")
            return

        if cmd == "/model":
            if not arg:
                self.tg.send_text(chat_id, f"Modelo actual: {st['model'] or '(por defecto)'}")
                return
            if arg.lower() in ("default", "reset", "none"):
                self.store.update_chat(chat_id, model="")
                self.tg.send_text(chat_id, "✅ Modelo restablecido al valor por defecto de agy.")
                return
            if not MODEL_RE.match(arg):
                self.tg.send_text(chat_id, "❌ Nombre de modelo no válido.")
                return
            self.store.update_chat(chat_id, model=arg)
            self.tg.send_text(chat_id, f"✅ Modelo fijado a: {arg}")
            return

        if cmd == "/models":
            try:
                out = subprocess.check_output(
                    [self.agy_bin, "models"],
                    cwd=self.workdir,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=20,
                )
                self.tg.send_text(chat_id, out.strip() or "(sin salida)")
            except Exception as exc:
                self.tg.send_text(chat_id, f"❌ Error listando modelos: {exc}")
            return

        if cmd == "/cancel":
            with self._proc_lock:
                killed = self._kill_locked(chat_id)
            if killed:
                self.tg.send_text(chat_id, "🛑 Turno cancelado.")
            else:
                self.tg.send_text(chat_id, "No hay ningún turno en ejecución.")
            return

        self.tg.send_text(chat_id, f"Comando desconocido: {cmd}. Usa /help.")

    def _run_prompt(self, chat_id: int, prompt: str) -> None:
        st = self.store.get_chat(chat_id, self.default_mode, self.default_model)
        cmd = [
            self.agy_bin,
            "--output-format",
            "json",
            "--mode",
            st["mode"],
            "--print-timeout",
            self.print_timeout,
        ]
        if st["model"]:
            cmd.extend(["--model", st["model"]])
        if st["conversation_id"]:
            cmd.extend(["--conversation", st["conversation_id"]])

        typing_stop = threading.Event()

        def typing_loop() -> None:
            while not typing_stop.is_set() and not self._stop.is_set():
                self.tg.send_typing(chat_id)
                typing_stop.wait(4.0)

        typer = threading.Thread(target=typing_loop, daemon=True)
        typer.start()

        proc: subprocess.Popen[str] | None = None
        try:
            with self._proc_lock:
                if chat_id in self._cancelled_chats or self._stop.is_set():
                    return
                env = os.environ.copy()
                env.pop("TELEGRAM_BOT_TOKEN", None)
                proc = subprocess.Popen(
                    cmd,
                    cwd=self.workdir,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                    start_new_session=True,
                )
                self._active_procs[chat_id] = proc

            stdout, stderr = proc.communicate(input=prompt)
            rc = proc.returncode
        except Exception as exc:
            log.exception("Failed launching agy")
            self.tg.send_text(chat_id, f"❌ Error lanzando agy: {exc}")
            return
        finally:
            typing_stop.set()
            with self._proc_lock:
                if self._active_procs.get(chat_id) is proc:
                    self._active_procs.pop(chat_id, None)
                was_cancelled = chat_id in self._cancelled_chats
                self._cancelled_chats.discard(chat_id)
                self._busy_chats.discard(chat_id)

        if was_cancelled:
            return

        parsed = parse_agy_json(stdout)
        if parsed:
            conv_id = str(parsed.get("conversation_id") or "")
            if conv_id:
                self.store.update_chat(chat_id, conversation_id=conv_id)
            status = str(parsed.get("status") or "")
            response = str(parsed.get("response") or "").strip()
            if rc == 0 and status in ("", "SUCCESS"):
                self.tg.send_text(chat_id, response or "(respuesta vacía)")
                return
            err_msg = response or stderr.strip()[:600] or f"exit={rc} status={status}"
            self.tg.send_text(chat_id, f"⚠️ agy terminó con estado {status or rc}:\n{err_msg}")
            return

        err_tail = (stderr or stdout).strip()[-800:]
        self.tg.send_text(
            chat_id,
            f"❌ Error ejecutando agy (exit={rc}). Si el hilo anterior falló, usa /new.\n{err_tail}",
        )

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
        while not self._stop.is_set():
            offset = self.store.get_offset()
            try:
                res = self.tg.call(
                    "getUpdates",
                    {"offset": offset, "timeout": 30, "allowed_updates": ["message"]},
                    timeout=40,
                )
                backoff = 2
                for upd in res.get("result", []):
                    upd_id = int(upd["update_id"])
                    self.store.set_offset(upd_id + 1)
                    msg = upd.get("message")
                    if isinstance(msg, dict):
                        self.handle_message(msg)
            except Exception as exc:
                if self._stop.is_set():
                    break
                log.warning("Polling error (retry in %ss): %s", backoff, exc)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 30)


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
    except ValueError:
        log.error("TELEGRAM_ALLOWED_USERS inválido: %r", allowed_raw)
        return EX_CONFIG
    if not allowed_users:
        log.error("TELEGRAM_ALLOWED_USERS está vacío; se requiere al menos un user_id.")
        return EX_CONFIG

    default_mode = os.environ.get("AGY_DEFAULT_MODE", "auto").strip()
    if default_mode not in VALID_MODES:
        log.error("AGY_DEFAULT_MODE inválido (%r); usa uno de %s", default_mode, VALID_MODES)
        return EX_CONFIG

    agy_bin = os.environ.get("AGY_BIN", "/usr/local/bin/agy").strip()
    workdir = os.environ.get("AGY_WORKDIR", "/home/<TU_USUARIO>").strip()
    default_model = os.environ.get("AGY_DEFAULT_MODEL", "").strip()
    print_timeout = os.environ.get("AGY_PRINT_TIMEOUT", "300s").strip()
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
    )

    def _on_signal(signum: int, _frame: Any) -> None:
        log.info("Received signal %s, shutting down cleanly...", signum)
        bridge.stop()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    bridge.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
