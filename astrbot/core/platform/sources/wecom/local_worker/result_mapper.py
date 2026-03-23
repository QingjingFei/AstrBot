from __future__ import annotations

from astrbot.api.event import MessageEventResult

from .client import LocalWorkerRequestError


def build_local_worker_text_result(text: str) -> MessageEventResult:
    return MessageEventResult().message(text).use_t2i(False)


def build_local_worker_configuration_error_result(
    error: Exception,
) -> MessageEventResult:
    return build_local_worker_text_result(
        "Local worker demo 未配置完成。\n"
        f"- {error}\n"
        "- 请设置环境变量 LAILE_WORKER_URL 和 LAILE_WORKER_TOKEN。",
    )


def build_local_worker_request_error_result(
    error: LocalWorkerRequestError,
) -> MessageEventResult:
    lines = [
        "Local worker 请求失败。",
        f"- status_code: {error.status_code}",
        f"- reason: {error.reason}",
    ]
    if error.request_id:
        lines.append(f"- request_id: {error.request_id}")
    return build_local_worker_text_result("\n".join(lines))
