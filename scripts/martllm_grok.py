#!/usr/bin/env python3
"""MartLLM client for Grok Imagine image and video models."""

import os
import time
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

import requests


class MartLLMGrokClient:
    """Submit Grok Imagine jobs through the optional MartLLM backend."""

    IMAGE_MODEL = "x-ai/grok-imagine-image-2-0"
    IMAGE_EDIT_MODEL = "x-ai/grok-imagine-image-2-0-edit"
    VIDEO_MODEL = "x-ai/grok-imagine-text-to-video"
    IMAGE_TO_VIDEO_MODEL = "x-ai/grok-imagine-image-to-video"
    VIDEO_EDIT_MODEL = "x-ai/grok-imagine-video-edit-video"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.martllm.com/v1",
        request_timeout: int = 120,
    ):
        if not api_key:
            raise ValueError("MARTLLM_API_KEY is required")
        self.base_url = base_url.rstrip("/")
        self.request_timeout = request_timeout
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "grok-imagine-video/martllm",
        }

    @staticmethod
    def _raise_for_error(response: requests.Response) -> None:
        if response.ok:
            return
        try:
            error = response.json().get("error") or {}
        except ValueError:
            error = {}
        message = error.get("message") if isinstance(error, dict) else None
        if message:
            raise RuntimeError(f"MartLLM error {response.status_code}: {message}")
        response.raise_for_status()

    def _post(self, endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        # Generation POSTs are deliberately single-attempt. Callers must not retry
        # because an accepted request may already be billable.
        response = requests.post(
            f"{self.base_url}/{endpoint}",
            headers=self.headers,
            json=payload,
            timeout=self.request_timeout,
        )
        self._raise_for_error(response)
        return response.json()

    def _submit_video(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = self._post("video/generations", payload)
        request_id = data.get("id")
        if not request_id:
            raise RuntimeError("MartLLM response did not include a job id")
        result = dict(data)
        result["request_id"] = request_id
        return result

    def generate_image(
        self,
        prompt: str,
        n: int = 1,
        aspect_ratio: str = "1:1",
        resolution: str = "1k",
        model: str = IMAGE_MODEL,
    ) -> Dict[str, Any]:
        """Images answer in the same reply: read URLs from ``data[].url``."""
        return self._post(
            "images/generations",
            {
                "model": model,
                "prompt": prompt,
                "n": n,
                "aspect_ratio": aspect_ratio,
                "resolution": resolution,
            },
        )

    def edit_image(
        self,
        image_url: str,
        prompt: str,
        n: int = 1,
        aspect_ratio: str = "auto",
        resolution: str = "1K",
        quality: str = "medium",
        model: str = IMAGE_EDIT_MODEL,
    ) -> Dict[str, Any]:
        return self._post(
            "images/edits",
            {
                "model": model,
                "prompt": prompt,
                "image_url": image_url,
                "n": n,
                "aspect_ratio": aspect_ratio,
                "resolution": resolution,
                "quality": quality,
            },
        )

    def text_to_video(
        self,
        prompt: str,
        duration: int = 10,
        aspect_ratio: str = "16:9",
        resolution: str = "480p",
        model: str = VIDEO_MODEL,
    ) -> Dict[str, Any]:
        return self._submit_video(
            {
                "model": model,
                "prompt": prompt,
                "duration_seconds": duration,
                "aspect_ratio": aspect_ratio,
                "resolution": resolution,
            }
        )

    def image_to_video(
        self,
        image_url: str,
        prompt: str = "",
        duration: int = 10,
        resolution: str = "480p",
        model: str = IMAGE_TO_VIDEO_MODEL,
    ) -> Dict[str, Any]:
        return self._submit_video(
            {
                "model": model,
                "prompt": prompt,
                "image_url": image_url,
                "duration_seconds": duration,
                "resolution": resolution,
            }
        )

    def edit_video(
        self,
        video_url: str,
        edit_prompt: str,
        resolution: str = "480p",
        model: str = VIDEO_EDIT_MODEL,
    ) -> Dict[str, Any]:
        return self._submit_video(
            {
                "model": model,
                "prompt": edit_prompt,
                "video_url": video_url,
                "resolution": resolution,
            }
        )

    def get_job_status(self, request_id: str) -> Dict[str, Any]:
        response = requests.get(
            f"{self.base_url}/video/generations/{request_id}",
            headers=self.headers,
            timeout=self.request_timeout,
        )
        self._raise_for_error(response)
        return response.json()

    def wait_for_completion(
        self,
        request_id: str,
        poll_interval: int = 5,
        timeout: int = 600,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            result = self.get_job_status(request_id)
            if progress_callback:
                progress_callback(result)

            status = str(result.get("status", "")).lower()
            if status == "succeeded":
                return result
            if status in {"failed", "canceled", "cancelled", "expired"}:
                error = result.get("error") or {}
                message = error.get("message") if isinstance(error, dict) else error
                raise RuntimeError(message or f"MartLLM job {request_id} {status}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Request {request_id} timed out after {timeout} seconds"
                )
            time.sleep(min(poll_interval, remaining))

    def download_output(
        self, response_data: Dict[str, Any], output_path: str, index: int = 0
    ) -> str:
        """Save a finished video job (``results``) or an image reply (``data``)."""
        outputs = response_data.get("results") or response_data.get("data") or []
        if index >= len(outputs) or not outputs[index].get("url"):
            raise ValueError("No MartLLM output URL at the requested index")
        url = outputs[index]["url"]
        base = urlparse(self.base_url)
        if url.startswith("/"):
            url = f"{base.scheme}://{base.netloc}{url}"
        # MartLLM-hosted files need the same key; never send it to another host.
        auth = {"Authorization": self.headers["Authorization"]}
        response = requests.get(
            url,
            headers=auth if urlparse(url).netloc == base.netloc else None,
            stream=True,
            timeout=self.request_timeout,
        )
        response.raise_for_status()
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        with open(output_path, "wb") as output_file:
            for chunk in response.iter_content(chunk_size=8192):
                output_file.write(chunk)
        return output_path
