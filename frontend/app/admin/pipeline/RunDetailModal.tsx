'use client';

import { Modal } from '@/components/modals';
import { AdminTag, AdminTime } from '@/components/admin/ui';
import { formatDuration, getStatusColor } from '@/lib/admin-utils';
import { parseRunResults, stepLabel } from '@/lib/pipeline-results';
import { StepTrack } from './StepTrack';

export interface PipelineRunDetail {
  readonly id: string;
  readonly status: string;
  readonly step_completed: string | null;
  readonly error_message: string | null;
  readonly error_step: string | null;
  readonly started_at: string;
  readonly completed_at: string | null;
  readonly results: string | null;
}

interface RunDetailModalProps {
  readonly run: PipelineRunDetail | null;
  readonly onClose: () => void;
}

function Field({
  label,
  children,
}: {
  readonly label: string;
  readonly children: React.ReactNode;
}) {
  return (
    <div className="min-w-0">
      <dt className="text-foreground-muted text-xs">{label}</dt>
      <dd className="text-foreground mt-0.5 text-sm break-words">{children}</dd>
    </div>
  );
}

export default function RunDetailModal({ run, onClose }: RunDetailModalProps) {
  const parsed = parseRunResults(run?.results);

  return (
    <Modal isOpen={run !== null} onClose={onClose} title="Pipeline run" size="xl">
      {run && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center gap-3">
            <AdminTag color={getStatusColor(run.status)}>{run.status}</AdminTag>
            <span className="text-foreground-muted font-mono text-xs">{run.id}</span>
          </div>

          <StepTrack run={run} />

          <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <Field label="Started">
              <AdminTime value={run.started_at} />
            </Field>
            <Field label="Finished">
              <AdminTime value={run.completed_at} fallback="Not finished" />
            </Field>
            <Field label="Duration">{formatDuration(run.started_at, run.completed_at)}</Field>
            <Field label="Last step completed">{stepLabel(run.step_completed)}</Field>
          </dl>

          {run.error_message && (
            <div className="border-danger/40 bg-danger/5 rounded-lg border p-3">
              <div className="text-danger-text text-sm font-semibold">
                Failed{run.error_step ? ` in ${stepLabel(run.error_step)}` : ''}
              </div>
              <pre className="text-foreground mt-1 max-h-48 overflow-auto text-xs whitespace-pre-wrap">
                {run.error_message}
              </pre>
            </div>
          )}

          {!run.results && (
            <p className="text-foreground-muted text-sm">This run recorded no results.</p>
          )}
          {run.results && !parsed && (
            <pre className="bg-surface-subtle text-foreground max-h-72 overflow-auto rounded-lg p-3 text-xs">
              {run.results}
            </pre>
          )}

          {parsed && (
            <>
              {parsed.groups.length > 0 && (
                <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
                  {parsed.groups.map((group) => (
                    <div key={group.title}>
                      <h3 className="text-foreground mb-2 text-sm font-semibold">{group.title}</h3>
                      <dl className="space-y-1.5">
                        {group.metrics.map((metric) => (
                          <div key={metric.key} className="flex justify-between gap-3 text-sm">
                            <dt className="text-foreground-muted">{metric.label}</dt>
                            <dd
                              className={`text-right tabular-nums ${
                                metric.tone === 'problem'
                                  ? 'text-danger-text font-semibold'
                                  : 'text-foreground'
                              }`}
                            >
                              {metric.value}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                  ))}
                </div>
              )}

              {parsed.sources.length > 0 && (
                <div>
                  <h3 className="text-foreground mb-2 text-sm font-semibold">By source</h3>
                  <div className="border-border overflow-x-auto rounded-lg border">
                    <table className="w-full text-sm">
                      <thead className="bg-surface-subtle text-foreground-secondary">
                        <tr>
                          <th scope="col" className="px-3 py-2 text-left font-semibold">
                            Source
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-semibold">
                            Jobs fetched
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-semibold">
                            Fetch errors
                          </th>
                          <th scope="col" className="px-3 py-2 text-left font-semibold">
                            Complete
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {parsed.sources.map((source) => (
                          <tr key={source.source} className="border-border border-t">
                            <td className="text-foreground px-3 py-2">{source.source}</td>
                            <td className="px-3 py-2 text-right tabular-nums">
                              {source.fetched?.toLocaleString('en-US') ?? '—'}
                            </td>
                            <td
                              className={`px-3 py-2 text-right tabular-nums ${
                                source.errors ? 'text-danger-text font-semibold' : ''
                              }`}
                            >
                              {source.errors?.toLocaleString('en-US') ?? '—'}
                            </td>
                            <td className="px-3 py-2">
                              {source.complete === null ? '—' : source.complete ? 'Yes' : 'No'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {Object.keys(parsed.other).length > 0 && (
                <details>
                  <summary className="text-foreground-secondary cursor-pointer text-sm">
                    Other recorded values
                  </summary>
                  <pre className="bg-surface-subtle text-foreground mt-2 max-h-60 overflow-auto rounded-lg p-3 text-xs">
                    {JSON.stringify(parsed.other, null, 2)}
                  </pre>
                </details>
              )}
            </>
          )}
        </div>
      )}
    </Modal>
  );
}
