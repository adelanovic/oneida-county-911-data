# Reporting a security issue

Use [GitHub private vulnerability reporting](https://github.com/adelanovic/oneida-county-911-data/security/advisories/new) to contact the maintainer. Please keep sensitive details out of public issues and pull requests.

Include the affected page or workflow, the date, what you expected and what you observed. A sanitized example is helpful. Omit credentials, private reports, incident addresses and other identifying information.

The current public site and the default branch are supported. For an older offline copy, check the [current release](https://github.com/adelanovic/oneida-county-911-data/releases/tag/offline) before reporting a problem.

## Maintaining the project

Treat downloaded files as untrusted. Use disposable fixtures for pull requests. Never include archive keys, original emailed reports or unredacted extraction files in logs, commits or build artifacts. Keep the scheduled workflows and their dependencies under review.

For an incident affecting publication, pause the affected workflow, verify the last known good deployment and identify which records or permissions were affected. Preserve the encrypted archive and manifest. Validate a restore before replacing any key or resuming unattended publication.
