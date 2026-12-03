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
  curl -fsSL "https://raw.githubusercontent.com/mikegorelikoff/unskill/a128d385e42300569bf027f4837142dc409163cb/install.sh" -o install.sh
  curl -fsSL "https://raw.githubusercontent.com/mikegorelikoff/unskill/a128d385e42300569bf027f4837142dc409163cb/skill-sdk-macos-arm64.zip" -o skill-sdk-macos-arm64.zip
  echo "9f4e25bac4d0c4b62fcbaa3f49d7c7dc6d44bd27509d6c4d37e784a6d0cbf6c2  install.sh" | shasum -a 256 -c -
  echo "4b789afead46972440dcdbbbe7d544ceba96bded53f46bb3dd5416e785364484  skill-sdk-macos-arm64.zip" | shasum -a 256 -c -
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

If the user asked to create a skill, immediately run `.skill-sdk/bin/sdk author guide` and ask the question it returns. Show each pending version in the current chat. Wait for an explicit review decision on that version and record it using the returned arguments. In the same turn follow the next instruction, ask the next unanswered question directly, or deliver the finished result.

## Upgrade an existing project

Run the download and install block in the same project, then run `.skill-sdk/bin/sdk init` to refresh its managed instructions. Keep existing project settings and documents. Use `author status` and `author show` to resume a pending document at its current revision.
