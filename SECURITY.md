# Security policy

Bobcat Holler can arm and disarm a security system, so a security problem in it matters. Thank you for reporting one privately.

## Supported versions

Only the latest release receives fixes.

## Reporting a vulnerability

**Please do not open a public issue, discussion or pull request for a security problem.**

Report it privately instead: on this repository's **Security** tab, choose **Report a vulnerability**. Only the maintainers can see the report.

Please include:

- what the problem is, and what someone could do with it;
- the steps to reproduce it;
- the integration's version and your Home Assistant version.

**Never include your alarm code or your full keypad ID** in a report, a screenshot or a log. Together they are enough for a stranger to connect to your panel as a keypad. Read any log before you attach it.

## What is in scope

- Anything in this integration that could expose the alarm code, its encryption key or the keypad ID.
- A way to arm, disarm, bypass a zone or raise a panic alarm through this integration without the access it is meant to require.
- A way around the integration's limit on wrong codes.
- Anything that sends data beyond your local network.

## What is not

- The panel itself, its firmware and its own network communication, which this project cannot change.
- The security of your Home Assistant installation, its backups and your network. The README explains what the integration stores and what that does and does not protect against: see [Security: the code, the key and what is stored](README.md#security-the-code-the-key-and-what-is-stored).

## What to expect

This is a volunteer project. Reports are handled as time allows. Please give a reasonable amount of time for a fix before you disclose a problem publicly.
