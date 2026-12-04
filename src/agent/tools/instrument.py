"""Wraps every tool: logs its arguments, result and time (PAN values are never logged)."""

import time

from loguru import logger

from pipecat.frames.frames import FunctionCallResultProperties
from pipecat.services.llm_service import FunctionCallParams


class Instrument:
    def __init__(self, llm, record):
        """record(key, seconds) collects latencies for the call history."""
        self._llm = llm
        self._record = record

    def timing(self, key: str, start: float) -> str:
        secs = time.perf_counter() - start
        self._record(key, secs)
        return f"{secs * 1000:.0f} ms"

    def register(self, name: str, fn, **options):
        """fn(params) returns the tool result; this times it and hands it to the LLM."""
        async def timed(params: FunctionCallParams):
            start = time.perf_counter()
            private = name == "save_pan"  # the PAN, whole or in pieces, never goes to the log
            logger.info(f"[tool] {name} started args={'<hidden>' if private else dict(params.arguments)}")
            try:
                result = await fn(params)
            except BaseException as e:  # includes cancellation by a barge-in
                logger.warning(f"[tool] {name} failed: {type(e).__name__} after {self.timing(f'tool_{name}', start)}")
                raise
            took = self.timing(f"tool_{name}", start)
            detail = {k: result[k] for k in ("error", "status", "still_needed", "language") if k in result}
            if "have" in result:
                detail["pan_characters"] = f"{len(result['have'])}/10"
            if "policies" in result:
                detail["policies"] = len(result["policies"])
            log = logger.info if result["ok"] else logger.warning
            log(f"[tool] {name} ok={result['ok']} {took} {detail or ''}")
            if result.get("ended") or result.get("spoken"):  # a fixed line was spoken: the LLM must not reply
                await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
            else:
                await params.result_callback(result)

        self._llm.register_function(name, timed, **options)
