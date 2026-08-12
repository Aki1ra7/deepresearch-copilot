"""
Agent 执行过程监控模块

负责把工具调用、子智能体调用、任务结果和会话目录等事件统一包装后推送给前端
在 Web 服务中优先通过 WebSocket 定向推送；在脚本调试场景中保留控制台输出
"""

import asyncio
import builtins
import datetime
from typing import Any, Optional

from fastapi import WebSocket

from app.api.context import get_task_context, get_thread_context
from app.api.errors import classify_exception, redact_sensitive_text, sanitize_event_data
from app.evaluation.telemetry import record_assistant_call, record_tool_call
from app.observability import current_trace_context
from app.quality.recovery import enforce_recovery_tool_budget


class ToolMonitor:
    """
    工具和助手调用的统一监控入口

    业务工具只需要导入全局 monitor，并调用 report_tool/report_assistant 等方法
    具体是通过 WebSocket 推送，还是输出到脚本运行时，由本类内部统一处理
    """

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(ToolMonitor, cls).__new__(cls)
            cls._instance.websocket_manager = None
        return cls._instance

    def set_websocket_manager(self, manager: "ConnectionManager") -> None:
        """绑定 FastAPI WebSocket 连接管理器"""
        self.websocket_manager = manager

    def _emit(
        self,
        event_type: str,
        message: str,
        data: Optional[dict[str, Any]] = None,
    ) -> None:
        """
        构造统一监控事件，并尝试推送到当前 thread_id 对应的前端连接

        :param event_type: 事件类型，例如 tool_start、assistant_call
        :param message: 面向前端展示的事件说明
        :param data: 附加结构化数据
        """
        safe_message = redact_sensitive_text(message)
        payload = {
            "type": "monitor_event",
            "event": event_type,
            "message": safe_message,
            "data": sanitize_event_data(data or {}),
            "task_id": get_task_context(),
            "timestamp": datetime.datetime.now().isoformat(),
            **current_trace_context(),
        }

        if self.websocket_manager:
            try:
                thread_id = get_thread_context()
                manager_loop = self.websocket_manager.loop

                if manager_loop and thread_id:
                    self._send_to_websocket(payload, thread_id, manager_loop)
            except Exception as e:
                print(f"[Monitor] WebSocket send failed: {e}")

        # DeepAgents 脚本调试时，如果运行时暴露了 stream_writer，也同步写入流式输出
        if hasattr(builtins, "runtime") and hasattr(builtins.runtime, "stream_writer"):
            try:
                builtins.runtime.stream_writer(payload)
            except Exception:
                pass

        # 控制台保底输出，便于无前端场景下观察执行过程
        print(f"\n[Monitor:{event_type}] {safe_message}")

    def _send_to_websocket(
        self,
        payload: dict[str, Any],
        thread_id: str,
        manager_loop: asyncio.AbstractEventLoop,
    ) -> None:
        """
        将监控事件投递到 WebSocket 所在事件循环

        FastAPI 的 WebSocket 必须在创建它的事件循环中发送消息
        如果当前代码已经在同一个循环里，直接 create_task；否则使用线程安全投递
        """
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        coroutine = self.websocket_manager.send_to_thread(payload, thread_id)
        if current_loop and current_loop == manager_loop:
            current_loop.create_task(coroutine)
        else:
            asyncio.run_coroutine_threadsafe(coroutine, manager_loop)

    def report_tool(
        self,
        tool_name: str,
        args: Optional[dict[str, Any]] = None,
    ) -> None:
        """报告开始执行某个工具"""
        enforce_recovery_tool_budget(tool_name)
        record_tool_call(tool_name)
        self._emit(
            "tool_start",
            f"开始执行工具: {tool_name}",
            {"tool_name": tool_name, "args": args},
        )

    def report_assistant(
        self,
        assistant_name: str,
        args: Optional[dict[str, Any]] = None,
    ) -> None:
        """报告正在调用某个子智能体"""
        record_assistant_call(assistant_name)
        self._emit(
            "assistant_call",
            f"正在调用助手: {assistant_name}",
            {"assistant_name": assistant_name, "args": args},
        )

    def report_task_result(self, result: str) -> None:
        """报告任务最终结果"""
        self._emit("task_result", "任务执行完成", {"result": result})

    def report_task_cancelled(self) -> None:
        """报告任务已被用户取消"""
        self._emit("task_cancelled", "任务已取消")

    def report_task_error(self, error: BaseException) -> None:
        """只向前端发送稳定错误码与安全恢复建议，不发送原始异常。"""

        public_error = classify_exception(error)
        self._emit(
            "error",
            public_error.message,
            {"error": public_error.model_dump()},
        )

    def report_session_dir(self, path: str) -> None:
        """报告当前任务工作目录"""
        self._emit("session_created", f"工作目录已创建: {path}", {"path": path})

    def report_evidence_capture(
        self,
        *,
        source_type: str,
        status: str,
        recorded_count: int,
        evidence_ids: list[str],
        warnings: list[str],
    ) -> None:
        """报告工具结果的证据化状态，不推送证据正文。"""

        event_type = "evidence_captured" if recorded_count else "evidence_warning"
        message = (
            f"已保存 {recorded_count} 条 {source_type} 证据"
            if recorded_count
            else f"{source_type} 工具结果未保存为证据"
        )
        self._emit(
            event_type,
            message,
            {
                "source_type": source_type,
                "status": status,
                "recorded_count": recorded_count,
                "evidence_ids": evidence_ids,
                "warnings": warnings,
            },
        )

    def report_research_plan(
        self,
        *,
        plan_id: str,
        subquestion_count: int,
        generation_attempts: int,
    ) -> None:
        self._emit(
            "research_plan_created",
            f"研究计划已生成，共 {subquestion_count} 个子问题",
            {
                "plan_id": plan_id,
                "subquestion_count": subquestion_count,
                "generation_attempts": generation_attempts,
            },
        )

    def report_claims_created(
        self,
        *,
        claim_count: int,
        generation_attempts: int,
    ) -> None:
        self._emit(
            "claims_created",
            f"已生成并验证 {claim_count} 条研究结论",
            {
                "claim_count": claim_count,
                "generation_attempts": generation_attempts,
            },
        )

    def report_citation_report_created(
        self,
        *,
        unique_evidence_count: int,
        duplicate_evidence_count: int,
        citation_count: int,
        citation_coverage: float,
        pdf_created: bool,
    ) -> None:
        self._emit(
            "citation_report_created",
            f"引用报告已通过校验，共 {citation_count} 个引用编号",
            {
                "unique_evidence_count": unique_evidence_count,
                "duplicate_evidence_count": duplicate_evidence_count,
                "citation_count": citation_count,
                "citation_coverage": citation_coverage,
                "pdf_created": pdf_created,
            },
        )

    def report_quality_review(
        self,
        *,
        report_id: str,
        quality_score: float,
        grade: str,
        passed: bool,
        issue_count: int,
        downgraded_claim_count: int,
    ) -> None:
        self._emit(
            "quality_review_completed",
            f"质量审查完成：{quality_score:.1f} 分（{grade} 级）",
            {
                "report_id": report_id,
                "quality_score": quality_score,
                "grade": grade,
                "passed": passed,
                "issue_count": issue_count,
                "downgraded_claim_count": downgraded_claim_count,
            },
        )

    def report_quality_judge(
        self,
        *,
        cycle_index: int,
        rule_passed: bool,
        judge_passed: bool,
        final_passed: bool,
        judge_score: float,
        recovery_requested: bool,
    ) -> None:
        self._emit(
            "quality_judge_completed",
            f"质量审查第 {cycle_index + 1} 轮完成："
            f"{'通过' if final_passed else '未通过'}",
            {
                "cycle_index": cycle_index,
                "rule_passed": rule_passed,
                "judge_passed": judge_passed,
                "final_passed": final_passed,
                "judge_score": judge_score,
                "recovery_requested": recovery_requested,
            },
        )

    def report_quality_recovery(
        self,
        *,
        status: str,
        tool_call_count: int,
        new_evidence_count: int,
        error_message: str | None = None,
    ) -> None:
        self._emit(
            "quality_recovery_completed",
            f"一次性补检索{status}，新增 {new_evidence_count} 条证据",
            {
                "status": status,
                "tool_call_count": tool_call_count,
                "new_evidence_count": new_evidence_count,
                "error_message": error_message,
            },
        )


monitor = ToolMonitor()


class ConnectionManager:
    """
    WebSocket 连接管理器

    active_connections 使用 thread_id 作为 key，保证监控事件只推送给对应任务的前端连接
    """

    def __init__(self) -> None:
        self.active_connections: dict[str, WebSocket] = {}
        # WebSocket 发送必须回到创建连接的事件循环，因此启动时需要显式绑定 loop
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """绑定 FastAPI 主事件循环，并同步注册到 monitor"""
        self.loop = loop
        monitor.set_websocket_manager(self)
        print(f"[Monitor] ConnectionManager manually bound to loop: {id(self.loop)}")

    async def connect(self, websocket: WebSocket, thread_id: str) -> None:
        """接受 WebSocket 连接，并按 thread_id 保存"""
        await websocket.accept()
        self.active_connections[thread_id] = websocket
        print(f"Client connected: {thread_id}")

    def disconnect(self, websocket: WebSocket, thread_id: str) -> None:
        """移除已经断开的 WebSocket 连接"""
        if self.active_connections.get(thread_id) is websocket:
            del self.active_connections[thread_id]
            print(f"Client disconnected: {thread_id}")
        else:
            print(f"Stale websocket disconnected, current connection kept: {thread_id}")

    async def send_personal_message(self, message: str, websocket: WebSocket) -> None:
        """向指定 WebSocket 发送纯文本消息"""
        await websocket.send_text(message)

    async def send_to_thread(self, message: dict[str, Any], thread_id: str) -> None:
        """向指定 thread_id 对应的前端连接发送 JSON 消息"""
        if thread_id in self.active_connections:
            websocket = self.active_connections[thread_id]
            await websocket.send_json(message)


manager = ConnectionManager()
