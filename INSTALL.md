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
  curl -fsSL "https://raw.githubusercontent.com/mikegorelikoff/unskill/095f9146937de854101576eeeab61ccf1f3cbda0/install.sh" -o install.sh
  curl -fsSL "https://raw.githubusercontent.com/mikegorelikoff/unskill/095f9146937de854101576eeeab61ccf1f3cbda0/skill-sdk-macos-arm64.zip" -o skill-sdk-macos-arm64.zip
  echo "3195c6d38f39c9bd5f3934711925af33cbc0394626d48f8acf5928ac912bba2e  install.sh" | shasum -a 256 -c -
  echo "167247b50c0491b67dff99f184cb17af9565a0ee25028b015b5be2e316516254  skill-sdk-macos-arm64.zip" | shasum -a 256 -c -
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

In version 0.2.0 new skills ship an executable POSIX Shell entry under `scripts/<skill-name>.sh`. When upgrading an existing authored skill, update its SKILL.md to call that local entry for activation and subsequent operations, increment its package version, and rebuild and reinstall it. For older packages with a custom Python entry, the new installer supplies a local shell wrapper. Published versions keep their original instructions.

Version 0.2.1 requires a reviewed author handoff before packaging. In an existing
project, run `author status <skill>` and continue at `next_stage`. Bring existing
drafts and chat decisions into the matching documents. Reuse an approval only
when its text and scope match. After the author source, record the personalization
review. After the map, use `author guide decomposition` to connect selected
stories to ordered steps and template values. The build compares those decisions
with the actual configuration and files. Earlier published skill packages keep
their version until you rebuild and reinstall a new package.

### Export an existing workflow with 0.2.2

Keep the approved long-form source in the artifact directory. Put the executable
instructions for each step in English in its own `steps/<step-id>.md`. Preserve
localized questions, output templates, and examples in their intended languages.

From the author project, render the compact router and standalone script to
temporary files, inspect them, then replace the corresponding package files.
For example, with `source_dir=skills/studio-post`:

```sh
staging=$(mktemp -d)
.skill-sdk/bin/sdk entry "$source_dir" --description "Prepare a post for the selected audience." > "$staging/SKILL.md"
.skill-sdk/bin/sdk launcher "$source_dir" > "$staging/studio-post.sh"
```

Keep the executable bit on the shell script. Remove the obsolete Python CLI
wrapper, update the skill version and run `check`, `author handoff`, and `build`.
The exported shell script contains its workflow implementation. The macOS
installer supplies a private Python interpreter in the skill directory.
A copied installed skill includes that interpreter and its pinned dependencies.
