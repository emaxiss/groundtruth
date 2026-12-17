export type Source = string | { doc: string; quote: string };

// Where each pinned fact comes from: document slug, then a phrase that picks
// out one fact, then the passages it was compiled from. A plain string is
// quoted from the document the fact is filed under.
//
// Keep each quote to one claim and list them in the order the fact makes them,
// so two figures swapped in the fact are caught. Quote the "no" or "not" of a
// negative claim.
export const FACT_SOURCES: Record<string, Record<string, Source[]>> = {
  'plans-and-pricing': {
    'Free:': [
      'Free: $0',
      '3 boards per workspace',
      '5 users per workspace',
      '2 GB total storage',
      { doc: 'api-and-webhooks', quote: 'The Free plan has no API access' },
      'No SSO, no SLA',
    ],
    'Pro:': [
      'Pro: $12 per user per month',
      'Billed monthly at $12/user/month',
      'annually at $120/user/year',
      'equivalent to $10/user/month',
      'a 17% discount',
      'Unlimited boards',
      '50 GB storage',
      { doc: 'api-and-webhooks', quote: 'The REST API is available on Pro and Team only' },
    ],
    'Team:': [
      'Team: $29 per user per month',
      'Billed monthly at $29/user/month',
      'annually at $290/user/year',
      'Everything in Pro',
      { doc: 'boards-and-tasks', quote: 'Pro and Team allow unlimited boards' },
      'SAML SSO and SCIM provisioning',
      '500 GB storage',
      '99.9% uptime SLA',
      'Audit log export',
      'Team requires 3 seats',
    ],
    'free trial': [
      'Pro offers a 14-day free trial, once per workspace, no card required',
      'There is no free trial of Team',
    ],
    'Upgrades take effect': [
      'Upgrades take effect immediately and are charged prorated',
      'Downgrades take effect at the end of the current billing period',
    ],
    'Nonprofit/education': [
      'Nonprofit and education discounts of 30%',
      'by contacting support with documentation',
      'are not stackable with annual pricing',
    ],
  },
  'refund-policy': {
    'Annual plans:': [
      'Annual subscriptions are eligible for a full refund within 14 calendar days of the initial charge',
      'inclusive: a request submitted on day 14 qualifies',
      'a request on day 15 does not',
      'After 14 days, annual plans are not refundable',
      {
        doc: 'billing-and-invoices',
        quote: 'Subscriptions renew automatically on the anniversary of the original charge',
      },
    ],
    'Monthly plans:': [
      'Monthly subscriptions are refundable only within 48 hours of the charge',
      'inclusive: a request at exactly 48 hours qualifies',
      'a request at 49 hours does not',
      'After 48 hours, monthly charges are not refunded, including partial-month refunds',
    ],
    'Downgrades and seat reductions': [
      'Downgrades are never refunded as cash',
      'Any prorated difference is issued as account credit',
      'Removing seats mid-period generates prorated account credit, not a refund',
    ],
    'Duplicate charges': [
      'Duplicate charges and charges caused by a TaskLoop billing error are refunded in full regardless of the windows above',
      'These require verification by the billing team',
      'typically processed within 5 business days',
    ],
    'Approved refunds': [
      'Approved refunds are returned to the original payment method within 5-10 business days',
      'TaskLoop does not refund to a different payment method, issue cash equivalents',
    ],
    'outside these terms': [
      'Requests outside these terms are declined',
      'Agents must route disputed cases to the billing team rather than promising an outcome',
      'Support agents cannot grant exceptions',
    ],
  },
  'sla-and-uptime': {
    'monthly uptime SLA': [
      '99.9% monthly uptime SLA on the Team plan only',
      'allows approximately 43 minutes of downtime',
      'Free and Pro plans have no SLA and no service credits',
    ],
    'Team service credits': [
      '99.0% to 99.9%: 10% credit',
      '95.0% to 98.99%: 25% credit',
      'Below 95.0%: 50% credit',
      "Total credits in any month cannot exceed 50% of that month's fees",
      'Credits are not automatic',
      'A claim must be submitted within 30 days of the end of the affected month',
      'Credits are applied to future invoices only and are never paid out as cash',
    ],
    'Support targets': [
      'Free: in-app chat, best effort, typically 2 business days',
      'Pro: 1 business day',
      'Team: 4 business hours',
      '1 hour for critical',
    ],
  },
  'api-and-webhooks': {
    'Rate limit': [
      'The REST API is available on Pro and Team only',
      'rate limited to 100 requests per minute per workspace',
      'returns HTTP 429 with a `Retry-After` header',
      'it is not raised on request',
    ],
    'active API tokens': [
      'A workspace can hold up to 10 active tokens',
      'Tokens are shown once at creation',
      'up to 5 endpoints',
      'signed with an HMAC-SHA256 signature',
      'retry with exponential backoff 5 times',
      'over roughly 1 hour',
      'failing continuously for 24 hours is automatically disabled',
    ],
  },
  'boards-and-tasks': {
    'Attachments:': ['25 MB per file on Free', '100 MB per file on Pro and Team'],
    'Activity history': ['30 days on Free', '1 year on Pro', '3 years on Team'],
    'Archived boards': [
      {
        doc: 'troubleshooting-common-errors',
        quote: 'Archived boards do not count toward the limit',
      },
      'Boards can be archived (recoverable for 30 days)',
    ],
  },
  'security-and-privacy': {
    'in transit': [
      'in transit with TLS 1.2 or higher',
      'at rest with AES-256',
      'TaskLoop does not offer customer-managed encryption keys (BYOK) on any plan',
    ],
    'SOC 2': [
      'SOC 2 Type II certification',
      'TaskLoop is GDPR compliant',
      'Data Processing Agreement (DPA) with any paying customer',
      'TaskLoop is not HIPAA compliant',
      'There is no FedRAMP or ISO 27001 certification',
    ],
    'EU data residency': [
      'EU data residency',
      'is available on the Team plan and must be selected at workspace creation',
      'existing workspaces cannot be migrated between regions',
    ],
  },
  'billing-and-invoices': {
    'Failed payments': [
      'retries on days 1, 3, and 7 after the failure',
      'After the third failure, the workspace is downgraded to read-only: existing data stays intact',
      'restored immediately once a successful payment is made',
      'Data is retained for 90 days in read-only state before deletion warnings begin',
    ],
    'Payment methods': [
      'TaskLoop accepts Visa, Mastercard, American Express, and Discover',
      'ACH transfer and invoicing by purchase order are available on the Team plan for annual contracts of $5,000 or more',
      'TaskLoop does not accept PayPal, cryptocurrency, or wire transfers under $5,000',
    ],
    Invoices: [
      'Every invoice is downloadable as PDF',
      'available under Settings > Billing > Invoices',
      'Past invoices remain available for 7 years',
    ],
  },
  'data-export': {
    'Workspace export': [
      'Any workspace owner or admin can export workspace data',
      'Exports are available on all plans',
      'JSON: complete structured export',
      'CSV: one file per board',
      'Exports are generated asynchronously',
      'The link expires after 7 days',
      'A workspace can run 3 exports',
      'exports per 24 hours',
    ],
    'single board': [
      'An individual board can be exported to CSV',
      'downloads immediately for boards under 5,000 tasks',
    ],
    'Audit log export': [
      'Audit log export is a Team plan feature',
      'TaskLoop imports from CSV using the same column layout as the CSV export',
      'Import is capped at 10,000 tasks per run',
      'There is no importer for Jira, Trello, or Asana',
    ],
  },
  integrations: {
    'Official integrations': [
      'three official integrations: Slack, GitHub, and Google Drive',
      'All three are available on Pro and Team',
      'The Free plan can connect Slack only, limited to 1 connected channel',
      '10 connected channels on Pro',
      '50 on Team',
    ],
    'No Jira': [
      'There is no public marketplace and no support for Jira, Asana, Trello, or Zapier',
      'GitHub Enterprise Server is supported on Team only',
    ],
  },
  'account-deletion': {
    'grace period': [
      'Deletion enters a 30-day grace period',
      'fully recoverable by the Owner',
      'After 30 days, deletion is permanent and TaskLoop cannot restore the data',
    ],
    'does not trigger a refund': [
      'It does not trigger a refund; the standard refund policy applies',
      'billing records are retained for 7 years for tax purposes and cannot be erased on request',
    ],
  },
  'getting-started': {
    'Free plan:': [
      'Free plan accounts are limited to 3 boards',
      'The Free plan allows 5 users per workspace',
      'Pending invitations count against that limit',
      'Invitations expire after 7 days',
    ],
  },
  'troubleshooting-common-errors': {
    'HTTP 401': [
      'HTTP 401 from the API The token was revoked, mistyped, or belongs to a deleted workspace',
    ],
  },
};
