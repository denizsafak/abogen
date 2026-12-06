# CLAUDE.md - Project Rules & Conventions

Follow all project contracts in [AGENTS.md](AGENTS.md) as well as the strict style and git rules below.

## Code & Writing Style Rules

- **Never mention "opencode", "chatgpt", or "gemini" anywhere** in code, comments, UI text, docs, tests, or commit messages.
- **Never use em dashes (Unicode U+2014) in user-facing text, UI copy, documentation, comments, or commit messages.** Use ASCII `-`, `:`, or `,` instead. Book-parsing, text-extraction, and TTS text-normalization logic that processes punctuation inside user books is exempt.

## Git & Commit Policy

- **Never commit automatically.** Always ask the user for explicit confirmation before running `git commit`.
- **Always inspect the full `git diff` and `git status` before writing a commit message.** When the user instructs you to commit, determine the commit message from the actual repository diff being committed (staged and unstaged changes), never solely from the latest task or conversation turn.
