#!/usr/bin/env python3

import argparse
import http.client
import json
import sys
from typing import Any
from urllib.parse import urlsplit


PROTOCOL_VERSION = "2025-06-18"
REQUIRED_TOOLS = {
    "connect_to_robot",
    "get_topics",
    "publish_for_durations",
    "publish_once",
    "subscribe_once",
}


class McpHttpClient:
    def __init__(self, endpoint: str) -> None:
        parsed = urlsplit(endpoint)
        if parsed.scheme != "http" or not parsed.hostname:
            raise ValueError("The smoke test currently requires an http:// endpoint")

        self.host = parsed.hostname
        self.port = parsed.port or 80
        self.path = parsed.path or "/mcp"
        self.session_id: str | None = None
        self.next_request_id = 1

    def initialize(self) -> dict[str, Any]:
        response = self._request(
            {
                "jsonrpc": "2.0",
                "id": self._request_id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {
                        "name": "ros-mcp-local-smoke-test",
                        "version": "0.1.0",
                    },
                },
            }
        )
        self._request(
            {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
            }
        )
        return self._result(response)

    def list_tools(self) -> list[dict[str, Any]]:
        response = self._request(
            {
                "jsonrpc": "2.0",
                "id": self._request_id(),
                "method": "tools/list",
                "params": {},
            }
        )
        result = self._result(response)
        tools = result.get("tools")
        if not isinstance(tools, list):
            raise RuntimeError("MCP tools/list returned an invalid tools value")
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        response = self._request(
            {
                "jsonrpc": "2.0",
                "id": self._request_id(),
                "method": "tools/call",
                "params": {
                    "name": name,
                    "arguments": arguments,
                },
            }
        )
        result = self._result(response)
        if result.get("isError"):
            raise RuntimeError(f"MCP tool {name} failed: {self._tool_text(result)}")

        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured

        text = self._tool_text(result)
        try:
            decoded = json.loads(text)
        except json.JSONDecodeError as error:
            raise RuntimeError(f"MCP tool {name} returned non-JSON content: {text}") from error
        if not isinstance(decoded, dict):
            raise RuntimeError(f"MCP tool {name} returned an invalid result")
        return decoded

    def _request_id(self) -> int:
        request_id = self.next_request_id
        self.next_request_id += 1
        return request_id

    def _request(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        connection = http.client.HTTPConnection(self.host, self.port, timeout=30)
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id

        try:
            connection.request(
                "POST",
                self.path,
                body=json.dumps(payload),
                headers=headers,
            )
            response = connection.getresponse()
            body = response.read().decode("utf-8")
            returned_session = response.getheader("Mcp-Session-Id")
            if returned_session:
                self.session_id = returned_session
        finally:
            connection.close()

        if response.status >= 400:
            raise RuntimeError(
                f"MCP request failed with HTTP {response.status}: {body}"
            )

        if not body:
            return None

        data_lines = [
            line.removeprefix("data:").lstrip()
            for line in body.splitlines()
            if line.startswith("data:")
        ]
        encoded_message = "\n".join(data_lines) if data_lines else body
        message = json.loads(encoded_message)
        if not isinstance(message, dict):
            raise RuntimeError("MCP endpoint returned an invalid JSON-RPC message")
        return message

    @staticmethod
    def _result(response: dict[str, Any] | None) -> dict[str, Any]:
        if response is None:
            raise RuntimeError("MCP endpoint returned no JSON-RPC response")
        if "error" in response:
            raise RuntimeError(f"MCP JSON-RPC error: {response['error']}")
        result = response.get("result")
        if not isinstance(result, dict):
            raise RuntimeError("MCP endpoint returned an invalid result")
        return result

    @staticmethod
    def _tool_text(result: dict[str, Any]) -> str:
        content = result.get("content")
        if not isinstance(content, list):
            return ""
        return "\n".join(
            item["text"]
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Smoke-test ROS MCP Server against a running turtlesim."
    )
    parser.add_argument(
        "--endpoint",
        default="http://127.0.0.1:9000/mcp",
        help="ROS MCP Server streamable HTTP endpoint",
    )
    parser.add_argument(
        "--robot-host",
        default="127.0.0.1",
        help="Host running rosbridge",
    )
    parser.add_argument(
        "--robot-port",
        type=int,
        default=9090,
        help="rosbridge WebSocket port",
    )
    parser.add_argument(
        "--move-seconds",
        type=float,
        default=0.0,
        help="Move forward for this duration; zero performs a read-only test",
    )
    parser.add_argument(
        "--linear-velocity",
        type=float,
        default=0.5,
        help="Forward velocity used with --move-seconds",
    )
    return parser.parse_args()


def validate_args(args: argparse.Namespace) -> None:
    if not 0 <= args.move_seconds <= 5:
        raise ValueError("--move-seconds must be between 0 and 5")
    if not 0 < args.linear_velocity <= 1:
        raise ValueError("--linear-velocity must be greater than 0 and at most 1")
    if not 1 <= args.robot_port <= 65535:
        raise ValueError("--robot-port must be between 1 and 65535")


def main() -> int:
    args = parse_args()
    validate_args(args)

    client = McpHttpClient(args.endpoint)
    server = client.initialize()
    tools = client.list_tools()
    tool_names = {tool.get("name") for tool in tools}
    missing_tools = sorted(REQUIRED_TOOLS - tool_names)
    if missing_tools:
        raise RuntimeError(f"ROS MCP Server is missing tools: {missing_tools}")

    connection = client.call_tool(
        "connect_to_robot",
        {
            "ip": args.robot_host,
            "port": args.robot_port,
        },
    )
    port_check = connection.get("connectivity_test", {}).get("port_check", {})
    if port_check.get("open") is not True:
        raise RuntimeError(f"rosbridge port check failed: {port_check}")

    topics = client.call_tool("get_topics", {})
    required_topics = {"/turtle1/cmd_vel", "/turtle1/pose"}
    discovered_topics = set(topics.get("topics", []))
    missing_topics = sorted(required_topics - discovered_topics)
    if missing_topics:
        raise RuntimeError(f"Missing turtlesim topics: {missing_topics}")

    initial_pose = client.call_tool(
        "subscribe_once",
        {
            "topic": "/turtle1/pose",
            "msg_type": "turtlesim/msg/Pose",
            "timeout": 5,
        },
    )["msg"]
    final_pose = initial_pose

    if args.move_seconds:
        motion = {
            "linear": {"x": args.linear_velocity, "y": 0.0, "z": 0.0},
            "angular": {"x": 0.0, "y": 0.0, "z": 0.0},
        }
        stop = {
            "linear": {"x": 0.0, "y": 0.0, "z": 0.0},
            "angular": {"x": 0.0, "y": 0.0, "z": 0.0},
        }
        try:
            client.call_tool(
                "publish_for_durations",
                {
                    "topic": "/turtle1/cmd_vel",
                    "msg_type": "geometry_msgs/msg/Twist",
                    "messages": [motion, stop],
                    "durations": [args.move_seconds, 0.2],
                    "rate_hz": 10,
                },
            )
        finally:
            client.call_tool(
                "publish_once",
                {
                    "topic": "/turtle1/cmd_vel",
                    "msg_type": "geometry_msgs/msg/Twist",
                    "msg": stop,
                },
            )

        final_pose = client.call_tool(
            "subscribe_once",
            {
                "topic": "/turtle1/pose",
                "msg_type": "turtlesim/msg/Pose",
                "timeout": 5,
            },
        )["msg"]

    report = {
        "server": server.get("serverInfo"),
        "protocol": server.get("protocolVersion"),
        "tool_count": len(tools),
        "topic_count": topics.get("topic_count"),
        "initial_pose": initial_pose,
        "final_pose": final_pose,
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
