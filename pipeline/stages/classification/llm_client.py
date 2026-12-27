"""OpenAI-compatible HTTP client for classification."""

from __future__ import annotations

import asyncio
import functools
import logging
import math
from time import monotonic
from typing import Any, NoReturn

import httpx

from internnexus_core.embedding import MAX_RETRY_AFTER_SECONDS
from pipeline.stages.classification.response_parser import (
    _extract_batch_categories,
    _extract_canonical_category,
)
from pipeline.stages.classification.prompts import (
    _build_batch_classification_prompts,
    _build_classification_prompts,
)
from pipeline.infra.async_retry import RetryPolicy, with_retry
from pipeline.infra.settings import get_settings

logger = logging.getLogger(__name__)
_TIMED_OUT = "timed out"


_PROVIDER = "OpenAI-compatible API"
_CHAT_ENDPOINT = "chat/completions"


def _extract_openai_text(response: dict[str, Any]) -> str | None:
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        return None
    message = first_choice.get("message")
    if not isinstance(message, dict):
        return None
    raw_output = message.get("content", "")
    return raw_output if isinstance(raw_output, str) else ""


class ClassificationError(Exception):
    """Base exception for classification failures."""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class RateLimitError(ClassificationError):
    """Rate limit exceeded - retryable."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message, retryable=True)
        self.retry_after = retry_after


class ClassificationAuthError(ClassificationError):
    """The endpoint rejected our credentials: every request would fail the same way."""


class ClassificationUnavailableError(ClassificationError):
    """The endpoint kept failing, so the client stopped sending requests."""


class ClassificationTimeoutError(ClassificationError):
    """The endpoint accepted the request but did not answer in time; a smaller one may still work."""


class RequestRejectedError(ClassificationError):
    """The endpoint refused this request's content (400/403/413/422); other requests may still work."""


#: Reason given for a job whose own request the endpoint refused.
REQUEST_REFUSED = "request_refused"
#: A harmless job sent after several refusals in a row, to tell a bad key or
#: model name (refused too) from a cluster of refused postings (answered).
_CHECK_JOB = ("Software Engineer", "Build and maintain web applications.")
#: Its request label. Not its title, which real postings share.
_CHECK_LABEL = "check:endpoint"


#: Requests in a row that may fail (each after its own retries) before the
#: client treats the endpoint as down and only probes it, one request at a time.
MAX_CONSECUTIVE_FAILURES = 5
#: Pause before each probe of an endpoint that is down.
PROBE_INTERVAL_SECONDS = 10.0
#: The client gives up once the endpoint has looked down for this long, so a
#: restart of the model server (loading a model can take over a minute) does not
#: fail a run that takes hours.
MIN_OUTAGE_SECONDS = 180.0


def _capped_retry_after(exc: BaseException) -> float | None:
    """The delay the provider asked for, up to a ceiling: it may ask for hours."""
    retry_after = getattr(exc, "retry_after", None)
    if retry_after is None or not math.isfinite(retry_after) or retry_after <= 0:
        return None
    return min(MAX_RETRY_AFTER_SECONDS, retry_after)


def _is_retryable_exception(exc: BaseException) -> bool:
    """Determine if an exception is retryable."""
    if isinstance(exc, asyncio.CancelledError):
        return False
    if isinstance(exc, ClassificationError):
        return exc.retryable
    if isinstance(exc, (httpx.RequestError, httpx.TimeoutException)):
        return True
    return False


_CLASSIFICATION_RETRY_POLICY = RetryPolicy(
    max_attempts=3,
    base_delay=1,
    max_delay=10,
)


def _classification_auth_headers(secret: Any) -> dict[str, str]:
    """``Authorization`` header for the classification endpoint; ``{}`` when no key.

    Surrounding whitespace is stripped (a trailing newline from a secrets file
    is common) and blank means no key, which is what an empty
    ``${CLASSIFICATION_API_KEY:-}`` passthrough yields. Anything else that
    cannot go in a header is rejected here, once: httpx would otherwise fail
    every request with ``Illegal header value b'Bearer <the whole key>'`` and
    that text would be logged on each retry. The error never includes the value.
    """
    api_key = secret.get_secret_value().strip() if secret else ""
    if not api_key:
        return {}
    if not (api_key.isascii() and api_key.isprintable()):
        raise ClassificationAuthError(
            "CLASSIFICATION_API_KEY contains characters that cannot be sent in an HTTP header "
            "(line breaks, control or non-ASCII characters); fix the configured value"
        )
    return {"Authorization": f"Bearer {api_key}"}


class ClassificationClient:
    """Low-level async client for OpenAI-compatible classification APIs."""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        max_concurrent: int | None = None,
        settings: Any | None = None,
    ) -> None:
        if settings is None:
            settings = get_settings()
        self._model = model or settings.resolved_classification_model
        classification_url = settings.openai_classification_url or settings.openai_base_url
        self._base_url = (base_url or classification_url).rstrip("/")
        self._timeout = float(timeout) if timeout is not None else float(settings.classification_timeout_seconds)
        self._max_concurrent = (
            int(max_concurrent) if max_concurrent is not None else int(settings.classification_max_concurrent)
        )
        self.batch_size = int(settings.classification_batch_size)
        self.max_concurrent = self._max_concurrent
        self._temperature = float(settings.classification_temperature)
        self._openai_max_tokens = int(settings.classification_openai_max_tokens)
        self._openai_batch_min_tokens = int(settings.classification_openai_batch_min_tokens)
        self._openai_batch_tokens_per_job = int(settings.classification_openai_batch_tokens_per_job)
        self._parse_retry_attempts = int(settings.classification_parse_retry_attempts)
        self._disable_thinking = bool(settings.classification_disable_thinking)
        self._headers = _classification_auth_headers(settings.classification_api_key)
        self._client: httpx.AsyncClient | None = None
        self._consecutive_failures = 0
        self._down_since = 0.0
        # Jobs refused in a row, each on its own, since the endpoint last answered
        # one. A long streak is about our credentials, model name or parameters,
        # not about those jobs.
        self._refusals_in_a_row = 0
        #: Whether the endpoint has answered any request.
        self.has_replied = False
        self._probe_lock = asyncio.Lock()
        #: Set once the endpoint rejected our credentials, or kept failing for
        #: ``MIN_OUTAGE_SECONDS`` after ``MAX_CONSECUTIVE_FAILURES`` requests in a
        #: row had failed. From then on every request raises it without being sent.
        self.stop_error: ClassificationError | None = None

    def _get_client(self) -> httpx.AsyncClient:
        """Get or create the HTTP client."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout, connect=10.0),
                headers=self._headers,
            )
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def _endpoint_url(self, endpoint: str) -> str:
        """Join an endpoint to either an API root or an existing ``/v1`` base."""
        suffix = endpoint.lstrip("/")
        if self._base_url.endswith("/v1"):
            return f"{self._base_url}/{suffix}"
        return f"{self._base_url}/v1/{suffix}"

    async def classify_job_with_reason(self, title: str, description: str) -> tuple[str | None, str, str]:
        """Classify a single job and return category, reason, and raw output sample.

        Retries when a request succeeds but the response doesn't parse into a
        category: this provider is not fully deterministic even at
        temperature 0 (continuous batching/speculative decoding introduces
        sampling variance), so a failed parse is often resolved by a fresh
        attempt rather than a persistent problem.
        """
        result: tuple[str | None, str, str] = (None, "empty_response", "")
        for _attempt in range(self._parse_retry_attempts + 1):
            try:
                result = await self._classify_openai_compatible(title, description)
            except asyncio.CancelledError:
                logger.warning("Classification request cancelled")
                raise
            except RequestRejectedError as e:
                logger.warning("Classification refused for '%s': %s", title, e)
                about_the_job = (
                    self._refusals_in_a_row < MAX_CONSECUTIVE_FAILURES or await self._answers_check_job()
                )
                return None, REQUEST_REFUSED if about_the_job else "http_or_timeout_error", ""
            except ClassificationError as e:
                logger.warning("Classification failed for '%s': %s", title, e)
                return None, "http_or_timeout_error", ""
            except Exception:  # noqa: BLE001  # single-job failure should not crash the batch
                logger.exception("Unexpected classification error for '%s'", title)
                return None, "unexpected_error", ""
            if result[0] is not None:
                return result
        return result

    async def _answers_check_job(self) -> bool:
        """Whether the endpoint still answers a harmless job; a 403 to it means bad credentials."""
        system_prompt, user_prompt = _build_classification_prompts(*_CHECK_JOB)
        try:
            text = await self._request_text(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                request_label=_CHECK_LABEL,
                token_budget=self._openai_max_tokens,
            )
        except Exception:  # noqa: BLE001  # no usable answer, whatever the reason
            return False
        return text is not None

    async def _classify_openai_compatible(self, title: str, description: str) -> tuple[str | None, str, str]:
        system_prompt, user_prompt = _build_classification_prompts(title, description)
        raw_output = await self._request_text(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            request_label=title,
            token_budget=self._openai_max_tokens,
        )
        if raw_output is None:
            logger.warning("No choices in OpenAI-compatible API response for '%s'", title)
            return None, "empty_response", ""

        category, reason = _extract_canonical_category(raw_output)
        return category, reason, raw_output

    async def classify_prompt_batch_with_reasons(
        self,
        jobs: list[tuple[str, str]],
    ) -> list[tuple[str | None, str, str]]:
        if not jobs:
            return []
        system_prompt, user_prompt = _build_batch_classification_prompts(jobs)
        raw_output = await self._request_text(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            request_label=f"batch:{len(jobs)}",
            token_budget=max(self._openai_batch_min_tokens, self._openai_batch_tokens_per_job * len(jobs)),
        )
        if raw_output is None:
            return [(None, "empty_response", "")] * len(jobs)

        return _extract_batch_categories(raw_output, len(jobs))

    async def _request_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        request_label: str,
        token_budget: int,
    ) -> str | None:
        """Execute one provider request (with retries) and extract its response text.

        Every request goes through here, batched or not, so this is where an
        endpoint that is down or rejects our credentials is noticed (see
        ``stop_error``). While it looks down, requests queue behind one probe at
        a time instead of using up their attempts.
        """
        send = functools.partial(
            self._send,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            request_label=request_label,
            token_budget=token_budget,
        )
        if self._looks_down():
            async with self._probe_lock:
                if self._looks_down():  # the previous probe did not get through
                    await asyncio.sleep(PROBE_INTERVAL_SECONDS)
                    return await send()
        return await send()

    def _looks_down(self) -> bool:
        return self.stop_error is None and self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES

    async def _send(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        request_label: str,
        token_budget: int,
    ) -> str | None:
        if self.stop_error is not None:
            raise self.stop_error

        async def request_once() -> str | None:
            client = self._get_client()
            body: dict[str, Any] = {
                "model": self._model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": self._temperature,
                "max_tokens": token_budget,
            }
            if self._disable_thinking:
                body["chat_template_kwargs"] = {"enable_thinking": False}
            try:
                response = await client.post(self._endpoint_url(_CHAT_ENDPOINT), json=body)
                response.raise_for_status()
                data = response.json()
            except asyncio.CancelledError:
                raise
            except httpx.TimeoutException as exc:
                message = self._request_error_message(request_label, _TIMED_OUT, exc)
                if isinstance(exc, httpx.ConnectTimeout):  # says nothing about the size of the request
                    raise ClassificationError(message, retryable=True) from exc
                # A batch is followed by one of its jobs instead of the same request again.
                raise ClassificationTimeoutError(message, retryable=not request_label.startswith("batch:")) from exc
            except httpx.RequestError as exc:
                raise ClassificationError(
                    self._request_error_message(request_label, "connection failed", exc),
                    retryable=True,
                ) from exc
            except httpx.HTTPStatusError as exc:
                self._handle_http_error(exc, request_label)

            if not isinstance(data, dict):
                return None
            return _extract_openai_text(data)

        def log_retry(exc: BaseException, attempt: int, delay: float) -> None:
            logger.warning(
                "Retrying %s classification request after attempt %d in %.1fs: %s",
                _PROVIDER,
                attempt,
                delay,
                exc,
            )

        try:
            text = await with_retry(
                request_once,
                policy=_CLASSIFICATION_RETRY_POLICY,
                retryable=_is_retryable_exception,
                sleep=asyncio.sleep,
                retry_after=_capped_retry_after,
                before_sleep=log_retry,
            )
        except RequestRejectedError:
            self._consecutive_failures = 0  # the endpoint is up and answering
            raise
        except (ClassificationAuthError, ClassificationUnavailableError) as exc:
            self.stop_error = self.stop_error or exc
            raise
        except Exception:
            now = monotonic()
            self._consecutive_failures += 1
            if self._consecutive_failures <= MAX_CONSECUTIVE_FAILURES:
                # Not from the first failure: it may be from long before this outage.
                self._down_since = now
            outage = now - self._down_since
            if self._looks_down() and outage >= MIN_OUTAGE_SECONDS:
                self.stop_error = ClassificationUnavailableError(
                    f"Classification endpoint failed {self._consecutive_failures} requests in a row "
                    f"over {outage:.0f}s (each error is in the log)"
                )
            raise
        self._consecutive_failures = 0
        if text is not None:
            self.has_replied = True
            self._refusals_in_a_row = 0
        return text

    @staticmethod
    def _request_error_message(request_label: str, failure: str, exc: BaseException) -> str:
        if request_label.startswith("batch:"):
            count = request_label.removeprefix("batch:")
            if failure == _TIMED_OUT:
                return f"{_PROVIDER} batch classification timed out for {count} jobs: {exc}"
            return f"{_PROVIDER} batch classification connection failed for {count} jobs: {exc}"
        if failure == _TIMED_OUT:
            return f"{_PROVIDER} classification timed out for '{request_label}': {exc}"
        return f"{_PROVIDER} connection failed for '{request_label}': {exc}"

    def _handle_http_error(self, exc: httpx.HTTPStatusError, title: str) -> NoReturn:
        """Handle HTTP status errors."""
        status_code = exc.response.status_code if exc.response else 0
        detail = exc.response.text[:500] if exc.response is not None else ""

        if status_code == 429:
            retry_after = None
            if exc.response and "retry-after" in exc.response.headers:
                try:
                    parsed = float(exc.response.headers["retry-after"])
                    if math.isfinite(parsed) and parsed > 0:
                        retry_after = parsed
                except (ValueError, TypeError):
                    pass
            raise RateLimitError(
                f"{_PROVIDER} rate limited. Retry-After: {retry_after}",
                retry_after=retry_after,
            ) from exc
        # Gateways and moderation layers also answer 403 to a single prompt, so
        # it means bad credentials only when the check job gets one too.
        if status_code in (400, 403, 413, 422) and not title.startswith("batch:") and title != _CHECK_LABEL:
            self._refusals_in_a_row += 1
        if status_code == 401 or (status_code == 403 and title == _CHECK_LABEL):
            # No response body: a gateway may echo the presented credential, and
            # this message is stored in pipeline_runs.error_message.
            hint = "check CLASSIFICATION_API_KEY" if self._headers else "no CLASSIFICATION_API_KEY is set"
            raise ClassificationAuthError(
                f"Classification endpoint rejected the request ({status_code}): {hint}"
            ) from exc
        if status_code in (400, 413, 422) and title == _CHECK_LABEL:
            raise ClassificationUnavailableError(
                f"Classification endpoint refused check request ({status_code}): {detail}"
            ) from exc
        if status_code == 403:
            # No response body here either: it is logged.
            raise RequestRejectedError(f"{_PROVIDER} rejected the request (403) for '{title}'") from exc
        if status_code in (400, 413, 422):
            raise RequestRejectedError(
                f"{_PROVIDER} rejected the request ({status_code}) for '{title}': {detail}"
            ) from exc
        if status_code >= 500:
            raise ClassificationError(
                f"{_PROVIDER} server error ({status_code}) for '{title}': {detail}",
                retryable=True,
            ) from exc
        raise ClassificationError(
            f"{_PROVIDER} request failed ({status_code}) for '{title}': {detail}",
            retryable=False,
        ) from exc
