# Optional isolated review host

Ordinary projects record explicit decisions in the current chat. The agent reports the reply and the project stores it alongside the revision. The following deployment is for teams that explicitly require independently authenticated decisions.

The chat client launches the installed `.skill-sdk/bin/review-host` over MCP stdio. The SDK CLI uses a separate Unix socket to submit ordinary run operations and read receipts. Only the interactive MCP connection can record a human decision.

1. Install the SDK in a trusted location outside the agent's write permissions. Protect the client configuration and executable as well. Choose a private state directory (mode 0700, inaccessible to the agent) and a host-managed socket directory. The agent needs permission to connect to the socket, while creation and replacement of the socket must be reserved for the host. A shared unrestricted user account does not provide this separation.
2. As the machine administrator, configure `/etc/skill-sdk/review-host.json` with the absolute socket path, for example `{"socket":"/absolute/host-ipc/review.sock"}`. The policy file and its parent directory must be root-owned and writable only by the owner.
3. Register a stdio MCP server in your trusted chat client. Set the command to the absolute path of the installed review-host. Pass `--store /absolute/private/reviews --socket /absolute/host-ipc/review.sock`. Start the client with MCP form elicitation enabled.
4. Set `SKILL_SDK_RUN_SOCKET` in the project CLI environment to the same absolute socket path before activating a human-reviewed run.
5. On a pending review, invoke the tool and arguments returned by the CLI. Inspect the displayed text before accepting. A revision request returns work to its producer. Use `resume` to retrieve the current state.

Production acceptance should verify the actual client, operating-system isolation and the Markdown delivered to the chat. Programmatic protocol tests cover a different part of the system.
