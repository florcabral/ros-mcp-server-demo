# Controlling ROS 2 turtlesim with Gemma 4 and ROS MCP Server

<!--
Draft status:
- The localhost workflow has been implemented and tested.
- Record and insert the demo video or GIF.
- Complete and verify the NetBird portion.
-->

ROS-based robots already expose the building blocks needed to observe and act:
topics, services, and actions. Inference can add a higher-level interface that
interprets an operator's request, reasons over the capabilities available in
the ROS graph, and selects an appropriate bounded behavior.

The model does not replace ROS or the deterministic control software beneath
it. It sits above them. MCP makes that boundary practical by presenting robot
capabilities as structured tools that an inference client can discover and
call.

I wanted to find out how much work it would take to assemble that pattern with
a locally running language model and an ordinary ROS 2 application.

The target was deliberately small: give Gemma 4 a prompt, let it inspect and
control turtlesim through MCP, and have it report the pose it measured from ROS.

The result was a compact stack assembled mostly from snaps:

- [Gemma 4](https://snapcraft.io/gemma4) for local inference
- [ROS MCP Server](https://snapcraft.io/ros-mcp-server) for ROS tools over MCP
- [turtlesim](https://snapcraft.io/turtlesim) as the ROS 2 application
- [NetBird](https://snapcraft.io/netbird) for the private networked version of
  the experiment

The final local demo accepts a request to drive a square, lets Gemma choose a
bounded operation, executes the motion through ROS MCP Server, and returns the
measured final pose to the model.

<!-- TODO: Insert the finished demo video or GIF here. -->

## The stack

There are a few boundaries hidden inside the phrase "let the model control
ROS":

```text
Natural-language prompt
          |
          v
   Small demo client
      |         |
      |         +----> Gemma 4 inference API
      |
      +--------------> ROS MCP Server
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

Gemma provides inference, but it does not connect directly to MCP. A small
client manages the conversation, presents tools to the model, executes approved
tool requests, and returns results.

ROS MCP Server provides the ROS-facing tools. It reaches the ROS graph through
rosbridge, which means turtlesim does not need to know that a model is involved.
From its point of view, it is still receiving normal
`geometry_msgs/msg/Twist` messages and publishing its normal pose.

I first ran every component on one Ubuntu system. Keeping Gemma, MCP, and
rosbridge on localhost made failures much easier to isolate. NetBird is the
next layer, not a prerequisite for proving the control path.

## Getting to the interesting part quickly

The four packages came from the Snap Store:

```bash
sudo snap install ros-mcp-server turtlesim netbird
sudo snap install gemma4
```

On the test system, the Gemma snap selected its `intel-cpu` engine and served
the `gemma4-e4b-ov` model through an OpenAI-compatible endpoint. The model and
runtime components occupied approximately 6.5 GB.

```text
engine: intel-cpu
entrypoints:
    openai:
        url: http://localhost:8336/v3
model:
    name: gemma4-e4b-ov
```

That hardware-aware selection is an important part of the experience. I did
not have to assemble an OpenVINO environment and then locate matching model
artifacts before testing the idea. The snap installed the appropriate
components and started the inference service.

ROS MCP Server also runs as a snap service when configured for streamable HTTP.
For the local test, I kept it on `127.0.0.1:9000`. The turtlesim snap supplied
the graphical application and its ROS message definitions.

rosbridge remained a separate ROS package. It connected ROS MCP Server to the
ROS graph over a WebSocket on port 9090.

## Proving each boundary

Before asking a model to do anything, I tested the pieces separately.

First, a direct request to Gemma returned the expected response. Then rosbridge
listed the turtlesim topics. Finally, a small MCP smoke test initialized ROS MCP
Server, listed its tools, connected it to rosbridge, and read the turtle pose.

The server exposed 31 MCP tools and found seven ROS topics, including the two
that mattered most:

```text
/turtle1/cmd_vel  geometry_msgs/msg/Twist
/turtle1/pose     turtlesim/msg/Pose
```

A bounded publishing test moved the turtle from approximately `x=5.8804` to
`x=6.3764`. Its reported linear and angular velocities were both zero at the
end.

This separation made debugging much less mysterious. If a direct inference
request failed, ROS was irrelevant. If MCP could not read the pose, the model
was irrelevant. Only after both paths worked independently did I connect them.

## MCP gives the model a useful ROS surface

The demo client gives Gemma four high-level operations:

- List ROS topics
- Read the current turtle pose
- Perform one bounded movement
- Drive a bounded square

Underneath, those operations use ROS MCP Server tools such as `get_topics`,
`subscribe_once`, `publish_for_durations`, and `publish_once`. The client does
not bypass MCP and publish directly to ROS.

For a read-only test, I asked:

```text
Read the current pose and report x, y, and theta.
```

Gemma requested the pose tool, received a live ROS message, and included the
measured values in its final response:

```text
[step 1] read_pose {}
[result] {"angular_velocity": 0.0, "linear_velocity": 0.0,
          "theta": -2.99837064743042,
          "x": 6.86164665222168,
          "y": 6.526061058044434}

[final] The current pose is x=6.86164665222168,
        y=6.526061058044434,
        and theta=-2.99837064743042.
```

The important part is not the prose. It is that the values came from a ROS
subscription rather than from the model's imagination.

## A small compatibility surprise

The selected OpenVINO endpoint understood the function descriptions sent with
the prompt, but it did not populate the standard OpenAI `tool_calls` array.
Instead, it returned calls as assistant text:

```text
call:read_pose{}
```

Some responses also used relaxed object syntax, including unquoted keys.

That meant a generic OpenAI-compatible tool client would not complete the loop.
For this experiment, I added a narrow compatibility adapter that accepts both
standard tool calls and Gemma's textual form.

The adapter is deliberately restrictive. It accepts only known tool names,
parses only JSON or safe literal dictionaries, rejects unknown arguments, and
validates every motion value. Treating model output as untrusted input is more
important than making the parser permissive.

## The first square did not work

The most useful result came from a failed attempt.

I initially asked Gemma to construct a square from eight individual calls:
four forward movements alternating with four turns. The model started
correctly, then lost count. It produced five forward movements and only two
turns before declaring the task finished.

That is a poor control contract. Exact sequencing and counting are deterministic
jobs, but I had handed them to a probabilistic model.

The revised design exposes one bounded `drive_square` capability. Gemma still
decides whether to use it and supplies parameters within a narrow range.
Deterministic code expands the request into four sides and four 90-degree turns,
publishes the sequence through ROS MCP Server, and stops the turtle at the end.

This is a more useful pattern for robotics:

1. The model selects an approved behavior.
2. The application validates its parameters.
3. Deterministic software performs the control sequence.
4. ROS reports what actually happened.
5. The model explains the observed result.

The model remains useful without being responsible for every low-level timing
decision.

## The working demo

The final prompt was:

```text
Drive one small square with the dedicated square tool, then report the
measured final x, y, and theta.
```

Gemma selected the square operation:

```text
[step 1] drive_square {
  "angular": 0.6,
  "linear": 0.3,
  "side_duration": 0.5
}
```

The tool translated that request into eight bounded motion segments. Every
sequence ended with an explicit zero-velocity message, followed by a second
stop publication on the cleanup path.

The measured final pose was:

```text
[result] {
  "angular_velocity": 0.0,
  "linear_velocity": 0.0,
  "theta": -2.801555871963501,
  "x": 6.852464199066162,
  "y": 6.533219337463379
}
```

Gemma then used those measured values in its response:

```text
The turtle has successfully driven a small square. The final pose is
x=6.852464199066162, y=6.533219337463379, and
theta=-2.801555871963501.
```

The turtle finished within approximately 2 cm of its starting position and
reported zero linear and angular velocity.

## Timing the local run

I measured five square runs after one model warm-up, resetting turtlesim before
every measured sample. These numbers describe this particular CPU-selected
OpenVINO setup; they are not intended as a cross-hardware benchmark.

| Measurement | Median | Range |
| --- | ---: | ---: |
| Prompt to first tool request | 82.6 s | 54.4-100.9 s |
| Square tool execution | 15.1 s | 15.0-15.2 s |
| Final model response | 150.5 s | 118.6-173.0 s |
| Total model time | 233.1 s | 178.4-273.9 s |
| End-to-end prompt time | 248.2 s | 193.6-288.9 s |

The ROS operation itself was consistent: the bounded square, final stop, and
pose read took about 15 seconds in every sample. Most of the elapsed time was
local inference, especially generation of the final natural-language response.
That makes the demo better suited to showing a complete local workflow than to
showing low-latency teleoperation.

The raw samples and generated summary are available in the
[companion repository](https://github.com/florcabral/ros-mcp-server-demo/tree/main/benchmark-results).

## The guardrails matter more than the prompt

The demo is only turtlesim, but I still kept motion behind deterministic
controls:

- The model can use only allowlisted operations.
- Linear and angular velocities have hard limits.
- Every segment has a duration limit.
- A sequence can contain no more than eight segments.
- Every motion path sends an explicit stop.
- The agent loop has a maximum number of tool calls.

A system prompt also asks the model to stop and report measured results, but
that is guidance, not a safety mechanism. The actual limits live in code the
model cannot rewrite through a prompt.

Moving from turtlesim to physical hardware would require much more: operation
allowlists tailored to the robot, watchdogs, independent stop behavior, state
validation, and probably human approval before motion.

## What the snaps changed

The interesting part of the experiment was not avoiding every integration
step. It was reducing the amount of environment assembly required before I
could work on the interaction itself.

The Gemma snap selected and served a compatible local inference stack. ROS MCP
Server provided a packaged MCP-to-ROS layer and a background HTTP service.
turtlesim supplied a familiar ROS application and the message definitions
rosbridge needed.

There was still real integration work:

- rosbridge is a separate ROS component.
- A client is required between the model and MCP.
- The host's older `rclpy` package had to be aligned with the newer rosbridge
  package.
- The inference endpoint's textual tool-call format needed an adapter.

Two warnings also turned out to be non-blocking. The confined ROS MCP snap
could test the rosbridge TCP port but could not execute ICMP `ping`.
turtlesim logged a Fast DDS shared-memory permission warning and fell back to
a supported network transport. ROS discovery and motion continued to work.

These are exactly the sorts of details worth surfacing in a practical
experiment. Packaging shortens the path, but it does not remove the need to
understand the boundaries.

## Adding the private network

<!--
TODO: This portion is planned but has not been validated end to end.
Replace it with tested details before publication.
-->

The localhost version proves the control path. The next version puts the ROS
side and the inference or client side on separate Ubuntu systems connected
through NetBird.

That topology keeps the same application interfaces:

| Service | Default port |
| --- | ---: |
| Gemma OpenAI-compatible API | 8336/TCP |
| ROS MCP Server | 9000/TCP |
| rosbridge WebSocket | 9090/TCP |

The point is not merely remote access. NetBird provides private peer addresses
and access policies, so the inference, MCP, and rosbridge endpoints do not need
to be exposed directly to the internet.

The networked acceptance test should be the same test already proven locally:
read the pose, perform one bounded movement, drive the square, and verify the
final stop. Disabling the relevant NetBird policy should then make the same
calls fail.

<!--
Before publication:
- Enrol both peers with setup keys.
- Record anonymized peer details.
- Document the tested policy.
- Repeat the smoke and square tests over NetBird addresses.
-->

## What I would try next

The immediate work is practical:

- Finish the NetBird test.
- Record turtlesim and the agent terminal side by side.
- Add the recording to the companion repository or article media.

After that, the same architecture opens more interesting experiments:

- Add approval before motion.
- Give the model a carefully restricted set of robot-specific behaviors.
- Replace turtlesim with another ROS simulator.
- Add camera input and explore Gemma 4's multimodal capabilities.
- Measure inference, MCP, network, and motion latency separately.

The main lesson is not that a language model can publish a velocity message.
It is that local inference, MCP, and an existing ROS graph can be assembled
from packaged components and tested one boundary at a time.

The model is most useful at the point where a user intent becomes a choice
between known capabilities. Deterministic software should still own the
details that make movement correct and safe.

## Tested setup

The local experiment used:

- Ubuntu 24.04.1 LTS on amd64
- ROS 2 Jazzy
- Gemma 4 `2.0.0+16cf81a`, revision 411
- ROS MCP Server `3.1.1`, revision 8
- turtlesim `1.0.0`, revision 10
- NetBird `0.83.2`, revision 261

Snap revisions and inference components will change over time, so record the
versions used when reproducing the test.

## Resources to get started

To reproduce the local experiment, start with the
[companion repository](https://github.com/florcabral/ros-mcp-server-demo).
It contains the launcher, MCP smoke test, constrained demo client, timing
benchmark, and the raw results used in this post.

For the inference side, install the
[Gemma 4 snap](https://snapcraft.io/gemma4) and use the
[Inference Snaps documentation](https://documentation.ubuntu.com/inference-snaps/)
to learn more about engine selection, configuration, and the
OpenAI-compatible API. On the ROS side, the
[ROS MCP Server snap](https://snapcraft.io/ros-mcp-server) and
[turtlesim snap](https://snapcraft.io/turtlesim) provide the packaged
applications used here. The
[ROS MCP Server source repository](https://github.com/robotmcp/ros-mcp-server)
documents the wider set of ROS tools available through MCP.

To extend the demo across machines, install the
[NetBird snap](https://snapcraft.io/netbird) and follow the
[NetBird documentation](https://docs.netbird.io/) to enrol the peers and
restrict access to the required ROS endpoint.
