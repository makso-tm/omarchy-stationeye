### Fixed
- After the panel and a running daemon turn out to speak different protocol versions, the panel keeps asking for a restart until a compatible daemon starts, and no longer sends it settings or commands. The setup form no longer hides the restart action, and the prompt stays while a restarted daemon has not answered yet (#33).
- IPC commands that need the daemon report `outdated: restart needed` or `not sent` instead of `ok` when the command was not sent (#33).
