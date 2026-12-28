"""Furiosa OpenAI 호환 API. 생성과 임베딩은 전송 시도마다 SQLite에서 한도를 확보한다."""

import argparse
import json
import math
import os
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from time import monotonic, sleep

import httpx
from dotenv import dotenv_values

from . import db as storage

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def project_key(*, required=True):
    """Use the server key for interactive experiments too. Never prompt in automated checks."""
    try:
        values = dotenv_values(ENV_FILE, interpolate=False, encoding="utf-8-sig")
    except (OSError, UnicodeError):
        raise RngdError("unreadable_config") from None
    key = (os.environ.get("RNGD_API_KEY", values.get("RNGD_API_KEY")) or "").strip()
    if not key and required:
        raise RngdError("missing_RNGD_API_KEY")
    return key


class RngdError(Exception):
    """원격 응답 본문이나 요청 헤더를 포함하지 않는 오류."""

    def __init__(self, code: str, status: int | None = None):
        self.code = code
        self.status = status
        super().__init__(code if status is None else f"{code} (HTTP {status})")

    @property
    def away(self) -> bool:
        """서버에 닿지 못했거나 서버가 모두를 거절했다. 보낸 글의 잘못으로 볼 수 없다."""
        return self.code in ("timeout", "connection_error") or self.status in (
            401,
            403,
            429,
            502,
            503,
            504,
        )


@dataclass(frozen=True)
class RngdSettings:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    embedding_model: str
    dimension: int
    timeout: float
    daily_limit: int = 10000
    quota_scope: str = "team"
    reset_utc: str = "15:00"
    max_retries: int = 1

    @classmethod
    def load(
        cls, *, api_key: str | None = None, defaults: dict[str, str] | None = None
    ) -> "RngdSettings":
        try:
            values = dotenv_values(ENV_FILE, interpolate=False, encoding="utf-8-sig")
        except (OSError, UnicodeError):
            raise RngdError("unreadable_config") from None

        def read(name: str, default: str = "") -> str:
            value = os.environ.get(name, values.get(name, (defaults or {}).get(name, default)))
            if not value or not value.strip():
                raise RngdError(f"missing_{name}")
            return value.strip()

        # 키 발급 전에도 나머지 설정 오류를 미리 찾는다.
        if api_key is None:
            api_key = os.environ.get("RNGD_API_KEY", values.get("RNGD_API_KEY"))
        key = (api_key or "").strip()
        try:
            dim = int(read("RNGD_EMBEDDING_DIM"))
            timeout = float(read("RNGD_TIMEOUT_SECONDS", "30"))
            limit = int(read("RNGD_DAILY_LIMIT", "10000"))
            retries = int(read("RNGD_MAX_RETRIES", "1"))
        except ValueError:
            raise RngdError("invalid_number") from None
        return cls(
            read("RNGD_BASE_URL").rstrip("/"),
            key,
            read("RNGD_MODEL"),
            read("RNGD_EMBEDDING_MODEL"),
            dim,
            timeout,
            daily_limit=limit,
            quota_scope=read("RNGD_QUOTA_SCOPE", "team"),
            reset_utc=read("RNGD_RESET_UTC", "15:00"),
            max_retries=retries,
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
        if type(self.daily_limit) is not int or self.daily_limit < 0:
            raise RngdError("invalid_daily_limit")
        if type(self.max_retries) is not int or not 0 <= self.max_retries <= 3:
            raise RngdError("invalid_retries")
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", self.quota_scope):
            raise RngdError("invalid_scope")
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", self.reset_utc):
            raise RngdError("invalid_reset")
        if not self.api_key:
            raise RngdError("missing_RNGD_API_KEY")
        if not self.api_key.isascii() or not self.api_key.isprintable() or " " in self.api_key:
            raise RngdError("invalid_key")
        if any(
            self.api_key in value
            for value in (self.base_url, self.model, self.embedding_model, self.quota_scope)
        ):
            raise RngdError("unsafe_config")

    def window(self, now: datetime) -> tuple[datetime, datetime]:
        at = storage.time_of(now)
        start = datetime.combine(at.date(), time.fromisoformat(self.reset_utc), tzinfo=UTC)
        if at < start:
            start -= timedelta(days=1)
        return start, start + timedelta(days=1)


MAX_STREAM = 20000  # Characters. A written answer is far shorter.


class RngdClient:
    def __init__(
        self,
        settings: RngdSettings,
        *,
        db: storage.Database | None = None,
        transport: httpx.BaseTransport | None = None,
        recovery_match_id: int | None = None,
        purpose: str | None = None,
    ):
        if recovery_match_id is not None and (
            type(recovery_match_id) is not int or recovery_match_id < 1 or settings.max_retries
        ):
            raise ValueError("Recovery requires a match ID and disabled HTTP retries")
        self.purpose = purpose
        self._recovery_match_id = recovery_match_id
        self._db = db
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
            # 서버가 대기 시간을 따로 지정하면 짧은 자동 재시도로 앞지르지 않는다.
            code = "retry_deferred" if "retry-after" in response.headers else "http_error"
            raise RngdError(code, response.status_code)
        try:
            result = response.json()
        except (ValueError, RecursionError):
            raise RngdError("invalid_json") from None
        if not isinstance(result, dict):
            raise RngdError("invalid_response")
        return result

    def _reserve(self, task: str, model: str, attempt: int) -> str:
        cfg = self.settings
        request = {"model": model, "task": task if attempt == 0 else f"{task}.retry{attempt}"}
        limits = {}
        if self._recovery_match_id is not None:
            request["task"] = f"{task}.recovery.{self._recovery_match_id}"
            if task == "embed":
                # One query starts one recovery. Leave room for generation, which reserves separately.
                limits = {"minimum_remaining": 2, "task_limit": 2}
        if self.purpose is not None:
            limits["purpose"] = self.purpose
        # DB가 쓰기 잠금을 얻은 시각에도 같은 구간인지 검사한다.
        for _ in range(2):
            start, end = cfg.window(storage.time_of())
            try:
                request_id = self._db.reserve_call(
                    cfg.quota_scope, start, end, cfg.daily_limit, request, **limits
                )
            except ValueError:
                # 초기화 경계를 넘긴 경우에만 구간을 다시 계산한다.
                if cfg.window(storage.time_of()) == (start, end):
                    raise RngdError("reservation_failed") from None
                continue
            except sqlite3.Error:
                raise RngdError("reservation_failed") from None
            if request_id is None:
                raise RngdError("quota_exhausted")
            return request_id
        raise RngdError("quota_window_changed")

    def _run[T](self, task: str, model: str, text: str, send: Callable[[str], T]) -> T:
        if self.settings.api_key in text:
            raise RngdError("unsafe_input")
        if not text.strip():
            raise RngdError("empty_input")
        if self._db is None:
            raise RngdError("database_required")
        attempt = 0
        while True:
            request_id = self._reserve(task, model, attempt)
            started = monotonic()
            outcome, code = "error", "internal_error"
            try:
                result = send(text)
            except RngdError as exc:
                outcome = "timeout" if exc.code == "timeout" else "error"
                code = f"http_{exc.status}" if exc.status is not None else exc.code
                transient = exc.code in ("timeout", "connection_error") or exc.status in (
                    408,
                    500,
                    502,
                    503,
                    504,
                )
                if not transient or exc.code == "retry_deferred" or attempt >= self.settings.max_retries:
                    raise
            else:
                outcome, code = "ok", None
                return result
            finally:
                elapsed = round((monotonic() - started) * 1000)
                try:
                    self._db.finish_call(request_id, outcome, elapsed, code)
                except (sqlite3.Error, KeyError):
                    # 이미 전송했을 수 있다. 예약은 유지하고 자동 재전송하지 않는다.
                    raise RngdError("recording_failed") from None

            # 결과 기록을 마치고 DB 잠금 없이 대기한다. 다음 전송에도 새 예약이 필요하다.
            sleep(0.5 * 2**attempt)
            attempt += 1

    def generate(self, prompt: str) -> str:
        return self._run("generate", self.settings.model, prompt, self._generate_once)

    def generate_stream(self, prompt: str, on_text: Callable[[str], None]) -> str:
        """Report the text so far while it is written, then return all of it. A retry starts over."""
        return self._run(
            "generate", self.settings.model, prompt, lambda text: self._stream_once(text, on_text)
        )

    def _stream_once(self, prompt: str, on_text: Callable[[str], None]) -> str:
        cfg = self.settings
        payload = {
            "model": cfg.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
        }
        # The client timeout covers one read only, so a slow stream needs its own limit.
        deadline = monotonic() + cfg.timeout
        text, done = "", False
        try:
            with (
                httpx.Client(
                    base_url=cfg.base_url,
                    headers={"Authorization": f"Bearer {cfg.api_key}"},
                    timeout=cfg.timeout,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as client,
                client.stream("POST", "chat/completions", json=payload) as response,
            ):
                if not response.is_success:
                    code = "retry_deferred" if "retry-after" in response.headers else "http_error"
                    raise RngdError(code, response.status_code)
                for line in response.iter_lines():
                    if monotonic() > deadline:
                        raise RngdError("timeout")
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        done = True
                        break
                    try:
                        event = json.loads(data)
                        if "error" in event:  # Reported after the 200 was already sent.
                            code = (event["error"] or {}).get("code")
                            raise RngdError("http_error", code if code in range(400, 600) else 502)
                        choices = event["choices"]
                        piece = choices[0]["delta"].get("content") if choices else None
                    except (ValueError, RecursionError, KeyError, IndexError, TypeError, AttributeError):
                        raise RngdError("invalid_generation") from None
                    if not piece:
                        continue
                    if not isinstance(piece, str):
                        raise RngdError("invalid_generation")
                    text += piece
                    if cfg.api_key in text or len(text) > MAX_STREAM:
                        raise RngdError("invalid_generation")
                    on_text(text)
        except httpx.TimeoutException:
            raise RngdError("timeout") from None
        except httpx.RequestError:
            raise RngdError("connection_error") from None
        if not done:
            raise RngdError("connection_error")
        if not text.strip():
            raise RngdError("invalid_generation")
        return text

    def generate_match(self, prompt: str) -> str:
        """Return the untouched JSON response for strict duplicate-key and schema checks."""

        def send(text):
            return self._generate_once(
                text, temperature=0, max_tokens=900, response_format={"type": "json_object"}
            )

        return self._run("generate", self.settings.model, prompt, send)

    def generate_json(
        self, system: str, user: str, *, max_tokens: int = 1000, temperature: float = 0
    ) -> dict:
        """지시와 자료를 나눠 보내고 JSON 객체 하나를 받는다."""

        def send(_: str) -> dict:
            text = self._generate_once(
                user,
                system,
                max_tokens=max_tokens,
                temperature=temperature,
                response_format={"type": "json_object"},
            )
            found = re.search(r"\{.*\}", text, re.DOTALL)
            try:
                value = json.loads(found[0]) if found else None
            except (ValueError, RecursionError):
                value = None
            if not isinstance(value, dict):
                raise RngdError("invalid_generation")
            return value

        return self._run("generate", self.settings.model, f"{system}\n{user}", send)

    def _generate_once(self, prompt: str, system: str | None = None, **options) -> str:
        messages = [{"role": "user", "content": prompt}]
        if system:
            messages.insert(0, {"role": "system", "content": system})
        result = self._request(
            "chat/completions", {"model": self.settings.model, "messages": messages} | options
        )
        try:
            content = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RngdError("invalid_generation") from None
        if not isinstance(content, str) or not content.strip() or self.settings.api_key in content:
            raise RngdError("invalid_generation")
        return content

    def embed(self, text: str) -> list[float]:
        return self._run("embed", self.settings.embedding_model, text, self._embed_once)

    def _embed_once(self, text: str) -> list[float]:
        result = self._request("embeddings", {"model": self.settings.embedding_model, "input": text})
        match result:
            case {"data": [{"embedding": list() as vector}]}:
                return self._embedding(vector)
            case _:
                raise RngdError("invalid_embedding")

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Reserve one request and recover input order from OpenAI-compatible indices."""
        if (
            not isinstance(texts, list)
            or not 1 <= len(texts) <= 32
            or any(not isinstance(t, str) or not t.strip() for t in texts)
        ):
            raise RngdError("invalid_batch")
        inputs = list(texts)

        def send(_: str) -> list[list[float]]:
            result = self._request(
                "embeddings", {"model": self.settings.embedding_model, "input": inputs}
            )
            rows = result.get("data")
            if not isinstance(rows, list) or len(rows) != len(inputs):
                raise RngdError("invalid_batch_response")
            ordered = {}
            for row in rows:
                if not isinstance(row, dict) or type(row.get("index")) is not int:
                    raise RngdError("invalid_batch_response")
                i = row["index"]
                if i in ordered or not 0 <= i < len(inputs):
                    raise RngdError("invalid_batch_response")
                vector = self._embedding(row.get("embedding"))
                if not any(vector):
                    raise RngdError("invalid_embedding")
                ordered[i] = vector
            return [ordered[i] for i in range(len(inputs))]

        return self._run("embed", self.settings.embedding_model, "\n".join(inputs), send)

    def _embedding(self, vector: object) -> list[float]:
        if not isinstance(vector, list):
            raise RngdError("invalid_embedding")
        if len(vector) != self.settings.dimension:
            raise RngdError("wrong_dimension")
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
