#!/usr/bin/env python3

import ast
import argparse
import http.client
import json
import math
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from mcp_smoke_test import McpHttpClient


SYSTEM_PROMPT = """\
You control ROS 2 turtlesim through a small set of safe tools.

Use a tool whenever you need ROS state or need to move the turtle. Use one tool
at a time and inspect its result before deciding what to do next. Never invent a
pose or claim motion succeeded without a tool result. The move tool always sends
a stop command after the requested duration. Use drive_square for a square
instead of trying to count individual move calls.

If native function calling is unavailable, emit exactly this fallback syntax:
call:tool_name{"argument":"value"}

When the task is complete, answer briefly in ordinary text. Do not emit a tool
call and a final answer in the same response. Summarize the concrete tool result
in the final answer. If the result includes a pose, state x, y, and theta.
"""

TEXT_TOOL_CALL = re.compile(
    r"^\s*call:([A-Za-z_][A-Za-z0-9_]*)\s*(\{.*\})\s*$",
    re.DOTALL,
)


class GemmaClient:
    def __init__(self, endpoint: str, model: str) -> None:
        parsed = urlsplit(endpoint)
        if parsed.scheme != "http" or not parsed.hostname:
            raise ValueError("The demo currently requires an http:// Gemma endpoint")
        self.host = parsed.hostname
        self.port = parsed.port or 80
        self.path = parsed.path
        self.model = model

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0,
            "max_tokens": 256,
        }
        connection = http.client.HTTPConnection(self.host, self.port, timeout=300)
        try:
            connection.request(
                "POST",
                self.path,
                body=json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            body = response.read().decode("utf-8")
        finally:
            connection.close()

        if response.status >= 400:
            raise RuntimeError(
                f"Gemma request failed with HTTP {response.status}: {body}"
            )

        decoded = json.loads(body)
        if "error" in decoded:
            raise RuntimeError(f"Gemma API error: {decoded['error']}")
        choices = decoded.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("Gemma API returned no choices")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise RuntimeError("Gemma API returned an invalid assistant message")
        return message


class TurtleTools:
    schemas = [
        {
            "type": "function",
            "function": {
                "name": "list_topics",
                "description": "List ROS topics and their message types.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_pose",
                "description": "Read the turtle's current x, y, and heading.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "move",
                "description": (
                    "Apply bounded linear and angular velocity for a short duration, "
                    "then stop and return the new pose."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "linear": {
                            "type": "number",
                            "description": (
                                "Forward velocity from -1.0 to 1.0; defaults to zero."
                            ),
                            "default": 0,
                        },
                        "angular": {
                            "type": "number",
                            "description": (
                                "Angular velocity from -1.5 to 1.5; defaults to zero."
                            ),
                            "default": 0,
                        },
                        "duration": {
                            "type": "number",
                            "description": "Motion duration in seconds, up to 3.",
                        },
                    },
                    "required": ["duration"],
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "drive_square",
                "description": (
                    "Drive a complete four-sided square with bounded motion, "
                    "stopping after each side and turn, then return the new pose."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "linear": {
                            "type": "number",
                            "description": "Forward velocity from 0.1 to 0.8.",
                            "default": 0.5,
                        },
                        "angular": {
                            "type": "number",
                            "description": "Left-turn velocity from 0.6 to 1.5.",
                            "default": 1.0,
                        },
                        "side_duration": {
                            "type": "number",
                            "description": "Duration of each side, from 0.2 to 2 seconds.",
                            "default": 1.0,
                        },
                    },
                    "additionalProperties": False,
                },
            },
        },
    ]

    def __init__(self, client: McpHttpClient, robot_host: str, robot_port: int) -> None:
        self.client = client
        self.client.initialize()
        available_tools = {tool.get("name") for tool in self.client.list_tools()}
        required_tools = {
            "connect_to_robot",
            "get_topics",
            "publish_for_durations",
            "publish_once",
            "subscribe_once",
        }
        missing_tools = sorted(required_tools - available_tools)
        if missing_tools:
            raise RuntimeError(f"ROS MCP Server is missing tools: {missing_tools}")

        connection = self.client.call_tool(
            "connect_to_robot",
            {"ip": robot_host, "port": robot_port},
        )
        port_check = connection.get("connectivity_test", {}).get("port_check", {})
        if port_check.get("open") is not True:
            raise RuntimeError(f"rosbridge port check failed: {port_check}")

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "list_topics":
            self._require_no_arguments(name, arguments)
            return self.client.call_tool("get_topics", {})
        if name == "read_pose":
            self._require_no_arguments(name, arguments)
            return self._read_pose()
        if name == "move":
            return self._move(arguments)
        if name == "drive_square":
            return self._drive_square(arguments)
        raise RuntimeError(f"Model requested unknown tool: {name}")

    def _read_pose(self) -> dict[str, Any]:
        result = self.client.call_tool(
            "subscribe_once",
            {
                "topic": "/turtle1/pose",
                "msg_type": "turtlesim/msg/Pose",
                "timeout": 5,
            },
        )
        pose = result.get("msg")
        if not isinstance(pose, dict):
            raise RuntimeError(f"Invalid pose result: {result}")
        return pose

    def _move(self, arguments: dict[str, Any]) -> dict[str, Any]:
        allowed = {"linear", "angular", "duration"}
        unexpected = sorted(set(arguments) - allowed)
        if unexpected:
            raise ValueError(f"move received unexpected arguments: {unexpected}")
        if "duration" not in arguments:
            raise ValueError("move requires duration")

        linear = self._bounded_number("linear", arguments.get("linear", 0), -1.0, 1.0)
        angular = self._bounded_number(
            "angular", arguments.get("angular", 0), -1.5, 1.5
        )
        duration = self._bounded_number("duration", arguments["duration"], 0.05, 3.0)
        motion = self._twist(linear, angular)
        self._publish_motion_sequence([motion], [duration])
        return self._read_pose()

    def _drive_square(self, arguments: dict[str, Any]) -> dict[str, Any]:
        allowed = {"linear", "angular", "side_duration"}
        unexpected = sorted(set(arguments) - allowed)
        if unexpected:
            raise ValueError(f"drive_square received unexpected arguments: {unexpected}")

        linear = self._bounded_number(
            "linear", arguments.get("linear", 0.5), 0.1, 0.8
        )
        angular = self._bounded_number(
            "angular", arguments.get("angular", 1.0), 0.6, 1.5
        )
        side_duration = self._bounded_number(
            "side_duration", arguments.get("side_duration", 1.0), 0.2, 2.0
        )
        turn_duration = math.pi / (2 * angular)
        forward = self._twist(linear, 0.0)
        turn = self._twist(0.0, angular)
        motions = [motion for _ in range(4) for motion in (forward, turn)]
        durations = [
            duration
            for _ in range(4)
            for duration in (side_duration, turn_duration)
        ]
        self._publish_motion_sequence(motions, durations)
        return self._read_pose()

    def _publish_motion_sequence(
        self,
        motions: list[dict[str, Any]],
        durations: list[float],
    ) -> None:
        if not motions or len(motions) != len(durations) or len(motions) > 8:
            raise ValueError("Motion sequence must contain between 1 and 8 segments")
        if any(
            not math.isfinite(duration) or not 0.05 <= duration <= 3.0
            for duration in durations
        ):
            raise ValueError("Every motion segment must last between 0.05 and 3 seconds")

        stop = self._twist(0.0, 0.0)

        movement_error: Exception | None = None
        try:
            self.client.call_tool(
                "publish_for_durations",
                {
                    "topic": "/turtle1/cmd_vel",
                    "msg_type": "geometry_msgs/msg/Twist",
                    "messages": [*motions, stop],
                    "durations": [*durations, 0.2],
                    "rate_hz": 10,
                },
            )
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
            movement_error = error

        try:
            self.client.call_tool(
                "publish_once",
                {
                    "topic": "/turtle1/cmd_vel",
                    "msg_type": "geometry_msgs/msg/Twist",
                    "msg": stop,
                },
            )
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as stop_error:
            if movement_error:
                raise RuntimeError(
                    f"Movement failed ({movement_error}); stop also failed ({stop_error})"
                ) from stop_error
            raise

        if movement_error:
            raise movement_error

    @staticmethod
    def _require_no_arguments(name: str, arguments: dict[str, Any]) -> None:
        if arguments:
            raise ValueError(f"{name} does not accept arguments")

    @staticmethod
    def _bounded_number(name: str, value: Any, minimum: float, maximum: float) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a number")
        number = float(value)
        if not math.isfinite(number) or not minimum <= number <= maximum:
            raise ValueError(f"{name} must be between {minimum} and {maximum}")
        return number

    @staticmethod
    def _twist(linear: float, angular: float) -> dict[str, Any]:
        return {
            "linear": {"x": linear, "y": 0.0, "z": 0.0},
            "angular": {"x": 0.0, "y": 0.0, "z": angular},
        }


@dataclass
class RequestedTool:
    name: str
    arguments: dict[str, Any]
    call_id: str | None
    assistant_message: dict[str, Any]


@dataclass
class AgentRunResult:
    answer: str
    metrics: dict[str, Any]


def parse_requested_tool(message: dict[str, Any]) -> RequestedTool | None:
    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list) and tool_calls:
        call = tool_calls[0]
        function = call.get("function", {})
        name = function.get("name")
        encoded_arguments = function.get("arguments", "{}")
        if not isinstance(name, str) or not isinstance(encoded_arguments, str):
            raise RuntimeError("Gemma returned an invalid native tool call")
        arguments = json.loads(encoded_arguments)
        if not isinstance(arguments, dict):
            raise RuntimeError("Gemma tool arguments must be a JSON object")
        return RequestedTool(name, arguments, call.get("id"), message)

    content = message.get("content")
    if not isinstance(content, str):
        return None
    match = TEXT_TOOL_CALL.fullmatch(content)
    if not match:
        return None
    encoded_arguments = match.group(2)
    normalized_arguments = re.sub(
        r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:",
        r'\1"\2":',
        encoded_arguments,
    )
    arguments: Any = None
    for candidate in (encoded_arguments, normalized_arguments):
        try:
            arguments = json.loads(candidate)
            break
        except json.JSONDecodeError:
            pass
    else:
        for candidate in (encoded_arguments, normalized_arguments):
            try:
                arguments = ast.literal_eval(candidate)
                break
            except (SyntaxError, ValueError):
                pass
    if not isinstance(arguments, dict):
        raise RuntimeError(
            f"Gemma returned invalid fallback tool arguments: {encoded_arguments}"
        )
    return RequestedTool(match.group(1), arguments, None, message)


def run_agent(
    gemma: GemmaClient,
    turtle: TurtleTools,
    prompt: str,
    max_steps: int,
) -> AgentRunResult:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    started_at = time.perf_counter()
    first_tool_seconds: float | None = None
    model_seconds = 0.0
    model_calls = 0
    tool_seconds = 0.0
    tool_timings: list[dict[str, Any]] = []

    for step in range(1, max_steps + 1):
        print(
            f"[agent] waiting for Gemma model response {model_calls + 1}; "
            "CPU inference may take 1-2 minutes...",
            flush=True,
        )
        model_started_at = time.perf_counter()
        message = gemma.complete(messages, TurtleTools.schemas)
        model_call_seconds = time.perf_counter() - model_started_at
        model_seconds += model_call_seconds
        model_calls += 1
        requested = parse_requested_tool(message)
        if requested is None:
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                raise RuntimeError("Gemma returned neither a tool call nor a final response")
            return AgentRunResult(
                answer=content.strip(),
                metrics={
                    "prompt_to_first_tool_seconds": first_tool_seconds,
                    "model_seconds": model_seconds,
                    "tool_seconds": tool_seconds,
                    "final_response_seconds": model_call_seconds,
                    "total_seconds": time.perf_counter() - started_at,
                    "model_calls": model_calls,
                    "tool_calls": len(tool_timings),
                    "tool_timings": tool_timings,
                },
            )

        requested_at_seconds = time.perf_counter() - started_at
        if first_tool_seconds is None:
            first_tool_seconds = requested_at_seconds
        print(
            f"[step {step}] {requested.name} "
            f"{json.dumps(requested.arguments, sort_keys=True)}",
            flush=True,
        )
        tool_started_at = time.perf_counter()
        result = turtle.execute(requested.name, requested.arguments)
        tool_call_seconds = time.perf_counter() - tool_started_at
        tool_seconds += tool_call_seconds
        tool_timings.append(
            {
                "step": step,
                "name": requested.name,
                "requested_at_seconds": requested_at_seconds,
                "execution_seconds": tool_call_seconds,
            }
        )
        print(f"[result] {json.dumps(result, sort_keys=True)}", flush=True)

        messages.append(requested.assistant_message)
        encoded_result = json.dumps(result, separators=(",", ":"), sort_keys=True)
        if requested.call_id:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": requested.call_id,
                    "name": requested.name,
                    "content": encoded_result,
                }
            )
        else:
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Tool result for {requested.name}: {encoded_result}\n"
                        "Continue the task. Use another tool if needed, otherwise answer."
                    ),
                }
            )

    raise RuntimeError(f"Agent exceeded the maximum of {max_steps} tool steps")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a constrained Gemma-to-ROS MCP turtlesim demo."
    )
    parser.add_argument(
        "prompt",
        nargs="?",
        default="Read the current turtle pose and report it.",
    )
    parser.add_argument(
        "--gemma-endpoint",
        default="http://127.0.0.1:8336/v3/chat/completions",
    )
    parser.add_argument("--model", default="gemma4-e4b-ov")
    parser.add_argument(
        "--mcp-endpoint",
        default="http://127.0.0.1:9000/mcp",
    )
    parser.add_argument("--robot-host", default="127.0.0.1")
    parser.add_argument("--robot-port", type=int, default=9090)
    parser.add_argument("--max-steps", type=int, default=12)
    parser.add_argument(
        "--metrics-file",
        help="Append one JSON metrics record to this JSONL file",
    )
    parser.add_argument(
        "--metrics-label",
        help="Optional label stored with the metrics record",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not 1 <= args.max_steps <= 20:
        raise ValueError("--max-steps must be between 1 and 20")
    if not 1 <= args.robot_port <= 65535:
        raise ValueError("--robot-port must be between 1 and 65535")

    gemma = GemmaClient(args.gemma_endpoint, args.model)
    mcp = McpHttpClient(args.mcp_endpoint)
    print("[agent] connecting ROS MCP Server to rosbridge...", flush=True)
    turtle = TurtleTools(mcp, args.robot_host, args.robot_port)
    print("[agent] connected; submitting the prompt to Gemma.", flush=True)
    result = run_agent(gemma, turtle, args.prompt, args.max_steps)
    metrics_record = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "label": args.metrics_label,
        "model": args.model,
        "prompt": args.prompt,
        **result.metrics,
    }
    print(f"[final] {result.answer}")
    print(f"[metrics] {json.dumps(metrics_record, sort_keys=True)}")
    if args.metrics_file:
        metrics_path = Path(args.metrics_file)
        metrics_path.parent.mkdir(parents=True, exist_ok=True)
        with metrics_path.open("a", encoding="utf-8") as metrics_stream:
            json.dump(metrics_record, metrics_stream, sort_keys=True)
            metrics_stream.write("\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
