# Security policy

Development preview only. Run on localhost. No authentication is implemented yet.

Never put secrets, private logs, employer data, production host details or runtime credentials in Git. Report suspected security issues privately to the repository owner via GitHub rather than posting sensitive details publicly.

Future release gates: scoped credentials, authentication and authorization, isolated workers, human-approved production changes, secret scanning, dependency review, audit logs, recovery tests, and documented data retention. No self-hosted runner on a production host.

Local task control uses a persistent SQLite database with unauthenticated operator labels. Browser writes require same-origin checks and a custom header; these do not authenticate local users. Keep loopback-only, protect and back up the runtime database, and never enter secrets in task descriptions. No task execution is available.

Repository automation (added in a pull request; untested until its first runs): Dependabot proposes weekly updates for pip, GitHub Actions and Docker, and CodeQL scans Python and JavaScript on pull requests, pushes to main and weekly. CodeQL is free for public repositories; a private repository needs a GitHub license for code scanning. Secret scanning, push protection and branch protection are GitHub repository settings, not files, and must be enabled there.
