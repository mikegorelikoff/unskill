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
  curl -fsSL "https://raw.githubusercontent.com/mikegorelikoff/unskill/a578e310810a893c244ca15b80ee284b57d74a06/install.sh" -o install.sh
  curl -fsSL "https://raw.githubusercontent.com/mikegorelikoff/unskill/a578e310810a893c244ca15b80ee284b57d74a06/skill-sdk-macos-arm64.zip" -o skill-sdk-macos-arm64.zip
  echo "ae0e4a6672f4f16189299dbe6146282eb4e6f2fd96d5f7ddc41e951e34b17181  install.sh" | shasum -a 256 -c -
  echo "81fd3a83ebbc1ce12581e7f912735506dcda97464070f396ab62b957457d5cb4  skill-sdk-macos-arm64.zip" | shasum -a 256 -c -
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

Offer to start the first brief. If the user agrees, run `.skill-sdk/bin/sdk author guide` and ask the question it returns. For a self-contained practice workflow with agent review, follow the README walkthrough. Human review requires a separately provisioned trusted host.
