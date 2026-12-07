# EU AI Act Readiness (Initial Repository Review)

**Status: preliminary review; compliance has not been established.** This guide
records AI Act–relevant controls and open questions visible in this repository.
It is not legal advice, a conformity assessment, or a certification. Obligations
depend on the system's intended purpose, actual deployment, jurisdiction, and
the organization's role. Have qualified legal and compliance reviewers validate
the assessment before using the product in the EU.

## Scope and roles to determine

Before deployment, record:

- The intended purpose, target users, affected people, and reasonably foreseeable
  uses and misuse.
- Where the system is placed on the market, put into service, or used, including
  whether its output is used in the EU.
- Which organization is the AI system's **provider** and which is its **deployer**.
  Branding, substantial modification, and how the system is offered can affect
  that analysis. Using a third-party foundation model does not by itself make
  AskMe a general-purpose AI model provider.
- The system's risk classification and the reasons for it. A general enterprise
  assistant is not automatically high-risk; classification can change if it is
  intended for, or used in, a regulated high-risk context such as decisions about
  employment, education, or access to essential services. Do not rely on the
  product's general-purpose description to rule out such use.
- Which model and service providers are involved, where data is sent, and which
  party is responsible for each applicable obligation.

The EU AI Act has phased application dates. Confirm the provisions and dates
that apply to the specific activity at the time of launch or a material change.

## Repository observations

These are observations from the code and documentation, not proof that controls
are effective in a particular deployment.

### Existing foundations

- `docs/security_privacy_guardrails.md` describes input and output guardrails,
  PII redaction in selected flows, authorization, and secrets handling.
- `docs/multi_agent_and_workflows.md` describes visible task-progress events
  without exposing private chain-of-thought, plus approval gates for code-agent
  tasks and certain Google Workspace actions.
- `client/src/docs/manual.en.md` describes AskMe as AI-powered, identifies the
  LLM, explains relevant features, and documents citations, feedback, and model
  information. The interface also shows agent progress and approval requests.
- The repository includes evaluation tooling and monitoring/deployment guidance.

These are useful safeguards, but guardrails, human approval for selected tools,
and evaluations do not alone establish AI Act compliance or guarantee safe,
accurate, or unbiased outputs.

### Open items before claiming readiness

1. **Make the AI interaction transparent.** Add a clear notice in the user
   interface at or before the first interaction that users are interacting with
   an AI system. The manual's AI description is helpful, but users may never read
   it. Review any additional transparency or machine-readable marking duties
   that apply to generated or manipulated content in the actual product.
2. **Create and approve a documented risk assessment.** Record intended purpose,
   classification, foreseeable misuse, affected groups, residual risks, and the
   rationale for the provider/deployer roles. Define and enforce use restrictions
   if customers might use the assistant in high-risk decisions.
3. **Assign governance and AI literacy responsibilities.** Name accountable
   owners, provide role-appropriate AI training, and establish review points for
   model changes, new tools, new customer uses, and incidents.
4. **Define operational controls.** Document human escalation and oversight,
   user feedback/complaint handling, monitoring of quality and safety, incident
   response, logging and retention, and how users can report harmful or
   incorrect outputs. Decide what is proportionate to the classified risk.
5. **Review model and supplier terms.** Keep an inventory of models, versions,
   providers, data flows, applicable provider documentation, and contractual
   responsibilities. Verify whether prompts, attachments, or retrieved content
   leave the deployment boundary and whether the relevant provider terms permit
   the intended processing.
6. **Validate privacy materials and runtime behavior.** The bundled notice at
   `client/src/docs/privacy.en.md` contains `askme.local` contact details and
   states that some data may be kept indefinitely. Replace or confirm these
   details for each real controller/deployment, and reconcile the notice with
   actual retention, model-provider data flows, and user rights processes. This
   is primarily a GDPR/data-protection review, separate from AI Act compliance.
7. **Keep evidence.** Store the approved classification and risk assessment,
   policy and training records, model inventory, test results, monitoring
   decisions, incidents, and deployment-specific configuration in a controlled
   location. Reassess after significant changes.

## Suggested deployment gate

Do not describe a deployment as AI Act compliant until the responsible provider
and deployer have, at minimum:

- signed off the intended purpose, roles, jurisdiction, and risk classification;
- reviewed applicable AI Act requirements with qualified counsel or compliance
  personnel;
- implemented and tested the applicable transparency, oversight, monitoring,
  record-keeping, and incident processes;
- checked the real deployment configuration and supplier arrangements, not just
  repository defaults; and
- documented any conditional obligations that do not apply and why.

For a high-risk use case, this initial repository review is not sufficient. A
separate assessment against the specific high-risk-system requirements is
necessary before that use is enabled.

## Reassessment triggers

Repeat the assessment when the intended use, customer sector, model/provider,
data flows, enabled tools, level of autonomy, or impact on people changes. Also
revisit it when applicable legislation, guidance, or deployment geography
changes.
