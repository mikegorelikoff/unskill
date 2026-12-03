# Install unskill

Start in the directory that should own the SDK. The packaged runtime targets **macOS on Apple Silicon**. The first download requires internet access; the archive includes CPython 3.13.14. Git, a system Python installation and a package manager are optional.

## 1. Download and verify

Run this block from the project directory. Both downloads use the same immutable Git revision. The installer writes its runtime under `.skill-sdk/`.

```sh
set -eu
project_dir="$PWD"
stage=$(mktemp -d)
(
  cd "$stage"
  curl -fsSL "https://raw.githubusercontent.com/mikegorelikoff/unskill/939e99806be8e6fbd15275c763eeacac7dd7b9c5/install.sh" -o install.sh
  curl -fsSL "https://raw.githubusercontent.com/mikegorelikoff/unskill/939e99806be8e6fbd15275c763eeacac7dd7b9c5/skill-sdk-macos-arm64.zip" -o skill-sdk-macos-arm64.zip
  echo "d0f7bcce1706187b242c620c79a87ecd186a0caa506d421798153bc410c18fbe  install.sh" | shasum -a 256 -c -
  echo "d6041b56c8c23944fc434369a1088759f7b39be091cba0567d5a399d7dce1fee  skill-sdk-macos-arm64.zip" | shasum -a 256 -c -
  /bin/sh install.sh "$project_dir"
)
```

## 2. Configure the project

Run `.skill-sdk/bin/sdk init`. For each `needs_input` response, ask the user the returned question, use their answer and rerun init. Collect the project name with `--name`, the artifact directory with `--artifacts` and each allowed model name with `--model`. Use values already supplied in the conversation. The default artifact directory is `_outdir_arfiracts/`. Continue until the CLI reports `ready`.

For example, to configure a local playground in one call:

```sh
.skill-sdk/bin/sdk init --name studio --artifacts artifacts --model local
.skill-sdk/bin/sdk settings
```

Initialization creates `sdk.kdl` and adds a managed section to `AGENTS.md`. The model setting is an allowlist value; the user's agent supplies the model. Re-running initialization preserves existing project instructions.

## 3. Start a skill

If the user asked to create a skill, immediately run `.skill-sdk/bin/sdk author guide` and ask the question it returns. Show the pending document in the current chat. One explicit approval of the complete assembled brief covers the exact section versions it contains. Reuse an existing approval when its displayed text and scope match. Wait for an explicit review decision on that version and record it using the returned arguments. In the same turn follow the next instruction, ask the next unanswered question directly, or deliver the finished result.

## Upgrade an existing project

Run the download and install block in the same project, then run `.skill-sdk/bin/sdk init` to refresh its managed instructions. Keep existing project settings and documents. Use `author status` and `author show` to resume a pending document at its current revision.
