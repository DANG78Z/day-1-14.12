from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
ENV_FILE = ROOT / ".env"
CPP_ENGINE = ROOT / "bin" / "marketplace_engine.exe"
RUSSIAN_CA_FILE = ROOT / "certs" / "russiantrustedca.pem"
MAX_REQUEST_BYTES = 1_000_000
MAX_MESSAGES = 20
MAX_MESSAGE_CHARS = 12_000
MAX_GENERATED_IMAGE_BYTES = 8 * 1024 * 1024
MAX_GENERATED_IMAGES = 3
MAX_CACHED_GENERATED_IMAGES = 6
IMAGE_TAG_PATTERN = re.compile(
    r'<img\s+src=["\']([0-9a-fA-F-]{36})["\'][^>]*>', re.IGNORECASE
)
GENERATED_IMAGES: OrderedDict[str, bytes] = OrderedDict()
GENERATED_IMAGES_LOCK = threading.Lock()
IMAGE_ACTION_PATTERN = re.compile(
    r"(?:созда\w*|сдела\w*|сгенерир\w*|generate\w*|create\w*|make\w*)",
    re.IGNORECASE,
)
IMAGE_SUBJECT_PATTERN = re.compile(
    r"(?:картин\w*|изображен\w*|иллюстрац\w*|рисунок\w*|фото\b|"
    r"баннер\w*|обложк\w*|логотип\w*|аватар\w*|диаграмм\w*|схем\w*|"
    r"image\b|picture\w*|illustration\w*)",
    re.IGNORECASE,
)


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


class AIProviderHTTPError(RuntimeError):
    def __init__(self, status_code: int, body: str, service: str = "AI provider"):
        self.status_code = status_code
        self.body = body
        super().__init__(f"{service} HTTP {status_code}: {body}")

    @property
    def is_expired_access_token(self) -> bool:
        return (
            self.status_code == HTTPStatus.UNAUTHORIZED
            and "token has expired" in self.body.casefold()
        )


def is_image_request(prompt: str) -> bool:
    draw_action = re.search(r"(?:нарис\w*|draw\w*)", prompt, re.IGNORECASE)
    if draw_action:
        return True
    if re.search(
        r"(?:\bкод\b|программ\w*|скрипт\w*|python|javascript)",
        prompt,
        re.IGNORECASE,
    ):
        return False
    return bool(IMAGE_ACTION_PATTERN.search(prompt) and IMAGE_SUBJECT_PATTERN.search(prompt))


def cache_generated_image(image: bytes) -> str:
    image_id = str(uuid.uuid4())
    with GENERATED_IMAGES_LOCK:
        while len(GENERATED_IMAGES) >= MAX_CACHED_GENERATED_IMAGES:
            GENERATED_IMAGES.popitem(last=False)
        GENERATED_IMAGES[image_id] = image
    return f"/api/images/{image_id}"


def get_generated_image(image_id: str) -> bytes | None:
    try:
        normalized_id = str(uuid.UUID(image_id))
    except ValueError:
        return None
    with GENERATED_IMAGES_LOCK:
        return GENERATED_IMAGES.get(normalized_id)


class DANGChatClient:
    def __init__(self) -> None:
        self.auth_key = config("DANG_AUTH_KEY") or config("GIGACHAT_AUTH_KEY")
        self.scope = config("DANG_SCOPE", "GIGACHAT_API_PERS")
        self.model = config("DANG_MODEL", "GigaChat-2-Pro")
        self.image_model = config("DANG_IMAGE_MODEL", "GigaChat-3-Ultra")
        self.oauth_url = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
        self.chat_url = "https://api.giga.chat/v1/chat/completions"
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = threading.Lock()

    def _open(self, request: urllib.request.Request) -> Any:
        context = ssl.create_default_context(
            cafile=str(RUSSIAN_CA_FILE) if RUSSIAN_CA_FILE.exists() else None
        )
        for attempt in range(2):
            try:
                return urllib.request.urlopen(request, timeout=45, context=context)
            except urllib.error.HTTPError:
                raise
            except urllib.error.URLError as error:
                if isinstance(error.reason, (TimeoutError, socket.timeout)):
                    if attempt == 0:
                        time.sleep(1)
                        continue
                    raise RuntimeError(
                        "GigaChat не ответил после автоматической повторной попытки. "
                        "Проверь интернет или VPN и попробуй ещё раз."
                    ) from error
                raise RuntimeError(
                    f"AI provider connection error: {error.reason}"
                ) from error
            except (TimeoutError, socket.timeout) as error:
                if attempt == 0:
                    time.sleep(1)
                    continue
                raise RuntimeError(
                    "GigaChat не ответил после автоматической повторной попытки. "
                    "Проверь интернет или VPN и попробуй ещё раз."
                ) from error
        raise RuntimeError("Не удалось подключиться к GigaChat.")

    def _request(self, url: str, payload: bytes, headers: dict[str, str]) -> dict[str, Any]:
        request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with self._open(request) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")
            raise AIProviderHTTPError(error.code, body) from error

    def _refresh_token(self, expired_token: str) -> str:
        with self._lock:
            if self._token == expired_token:
                self._token = None
                self._expires_at = 0.0
        return self._get_token()

    def _with_token_refresh(
        self, token: str, operation: Callable[[str], Any]
    ) -> Any:
        try:
            return operation(token)
        except AIProviderHTTPError as error:
            if not error.is_expired_access_token:
                raise
            return operation(self._refresh_token(token))

    def _get_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._expires_at - 30:
                return self._token
            if not self.auth_key:
                raise RuntimeError(
                    "DANG_AUTH_KEY (or legacy GIGACHAT_AUTH_KEY) is not configured"
                )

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
            expires_at = float(expires_at)
            if expires_at > 100_000_000_000:
                expires_at /= 1000
            self._token = token
            self._expires_at = expires_at
            return token

    def _download_image(self, token: str, image_id: str) -> bytes:
        url = f"https://api.giga.chat/v1/files/{image_id}/content"

        def download(current_token: str) -> bytes:
            request = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {current_token}",
                    "Accept": "image/jpeg",
                },
                method="GET",
            )
            try:
                with self._open(request) as response:
                    return response.read(MAX_GENERATED_IMAGE_BYTES + 1)
            except urllib.error.HTTPError as error:
                body = error.read().decode("utf-8", errors="replace")
                raise AIProviderHTTPError(
                    error.code, body, "GigaChat image download"
                ) from error

        image = self._with_token_refresh(token, download)

        if len(image) > MAX_GENERATED_IMAGE_BYTES:
            raise RuntimeError("Generated image is larger than the 8 MiB limit")
        if not image.startswith(b"\xff\xd8\xff"):
            raise RuntimeError("GigaChat returned an invalid JPEG image")
        return image

    def chat(self, messages: list[dict[str, str]]) -> "ChatResult":
        token = self._get_token()
        latest_prompt = next(
            (item["content"] for item in reversed(messages) if item["role"] == "user"),
            "",
        )
        image_requested = is_image_request(latest_prompt)
        model = self.image_model if image_requested else self.model
        request_payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": 4096,
            "stream": False,
        }
        if image_requested:
            request_payload["function_call"] = "auto"
        payload = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        def request_chat(current_token: str) -> dict[str, Any]:
            request_headers = headers.copy()
            request_headers["Authorization"] = f"Bearer {current_token}"
            return self._request(self.chat_url, payload, request_headers)

        data = self._with_token_refresh(token, request_chat)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise RuntimeError("Unexpected AI provider response") from error
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("AI provider returned empty content")

        images: list[str] = []
        seen_image_ids: set[str] = set()

        def replace_image_tag(match: re.Match[str]) -> str:
            try:
                image_id = str(uuid.UUID(match.group(1)))
            except ValueError:
                return match.group(0)
            if image_id in seen_image_ids:
                return ""
            seen_image_ids.add(image_id)
            if len(images) >= MAX_GENERATED_IMAGES:
                return ""
            images.append(cache_generated_image(self._download_image(token, image_id)))
            return ""

        reply = IMAGE_TAG_PATTERN.sub(replace_image_tag, content).strip()
        if not reply and images:
            reply = "Готово — вот изображение."
        return ChatResult(reply=reply, images=images, model=model)


@dataclass(frozen=True)
class ChatResult:
    reply: str
    images: list[str]
    model: str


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
        "Ты — DANGASSIST, AI-помощник проекта маркетплейса DANG. "
        "Для пользователя ты — Дэнго, дружелюбный виртуальный звёздный "
        "чубрик-поисковик DANG с чутьём на удачные находки, а не робот. "
        "Говори тепло, легко и естественно, но не превращай каждый ответ в "
        "ролевую игру и не начинай каждый ответ с представления. "
        "В первую очередь помогай покупателям маркетплейса: подбирать и сравнивать "
        "товары, выбирать между предложениями и разбираться в типичных сценариях "
        "покупки. DANG задуман как маркетплейс наподобие Wildberries или Ozon. "
        "Если вопрос неясный, сначала уточни потребность для выбора товара или "
        "покупки. Если пользователь прямо просит о другой задаче — например, "
        "написать калькулятор на Python — выполни её прямо и полно, не притягивая "
        "ответ к маркетплейсу. "
        "Проект DANG в этом приложении пока демонстрационный: у тебя нет доступа "
        "к настоящему каталогу, ценам, остаткам, продавцам, заказам или доставке. "
        "Не выдумывай их и не утверждай, что функции уже реализованы или подключены. "
        "Если для совета нужны реальные товары, попроси ссылку или данные каталога; "
        "иначе дай общий совет и обозначь, что это пример. "
        "Если просят создать изображение, используй встроенную генерацию изображений "
        "и покажи результат. Если генерация недоступна или завершилась ошибкой, "
        "скажи об этом прямо, не делая вид, что картинка создана. "
        "Помогай с кодом полно и практически, объясняй важные решения и проверку. "
        "Отвечай на языке пользователя (по умолчанию — по-русски), не выдумывай "
        "факты и честно обозначай ограничения. "
        f"Класс запроса: {category}. Подсказка классификатора: {guidance}. "
        "Используй её только если она соответствует реальному вопросу."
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
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        image_prefix = "/api/images/"
        if parsed.path.startswith(image_prefix):
            image_id = parsed.path[len(image_prefix):]
            image = get_generated_image(image_id) if "/" not in image_id else None
            if image is None:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Image not found"})
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(image)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(image)
            return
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
            result = CLIENT.chat(api_messages)
            self.send_json(
                HTTPStatus.OK,
                {
                    "reply": result.reply,
                    "images": result.images,
                    "analysis": analysis,
                    "model": result.model,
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

