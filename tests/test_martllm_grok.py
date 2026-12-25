"""Focused tests for the optional MartLLM Grok Imagine backend."""

from unittest.mock import MagicMock, patch

import pytest

from scripts.martllm_grok import MartLLMGrokClient


@pytest.fixture
def client():
    return MartLLMGrokClient("test-api-key")


def martllm_response(data):
    response = MagicMock()
    response.ok = True
    response.json.return_value = data
    return response


class TestSingleSubmit:
    def test_text_to_video_uses_martllm_schema(self, client):
        with patch("scripts.martllm_grok.requests.post") as post:
            post.return_value = martllm_response({"id": "video-1", "status": "queued"})
            result = client.text_to_video(
                "A slow orbit around a glass sculpture",
                duration=6,
                aspect_ratio="9:16",
                resolution="720p",
            )

        assert result["request_id"] == "video-1"
        post.assert_called_once()
        assert post.call_args.args[0] == "https://api.martllm.com/v1/video/generations"
        assert post.call_args.kwargs["json"] == {
            "model": "x-ai/grok-imagine-text-to-video",
            "prompt": "A slow orbit around a glass sculpture",
            "duration_seconds": 6,
            "aspect_ratio": "9:16",
            "resolution": "720p",
        }

    def test_image_generation_is_synchronous(self, client):
        with patch("scripts.martllm_grok.requests.post") as post:
            post.return_value = martllm_response(
                {"data": [{"url": "https://example.com/a.png"}]}
            )
            result = client.generate_image("A neon skyline", n=2)

        post.assert_called_once()
        assert post.call_args.args[0].endswith("/images/generations")
        assert post.call_args.kwargs["json"]["n"] == 2
        assert result["data"][0]["url"] == "https://example.com/a.png"

    def test_image_edit_uses_image_url(self, client):
        with patch("scripts.martllm_grok.requests.post") as post:
            post.return_value = martllm_response({"data": []})
            client.edit_image("https://example.com/source.png", "Make it cinematic")

        assert post.call_args.args[0].endswith("/images/edits")
        assert post.call_args.kwargs["json"]["image_url"] == (
            "https://example.com/source.png"
        )

    def test_image_to_video_uses_image_url(self, client):
        with patch("scripts.martllm_grok.requests.post") as post:
            post.return_value = martllm_response({"id": "i2v-1"})
            client.image_to_video(
                "https://example.com/source.png", prompt="Drifting clouds"
            )

        assert post.call_args.kwargs["json"]["image_url"] == (
            "https://example.com/source.png"
        )

    def test_video_edit_uses_edit_model(self, client):
        with patch("scripts.martllm_grok.requests.post") as post:
            post.return_value = martllm_response({"id": "edit-video-1"})
            client.edit_video("https://example.com/source.mp4", "Use dusk lighting")

        assert post.call_args.kwargs["json"]["model"] == (
            "x-ai/grok-imagine-video-edit-video"
        )


class TestPolling:
    def test_wait_polls_get_until_succeeded(self, client):
        with patch.object(client, "get_job_status") as get_status:
            get_status.side_effect = [
                {"status": "running"},
                {
                    "status": "succeeded",
                    "results": [{"url": "/v1/media/artifacts/video-1/0"}],
                },
            ]
            with patch("scripts.martllm_grok.time.sleep"):
                result = client.wait_for_completion("video-1", poll_interval=1)

        assert result["results"][0]["url"] == "/v1/media/artifacts/video-1/0"
        assert get_status.call_count == 2

    def test_failed_job_stops_polling(self, client):
        with patch.object(client, "get_job_status") as get_status:
            get_status.return_value = {
                "status": "failed",
                "error": {"message": "bad input"},
            }
            with pytest.raises(RuntimeError, match="bad input"):
                client.wait_for_completion("video-1")

        get_status.assert_called_once_with("video-1")


class TestDownload:
    def test_artifact_download_sends_key_only_to_martllm(self, client, tmp_path):
        response = MagicMock()
        response.iter_content.return_value = [b"video"]
        with patch("scripts.martllm_grok.requests.get") as get:
            get.return_value = response
            client.download_output(
                {"results": [{"url": "/v1/media/artifacts/video-1/0"}]},
                str(tmp_path / "out.mp4"),
            )
            client.download_output(
                {"data": [{"url": "https://cdn.example.com/a.png"}]},
                str(tmp_path / "a.png"),
            )

        first, second = get.call_args_list
        assert first.args[0] == "https://api.martllm.com/v1/media/artifacts/video-1/0"
        assert first.kwargs["headers"] == {"Authorization": "Bearer test-api-key"}
        assert second.kwargs["headers"] is None
        assert (tmp_path / "out.mp4").read_bytes() == b"video"
