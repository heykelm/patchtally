# What leaves your machine?

Scan and verification inspect added Git lines, including staged changes, and read untracked text files visible to Git. No model is called. Rules look for private key headers and recognizable Stripe, GitHub, AWS and OpenAI credentials. A content finding reports the path, line number and rule. Binary files, ignored untracked files, unchanged lines and unfamiliar credential formats may escape detection. Use a dedicated secret scanner for wider coverage.

The built-in environment-file check exempts .env.example and .env.sample from name checks. Their contents are still scanned. Existing scope policies, including the scanner's broad .env* rule, can independently forbid those paths. MCP comparisons against an explicit non-HEAD base retain the existing untracked-file warning behavior.

Local verification, including MCP verification, can run project scripts with your permissions. Diagnostic tails may contain private information outside the recognized patterns. Inspect the output before sharing it.

The CLI and full MCP responses can include local paths, branch names, check IDs and sensitive filenames. Review output before sharing it or uploading CI artifacts. Treat repository names and file paths as untrusted text. Inspect suggested commands before running them from the repository root in a POSIX shell.

MCP runs over standard input and output. The client can select repositories accessible to the server process, request full output and relay results to a model provider. Compact mode reduces disclosure by default. It does not enforce access control. Use a trusted client and limit its filesystem permissions. Your provider may charge for its own services.

Strict verification uses Docker. Building an image may download software. Review the image, tests and task before running them. Keep reports, claims, imported logs and ledgers in a private location and inspect them before sharing.
