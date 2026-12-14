# Governance

Eyecursor Sonar uses a **single-maintainer (benevolent dictator) model**.

## Roles

- **Maintainer** ([@hyle4](https://github.com/hyle4)): owns the repository,
  reviews and merges changes, cuts releases, handles security reports and acts
  as Community Moderator under the [Code of Conduct](CODE_OF_CONDUCT.md).
- **Contributors**: anyone who opens an issue, discussion or pull request.
  Contributions are accepted under GPL-3.0-or-later with a DCO sign-off, as
  described in [CONTRIBUTING.md](CONTRIBUTING.md).

## How decisions are made

- Most decisions happen in the open on issues, discussions and pull requests.
  The maintainer decides after considering the discussion, and explains the
  reasoning when declining a proposal.
- Changes to the project's core guarantees need an explicit, documented
  decision and a CHANGELOG entry. These guarantees are:
  reading never moves the pointer; a deliberate key or switch release confirms
  exactly one action; camera frames never leave memory.
- Security fixes may be developed privately and disclosed under the
  [security policy](SECURITY.md).
- Releases follow [Semantic Versioning](https://semver.org/) as described in
  [CONTRIBUTING.md](CONTRIBUTING.md).

## Becoming a maintainer

Sustained, high-quality contributions (code, review, accessibility testing or
documentation) over several months can lead to an invitation to become a
maintainer. The current maintainer makes the invitation and grants access
accordingly. Maintainers are expected to follow the Code of Conduct, the
privacy and accessibility expectations in CONTRIBUTING.md, and to use two-factor
authentication.

## Stepping down and succession

A maintainer may step down at any time by announcing it in a discussion. If the
sole maintainer is unresponsive for six months, or announces the project is
unmaintained, the community may fork the project under its license; the
maintainer will, where possible, hand over the repository to a trusted
successor and mark it clearly in the README.

## Changing this document

The maintainer may amend this document through a normal pull request after
allowing at least seven days for comment.
