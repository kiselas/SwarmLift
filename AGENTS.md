# SwarmLift setup

When the user asks you to connect a device and set up its mail master, follow
[relay/MASTER.md](relay/MASTER.md). Use the client from the user's own relay,
the existing non-owner profile and the trusted project directory. Register MCP
and open the interactive harness with the supplied prompt. Verify its seat and
connection before declaring it ready. Preserve the user's device policies.
Do not start a second poller or grant permissions to a worker.

Mail-only setup, repository development and tests do not require a live master.
Keep credentials, chat history and runtime data outside the repository.
