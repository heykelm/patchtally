# What leaves your machine?

Scan uses Git and local filesystem metadata. It calls no model. Sensitive file detection matches changed path names, including untracked files visible to Git. Ignored untracked files and unchanged secrets can escape detection. Use a dedicated secret scanner for file contents.

The CLI and full MCP responses can include local paths, branch names, check IDs and sensitive filenames. Review output before sharing it or uploading CI artifacts. Treat repository names and file paths as untrusted text. Inspect suggested commands before running them from the repository root in a POSIX shell.

MCP runs over standard input and output. The client can select repositories accessible to the server process, request full output and relay results to a model provider. Compact mode reduces disclosure by default. It does not enforce access control. Use a trusted client and limit its filesystem permissions. Your provider may charge for its own services.

Strict verification uses Docker. Building an image may download software. Review the image, tests and task before running them. Keep reports, claims, imported logs and ledgers in a private location and inspect them before sharing.
