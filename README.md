# unskill

**Turn a task you repeat into a skill your agent can run, review, and pick up again.**

[![Platform](https://img.shields.io/badge/macOS-Apple_Silicon-24292f)](INSTALL.md) [![Runtime](https://img.shields.io/badge/Python-included-3776ab)](INSTALL.md) [![License](https://img.shields.io/badge/license-Apache--2.0-7057ff)](LICENSE)

Suppose you send a client update after every project meeting. You want the same three things each time: what changed, who owns the next step, and what the client needs to decide. With unskill, you teach your agent that format once. The next time you bring meeting notes, it knows what to ask, what to draft, and where to pause for review.

## Start in a fresh project

Open an empty project in your agent on a Mac with Apple Silicon. Paste this into the chat:

```text
Install unskill in this project using the guide below. Verify the downloads,
then ask me one setup question at a time. When we're ready, ask me what
I'd like my first skill to do.

https://github.com/mikegorelikoff/unskill/blob/main/INSTALL.md
```

## Try it with meeting notes

```text
Help me build a skill for my weekly client update. It should take meeting
notes and draft three short sections: progress, next steps with owners,
and decisions for the client. If the notes don't name an owner, ask me.

Use fictional notes for the first run. Let me see the draft and try a
revision before we finish.
```

## Make it yours

| What you can do | A prompt to try |
| --- | --- |
| Personalize the result | “Ask who the update is for. Offer clients and teammates as choices, and let me decide whether to save my answer for next time.” |
| Resume an interrupted run | “Open my unfinished client update. Show me the exact draft I was reviewing and the question I still need to answer.” |
| Share a skill | “Package my client-update skill for a teammate. Give me the installer and a prompt they can paste into a fresh project.” |

Each run keeps the skill version it started with. You can revise a skill for next week while finishing this week's draft. When a skill asks for approval, read the draft and reply in the same chat. Your agent records the reply against that exact version. Ask for changes and it will show you the revised text before continuing.

## License

The SDK uses the [Apache License 2.0](LICENSE). Bundled Python and third-party components retain their own licenses.
