# assets/

Holds the KTANE Bomb Defusal Manual PDF consumed by the Expert agent.

- `manual.pdf` — the official "Keep Talking and Nobody Explodes" Bomb Defusal
  Manual (vanilla, v1). **Source:** user-provided (see below). The file is NOT
  committed: it is a large binary and is gitignored (`.gitignore` →
  `assets/manual.pdf`). The example config (`config.example.toml`) references
  the path; drop the PDF here to use it.

**Provenance:** obtained by the user from the official Steel Crate Games
distribution. Verify the magic bytes are `%PDF-` (`file assets/manual.pdf`)
after placing it.

**License:** the manual is © Steel Crate Games. It is distributed free for use
with the game. Do not redistribute commercially or re-host the file; obtain it
from the official source.
