# Data handling

The tools are designed for a one-way transfer from a source Markdown vault into an isolated Folio workspace.

- The exporter reads only exact paths in the reviewed manifest.
- Plan and report files can contain absolute machine paths, workspace IRIs, stable note identifiers, file sizes, timestamps, and hashes.
- Export bundles contain note bodies. Store bundles outside synchronized or shared folders and remove them when no longer needed.
- Folio writes are sent to the selected local MCP endpoint. Confirm the selected workspace before execution.
- No script writes Folio changes back to the source vault.
- Do not commit note bodies, local configuration, private path manifests, plans, reports, or bearer tokens.
- Keep authentication tokens in environment variables. Never save them in command history, repository files, or workspace files.

This project does not define the access policy for a particular vault. Follow the vault owner's rules and obtain review for the exact manifest before reading or exporting notes.
