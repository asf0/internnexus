'use client';

import { useState } from 'react';
import { Loader2, Play } from 'lucide-react';
import { Alert, Button } from '@/components/ui';
import { SingleSelect } from '@/components/ui/SingleSelect';
import { Modal } from '@/components/modals';
import { triggerPipelineRun } from '@/app/actions/admin';
import { RUNNABLE_STEPS, stepLabel } from '@/lib/pipeline-results';

interface RunPipelineModalProps {
  readonly isOpen: boolean;
  readonly onClose: () => void;
  readonly onQueued: () => void;
}

const FULL_RUN = 'full';

const scopeOptions = [
  { value: FULL_RUN, label: 'Full run (all steps)' },
  ...RUNNABLE_STEPS.map((step) => ({ value: step, label: `Only: ${stepLabel(step)}` })),
];

function Checkbox({
  id,
  checked,
  onChange,
  label,
  hint,
  disabled = false,
}: {
  readonly id: string;
  readonly checked: boolean;
  readonly onChange: (checked: boolean) => void;
  readonly label: string;
  readonly hint: string;
  readonly disabled?: boolean;
}) {
  return (
    <div className="flex items-start gap-3">
      <input
        id={id}
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        className="border-border text-accent focus:ring-accent mt-0.5 h-4 w-4 rounded"
      />
      <label htmlFor={id} className={`text-sm ${disabled ? 'opacity-50' : ''}`}>
        <span className="text-foreground font-medium">{label}</span>
        <span className="text-foreground-muted block">{hint}</span>
      </label>
    </div>
  );
}

export default function RunPipelineModal({ isOpen, onClose, onQueued }: RunPipelineModalProps) {
  const [scope, setScope] = useState<string>(FULL_RUN);
  const [dryRun, setDryRun] = useState(false);
  const [processAll, setProcessAll] = useState(false);
  const [limit, setLimit] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cleanupRuns = scope === FULL_RUN || scope === 'cleanup';
  const limitValue = limit.trim() === '' ? null : Number(limit);
  const limitInvalid = limitValue !== null && (!Number.isInteger(limitValue) || limitValue < 1);

  const reset = () => {
    setScope(FULL_RUN);
    setDryRun(false);
    setProcessAll(false);
    setLimit('');
    setError(null);
  };

  const handleClose = () => {
    if (submitting) return;
    reset();
    onClose();
  };

  const handleSubmit = async (event: React.SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (limitInvalid) return;
    setSubmitting(true);
    setError(null);
    try {
      const result = await triggerPipelineRun({
        step: scope === FULL_RUN ? null : scope,
        dry_run: dryRun,
        // The clean-up step is the only one these options affect (pipeline/cli/args.py).
        process_all: processAll && cleanupRuns,
        test_mode: false,
        limit: limitValue,
      });
      if (result.error || !result.data) {
        setError(result.error || 'The run could not be queued.');
        return;
      }
      reset();
      onQueued();
    } catch {
      setError('The run could not be queued. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal isOpen={isOpen} onClose={handleClose} title="Run the pipeline" size="md">
      <form onSubmit={handleSubmit} className="space-y-5">
        <p className="text-foreground-secondary text-sm">
          This queues a run. It starts when a pipeline process next checks the queue: the continuous
          loop, or the next plain{' '}
          <code className="bg-surface-subtle rounded px-1 text-xs">
            docker compose run --rm pipeline
          </code>{' '}
          on the server.
        </p>

        {error && <Alert type="error">{error}</Alert>}

        <div>
          <div className="text-foreground mb-1 text-sm font-medium">What to run</div>
          <SingleSelect
            ariaLabel="What to run"
            options={scopeOptions}
            value={scope}
            onChange={setScope}
            placeholder="What to run"
          />
        </div>

        <fieldset className="space-y-3">
          <legend className="text-foreground mb-2 text-sm font-medium">Options</legend>
          <Checkbox
            id="run-dry"
            checked={dryRun}
            onChange={setDryRun}
            label="Dry run"
            hint="Every step is skipped and only logs, on the server, what it would do. Nothing is written and no run appears here."
          />
          <Checkbox
            id="run-all"
            checked={processAll && cleanupRuns}
            disabled={!cleanupRuns}
            onChange={setProcessAll}
            label="Clean up every job"
            hint="The clean-up step re-processes all jobs, not only new or changed ones. Only for a full run or clean-up."
          />
        </fieldset>

        <div>
          <label htmlFor="run-limit" className="text-foreground mb-1 block text-sm font-medium">
            Job limit <span className="text-foreground-muted font-normal">(optional)</span>
          </label>
          <input
            id="run-limit"
            type="number"
            min={1}
            step={1}
            inputMode="numeric"
            value={limit}
            onChange={(event) => setLimit(event.target.value)}
            placeholder="No limit"
            aria-invalid={limitInvalid}
            aria-describedby="run-limit-hint"
            className="border-border bg-surface text-foreground focus:ring-focus-ring w-40 rounded-lg border px-3 py-2 text-sm focus:ring-2 focus:outline-none"
          />
          <p
            id="run-limit-hint"
            className={`mt-1 text-xs ${limitInvalid ? 'text-danger-text' : 'text-foreground-muted'}`}
          >
            {limitInvalid
              ? 'Enter a whole number of 1 or more.'
              : 'Caps how many jobs the clean-up and classify steps process.'}
          </p>
        </div>

        <div className="border-border flex justify-end gap-2 border-t pt-4">
          <Button variant="secondary" onClick={handleClose} disabled={submitting}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={submitting || limitInvalid}>
            {submitting ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )}
            Queue run
          </Button>
        </div>
      </form>
    </Modal>
  );
}
