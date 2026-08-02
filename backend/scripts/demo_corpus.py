"""The demo corpus: four departments, each with one chapter-structured document.

Markdown on purpose. ATX headings give the section builder exact char offsets
with zero heuristics, so a demo of the *hierarchy* can't be undermined by flaky
PDF heading detection — which is a separate concern with its own fallback path.

Each document is written to exercise the thing the hierarchy is for:

  * three real levels of nesting (chapter > section > subsection);
  * sibling subsections that read similarly ("Eligibility", "How to claim")
    across different chapters, so a flat chunk is genuinely ambiguous and the
    breadcrumb is what disambiguates it;
  * near-identical wording *across departments* (HR and Finance both talk about
    "approval", Engineering and Legal both about "retention"), so scoping a query
    to one collection has an observable effect.
"""
from __future__ import annotations

HR = """# Employee Handbook

This handbook is the single source of truth for people policy. Where a local
employment agreement conflicts with this document, the agreement takes
precedence and People Operations must be notified.

## Leave and Time Off

All leave is requested through the people portal. Requests are approved by your
direct manager. Unused entitlement does not carry into the next calendar year
unless stated otherwise below.

### Annual Leave

Full-time employees accrue 25 days of annual leave per calendar year, accruing
monthly from the start date. Up to 5 unused days may be carried into the
following year and must be taken before 31 March.

Eligibility: all permanent employees from their first day. Contractors are not
eligible for company annual leave.

### Parental Leave

Eligible employees may take up to 12 weeks of paid parental leave within the
first 12 months following birth or adoption. Leave may be taken in a single
block or split into a maximum of three blocks.

Eligibility: employees with at least 6 months of continuous service. Notice of
at least 30 days is required where practical.

### Sick Leave

Sick leave is uncapped and does not require a medical certificate for absences
of 3 consecutive days or fewer. Longer absences require a certificate submitted
to People Operations.

## Working Arrangements

### Remote Work

Employees may work remotely up to 3 days per week by default. Fully remote
arrangements require director approval and a review after 6 months.

### Working Hours

Core hours are 10:00 to 16:00 in the employee's local time zone. Outside core
hours, scheduling is at the team's discretion.

## Performance and Progression

Performance is reviewed twice yearly, in April and October. A review consists of
a self-assessment, manager assessment, and a calibration round across the
department. Promotion decisions are made only in the April cycle.
"""

FINANCE = """# Expense and Procurement Policy

This policy governs how company money is spent and reimbursed. It applies to all
employees and contractors. Spending outside this policy is not reimbursable.

## Expense Claims

Claims are submitted through the finance portal within 60 days of the expense
being incurred. Claims older than 60 days require a written exception from the
Finance Director.

### Travel

Economy class is the standard for all flights under 6 hours. Business class
requires prior approval from a director and is available only for flights over
6 hours or overnight travel.

Eligibility: any employee travelling on company business. Personal travel
attached to a business trip is not reimbursable.

### Accommodation and Meals

Accommodation is reimbursed up to 180 EUR per night in tier-one cities and 120
EUR elsewhere. Meals are reimbursed up to 60 EUR per day against receipts.

### How to Claim

Attach an itemised receipt to every line. Card statements are not receipts.
Claims under 25 EUR do not require a receipt but must state the purpose.

## Procurement

### Approval Thresholds

Purchases under 1,000 EUR require manager approval. Purchases between 1,000 and
10,000 EUR require director approval. Anything above 10,000 EUR requires
approval from the Finance Director and a documented competitive quote.

### Vendor Onboarding

New vendors must complete a due-diligence questionnaire and provide evidence of
insurance before the first invoice is paid. Onboarding takes approximately 10
working days.

## Budgets

Departmental budgets are set annually in November for the following calendar
year. Mid-year reallocation between cost centres requires Finance Director
approval and does not increase the total departmental budget.
"""

ENGINEERING = """# Service Operations Runbook

This runbook covers how production services are operated, monitored, and
recovered. It is the on-call engineer's primary reference during an incident.

## Incident Response

An incident is any unplanned interruption or degradation of a production
service. Incidents are declared in the incident channel and always have a named
incident commander.

### Severity Levels

SEV1 is a total outage of a customer-facing service or any confirmed data loss.
SEV2 is significant degradation with a workaround available. SEV3 is a minor
defect with no customer impact.

SEV1 and SEV2 page the on-call engineer immediately. SEV3 is triaged during
business hours.

### On-Call Rotation

On-call runs weekly, handing over on Wednesday at 10:00. The primary on-call
must acknowledge a page within 5 minutes; unacknowledged pages escalate to the
secondary after 10 minutes.

### Postmortems

Every SEV1 and SEV2 requires a written postmortem within 5 working days.
Postmortems are blameless and must list contributing factors and concrete action
items with owners.

## Deployment

### Release Process

Changes reach production through the standard pipeline only. Every change
requires one approving review and a green build. Deployments are frozen from
Friday 16:00 until Monday 10:00.

### Rollback

Any engineer may roll back a deployment without approval. Rollback is always the
first response to a suspected bad release; diagnosis happens after service is
restored.

## Data and Observability

### Log Retention

Application logs are retained for 30 days in hot storage and 12 months in cold
storage. Audit logs are retained for 7 years and cannot be deleted by
application code.

### Alerting

Every alert must be actionable and link to a runbook section. Alerts that fire
without a clear action are removed at the next on-call review.
"""

LEGAL = """# Data Protection Policy

This policy sets out how the company processes personal data and how data
subjects exercise their rights. It applies to all processing carried out by the
company as controller or processor.

## Lawful Basis and Purpose

Personal data is processed only where a lawful basis exists and only for the
purpose stated at collection. Processing for a new, incompatible purpose
requires a fresh assessment.

### Consent

Where consent is the basis, it must be freely given, specific, and withdrawable
at any time by the same means it was given. Withdrawal does not affect
processing carried out before withdrawal.

### Legitimate Interests

Where legitimate interests are relied upon, a balancing assessment must be
documented before processing begins and reviewed annually.

## Data Subject Rights

### Access Requests

A data subject may request a copy of their personal data. Requests are fulfilled
within 30 calendar days and may be extended once by a further 60 days for
complex requests, with notice to the subject.

Eligibility: any identified data subject. Identity must be verified before data
is released.

### Erasure

A data subject may request erasure where the data is no longer necessary or
consent has been withdrawn. Erasure does not apply where retention is required
by law.

## Retention and Deletion

### Retention Periods

Customer records are retained for the life of the contract plus 6 years.
Recruitment records for unsuccessful candidates are retained for 12 months.
Financial records are retained for 10 years.

### Breach Notification

A personal data breach is reported to the supervisory authority within 72 hours
of becoming aware, unless it is unlikely to result in a risk to data subjects.
Affected data subjects are notified without undue delay where the risk is high.
"""

# (collection name, filename, body)
DEMO_DOCUMENTS: list[tuple[str, str, str]] = [
    ("HR", "Employee-Handbook.md", HR),
    ("Finance", "Expense-and-Procurement-Policy.md", FINANCE),
    ("Engineering", "Service-Operations-Runbook.md", ENGINEERING),
    ("Legal", "Data-Protection-Policy.md", LEGAL),
]

# Questions that exercise the hierarchy, printed after seeding as a demo script.
DEMO_QUESTIONS: list[str] = [
    "How much parental leave do I get, and am I eligible?",
    "What approval do I need to spend 5,000 EUR?",
    "How long do we keep logs?",  # Engineering retention vs Legal retention
    "Who has to approve business class travel?",
    "What counts as a SEV1?",
]
