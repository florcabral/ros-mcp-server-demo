# Local ROS MCP Demo Plan

## Goal

Build and document a local demo in which Gemma 4 controls ROS 2 turtlesim through
ROS MCP Server. Use NetBird for private connectivity when the components run on
different machines.

## Current implementation status

Last updated: 11 December 2026

### Host

- Ubuntu 24.04.1 LTS
- amd64
- ROS 2 Jazzy
- Disk space before installation: 17 GB free
- Disk space after Gemma installation: 11 GB free

### Installed snaps

| Snap | Version | Revision | Channel |
| --- | --- | --- | --- |
| `gemma4` | `2.0.0+16cf81a` | 411 | `latest/stable` |
| `ros-mcp-server` | `3.1.1` | 8 | `latest/stable` |
| `turtlesim` | `1.0.0` | 10 | `latest/stable` |
| `netbird` | `0.83.2` | 261 | `latest/stable` |

Installed with:

```bash
sudo snap install ros-mcp-server turtlesim netbird
sudo snap install gemma4
```

### Gemma 4

- Selected engine: `intel-cpu`
- Model: `gemma4-e4b-ov`
- OpenAI-compatible endpoint: `http://127.0.0.1:8336/v3`
- Web UI: `http://127.0.0.1:8337`
- Installed model and runtime components use approximately 6.5 GB.
- A direct completion test returned the expected `GEMMA_OK` response.

Installed components:

- `model-e4b-it-int4-ov-1-of-2`
- `model-e4b-it-int4-ov-2-of-2`
- `openvino-model-server`

### ROS and rosbridge

- Installed `ros-jazzy-rosbridge-server` from the ROS 2 apt repository.
- Upgraded only `ros-jazzy-rclpy` from `7.1.3` to `7.1.13`.
- The targeted `rclpy` upgrade was required because the current rosbridge build
  imports `rclpy.experimental`, which was absent from the older host package.
- rosbridge is bound locally at `ws://127.0.0.1:9090`.
- rosbridge reuses message definitions bundled in the turtlesim snap by sourcing:

```bash
source /opt/ros/jazzy/setup.bash
source /snap/turtlesim/current/opt/ros/jazzy/setup.bash
```

This avoids installing a duplicate `ros-jazzy-turtlesim` Debian package.

### ROS MCP Server

Configured with:

```bash
sudo snap set ros-mcp-server \
  transport=streamable-http \
  host=127.0.0.1 \
  port=9000
```

Verified endpoint:

```text
http://127.0.0.1:9000/mcp
```

Verified behavior:

- MCP initialization using protocol version `2025-06-18`
- 31 tools returned by `tools/list`
- Connection to local rosbridge
- Discovery of seven ROS topics
- Reading `/turtle1/pose`
- Publishing bounded commands to `/turtle1/cmd_vel`
- Explicit zero-velocity publication after movement

### Reusable scripts

- `scripts/start_local_stack.sh`
  - Starts the turtlesim snap.
  - Starts host-side rosbridge.
  - Loads the turtlesim snap's ROS message definitions.
  - Stops both child processes when the launcher exits.
- `scripts/mcp_smoke_test.py`
  - Initializes ROS MCP Server.
  - Verifies required MCP tools.
  - Connects to rosbridge.
  - Verifies the turtlesim topics.
  - Reads the current pose.
  - Optionally performs a bounded movement test.
- `scripts/demo_agent.py`
  - Calls the Gemma 4 OpenAI-compatible API.
  - Accepts native OpenAI tool calls and Gemma's textual fallback syntax.
  - Exposes only allowlisted, bounded turtlesim operations.
  - Executes operations through ROS MCP Server.
  - Sends a final stop command after every motion sequence.

### Verified commands

Start the local ROS side:

```bash
scripts/start_local_stack.sh
```

Run a read-only MCP check:

```bash
scripts/mcp_smoke_test.py
```

Run a bounded movement check:

```bash
scripts/mcp_smoke_test.py --move-seconds 1 --linear-velocity 0.5
```

Run the local model agent:

```bash
scripts/demo_agent.py \
  "Read the current pose and report x, y, and theta."
```

Run the square demo:

```bash
scripts/demo_agent.py \
  "Drive one small square with the dedicated square tool, then report the measured final x, y, and theta."
```

### Test results

- Gemma selected `read_pose`, consumed the MCP result, and reported the measured
  x, y, and theta values.
- Gemma completed a multi-step read, move, and report workflow.
- A low-level prompt asking Gemma to count eight separate motion calls was not
  reliable: the model lost count and declared success early.
- The final demo therefore exposes a bounded `drive_square` operation. It
  expands deterministically into four forward segments and four 90-degree turns
  through ROS MCP Server.
- The verified square run returned to within approximately 2 cm of its starting
  position and ended stopped.

### Timing results

The timing benchmark performed one warm-up followed by five measured square
runs. turtlesim was reset before every measured sample.

| Measurement | Median | Range |
| --- | ---: | ---: |
| Prompt to first tool request | 82.6 s | 54.4-100.9 s |
| Square tool execution | 15.1 s | 15.0-15.2 s |
| Final model response | 150.5 s | 118.6-173.0 s |
| Total model time | 233.1 s | 178.4-273.9 s |
| End-to-end prompt time | 248.2 s | 193.6-288.9 s |

Raw samples are stored in `benchmark-results/timing-samples.jsonl`; the
generated aggregate is in `benchmark-results/timing-summary.json`.

### Known limitations

- The selected OpenVINO endpoint recognizes requested functions but currently
  returns calls such as `call:read_pose{}` in assistant text while leaving the
  OpenAI `tool_calls` array empty.
- Gemma sometimes emits relaxed object syntax with single-quoted values or
  unquoted keys. The adapter parses only JSON or safe Python literal data,
  applies an allowlist, and validates all motion values.
- `connect_to_robot` reports a failed ICMP ping because the confined
  `ros-mcp-server` snap cannot execute `ping`. Its TCP port check succeeds, and
  all rosbridge operations work.
- The turtlesim snap logs a Fast DDS shared-memory permission warning and falls
  back to its supported network transport. ROS discovery and control work.
- NetBird is installed and its service is active, but the client is still in
  `NeedsLogin` state.

### Remaining work

1. Enrol NetBird after choosing interactive login or a setup key.
2. Repeat the working local test over NetBird addresses.
3. Add narrow NetBird access policies for Gemma, MCP, and rosbridge ports.
4. Record the square demo.
5. Add the recording to the article and companion repository.
6. Review and publish the completed blog draft.

## Demo architecture

```text
Prompt
  |
  v
MCP-capable client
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

For initial development, run everything on one Ubuntu system. Once the local
workflow works, use NetBird addresses in place of localhost to validate the
multi-machine workflow.

## Implementation phases

### 1. Preflight

- Record the Ubuntu release, CPU architecture, available memory, disk space, and
  graphics session.
- Record the installed snapd version.
- Confirm stable snap availability for:
  - `gemma4`
  - `ros-mcp-server`
  - `turtlesim`
  - `netbird`
- Confirm there is enough free storage for the inference snap and model.

### 2. Install the snaps

- Install each snap from its stable channel.
- Record its installed version, revision, publisher, and tracking channel.
- Confirm each command entrypoint is available.
- Inspect services installed by Gemma 4, ROS MCP Server, and NetBird.

### 3. Validate components independently

#### Gemma 4

- Run `gemma4 status`.
- Record the automatically selected inference engine and model name.
- Test the bundled chat command.
- Test the OpenAI-compatible API with a small completion request.
- Record startup time, response time, memory use, and any accelerator selected.

#### turtlesim

- Launch the graphical application.
- Confirm the window renders correctly.
- Confirm `/turtle1/cmd_vel` and `/turtle1/pose` are available.

#### ROS MCP Server

- Inspect the default configuration.
- Start with the default stdio transport for a local client test.
- Configure streamable HTTP for the networked test.
- Confirm MCP initialization and tool discovery.

#### NetBird

- Confirm the client and service run.
- Enrol peers only when the local single-machine demo is working.
- Verify peer connectivity and apply narrow access policies.

### 4. Add rosbridge

- Detect the installed ROS 2 distribution.
- Install the matching `rosbridge-server` package if it is missing.
- Launch its WebSocket endpoint.
- Verify ROS topics through rosbridge before involving MCP.

### 5. Select and configure an MCP client

- Prefer an existing MCP-capable client that can use Gemma 4's
  OpenAI-compatible API.
- Verify model chat independently from tool calling.
- Register ROS MCP Server.
- Verify that the client can list MCP tools.
- Verify that Gemma can request a tool call and consume its result.
- If tool calling is unreliable, implement a small constrained MCP orchestration
  client with timeouts and an iteration limit.

### 6. End-to-end tests

Run increasingly complex prompts:

1. Discover the ROS topics and services relevant to turtlesim.
2. Read and report the current turtle pose.
3. Move forward slowly for two seconds, then stop.
4. Turn 90 degrees, move forward, then stop.
5. Drive in a square and report the final pose.

For every movement test:

- Cap linear and angular velocity.
- Cap command duration.
- Send a final zero-velocity command.
- Keep a manual stop command ready.

### 7. Networked test

- Put the inference and MCP endpoints behind NetBird addresses.
- Restrict access to the required ports:
  - Gemma API
  - MCP HTTP transport
  - rosbridge WebSocket
- Confirm the demo works over NetBird.
- Confirm disabling the relevant access policy blocks the demo.
- Do not expose these services directly to the public internet.

### 8. Record the demo

Use a side-by-side layout:

- MCP client or terminal on the left.
- turtlesim on the right.

Record a short sequence:

1. Enter the square-driving prompt.
2. Show a compact indication of ROS discovery or MCP tool calls.
3. Show the turtle complete the movement.
4. Show the final stop and reported pose.

Prefer a short MP4 or WebM. Produce a GIF only if the publishing platform
requires it. Before recording, remove setup keys, peer identifiers, account
details, and unrelated terminal history.

## Test matrix

| Layer | Test | Success condition |
| --- | --- | --- |
| Host | Snap and model storage | Enough free disk space |
| Inference | Local completion | Gemma returns a valid response |
| ROS | Topic inspection | Turtle command and pose topics are present |
| rosbridge | WebSocket connection | Client reaches the ROS graph |
| MCP | Initialization and tool listing | ROS tools are returned |
| Discovery | Topic discovery prompt | Correct topics and types are identified |
| Control | Bounded velocity command | Turtle moves and stops |
| Agent loop | Square prompt | Multiple tool calls complete successfully |
| Recovery | Service restart | Demo works without reinstalling |
| Network | NetBird connectivity | Required endpoints are reachable |
| Access control | Disable policy | Remote access is blocked |

## Blog outline

### 1. Introduction

- Show the completed demo.
- State that a local model is controlling turtlesim through MCP and ROS.

### 2. What is being built

- Present the architecture diagram.
- Explain the role of the model, MCP client, MCP server, rosbridge, ROS, and
  NetBird.

### 3. Components

- Gemma 4 inference snap
- ROS MCP Server snap
- turtlesim snap
- NetBird snap
- rosbridge
- MCP client

### 4. Preparing the environment

- Ubuntu and ROS versions
- Hardware and architecture
- Snap channels and revisions
- Local and networked layouts

### 5. Creating the private network

- Install and enrol NetBird.
- Verify peer connectivity.
- Restrict access to the required endpoints.

### 6. Starting local inference

- Install Gemma 4.
- Show engine selection.
- Test chat and the OpenAI-compatible API.

### 7. Starting turtlesim and rosbridge

- Launch turtlesim.
- Inspect the ROS graph.
- Start and verify rosbridge.

### 8. Starting ROS MCP Server

- Configure its transport.
- Connect it to rosbridge.
- Verify MCP tools.

### 9. Connecting the MCP client

- Configure the Gemma endpoint.
- Register ROS MCP Server.
- Explain the model-client-tool interaction.

### 10. Letting the model inspect ROS

- Use a discovery-only prompt.
- Show the relevant topic and type discovery.

### 11. First movement

- Run a bounded forward-motion prompt.
- Show the movement, stop command, and final pose.

### 12. Complete demo

- Run the square-driving prompt.
- Embed the recording.
- Summarize the tool-call sequence.

### 13. Testing and validation

- Document component, integration, recovery, and network tests.
- Include useful latency and resource measurements.

### 14. Limitations

- The MCP client remains a required component.
- Tool-calling quality depends on the local model and client.
- rosbridge is a separate ROS component.
- Physical robots require stricter validation than turtlesim.

### 15. Security and safety

- Restrict network access.
- Use ROS operation allowlists.
- Enforce velocity, duration, and iteration limits.
- Require a final stop command.

### 16. Next steps

- Try another simulator or a physical ROS robot.
- Add approval before motion.
- Add camera input.
- Measure inference and control latency.
- Package more of the integration workflow.

## Working notes to capture during implementation

- Exact install commands
- Snap versions, revisions, and channels
- Selected Gemma engine and model
- API and MCP endpoint paths
- ROS distribution and topic types
- Test prompts and trimmed tool-call transcripts
- Problems encountered and their fixes
- Timing and resource measurements
- Final recording command and output format
