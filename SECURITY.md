# Security

pricebook.md is a format for signed prices, so a flaw in a verifier, in the specification or in
the test vectors can let someone pass off a price that is not the seller's. Reports are welcome
and taken seriously.

## Reporting a vulnerability

Report it privately through GitHub: on the repository's **Security** tab, choose **Report a
vulnerability**. Please do not open a public issue, pull request or discussion for it.

Include what you can of:

- which part is affected: the specification, an implementation (Python, JavaScript or Go), the
  `pricebook` command, the vectors or the conformance runner;
- the input that shows it, such as a price list, key set, request or receipt, and what
  happens compared with what should;
- whether another implementation behaves differently on the same input.

You will get an acknowledgement within a week. A confirmed problem is fixed in the
specification and the implementations together, with a new conformance vector so that every
implementation is held to the fix, and the advisory credits you unless you ask otherwise.

## What counts

- A price list, key set or signature that one conforming implementation accepts and another
  refuses, or that verifies when the specification says it must not.
- A receipt that recomputes for an input it should not, or two implementations that compute
  different receipts for the same input.
- Input that makes an implementation use time or memory far beyond the limits of section 3.1
  of the specification.
- A place where the specification can be read two ways with different security consequences.

Section 12 of [`SPEC.md`](SPEC.md) lists limits that are known and deliberate, such as the
trust placed in the seller's website and the buyer's own statements. Those are not
vulnerabilities, but a better design for any of them is welcome as an ordinary issue.

## Supported versions

Only the latest draft, `pricebook.md/0.2`, and the code on the `main` branch are supported.
