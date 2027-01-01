# Security Policy

## Supported Versions

Security fixes are applied to the latest release on the `main` branch.

| Version | Supported |
| ------- | --------- |
| `main` | Yes |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues.

Instead, email **security@clearspanengineering.com** with:

- A description of the vulnerability and affected component (`footprint` collector, site server, `deploy/k8s`, or `terraform`)
- Steps to reproduce or a proof-of-concept
- Suggested remediation

We aim to acknowledge reports within 48 hours and provide a fix timeline within 5 business days.

## Deployment Security Guidance

Field Guide renders an org-wide map of your GCP estate. Always deploy it behind authentication and least-privilege IAM:

1. **Authentication**: Keep the `oauth2-proxy` sidecar enabled (configured with your organization's `--email-domain` and optional `--google-group` restriction) and keep `footprint serve` bound exclusively to `127.0.0.1`.
2. **Redaction**: Field Guide redacts Secret Manager secret names, custom service-account emails, and personal owner labels before writing `latest.json`, and strips Cloud Function `environmentVariables` during `--save-raw` exports. Keep `fixtures/` and `out/` out of version control.
3. **Least-Privilege IAM**: Use separate GCP Service Accounts for the collector CronJob (read-only org inventory + bucket writer) and the site pod (bucket reader only), bound via GKE Workload Identity.
4. **Network Isolation**: Serve over an internal Istio Gateway with TLS and restrict pod-to-pod traffic via NetworkPolicy/AuthorizationPolicy.
