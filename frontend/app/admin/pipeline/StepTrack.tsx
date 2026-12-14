import { Check, Loader2, X } from 'lucide-react';
import { getStepStates, PIPELINE_STEPS, stepLabel, type StepState } from '@/lib/pipeline-results';

const STATE_TEXT: Record<StepState, string> = {
  done: 'done',
  failed: 'failed',
  running: 'running',
  pending: 'not run',
};

/** The line into a step takes that step's state. */
const CONNECTOR: Record<StepState, string> = {
  done: 'bg-success',
  failed: 'bg-danger',
  running: 'bg-accent',
  pending: 'bg-border',
};

function StepMarker({ state }: { readonly state: StepState }) {
  const base = 'flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs';
  switch (state) {
    case 'done':
      return (
        <span className={`${base} border-success bg-success text-on-accent`}>
          <Check className="h-3.5 w-3.5" aria-hidden />
        </span>
      );
    case 'failed':
      return (
        <span className={`${base} border-danger bg-danger text-on-accent`}>
          <X className="h-3.5 w-3.5" aria-hidden />
        </span>
      );
    case 'running':
      return (
        <span className={`${base} border-accent bg-surface text-accent`}>
          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden />
        </span>
      );
    default:
      return <span className={`${base} border-border bg-surface`} aria-hidden />;
  }
}

/** The pipeline's steps in order: the one place a numbered sequence is real. */
export function StepTrack({
  run,
}: {
  readonly run: {
    readonly status: string;
    readonly step_completed: string | null;
    readonly error_step: string | null;
  };
}) {
  const states = getStepStates(run);
  return (
    <ol className="grid grid-cols-5 gap-2" aria-label="Pipeline steps">
      {PIPELINE_STEPS.map((step, index) => {
        const state = states[step];
        return (
          <li key={step} className="relative flex min-w-0 flex-col items-center text-center">
            {index > 0 && (
              <span
                className={`absolute top-3 right-1/2 h-px w-[calc(100%+0.5rem)] ${CONNECTOR[state]}`}
                aria-hidden
              />
            )}
            <span className="relative z-10">
              <StepMarker state={state} />
            </span>
            <span
              className={`mt-1.5 text-xs ${state === 'pending' ? 'text-foreground-muted' : 'text-foreground'}`}
            >
              {stepLabel(step)}
              <span className="sr-only">: {STATE_TEXT[state]}</span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
