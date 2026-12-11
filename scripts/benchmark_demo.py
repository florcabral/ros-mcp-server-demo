#!/usr/bin/env python3

import argparse
import json
import platform
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from demo_agent import GemmaClient, TurtleTools, run_agent
from mcp_smoke_test import McpHttpClient


WARMUP_PROMPT = "Read the current pose and report x, y, and theta."
SQUARE_PROMPT = (
    "Drive one small square with the dedicated square tool, then report the "
    "measured final x, y, and theta."
)
SUMMARY_FIELDS = (
    "prompt_to_first_tool_seconds",
    "tool_seconds",
    "final_response_seconds",
    "model_seconds",
    "total_seconds",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark the local Gemma-to-ROS MCP square demo."
    )
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument(
        "--samples-file",
        default="benchmark-results/timing-samples.jsonl",
    )
    parser.add_argument(
        "--summary-file",
        default="benchmark-results/timing-summary.json",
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
    return parser.parse_args()


def reset_turtle(client: McpHttpClient) -> None:
    result = client.call_tool(
        "call_service",
        {
            "service_name": "/reset",
            "service_type": "std_srvs/srv/Empty",
            "request": {},
            "timeout": 5,
        },
    )
    if result.get("success") is not True:
        raise RuntimeError(f"Failed to reset turtlesim: {result}")
    time.sleep(0.5)


def summarize(samples: list[dict[str, Any]], field: str) -> dict[str, float]:
    values = [sample["metrics"][field] for sample in samples]
    if any(not isinstance(value, (int, float)) for value in values):
        raise RuntimeError(f"Metric {field} contains a non-numeric value")
    return {
        "median": statistics.median(values),
        "mean": statistics.mean(values),
        "minimum": min(values),
        "maximum": max(values),
    }


def main() -> int:
    args = parse_args()
    if not 1 <= args.runs <= 20:
        raise ValueError("--runs must be between 1 and 20")
    if not 1 <= args.robot_port <= 65535:
        raise ValueError("--robot-port must be between 1 and 65535")

    samples_path = Path(args.samples_file)
    summary_path = Path(args.summary_file)
    samples_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    samples_path.write_text("", encoding="utf-8")

    gemma = GemmaClient(args.gemma_endpoint, args.model)
    mcp = McpHttpClient(args.mcp_endpoint)
    turtle = TurtleTools(mcp, args.robot_host, args.robot_port)

    print("[benchmark] warming the model", flush=True)
    reset_turtle(mcp)
    warmup = run_agent(gemma, turtle, WARMUP_PROMPT, max_steps=3)
    print(f"[warmup] {warmup.answer}", flush=True)

    samples: list[dict[str, Any]] = []
    for sample_number in range(1, args.runs + 1):
        print(f"[benchmark] sample {sample_number}/{args.runs}", flush=True)
        reset_turtle(mcp)
        result = run_agent(gemma, turtle, SQUARE_PROMPT, max_steps=4)
        sample = {
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "sample": sample_number,
            "model": args.model,
            "prompt": SQUARE_PROMPT,
            "answer": result.answer,
            "metrics": result.metrics,
        }
        samples.append(sample)
        with samples_path.open("a", encoding="utf-8") as samples_stream:
            json.dump(sample, samples_stream, sort_keys=True)
            samples_stream.write("\n")
        print(
            "[sample metrics] "
            + json.dumps(result.metrics, sort_keys=True),
            flush=True,
        )

    summary = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "model": args.model,
            "gemma_endpoint": args.gemma_endpoint,
            "mcp_endpoint": args.mcp_endpoint,
            "robot_host": args.robot_host,
            "robot_port": args.robot_port,
        },
        "method": {
            "warmup_runs": 1,
            "measured_runs": args.runs,
            "reset_between_runs": True,
            "prompt": SQUARE_PROMPT,
            "units": "seconds",
        },
        "metrics": {
            field: summarize(samples, field)
            for field in SUMMARY_FIELDS
        },
    }
    summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print("[summary] " + json.dumps(summary, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
