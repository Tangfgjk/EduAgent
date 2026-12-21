# wenjin-roundtable Specification

## Purpose

Enables learners inside a Wenjin learning project to run structured, multi-perspective roundtable debates anchored to a confirmed knowledge point (and optionally an inquiry artifact), combining autonomous multi-seat AI turns, anytime learner interjection, independent per-round fact/dissent review, and verified conclusion cards strictly isolated from independent mastery evidence.

## Requirements

### Requirement: Project-scoped roundtable creation with sealed stance seats
The system SHALL allow an authenticated learner to create a project-scoped roundtable anchored to one confirmed knowledge point (with an optional inquiry artifact link and optional debate prompt), pairing a fixed moderator seat ("津津") with 2 or 3 seats chosen from a sealed server-defined pool (`example`, `skeptic`, `boundary`, default all 3) without custom system prompt injection.

#### Scenario: Create roundtable with default seats and auto-framed topic
- **WHEN** a learner creates a roundtable for an active knowledge point in their project with no custom debate prompt and default seats
- **THEN** the system persists the session bound to that knowledge point and current project material fingerprint, enables `example`, `skeptic`, and `boundary` alongside the moderator, frames an initial controversial opening question grounded in the objective and project materials, and queues the opening debate burst.

#### Scenario: Reject invalid seat count or unknown seat identifier
- **WHEN** a learner submits fewer than 2 debate seats, more than 3 debate seats, duplicate seats, or an unrecognized seat identifier
- **THEN** the system rejects the request with a validation error and does not create a session.

#### Scenario: Idempotent session creation
- **WHEN** the learner retries session creation with the same `request_id` and identical parameters
- **THEN** the system returns the existing roundtable session without creating a duplicate.

#### Scenario: Reject creation for another user's project or missing objective
- **WHEN** a request targets a project outside the authenticated user's workspace/scope or references a knowledge point not belonging to the project
- **THEN** the system rejects the request and exposes no project or roundtable data.

### Requirement: Bounded step-by-step autonomous multi-seat debate
The system SHALL advance an active roundtable debate one seat utterance at a time in the background, publishing each completed seat message progressively to the learner view via live updates (with polling fallback) and automatically stopping in an `awaiting_student` state after the bounded turn burst completes.

#### Scenario: Opening or cue burst advances sequentially across enabled seats
- **WHEN** a roundtable starts or the learner triggers `cue` while the session is waiting for input
- **THEN** the system schedules one sequential turn for each enabled debate seat so later seats can respond to earlier seats, persists and emits each seat utterance as soon as it completes, runs the end-of-round light review step, and transitions to `awaiting_student`.

#### Scenario: Enforce resource caps per workspace and per session
- **WHEN** a workspace already has 3 active running/queued roundtable sessions, a project already has 30 roundtable sessions, or a session reaches its maximum turn limit (30 AI utterances)
- **THEN** the system rejects further autonomous queueing with a clear message instructing the learner to pause, finish, or reuse an existing session.

#### Scenario: Graceful behavior when background database service is unavailable
- **WHEN** the durable roundtable storage service is not configured or unavailable
- **THEN** roundtable endpoints return an explicit service-unavailable error rather than silently hanging or losing learner messages.

### Requirement: Anytime learner interjection, targeted questioning, and fencing
The system SHALL allow the learner to interject, target a specific seat (`@seat`), or pause the roundtable at any time—including while an AI seat is actively generating—without losing the learner's message or allowing stale in-flight AI output to overwrite or follow the interjection.

#### Scenario: Learner interjects mid-debate
- **WHEN** the learner submits an interjection message while a debate seat is currently generating
- **THEN** the system immediately records the learner's message, invalidates the in-flight generation lease/token so any late result from the interrupted seat is discarded, and queues the next bounded response round directly addressing the learner's message.

#### Scenario: Learner targets a single debate seat with @seat
- **WHEN** the learner submits a message targeting one enabled debate seat (for example `@skeptic`)
- **THEN** the system queues that targeted seat to respond first, followed by the end-of-round light review step, rather than forcing all unaddressed seats to speak.

#### Scenario: Learner pauses and resumes an active debate
- **WHEN** the learner triggers `pause` during a running debate and later triggers `resume`
- **THEN** `pause` immediately revokes the active generation token and moves the session to `paused` without discarding prior turns, and `resume` restores the session to `awaiting_student` (or allows retrying a failed step) without duplicating the learner's prior turn.

### Requirement: Independent per-round light review and end-of-round synthesis
At the end of every autonomous debate burst, the system SHALL invoke an independent reviewer/moderator step separated from the debate seats to inspect the newly produced seat utterances for clear factual/mathematical errors, unsupported material citations, or role boundary violations, surface concise corrections when needed, and summarize 1–2 focal points of disagreement before yielding to the learner.

#### Scenario: Reviewer catches a factual or mathematical error in a seat utterance
- **WHEN** a debate seat produces an invalid counterexample or clear mathematical/factual error during a burst
- **THEN** the independent end-of-round review step records a visible correction notice citing the affected utterance and frames the clarified question for the learner before pausing at `awaiting_student`.

#### Scenario: Reviewer rejects fabricated material citations
- **WHEN** a debate seat or review output references a material citation ID not present in the retrieved project material excerpts
- **THEN** the system rejects the invalid structured output, preserves prior committed turns, marks the step retryable with a clear error message, and never publishes fabricated citations.

### Requirement: Verified conclusion card with consensus, dissent, and provenance
The system SHALL allow the learner to conclude a roundtable session and generate a structured conclusion card via an independent conclusion auditor that distinguishes points of consensus from points of dissent (identifying which seats agree or reserve judgment with reasons), cites only authentic learner utterances (`human_turn_ids`) and verified retrieved project materials (`source_ids`), and explicitly declares that roundtable discussion is not independent mastery evidence.

#### Scenario: Conclude roundtable after learner participation
- **WHEN** the learner triggers `finish` on a roundtable that has at least one completed debate round
- **THEN** the system runs an independent conclusion audit, persists a structured conclusion card containing consensus items, dissent items with seat stances, traceable `human_turn_ids` and `source_ids`, unverified open questions, and a non-mastery disclaimer, and transitions the session to `concluded`.

#### Scenario: Reject conclusion output citing non-existent human turns or sources
- **WHEN** the conclusion auditor returns any `human_turn_id` that does not belong to a human message in that session or any `source_id` outside the session's verified material set
- **THEN** the system rejects the conclusion payload, keeps the session recoverable for retry, and does not transition the session to `concluded`.

### Requirement: Project material grounding and staleness protection
The system SHALL ground roundtable debate and review in workspace-resolved project materials retrieved for the anchored objective (supporting up to 16 project uploads via full-text excerpt retrieval) and SHALL detect when project materials, chapter outline, or the anchored objective have changed since the roundtable started.

#### Scenario: Project materials or objective change mid-session
- **WHEN** the learner adds, replaces, or removes a project file or edits the anchored knowledge point after a roundtable started
- **THEN** loading the roundtable marks it as `stale`, and any new debate step or `cue` is blocked with guidance to keep the historical record and start a fresh roundtable using the updated materials so revoked source content is never re-sent to the model.

#### Scenario: Topic-only project without uploaded materials
- **WHEN** a learner starts a roundtable in a project with no readable uploaded materials
- **THEN** the system proceeds using the objective and goal context, forbids fabricated source citations, and marks the session as topic-only (ungrounded in uploaded files).

### Requirement: Strict evidence isolation, account model boundary, and learning-loop handoff
The system SHALL use the authenticated learner's own configured language model for all roundtable calls, enforce owner and workspace isolation across every read/write/stream operation, prevent roundtable messages or conclusions from entering independent mastery records, personal BKT training data, or RSI promotion pools, and expose bounded handoff summaries to Jinjin tutoring, independent checks, and read-only diagnostic activity logs.

#### Scenario: Roundtable activity never pollutes independent mastery or BKT/RSI
- **WHEN** a learner completes a multi-round roundtable and generates a conclusion card
- **THEN** no `learning_evidence` mastery record, `quiz_attempts` row, eligible BKT training observation, or RSI strategy trial outcome is created; diagnostic evidence views display the session only under a separate read-only roundtable activity section.

#### Scenario: Cross-account access is denied
- **WHEN** user B requests, streams, interjects in, pauses, or concludes a roundtable session owned by user A (even for a project with the same `path_id`)
- **THEN** the system denies access with a not-found or forbidden response and leaks no session state.

#### Scenario: Handoff to Jinjin tutoring and independent checks
- **WHEN** a learner views a concluded or paused roundtable
- **THEN** the UI provides direct actions to continue discussing unresolved dissent with Jinjin (with bounded roundtable summary injected into project continuity context) and to open independent checks for the anchored knowledge point.
