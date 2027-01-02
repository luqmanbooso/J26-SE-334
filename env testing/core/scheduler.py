import asyncio
import inspect
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Any, Optional


def _accepts_context(fn: Callable[..., Any]) -> bool:
    """True when fn takes `_context` or **kwargs; stressor methods take neither."""
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "_context" or p.kind is inspect.Parameter.VAR_KEYWORD for p in params)


class PerturbationScheduler:
    """Asyncio-capable timeline & semantic perturbation scheduler."""

    def __init__(self, logger=None):
        self.logger = logger
        self.stage_hooks: Dict[str, List[Dict[str, Any]]] = {}
        self.signal_thresholds = {
            "fps_min": 35.0,
            "latency_max_ms": 1200.0,
            "cpu_max_pct": 85.0,
        }
        self.active_escalations: List[str] = []

    def register_step_hook(
        self,
        semantic_step: str,
        action_fn: Callable[..., Any],
        params: Dict[str, Any],
        delay_sec: float = 0.0,
        name: Optional[str] = None,
    ) -> None:
        """Registers a perturbation hook to fire at a specific semantic test step."""
        step_key = semantic_step.upper()
        self.stage_hooks.setdefault(step_key, []).append({
            "action": action_fn,
            "params": params,
            "delay": delay_sec,
            "name": name or getattr(action_fn, "__name__", "hook"),
        })

    def armed_steps(self) -> Dict[str, List[Dict[str, Any]]]:
        """Named steps with the hooks waiting on them (action name, params, delay)."""
        return {
            step: [{"action": h["name"], "params": h["params"], "delay_sec": h["delay"]} for h in hooks]
            for step, hooks in self.stage_hooks.items()
        }

    def trigger_step_detailed(self, semantic_step: str, context: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Fires the hooks registered for a step and reports each one's outcome and dispatch time."""
        step_key = semantic_step.upper()
        report: List[Dict[str, Any]] = []
        step_start = time.perf_counter()
        # Delays count from the start of the step, not from the end of the previous hook.
        for hook in sorted(self.stage_hooks.get(step_key, []), key=lambda h: h["delay"]):
            remaining = hook["delay"] - (time.perf_counter() - step_start)
            if remaining > 0:
                time.sleep(remaining)
            fn = hook["action"]
            params = dict(hook["params"])
            if context and _accepts_context(fn):
                params["_context"] = context
            t0 = time.perf_counter()
            try:
                result = fn(**params)
                status = "APPLIED" if result is not False else "FAILED"
            except Exception as e:
                result, status = None, f"ERROR: {e}"
                print(f"[Scheduler Error] Hook failure at step '{step_key}': {str(e)}")
            report.append({
                "action": hook["name"],
                "params": hook["params"],
                "status": status,
                "dispatch_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "result": result,
            })
        return report

    def trigger_step(self, semantic_step: str, context: Optional[Dict[str, Any]] = None) -> List[Any]:
        """Dispatches perturbations registered for the given semantic step synchronously."""
        step_key = semantic_step.upper()
        results = []
        hooks = self.stage_hooks.get(step_key, [])
        if not hooks:
            return results

        print(f"[Scheduler] Executing {len(hooks)} perturbation hook(s) for semantic step: '{step_key}'")
        for entry in self.trigger_step_detailed(semantic_step, context):
            if not str(entry["status"]).startswith("ERROR"):
                results.append(entry["result"])
        return results

    async def trigger_step_async(
        self,
        semantic_step: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> List[Any]:
        """Concurrently dispatches registered hooks using Python asyncio tasks."""
        step_key = semantic_step.upper()
        hooks = self.stage_hooks.get(step_key, [])
        if not hooks:
            return []

        async def _run_hook(hook: Dict[str, Any]) -> Any:
            if hook["delay"] > 0:
                await asyncio.sleep(hook["delay"])
            fn = hook["action"]
            params = dict(hook["params"])
            if context and _accepts_context(fn):
                params["_context"] = context
            if asyncio.iscoroutinefunction(fn):
                return await fn(**params)
            return await asyncio.to_thread(fn, **params)

        results = await asyncio.gather(*(_run_hook(h) for h in hooks), return_exceptions=True)
        return [r for r in results if not isinstance(r, Exception)]

    async def schedule_timeline(
        self,
        timeline: List[Dict[str, Any]],
        action_registry: Optional[Dict[str, Callable[..., Any]]] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Executes a compiled timeline concurrently via asyncio offset timers."""
        registry = action_registry or {}

        async def _run_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
            offset_ms = int(entry.get("offset_ms", 0))
            if offset_ms > 0:
                await asyncio.sleep(offset_ms / 1000.0)
            action_name = str(entry.get("action", ""))
            fn = entry.get("callable") or registry.get(action_name)
            params = dict(entry.get("params") or {})
            if context and callable(fn) and _accepts_context(fn):
                params["_context"] = context
            t0 = time.perf_counter()
            status = "SKIPPED_UNKNOWN_ACTION"
            if callable(fn):
                try:
                    if asyncio.iscoroutinefunction(fn):
                        result = await fn(**params)
                    else:
                        result = await asyncio.to_thread(fn, **params)
                    status = "APPLIED" if result is not False else "FAILED"
                except Exception as exc:
                    status = f"ERROR: {exc}"
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "offset_ms": offset_ms,
                "step": str(entry.get("step", "IMMEDIATE")),
                "action": action_name,
                "status": status,
                "dispatch_ms": elapsed_ms,
            }

        if not timeline:
            return []
        return list(await asyncio.gather(*(_run_entry(item) for item in timeline)))

    def run_timeline(
        self,
        timeline: List[Dict[str, Any]],
        action_registry: Optional[Dict[str, Callable[..., Any]]] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Runs an asyncio timeline cleanly from synchronous callers."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(
                self.schedule_timeline(timeline, action_registry=action_registry, context=context)
            )

        # Called from inside an event loop: run on a separate thread and wait for the whole
        # timeline. (A 30 s cap here used to return [] for longer timelines that were still running.)
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, self.schedule_timeline(
                timeline, action_registry=action_registry, context=context)).result()

    def evaluate_performance_signals(
        self,
        signals: Dict[str, float],
        on_escalate: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Evaluates runtime signals (FPS, Latency, CPU) and adapts perturbation intensity."""
        fps = signals.get("fps", 60.0)
        latency = signals.get("latency_ms", 100.0)

        escalated = False

        if fps < self.signal_thresholds["fps_min"]:
            escalation_msg = f"FRAME_LAG_DETECTED: FPS dropped to {fps:.1f} (< {self.signal_thresholds['fps_min']})"
            self.active_escalations.append(escalation_msg)
            print(f"[Scheduler Signal] {escalation_msg} -> Escalating hardware pressure")
            if on_escalate:
                on_escalate("HARDWARE_ESCALATION")
            escalated = True

        if latency > self.signal_thresholds["latency_max_ms"]:
            escalation_msg = f"HIGH_LATENCY_DETECTED: Network RTT {latency:.1f}ms (> {self.signal_thresholds['latency_max_ms']}ms)"
            self.active_escalations.append(escalation_msg)
            print(f"[Scheduler Signal] {escalation_msg} -> Escalating packet throttle")
            if on_escalate:
                on_escalate("NETWORK_ESCALATION")
            escalated = True

        return escalated

    def reset(self) -> None:
        """Clears all registered hooks and active escalations."""
        self.stage_hooks.clear()
        self.active_escalations.clear()
