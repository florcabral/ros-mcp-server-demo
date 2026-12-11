# ROS MCP Server turtlesim demo

Local Gemma 4 inference controlling ROS 2 turtlesim through ROS MCP Server and
rosbridge.

The demo keeps model decisions behind a small allowlisted adapter. Gemma can
inspect the turtle pose, request bounded movement, and select a deterministic
square-driving capability. All ROS operations are executed through
ROS MCP Server.

## Status

- Local Gemma, MCP, rosbridge, and turtlesim path: verified
- Read-only and bounded-motion smoke tests: verified
- Five-run timing benchmark: complete
- NetBird two-peer topology: planned, not yet verified
- Demo recording: pending

## Architecture

```text
Prompt
  |
  v
Demo client
  |-- Gemma 4 OpenAI-compatible API
  `-- ROS MCP Server
        |
        v
     rosbridge
        |
        v
      ROS 2
        |
        v
    turtlesim
```

## Tested environment

- Ubuntu 24.04.1 LTS on amd64
- ROS 2 Jazzy
- Gemma 4 `2.0.0+16cf81a`, revision 411
- ROS MCP Server `3.1.1`, revision 8
- turtlesim `1.0.0`, revision 10

## Install

```bash
sudo snap install ros-mcp-server turtlesim netbird
sudo snap install gemma4
sudo apt install ros-jazzy-rosbridge-server
```

Configure ROS MCP Server for the local streamable HTTP test:

```bash
sudo snap set ros-mcp-server \
  transport=streamable-http \
  host=127.0.0.1 \
  port=9000
```

Use `gemma4 status` to confirm the selected engine, model, and API endpoint. The
tested system selected `intel-cpu`, model `gemma4-e4b-ov`, and endpoint
`http://127.0.0.1:8336/v3`.

## Run

Start turtlesim and rosbridge:

```bash
./scripts/start_local_stack.sh
```

Keep that terminal open while using the demo. The launcher owns both processes
and rejects a second instance instead of leaving duplicate rosbridge nodes.

In another terminal, verify MCP discovery and pose reading:

```bash
./scripts/mcp_smoke_test.py
```

Run a bounded motion smoke test:

```bash
./scripts/mcp_smoke_test.py \
  --move-seconds 1 \
  --linear-velocity 0.5
```

Run the model-driven square demo:

```bash
./scripts/demo_agent.py \
  "Drive one small square with the dedicated square tool, then report the measured final x, y, and theta."
```

The tested CPU engine needs roughly 1-2 minutes before requesting its first
tool. The client prints a waiting message during inference; the turtle starts
moving only after Gemma selects the motion tool.

## Benchmark

With the local stack running:

```bash
./scripts/benchmark_demo.py --runs 5
```

The benchmark performs one model warm-up, resets turtlesim before every
measured run, and records:

- Prompt-to-first-tool time
- Tool execution time
- Final response time
- Total model time
- End-to-end prompt time

Results are written to `benchmark-results/`.

The completed CPU benchmark produced:

| Measurement | Median | Range |
| --- | ---: | ---: |
| Prompt to first tool request | 82.6 s | 54.4-100.9 s |
| Square tool execution | 15.1 s | 15.0-15.2 s |
| Final model response | 150.5 s | 118.6-173.0 s |
| End-to-end prompt time | 248.2 s | 193.6-288.9 s |

These are local results for the tested `intel-cpu` OpenVINO engine, not a
cross-hardware performance comparison.

## Project files

- `scripts/start_local_stack.sh`: launches turtlesim and rosbridge
- `scripts/mcp_smoke_test.py`: verifies MCP and ROS behavior
- `scripts/demo_agent.py`: constrained Gemma-to-MCP client
- `scripts/benchmark_demo.py`: repeatable timing benchmark
- `demo-plan.md`: implementation notes and verified environment

## Safety scope

This is a turtlesim demonstration, not a physical-robot controller. The adapter
still applies basic boundaries:

- Allowlisted operations
- Velocity and duration limits
- A maximum motion-sequence length
- Explicit zero-velocity commands
- A maximum number of model tool steps

Physical hardware requires additional validation, independent watchdogs,
emergency-stop behavior, and application-specific safety controls.