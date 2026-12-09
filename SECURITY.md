# Security

Do not put provider API keys, account tokens, unreleased client footage, private
reference images, or unredacted command output in issues, commits, or examples.

For a suspected vulnerability, use the repository's private security advisory
reporting when available. If unavailable, open a minimal issue requesting a
private reporting channel without exploit details or sensitive data.

This package reads no credentials and makes no network calls in its core
commands. It runs local `ffmpeg`, `ffprobe` and optional RIFE executables with
argument lists (never through a shell); point `LEGENDS_SEEDANCE_RIFE_BIN` only
at a binary you trust. Treat downloaded clips as untrusted input to FFmpeg and
keep FFmpeg patched.

Only the latest release receives fixes. There is no guaranteed response time.
