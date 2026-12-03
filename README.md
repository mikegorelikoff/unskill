# unskill

**Build agent skills that can pause for a decision, survive an interrupted chat, and finish on the version they started with.**

[![Platform](https://img.shields.io/badge/platform-macOS_arm64-24292f)](INSTALL.md) [![Python](https://img.shields.io/badge/bundled_Python-3.13.14-3776ab)](INSTALL.md) [![License](https://img.shields.io/badge/license-Apache--2.0-7057ff)](LICENSE)

Give your agent a task such as drafting a client brief. A skill defines which facts to collect, who reviews the draft and what the finished Markdown should contain. The agent writes the content. The SDK keeps the run ID, validates each step and hands the exact submitted revision to its reviewer.

## Install from your agent

Open an empty project on a Mac with Apple Silicon and paste this prompt:

> Install unskill in the current project using https://github.com/mikegorelikoff/unskill/blob/main/INSTALL.md. Verify the downloads, ask me for the missing settings one at a time, then help me start my first skill.

Prefer the terminal? Follow the [pinned installation instructions](INSTALL.md). The runtime is bundled with the installer.

## Try a complete workflow

From an initialized project named `studio`, scaffold a skill, build its portable pack, and install it. This example uses an agent as the reviewer so you can try the entire workflow locally.

```sh
SDK=.skill-sdk/bin/sdk
"$SDK" create brief --recipient agent
"$SDK" build skills/studio-brief --output dist
./dist/install.sh .
"$SDK" activate --skill studio-brief --task "Draft a launch brief" --set audience clients
```

Copy the returned `run_id` into `RUN`. The sample template adds the required heading. The review command accepts revision 1 of the submitted draft.

```sh
RUN='paste-the-run-id-here'
printf '%s\n' '{"body":"The pilot opens on Monday. Reply to reserve a place."}' > draft.json
"$SDK" submit "$RUN" draft --data draft.json
"$SDK" resume "$RUN"
"$SDK" review "$RUN" draft 1 accept
"$SDK" final "$RUN"
```

The final command writes the accepted Markdown to stdout. Use `--output brief.md` to save it. After an interruption, `resume` returns the pending question or revision, including when a newer skill version has since been installed.

## Shape the skill

| File | What you control |
| --- | --- |
| `sdk.kdl` | Project name, artifact directory and allowed models |
| `skills/<name>/SKILL.md` | When an agent should activate the skill and how to operate it |
| `config.kdl` inside the skill | Required inputs, menus, step order, reviewers, validation hooks and output constraints |
| `customization.kdl` | Default choices and preferences; explicit run inputs take precedence |
| `steps/` and `templates/` | Step instructions and Markdown with placeholders such as `{{audience}}` |
| `scripts/<name>.py` | The packaged skill’s CLI entry point |

For guided authoring, run `.skill-sdk/bin/sdk author guide`. Work from the brief through UX, architecture and selected stories to the full skill source and step contracts. Each approved artifact pins its source revisions. Use `build` to produce an installer and archive that another project can use offline after download.

## Human approval

A step with `recipient="human"` waits until a trusted MCP host presents the exact revision and records the user’s response. The basic installation supports agent review out of the box. Deploying human review requires a protected host and an MCP client with form elicitation. [Review host setup](REVIEW-HOST.md)

## License

The unskill SDK is distributed under the [Apache License 2.0](LICENSE). Bundled CPython and third-party components retain their own licenses, including the notices under `python/lib/python3.13/` in the archive.
