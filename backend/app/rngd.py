"""Furiosa OpenAI 호환 API. 한 번에 한 요청만 보내며 앱 시작 시에는 설정을 읽지 않는다."""

import argparse
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class RngdError(Exception):
    """원격 응답 본문이나 요청 헤더를 포함하지 않는 오류."""

    def __init__(self, code: str, status: int | None = None):
        self.code = code
        self.status = status
        super().__init__(code if status is None else f"{code} (HTTP {status})")


@dataclass(frozen=True)
class RngdSettings:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    embedding_model: str
    dimension: int
    timeout: float

    @classmethod
    def load(cls) -> "RngdSettings":
        try:
            values = dotenv_values(ENV_FILE, interpolate=False, encoding="utf-8-sig")
        except (OSError, UnicodeError):
            raise RngdError("unreadable_config") from None

        def read(name: str, default: str = "") -> str:
            value = os.environ.get(name, values.get(name, default))
            if not value or not value.strip():
                raise RngdError(f"missing_{name}")
            return value.strip()

        # 키 발급 전에도 나머지 설정 오류를 미리 찾는다.
        key = (os.environ.get("RNGD_API_KEY", values.get("RNGD_API_KEY")) or "").strip()
        try:
            dim = int(read("RNGD_EMBEDDING_DIM"))
            timeout = float(read("RNGD_TIMEOUT_SECONDS", "30"))
        except ValueError:
            raise RngdError("invalid_number") from None
        return cls(
            read("RNGD_BASE_URL").rstrip("/"),
            key,
            read("RNGD_MODEL"),
            read("RNGD_EMBEDDING_MODEL"),
            dim,
            timeout,
        )

    def __post_init__(self):
        try:
            url = httpx.URL(self.base_url)
        except httpx.InvalidURL:
            raise RngdError("invalid_url") from None
        if url.scheme != "https" or not url.host or url.userinfo or url.query or url.fragment:
            raise RngdError("invalid_url")
        if self.dimension < 1 or not math.isfinite(self.timeout) or self.timeout <= 0:
            raise RngdError("invalid_number")
        if not self.api_key:
            raise RngdError("missing_RNGD_API_KEY")
        if not self.api_key.isascii() or not self.api_key.isprintable() or " " in self.api_key:
            raise RngdError("invalid_key")
        if any(self.api_key in value for value in (self.base_url, self.model, self.embedding_model)):
            raise RngdError("unsafe_config")


class RngdClient:
    def __init__(self, settings: RngdSettings, *, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self._transport = transport

    def _request(self, path: str, payload: dict | None = None) -> dict:
        cfg = self.settings
        try:
            with httpx.Client(
                base_url=cfg.base_url,
                headers={"Authorization": f"Bearer {cfg.api_key}"},
                timeout=cfg.timeout,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                response = client.get(path) if payload is None else client.post(path, json=payload)
        except httpx.TimeoutException:
            raise RngdError("timeout") from None
        except httpx.RequestError:
            raise RngdError("connection_error") from None

        if not response.is_success:
            raise RngdError("http_error", response.status_code)
        try:
            result = response.json()
        except (ValueError, RecursionError):
            raise RngdError("invalid_json") from None
        if not isinstance(result, dict):
            raise RngdError("invalid_response")
        return result

    def generate(self, prompt: str) -> str:
        if self.settings.api_key in prompt:
            raise RngdError("unsafe_input")
        if not prompt.strip():
            raise RngdError("empty_input")
        result = self._request(
            "chat/completions",
            {"model": self.settings.model, "messages": [{"role": "user", "content": prompt}]},
        )
        try:
            content = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RngdError("invalid_generation") from None
        if not isinstance(content, str) or not content.strip() or self.settings.api_key in content:
            raise RngdError("invalid_generation")
        return content

    def embed(self, text: str) -> list[float]:
        if self.settings.api_key in text:
            raise RngdError("unsafe_input")
        if not text.strip():
            raise RngdError("empty_input")
        result = self._request("embeddings", {"model": self.settings.embedding_model, "input": text})
        match result:
            case {"data": [{"embedding": list() as vector}]}:
                if len(vector) != self.settings.dimension:
                    raise RngdError("wrong_dimension")
            case _:
                raise RngdError("invalid_embedding")
        try:
            if all(type(v) in (int, float) and math.isfinite(v) for v in vector):
                return [float(v) for v in vector]
        except OverflowError:
            pass
        raise RngdError("invalid_embedding")

    def check_models(self) -> tuple[bool, bool]:
        """설정한 두 ID가 목록에 있는지만 반환한다. 추론 권한은 별도로 확인한다."""
        rows = self._request("models").get("data")
        if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("id"), str) for row in rows
        ):
            raise RngdError("invalid_models")
        ids = {row["id"] for row in rows}
        return self.settings.model in ids, self.settings.embedding_model in ids


def main() -> int:
    parser = argparse.ArgumentParser(description="RNGD 서버 설정 점검")
    parser.add_argument("--models", action="store_true", help="외부 서버에 모델 목록을 1회 요청")
    args = parser.parse_args()
    try:
        settings = RngdSettings.load()
        print("로컬 설정 확인 완료. 키 유효성과 실제 추론은 미확인.")
        if args.models:
            generation, embedding = RngdClient(settings).check_models()
            print(f"모델 목록 조회 성공. 생성 모델 포함={generation}, 임베딩 모델 포함={embedding}")
            return 0 if generation and embedding else 1
    except RngdError as error:
        if error.code == "missing_RNGD_API_KEY":
            print("키 입력 대기 (missing_RNGD_API_KEY). 나머지 설정 형식 확인 완료. 외부 요청 없음.")
        else:
            print(f"RNGD 점검 실패: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
