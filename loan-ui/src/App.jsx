import { useState } from 'react';
import { getApplication, submitApplication } from './api.js';

// Synthetic defaults: a clean applicant that the rules approve.
const DEFAULTS = {
  name: 'Asha Rao',
  age: 32,
  annual_income: 1800000,
  monthly_debt: 10000,
  credit_score: 780,
  employment_status: 'SALARIED',
  amount: 500000,
  term_months: 36,
  purpose: 'PERSONAL',
};

const NUMERIC = new Set(['age', 'annual_income', 'monthly_debt', 'credit_score', 'amount', 'term_months']);

function Field({ label, name, value, onChange, type = 'number', children }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children ? (
        <select name={name} value={value} onChange={onChange} data-testid={`input-${name}`}>
          {children}
        </select>
      ) : (
        <input name={name} type={type} value={value} onChange={onChange} data-testid={`input-${name}`} />
      )}
    </label>
  );
}

function DecisionCard({ app }) {
  const d = app.decision;
  return (
    <section className={`decision decision--${d.outcome.toLowerCase()}`} data-testid="decision">
      <p className="decision__id">
        Application <code data-testid="application-id">{app.id}</code>
      </p>
      <h2 data-testid="decision-outcome">{d.outcome}</h2>
      <dl>
        <dt>Risk score</dt>
        <dd data-testid="risk-score">{d.risk_score ?? '—'}</dd>
        <dt>Monthly EMI</dt>
        <dd>{d.emi.toLocaleString('en-IN')}</dd>
        <dt>Debt-to-income</dt>
        <dd>{(d.dti * 100).toFixed(1)}%</dd>
      </dl>
      {d.reasons.length > 0 && (
        <ul className="decision__reasons" data-testid="decision-reasons">
          {d.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

export default function App() {
  const [form, setForm] = useState(DEFAULTS);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [lookupId, setLookupId] = useState('');

  const onChange = (e) => {
    const { name, value } = e.target;
    setForm((f) => ({ ...f, [name]: NUMERIC.has(name) ? Number(value) : value }));
  };

  async function run(fn) {
    setBusy(true);
    setError('');
    try {
      setResult(await fn());
    } catch (err) {
      setResult(null);
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const onSubmit = (e) => {
    e.preventDefault();
    const { amount, term_months, purpose, ...applicant } = form;
    run(() => submitApplication({ applicant, loan: { amount, term_months, purpose } }));
  };

  const onLookup = (e) => {
    e.preventDefault();
    run(() => getApplication(lookupId.trim()));
  };

  return (
    <main className="shell">
      <header>
        <p className="eyebrow">LoanOps Lab · synthetic data only</p>
        <h1>Loan application</h1>
      </header>

      <form className="card" onSubmit={onSubmit} aria-label="Loan application">
        <fieldset>
          <legend>Applicant</legend>
          <Field label="Full name" name="name" type="text" value={form.name} onChange={onChange} />
          <Field label="Age" name="age" value={form.age} onChange={onChange} />
          <Field label="Annual income" name="annual_income" value={form.annual_income} onChange={onChange} />
          <Field label="Existing monthly debt" name="monthly_debt" value={form.monthly_debt} onChange={onChange} />
          <Field label="Credit score" name="credit_score" value={form.credit_score} onChange={onChange} />
          <Field label="Employment" name="employment_status" value={form.employment_status} onChange={onChange}>
            <option value="SALARIED">Salaried</option>
            <option value="SELF_EMPLOYED">Self-employed</option>
            <option value="UNEMPLOYED">Unemployed</option>
          </Field>
        </fieldset>
        <fieldset>
          <legend>Loan</legend>
          <Field label="Amount" name="amount" value={form.amount} onChange={onChange} />
          <Field label="Term (months)" name="term_months" value={form.term_months} onChange={onChange} />
          <Field label="Purpose" name="purpose" value={form.purpose} onChange={onChange}>
            {['HOME', 'AUTO', 'PERSONAL', 'EDUCATION', 'BUSINESS'].map((p) => (
              <option key={p} value={p}>
                {p[0] + p.slice(1).toLowerCase()}
              </option>
            ))}
          </Field>
        </fieldset>
        <button type="submit" disabled={busy} data-testid="submit">
          {busy ? 'Deciding…' : 'Submit application'}
        </button>
      </form>

      <form className="lookup" onSubmit={onLookup} aria-label="Find application">
        <input
          placeholder="APP-…"
          value={lookupId}
          onChange={(e) => setLookupId(e.target.value)}
          data-testid="lookup-id"
        />
        <button type="submit" disabled={busy || !lookupId.trim()} data-testid="lookup">
          Find
        </button>
      </form>

      {error && (
        <p role="alert" className="error" data-testid="error">
          {error}
        </p>
      )}
      {result && <DecisionCard app={result} />}
    </main>
  );
}
