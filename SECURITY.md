# Security & Privacy Policy

`synq-mcp` is designed to run **locally** on an operator's own machine or VPC over `stdio` so raw member identities never leave your environment.

## Built-In Privacy Controls
- **Default-on PII pseudonymisation:** `member_id` is mapped to a salted SHA-256 session token (`M_<10hex>`), and common PII fields (`name`, `full_name`, `email`, `phone`, etc.) are stripped in memory before any MCP tool response is serialized.
- **Pre-strip duplicate detection:** Duplicate accounts are detected strictly in memory before PII stripping and reported as pseudonymised token pairs only.
- **Read-only SQLite access:** SQLite sources are opened in read-only URI mode (`mode=ro`).
- **Optional local-only lookup export:** `write_local_lookup_path` writes token-to-raw-ID mappings solely to local disk and never transmits them over MCP.

## Reporting a Vulnerability
Please email **hello@app-synq.com** with reproduction details rather than opening a public issue for security or privacy-boundary bugs.
