import json
import subprocess
import threading
import unittest
from pathlib import Path
from urllib.request import urlopen
from unittest.mock import patch

import app


ROOT = Path(__file__).resolve().parents[1]


class AppTests(unittest.TestCase):
    def test_legacy_gigachat_auth_key_is_supported(self) -> None:
        with patch.dict("os.environ", {}, clear=True), patch.object(
            app, "ENV", {"GIGACHAT_AUTH_KEY": "legacy-test-key"}
        ):
            self.assertEqual(app.DANGChatClient().auth_key, "legacy-test-key")

    def test_dang_auth_key_takes_precedence(self) -> None:
        with patch.dict("os.environ", {}, clear=True), patch.object(
            app,
            "ENV",
            {
                "DANG_AUTH_KEY": "current-test-key",
                "GIGACHAT_AUTH_KEY": "legacy-test-key",
            },
        ):
            self.assertEqual(app.DANGChatClient().auth_key, "current-test-key")

    def test_get_token_normalizes_millisecond_expiration(self) -> None:
        client = app.DANGChatClient()
        expires_at_ms = (app.time.time() + 1800) * 1000
        with patch.object(
            client,
            "_request",
            return_value={
                "access_token": "test-token",
                "expires_at": expires_at_ms,
            },
        ) as request:
            self.assertEqual(client._get_token(), "test-token")
            self.assertEqual(client._get_token(), "test-token")

        self.assertAlmostEqual(
            client._expires_at, expires_at_ms / 1000, delta=1
        )
        request.assert_called_once()

    def test_get_token_preserves_seconds_expiration(self) -> None:
        client = app.DANGChatClient()
        expires_at_seconds = app.time.time() + 1800
        with patch.object(
            client,
            "_request",
            return_value={
                "access_token": "test-token",
                "expires_at": expires_at_seconds,
            },
        ):
            client._get_token()

        self.assertAlmostEqual(
            client._expires_at, expires_at_seconds, delta=1
        )

    def test_normalize_messages(self) -> None:
        messages = app.normalize_messages([
            {"role": "user", "content": "Привет"},
            {"role": "assistant", "content": "Здравствуйте"},
        ])
        self.assertEqual(messages[0]["role"], "user")

    def test_rejects_invalid_role(self) -> None:
        with self.assertRaises(ValueError):
            app.normalize_messages([{"role": "tool", "content": "hello"}])

    def test_dangassist_system_prompt(self) -> None:
        prompt = app.build_system_prompt({
            "category": "marketplace",
            "guidance": "Учитывай товары и заказы.",
        })
        self.assertIn("DANGASSIST", prompt)
        self.assertIn("Дэнго", prompt)
        self.assertIn("чубрик-поисковик", prompt)
        self.assertIn("В первую очередь", prompt)
        self.assertIn("не притягивая ответ к маркетплейсу", prompt)
        self.assertIn("демонстрационный", prompt)
        self.assertIn("не выдумывай", prompt)
        self.assertIn("создать изображение", prompt)
        self.assertNotIn("любимый продукт", prompt)

    def test_chat_enables_image_generation_and_downloads_result(self) -> None:
        client = app.DANGChatClient()
        image_id = "a598ae3d-d3eb-454e-a8bf-0848193a603e"
        provider_response = {
            "choices": [{
                "message": {
                    "content": (
                        f"Вот изображение: <img src=\"{image_id}\" fuse=\"true\"/>"
                    )
                }
            }]
        }
        with (
            patch.object(client, "_get_token", return_value="test-token"),
            patch.object(client, "_request", return_value=provider_response) as request,
            patch.object(
                client,
                "_download_image",
                return_value=b"\xff\xd8\xffimage",
            ) as download,
            patch("app.cache_generated_image", return_value="/api/images/local-id") as cache,
        ):
            result = client.chat([{"role": "user", "content": "Нарисуй кота"}])

        payload = json.loads(request.call_args.args[1].decode("utf-8"))
        self.assertEqual(payload["function_call"], "auto")
        self.assertEqual(payload["model"], client.image_model)
        self.assertEqual(result.reply, "Вот изображение:")
        self.assertEqual(result.images, ["/api/images/local-id"])
        self.assertEqual(result.model, client.image_model)
        download.assert_called_once_with("test-token", image_id)
        cache.assert_called_once_with(b"\xff\xd8\xffimage")

    def test_regular_chat_uses_text_model_without_image_generation(self) -> None:
        client = app.DANGChatClient()
        provider_response = {
            "choices": [{"message": {"content": "Вот пример кода."}}]
        }
        with (
            patch.object(client, "_get_token", return_value="test-token"),
            patch.object(client, "_request", return_value=provider_response) as request,
        ):
            result = client.chat([
                {"role": "user", "content": "Напиши пример кода на Python"}
            ])

        payload = json.loads(request.call_args.args[1].decode("utf-8"))
        self.assertEqual(payload["model"], client.model)
        self.assertNotIn("function_call", payload)
        self.assertEqual(result.model, client.model)

    def test_chat_refreshes_expired_access_token_once(self) -> None:
        client = app.DANGChatClient()
        client._token = "expired-token"
        client._expires_at = app.time.time() + 1800
        oauth_response = {
            "access_token": "refreshed-token",
            "expires_at": app.time.time() + 1800,
        }
        chat_response = {
            "choices": [{"message": {"content": "Ответ после обновления."}}]
        }
        with patch.object(
            client,
            "_request",
            side_effect=[
                app.AIProviderHTTPError(401, '{"message":"Token has expired"}'),
                oauth_response,
                chat_response,
            ],
        ) as request:
            result = client.chat([{"role": "user", "content": "Привет"}])

        self.assertEqual(result.reply, "Ответ после обновления.")
        self.assertEqual(request.call_count, 3)
        self.assertEqual(request.call_args_list[1].args[0], client.oauth_url)
        self.assertEqual(request.call_args_list[2].args[0], client.chat_url)
        self.assertEqual(
            request.call_args_list[2].args[2]["Authorization"],
            "Bearer refreshed-token",
        )

    def test_chat_does_not_refresh_for_unrelated_unauthorized_error(self) -> None:
        client = app.DANGChatClient()
        client._token = "current-token"
        client._expires_at = app.time.time() + 1800
        with patch.object(
            client,
            "_request",
            side_effect=app.AIProviderHTTPError(401, '{"message":"Invalid key"}'),
        ) as request:
            with self.assertRaisesRegex(RuntimeError, "Invalid key"):
                client.chat([{"role": "user", "content": "Привет"}])

        request.assert_called_once()

    def test_image_request_detection_handles_russian_prompts(self) -> None:
        self.assertTrue(app.is_image_request("Нарисуй кота"))
        self.assertTrue(app.is_image_request("Сделай картинку товара"))
        self.assertFalse(app.is_image_request("Напиши код, который создаёт картинку"))

    def test_image_download_uses_authenticated_file_endpoint(self) -> None:
        client = app.DANGChatClient()
        image_id = "a598ae3d-d3eb-454e-a8bf-0848193a603e"
        with patch.object(client, "_open") as open_request:
            open_request.return_value.__enter__.return_value.read.return_value = (
                b"\xff\xd8\xffimage"
            )
            image = client._download_image("test-token", image_id)

        request = open_request.call_args.args[0]
        self.assertEqual(
            request.full_url,
            f"https://api.giga.chat/v1/files/{image_id}/content",
        )
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(image, b"\xff\xd8\xffimage")

    def test_generated_image_endpoint_serves_cached_jpeg(self) -> None:
        image_bytes = b"\xff\xd8\xfftest-image"
        image_path = app.cache_generated_image(image_bytes)
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.AppHandler)
        thread = threading.Thread(target=server.serve_forever)
        try:
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}{image_path}"
            with urlopen(url, timeout=5) as response:
                self.assertEqual(response.headers.get_content_type(), "image/jpeg")
                self.assertEqual(response.read(), image_bytes)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_provider_timeout_retries_once_with_readable_error(self) -> None:
        client = app.DANGChatClient()
        request = app.urllib.request.Request("https://api.giga.chat/test")
        with patch(
            "app.urllib.request.urlopen",
            side_effect=[
                app.urllib.error.URLError(TimeoutError("handshake timeout")),
                app.urllib.error.URLError(TimeoutError("timeout")),
            ],
        ) as urlopen, patch("app.time.sleep"):
            with self.assertRaisesRegex(
                RuntimeError, "автоматической повторной попытки"
            ) as error:
                client._open(request)
        self.assertIn("Проверь интернет или VPN", str(error.exception))
        self.assertEqual(urlopen.call_count, 2)

    def test_cpp_engine_classification(self) -> None:
        executable = ROOT / "bin" / "marketplace_engine.exe"
        if not executable.exists():
            self.skipTest("C++ engine is not built")
        result = subprocess.run(
            [str(executable)],
            input="Напиши Python API",
            text=True,
            capture_output=True,
            check=True,
            encoding="utf-8",
        )
        data = json.loads(result.stdout)
        self.assertEqual(data["category"], "development")
        self.assertGreaterEqual(data["confidence"], 80)


if __name__ == "__main__":
    unittest.main()
