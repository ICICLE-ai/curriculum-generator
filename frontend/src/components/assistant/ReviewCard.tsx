import React, { useState } from 'react';
import { ConfigYamlPreview } from '../config/ConfigYamlPreview';
import { draftYaml, missingFields, runName, underOutputs, validateDraft, weekCount } from '../../utils/assistant/draft';
import { DEFAULT_JOB_FIELDS } from '../../utils/jobPayload';
import type { CurriculumAgent } from '../../utils/assistant/types';

const CODING: Record<string, string> = { none: 'Never coded before', some: 'Some coding', comfortable: 'Comfortable with Python' };
const lastPart = (path: string) => path.replace(/\/+$/, '').split('/').pop() || path;

const Section: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <section className="review-section">
    <h3 className="review-title">{title}</h3>
    {children}
  </section>
);

const Field: React.FC<{ label: string; value?: React.ReactNode }> = ({ label, value }) => (
  <>
    <dt>{label}</dt>
    <dd>{value || <span className="muted">Not set</span>}</dd>
  </>
);

// Everything the run will use, in plain words, before the one button that spends cluster time
export const ReviewCard: React.FC<{ agent: CurriculumAgent }> = ({ agent }) => {
  const d = agent.state.draft;
  const missing = missingFields(d);
  const problems = validateDraft(d);
  const [state, setState] = useState<'idle' | 'sending' | 'sent'>('idle');
  const [error, setError] = useState<string | null>(null);
  const [uuid, setUuid] = useState('');

  const submit = async () => {
    setState('sending');
    setError(null);
    try {
      setUuid((await agent.submit()).uuid);
      setState('sent');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Submitting failed.');
      setState('idle');
    }
  };

  const yaml = draftYaml(d);
  const outcomes = d.modules.reduce((n, m) => n + m.learning_outcomes.length, 0);
  return (
    <div className="stack">
      <div>
        <strong>Review your course</strong>
        <p className="muted mb-0">Check everything below. To change something, just tell me in the chat, or edit the week plan card above.</p>
      </div>

      <Section title="Course">
        <dl className="review-grid">
          <Field label="Subject" value={d.subject} />
          <Field label="Topic area" value={d.domain} />
          <Field label="Students" value={d.targetLevel} />
          <Field label="Coding experience" value={CODING[d.codingExperience ?? '']} />
          <Field label="Length" value={d.modules.length ? `${weekCount(d.modules)} weeks, ${d.modules.length} modules, ${outcomes} learning outcomes` : ''} />
          <Field label="About the course" value={d.contextStatement} />
        </dl>
      </Section>

      <Section title={`Week by week (${weekCount(d.modules)})`}>
        {d.modules.length ? (
          <ol className="review-weeks">
            {d.modules.map((m) => (
              <li key={m.id || m.week}>
                <div className="row-between">
                  <strong>Week {m.week}: {m.title || <span className="muted">Untitled</span>}</strong>
                  <span className="badge">{m.difficulty}</span>
                </div>
                {m.context && <p className="mb-0">{m.context}</p>}
                {m.learning_outcomes.length > 0 && (
                  <ul className="assistant-list review-outcomes">
                    {m.learning_outcomes.map((o, i) => <li key={i}>{o}</li>)}
                  </ul>
                )}
              </li>
            ))}
          </ol>
        ) : (
          <p className="muted mb-0">No weeks planned yet.</p>
        )}
      </Section>

      <Section title="Images and what happens to them">
        <dl className="review-grid">
          {d.reuseFrom && <Field label="Reused run" value={`${d.reuseFrom.name}: its analysed images are reused, no new image analysis`} />}
          <Field label="Image set" value={d.datasetPath && <span title={d.datasetPath}>{lastPart(d.datasetPath)}</span>} />
          <Field label="Sorting the images" value={d.classificationActive ? d.classificationTask || '' : 'Off'} />
          <Field label="Outlining in each image" value={d.segmentationActive ? d.segmentationPrompt || '' : 'Off'} />
          <Field label="Showing what the model looked at" value={d.xaiActive ? 'On' : 'Off'} />
        </dl>
      </Section>

      <Section title="The run">
        <dl className="review-grid">
          <Field label="Run name" value={runName(d)} />
          <Field label="Results folder" value={d.outputPath && underOutputs(d.outputPath)} />
          <Field label="Where it runs" value={`SDSC Expanse, ${d.reuseFrom ? 'CPU only' : 'one GPU'} (${DEFAULT_JOB_FIELDS.appId})`} />
          {/* Run 0461 (2026-11-28): Phase 1 took 43 min, Phase 2 6 h 14 min for 7 modules */}
          <Field
            label="How long it usually takes"
            value={d.reuseFrom ? 'No image analysis; roughly 4 to 7 hours to write the lessons' : 'About 45 minutes to analyse the images, then roughly 4 to 7 hours to write the lessons'}
          />
        </dl>
      </Section>

      {missing.length > 0 && (
        <div className="alert alert-warning alert-col">
          <strong>Still needed</strong>
          <ul className="assistant-list">{missing.map((m) => <li key={m.field}>{m.question}</li>)}</ul>
        </div>
      )}
      {missing.length === 0 && problems.length > 0 && (
        <div role="alert" className="alert alert-error alert-col">
          <strong>Please fix</strong>
          <ul className="assistant-list">{problems.map((p) => <li key={p}>{p}</li>)}</ul>
        </div>
      )}

      <details>
        <summary>Show the technical settings</summary>
        <pre className="assistant-yaml">{yaml}</pre>
        <ConfigYamlPreview yamlContent={yaml} defaultConfigName={runName(d)} />
      </details>

      <div className="col-end">
        <button type="button" className="btn btn-primary" onClick={submit} disabled={problems.length > 0 || state !== 'idle'}>
          {state === 'sending' ? 'Submitting...' : state === 'sent' ? 'Submitted' : 'Submit run'}
        </button>
      </div>
      {state === 'sent' && <div className="alert alert-success">Run submitted ({uuid.slice(0, 8)}). You can follow it in the panel on the left and keep chatting.</div>}
      {error && <div role="alert" className="alert alert-error">{error}</div>}
    </div>
  );
};
