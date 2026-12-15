# Security policy

Security fixes target the latest published release. Until the first release,
the default branch is under development. Older snapshots receive no backports.

Use **Security → Report a vulnerability** on the official repository to report
a potential vulnerability privately. Include the release, platform, impact and
a minimal reproduction with synthetic input. Never send live credentials,
trading data, model conversations, strategy source or unfiltered logs.
If the private form is missing, ask the maintainer to enable private reporting
without describing the issue in public. Coordinate disclosure privately.

Run StratScorer only on a trusted host or protected private network. Keep the
web port and Redis off the public internet. Treat strategy files as executable
code. Keep provider keys, webhooks, local settings, data and backups outside
the repository. Revoke exposed credentials immediately.

Before publication maintainers must enable and test private reporting and
review the [source checks](.github/workflows/check.yml). A green run cannot
rule out unknown vulnerabilities.
