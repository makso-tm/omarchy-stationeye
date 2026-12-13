# Changelog fragments

Releases are weekly. A pull request does not change the version or `CHANGELOG.md`;
if it changes something users notice, it adds one file here instead:

```
changelog.d/<issue>-<short-description>.md
```

with one or more [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) sections and
bullets that end with the issue number from the file name (other issues may be listed with it,
as `(#27, #28)`):

```markdown
### Fixed
- A recording whose download ends early is not played (#28).
```

A long bullet may wrap onto lines indented by two spaces; the issue number then ends its
last line. Nested bullets are not allowed: write each item as its own `-` bullet.

Sections: `### Added`, `### Changed`, `### Fixed`, `### Removed`, `### Security`, and
`### Breaking` for an incompatible change (explain what users must do).

The release pull request picks the version from the fragments (Breaking: major, before
1.0.0 minor; Added or Changed: minor; otherwise patch), merges them into `CHANGELOG.md`
and deletes them. Documentation, test and CI changes need no fragment.

Urgent fixes (security, a broken plugin) go out at once as a hotfix that bumps the
patch version and writes `CHANGELOG.md` directly.
