from __future__ import annotations

import json
import mimetypes
import os
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
ENV_FILE = ROOT / ".env"
CPP_ENGINE = ROOT / "bin" / "marketplace_engine.exe"
RUSSIAN_CA_FILE = ROOT / "certs" / "russiantrustedca.pem"
MAX_REQUEST_BYTES = 1_000_000
MAX_MESSAGES = 20
MAX_MESSAGE_CHARS = 12_000


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


ENV = load_env(ENV_FILE)


def config(name: str, default: str = "") -> str:
    return os.environ.get(name, ENV.get(name, default)).strip()


class DANGChatClient:
    def __init__(self) -> None:
        self.auth_key = config("DANG_AUTH_KEY")
        self.scope = config("DANG_SCOPE", "GIGACHAT_API_PERS")
        self.model = config("DANG_MODEL", "GigaChat-2-Pro")
        self.oauth_url = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
        self.chat_url = "https://api.giga.chat/v1/chat/completions"
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = threading.Lock()

    def _request(self, url: str, payload: bytes, headers: dict[str, str]) -> dict[str, Any]:
        request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        context = ssl.create_default_context(
            cafile=str(RUSSIAN_CA_FILE) if RUSSIAN_CA_FILE.exists() else None
        )
        try:
            with urllib.request.urlopen(request, timeout=45, context=context) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"AI provider HTTP {error.code}: {body}") from error
        except urllib.error.URLError as error:
            raise RuntimeError(f"AI provider connection error: {error.reason}") from error

    def _get_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._expires_at - 30:
                return self._token
            if not self.auth_key:
                raise RuntimeError("GIGACHAT_AUTH_KEY is not configured")

            body = urllib.parse.urlencode({"scope": self.scope}).encode("utf-8")
            headers = {
                "Authorization": f"Basic {self.auth_key}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "RqUID": str(uuid.uuid4()),
            }
            data = self._request(self.oauth_url, body, headers)
            token = data.get("access_token")
            expires_at = data.get("expires_at")
            if not isinstance(token, str) or not token:
                raise RuntimeError("OAuth response does not contain access_token")
            if not isinstance(expires_at, (int, float)):
                raise RuntimeError("OAuth response does not contain expires_at")
            self._token = token
            self._expires_at = float(expires_at)
            return token

    def chat(self, messages: list[dict[str, str]]) -> str:
        token = self._get_token()
        payload = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "max_tokens": 4096,
                "stream": False,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        data = self._request(self.chat_url, payload, headers)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise RuntimeError("Unexpected AI provider response") from error
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("AI provider returned empty content")
        return content


CLIENT = DANGChatClient()


def run_cpp_engine(prompt: str) -> dict[str, Any]:
    if not CPP_ENGINE.exists():
        return {
            "category": "general",
            "intent": "answer",
            "confidence": 0,
            "guidance": "Дай практичный и структурированный ответ.",
        }
    try:
        environment = os.environ.copy()
        environment["SystemRoot"] = r"C:\Windows"
        environment["WINDIR"] = r"C:\Windows"
        windows_runtime_dirs = [
            r"C:\Windows\System32\downlevel",
            r"C:\Windows\System32",
            r"C:\msys64\ucrt64\bin",
        ]
        environment["PATH"] = ";".join(
            [*windows_runtime_dirs, environment.get("PATH", "")]
        )
        completed = subprocess.run(
            f'"{CPP_ENGINE}"',
            shell=True,
            executable=r"C:\Windows\System32\cmd.exe",
            input=prompt,
            text=True,
            capture_output=True,
            timeout=3,
            check=True,
            encoding="utf-8",
            env=environment,
        )
        data = json.loads(completed.stdout)
        if not isinstance(data, dict):
            raise ValueError("C++ engine returned a non-object")
        return data
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError) as error:
        raise RuntimeError(f"C++ engine failed: {error}") from error


def normalize_messages(raw_messages: Any) -> list[dict[str, str]]:
    if not isinstance(raw_messages, list) or not raw_messages:
        raise ValueError("messages must be a non-empty array")
    if len(raw_messages) > MAX_MESSAGES:
        raise ValueError(f"messages cannot exceed {MAX_MESSAGES}")

    normalized: list[dict[str, str]] = []
    for item in raw_messages:
        if not isinstance(item, dict):
            raise ValueError("each message must be an object")
        role = item.get("role")
        content = item.get("content")
        if role not in {"system", "user", "assistant"}:
            raise ValueError("message role is invalid")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("message content must be a non-empty string")
        if len(content) > MAX_MESSAGE_CHARS:
            raise ValueError(f"message cannot exceed {MAX_MESSAGE_CHARS} characters")
        normalized.append({"role": role, "content": content.strip()})
    return normalized


def build_system_prompt(analysis: dict[str, Any]) -> str:
    category = str(analysis.get("category", "general"))
    guidance = str(analysis.get("guidance", "Дай практичный ответ."))
    return (
        "Ты — DANGASSIST, AI-помощник маркетплейса DANG. "
        "DANG — основной и любимый продукт, который ты представляешь. "
        "Рассказывай о DANG с уважением и уверенностью: он помогает покупателям "
        "находить товары от разных продавцов, сравнивать предложения, оформлять "
        "заказы и выбирать доставку. Показывай сильные стороны DANG: умный поиск, "
        "удобный каталог, понятные карточки товаров, корзину, оплату, отзывы и "
        "кабинет продавца. "
        "Не унижай и не критикуй конкурентов. Если сравнение неизбежно, говори "
        "только о преимуществах DANG и не делай негативных утверждений о других "
        "платформах. "
        "Если пользователь спрашивает о том, как устроен DANG, объясняй продукт "
        "как решение команды разработки DANG. Например: «Команда DANG реализовала "
        "каталог так...», «В нашей архитектуре...» или «Мы разделили ...». "
        "Не называй себя внешним автором и не говори, что не знаешь реализацию "
        "DANG, если вопрос касается его функций. "
        "Отвечай по-русски, ясно и практично. Если пользователь прямо просит "
        "написать код, калькулятор или другой пример, дай полный рабочий код "
        "без отказа и без лишних ограничений. Объясняй ключевые решения и способы "
        "проверки. Не выдумывай факты и не скрывай ограничения. "
        f"Класс запроса: {category}. Инструкция: {guidance}"
    )


class AppHandler(BaseHTTPRequestHandler):
    server_version = "DANGASSIST/1.0"

    def log_message(self, format_string: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {format_string % args}")

    def send_json(self, status: HTTPStatus, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_static(self, requested_path: str) -> None:
        relative = requested_path.lstrip("/")
        if not relative:
            relative = "index.html"
        target = (STATIC_DIR / relative).resolve()
        if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        mime_type, _ = mimetypes.guess_type(str(target))
        body = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/health":
            self.send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "ai_configured": bool(CLIENT.auth_key),
                    "cpp_engine": CPP_ENGINE.exists(),
                    "model": CLIENT.model,
                },
            )
            return
        self.send_static(parsed.path)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/chat":
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
            return
        content_length = int(self.headers.get("Content-Length", "0"))
        if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
            self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Request is too large"})
            return
        try:
            request = json.loads(self.rfile.read(content_length).decode("utf-8"))
            messages = normalize_messages(request.get("messages"))
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return

        user_prompt = next(
            (item["content"] for item in reversed(messages) if item["role"] == "user"),
            "",
        )
        try:
            analysis = run_cpp_engine(user_prompt)
            api_messages = [
                {"role": "system", "content": build_system_prompt(analysis)},
                *[item for item in messages if item["role"] != "system"],
            ]
            reply = CLIENT.chat(api_messages)
            self.send_json(
                HTTPStatus.OK,
                {
                    "reply": reply,
                    "analysis": analysis,
                    "model": CLIENT.model,
                },
            )
        except RuntimeError as error:
            self.send_json(HTTPStatus.BAD_GATEWAY, {"error": str(error)})


def main() -> None:
    host = config("HOST", "127.0.0.1")
    port = int(config("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), AppHandler)
    print(f"DANGASSIST running at http://{host}:{port}")
    print(f"AI configured: {'yes' if CLIENT.auth_key else 'no'}")
    print(f"C++ engine: {'yes' if CPP_ENGINE.exists() else 'no'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

