# Public release checklist

Prepared: allowlisted application source, unit tests, dependency locks, bundled Three.js license, README, changelog, contribution/security guidance, source license, file manifest and secret-pattern scan.

Before public release:
- Validate clean Debian installation and document actual tool build steps; existing host-specific bootstrap scripts were intentionally excluded.
- Complete Python and tool dependency license inventory.
- Configure repository owner/contact and private security reporting.
- Check repository history if importing any history; this package contains no Git history.
- Rotate previously used deployment/test credentials before opening public access.
- Review README scope and choose a final repository name.

No production files or services are modified by packaging. Repository: https://github.com/allureluoli/scan-iteration-lab . This is an early source preview; fresh-machine installation remains unverified.
